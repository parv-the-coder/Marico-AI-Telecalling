"""Tools exposed to the LLM. Each one is a thin wrapper over CallSession.

Descriptions are written for the model: they say *when* to use the tool,
not only what it does. Schemas use the OpenAPI subset Gemini accepts.
"""
from __future__ import annotations

from typing import Any, Callable

from .order import OUTCOMES, CallSession

TASK_CHOICES = ["CALLBACK", "COMPLAINT", "ESCALATION", "DISCOUNT_REQUEST",
                "MARKET_INSIGHT", "DO_NOT_CALL", "WRONG_CONTACT"]

DECLARATIONS: list[dict] = [
    {
        "name": "verify_identity",
        "description": ("Record whether the person on the phone confirmed they are the named "
                        "retailer/shop. Call once they answer your identity question. If false, "
                        "do not reveal any purchase history or order details."),
        "parameters": {"type": "object", "properties": {
            "confirmed": {"type": "boolean"}}, "required": ["confirmed"]},
    },
    {
        "name": "switch_language",
        "description": ("Call when the retailer switches language (e.g. Hindi to English) so the "
                        "voice changes too. Keep the conversation context; just change language."),
        "parameters": {"type": "object", "properties": {
            "language": {"type": "string", "enum": ["Hindi", "English", "Tamil"]}},
            "required": ["language"]},
    },
    {
        "name": "find_product",
        "description": ("Resolve what the retailer said into an exact SKU, with live distributor "
                        "stock. Use for any product not already listed with its SKU in the call "
                        "brief, or when the pack size is unclear. Pass the name in English/roman "
                        "letters (e.g. 'Parachute coconut oil') and the pack size separately if "
                        "said. If status is 'ambiguous' or 'pack_not_available', ask the retailer "
                        "to choose; never pick for them."),
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "product/brand words, e.g. 'Saffola Gold'"},
            "pack_size": {"type": "string", "description": "e.g. '500 ml', '1 litre', '1 kg'"}},
            "required": ["query"]},
    },
    {
        "name": "set_item",
        "description": ("Add a product to the order or change its quantity. Use only after the "
                        "retailer clearly stated product, pack and quantity. mode 'set' replaces "
                        "the quantity (use for corrections like 'make it 15'); 'add' increments "
                        "('5 more'). The tool checks stock, units, and that `said` really states "
                        "this product, pack and quantity; if it refuses, ask the retailer."),
        "parameters": {"type": "object", "properties": {
            "sku": {"type": "string"},
            "quantity": {"type": "number",
                         "description": "the count the retailer said, in `unit`"},
            "unit": {"type": "string",
                     "description": ("what the count refers to, as said: piece, packet, dozen, "
                                     "box, or litre/kg ONLY for a total volume ('10 litre Saffola "
                                     "Gold'). In 'Saffola Gold 5 litre ke 5', 5 litre is the pack "
                                     "size, so unit is 'piece' and quantity 5. Never convert "
                                     "boxes yourself.")},
            "said": {"type": "string",
                     "description": ("the retailer's exact words stating product, pack and "
                                     "quantity, quoted (combine their earlier words if needed). If "
                                     "they agreed to YOUR suggestion, quote your suggestion, e.g. "
                                     "'Saffola Active 1 litre 4 piece' + 'haan'.")},
            "mode": {"type": "string", "enum": ["set", "add"]},
            "source": {"type": "string", "enum": ["retailer", "recommended", "cross_sell",
                                                  "trade_up"],
                       "description": "why this line exists: retailer asked, or it was your suggestion"}},
            "required": ["sku", "quantity", "said"]},
    },
    {
        "name": "remove_item",
        "description": "Remove a product the retailer no longer wants from the order.",
        "parameters": {"type": "object", "properties": {"sku": {"type": "string"}},
                       "required": ["sku"]},
    },
    {
        "name": "read_back_order",
        "description": ("Get the final order to read back: every line and the total value. Call "
                        "this when the retailer has nothing more to add, and again after ANY "
                        "change. Then read it out and ask for an explicit yes."),
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "confirm_order",
        "description": ("Place the order. Only after you read back the latest order and the "
                        "retailer explicitly agreed (e.g. 'haan, confirm', 'yes', 'sari'). "
                        "Pass their exact words."),
        "parameters": {"type": "object", "properties": {
            "retailer_said": {"type": "string"}}, "required": ["retailer_said"]},
    },
    {
        "name": "create_task",
        "description": ("Record a follow-up for the human sales team. CALLBACK: retailer asked to "
                        "be called later (due_at required, ISO datetime). COMPLAINT: a problem "
                        "with a past order/delivery. ESCALATION: retailer wants a human or you "
                        "cannot handle the request. DISCOUNT_REQUEST: they asked for a discount or "
                        "scheme you cannot offer. MARKET_INSIGHT: competitor activity, demand or "
                        "pricing info they shared. DO_NOT_CALL: they asked not to be called again. "
                        "WRONG_CONTACT: the number does not belong to this retailer."),
        "parameters": {"type": "object", "properties": {
            "task_type": {"type": "string", "enum": TASK_CHOICES},
            "details": {"type": "string", "description": "specifics in English, for a human"},
            "due_at": {"type": "string", "description": "ISO datetime, CALLBACK only"}},
            "required": ["task_type", "details"]},
    },
    {
        "name": "end_call",
        "description": ("Close the call record. Call exactly once, at the end, after saying "
                        "goodbye. ORDER_PLACED only if confirm_order succeeded."),
        "parameters": {"type": "object", "properties": {
            "outcome": {"type": "string", "enum": sorted(OUTCOMES)},
            "note": {"type": "string", "description": "one-line summary in English"}},
            "required": ["outcome"]},
    },
]


def dispatch(session: CallSession, name: str, args: dict[str, Any]) -> dict:
    """Run one tool call. Errors become tool results, never exceptions."""
    handlers: dict[str, Callable[..., dict]] = {
        "verify_identity": lambda a: session.verify_identity(bool(a["confirmed"])),
        "switch_language": lambda a: session.set_language(a["language"]),
        "find_product": lambda a: session.find_product(a["query"], a.get("pack_size")),
        "set_item": lambda a: session.set_item(
            str(a["sku"]).upper(), float(a["quantity"]), a.get("unit") or "piece",
            a.get("mode") or "set", a.get("source") or "retailer", str(a.get("said") or "")),
        "remove_item": lambda a: session.remove_item(str(a["sku"]).upper()),
        "read_back_order": lambda a: session.read_back(),
        "confirm_order": lambda a: session.confirm_order(a.get("retailer_said", "")),
        "create_task": lambda a: session.create_task(a["task_type"], a.get("details", ""),
                                                     a.get("due_at")),
        "end_call": lambda a: session.end_call(a["outcome"], a.get("note", "")),
    }
    if name not in handlers:
        return {"ok": False, "error": "unknown_tool", "tool": name}
    try:
        return handlers[name](args or {})
    except (KeyError, TypeError, ValueError) as e:
        return {"ok": False, "error": "bad_arguments", "detail": str(e)}
