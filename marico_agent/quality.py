"""Data-quality checks on the synthetic workbook, with how the agent copes."""
from __future__ import annotations

from .data import Store
from .recommender import TAG_RULES


def report(store: Store) -> list[dict]:
    r, h = store.retailers, store.history
    inv = store.con.execute(
        "SELECT Distributor_ID, SKU_ID, Available_Stock_Units FROM inventory").fetchall()
    stock = {(d, s): q for d, s, q in inv}
    bought = h.groupby("Retailer_ID").SKU_ID.apply(set)
    out = []

    def add(issue, count, handling, examples=None):
        out.append({"issue": issue, "count": count, "handling": handling,
                    "examples": (examples or [])[:5]})

    dnc = r[r.Do_Not_Call_Flag].Retailer_ID.tolist()
    add("Retailers flagged do-not-call (incl. R001, the brief's sample 'Sharma ji')",
        len(dnc), "Excluded from the call plan; the agent refuses to start these calls.", dnc)
    dup = r[r.Retailer_Name.duplicated(keep=False)].sort_values("Retailer_Name")
    add("Duplicate retailer names", int(r.Retailer_Name.duplicated().sum()),
        "Retailers are identified by Retailer_ID / contact ID, never by name.",
        dup.Retailer_Name.unique().tolist())
    bad_tag = []
    for rid, tag in r.Cross_Sell_Opportunity.items():
        rule, b = TAG_RULES.get(tag, {}), bought.get(rid, set())
        if rule.get("kind") == "cross_sell" and set(rule["skus"]) <= b:
            bad_tag.append(rid)
        elif rule.get("kind") == "trade_up" and rule["pair"][0] not in b:
            bad_tag.append(rid)
        elif rule.get("kind") == "replenish" and not (set(rule["skus"]) & b):
            bad_tag.append(rid)
    add("Cross_Sell_Opportunity tag contradicts purchase history", len(bad_tag),
        "Tags are only a scoring signal; the recommender recomputes from history.", bad_tag)
    oos = [(rid, s) for rid, s, d in h.merge(r[["Retailer_ID", "Distributor_ID"]])
           [["Retailer_ID", "SKU_ID", "Distributor_ID"]].itertuples(index=False)
           if stock.get((d, s), 0) == 0]
    add("Regularly bought SKUs out of stock at the mapped distributor", len(oos),
        "Never pitched; if asked, the agent states it and offers one in-stock alternative.",
        [f"{a}:{b}" for a, b in oos])
    over = sum(1 for x in h.merge(r[["Retailer_ID", "Distributor_ID"]]).itertuples()
               if x.Last_Order_Quantity_Units > stock.get((x.Distributor_ID, x.SKU_ID), 0))
    add("Last order quantity exceeds current distributor stock", over,
        "Suggested quantities are capped at stock; larger asks get 'only N available'.")
    nd = r.groupby("Distributor_ID").City.nunique()
    add("Distributors serving 10 cities across India", int((nd >= 10).sum()),
        "Accepted as given for the prototype; flagged for the scale plan (real territories).")
    add("No box/case conversion in Product_Master", 20,
        "The agent never converts boxes; it asks for pieces (CS07).")
    add("Workbook README counts differ (100 inventory rows, 20 scenarios)", 2,
        "Actual: 200 inventory rows (10 distributors x 20 SKUs), 19 scenarios.")
    return out
