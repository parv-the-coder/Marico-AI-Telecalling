"""Call-outcome dashboard: what the AI telecaller did and what it was worth.

Every number is computed from the operational tables (call_log, orders,
order_lines, order_sync, tasks), so the same queries serve the live database
and an imported evaluation run.

    .venv/bin/python -m marico_agent.dashboard import reports/runs/2026120[789]-* \\
        reports/runs/20261210-* --name combined-20261210
    # -> reports/runs/combined-20261210/calls.db, shown in the dashboard's source picker

An evaluation run is 24 scripted test calls designed around edge cases, so
its outcome mix says how the agent handles hard calls, not what share of real
calls will end in an order.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path

from . import config
from .data import Store, build_database
from .catalog import Catalog
from .recommender import call_brief

REPORTS = config.ROOT / "reports"
REACHED_EXCLUDES = {"WRONG_PERSON", "DROPPED"}


def sources() -> list[dict]:
    out = [{"id": "live", "label": "Live calls (data/marico.db)"}]
    for p in sorted((REPORTS / "runs").glob("*/calls.db"), reverse=True):
        out.append({"id": p.parent.name, "label": f"Evaluation run {p.parent.name} (scripted test calls)"})
    return out


def db_for(source: str) -> Path:
    if source == "live":
        return config.DB_PATH
    if not re.fullmatch(r"[\w\-]+", source):
        raise ValueError("bad source")
    p = REPORTS / "runs" / source / "calls.db"
    if not p.exists():
        raise FileNotFoundError(source)
    return p


# ---------------------------------------------------------------- metrics
def summary(db_path: Path) -> dict:
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    q = lambda sql, *a: [dict(r) for r in con.execute(sql, a).fetchall()]  # noqa: E731
    names = {r["Retailer_ID"]: r["Retailer_Name"] for r in q("SELECT Retailer_ID, Retailer_Name FROM retailers")}

    calls = q("SELECT * FROM call_log WHERE ended_at IS NOT NULL ORDER BY started_at DESC")
    for c in calls:
        s = json.loads(c["summary_json"] or "{}")
        c["metrics"] = s.get("metrics") or {}
        c["scenario"] = s.get("scenario")
        c["name"] = names.get(c["retailer_id"], c["retailer_id"])
    orders = q("SELECT o.order_id, o.call_id, o.retailer_id, o.distributor_id, o.created_at, "
               "o.total_units, o.total_value_inr, o.language, s.status AS sync_status, "
               "s.attempts, s.dms_ref, s.expected_delivery, s.last_error "
               "FROM orders o LEFT JOIN order_sync s USING (order_id) ORDER BY o.created_at DESC")
    lines = q("SELECT ol.*, o.call_id FROM order_lines ol JOIN orders o USING (order_id)")
    by_order: dict[str, list] = {}
    for l in lines:
        by_order.setdefault(l["order_id"], []).append(l)
    for o in orders:
        o["name"] = names.get(o["retailer_id"], o["retailer_id"])
        o["lines"] = [f"{l['product_name']} {l['pack_size']} × {l['quantity_units']}"
                      for l in by_order.get(o["order_id"], [])]
    tasks = q("SELECT * FROM tasks ORDER BY CASE task_type WHEN 'ESCALATION' THEN 0 "
              "WHEN 'COMPLAINT' THEN 1 WHEN 'CALLBACK' THEN 2 ELSE 3 END, created_at DESC")
    for t in tasks:
        t["name"] = names.get(t["retailer_id"], t["retailer_id"])

    n = len(calls)
    reached = [c for c in calls if c["outcome"] not in REACHED_EXCLUDES]
    value = sum(o["total_value_inr"] for o in orders)
    order_calls = {o["call_id"] for o in orders}
    expected = sum(c["metrics"].get("expected_value_inr") or 0 for c in calls if c["call_id"] in order_calls)
    src = Counter(l["source"] for l in lines)
    upsell_orders = {l["order_id"] for l in lines if l["source"] in ("cross_sell", "trade_up")}
    lat = [c["metrics"]["avg_turn_latency_s"] for c in calls if c["metrics"].get("avg_turn_latency_s")]
    refusals = Counter()
    for c in calls:
        refusals.update(c["metrics"].get("refusal_types") or {})
    langs = Counter(l for c in calls for l in (c["languages"] or "").split(",") if l)

    return {
        "kpis": {
            "calls": n,
            "reached": len(reached),
            "orders": len(orders),
            "order_rate": round(len(orders) / len(reached), 3) if reached else None,
            "order_value_inr": round(value, 2),
            "avg_order_value_inr": round(value / len(orders), 2) if orders else None,
            "capture_vs_suggested": round(value / expected, 3) if expected else None,
            "upsell_orders": len(upsell_orders),
            "upsell_rate": round(len(upsell_orders) / len(orders), 3) if orders else None,
            "avg_turn_latency_s": round(sum(lat) / len(lat), 2) if lat else None,
            "guardrail_refusals": sum(refusals.values()),
            "open_tasks": sum(1 for t in tasks if t["status"] == "OPEN"),
            "sync": dict(Counter(o["sync_status"] or "NONE" for o in orders)),
        },
        "outcomes": Counter(c["outcome"] for c in calls).most_common(),
        "languages": langs.most_common(),
        "line_sources": dict(src),
        "refusals": refusals.most_common(),
        "calls": calls[:200],
        "orders": orders[:200],
        "tasks": tasks[:200],
    }


def plan_view(store: Store, catalog: Catalog, top: int = 12) -> dict:
    from .recommender import call_plan
    plan = call_plan(store, catalog)
    to_call = plan[plan.call]
    return {"to_call": int(len(to_call)), "skipped_dnc": int((plan.reason == "Do-not-call flag").sum()),
            "nothing_due": int((plan.reason == "nothing due").sum()),
            "expected_value_inr": round(float(to_call.expected_value_inr.sum()), 2),
            "top": to_call.head(top)[["retailer_id", "name", "city", "language", "window",
                                      "priority", "lines_due", "urgent_lines",
                                      "expected_value_inr", "reason"]].to_dict("records")}


# ---------------------------------------------------------------- evaluation import
def import_results(results: list[dict], out: Path, when: str | None = None) -> Path:
    """Write scenario results (evaluate.py JSON) into a dashboard database.

    Order lines are priced from the catalog; a line's source is inferred from the
    call brief (cross-sell / trade-up SKU), since the result JSON keeps only SKU
    and quantity. Orders are marked TEST_RUN: they were never sent to a distributor.
    """
    if out.exists():
        out.unlink()
    build_database(out)
    store = Store(out)
    catalog = Catalog(store.products)
    when = when or datetime.now().isoformat(timespec="seconds")
    for r in results:
        brief = call_brief(store, catalog, r["retailer_id"])
        cross = (brief["cross_sell"] or {}).get("sku")
        trade = (brief["trade_up"] or {}).get("sku")
        refusals = Counter(x.split("->")[-1].strip() for t in r.get("transcript", [])
                           for x in t.get("tools", []) if x.split("->")[-1].strip() != "ok")
        call_id = f"EVAL-{r['id']}"
        order_id = f"EVAL-ORD-{r['id']}" if r["order"] else None
        metrics = {"channel": "scripted", "turns": r["turns"] - 1, "duration_s": r["seconds"],
                   "avg_turn_latency_s": r["avg_turn_latency_s"],
                   "max_turn_latency_s": r.get("max_turn_latency_s"),
                   "expected_value_inr": brief["expected_order_value_inr"],
                   "cross_sell_sku": cross, "trade_up_sku": trade,
                   "guardrail_refusals": sum(refusals.values()), "refusal_types": dict(refusals),
                   "llm_errors": int(r["status"] == "ERROR")}
        store.upsert_call({"call_id": call_id, "retailer_id": r["retailer_id"],
                           "started_at": when, "ended_at": when, "languages": r["language"],
                           "outcome": r["outcome"], "order_id": order_id,
                           "summary_json": json.dumps({
                               "metrics": metrics,
                               "scenario": {"id": r["id"], "name": r["name"], "status": r["status"]}})})
        if order_id:
            lines = []
            for i, (sku, qty) in enumerate(r["order"].items(), 1):
                p = store.product(sku)
                src = "cross_sell" if sku == cross else "trade_up" if sku == trade else "retailer"
                lines.append({"sku": sku, "product": p.name, "pack_size": p.pack_size,
                              "quantity": qty, "unit_price_inr": p.price,
                              "line_value_inr": round(qty * p.price, 2), "source": src})
                store.insert("order_lines", {"order_id": order_id, "line_no": i, "sku_id": sku,
                                             "product_name": p.name, "pack_size": p.pack_size,
                                             "quantity_units": qty, "unit_price_inr": p.price,
                                             "line_value_inr": round(qty * p.price, 2),
                                             "source": src})
            total = round(sum(l["line_value_inr"] for l in lines), 2)
            dist = brief["retailer"]["distributor_id"]
            store.insert("orders", {"order_id": order_id, "call_id": call_id,
                                    "retailer_id": r["retailer_id"], "distributor_id": dist,
                                    "created_at": when, "language": r["language"],
                                    "total_units": sum(l["quantity"] for l in lines),
                                    "total_value_inr": total, "confirmation_status": "CONFIRMED",
                                    "channel": "AI_TELECALL_TEST",
                                    "record_json": json.dumps({"order_id": order_id, "lines": lines})})
            store.insert("order_sync", {"order_id": order_id, "distributor_id": dist,
                                        "status": "TEST_RUN", "updated_at": when})
        for i, ttype in enumerate(r["tasks"]):
            store.insert("tasks", {"task_id": f"EVAL-T-{r['id']}-{i}", "call_id": call_id,
                                   "retailer_id": r["retailer_id"], "task_type": ttype,
                                   "status": "OPEN", "due_at": None,
                                   "details": f"{r['name']} (evaluation scenario {r['id']})",
                                   "created_at": when})
    store.commit()
    store.con.close()
    return out


def latest_results(run_dirs: list[Path]) -> list[dict]:
    """The latest result per scenario across runs (later folders win).

    A run cut short by the API (status ERROR) was never scored, so it does not replace an
    earlier scored result."""
    best: dict[str, dict] = {}
    for d in run_dirs:
        for f in sorted(d.glob("*-*.json")):
            r = json.loads(f.read_text())
            if "id" in r and "outcome" in r:
                if r.get("status") == "ERROR" and r["id"] in best:
                    continue
                best[r["id"]] = r
    return list(best.values())


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    imp = sub.add_parser("import", help="import evaluation run folders into a dashboard DB")
    imp.add_argument("runs", nargs="+", type=Path)
    imp.add_argument("--name", help="output folder under reports/runs (default: last run's name)")
    a = ap.parse_args()
    results = latest_results(a.runs)
    name = a.name or a.runs[-1].name
    out = import_results(results, REPORTS / "runs" / name / "calls.db")
    print(f"{len(results)} calls -> {out}")


if __name__ == "__main__":
    main()
