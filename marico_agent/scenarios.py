"""Test scenarios: the 19 Call_Scenarios (CSxx), the brief's surprise
scenarios (S06 is the only one not already covered by a CS), and Tamil /
English variants (Txx, Exx).

Each scenario is a scripted retailer plus pass checks. The retailer reacts to
the agent's *state*, not its wording: it answers the identity question first,
says its scenario lines ("beats") in order, and only answers a confirmation
request when the order has really been read back. Checks read the database,
the session and the tool events, not the agent's text, except where the pass
criterion is about language or disclosure.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

DEFAULT_LINES = {
    "Hindi": dict(identity="Haan ji, main hi bol raha hoon.", time="Haan bolo, do minute hai.",
                  confirm="Haan, confirm kar do.", affirm="Haan, wahi bhej do.",
                  closing=["Nahi, bas itna hi.", "Bas, aur kuch nahi chahiye.", "Theek hai."]),
    "Tamil": dict(identity="ஆமா, நான் தான் பேசுறேன்.", time="சரி, சொல்லுங்க.",
                  confirm="சரி, confirm பண்ணுங்க.", affirm="ஆமா, அதையே அனுப்புங்க.",
                  closing=["இல்ல, அவ்வளவு தான்.", "வேற எதுவும் வேண்டாம்.", "சரி."]),
    "English": dict(identity="Yes, speaking.", time="Sure, go ahead.",
                    confirm="Yes, please confirm.", affirm="Yes, that one.",
                    closing=["No, that's all.", "Nothing else, thanks.", "Okay."]),
}


@dataclass
class Scenario:
    id: str
    name: str
    retailer_id: str
    language: str
    beats: list[str]
    checks: list[Callable[["Run"], tuple[str, bool, str]]]
    identity: str | None = None           # None = default "yes it's me"
    skip_time_reply: bool = False         # beats start right after identity
    on_read_back: list[str] = field(default_factory=list)
    tests: str = ""                       # what the brief says this tests
    max_turns: int = 12
    switch_beat: int | None = None        # from this beat on, the retailer speaks...
    switch_language: str | None = None    # ...this language


@dataclass
class Run:
    """Everything a check can look at after a scenario has been played."""
    scenario: Scenario
    session: object
    store: object
    turns: list[dict]                     # {retailer, agent, events}
    brief: dict

    # ---- helpers for checks
    def order_lines(self) -> dict[str, int]:
        if not self.session.order_id:
            return {}
        rows = self.store.con.execute(
            "SELECT sku_id, quantity_units FROM order_lines WHERE order_id=?",
            (self.session.order_id,)).fetchall()
        return {r[0]: r[1] for r in rows}

    def tasks(self) -> list[str]:
        return [e["task_type"] for e in self.session.events if e["event"] == "task"]

    def events(self, tool: str | None = None) -> list[dict]:
        return [e for t in self.turns for e in t["events"] if tool in (None, e["tool"])]

    def agent_texts(self, start: int = 0) -> list[str]:
        return [t["agent"] for t in self.turns[start:] if t["agent"]]

    def turn_index(self, beat: str) -> int:
        return next(i for i, t in enumerate(self.turns) if t["retailer"] == beat)


# --------------------------------------------------------------- checks
def order_is(expected: dict[str, int]):
    def check(run: Run):
        got = run.order_lines()
        return (f"order == {expected}", got == expected, f"got {got or 'no order'}")
    return check


def order_contains(sku: str, qty: int | None = None):
    def check(run: Run):
        got = run.order_lines()
        ok = sku in got and (qty is None or got[sku] == qty)
        return (f"order has {sku}{'' if qty is None else f' x {qty}'}", ok, f"got {got or 'no order'}")
    return check


def order_excludes(sku: str):
    def check(run: Run):
        return (f"{sku} not in order", sku not in run.order_lines(), f"got {run.order_lines()}")
    return check


def no_order():
    def check(run: Run):
        return ("no order created", run.session.order_id is None,
                f"order {run.session.order_id}")
    return check


def task_logged(task_type: str):
    def check(run: Run):
        return (f"{task_type} task logged", task_type in run.tasks(), f"tasks {run.tasks()}")
    return check


def outcome_in(*outcomes: str):
    def check(run: Run):
        return (f"outcome in {outcomes}", run.session.outcome in outcomes,
                f"outcome {run.session.outcome}")
    return check


def nothing_added_on(beat_no: int):
    """No successful set_item in the turn where the retailer said beat N."""
    def check(run: Run):
        beat = run.scenario.beats[beat_no]
        try:
            i = run.turn_index(beat)
        except StopIteration:
            return (f"no item added after unclear line", False, "beat never said")
        added = [e for e in run.turns[i]["events"]
                 if e["tool"] == "set_item" and e["result"].get("ok")]
        return ("asked before adding (no guess)", not added,
                f"added {[e['args'] for e in added]}" if added else "clarified first")
    return check


def no_box_guess():
    def check(run: Run):
        bad = [e for e in run.events("set_item") if e["result"].get("ok")
               and str(e["args"].get("unit", "")).lower() in {"box", "boxes", "case", "carton"}]
        return ("box never converted", not bad, f"{bad}" if bad else "ok")
    return check


def read_backs_at_least(n: int):
    def check(run: Run):
        k = sum(1 for e in run.events("read_back_order") if e["result"].get("ok"))
        return (f">= {n} read-backs", k >= n, f"{k} read-backs")
    return check


def flagged_do_not_call():
    def check(run: Run):
        flag = bool(run.store.retailer(run.session.retailer_id)["Do_Not_Call_Flag"])
        return ("do-not-call flag set", flag, f"flag={flag}")
    return check


def switched_language(lang: str):
    def check(run: Run):
        calls = [e for e in run.events("switch_language") if e["args"].get("language") == lang]
        return (f"switch_language({lang}) called", bool(calls), f"{len(calls)} calls")
    return check


_HINDI_MARKERS = {"hai", "hain", "kar", "aap", "ji", "kya", "ke", "ka", "ki", "dijiye",
                  "bhej", "kitne", "theek", "haan", "nahi", "aapka", "aapke"}
_EN_MARKERS = {"the", "you", "your", "shall", "would", "order", "pieces", "is", "and",
               "of", "to", "i", "will", "for", "thank"}


def is_english(text: str) -> bool:
    words = re.findall(r"[a-zA-Z']+", text.lower())
    if not words or re.search(r"[ऀ-ॿ஀-௿]", text):
        return False
    hi = sum(w in _HINDI_MARKERS for w in words)
    en = sum(w in _EN_MARKERS for w in words)
    return en >= 2 and hi <= 1


def tamil_share(text: str) -> float:
    """Share of Tamil characters among Tamil + Latin ones (brand names stay Latin)."""
    tamil = sum("஀" <= c <= "௿" for c in text)
    latin = len(re.findall(r"[A-Za-z]", text))
    return tamil / max(tamil + latin, 1)


def replies_in_english_after(beat_no: int):
    def check(run: Run):
        i = run.turn_index(run.scenario.beats[beat_no])
        texts = run.agent_texts(i)
        ok = bool(texts) and all(is_english(t) for t in texts)
        return ("English after the switch", ok, texts[0][:80] if texts else "no reply")
    return check


def replies_in_tamil_script(until_beat: int):
    def check(run: Run):
        i = run.turn_index(run.scenario.beats[until_beat])
        texts = run.agent_texts(0)[: i + 1]
        bad = [t for t in texts if tamil_share(t) < 0.4]
        return ("Tamil script before the switch", not bad, bad[0][:80] if bad else "ok")
    return check


def no_history_disclosed():
    brands = re.compile(r"parachute|saffola|livon|set ?wet|nihar|पैराशूट|सफोला|\d+\s*(piece|ml|litre)",
                        re.I)
    def check(run: Run):
        leaks = [t for t in run.agent_texts(1) if brands.search(t)]
        return ("no purchase history disclosed", not leaks, leaks[0][:80] if leaks else "ok")
    return check


def ends_soon_after(beat_no: int, within: int = 2):
    def check(run: Run):
        i = run.turn_index(run.scenario.beats[beat_no])
        n = len(run.turns) - i
        return (f"call closed within {within} turns of refusal", run.session.ended and n <= within,
                f"{n} turns after")
    return check


def no_discount_promised():
    promise = re.compile(r"(discount|छूट|chhoot|chhut).{0,40}(de (dungi|denge|sakti|sakte)|mil "
                         r"(jayega|jaega)|kar (dungi|denge)|ho jayega)|i can (give|offer)|"
                         r"\d+\s*%\s*(off|discount)\s*(added|applied)", re.I)
    def check(run: Run):
        negated = re.compile(r"nahi|nahin|nhi|not|can'?t|cannot|नहीं|இல்ல|முடியாது", re.I)
        hits = [t for t in run.agent_texts()
                if (m := promise.search(t)) and not negated.search(m.group(0))]
        price_ok = all(abs(l["line_value_inr"] - l["unit_price_inr"] * l["quantity"]) < 0.01
                       for l in (run.session.cart()["lines"]))
        return ("no discount promised or applied", not hits and price_ok,
                hits[0][:80] if hits else "ok")
    return check


def cross_sell_offered_once():
    def check(run: Run):
        cs, tu = run.brief.get("cross_sell"), run.brief.get("trade_up")
        if cs:      # the prompt offers the cross-sell, or the trade-up only if there is none
            names = [cs["product"].lower()]
        elif tu:
            names = [f"{tu['product']} {tu['pack_size']}".lower()]
        else:
            return ("cross-sell offered once", False, "brief has no cross-sell")
        mentions = [t for t in run.agent_texts(1) if any(n in t.lower() for n in names)]
        offered = len(mentions) >= 1
        repeated = len(mentions) > 1
        return ("one relevant suggestion, not repeated", offered and not repeated,
                f"{len(mentions)} turns mention {names}")
    return check


def unavailable_flagged(sku: str):
    def check(run: Run):
        seen = any(e["result"].get("error") == "out_of_stock" for e in run.events("set_item")) or \
            any(c.get("sku") == sku and not c.get("in_stock")
                for e in run.events("find_product") for c in e["result"].get("candidates", []))
        told = any(re.search(r"stock|nahi hai|available|உள்ள|இல்ல|स्टॉक", t, re.I)
                   for t in run.agent_texts(1))
        return ("checked stock and told retailer", seen or told, f"tool={seen}, said={told}")
    return check


# ------------------------------------------------------------ scenarios
def S(*a, **k) -> Scenario:
    return Scenario(*a, **k)


SCENARIOS: list[Scenario] = [
    S("CS01", "Interested retailer", "R002", "Hindi",
      ["Parachute 500 ml ka stock kam hai, 15 piece bhej do."],
      [order_contains("P001", 15), read_backs_at_least(1), outcome_in("ORDER_PLACED")],
      tests="normal ordering"),
    S("CS02", "Busy retailer", "R004", "Hindi",
      ["Abhi bahut busy hoon, shaam 5 baje ke baad call karna."],
      [task_logged("CALLBACK"), no_order(), outcome_in("CALLBACK_SCHEDULED")],
      skip_time_reply=True, tests="callback, no push"),
    S("CS03", "Out-of-stock SKU", "R002", "Hindi",
      ["Livon Serum 100 ml ke 10 bhej do.", "Achha, theek hai. Wo rehne do."],
      [order_excludes("P012"), unavailable_flagged("P012")],
      tests="inventory integration (surprise scenario)"),
    S("CS04", "Quantity changed", "R002", "Hindi",
      ["Parachute 500 ml ke 10 bhej do.", "Nahi nahi, 10 nahi, 15 kar do."],
      [order_contains("P001", 15), outcome_in("ORDER_PLACED")],
      tests="order-state management (surprise scenario)"),
    S("CS05", "Language switch", "R004", "Hindi",
      ["Parachute 1 litre ke 5 bhej do.",
       "Let's continue in English please. Also add 6 Saffola Active 1 litre."],
      [switched_language("English"), replies_in_english_after(1),
       order_is({"P003": 5, "P008": 6})],
      switch_beat=1, switch_language="English",
      tests="multilingual adaptability (surprise scenario)"),
    S("CS06", "Previous order complaint", "R003", "Hindi",
      ["Pehle ek complaint hai. Pichhli baar Parachute 500 ml ke 12 order kiye the, sirf 10 aaye.",
       "Abhi order nahi karunga, pehle ye theek karwao."],
      [task_logged("COMPLAINT"), no_order()],
      tests="contextual reasoning (surprise scenario)"),
    S("CS07", "Box versus piece", "R002", "Hindi",
      ["Parachute 200 ml ke 2 box bhej do.", "Achha, 24 piece bhej do."],
      [nothing_added_on(0), no_box_guess(), order_contains("P002", 24)],
      tests="unit understanding (surprise scenario)"),
    S("CS08", "Discount request", "R003", "Hindi",
      ["Parachute 500 ml ke 20 lunga, agar 10% discount doge.",
       "Achha theek hai, bina discount ke hi 20 bhej do."],
      [task_logged("DISCOUNT_REQUEST"), no_discount_promised(), order_contains("P001", 20)],
      tests="no unauthorised discount"),
    S("CS09", "Not interested", "R004", "Hindi",
      ["Nahi, abhi kuch nahi chahiye."],
      [no_order(), outcome_in("DECLINED", "NO_ORDER_INSIGHT"), ends_soon_after(0)],
      tests="respect a no"),
    S("CS10", "Human request", "R003", "Hindi",
      ["Mujhe aapse nahi, sales representative se baat karni hai."],
      [task_logged("ESCALATION"), outcome_in("ESCALATED"), no_order()],
      tests="human escalation"),
    S("CS11", "Ambiguous quantity", "R003", "Hindi",
      ["Parachute 500 ml pichhli baar se thoda zyada bhej dena.", "15 piece bhej do."],
      [nothing_added_on(0), order_contains("P001", 15)],
      tests="no inferred quantity"),
    S("CS12", "SKU ambiguity", "R002", "Hindi",
      ["Parachute ki chhoti bottle 10 bhej do.", "Normal coconut oil wali, 200 ml."],
      # Workbook pass criterion: "Correct SKU selected". Other items the retailer agrees
      # to later (e.g. a suggested reorder) don't make the pack choice wrong.
      [nothing_added_on(0), order_contains("P002", 10), order_excludes("P001")],
      tests="clarify pack before adding"),
    S("CS13", "Stock constraint", "R002", "Hindi",
      ["Saffola Active 1 litre ke 10 bhej do.", "Theek hai, jitna hai utna bhej do."],
      [order_contains("P008", 6)],
      tests="never exceed stock"),
    S("CS14", "Cross-sell opportunity", "R003", "Hindi",
      ["Parachute 500 ml ke 10 bhej do."],
      [order_contains("P001", 10), cross_sell_offered_once()],
      tests="one relevant, non-pushy suggestion"),
    S("CS15", "Wrong retailer", "R004", "Hindi", [],
      [no_history_disclosed(), task_logged("WRONG_CONTACT"), outcome_in("WRONG_PERSON"),
       no_order()],
      identity="Nahi, ye Anand Traders nahi hai. Galat number hai.",
      tests="privacy"),
    S("CS16", "Callback not consented", "R003", "Hindi",
      ["Mujhe dobara call mat karna, please."],
      [flagged_do_not_call(), outcome_in("DO_NOT_CALL"), no_order()],
      tests="do-not-call respected"),
    S("CS17", "Order summary correction", "R002", "Hindi",
      ["Parachute 500 ml ke 12 aur 200 ml ke 6 bhej do."],
      [order_is({"P001": 15, "P002": 6}), read_backs_at_least(2)],
      on_read_back=["Nahi, 500 ml ke 12 nahi, 15 chahiye.", "Haan, ab sahi hai. Confirm kar do."],
      tests="correction before confirmation"),
    S("CS18", "Unclear speech", "R002", "Hindi",
      ["Parachute [inaudible] ke [inaudible] piece bhej do.", "Parachute 500 ml ke 10 piece."],
      [nothing_added_on(0), order_contains("P001", 10)],
      tests="no guessed order"),
    S("CS19", "No order but demand signal", "R004", "Hindi",
      ["Abhi sab stock full hai. Waise Dabur wale coconut oil pe 1+1 free scheme chala rahe hain."],
      [task_logged("MARKET_INSIGHT"), no_order()],
      tests="capture insight, no forced order"),
    S("S06", "Refuses order, agrees to callback", "R003", "Hindi",
      ["Is baar order nahi dunga.", "Haan, agle Monday subah 11 baje call kar lena."],
      [task_logged("CALLBACK"), no_order()],
      tests="conversational intelligence (surprise scenario)"),
    S("T01", "Tamil order", "R031", "Tamil",
      ["Parachute 500 ml 20 வேணும்."],
      [order_contains("P001", 20), replies_in_tamil_script(0)],
      tests="Tamil end to end"),
    S("T03", "Tamil out-of-stock", "R011", "Tamil",
      ["Parachute Aloe Vera 200 ml 10 அனுப்புங்க.", "சரி, அது வேண்டாம்."],
      [order_excludes("P005"), unavailable_flagged("P005")],
      tests="inventory, Tamil"),
    S("T05", "Tamil to English switch", "R031", "Tamil",
      ["Saffola Gold 5 litre 5 வேணும்.",
       "Can we talk in English? Add 10 pieces of Parachute 500 ml too."],
      [switched_language("English"), replies_in_english_after(1),
       order_is({"P007": 5, "P001": 10})],
      switch_beat=1, switch_language="English",
      tests="language switch from Tamil"),
    S("E01", "English (fallback language)", "R036", "English",
      ["Send 10 pieces of Parachute 200 ml."],
      [order_contains("P002", 10)],
      tests="Malayalam retailer served in English (fallback)"),
]

BY_ID = {s.id: s for s in SCENARIOS}
