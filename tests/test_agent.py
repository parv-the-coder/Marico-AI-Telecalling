"""Agent-loop and LLM-layer tests that need no network or API quota."""
import time

import pytest

from marico_agent import Catalog, Store, build_database
from marico_agent.agent import DoNotCallError, TelecallAgent
from marico_agent.llm import GeminiConversation, LLMError, ModelTurn, ToolCall


@pytest.fixture()
def env(tmp_path):
    store = Store(build_database(tmp_path / "test.db"))
    return store, Catalog(store.products)


# ------------------------------------------------------------- hedging
def _conv(monkeypatch, behaviour):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    c = GeminiConversation("sys", [], models=["primary", "fallback"], hedge_after=0.2)
    calls = []

    def fake_attempt(model, body):
        calls.append(model)
        delay, ok = behaviour[len(calls) - 1]
        time.sleep(delay)
        if not ok:
            return model, None, "HTTP 503", delay
        return model, {"candidates": [{"content": {"parts": [{"text": f"hi from {model}"}]}}]}, None, delay

    monkeypatch.setattr(c, "_attempt", fake_attempt)
    return c, calls


def test_slow_request_is_hedged(monkeypatch):
    c, calls = _conv(monkeypatch, [(1.5, True), (0.05, True), (0.05, True)])
    t0 = time.time()
    turn = c.step()
    assert time.time() - t0 < 1.0 and turn.text == "hi from primary" and len(calls) >= 2


def test_failure_falls_back(monkeypatch):
    c, calls = _conv(monkeypatch, [(0.01, False), (0.01, False), (0.01, True)])
    assert c.step().text == "hi from fallback"
    assert calls == ["primary", "primary", "fallback"]


def test_overload_spike_is_ridden_out_with_backoff(monkeypatch):
    """503 'high demand' on both models: keep retrying (alternating) within the budget."""
    c, calls = _conv(monkeypatch, [(0.01, False)] * 4 + [(0.01, True)])
    waits = []
    monkeypatch.setattr(c, "_backoff", lambda n: waits.append(n))
    assert c.step().text.startswith("hi from")
    assert len(calls) == 5 and set(calls) == {"primary", "fallback"} and waits == [1, 2, 3, 4]


def test_persistent_outage_gives_up_after_max_attempts(monkeypatch):
    c, calls = _conv(monkeypatch, [(0.01, False)] * 10)
    monkeypatch.setattr(c, "_backoff", lambda n: None)
    with pytest.raises(LLMError):
        c.step()
    assert len(calls) == c.max_attempts


# ---------------------------------------------------------- agent loop
class ScriptedConversation:
    """Stands in for the LLM: replays a fixed list of model turns."""
    script: list[ModelTurn] = []

    def __init__(self, system, tools):
        self.turns = list(type(self).script)
        self.usage_log, self.tool_results = [], []

    def add_user(self, text):
        pass

    def add_tool_results(self, results):
        self.tool_results.append(results)

    def step(self):
        return self.turns.pop(0)

    def discard_last(self):
        pass


def T(text="", *calls):
    return ModelTurn(text, [ToolCall(n, a) for n, a in calls], "fake", 0.0)


def test_scripted_order_flow(env, monkeypatch, tmp_path):
    monkeypatch.setattr("marico_agent.config.DATA_DIR", tmp_path)
    store, catalog = env
    ScriptedConversation.script = [
        T("Namaste, kya main Modern Kirana Store se baat kar rahi hoon?"),
        T("", ("verify_identity", {"confirmed": True}), ("set_item", {"sku": "P001", "quantity": 10,
                                                      "said": "Parachute 500 ml ke 10 de do"})),
        T("", ("read_back_order", {})),                     # refused once: cross-sell first
        T("Parachute Hair Cream 100 g ke 5 piece trial ke liye rakh doon?"),
        T("", ("read_back_order", {})),
        T("Parachute 500 ml ke 10 piece, total 1760 rupaye. Confirm karoon?"),
        T("", ("confirm_order", {"retailer_said": "haan"})),
        T("Dhanyavaad ji!"),          # forgets end_call: the agent must close the call itself
    ]
    agent = TelecallAgent(store, catalog, "R002", conversation_factory=ScriptedConversation)
    agent.start()
    first = agent.respond("haan, Parachute 500 ml ke 10 de do")
    assert [e["result"].get("error") for e in first.tool_events
            if e["tool"] == "read_back_order"] == ["cross_sell_first"]
    agent.respond("nahi, bas")
    reply = agent.respond("haan confirm")
    assert reply.ended and agent.session.outcome == "ORDER_PLACED"
    assert store.con.execute("select count(*) from orders").fetchone()[0] == 1


def test_model_cannot_skip_read_back(env, monkeypatch, tmp_path):
    monkeypatch.setattr("marico_agent.config.DATA_DIR", tmp_path)
    store, catalog = env
    ScriptedConversation.script = [
        T("Namaste"),
        T("", ("set_item", {"sku": "P001", "quantity": 10, "said": "Parachute 500 ml 10"}),
          ("confirm_order", {"retailer_said": "ok"})),
        T("Theek hai."),
    ]
    agent = TelecallAgent(store, catalog, "R002", conversation_factory=ScriptedConversation)
    agent.start()
    reply = agent.respond("10 bhej do")
    errors = [e["result"].get("error") for e in reply.tool_events]
    assert "read_back_required" in errors and agent.session.order_id is None


def test_dnc_retailer_is_not_called(env):
    store, catalog = env
    with pytest.raises(DoNotCallError):
        TelecallAgent(store, catalog, "R001", conversation_factory=ScriptedConversation)


# ---------------------------------------------------------- rate limiter
def test_rate_limiter_spaces_requests():
    from marico_agent.llm import RateLimiter
    lim = RateLimiter(rpm=2, window_s=0.5)
    t0 = time.time()
    for _ in range(3):
        lim.acquire("m")
    assert 0.45 <= time.time() - t0 < 1.5          # third request waited for the window
    lim.block("m", 0.3)
    assert not lim.available_now("m")


def test_tool_call_written_as_text_is_retried(env, monkeypatch, tmp_path):
    monkeypatch.setattr("marico_agent.config.DATA_DIR", tmp_path)
    store, catalog = env
    ScriptedConversation.script = [
        T("Namaste"),
        T('<call:default_api:verify_identity confirmed={true} />Kya do minute hain?'),
        T("", ("verify_identity", {"confirmed": True})),
        T("Kya do minute hain?"),
    ]
    agent = TelecallAgent(store, catalog, "R002", conversation_factory=ScriptedConversation)
    agent.start()
    reply = agent.respond("haan main hi hoon")
    assert reply.text == "Kya do minute hain?" and "<call" not in reply.text
    assert agent.session.identity_verified


def test_exhausted_model_is_skipped_not_waited_on(monkeypatch):
    from marico_agent import llm
    from marico_agent.llm import LLMError
    c, calls = _conv(monkeypatch, [(0.01, True)])
    monkeypatch.setitem(llm.EXHAUSTED, "primary", time.time() + 3600)
    t0 = time.time()
    assert c.step().text == "hi from fallback" and calls == ["fallback"]
    assert time.time() - t0 < 1
    monkeypatch.setitem(llm.EXHAUSTED, "fallback", time.time() + 3600)
    with pytest.raises(LLMError):
        c.step()


class FailingConversation(ScriptedConversation):
    def step(self):
        from marico_agent.llm import LLMError
        raise LLMError("All attempts failed: overloaded")


def test_model_outage_ends_call_with_callback(env, monkeypatch, tmp_path):
    monkeypatch.setattr("marico_agent.config.DATA_DIR", tmp_path)
    store, catalog = env
    agent = TelecallAgent(store, catalog, "R002", conversation_factory=FailingConversation)
    reply = agent.start()
    assert reply.ended and "dobara call" in reply.text
    assert agent.session.outcome == "CALLBACK_SCHEDULED"
    assert any(e.get("task_type") == "CALLBACK" for e in agent.session.events)


def test_brief_gives_exact_tamil_shop_name(env):
    from marico_agent.prompt import tamil_shop_name
    store, catalog = env
    names = [r["Retailer_Name"] for r in store.con.execute("SELECT Retailer_Name FROM retailers")]
    assert all(tamil_shop_name(n) for n in names)                   # every shop covered
    agent = TelecallAgent(store, catalog, "R031", conversation_factory=ScriptedConversation)
    assert "Shop name in Tamil (use exactly this in Tamil): முகமது கிரானா ஸ்டோர்" \
        in agent.system_prompt
    assert tamil_shop_name("Unknown Shop") is None                  # falls back to English letters


def test_no_model_request_after_end_call(env, monkeypatch, tmp_path):
    """After confirm_order + end_call, the call is over: the agent must not ask the
    model for more (on the free tier that request was hitting the rate limit)."""
    monkeypatch.setattr("marico_agent.config.DATA_DIR", tmp_path)
    store, catalog = env
    ScriptedConversation.script = [
        T("Namaste"),
        T("", ("set_item", {"sku": "P016", "quantity": 5, "said": "Parachute Hair Cream 100 g 5"}),
          ("read_back_order", {})),
        T("Hair Cream 100 g ke 5. Confirm?"),
        T("", ("confirm_order", {"retailer_said": "haan"}),
          ("end_call", {"outcome": "ORDER_PLACED", "note": "done"})),
    ]                                   # nothing after: one more step() would raise IndexError
    agent = TelecallAgent(store, catalog, "R002", conversation_factory=ScriptedConversation)
    agent.start()
    agent.respond("Parachute Hair Cream 100 g 5 de do")
    reply = agent.respond("haan")
    assert reply.ended and agent.session.outcome == "ORDER_PLACED" and "Dhanyavaad" in reply.text
