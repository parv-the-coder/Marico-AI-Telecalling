"""Voice server tests: WebSocket call flow with fake speech and a scripted LLM (offline)."""
import base64
import warnings

import pytest

warnings.filterwarnings("ignore", category=DeprecationWarning)
from fastapi.testclient import TestClient  # noqa: E402

from marico_agent import Catalog, Store, build_database  # noqa: E402
from marico_agent.distributor import DistributorClient, dms_app, sync_pending  # noqa: E402
from marico_agent.voice.server import create_app  # noqa: E402
from marico_agent.voice.speech import SpeechError, Transcript, language_of  # noqa: E402

from test_agent import ScriptedConversation, T  # noqa: E402


class FakeSpeech:
    """Transcribes any audio to the next queued line; 'speaks' text as its UTF-8 bytes."""
    heard: list[str] = []

    def __init__(self):
        self.lines = list(type(self).heard)

    def transcribe(self, wav, language=None):
        return Transcript(self.lines.pop(0) if self.lines else "", "hi-IN", 0.9, 0.01)

    def synthesize(self, text, language):
        return text.encode()


def no_key():
    raise SpeechError("SARVAM_API_KEY is not set")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr("marico_agent.config.DATA_DIR", tmp_path)
    store = Store(build_database(tmp_path / "test.db"))
    return store, Catalog(store.products)


ORDER_SCRIPT = [
    T("Namaste, kya main Modern Kirana Store se baat kar rahi hoon?"),
    T("", ("verify_identity", {"confirmed": True}), ("set_item", {
        "sku": "P001", "quantity": 10, "said": "Parachute 500 ml ke 10 de do"})),
    T("", ("read_back_order", {})),                                 # refused: cross-sell first
    T("Parachute Hair Cream 100 g ke 5 piece try karenge?"),        # end of turn 1
    T("", ("read_back_order", {})),
    T("Parachute 500 ml ke 10 piece. Confirm karoon?"),            # end of turn 2
    T("", ("confirm_order", {"retailer_said": "haan confirm"})),
    T("Dhanyavaad ji!"),
]


def collect_until(ws, kind):
    msgs = []
    while True:
        m = ws.receive_json()
        msgs.append(m)
        if m["type"] in (kind, "ended") or m.get("stage") == kind or \
                (m["type"] == "error" and m.get("fatal")):
            return msgs


def test_sarvam_voice_call_places_order(env):
    store, catalog = env
    ScriptedConversation.script = list(ORDER_SCRIPT)
    FakeSpeech.heard = ["haan, Parachute 500 ml ke 10 de do, bas", "nahi", "haan confirm"]
    dms = DistributorClient(http=TestClient(dms_app()))
    app = create_app(ScriptedConversation, FakeSpeech, store, catalog, dms_client=dms,
                     sync_every_s=None)
    with TestClient(app).websocket_connect("/ws/call?retailer=R002&mode=sarvam") as ws:
        first = collect_until(ws, "listening")
        brief = next(m for m in first if m["type"] == "brief")
        assert brief["retailer"]["id"] == "R002" and brief["basket"]
        greet = next(m for m in first if m["type"] == "agent")
        assert base64.b64decode(greet["audio"]).decode().startswith("Namaste")

        ws.send_bytes(b"RIFF-fake-audio")
        turn = collect_until(ws, "listening")
        assert any(m["type"] == "transcript" and "Parachute" in m["text"] for m in turn)
        state = next(m for m in turn if m["type"] == "state")
        assert state["cart"]["lines"][0]["sku"] == "P001"
        assert any(e["tool"] == "set_item" and e["ok"] for e in state["events"])

        ws.send_bytes(b"no")
        collect_until(ws, "listening")
        ws.send_bytes(b"x")
        end = collect_until(ws, "ended")[-1]
        sync = ws.receive_json()
    assert sync["type"] == "sync" and sync["status"] == "ACKED" and sync["dms_ref"].startswith("D001")
    assert end["type"] == "ended" and end["outcome"] == "ORDER_PLACED"
    assert end["order"]["lines"][0]["quantity"] == 10
    assert store.con.execute("select count(*) from orders").fetchone()[0] == 1


def test_sync_message_reports_order_already_pushed_by_worker(env, monkeypatch):
    """If the background worker ACKs the order before the call ends, the end-of-call
    message must report ACKED, not a default PENDING."""
    store, catalog = env
    ScriptedConversation.script = list(ORDER_SCRIPT)
    FakeSpeech.heard = ["haan, Parachute 500 ml ke 10 de do, bas", "nahi", "haan confirm"]
    dms = DistributorClient(http=TestClient(dms_app()))
    sync_pending(store.db_path, dms)                              # nothing queued yet
    from marico_agent.voice import server as srv
    real = srv.sync_pending

    def worker_got_there_first(db_path, client, only=None, **kw):
        real(db_path, client)                                     # the worker's sweep
        return real(db_path, client, only=only, **kw)             # finds nothing left
    monkeypatch.setattr(srv, "sync_pending", worker_got_there_first)
    app = create_app(ScriptedConversation, FakeSpeech, store, catalog, dms_client=dms,
                     sync_every_s=None)
    with TestClient(app).websocket_connect("/ws/call?retailer=R002&mode=sarvam") as ws:
        collect_until(ws, "listening")
        ws.send_bytes(b"a")
        collect_until(ws, "listening")
        ws.send_bytes(b"no")
        collect_until(ws, "listening")
        ws.send_bytes(b"b")
        collect_until(ws, "ended")
        sync = ws.receive_json()
    assert sync["status"] == "ACKED" and sync["dms_ref"].startswith("D001")


def test_text_mode_and_hangup_records_outcome(env):
    store, catalog = env
    ScriptedConversation.script = [T("Namaste ji, Meera bol rahi hoon."), T("Ji, zaroor.")]
    app = create_app(ScriptedConversation, FakeSpeech, store, catalog, sync_every_s=None)
    with TestClient(app).websocket_connect("/ws/call?retailer=R002&mode=text") as ws:
        first = collect_until(ws, "listening")
        assert next(m for m in first if m["type"] == "agent")["audio"] is None
        ws.send_json({"type": "text", "text": "haan bolo"})
        collect_until(ws, "listening")
        ws.send_json({"type": "hangup"})
        end = collect_until(ws, "ended")[-1]
    assert end["type"] == "ended" and end["order"] is None
    assert store.con.execute("select count(*) from call_log").fetchone()[0] == 1


def test_empty_transcript_asks_to_repeat_without_llm(env):
    store, catalog = env
    ScriptedConversation.script = [T("Namaste")]      # any extra LLM call would fail
    FakeSpeech.heard = [""]
    app = create_app(ScriptedConversation, FakeSpeech, store, catalog, sync_every_s=None)
    with TestClient(app).websocket_connect("/ws/call?retailer=R002&mode=sarvam") as ws:
        collect_until(ws, "listening")
        ws.send_bytes(b"noise")
        turn = collect_until(ws, "listening")
    agent = next(m for m in turn if m["type"] == "agent")
    assert "phir" in agent["text"] and agent["audio"]


def test_dnc_and_missing_key_are_refused(env):
    store, catalog = env
    ScriptedConversation.script = [T("Namaste")]
    client = TestClient(create_app(ScriptedConversation, no_key, store, catalog, sync_every_s=None))
    with client.websocket_connect("/ws/call?retailer=R001&mode=text") as ws:
        m = ws.receive_json()
    assert m["type"] == "error" and m["fatal"]
    with client.websocket_connect("/ws/call?retailer=R002&mode=sarvam") as ws:
        m = ws.receive_json()
    assert m["type"] == "error" and "Browser voice" in m["message"]


def test_http_endpoints(env):
    store, catalog = env
    client = TestClient(create_app(ScriptedConversation, FakeSpeech, store, catalog, sync_every_s=None))
    assert "Marico AI Telecaller" in client.get("/").text
    rows = client.get("/api/retailers").json()
    assert len(rows) == 100 and rows[0]["call"]
    assert not next(r for r in rows if r["id"] == "R001")["call"]
    assert set(client.get("/api/config").json()) == {"sarvam", "gemini", "backup"}
    assert "call outcomes" in client.get("/dashboard").text
    assert client.get("/api/dashboard").json()["kpis"]["calls"] == 0
    assert client.get("/api/plan").json()["to_call"] > 0
    assert len(client.get("/api/quality").json()) >= 5


def test_language_codes():
    assert language_of("hi-IN") == "Hindi" and language_of("ta-IN") == "Tamil"
    assert language_of("en-IN") == "English" and language_of("te-IN") is None
