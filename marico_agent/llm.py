"""LLM provider layer.

The agent talks to a `Conversation`: add a user turn, step the model, feed
back tool results. Only this file knows the provider's wire format, so
swapping Gemini for another provider means adding one class here.

Gemini notes:
* Native REST `generateContent`, no SDK: one less dependency, and every
  request is easy to inspect.
* The model's content parts are stored back *verbatim* (they can carry
  thought signatures that Gemini 3 needs on the next turn).
* A rate limiter keeps each model under the free-tier 15 requests/min
  (GEMINI_RPM, default 14) and honours 429 retry delays. A model whose daily
  quota (500 requests) is spent is skipped until it resets, never waited on.
* Hedged requests: if Gemini has not answered in 3.5 s (or an attempt fails),
  a second attempt is launched and the first success wins; then fallback
  models. Failed attempts are logged in usage_log.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from collections import defaultdict, deque
import urllib.error
import urllib.request
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path

from . import config

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_MODELS = ["gemini-3.5-flash-lite", "gemini-flash-lite-latest"]


def load_env(path: Path = config.ROOT / ".env") -> None:
    """Minimal .env loader (no override of variables already set)."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if v.strip():
            os.environ.setdefault(k.strip(), v.strip())


@dataclass
class ToolCall:
    name: str
    args: dict
    id: str | None = None


@dataclass
class ModelTurn:
    text: str
    tool_calls: list[ToolCall]
    model: str
    latency_s: float
    usage: dict = field(default_factory=dict)


class LLMError(RuntimeError):
    pass


class RateLimiter:
    """Sliding-window requests-per-minute limit per model, shared by all calls
    in this process. The Gemini free tier allows 15 RPM per model; a 429 with a
    retry delay blocks that model until the delay has passed."""

    def __init__(self, rpm: int, window_s: float = 60.0):
        self.rpm = rpm
        self.window = window_s
        self.lock = threading.Lock()
        self.sent: dict[str, deque] = defaultdict(deque)
        self.blocked_until: dict[str, float] = defaultdict(float)

    def _wait_time(self, model: str, now: float) -> float:
        q = self.sent[model]
        while q and now - q[0] >= self.window:
            q.popleft()
        wait_quota = self.window - (now - q[0]) if len(q) >= self.rpm else 0.0
        return max(wait_quota, self.blocked_until[model] - now, 0.0)

    def available_now(self, model: str) -> bool:
        with self.lock:
            return self._wait_time(model, time.time()) == 0

    def acquire(self, model: str, max_wait: float = 45.0) -> bool:
        """Block until a request may be sent. False if that would take > max_wait."""
        deadline = time.time() + max_wait
        while True:
            with self.lock:
                now = time.time()
                w = self._wait_time(model, now)
                if w == 0:
                    self.sent[model].append(now)
                    return True
            if now + w > deadline:
                return False
            time.sleep(min(w, 2.0))

    def refund(self, model: str) -> None:
        """Give back the last slot: the request never reached the server."""
        with self.lock:
            if self.sent[model]:
                self.sent[model].pop()

    def block(self, model: str, seconds: float) -> None:
        with self.lock:
            self.blocked_until[model] = max(self.blocked_until[model], time.time() + seconds)


LIMITER = RateLimiter(int(os.environ.get("GEMINI_RPM", "14")))


def quota_key(model: str) -> str:
    """Google's 429s name per-model quotas (…PerProjectPerModel-FreeTier), so each
    model has its own bucket. Set GEMINI_SHARED_QUOTA=1 to pool them."""
    return "gemini-shared" if os.environ.get("GEMINI_SHARED_QUOTA", "0") == "1" else model


# Free tier: 500 requests/day per model. A model whose daily quota is spent is
# skipped until its reset time instead of being waited on (the reset can be 18 h away).
EXHAUSTED: dict[str, float] = {}

# Errors worth retrying within the same turn (server overload, timeouts, network).
TRANSIENT = ("HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504", "TimeoutError", "NetworkError")


def model_available(model: str) -> bool:
    return EXHAUSTED.get(model, 0) <= time.time()


class GeminiConversation:
    def __init__(self, system: str, tools: list[dict], models: list[str] | None = None,
                 api_key: str | None = None, timeout: float = 12.0, max_retries: int = 1,
                 hedge_after: float = 3.5, turn_budget_s: float = 10.0, max_attempts: int = 6):
        load_env()
        self.key = api_key or os.environ.get("GEMINI_API_KEY", "")
        if not self.key:
            raise LLMError("GEMINI_API_KEY is not set (put it in .env)")
        env_model = os.environ.get("GEMINI_MODEL")
        self.models = models or ([env_model] if env_model else []) + DEFAULT_MODELS
        self.system = system
        self.tools = tools
        self.timeout = timeout
        self.max_retries = max_retries
        self.hedge_after = hedge_after
        self.turn_budget_s = turn_budget_s      # keep retrying transient errors this long
        self.max_attempts = max_attempts
        self.contents: list[dict] = []
        self.usage_log: list[dict] = []
        self.pinned: str | None = None     # a call stays on the model that first answered

    def discard_last(self) -> None:
        """Drop the model's last reply (used to retry a malformed answer)."""
        if self.contents and self.contents[-1].get("role") == "model":
            self.contents.pop()

    # ---------------------------------------------------------- history
    def add_user(self, text: str) -> None:
        self.contents.append({"role": "user", "parts": [{"text": text}]})

    def add_tool_results(self, results: list[tuple[ToolCall, dict]]) -> None:
        parts = []
        for call, result in results:
            fr = {"name": call.name, "response": result}
            if call.id:
                fr["id"] = call.id
            parts.append({"functionResponse": fr})
        self.contents.append({"role": "user", "parts": parts})

    # ------------------------------------------------------------- call
    def _attempt(self, model: str, body: bytes) -> tuple[str, dict | None, str | None, float]:
        """One request. Returns (model, data, error, latency); never raises."""
        if not model_available(model):
            return model, None, "daily_quota_exhausted", 0.0
        if not LIMITER.acquire(quota_key(model)):
            return model, None, "quota_wait_too_long", 0.0
        t0 = time.time()
        req = urllib.request.Request(
            GEMINI_URL.format(model=model), data=body,
            headers={"x-goog-api-key": self.key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return model, json.load(r), None, time.time() - t0
        except urllib.error.HTTPError as e:
            body_txt = e.read().decode(errors="replace")
            if e.code == 429:                        # honour Google's retry delay
                m = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"', body_txt)
                delay = float(m.group(1)) if m else 30.0
                if "PerDay" in body_txt or delay > 120:
                    EXHAUSTED[model] = time.time() + delay
                    quota = re.findall(r'"quotaId":\s*"([^"]+)"', body_txt)
                    print(f"[llm] {model} quota hit {quota or ''} retry in {delay:.0f}s",
                          file=sys.stderr)
                    return model, None, "daily_quota_exhausted", time.time() - t0
                LIMITER.block(quota_key(model), delay)
            err = f"HTTP {e.code} {body_txt[:200]}"
        except TimeoutError:
            err = "TimeoutError"
        except (urllib.error.URLError, OSError) as e:
            # connection never made (network down, DNS): not a quota hit
            LIMITER.refund(quota_key(model))
            time.sleep(1.0)
            err = f"NetworkError: {getattr(e, 'reason', e)}"[:120]
        return model, None, err, time.time() - t0

    def step(self) -> ModelTurn:
        """Hedged call: if no answer within `hedge_after` s, or a request fails,
        launch the next attempt (primary model again, then the fallbacks) and take
        whichever succeeds first. Free-tier tail latency is the main risk for a
        voice call; this costs extra quota only on slow turns."""
        body = json.dumps({
            "systemInstruction": {"parts": [{"text": self.system}]},
            "contents": self.contents,
            "tools": [{"functionDeclarations": self.tools}],
            "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}},
            "generationConfig": {"maxOutputTokens": 1024},
        }).encode()
        # Mixing models inside one call produced malformed replies (tool calls
        # written as text), so a call stays on the first model that answered;
        # the fallback is used only after the primary has failed outright.
        live = [m for m in self.models if model_available(m)]
        if not live:
            raise LLMError("Daily free-tier quota is used up for every configured model "
                           "(resets at midnight US Pacific time).")
        primary = self.pinned if self.pinned in live else live[0]
        plan = [primary] * (self.max_retries + 1) + [m for m in live if m != primary]
        errors: list[str] = []
        pool = ThreadPoolExecutor(max_workers=self.max_attempts + 1)
        pending, launched, t_start = set(), 0, time.time()
        try:
            while launched < len(plan) or pending:
                if launched < len(plan) and (not pending or launched == 0):
                    if errors and not pending:      # retry after a failure: back off first
                        self._backoff(len(errors))
                    pending.add(pool.submit(self._attempt, plan[launched], body))
                    launched += 1
                done, pending = wait(pending, timeout=self.hedge_after,
                                     return_when=FIRST_COMPLETED)
                if not done:
                    # slow: hedge, but only with spare quota (a hedge that has to
                    # wait for quota is no faster than waiting for the first)
                    if launched < len(plan) and LIMITER.available_now(quota_key(plan[launched])):
                        pending.add(pool.submit(self._attempt, plan[launched], body))
                        launched += 1
                    continue
                for f in done:
                    model, data, err, latency = f.result()
                    if data is not None:
                        self.pinned = self.pinned or model
                        return self._parse(model, data, latency)
                    errors.append(f"{model}: {err}")
                    self.usage_log.append({"model": model, "failed": err[:40],
                                           "latency_s": round(latency, 2)})
                    # Overload spikes (503 "high demand") pass in seconds: keep trying,
                    # alternating models, while the turn budget lasts.
                    if (err.startswith(TRANSIENT) and launched == len(plan)
                            and len(plan) < self.max_attempts
                            and time.time() - t_start < self.turn_budget_s):
                        plan.append(live[len(plan) % len(live)])
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        raise LLMError("All attempts failed: " + " | ".join(errors[-4:]))

    @staticmethod
    def _backoff(failures: int) -> None:
        time.sleep(min(0.4 * 2 ** (failures - 1), 2.0))

    def _parse(self, model: str, data: dict, latency: float) -> ModelTurn:
        cands = data.get("candidates") or []
        if not cands or "content" not in cands[0]:
            reason = (cands[0].get("finishReason") if cands else
                      data.get("promptFeedback", {}).get("blockReason"))
            raise LLMError(f"{model} returned no content (reason: {reason})")
        content = cands[0]["content"]
        content.setdefault("role", "model")
        self.contents.append(content)           # verbatim, keeps thought signatures
        text_parts, calls = [], []
        for p in content.get("parts", []):
            if "functionCall" in p:
                fc = p["functionCall"]
                calls.append(ToolCall(fc["name"], fc.get("args", {}) or {}, fc.get("id")))
            elif "text" in p and not p.get("thought"):
                text_parts.append(p["text"])
        usage = data.get("usageMetadata", {})
        self.usage_log.append({"model": model, "latency_s": round(latency, 2), **usage})
        return ModelTurn("".join(text_parts).strip(), calls, model, latency, usage)
