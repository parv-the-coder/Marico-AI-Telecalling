"""Order engine: the single source of truth for what a call has agreed.

The LLM never edits the order itself. It calls these methods, and each one
validates against master data and stock before changing anything. Every
method returns a plain dict that is safe to hand back to the LLM as a tool
result. Hard guarantees enforced here, whatever the LLM says:

* no SKU that is not in the catalogue (resolution happens in catalog.py)
* no quantity above distributor stock, below MOQ, or in an unknown unit
* no confirmation unless the *latest* version of the order was read back
* no changes after the order is placed
* order value always uses the distributor billing price, never a discount
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from . import config
from .catalog import Catalog, normalise
from .evidence import numbers_in, quantity_supported
from .data import Store

TASK_TYPES = {"CALLBACK", "COMPLAINT", "ESCALATION", "DISCOUNT_REQUEST",
              "MARKET_INSIGHT", "DO_NOT_CALL", "WRONG_CONTACT"}
OUTCOMES = {"ORDER_PLACED", "CALLBACK_SCHEDULED", "DECLINED", "ESCALATED",
            "DO_NOT_CALL", "WRONG_PERSON", "NO_ORDER_INSIGHT", "COMPLAINT_LOGGED",
            "DROPPED"}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclass
class Line:
    sku: str
    qty: int
    source: str = "retailer"        # retailer | recommended | cross_sell | trade_up


def _pack_number(p) -> float | None:
    """500 for '500 ml', so a pack size is not mistaken for a quantity."""
    m = re.match(r"[\d.]+", p.pack_size)
    return float(m.group(0)) if m else None


@dataclass
class CallSession:
    store: Store
    catalog: Catalog
    retailer_id: str
    call_id: str = field(default_factory=lambda: "C" + uuid.uuid4().hex[:8].upper())
    language: str = "Hindi"

    def __post_init__(self):
        self.retailer = self.store.retailer(self.retailer_id)
        self.distributor_id = self.retailer["Distributor_ID"]
        self.lines: dict[str, Line] = {}
        self.version = 0                 # bumps on every change to the order
        self.read_back_version = -1      # version last read back to the retailer
        self.order_id: str | None = None
        self.identity_verified = False
        self.languages_used = [self.language]
        self.tasks: list[str] = []
        self.events: list[dict] = []
        self.ended = False
        self.outcome: str | None = None
        self.started_at = _now()
        hist = self.store.retailer_history(self.retailer_id)
        self.avg_monthly = dict(zip(hist.SKU_ID, hist.Average_Monthly_Quantity_Units))
        self.last_qty = dict(zip(hist.SKU_ID, hist.Last_Order_Quantity_Units))
        self.heard: list[str] = []      # retailer utterances, from the transcript (not the LLM)
        self.agent_said: list[str] = [] # the agent's spoken lines, for "yes" to a suggestion
        self.upsell: dict | None = None # the brief's cross-sell (or trade-up), set by the agent
        self.upsell_nudged = False
        self.store.upsert_call({"call_id": self.call_id, "retailer_id": self.retailer_id,
                                "started_at": self.started_at, "languages": self.language})
        self.store.commit()

    # ----------------------------------------------------------- helpers
    def _log(self, kind: str, **data) -> None:
        self.events.append({"t": _now(), "event": kind, **data})

    def _guard(self) -> dict | None:
        if self.ended:
            return {"ok": False, "error": "call_ended", "message": "This call has already ended."}
        if self.order_id:
            return {"ok": False, "error": "order_already_placed", "order_id": self.order_id,
                    "message": ("The order is already placed and cannot be changed on this call. "
                                "Offer to log the change for the sales representative.")}
        return None

    def _available(self, sku: str) -> int:
        return self.store.stock(self.distributor_id, sku)[0]

    def _line_view(self, line: Line) -> dict:
        p = self.store.product(line.sku)
        return {"sku": line.sku, "product": p.name, "pack_size": p.pack_size,
                "quantity": line.qty, "selling_unit": p.selling_unit,
                "unit_price_inr": p.price, "line_value_inr": round(p.price * line.qty, 2)}

    def cart(self) -> dict:
        lines = [self._line_view(l) for l in self.lines.values()]
        return {"lines": lines, "total_units": sum(l["quantity"] for l in lines),
                "total_value_inr": round(sum(l["line_value_inr"] for l in lines), 2),
                "order_version": self.version,
                "read_back_done": self.read_back_version == self.version and bool(lines)}

    # ---------------------------------------------------- identification
    def verify_identity(self, confirmed: bool) -> dict:
        self.identity_verified = bool(confirmed)
        self._log("identity", confirmed=confirmed)
        if confirmed:
            return {"ok": True, "message": "Identity confirmed. You may now discuss order history."}
        return {"ok": True, "message": ("Not the named retailer. Do NOT reveal any purchase history "
                                        "or order details. Apologise, ask for a better time or "
                                        "number if appropriate, and end the call.")}

    def set_language(self, language: str) -> dict:
        if language not in config.SUPPORTED_LANGUAGES:
            return {"ok": False, "error": "unsupported_language",
                    "supported": list(config.SUPPORTED_LANGUAGES)}
        self.language = language
        if language not in self.languages_used:
            self.languages_used.append(language)
        self._log("language", language=language)
        return {"ok": True, "language": language}

    # ------------------------------------------------------ product lookup
    def find_product(self, query: str, pack_size: str | None = None) -> dict:
        res = self.catalog.resolve(query, pack_size).to_dict()
        stock = self.store.distributor_stock(self.distributor_id)
        for c in res["candidates"]:
            c["available_units"] = stock.get(c["sku"], 0)
            c["in_stock"] = c["available_units"] > 0
            c["retailer_buys_this"] = c["sku"] in self.avg_monthly
        self._log("find_product", query=query, pack_size=pack_size, status=res["status"])
        return {"ok": True, **res}

    # ------------------------------------------------------- order edits
    def _evidence_problem(self, sku: str, quantity: float, said: str) -> dict | None:
        """Refuse lines the retailer's words don't support (CS11, CS12).

        Evidence is the model's quote (`said`) plus the retailer's last three
        utterances as actually heard, so a clarification spread over two turns
        ("chhoti bottle, 10" then "200 ml wali") still counts, while a number
        or pack size nobody said does not.
        """
        p = self.store.product(sku)
        recent = self.heard[-3:]
        ok = any(quantity_supported(text, quantity, last_qty=self.last_qty.get(sku),
                                    available=self._available(sku))[0]
                 for text in [said, *recent])
        if not ok:
            stated = sorted({n for t in [said, *recent[-1:]] for n in numbers_in(t)
                             if n >= 1 and n != _pack_number(p)})
            available = self._available(sku)
            hint = (f" Numbers they actually said: {', '.join(f'{n:g}' for n in stated)}."
                    if stated else "")
            message = (f"'{said}' does not state a quantity of {quantity:g}.{hint} "
                       f"In stock: {available}. Use the number they said; do not "
                       f"infer one. If unclear, ask for the exact number of "
                       f"{p.selling_unit}s (you may suggest one; they must agree).")
            if len(stated) == 1:
                # One clear number (live runs 2026-12-09 and -10: the model misread stock 134
                # as 13 and kept offering 13): say exactly what to do with it.
                n, unit = stated[0], p.selling_unit
                if n <= available:
                    message = (f"The retailer asked for {n:g} {unit}s, not {quantity:g}. {available} "
                               f"are in stock, so {n:g} can be supplied in full. Call set_item "
                               f"again with quantity {n:g}. Do not tell them stock is short.")
                else:
                    message = (f"The retailer asked for {n:g} {unit}s, but only {available} are in "
                               f"stock. Tell them so and ask if they want {available}; add it only "
                               f"after they agree.")
            return {"ok": False, "error": "quantity_not_stated", "said": said,
                    "stated_numbers": stated, "available_units": available, "message": message}
        if (named := self._brands_named(recent[-2:])) and p.brand not in named \
                and p.brand not in self._brands_named(self.agent_said[-1:]):
            # The retailer's own words name other brands, and this one was neither
            # said by them nor just suggested: the model's quote can't override that.
            out = {"ok": False, "error": "brand_not_said", "said": said,
                   "heard": recent[-1] if recent else "",
                   "message": (f"The retailer named {', '.join(sorted(named))}, not {p.brand}. "
                               f"Add the product they named (use find_product if unsure); do "
                               f"not ask them to choose between brands.")}
            asked = self.catalog.resolve(recent[-1] if recent else "")
            if asked.status == "matched":
                q = self.store.product(asked.sku)
                out["they_asked_for"] = {"sku": q.sku_id, "product": q.name, "pack_size": q.pack_size}
                out["message"] += f" They asked for {q.label} ({q.sku_id})."
            return out
        res = self.catalog.resolve(said)
        if res.status == "ambiguous":
            # the quote alone is unclear: allow it if it plus the retailer's
            # previous one or two utterances pins down exactly this SKU
            for k in (1, 2):
                ctx = self.catalog.resolve(" ".join([*recent[-k - 1:-1], said]))
                if ctx.status == "matched" and ctx.sku == sku:
                    return None
        cand = [c["sku"] for c in res.candidates]
        if res.status == "ambiguous" and sku in cand:
            return {"ok": False, "error": "pack_not_confirmed", "said": said,
                    "options": [f"{c['product']} {c['pack_size']}" for c in res.candidates],
                    "message": ("Their words match more than one product or pack size. Ask which "
                                "one; do not choose for them.")}
        if res.status == "matched" and res.sku != sku:
            other = self.store.product(res.sku)
            return {"ok": False, "error": "product_mismatch", "said": said,
                    "message": (f"Their words refer to {other.label}, not {p.label}. Add what they "
                                f"asked for, or confirm the change with them first.")}
        return None

    def _brands_named(self, texts: list[str]) -> set[str]:
        brands = {p.brand for p in self.store.products.values()}
        found = set()
        for t in texts:
            n = normalise(t or "")
            found |= {b for b in brands if re.search(rf"(?<!\w){re.escape(b.lower())}(?!\w)", n)}
        return found

    def set_item(self, sku: str, quantity: float, unit: str = "piece",
                 mode: str = "set", source: str = "retailer", said: str | None = None) -> dict:
        """Add a line or change its quantity. mode='set' replaces, 'add' increments.

        `said` is the retailer's words (or the suggestion they explicitly agreed
        to). When given (always, from the LLM), the line must be supported by it.
        """
        if (g := self._guard()):
            return g
        if sku not in self.store.products:
            return {"ok": False, "error": "unknown_sku",
                    "message": "Use find_product first to get a valid SKU."}
        p = self.store.product(sku)
        unit_n = (unit or "piece").strip().lower()
        if said is not None and unit_n not in config.UNCONVERTIBLE_UNITS:
            if (problem := self._evidence_problem(sku, quantity, said)):
                self._log("evidence_rejected", sku=sku, quantity=quantity,
                          error=problem["error"], said=said)
                return problem

        # --- unit conversion (CS07): only conversions that are certain
        qty = quantity
        if unit_n in config.UNCONVERTIBLE_UNITS:
            return {"ok": False, "error": "unit_needs_clarification", "unit": unit,
                    "message": (f"There is no {unit_n}-to-piece conversion for {p.label}. Do not "
                                f"guess. Ask how many {p.selling_unit}s they want.")}
        volume_units = {"litre", "litres", "liter", "l", "ltr", "kg", "kilo", "ml", "g", "gram"}
        known = (config.PIECE_UNITS | set(config.COUNT_UNITS) | volume_units
                 | {p.selling_unit.lower()})
        if unit_n not in known:
            return {"ok": False, "error": "unit_needs_clarification", "unit": unit,
                    "message": (f"Unit '{unit}' is not a known pack unit for {p.label}. Ask how "
                                f"many {p.selling_unit}s they want.")}
        if unit_n in config.COUNT_UNITS:
            qty = quantity * config.COUNT_UNITS[unit_n]
        elif unit_n in {"litre", "litres", "liter", "l", "ltr", "kg", "kilo", "ml", "g", "gram"}:
            pack = self.catalog.pack_of.get(sku)
            per = {"litre": 1000, "litres": 1000, "liter": 1000, "l": 1000, "ltr": 1000,
                   "kg": 1000, "kilo": 1000, "ml": 1, "g": 1, "gram": 1}[unit_n]
            dim = "vol" if unit_n in {"litre", "litres", "liter", "l", "ltr", "ml"} else "wt"
            total = quantity * per
            if not pack or pack[1] != dim or total % pack[0] != 0:
                return {"ok": False, "error": "unit_needs_clarification",
                        "message": (f"{quantity} {unit_n} does not divide into whole {p.pack_size} "
                                    f"packs. Ask how many packs they want.")}
            qty = total / pack[0]
        if qty != int(qty) or qty <= 0:
            return {"ok": False, "error": "invalid_quantity",
                    "message": "Quantity must be a whole number above zero. Ask again."}
        qty = int(qty)

        current = self.lines[sku].qty if sku in self.lines else 0
        new_qty = current + qty if mode == "add" else qty
        if new_qty < p.moq:
            return {"ok": False, "error": "below_moq", "moq": p.moq}

        # --- stock (CS03, CS13)
        available = self._available(sku)
        if available <= 0:
            self._log("out_of_stock", sku=sku)
            return {"ok": False, "error": "out_of_stock", "sku": sku, "product": p.label,
                    "alternatives": self.catalog.alternatives(
                        sku, self.store.distributor_stock(self.distributor_id)),
                    "message": ("Not available at the distributor. Say so plainly; offer one "
                                "relevant in-stock alternative only if it fits, without pressure.")}
        if new_qty > available:
            self._log("insufficient_stock", sku=sku, asked=new_qty, available=available)
            return {"ok": False, "error": "insufficient_stock", "sku": sku, "product": p.label,
                    "requested": new_qty, "available_units": available,
                    "message": (f"Only {available} available. Ask whether to take {available} "
                                f"now; the rest can be noted for a follow-up.")}

        self.lines[sku] = Line(sku, new_qty, self.lines[sku].source if sku in self.lines else source)
        self.version += 1
        self._log("set_item", sku=sku, qty=new_qty, mode=mode)
        out = {"ok": True, "line": self._line_view(self.lines[sku]), "cart": self.cart()}
        avg = self.avg_monthly.get(sku)
        if avg and new_qty > config.UNUSUAL_QTY_FACTOR * avg:
            out["warning"] = (f"{new_qty} is much higher than their usual ~{avg}/month. "
                              f"Confirm it once in the read-back ('{new_qty} pieces, right?' in "
                              "their language). "
                              f"Keep {new_qty} unless the retailer states a different number; do "
                              "not propose a smaller one yourself.")
        return out

    def remove_item(self, sku: str) -> dict:
        if (g := self._guard()):
            return g
        if sku not in self.lines:
            return {"ok": False, "error": "not_in_order", "cart": self.cart()}
        del self.lines[sku]
        self.version += 1
        self._log("remove_item", sku=sku)
        return {"ok": True, "cart": self.cart()}

    # --------------------------------------------- read-back + confirmation
    def read_back(self) -> dict:
        if (g := self._guard()):
            return g
        if not self.lines:
            return {"ok": False, "error": "empty_order"}
        if (u := self.upsell) and not self.upsell_nudged and u["sku"] not in self.lines \
                and not self._upsell_mentioned():
            self.upsell_nudged = True          # once only: never block the read-back twice
            self._log("upsell_nudge", sku=u["sku"])
            return {"ok": False, "error": "cross_sell_first",
                    "message": (f"Before the read-back, make the brief's suggestion once: "
                                f"{u['product']} {u['pack_size']}, a trial of {u['trial_qty']}, "
                                f"with its reason, in one sentence. Wait for their answer "
                                f"(add it only if they agree), then call read_back_order.")}
        self.read_back_version = self.version
        self._log("read_back", version=self.version)
        return {"ok": True, **self.cart(),
                "instruction": ("Read every line (product, pack size, quantity) and the total "
                                "value to the retailer, then ask for an explicit yes.")}

    def _upsell_mentioned(self) -> bool:
        """Has the agent already said the suggested product (and its pack, if
        another pack shares the name)?"""
        u = self.store.product(self.upsell["sku"])
        name = normalise(u.name).lower()
        shared = sum(p.name == u.name for p in self.store.products.values()) > 1
        size = re.match(r"[\d.]+", u.pack_size)
        for t in self.agent_said:
            n = normalise(t).lower()
            if name in n and (not shared or (size and size.group(0) in n)):
                return True
        return False

    def confirm_order(self, retailer_said: str) -> dict:
        """Place the order. Refused unless the current version was read back."""
        if (g := self._guard()):
            return g
        if not self.lines:
            return {"ok": False, "error": "empty_order"}
        if self.read_back_version != self.version:
            return {"ok": False, "error": "read_back_required",
                    "message": ("The order changed after the last read-back (or was never read "
                                "back). Call read_back and get a fresh explicit yes.")}
        # re-check stock at commit time (another call may have taken it)
        for line in self.lines.values():
            if line.qty > self._available(line.sku):
                return {"ok": False, "error": "stock_changed", "sku": line.sku,
                        "available_units": self._available(line.sku)}

        self.order_id = "ORD-" + datetime.now().strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:6].upper()
        cart = self.cart()
        record = {
            "order_id": self.order_id,
            "call_id": self.call_id,
            "retailer_id": self.retailer_id,
            "retailer_name": self.retailer["Retailer_Name"],
            "distributor_id": self.distributor_id,
            "created_at": _now(),
            "channel": "AI_TELECALL",
            "language": self.language,
            "lines": [{**l, "source": self.lines[l["sku"]].source} for l in cart["lines"]],
            "total_units": cart["total_units"],
            "total_value_inr": cart["total_value_inr"],
            "pricing_basis": "Distributor_Billing_Price_INR",
            "confirmation_status": "CONFIRMED",
            "confirmation_utterance": retailer_said,
        }
        self.store.insert("orders", {
            "order_id": self.order_id, "call_id": self.call_id,
            "retailer_id": self.retailer_id, "distributor_id": self.distributor_id,
            "created_at": record["created_at"], "language": self.language,
            "total_units": record["total_units"], "total_value_inr": record["total_value_inr"],
            "confirmation_status": "CONFIRMED", "channel": "AI_TELECALL",
            "record_json": json.dumps(record, ensure_ascii=False)})
        for i, l in enumerate(record["lines"], 1):
            self.store.insert("order_lines", {
                "order_id": self.order_id, "line_no": i, "sku_id": l["sku"],
                "product_name": l["product"], "pack_size": l["pack_size"],
                "quantity_units": l["quantity"], "unit_price_inr": l["unit_price_inr"],
                "line_value_inr": l["line_value_inr"], "source": l["source"]})
            self.store.deduct_stock(self.distributor_id, l["sku"], l["quantity"])
        self.store.insert("order_sync", {"order_id": self.order_id,
                                         "distributor_id": self.distributor_id,
                                         "status": "PENDING", "updated_at": _now()})
        self.store.commit()
        self._log("order_placed", order_id=self.order_id)
        return {"ok": True, "order": record,
                "next": ("Order placed. Now thank them, say the distributor will deliver, "
                         "and call end_call with outcome ORDER_PLACED in this same reply.")}

    # ---------------------------------------------------- non-order outcomes
    def create_task(self, task_type: str, details: str, due_at: str | None = None) -> dict:
        task_type = task_type.upper()
        if task_type not in TASK_TYPES:
            return {"ok": False, "error": "unknown_task_type", "allowed": sorted(TASK_TYPES)}
        if task_type == "CALLBACK" and not due_at:
            return {"ok": False, "error": "callback_time_required",
                    "message": "Ask when to call back and pass it as due_at."}
        existing = [t for t in self.store.open_tasks(self.retailer_id)
                    if t["task_type"] == "CALLBACK"] if task_type == "CALLBACK" else []
        if existing:
            # One open callback per retailer: a new request reschedules it, so the
            # sales queue never shows the same shop twice for the same follow-up.
            task_id = existing[-1]["task_id"]
            self.store.con.execute(
                "UPDATE tasks SET due_at=?, call_id=?, details=? WHERE task_id=?",
                (due_at, self.call_id,
                 f"{details} [rescheduled {_now()}; earlier: {existing[-1]['details'][:200]}]",
                 task_id))
        else:
            task_id = "T-" + uuid.uuid4().hex[:8].upper()
            self.store.insert("tasks", {
                "task_id": task_id, "call_id": self.call_id, "retailer_id": self.retailer_id,
                "task_type": task_type, "status": "OPEN", "due_at": due_at,
                "details": details, "created_at": _now()})
        if task_type == "DO_NOT_CALL":
            self.store.set_do_not_call(self.retailer_id)
        self.store.commit()
        self.tasks.append(task_id)
        self._log("task", task_id=task_id, task_type=task_type)
        closing = {"CALLBACK": "CALLBACK_SCHEDULED", "DO_NOT_CALL": "DO_NOT_CALL",
                   "ESCALATION": "ESCALATED", "WRONG_CONTACT": "WRONG_PERSON"}
        out = {"ok": True, "task_id": task_id, "task_type": task_type}
        if existing:
            out["rescheduled"] = True
        if task_type in closing:
            out["next"] = (f"Tell them what happens next, say goodbye, and call end_call with "
                           f"outcome {closing[task_type]} in this same reply.")
        else:
            out["next"] = "Tell them the team will follow up, then continue the call."
        return out

    def end_call(self, outcome: str, note: str = "") -> dict:
        outcome = outcome.upper()
        if outcome not in OUTCOMES:
            return {"ok": False, "error": "unknown_outcome", "allowed": sorted(OUTCOMES)}
        if outcome == "ORDER_PLACED" and not self.order_id:
            return {"ok": False, "error": "no_confirmed_order",
                    "message": "No order was confirmed. Choose the outcome that actually happened."}
        abandoned = self.cart() if self.lines and not self.order_id else None
        self.ended, self.outcome = True, outcome
        summary = {"outcome": outcome, "note": note, "order_id": self.order_id,
                   "tasks": self.tasks, "abandoned_cart": abandoned,
                   "identity_verified": self.identity_verified, "events": self.events}
        self.store.upsert_call({
            "call_id": self.call_id, "retailer_id": self.retailer_id,
            "started_at": self.started_at, "ended_at": _now(),
            "languages": ",".join(self.languages_used), "outcome": outcome,
            "order_id": self.order_id,
            "summary_json": json.dumps(summary, ensure_ascii=False, default=str)})
        self.store.commit()
        return {"ok": True, "outcome": outcome, "order_id": self.order_id}
