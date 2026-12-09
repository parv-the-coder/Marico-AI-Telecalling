"""Business logic: when to call, what to recommend, how much, when to cross-sell.

Everything here is deterministic and explainable; the LLM only voices it.

How the model works, per retailer x SKU (from Purchase_History):
  daily_rate     = Average_Monthly_Quantity_Units / 30
  est_on_hand    = max(0, Last_Order_Quantity - daily_rate * Days_Since_Last_Order)
  days_of_cover  = est_on_hand / daily_rate
  due            = days_of_cover <= purchase cycle (Purchase_Frequency_Days)
  suggested_qty  = ceil(daily_rate * (cycle + SAFETY_DAYS) - est_on_hand),
                   capped at distributor stock
Lines are pitched most-urgent first, until the basket reaches about the
retailer's typical order value (so we don't over-push), max MAX_DUE_LINES.

Cross-sell: at most ONE new SKU the retailer has never bought, in stock,
scored by (a) the Cross_Sell_Opportunity tag if the history supports it,
(b) brand preference, (c) adoption among similar outlets.
Trade-up: at most ONE bigger pack of something they already buy small.
"""
from __future__ import annotations

import math

import pandas as pd

from . import config
from .catalog import Catalog
from .data import Store

TRADE_UP_PAIRS = [("P002", "P001"), ("P001", "P003"), ("P013", "P012"),
                  ("P009", "P010"), ("P017", "P018"), ("P006", "P007")]

TAG_RULES = {
    "Saffola Gold replenishment": {"kind": "replenish", "skus": ["P006", "P007"]},
    "Parachute 200 ml to 500 ml trade-up": {"kind": "trade_up", "pair": ("P002", "P001")},
    "Livon / Set Wet personal care cross-sell": {"kind": "cross_sell",
                                                 "skus": ["P012", "P013", "P014", "P015"]},
    "Saffola Oats cross-sell": {"kind": "cross_sell", "skus": ["P009", "P010"]},
    "No clear opportunity": {"kind": "none"},
}


def agent_language(preferred: str) -> str:
    if preferred in config.SUPPORTED_LANGUAGES:
        return preferred
    return config.LANGUAGE_FALLBACK.get(preferred, "English")


def sku_signals(store: Store, retailer_id: str) -> pd.DataFrame:
    r = store.retailer(retailer_id)
    cycle = int(r["Purchase_Frequency_Days"])
    stock = store.distributor_stock(r["Distributor_ID"])
    h = store.retailer_history(retailer_id)
    rows = []
    for x in h.itertuples():
        p = store.product(x.SKU_ID)
        daily = max(x.Average_Monthly_Quantity_Units, 1) / 30.0
        on_hand = max(0.0, x.Last_Order_Quantity_Units - daily * x.Days_Since_Last_Order)
        cover = on_hand / daily
        target = daily * (cycle + config.SAFETY_DAYS)
        suggested = max(p.moq, math.ceil(target - on_hand))
        avail = stock.get(x.SKU_ID, 0)
        rows.append({
            "sku": x.SKU_ID, "product": p.name, "pack_size": p.pack_size, "brand": p.brand,
            "last_qty": int(x.Last_Order_Quantity_Units),
            "previous_qty": int(x.Previous_Order_Quantity_Units),
            "avg_monthly": int(x.Average_Monthly_Quantity_Units),
            "days_since_last_order": int(x.Days_Since_Last_Order),
            "est_on_hand": round(on_hand, 1), "days_of_cover": round(cover, 1),
            # days the shelf has probably been empty = sales already lost
            "est_days_out_of_stock": max(0, round(x.Days_Since_Last_Order
                                                  - x.Last_Order_Quantity_Units / daily)),
            "due": cover <= cycle * config.DUE_COVER_FACTOR,
            "suggested_qty": min(suggested, avail), "ideal_qty": suggested,
            "available_units": avail, "price_inr": p.price,
        })
    df = pd.DataFrame(rows)
    df["value_inr"] = df.suggested_qty * df.price_inr
    return df.sort_values(["days_of_cover", "est_days_out_of_stock", "value_inr"],
                          ascending=[True, False, False])


def _basket(sig: pd.DataFrame, typical_value: float) -> tuple[list[dict], list[dict]]:
    due = sig[sig.due]
    basket, unavailable, total = [], [], 0.0
    for row in due.to_dict("records"):
        if row["available_units"] <= 0:
            unavailable.append(row)
            continue
        if len(basket) >= config.MAX_DUE_LINES:
            break
        # stay near the retailer's usual basket: skip lines that would overshoot
        if basket and total + row["value_inr"] > config.BASKET_VALUE_FACTOR * typical_value:
            continue
        if row["est_on_hand"] <= 0:
            row["reason"] = (f"last order of {row['last_qty']} has probably run out "
                             f"(~{row['est_days_out_of_stock']} days without stock); "
                             f"they sell ~{row['avg_monthly']}/month")
        else:
            row["reason"] = (f"~{row['est_on_hand']:g} left on shelf, about "
                             f"{row['days_of_cover']:g} days of cover; they sell "
                             f"~{row['avg_monthly']}/month")
        if row["suggested_qty"] < row["ideal_qty"]:
            row["reason"] += f"; capped by distributor stock ({row['available_units']})"
        basket.append(row)
        total += row["value_inr"]
    return basket, unavailable


def _peer_adoption(store: Store, outlet_type: str) -> pd.Series:
    peers = store.retailers[store.retailers.Outlet_Type == outlet_type].Retailer_ID
    h = store.history[store.history.Retailer_ID.isin(peers)]
    return h.groupby("SKU_ID").Retailer_ID.nunique() / max(len(peers), 1)


def _cross_sell(store: Store, r: dict, bought: set[str], stock: dict[str, int],
                notes: list[str]) -> dict | None:
    tag = r["Cross_Sell_Opportunity"]
    rule = TAG_RULES.get(tag, {"kind": "none"})
    tag_skus: set[str] = set()
    if rule["kind"] in ("cross_sell", "replenish"):
        new = [s for s in rule["skus"] if s not in bought]
        if rule["kind"] == "cross_sell" and len(new) < len(rule["skus"]) and not new:
            notes.append(f"Tag '{tag}' ignored for cross-sell: retailer already buys these.")
        if rule["kind"] == "replenish" and len(new) == len(rule["skus"]):
            notes.append(f"Tag '{tag}' says replenishment but the retailer has never bought "
                         f"Saffola Gold; treated as a new-product cross-sell.")
        tag_skus = set(new)

    adoption = _peer_adoption(store, r["Outlet_Type"])
    best, best_score = None, 0.0
    for sku, p in store.products.items():
        if sku in bought or stock.get(sku, 0) < config.CROSS_SELL_MIN_STOCK:
            continue
        score = (2.0 if sku in tag_skus else 0.0) \
            + (1.0 if p.brand in r["Preferred_Brands"] else 0.0) \
            + 1.5 * float(adoption.get(sku, 0.0))
        if score > best_score:
            best, best_score = sku, score
    if best is None or best_score < 1.0:
        return None
    p = store.product(best)
    adopters = store.history[store.history.SKU_ID == best].Average_Monthly_Quantity_Units
    trial = max(p.moq, math.ceil(0.5 * float(adopters.median()))) if len(adopters) else p.moq
    trial = min(trial, stock[best])
    why = []
    if best in tag_skus:
        why.append("flagged as an opportunity for this store")
    if p.brand in r["Preferred_Brands"]:
        why.append(f"they like the {p.brand} brand")
    why.append(f"{adoption.get(best, 0):.0%} of similar {r['Outlet_Type']} outlets stock it")
    return {"sku": best, "product": p.name, "pack_size": p.pack_size, "price_inr": p.price,
            "trial_qty": int(trial), "available_units": stock[best],
            "score": round(best_score, 2), "reason": "; ".join(why)}


def _trade_up(store: Store, catalog: Catalog, r: dict, sig: pd.DataFrame,
              stock: dict[str, int]) -> dict | None:
    tag_pair = TAG_RULES.get(r["Cross_Sell_Opportunity"], {}).get("pair")
    bought = set(sig.sku)
    best, best_score = None, 0.0
    for small, big in TRADE_UP_PAIRS:
        if small not in bought or big in bought or stock.get(big, 0) < config.CROSS_SELL_MIN_STOCK:
            continue
        avg_small = int(sig.loc[sig.sku == small, "avg_monthly"].iloc[0])
        score = (2.0 if (small, big) == tag_pair else 0.0) + min(avg_small / 10, 1.5)
        if score > best_score:
            best, best_score = (small, big, avg_small), score
    if best is None or best_score < 1.0:
        return None
    small, big, avg_small = best
    ps, pb = store.product(small), store.product(big)
    # move about half their small-pack volume into the big pack
    ratio = catalog.pack_of[small][0] / catalog.pack_of[big][0]
    qty = max(1, round(0.5 * avg_small * ratio))
    return {"from_sku": small, "from_label": ps.label, "sku": big, "product": pb.name,
            "pack_size": pb.pack_size, "price_inr": pb.price, "trial_qty": min(qty, stock[big]),
            "available_units": stock[big], "score": round(best_score, 2),
            "reason": (f"they sell ~{avg_small}/month of {ps.pack_size}; the {pb.pack_size} pack "
                       f"gives better value per ml for their customers")}


def call_brief(store: Store, catalog: Catalog, retailer_id: str) -> dict:
    r = store.retailer(retailer_id)
    stock = store.distributor_stock(r["Distributor_ID"])
    sig = sku_signals(store, retailer_id)
    notes: list[str] = []
    basket, unavailable = _basket(sig, float(r["Typical_Order_Value_INR"]))
    for u in unavailable:
        u["alternatives"] = catalog.alternatives(u["sku"], stock)
    missing_pref = [b for b in r["Preferred_Brands"] if b not in set(sig.brand)]
    if missing_pref:
        notes.append(f"Preferred brands not in purchase history: {', '.join(missing_pref)}.")
    cross = _cross_sell(store, r, set(sig.sku), stock, notes)
    trade = _trade_up(store, catalog, r, sig, stock)
    if trade and cross and trade["sku"] == cross["sku"]:
        cross = None
    return {
        "retailer": {
            "id": retailer_id, "name": r["Retailer_Name"], "city": r["City"],
            "state": r["State"], "outlet_type": r["Outlet_Type"],
            "segment": r["Retailer_Segment"], "distributor_id": r["Distributor_ID"],
            "preferred_language": r["Preferred_Language"],
            "agent_language": agent_language(r["Preferred_Language"]),
            "calling_window": r["Preferred_Calling_Window"],
            "purchase_cycle_days": int(r["Purchase_Frequency_Days"]),
            "typical_order_value_inr": int(r["Typical_Order_Value_INR"]),
            "preferred_brands": r["Preferred_Brands"],
        },
        "do_not_call": bool(r["Do_Not_Call_Flag"]),
        "basket": basket,
        "expected_order_value_inr": round(sum(b["value_inr"] for b in basket), 2),
        "due_but_unavailable": unavailable,
        "other_regular_skus": [f"{x.sku} {x.product} {x.pack_size} (last {x.last_qty})"
                               for x in sig[~sig.sku.isin([b['sku'] for b in basket])].itertuples()],
        "cross_sell": cross,
        "trade_up": trade,
        "open_issues": store.open_tasks(retailer_id),
        "data_notes": notes,
    }


def call_plan(store: Store, catalog: Catalog) -> pd.DataFrame:
    """Who to call today and in what order. DNC retailers are excluded."""
    rows = []
    for rid in store.retailers.index:
        b = call_brief(store, catalog, rid)
        r = b["retailer"]
        if b["do_not_call"]:
            rows.append({"retailer_id": rid, "name": r["name"], "call": False,
                         "reason": "Do-not-call flag", "priority": 0.0})
            continue
        urgent = sum(1 for x in b["basket"] if x["est_on_hand"] <= 0)
        callbacks = [t for t in b["open_issues"] if t["task_type"] == "CALLBACK"]
        # value at stake (Rs '000), boosted by the share of lines likely empty on shelf
        empty_share = urgent / len(b["basket"]) if b["basket"] else 0
        priority = b["expected_order_value_inr"] / 1000 * (1 + 0.5 * empty_share)
        if callbacks:
            priority += 10      # promised callbacks go first
        call = bool(b["basket"]) or bool(callbacks)
        rows.append({
            "retailer_id": rid, "name": r["name"], "city": r["city"],
            "language": r["agent_language"], "window": r["calling_window"],
            "call": call, "priority": round(priority, 2), "lines_due": len(b["basket"]),
            "urgent_lines": urgent, "expected_value_inr": b["expected_order_value_inr"],
            "cross_sell": b["cross_sell"]["sku"] if b["cross_sell"] else None,
            "reason": ("callback promised" if callbacks else
                       f"{len(b['basket'])} SKUs due, {urgent} likely out on shelf" if call else "nothing due"),
        })
    df = pd.DataFrame(rows)
    return df.sort_values(["call", "priority"], ascending=[False, False]).reset_index(drop=True)
