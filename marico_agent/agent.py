"""The conversational agent: one instance per call.

Text in, text out. The voice layer (step 4) wraps this same class, so every
rule tested in text mode holds on the phone too.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta
from dataclasses import dataclass, field

from . import config
from .catalog import Catalog
from .data import Store
from .llm import LLMError
from .llm_failover import make_conversation
from .order import CallSession
from .prompt import build_system_prompt
from .recommender import call_brief
from .tools import DECLARATIONS, dispatch

MAX_TOOL_ROUNDS = 8
CALL_CONNECTED = "[Call connected. The retailer picked up and said: \"Hello?\"]"
# Some model replies write a tool call as text ("<call:default_api:...>") instead
# of a real function call; such a reply is discarded and the model asked again.
PSEUDO_CALL = re.compile(r"<\s*/?\s*call:|default_api[:.]|<tool_code>|```tool", re.I)
MAX_REPAIRS = 2

# Spoken when the LLM is unreachable, in the language of the call.
FALLBACK = {
    "Hindi": {"error": "Maaf kijiye ji, line saaf nahi hai. Main thodi der mein dobara call karti hoon.",
              "placed": "Dhanyavaad ji, aapka order confirm ho gaya hai. Distributor jald deliver karenge. Namaste!"},
    "English": {"error": "Sorry, the line is not clear. I'll call you back shortly.",
                "placed": "Thank you, your order is confirmed and the distributor will deliver it soon. Goodbye!"},
    "Tamil": {"error": "மன்னிக்கவும், லைன் சரியா இல்ல. கொஞ்ச நேரத்துல மறுபடியும் கூப்பிடுறேன்.",
              "placed": "நன்றி, உங்க order confirm ஆயிடுச்சு. Distributor சீக்கிரம் deliver பண்ணுவாங்க. வணக்கம்!"},
}


@dataclass
class AgentReply:
    text: str
    tool_events: list[dict] = field(default_factory=list)
    ended: bool = False
    latency_s: float = 0.0


class DoNotCallError(RuntimeError):
    pass


class TelecallAgent:
    def __init__(self, store: Store, catalog: Catalog, retailer_id: str,
                 conversation_factory=make_conversation, allow_dnc: bool = False):
        self.store = store
        self.brief = call_brief(store, catalog, retailer_id)
        if self.brief["do_not_call"] and not allow_dnc:
            raise DoNotCallError(f"{retailer_id} is flagged do-not-call; the call is not placed.")
        self.session = CallSession(store, catalog, retailer_id,
                                   language=self.brief["retailer"]["agent_language"])
        self.session.upsell = self.brief["cross_sell"] or self.brief["trade_up"]
        self.system_prompt = build_system_prompt(self.brief, store)
        self.llm = conversation_factory(self.system_prompt, DECLARATIONS)
        self.transcript: list[dict] = []
        self.channel = "text"                 # the voice server sets "voice"
        self.latencies: list[float] = []
        self.refusals: dict[str, int] = {}    # guardrail refusals by error code
        self.llm_errors = 0
        self.t_start = time.time()

    @property
    def ended(self) -> bool:
        return self.session.ended

    def start(self) -> AgentReply:
        """The retailer picks up; the agent speaks first."""
        return self._turn(CALL_CONNECTED, log_user=False)

    def respond(self, retailer_text: str) -> AgentReply:
        if self.ended:
            return AgentReply("", ended=True)
        return self._turn(retailer_text)

    # ------------------------------------------------------------------
    def _turn(self, user_text: str, log_user: bool = True) -> AgentReply:
        t0 = time.time()
        if log_user:
            self.transcript.append({"speaker": "retailer", "text": user_text})
            self.session.heard.append(user_text)
        self.llm.add_user(user_text)
        spoken, events = [], []
        repairs = 0
        for _ in range(MAX_TOOL_ROUNDS + MAX_REPAIRS):
            try:
                turn = self.llm.step()
            except LLMError as e:
                lines = FALLBACK.get(self.session.language, FALLBACK["English"])
                spoken.append(lines["placed"] if self.session.order_id else lines["error"])
                events.append({"tool": "llm_error", "result": str(e)[:300]})
                # The line just promised a call back: keep that promise and end
                # the call rather than repeating the apology on every turn.
                if not self.session.order_id:
                    due = (datetime.now() + timedelta(minutes=30)).isoformat(timespec="minutes")
                    self.session.create_task("CALLBACK", f"AI call cut short: model unavailable ({str(e)[:80]})", due)
                self.hang_up()
                break
            if turn.text and PSEUDO_CALL.search(turn.text) and repairs < MAX_REPAIRS:
                repairs += 1
                self.llm.discard_last()
                events.append({"tool": "repair", "result": {"ok": False,
                               "error": "tool_call_written_as_text", "text": turn.text[:200]}})
                continue
            if turn.text and PSEUDO_CALL.search(turn.text):      # still malformed: never speak it
                turn.text = re.sub(r"<[^>]*>", "", turn.text).strip()
            if turn.text:
                spoken.append(turn.text)
            if not turn.tool_calls:
                break
            results = []
            for call in turn.tool_calls:
                result = dispatch(self.session, call.name, call.args)
                events.append({"tool": call.name, "args": call.args, "result": result})
                results.append((call, result))
            self.llm.add_tool_results(results)
            if self.session.ended:
                # end_call ran: nothing more to ask the model. Speak its line, or
                # the standard goodbye if it gave none (saves a request per call).
                if not spoken and self.session.order_id:
                    spoken.append(FALLBACK.get(self.session.language, FALLBACK["English"])["placed"])
                if spoken:
                    break
        for e in events:
            if e["tool"] == "llm_error":
                self.llm_errors += 1
            elif isinstance(e["result"], dict) and e["result"].get("ok") is False:
                code = e["result"].get("error", "refused")
                self.refusals[code] = self.refusals.get(code, 0) + 1
        self.latencies.append(time.time() - t0)
        text = " ".join(spoken).strip()
        if text:
            self.transcript.append({"speaker": "agent", "text": text,
                                    "language": self.session.language})
            self.session.agent_said.append(text)
        # Nothing may follow a placed order on this call, so once the agent has
        # said its piece after confirm_order, the call is complete.
        placed_now = any(e["tool"] == "confirm_order" and e["result"].get("ok") for e in events)
        if placed_now and not self.ended:
            self.hang_up()
        elif self.ended:
            self.save_transcript()
        return AgentReply(text, events, self.ended, round(time.time() - t0, 2))

    def hang_up(self) -> str:
        """The line was cut (retailer hung up, or the model forgot end_call).

        Close the call with the outcome the facts support, never a guess:
        an order only if confirm_order succeeded, else the strongest task.
        """
        if self.ended:
            return self.session.outcome or ""
        if self.session.order_id:
            outcome = "ORDER_PLACED"
        else:
            types = {e.get("task_type") for e in self.session.events if e["event"] == "task"}
            outcome = next((o for t, o in [("DO_NOT_CALL", "DO_NOT_CALL"),
                                           ("WRONG_CONTACT", "WRONG_PERSON"),
                                           ("ESCALATION", "ESCALATED"),
                                           ("CALLBACK", "CALLBACK_SCHEDULED"),
                                           ("COMPLAINT", "COMPLAINT_LOGGED"),
                                           ("MARKET_INSIGHT", "NO_ORDER_INSIGHT")]
                            if t in types), "DROPPED")
        self.session.end_call(outcome, "closed on hang-up")
        self.save_transcript()
        return outcome

    def metrics(self) -> dict:
        b = self.brief
        lat = self.latencies or [0.0]
        return {
            "channel": self.channel,
            "turns": sum(1 for t in self.transcript if t["speaker"] == "retailer"),
            "duration_s": round(time.time() - self.t_start, 1),
            "avg_turn_latency_s": round(sum(lat) / len(lat), 2),
            "max_turn_latency_s": round(max(lat), 2),
            "expected_value_inr": b["expected_order_value_inr"],
            "cross_sell_sku": (b["cross_sell"] or {}).get("sku"),
            "trade_up_sku": (b["trade_up"] or {}).get("sku"),
            "guardrail_refusals": sum(self.refusals.values()),
            "refusal_types": self.refusals,
            "llm_errors": self.llm_errors,
            "identity_verified": self.session.identity_verified,
        }

    def save_transcript(self) -> str:
        self.store.update_call_summary(self.session.call_id, metrics=self.metrics())
        self.store.commit()
        path = config.DATA_DIR / "transcripts" / f"{self.session.call_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "call_id": self.session.call_id,
            "retailer_id": self.session.retailer_id,
            "outcome": self.session.outcome,
            "order_id": self.session.order_id,
            "languages": self.session.languages_used,
            "transcript": self.transcript,
            "events": self.session.events,
            "llm_usage": self.llm.usage_log,
        }, ensure_ascii=False, indent=2, default=str))
        return str(path)
