"""A second LLM provider (OpenAI) and failover between providers.

Gemini stays the primary model. If a Gemini request fails outright (daily quota
used up, sustained overload, outage), the call moves to OpenAI for the rest of
the call: the conversation so far is replayed into OpenAI's message format, so
the new model sees everything that was said and every tool result. A call never
moves back, because mixing models within one call caused malformed replies.

The two providers have separate quotas, unlike the two Gemini models (which
share one free-tier daily quota), so this is real redundancy.

Settings (.env):
  OPENAI_API_KEY     enables OpenAI as the backup
  OPENAI_MODEL       default gpt-4.1-mini (fast, no reasoning step: suits voice)
  OPENAI_BASE_URL    default https://api.openai.com/v1 (any OpenAI-compatible API)
  OPENAI_REASONING_EFFORT  only for reasoning models, e.g. "minimal" or "low"
  LLM_BACKUP=groq    use Groq instead (GROQ_API_KEY; GROQ_MODEL default
                     openai/gpt-oss-120b). Opt-in only: Groq's free tier allows
                     8,000 tokens a minute, less than two of this agent's requests,
                     so it cannot carry a call unless the account is on a paid tier.
  LLM_PRIMARY        "gemini" (default), or "backup" to run on the backup alone (for
                     testing it; no failover back to Gemini, whose history format
                     needs signatures a replayed OpenAI turn can't carry)
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from .llm import GeminiConversation, LLMError, ModelTurn, ToolCall, load_env

OPENAI_DEFAULT_MODEL = "gpt-4.1-mini"
OPENAI_DEFAULT_URL = "https://api.openai.com/v1"
GROQ_DEFAULT_MODEL = "openai/gpt-oss-120b"
GROQ_URL = "https://api.groq.com/openai/v1"


def backup_provider() -> dict | None:
    """The configured backup: OpenAI if its key is set (unless LLM_BACKUP says
    otherwise), Groq only if LLM_BACKUP=groq. None if there is none."""
    load_env()
    env = os.environ.get
    choice = env("LLM_BACKUP", "").strip().lower()
    if choice in ("", "openai") and env("OPENAI_API_KEY"):
        return {"name": "openai", "key": env("OPENAI_API_KEY"),
                "url": env("OPENAI_BASE_URL") or OPENAI_DEFAULT_URL,
                "model": env("OPENAI_MODEL") or OPENAI_DEFAULT_MODEL,
                "effort": env("OPENAI_REASONING_EFFORT")}
    if choice == "groq" and env("GROQ_API_KEY"):
        return {"name": "groq", "key": env("GROQ_API_KEY"), "url": env("GROQ_BASE_URL") or GROQ_URL,
                "model": env("GROQ_MODEL") or GROQ_DEFAULT_MODEL,
                "effort": env("GROQ_REASONING_EFFORT") or "low"}
    return None
TRANSIENT_HTTP = {408, 409, 429, 500, 502, 503, 504}


class OpenAIConversation:
    """Same interface as GeminiConversation, over the Chat Completions API."""

    def __init__(self, system: str, tools: list[dict], provider: dict | None = None,
                 timeout: float = 12.0, turn_budget_s: float = 10.0, max_attempts: int = 4):
        provider = provider or backup_provider()
        if not provider:
            raise LLMError("No backup provider: set OPENAI_API_KEY in .env "
                           "(or LLM_BACKUP=groq with GROQ_API_KEY)")
        self.provider = provider["name"]
        self.key, self.model, self.effort = provider["key"], provider["model"], provider.get("effort")
        self.url = provider["url"].rstrip("/") + "/chat/completions"
        self.timeout, self.turn_budget_s, self.max_attempts = timeout, turn_budget_s, max_attempts
        self.tools = [{"type": "function", "function": t} for t in tools]
        self.messages: list[dict] = [{"role": "system", "content": system}]
        self.usage_log: list[dict] = []
        self._ids = 0

    # ---------------------------------------------------------- history
    def add_user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def add_tool_results(self, results: list[tuple[ToolCall, dict]]) -> None:
        for call, result in results:
            self.messages.append({"role": "tool", "tool_call_id": self._id_for(call),
                                  "content": json.dumps(result, ensure_ascii=False, default=str)})

    def add_model_turn(self, turn: ModelTurn) -> None:
        """Record a turn another provider produced (used when a call fails over)."""
        msg: dict = {"role": "assistant", "content": turn.text or None}
        if turn.tool_calls:
            msg["tool_calls"] = [{"id": self._id_for(c), "type": "function",
                                  "function": {"name": c.name,
                                               "arguments": json.dumps(c.args, ensure_ascii=False)}}
                                 for c in turn.tool_calls]
        self.messages.append(msg)

    def discard_last(self) -> None:
        if self.messages and self.messages[-1]["role"] == "assistant":
            self.messages.pop()

    def _id_for(self, call: ToolCall) -> str:
        if not call.id:                 # Gemini calls may have no id: give one, shared by
            self._ids += 1              # the call and its result (same ToolCall object)
            call.id = f"call_r{self._ids}"
        return call.id

    # ------------------------------------------------------------- call
    def step(self) -> ModelTurn:
        body = {"model": self.model, "messages": self.messages, "tools": self.tools,
                "tool_choice": "auto", "max_completion_tokens": 1024}
        if self.effort:
            body["reasoning_effort"] = self.effort
        data_bytes = json.dumps(body).encode()
        t_start, errors = time.time(), []
        for attempt in range(1, self.max_attempts + 1):
            t0 = time.time()
            req = urllib.request.Request(self.url, data=data_bytes, headers={
                "Authorization": f"Bearer {self.key}", "Content-Type": "application/json",
                # urllib's default agent is blocked by some providers' CDN (Groq: 403/1010)
                "User-Agent": "telecall-agent/1.0"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return self._parse(json.load(r), time.time() - t0)
            except urllib.error.HTTPError as e:
                err, retry = f"HTTP {e.code} {e.read().decode(errors='replace')[:200]}", \
                    e.code in TRANSIENT_HTTP
            except (TimeoutError, urllib.error.URLError, OSError) as e:
                err, retry = f"NetworkError: {getattr(e, 'reason', e)}"[:120], True
            errors.append(err)
            self.usage_log.append({"model": self.model, "failed": err[:40],
                                   "latency_s": round(time.time() - t0, 2)})
            if not retry or time.time() - t_start > self.turn_budget_s:
                break
            time.sleep(min(0.5 * 2 ** (attempt - 1), 2.0))
        raise LLMError(f"OpenAI ({self.model}) failed: " + " | ".join(errors[-3:]))

    def _parse(self, data: dict, latency: float) -> ModelTurn:
        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"{self.model} returned no choices")
        msg = choices[0].get("message") or {}
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function", {})
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}               # the tool then refuses, and the model asks again
            calls.append(ToolCall(fn.get("name", ""), args if isinstance(args, dict) else {},
                                  tc.get("id")))
        stored = {"role": "assistant", "content": msg.get("content")}
        if msg.get("tool_calls"):
            stored["tool_calls"] = msg["tool_calls"]
        self.messages.append(stored)
        u = data.get("usage") or {}
        usage = {"promptTokenCount": u.get("prompt_tokens", 0),
                 "candidatesTokenCount": u.get("completion_tokens", 0),
                 "cachedContentTokenCount": (u.get("prompt_tokens_details") or {}
                                             ).get("cached_tokens", 0)}
        self.usage_log.append({"model": self.model, "latency_s": round(latency, 2), **usage})
        return ModelTurn((msg.get("content") or "").strip(), calls, self.model, latency, usage)


class FailoverConversation:
    """Primary provider first; on an outright failure, the rest of the call goes to
    the backup, which is given the whole conversation so far."""

    def __init__(self, system: str, tools: list[dict], primary, backup_factory):
        self.system, self.tools = system, tools
        self.primary, self.backup_factory = primary, backup_factory
        self.active = primary
        self.failed_over: str | None = None        # the primary's error, once failed over
        self._log: list[tuple[str, object]] = []   # provider-neutral history

    @property
    def usage_log(self) -> list[dict]:
        log = list(self.primary.usage_log)
        if self.active is not self.primary:
            log += self.active.usage_log
        return log

    def add_user(self, text: str) -> None:
        self._log.append(("user", text))
        self.active.add_user(text)

    def add_tool_results(self, results) -> None:
        self._log.append(("tools", results))
        self.active.add_tool_results(results)

    def discard_last(self) -> None:
        self.active.discard_last()
        if self._log and self._log[-1][0] == "model":
            self._log.pop()

    def step(self) -> ModelTurn:
        try:
            turn = self.active.step()
        except LLMError as e:
            if self.active is not self.primary:
                raise
            self._switch(str(e))
            turn = self.active.step()
        self._log.append(("model", turn))
        return turn

    def _switch(self, reason: str) -> None:
        backup = self.backup_factory(self.system, self.tools)
        for kind, item in self._log:
            if kind == "user":
                backup.add_user(item)
            elif kind == "model":
                backup.add_model_turn(item)
            else:
                backup.add_tool_results(item)
        self.primary.usage_log.append({"model": "failover", "failed": f"to backup: {reason}"[:40],
                                       "latency_s": 0.0})
        self.active, self.failed_over = backup, reason


def make_conversation(system: str, tools: list[dict]):
    """The conversation for one call, from the keys in .env: Gemini with OpenAI as
    backup when both keys are set, otherwise whichever one is."""
    load_env()
    have_gemini = bool(os.environ.get("GEMINI_API_KEY"))
    backup = backup_provider()
    if not backup:
        return GeminiConversation(system, tools)
    if not have_gemini or os.environ.get("LLM_PRIMARY", "gemini").lower() in (
            "openai", "groq", "backup"):
        return OpenAIConversation(system, tools, backup)
    # With a backup available, give up on Gemini sooner: a voice turn can't wait 10 s.
    return FailoverConversation(system, tools, GeminiConversation(system, tools, turn_budget_s=4.0),
                                OpenAIConversation)
