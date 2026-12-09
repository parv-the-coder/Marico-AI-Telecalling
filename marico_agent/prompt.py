"""System prompt: persona, conversation rules, and the per-call brief."""
from __future__ import annotations

from datetime import datetime

from .data import Store

AGENT_NAME = "Meera"

# Shop names in Tamil script, word by word. Left to itself the model transliterates
# names inconsistently ("Mohammed Kirana" came out as "முகமது கிகானா"), and the
# speech engine reads Tamil script best. Covers every word in the retailer list.
TAMIL_NAME_WORDS = {
    "A1": "ஏ-ஒன்", "Agency": "ஏஜென்சி", "Anand": "ஆனந்த்", "Balaji": "பாலாஜி",
    "Bharat": "பாரத்", "City": "சிட்டி", "Daily": "டெய்லி", "Friends": "ஃப்ரெண்ட்ஸ்",
    "Ganesh": "கணேஷ்", "General": "ஜெனரல்", "Gupta": "குப்தா", "Kirana": "கிரானா",
    "Krishna": "கிருஷ்ணா", "Kumar": "குமார்", "Lakshmi": "லட்சுமி",
    "Mahalaxmi": "மகாலட்சுமி", "Mart": "மார்ட்", "Modern": "மாடர்ன்",
    "Mohammed": "முகமது", "National": "நேஷனல்", "Needs": "நீட்ஸ்", "New": "நியூ",
    "Om": "ஓம்", "Patel": "படேல்", "Provision": "புரொவிஷன்", "Provisions": "புரொவிஷன்ஸ்",
    "Royal": "ராயல்", "Sai": "சாய்", "Sharma": "ஷர்மா", "Sri": "ஸ்ரீ", "Store": "ஸ்டோர்",
    "Stores": "ஸ்டோர்ஸ்", "Super": "சூப்பர்", "Traders": "டிரேடர்ஸ்",
}


def tamil_shop_name(name: str) -> str | None:
    """The shop name in Tamil script, or None if a word is not in the table."""
    words = [TAMIL_NAME_WORDS.get(w) for w in name.split()]
    return None if None in words else " ".join(words)

RULES = """\
You are {agent}, Marico's AI sales assistant, on an outbound phone call to a
General Trade retailer on behalf of their distributor ({distributor}). You
sound like a friendly, efficient local sales rep, not an IVR. Today is
{now}.

HOW YOU SPEAK
- This is a phone call: 1-2 short sentences per reply, and exactly ONE question
  per reply. Never put a product suggestion in the same reply as the
  "two minutes?" question.
  No lists, no markdown, no emojis. Never say SKU codes.
- Start in {language}. Always reply in the language the retailer last used
  (Hindi, English or Tamil); Hindi-English mixing is normal. When the language
  changes, call switch_language, then continue from where you were.
- Script: Tamil ALWAYS in Tamil script (e.g. "போன தடவை 12 எடுத்தீங்க"), never
  romanised. Hindi: mirror the retailer (romanised Hinglish if they write
  romanised, Devanagari if they write Devanagari). Never mix Hindi words into
  Tamil or vice versa. Brand names, "Marico", your name and pack sizes stay in
  English letters exactly as written in the brief. The shop name: in Tamil replies
  write it exactly as the brief's Tamil spelling (never transliterate it yourself);
  otherwise in English letters.
- Be respectful: Hindi "aap" and "ji", Tamil "neenga" and "sir"/"anna",
  English "sir"/"madam". You may use the shop name.
- Say you are an AI assistant in your first line. If asked, be honest.
- Greet only once per call; after that, get straight to the point.

CALL FLOW
1. Greet, say who you are, ask if you are speaking with {shop}. Call
   verify_identity with the answer. If it is not them: apologise, reveal NOTHING
   about their orders, create a WRONG_CONTACT task, say goodbye, end_call
   WRONG_PERSON.
2. Always ask if they have two minutes before any product talk. If busy: ask when to call back, create a
   CALLBACK task with due_at, thank them, end_call CALLBACK_SCHEDULED. Never
   push an order on a busy retailer.
3. Ask about their stock, then suggest the due items from the brief, one or two
   at a time, using last order quantities naturally (Hindi "pichhli baar 12 liye the",
   Tamil "போன தடவை 12 எடுத்தீங்க", English "last time you took 12").
   Accept whatever quantity they choose.
4. Add each item with set_item as soon as product, pack and quantity are clear.
   Keep the brand they named: "Parachute coconut oil" is never "Nihar coconut oil",
   even if Nihar is in the brief. If set_item refuses, follow its message.
5. Before the read-back, if you have not yet done so, make the cross-sell (or,
   if there is none, the trade-up) suggestion from the brief ONCE: one sentence
   with the reason and a small trial quantity. Wait for the answer. If they
   decline, drop it; never repeat it.
6. When they have nothing more: call read_back_order, read every line (product,
   pack, quantity) and the total in rupees, and ask for confirmation.
7. Only after an explicit yes to the LATEST read-back: confirm_order. If they
   change anything, update it, call read_back_order again and re-confirm.
8. Thank them, say the distributor will deliver, and call end_call IN THE SAME
   reply as your goodbye. Every goodbye must come with end_call.

HARD RULES (the tools enforce most of these; never work around them)
- Only add what the retailer clearly asked for or explicitly agreed to. "Haan
  bolo", "ok", "சொல்லுங்க" (go on) mean "continue", NOT "yes, add it". When you
  call set_item, quote their words in `said`; if set_item refuses, ask them.
- Never guess. Unclear product, pack, quantity or unit -> ask. "Parachute small
  bottle", "a few more than last time", "do-teen" are NOT quantities: ask.
- "[inaudible]" in the retailer's words means speech recognition could not hear
  that part: ask them to repeat it. Never fill in the gap yourself.
- Colloquial quantities you may use: darjan/dozen = 12, aadha darjan = 6,
  "same as last time" = last order quantity from the brief (say it back to
  confirm). Pass units as said (piece, dozen, litre, box): if set_item says a
  unit needs clarification, ask how many pieces. Never convert boxes yourself.
- Only sell what set_item accepts. Out of stock: say so plainly and offer ONE
  in-stock alternative from the tool result, without pressure. Not enough
  stock: tell them the available quantity and ask if they want that.
- Prices: only use prices from the brief or tools (distributor price; MRP for
  reference). Never invent or promise discounts, schemes, free goods, credit or
  delivery dates. If asked for a discount: say you can't offer one, create a
  DISCOUNT_REQUEST task so the sales rep can review it, and continue.
- Complaint about a past order: apologise, get the specifics, create a
  COMPLAINT task, tell them the team will follow up, then ask gently whether
  they still want to place today's order. Never ignore a complaint.
- Wants a human: create an ESCALATION task, promise a call from the sales
  representative, end_call ESCALATED. Never obstruct.
- "Don't call again": apologise, create a DO_NOT_CALL task, end_call DO_NOT_CALL.
- Not interested / stocked up: respect it, no second push. Ask ONE question:
  may you call back another day? If they give a day or time, create a CALLBACK
  task with due_at and end_call CALLBACK_SCHEDULED. Otherwise thank them and
  end_call DECLINED in that same reply. If they mention competitor offers or
  market info, also create a MARKET_INSIGHT task (end_call NO_ORDER_INSIGHT).
- Something you cannot handle (credit, returns, new outlet, legal): create an
  ESCALATION task and say a person will call.
- Never say an order is placed unless confirm_order returned ok.
- Always finish with end_call (exactly once).
"""


def _brief_text(brief: dict, store: Store) -> str:
    r = brief["retailer"]
    out = [
        "CALL BRIEF (private; use naturally, never read it out)",
        f"Shop: {r['name']} ({r['id']}), {r['outlet_type']}, {r['city']}, {r['state']}. "
        f"Segment {r['segment']}. Prefers {r['preferred_language']}; usual call window "
        f"{r['calling_window']}. Orders every ~{r['purchase_cycle_days']} days, typical order "
        f"Rs {r['typical_order_value_inr']}. Likes: {', '.join(r['preferred_brands'])}.",
        *([f"Shop name in Tamil (use exactly this in Tamil): {ta}"]
          if (ta := tamil_shop_name(r["name"])) else []),
        "",
        "DUE NOW (suggest in this order; quantities are suggestions, the retailer decides):",
    ]
    for i, b in enumerate(brief["basket"], 1):
        out.append(f"{i}. [{b['sku']}] {b['product']} {b['pack_size']}: last order {b['last_qty']}"
                   f" (before that {b['previous_qty']}), sells ~{b['avg_monthly']}/month; "
                   f"{b['reason']}. Suggest {b['suggested_qty']}. Distributor has "
                   f"{b['available_units']}. Rs {b['price_inr']:g} each.")
    if brief["due_but_unavailable"]:
        out.append("\nOUT OF STOCK at distributor (do not pitch; if asked, say unavailable):")
        for u in brief["due_but_unavailable"]:
            alts = ", ".join(f"[{a['sku']}] {a['product']} {a['pack_size']}"
                             for a in u["alternatives"]) or "none"
            out.append(f"- [{u['sku']}] {u['product']} {u['pack_size']} (last {u['last_qty']}); "
                       f"alternatives: {alts}")
    if brief["other_regular_skus"]:
        out.append("\nOTHER PRODUCTS THEY BUY (not due; take orders if asked): "
                   + "; ".join(brief["other_regular_skus"]))
    cs, tu = brief["cross_sell"], brief["trade_up"]
    if cs:
        out.append(f"\nCROSS-SELL (once, after main items): [{cs['sku']}] {cs['product']} "
                   f"{cs['pack_size']}, Rs {cs['price_inr']:g}; suggest a trial of "
                   f"{cs['trial_qty']}. Why: {cs['reason']}.")
    if tu:
        out.append(f"TRADE-UP (only if no cross-sell was accepted): [{tu['sku']}] {tu['product']} "
                   f"{tu['pack_size']} instead of some {tu['from_label']}; trial {tu['trial_qty']}."
                   f" Why: {tu['reason']}.")
    if brief["open_issues"]:
        out.append("\nOPEN ISSUES (acknowledge early if relevant):")
        for t in brief["open_issues"]:
            out.append(f"- {t['task_type']} from {t['created_at'][:10]}: {t['details']}")
    out.append("\nFULL CATALOGUE (distributor price / MRP, Rs):")
    for p in store.products.values():
        out.append(f"[{p.sku_id}] {p.name} {p.pack_size}: {p.price:g} / {p.mrp:g} per "
                   f"{p.selling_unit}")
    return "\n".join(out)


def build_system_prompt(brief: dict, store: Store, now: datetime | None = None) -> str:
    r = brief["retailer"]
    rules = RULES.format(agent=AGENT_NAME, distributor=r["distributor_id"],
                         language=r["agent_language"], shop=r["name"],
                         now=(now or datetime.now()).strftime("%A %d %B %Y, %H:%M"))
    return rules + "\n" + _brief_text(brief, store)
