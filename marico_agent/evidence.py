"""Evidence checks: did the retailer actually say this quantity and product?

The LLM passes `said`, the retailer's own words (or the agent's suggestion
the retailer explicitly agreed to). The order engine refuses a line when
those words do not support it, so a quantity the model inferred ("a little
more than last time" -> 10) or a pack size it guessed ("small bottle" ->
200 ml) cannot reach the order, however the model behaves (CS11, CS12).
"""
from __future__ import annotations

import re

_HINDI = {
    "ek": 1, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6,
    "chhah": 6, "chah": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10, "gyarah": 11,
    "barah": 12, "baarah": 12, "terah": 13, "chaudah": 14, "pandrah": 15, "solah": 16,
    "satrah": 17, "atharah": 18, "unnees": 19, "bees": 20, "pachees": 25, "pachchees": 25,
    "tees": 30, "chalis": 40, "chaalis": 40, "pachas": 50, "pachaas": 50, "sau": 100,
    "एक": 1, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "छः": 6, "सात": 7,
    "आठ": 8, "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12, "तेरह": 13, "चौदह": 14,
    "पंद्रह": 15, "पन्द्रह": 15, "सोलह": 16, "सत्रह": 17, "अठारह": 18, "उन्नीस": 19, "बीस": 20,
    "पच्चीस": 25, "तीस": 30, "चालीस": 40, "पचास": 50, "साठ": 60, "सौ": 100,
}
_ENGLISH = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15,
    "twenty": 20, "twenty five": 25, "thirty": 30, "forty": 40, "fifty": 50, "hundred": 100,
    "a dozen": 1, "a couple": 2,
}
_TAMIL = {
    "ஒன்று": 1, "ஒரு": 1, "ஒண்ணு": 1, "இரண்டு": 2, "ரெண்டு": 2, "மூன்று": 3, "மூணு": 3,
    "நான்கு": 4, "நாலு": 4, "ஐந்து": 5, "அஞ்சு": 5, "ஆறு": 6, "ஏழு": 7, "எட்டு": 8,
    "ஒன்பது": 9, "ஒம்போது": 9, "பத்து": 10, "பன்னிரண்டு": 12, "பதினைந்து": 15,
    "பதினொன்று": 11, "பதிமூணு": 13, "பதினாலு": 14, "பதினஞ்சு": 15, "இருபது": 20,
    "இருபத்தஞ்சு": 25, "முப்பது": 30, "நாப்பது": 40, "ஐம்பது": 50, "நூறு": 100,
    "onnu": 1, "oru": 1, "rendu": 2, "moonu": 3, "naalu": 4, "anju": 5, "aaru": 6,
    "ezhu": 7, "ettu": 8, "ombodhu": 9, "pathu": 10, "irubathu": 20,
}
_HALF = {"aadha": 0.5, "aadhi": 0.5, "adha": 0.5, "half": 0.5, "आधा": 0.5, "அரை": 0.5}
# Hindi "do" is also the verb "give" ("bhej do"), so it only counts before a unit word.
_DO_TWO = re.compile(r"\b(do|दो)\s+(piece|pc|pcs|packet|pack|darjan|dozen|bottle|litre|liter|"
                     r"kilo|kg|peti|box|dabba|sachet|tin|jar|carton|पीस|पैकेट|दर्जन|बोतल|लीटर)",
                     re.I)

SAME_AS_LAST = re.compile(
    r"pichh?li baar (jitna|jitne|wala|wali|ki tarah|jaisa)|same as (last|before)|"
    r"last time'?s? (quantity|order|amount)|wahi (quantity|jitna)|utna hi|"
    r"पिछली बार (जितना|जितने|वाला)|போன தடவை (மாதிரி|அதே|எடுத்த அளவு)|அதே அளவு", re.I)
ALL_AVAILABLE = re.compile(
    r"jitna (hai|bhi hai|available)|jitne (hai|hain)|jo (bhi )?(hai|available)|"
    r"whatever (is )?(available|you have|there is)|all (that'?s |that is )?available|"
    r"जितना है|இருக்கறத|இருக்கிறது எல்லாம்|இருக்கிற அளவு", re.I)


def numbers_in(text: str) -> set[float]:
    t = (text or "").lower()
    found = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", t)}
    for table in (_HINDI, _ENGLISH, _TAMIL, _HALF):
        for word, val in table.items():
            if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", t):
                found.add(float(val))
    if _DO_TWO.search(t):
        found.add(2.0)
    return found


def quantity_supported(said: str, quantity: float, *, last_qty: int | None,
                       available: int) -> tuple[bool, str]:
    """Is `quantity` (in the unit the retailer used) stated in `said`?"""
    if float(quantity) in numbers_in(said):
        return True, "stated"
    if SAME_AS_LAST.search(said or "") and last_qty is not None and quantity == last_qty:
        return True, "same as last order"
    if ALL_AVAILABLE.search(said or "") and quantity == available:
        return True, "all available stock"
    return False, ""
