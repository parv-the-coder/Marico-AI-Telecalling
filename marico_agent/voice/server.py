"""Voice call server: browser <-> WebSocket <-> STT -> agent -> TTS.

    .venv/bin/python -m marico_agent.voice.server        # then open http://localhost:8000

Speech modes (chosen per call in the UI):
  sarvam   the browser sends each utterance as 16 kHz WAV; Sarvam transcribes it,
           the agent replies, and Sarvam speaks the reply (needs SARVAM_API_KEY)
  browser  Chrome's built-in recognition and voices; the server exchanges text only
           (free, no key; weaker on Hinglish and Tamil)
  text     typed conversation, no audio

Every turn sends the UI what the agent did (tool calls, guardrail refusals, the
live order), so a demo shows the business logic, not only the conversation.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import time
from pathlib import Path
from typing import Awaitable, Callable

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse

from .. import open_store
from ..dashboard import db_for, plan_view, sources, summary
from ..distributor import DistributorClient, dms_app, sync_pending
from ..quality import report as quality_report
from ..agent import AgentReply, DoNotCallError, TelecallAgent
from ..llm import load_env
from ..llm_failover import backup_provider, make_conversation
from ..recommender import agent_language, call_plan
from .speech import SarvamSpeech, SpeechError, language_of

STATIC = Path(__file__).parent / "static"
FILLER_AFTER_S = 1.6
FILLERS = {"Hindi": "Ji, ek second.", "Tamil": "சரி, ஒரு நிமிஷம்.", "English": "Sure, one moment."}
REPEAT = {"Hindi": "Maaf kijiye ji, aapki awaaz saaf nahi aayi. Ek baar phir boliye?",
          "Tamil": "மன்னிக்கவும், சரியா கேக்கல. இன்னொரு தடவை சொல்லுங்க?",
          "English": "Sorry, I didn't catch that. Could you say it again?"}

Send = Callable[[dict], Awaitable[None]]


def _event_view(e: dict) -> dict:
    """Compact, human-readable tool event for the UI's trace panel."""
    a, r = e.get("args") or {}, e.get("result")
    ok = r.get("ok", True) if isinstance(r, dict) else False
    tool = e["tool"]
    if tool == "set_item":
        what = f"{a.get('sku')} × {a.get('quantity'):g} {a.get('unit') or 'piece'}" \
            if isinstance(a.get("quantity"), (int, float)) else str(a)
    elif tool == "find_product":
        what = f"'{a.get('query')}' {a.get('pack_size') or ''}".strip()
    elif tool == "create_task":
        what = f"{a.get('task_type')}: {a.get('details', '')[:60]}"
    elif tool in ("switch_language", "end_call", "verify_identity"):
        what = ", ".join(f"{v}" for v in a.values())
    else:
        what = ""
    detail = ""
    if isinstance(r, dict):
        detail = r.get("error") or r.get("status") or (r.get("line") or {}).get("product", "")
        if tool == "set_item" and ok:
            detail = f"added → {r['line']['quantity']} {r['line']['selling_unit']}"
        if r.get("warning"):
            detail += " (warning: unusual quantity)"
    return {"tool": tool, "what": what, "ok": ok, "detail": detail}


def brief_view(brief: dict) -> dict:
    r = brief["retailer"]
    return {
        "retailer": {k: r[k] for k in ("id", "name", "city", "outlet_type", "segment",
                                       "preferred_language", "agent_language", "distributor_id",
                                       "typical_order_value_inr", "calling_window")},
        "basket": [{"product": f"{b['product']} {b['pack_size']}", "last": b["last_qty"],
                    "suggest": b["suggested_qty"], "stock": b["available_units"],
                    "why": b["reason"]} for b in brief["basket"]],
        "unavailable": [f"{u['product']} {u['pack_size']}" for u in brief["due_but_unavailable"]],
        "cross_sell": brief["cross_sell"] and {
            "product": f"{brief['cross_sell']['product']} {brief['cross_sell']['pack_size']}",
            "qty": brief["cross_sell"]["trial_qty"], "why": brief["cross_sell"]["reason"]},
        "trade_up": brief["trade_up"] and {
            "product": f"{brief['trade_up']['product']} {brief['trade_up']['pack_size']}",
            "qty": brief["trade_up"]["trial_qty"], "why": brief["trade_up"]["reason"]},
        "open_issues": [f"{t['task_type']}: {t['details']}" for t in brief["open_issues"]],
        "expected_value": brief["expected_order_value_inr"],
    }


class CallHandler:
    """One phone call. Turns are processed one at a time."""

    def __init__(self, store, catalog, retailer_id: str, mode: str, send: Send,
                 speech=None, conversation_factory=make_conversation, after_order=None):
        self.store, self.catalog, self.retailer_id = store, catalog, retailer_id
        self.mode = mode
        self.send = send
        self.speech = speech if mode == "sarvam" else None
        self.factory = conversation_factory
        self.agent: TelecallAgent | None = None
        self.lock = asyncio.Lock()
        self._filler_audio: dict[str, str] = {}
        self.after_order = after_order          # async (order_id) -> sync result for the UI

    @property
    def language(self) -> str:
        return self.agent.session.language if self.agent else "English"

    async def start(self) -> bool:
        try:
            self.agent = await asyncio.to_thread(
                TelecallAgent, self.store, self.catalog, self.retailer_id,
                conversation_factory=self.factory)
        except DoNotCallError as e:
            await self.send({"type": "error", "fatal": True, "message": str(e)})
            return False
        self.agent.channel = "text" if self.mode == "text" else f"voice-{self.mode}"
        await self.send({"type": "brief", "call_id": self.agent.session.call_id,
                         "mode": self.mode, **brief_view(self.agent.brief)})
        await self.send({"type": "status", "stage": "thinking"})
        reply = await asyncio.to_thread(self.agent.start)
        await self._deliver(reply, timing={"agent_s": reply.latency_s})
        return True

    # ---------------------------------------------------------------- input
    async def on_audio(self, wav: bytes) -> None:
        if not self.speech or not self.agent or self.agent.ended:
            return
        async with self.lock:
            await self.send({"type": "status", "stage": "transcribing"})
            try:
                tr = await asyncio.to_thread(self.speech.transcribe, wav, self.language)
            except SpeechError as e:
                await self.send({"type": "error", "message": str(e)})
                return
            if not tr.text:
                await self._say(REPEAT.get(self.language, REPEAT["English"]))
                return
            await self._turn(tr.text, stt_s=tr.latency_s,
                             heard_language=language_of(tr.language_code))

    async def on_text(self, text: str) -> None:
        text = (text or "").strip()
        if not text or not self.agent or self.agent.ended:
            return
        async with self.lock:
            await self._turn(text)

    async def hang_up(self) -> None:
        if self.agent and not self.agent.ended:
            await asyncio.to_thread(self.agent.hang_up)
            await self._send_end()

    # ---------------------------------------------------------------- turns
    async def _turn(self, text: str, stt_s: float | None = None,
                    heard_language: str | None = None) -> None:
        await self.send({"type": "transcript", "text": text, "language": heard_language})
        await self.send({"type": "status", "stage": "thinking"})
        t0 = time.time()
        task = asyncio.create_task(asyncio.to_thread(self.agent.respond, text))
        try:
            reply = await asyncio.wait_for(asyncio.shield(task), FILLER_AFTER_S)
        except asyncio.TimeoutError:
            await self._filler()
            reply = await task
        await self._deliver(reply, timing={"stt_s": stt_s, "agent_s": round(time.time() - t0, 2)})

    async def _deliver(self, reply: AgentReply, timing: dict) -> None:
        audio, tts_s = None, None
        if reply.text and self.speech:
            t0 = time.time()
            try:
                wav = await asyncio.to_thread(self.speech.synthesize, reply.text, self.language)
                audio = base64.b64encode(wav).decode()
            except SpeechError as e:
                await self.send({"type": "error", "message": str(e)})
            tts_s = round(time.time() - t0, 2)
        await self.send({"type": "agent", "text": reply.text, "language": self.language,
                         "audio": audio, "timing": {**timing, "tts_s": tts_s}})
        await self.send({"type": "state", "language": self.language,
                         "cart": self.agent.session.cart(),
                         "events": [_event_view(e) for e in reply.tool_events]})
        if reply.ended:
            await self._send_end()
        else:
            await self.send({"type": "status", "stage": "listening"})

    async def _say(self, text: str) -> None:
        """Speak a fixed line (no LLM call)."""
        await self._deliver(AgentReply(text), timing={})

    async def _filler(self) -> None:
        lang = self.language
        text = FILLERS.get(lang, FILLERS["English"])
        audio = None
        if self.speech:
            if lang not in self._filler_audio:
                try:
                    wav = await asyncio.to_thread(self.speech.synthesize, text, lang)
                    self._filler_audio[lang] = base64.b64encode(wav).decode()
                except SpeechError:
                    self._filler_audio[lang] = ""
            audio = self._filler_audio[lang] or None
        await self.send({"type": "filler", "text": text, "language": lang, "audio": audio})

    async def _send_end(self) -> None:
        s = self.agent.session
        order = None
        if s.order_id:
            row = self.store.con.execute("SELECT record_json FROM orders WHERE order_id=?",
                                         (s.order_id,)).fetchone()
            order = json.loads(row[0]) if row else None
        await self.send({"type": "ended", "outcome": s.outcome, "order": order,
                         "tasks": [e for e in s.events if e["event"] == "task"]})
        if s.order_id and self.after_order:
            try:
                res = await self.after_order(s.order_id)
            except Exception as e:                     # the outbox keeps it; the worker retries
                res = {"order_id": s.order_id, "status": "PENDING", "last_error": str(e)}
            await self.send({"type": "sync", **(res or {"order_id": s.order_id, "status": "PENDING"})})


# ---------------------------------------------------------------- web app
def create_app(conversation_factory=make_conversation, speech_factory=SarvamSpeech,
               store=None, catalog=None, dms_client: DistributorClient | None = None,
               sync_every_s: float | None = 15) -> FastAPI:
    """sync_every_s: how often the outbox worker retries orders (None: only after calls)."""
    load_env()
    if store is None:
        store, catalog = open_store()
    client = dms_client or DistributorClient()
    db_path = store.db_path

    async def push(order_id: str | None = None) -> list[dict]:
        return await asyncio.to_thread(sync_pending, db_path, client, only=order_id)

    async def after_order(order_id: str) -> dict | None:
        done = await push(order_id)
        if done:
            return done[0]
        # The background worker may already have pushed it: report the real state.
        row = store.con.execute(
            "SELECT order_id, distributor_id, status, attempts, dms_ref, expected_delivery, "
            "last_error FROM order_sync WHERE order_id=?", (order_id,)).fetchone()
        return dict(row) if row else None

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        task = None
        if sync_every_s:
            async def loop():
                while True:
                    await asyncio.sleep(sync_every_s)
                    try:
                        await push()
                    except Exception as e:             # never let the worker die
                        print("order sync:", e)
            task = asyncio.create_task(loop())
        yield
        if task:
            task.cancel()

    app = FastAPI(title="Marico AI telecaller", lifespan=lifespan)
    app.mount("/dms", dms_app())

    @app.get("/dashboard")
    def dashboard_page():
        return FileResponse(STATIC / "dashboard.html")

    @app.get("/api/dashboard/sources")
    def dashboard_sources():
        return sources()

    @app.get("/api/dashboard")
    def dashboard(source: str = "live"):
        try:
            path = db_path if source == "live" else db_for(source)
        except (ValueError, FileNotFoundError):
            return JSONResponse({"error": f"unknown source {source}"}, 404)
        return JSONResponse(json.loads(json.dumps(summary(path), default=str)))

    @app.get("/api/plan")
    def plan():
        return JSONResponse(json.loads(json.dumps(plan_view(store, catalog), default=float)))

    @app.get("/api/quality")
    def quality():
        return JSONResponse(json.loads(json.dumps(quality_report(store), default=str)))

    @app.post("/api/sync")
    async def sync_now():
        return await push()

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/config")
    def cfg():
        return {"sarvam": bool(os.environ.get("SARVAM_API_KEY")),
                "gemini": bool(os.environ.get("GEMINI_API_KEY")),
                "backup": (backup_provider() or {}).get("name")}

    @app.get("/api/retailers")
    def retailers():
        plan = call_plan(store, catalog)
        rows = []
        for r in plan.to_dict("records"):
            info = store.retailer(r["retailer_id"])
            rows.append({"id": r["retailer_id"], "name": info["Retailer_Name"],
                         "city": info["City"], "language": info["Preferred_Language"],
                         "agent_language": agent_language(info["Preferred_Language"]),
                         "call": bool(r["call"]), "priority": r["priority"],
                         "reason": r["reason"]})
        return JSONResponse(rows)

    @app.websocket("/ws/call")
    async def call(ws: WebSocket, retailer: str, mode: str = "sarvam"):
        await ws.accept()

        async def send(msg: dict) -> None:
            await ws.send_text(json.dumps(msg, ensure_ascii=False, default=str))

        speech = None
        if mode == "sarvam":
            try:
                speech = speech_factory()
            except SpeechError as e:
                await send({"type": "error", "fatal": True,
                            "message": f"{e}. Use 'Browser voice' or 'Text' mode instead."})
                await ws.close()
                return
        handler = CallHandler(store, catalog, retailer.upper(), mode, send, speech,
                              conversation_factory, after_order=after_order)
        if not await handler.start():
            await ws.close()
            return
        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("bytes"):
                    await handler.on_audio(msg["bytes"])
                elif msg.get("text"):
                    data = json.loads(msg["text"])
                    if data.get("type") == "text":
                        await handler.on_text(data.get("text", ""))
                    elif data.get("type") == "hangup":
                        await handler.hang_up()
                        break
                if handler.agent.ended:
                    break
        except WebSocketDisconnect:
            pass
        finally:
            if handler.agent and not handler.agent.ended:
                handler.agent.hang_up()       # line dropped: record the outcome
            try:
                await ws.close()
            except RuntimeError:
                pass

    return app


app = None


def main() -> None:
    import uvicorn
    port = int(os.environ.get("PORT", "8000"))
    print(f"Open http://localhost:{port}")
    uvicorn.run(create_app(), host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
