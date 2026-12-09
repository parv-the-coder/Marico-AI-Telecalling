"""OpenAI backup provider and Gemini -> OpenAI failover (offline: fake HTTP)."""
import io
import json
import urllib.error

import pytest

from marico_agent import llm_failover as lf
from marico_agent.llm import GeminiConversation, LLMError, ModelTurn, ToolCall
from marico_agent.tools import DECLARATIONS


class FakeOpenAI:
    """Stands in for urllib.request.urlopen: records requests, replays responses.
    A response is a dict (the JSON body) or an int (an HTTP error code)."""

    def __init__(self, responses):
        self.responses, self.requests = list(responses), []

    def __call__(self, req, timeout=None):
        assert "urllib" not in req.get_header("User-agent")     # Groq's CDN blocks it
        self.requests.append(json.loads(req.data))
        r = self.responses.pop(0)
        if isinstance(r, int):
            raise urllib.error.HTTPError(req.full_url, r, "err", {}, io.BytesIO(b"{}"))
        return io.BytesIO(json.dumps(r).encode())


def reply(text=None, calls=()):
    msg = {"role": "assistant", "content": text}
    if calls:
        msg["tool_calls"] = [{"id": f"call_{i}", "type": "function",
                              "function": {"name": n, "arguments": json.dumps(a)}}
                             for i, (n, a) in enumerate(calls)]
    return {"choices": [{"message": msg}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10}}


@pytest.fixture()
def openai_env(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.delenv("LLM_BACKUP", raising=False)
    monkeypatch.setattr(lf.time, "sleep", lambda s: None)

    def install(responses):
        fake = FakeOpenAI(responses)
        monkeypatch.setattr(lf.urllib.request, "urlopen", fake)
        return fake
    return install


def test_openai_tool_round_trip(openai_env):
    fake = openai_env([reply(calls=[("set_item", {"sku": "P001", "quantity": 10})]),
                       reply("Parachute 500 ml ke 10 add kar diye.")])
    c = lf.OpenAIConversation("sys", DECLARATIONS)
    c.add_user("Parachute 500 ml ke 10")
    t1 = c.step()
    assert t1.tool_calls[0].name == "set_item" and t1.tool_calls[0].args["quantity"] == 10
    c.add_tool_results([(t1.tool_calls[0], {"ok": True})])
    assert c.step().text.startswith("Parachute")
    sent = fake.requests[1]
    assert sent["tools"][0]["type"] == "function" and sent["tools"][0]["function"]["name"]
    tool_msg = sent["messages"][-1]
    assert tool_msg["role"] == "tool" and tool_msg["tool_call_id"] == "call_0"
    assert c.usage_log[0]["promptTokenCount"] == 100


def test_openai_retries_overload_then_gives_up(openai_env):
    openai_env([503, reply("ok")])
    c = lf.OpenAIConversation("sys", DECLARATIONS)
    c.add_user("hi")
    assert c.step().text == "ok" and c.usage_log[0]["failed"].startswith("HTTP 503")
    openai_env([401])                                  # bad key: not retried
    with pytest.raises(LLMError):
        c.step()


class DeadGemini:
    """A primary that answered once, then failed (e.g. daily quota used up)."""

    def __init__(self, turns):
        self.turns, self.usage_log, self.contents = list(turns), [], []

    def add_user(self, text):
        pass

    def add_tool_results(self, results):
        pass

    def discard_last(self):
        pass

    def step(self):
        if not self.turns:
            raise LLMError("Daily free-tier quota is used up")
        return self.turns.pop(0)


def test_failover_replays_the_call_into_openai(openai_env):
    fake = openai_env([reply("Parachute 500 ml ke 10. Confirm karoon?"), reply("Dhanyavaad!")])
    gemini_call = ToolCall("set_item", {"sku": "P001", "quantity": 10})      # Gemini: no id
    primary = DeadGemini([ModelTurn("", [gemini_call], "gemini", 0.1)])
    conv = lf.FailoverConversation("sys", DECLARATIONS, primary, lf.OpenAIConversation)
    conv.add_user("Parachute 500 ml ke 10")
    turn = conv.step()                                   # still Gemini
    conv.add_tool_results([(turn.tool_calls[0], {"ok": True})])
    assert conv.step().text.endswith("Confirm karoon?")  # Gemini dies: OpenAI takes over
    msgs = fake.requests[0]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "tool"]
    assert msgs[2]["tool_calls"][0]["id"] == msgs[3]["tool_call_id"]       # ids paired
    conv.add_user("haan")
    assert conv.step().text == "Dhanyavaad!"             # and stays on OpenAI
    assert conv.failed_over and any(u["model"] == "failover" for u in conv.usage_log)


def test_make_conversation_picks_from_keys(monkeypatch):
    monkeypatch.setattr(lf, "load_env", lambda: None)
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_PRIMARY", raising=False)
    monkeypatch.delenv("LLM_BACKUP", raising=False)
    assert isinstance(lf.make_conversation("s", DECLARATIONS), GeminiConversation)
    monkeypatch.setenv("OPENAI_API_KEY", "o")
    both = lf.make_conversation("s", DECLARATIONS)
    assert isinstance(both, lf.FailoverConversation) and both.primary.turn_budget_s == 4.0
    monkeypatch.setenv("LLM_PRIMARY", "backup")
    assert isinstance(lf.make_conversation("s", DECLARATIONS), lf.OpenAIConversation)
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.delenv("LLM_PRIMARY")
    assert isinstance(lf.make_conversation("s", DECLARATIONS), lf.OpenAIConversation)


def test_groq_is_opt_in(monkeypatch):
    monkeypatch.setattr(lf, "load_env", lambda: None)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BACKUP", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "q")
    assert lf.backup_provider() is None                  # a key alone doesn't enable it
    monkeypatch.setenv("LLM_BACKUP", "groq")
    p = lf.backup_provider()
    assert p["name"] == "groq" and p["url"].startswith("https://api.groq.com")
    assert lf.OpenAIConversation("s", DECLARATIONS).url.endswith("/openai/v1/chat/completions")
