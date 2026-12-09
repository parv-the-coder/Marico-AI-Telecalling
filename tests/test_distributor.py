"""Distributor hand-off: outbox, mock DMS, retries, escalation; and the dashboard."""
import json
import warnings
from datetime import datetime, timedelta

import pytest

warnings.filterwarnings("ignore", category=DeprecationWarning)
from fastapi.testclient import TestClient  # noqa: E402

from marico_agent import Catalog, Store, build_database  # noqa: E402
from marico_agent.dashboard import import_results, summary  # noqa: E402
from marico_agent.distributor import (MAX_ATTEMPTS, DistributorClient, dms_app,  # noqa: E402
                                      next_delivery_day, sync_pending)
from marico_agent.order import CallSession  # noqa: E402


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr("marico_agent.config.DATA_DIR", tmp_path)
    store = Store(build_database(tmp_path / "test.db"))
    dms = TestClient(dms_app(tmp_path / "dms.db"))
    return store, Catalog(store.products), dms


def place_order(store, catalog, rid="R002", sku="P001", qty=10):
    s = CallSession(store, catalog, rid)
    assert s.set_item(sku, qty, said=f"Parachute 500 ml {qty}")["ok"]
    s.read_back()
    r = s.confirm_order("haan confirm")
    assert r["ok"]
    return s.order_id, r["order"]


def sync_row(store, order_id):
    return dict(store.con.execute("SELECT * FROM order_sync WHERE order_id=?", (order_id,)).fetchone())


def test_confirmed_order_is_queued_then_acknowledged(env):
    store, catalog, dms = env
    oid, _ = place_order(store, catalog)
    assert sync_row(store, oid)["status"] == "PENDING"
    done = sync_pending(store.db_path, DistributorClient(http=dms))
    row = sync_row(store, oid)
    assert done[0]["status"] == "ACKED" and row["dms_ref"].startswith("D001-SO-")
    assert row["expected_delivery"]
    assert dms.get("/v1/distributors/D001/orders").json()[0]["source_order_id"] == oid


def test_push_is_idempotent(env):
    store, catalog, dms = env
    _, order = place_order(store, catalog)
    hdr = {"Idempotency-Key": order["order_id"]}
    a = dms.post("/v1/distributors/D001/orders", json=order, headers=hdr)
    b = dms.post("/v1/distributors/D001/orders", json=order, headers=hdr)
    assert a.status_code == 201 and b.status_code == 200 and b.json()["duplicate"]
    assert a.json()["dms_ref"] == b.json()["dms_ref"]
    assert len(dms.get("/v1/distributors/D001/orders").json()) == 1


def test_outage_retries_with_backoff_then_recovers(env):
    store, catalog, dms = env
    oid, _ = place_order(store, catalog)
    dms.post("/v1/_simulate", json={"distributor_id": "D001", "offline": True})
    client = DistributorClient(http=dms)
    t0 = datetime.now()
    sync_pending(store.db_path, client, now=t0)
    row = sync_row(store, oid)
    assert row["status"] == "RETRY" and row["attempts"] == 1 and row["next_attempt_at"] > t0.isoformat()
    assert sync_pending(store.db_path, client, now=t0) == []          # not due yet
    dms.post("/v1/_simulate", json={"distributor_id": "D001", "offline": False})
    sync_pending(store.db_path, client, now=t0 + timedelta(hours=1))
    assert sync_row(store, oid)["status"] == "ACKED"


def test_unreachable_distributor_escalates_after_max_attempts(env):
    store, catalog, dms = env
    oid, _ = place_order(store, catalog)
    dms.post("/v1/_simulate", json={"distributor_id": "D001", "offline": True})
    client, t = DistributorClient(http=dms), datetime.now()
    for _ in range(MAX_ATTEMPTS):
        sync_pending(store.db_path, client, now=t)
        t += timedelta(hours=2)
    assert sync_row(store, oid)["status"] == "FAILED"
    task = store.con.execute("SELECT * FROM tasks WHERE task_type='ESCALATION'").fetchone()
    assert task and oid in task["details"]


def test_invalid_order_is_rejected_not_retried(env):
    store, catalog, dms = env
    oid, order = place_order(store, catalog)
    order["lines"][0]["line_value_inr"] += 50                         # tampered price
    store.con.execute("UPDATE orders SET record_json=? WHERE order_id=?", (json.dumps(order), oid))
    store.commit()
    sync_pending(store.db_path, DistributorClient(http=dms))
    row = sync_row(store, oid)
    assert row["status"] == "REJECTED" and "price_mismatch" in row["last_error"]
    assert store.con.execute("SELECT count(*) FROM tasks WHERE task_type='ESCALATION'").fetchone()[0] == 1


def test_no_sunday_delivery():
    saturday = datetime(2026, 12, 5).date()
    assert next_delivery_day(saturday).weekday() == 0


def test_dashboard_summary_from_evaluation_results(tmp_path):
    results = [
        {"id": "CS01", "name": "Interested", "retailer_id": "R002", "language": "Hindi",
         "status": "PASS", "outcome": "ORDER_PLACED", "order": {"P001": 10}, "tasks": [],
         "turns": 6, "seconds": 30, "avg_turn_latency_s": 2.0,
         "transcript": [{"tools": ["set_item({}) -> quantity_not_stated", "set_item({}) -> ok"]}]},
        {"id": "CS15", "name": "Wrong person", "retailer_id": "R003", "language": "Hindi",
         "status": "PASS", "outcome": "WRONG_PERSON", "order": {}, "tasks": ["WRONG_CONTACT"],
         "turns": 3, "seconds": 10, "avg_turn_latency_s": 1.0, "transcript": []},
    ]
    s = summary(import_results(results, tmp_path / "calls.db"))
    k = s["kpis"]
    assert k["calls"] == 2 and k["reached"] == 1 and k["orders"] == 1 and k["order_rate"] == 1.0
    assert k["order_value_inr"] == 1760.0 and k["guardrail_refusals"] == 1
    assert dict(s["outcomes"]) == {"ORDER_PLACED": 1, "WRONG_PERSON": 1}
    assert s["orders"][0]["sync_status"] == "TEST_RUN" and k["open_tasks"] == 1
