"""Handing confirmed orders to the distributor's order system.

Two halves:

1. `dms_app()`: a mock Distributor Management System (DMS) API, standing in
   for each distributor's real order system. It keeps its own database
   (data/dms.db), validates every order, and is idempotent: the AI's order ID
   is the Idempotency-Key, so a retried push never creates a second order.

2. `sync_pending()`: the outbox worker. `confirm_order` queues the order
   (order_sync, status PENDING) in the same transaction that saves it; this
   worker pushes queued orders and records the result:

     2xx            -> ACKED (distributor's reference + expected delivery date)
     4xx            -> REJECTED, plus an ESCALATION task for the sales rep
     5xx / timeout  -> RETRY with backoff; after MAX_ATTEMPTS -> FAILED + ESCALATION

The retailer already heard "order confirmed", so an order is never silently
dropped: it is delivered, or a human is told to fix it.

API (all JSON):
  POST /v1/distributors/{distributor_id}/orders     header Idempotency-Key: <order_id>
       201 {"dms_ref", "status": "ACCEPTED", "expected_delivery_date"}
       200 same body + "duplicate": true            (repeat of an accepted order)
       422 {"code", "detail"}                        (invalid order: not retried)
       503                                           (distributor offline: retried)
  GET  /v1/distributors/{distributor_id}/orders     orders the distributor received
  POST /v1/_simulate  {"distributor_id", "offline": true|false}   demo: take a DMS down
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

from . import config

MAX_ATTEMPTS = 5
BACKOFF_S = [0, 30, 120, 600, 1800]          # wait before attempt 1..5


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def next_delivery_day(d: date) -> date:
    """Next-day delivery on the distributor's beat; no deliveries on Sunday."""
    d += timedelta(days=1)
    return d + timedelta(days=1) if d.weekday() == 6 else d


# ---------------------------------------------------------------- mock DMS
DMS_SCHEMA = """
CREATE TABLE IF NOT EXISTS dms_orders (
    dms_ref TEXT PRIMARY KEY,
    distributor_id TEXT NOT NULL,
    source_order_id TEXT NOT NULL UNIQUE,
    retailer_id TEXT NOT NULL,
    received_at TEXT NOT NULL,
    total_value_inr REAL NOT NULL,
    expected_delivery_date TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
"""


def validate(distributor_id: str, order: dict) -> tuple[str, str] | None:
    """What a distributor's system would reject. Returns (code, detail) or None."""
    if order.get("distributor_id") != distributor_id:
        return "wrong_distributor", f"order is for {order.get('distributor_id')}"
    if not order.get("retailer_id"):
        return "missing_retailer", "retailer_id is required"
    lines = order.get("lines") or []
    if not lines:
        return "empty_order", "no lines"
    total = 0.0
    for l in lines:
        q = l.get("quantity")
        if not isinstance(q, int) or q <= 0:
            return "bad_quantity", f"{l.get('sku')}: quantity must be a positive whole number"
        if abs(q * float(l.get("unit_price_inr", 0)) - float(l.get("line_value_inr", -1))) > 0.01:
            return "price_mismatch", f"{l.get('sku')}: line value != quantity x billing price"
        total += float(l["line_value_inr"])
    if abs(total - float(order.get("total_value_inr", -1))) > 0.01:
        return "total_mismatch", "total_value_inr != sum of lines"
    return None


def dms_app(db_path: Path | None = None) -> FastAPI:
    db_path = db_path or config.DATA_DIR / "dms.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript(DMS_SCHEMA)
    lock = threading.Lock()
    offline: set[str] = set()
    app = FastAPI(title="Mock distributor order system")

    @app.post("/v1/distributors/{distributor_id}/orders")
    async def receive(distributor_id: str, request: Request,
                      idempotency_key: str = Header(...)):
        if distributor_id in offline:
            return JSONResponse({"code": "unavailable", "detail": "DMS offline"}, 503)
        order = await request.json()
        if idempotency_key != order.get("order_id"):
            return JSONResponse({"code": "bad_idempotency_key",
                                 "detail": "Idempotency-Key must equal order_id"}, 422)
        with lock:
            row = con.execute("SELECT * FROM dms_orders WHERE source_order_id=?",
                              (idempotency_key,)).fetchone()
            if row:
                return JSONResponse({"dms_ref": row["dms_ref"], "status": "ACCEPTED",
                                     "expected_delivery_date": row["expected_delivery_date"],
                                     "duplicate": True}, 200)
            if (err := validate(distributor_id, order)):
                return JSONResponse({"code": err[0], "detail": err[1]}, 422)
            ref = f"{distributor_id}-SO-{uuid.uuid4().hex[:6].upper()}"
            eta = next_delivery_day(_now().date()).isoformat()
            con.execute("INSERT INTO dms_orders VALUES (?,?,?,?,?,?,?,?)",
                        (ref, distributor_id, idempotency_key, order["retailer_id"],
                         _now().isoformat(), order["total_value_inr"], eta,
                         json.dumps(order, ensure_ascii=False)))
            con.commit()
        return JSONResponse({"dms_ref": ref, "status": "ACCEPTED",
                             "expected_delivery_date": eta}, 201)

    @app.get("/v1/distributors/{distributor_id}/orders")
    def listing(distributor_id: str):
        rows = con.execute("SELECT dms_ref, source_order_id, retailer_id, received_at, "
                           "total_value_inr, expected_delivery_date FROM dms_orders "
                           "WHERE distributor_id=? ORDER BY received_at DESC",
                           (distributor_id,)).fetchall()
        return [dict(r) for r in rows]

    @app.post("/v1/_simulate")
    def simulate(body: dict):
        d = body["distributor_id"]
        (offline.add if body.get("offline", True) else offline.discard)(d)
        return {"offline": sorted(offline)}

    return app


# ---------------------------------------------------------------- outbox worker
class DistributorClient:
    def __init__(self, base_url: str | None = None, http: httpx.Client | None = None):
        import os
        base = base_url or os.environ.get("DMS_URL") or \
            f"http://127.0.0.1:{os.environ.get('PORT', '8000')}/dms"
        self.http = http or httpx.Client(base_url=base, timeout=5.0)

    def push(self, order: dict) -> httpx.Response:
        return self.http.post(f"/v1/distributors/{order['distributor_id']}/orders",
                              json=order, headers={"Idempotency-Key": order["order_id"]})


def _escalate(con: sqlite3.Connection, order: dict, why: str) -> None:
    con.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?)", (
        "T-" + uuid.uuid4().hex[:8].upper(), order["call_id"], order["retailer_id"],
        "ESCALATION", "OPEN", None,
        f"Order {order['order_id']} (Rs {order['total_value_inr']:,.0f}) did not reach "
        f"distributor {order['distributor_id']}: {why}. The retailer was told it is "
        f"confirmed; place it manually and inform them.", _now().isoformat()))


def sync_pending(db_path: Path, client: DistributorClient, now: datetime | None = None,
                 only: str | None = None) -> list[dict]:
    """Push every order due for (re)delivery. Uses its own connection, so it
    can run beside live calls. Returns what happened to each order."""
    now = now or _now()
    con = sqlite3.connect(db_path, timeout=10)
    con.row_factory = sqlite3.Row
    q = ("SELECT s.order_id, s.attempts, o.record_json FROM order_sync s "
         "JOIN orders o USING (order_id) WHERE s.status IN ('PENDING','RETRY') "
         "AND (s.next_attempt_at IS NULL OR s.next_attempt_at <= ?)")
    args: list = [now.isoformat()]
    if only:
        q += " AND s.order_id=?"
        args.append(only)
    done = []
    for row in con.execute(q, args).fetchall():
        order = json.loads(row["record_json"])
        attempts = row["attempts"] + 1
        update = {"attempts": attempts, "updated_at": now.isoformat()}
        try:
            r = client.push(order)
            code, body = r.status_code, (r.json() if r.content else {})
        except httpx.HTTPError as e:
            code, body = 0, {"detail": f"{type(e).__name__}: {e}"}
        if 200 <= code < 300:
            update.update(status="ACKED", dms_ref=body["dms_ref"],
                          expected_delivery=body["expected_delivery_date"], last_error=None)
        elif 400 <= code < 500:
            why = f"rejected ({body.get('code')}: {body.get('detail')})"
            update.update(status="REJECTED", last_error=why)
            _escalate(con, order, why)
        elif attempts >= MAX_ATTEMPTS:
            why = f"unreachable after {attempts} attempts ({code or body.get('detail')})"
            update.update(status="FAILED", last_error=why)
            _escalate(con, order, why)
        else:
            wait = BACKOFF_S[min(attempts, len(BACKOFF_S) - 1)]
            update.update(status="RETRY", next_attempt_at=(now + timedelta(seconds=wait)).isoformat(),
                          last_error=f"HTTP {code}" if code else body.get("detail"))
        sets = ", ".join(f"{k}=?" for k in update)
        con.execute(f"UPDATE order_sync SET {sets} WHERE order_id=?",
                    (*update.values(), row["order_id"]))
        con.commit()
        done.append({"order_id": row["order_id"], **update})
    con.close()
    return done
