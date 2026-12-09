"""Product resolution: turns what a retailer says into an exact SKU, or a
clarifying question.

Policy (CS12, CS18): only resolve to one SKU when the words leave no doubt.
"Parachute 500 ml" resolves; "Parachute small bottle" does not, because three
200 ml Parachute oils exist. The agent receives the candidates and asks.

The LLM is told to pass product names in romanised form, but the alias table
also covers common Hindi and Tamil spellings in case it doesn't. In
production this table becomes a synonym list maintained by sales operations.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .data import Product

BRAND_ALIASES = {
    "parachute": ["parachute", "parashoot", "parachut", "parashut", "पैराशूट", "பாராசூட்"],
    "saffola": ["saffola", "safola", "saffolla", "सफोला", "सफ़ोला", "சஃபோலா", "ஸஃபோலா", "சபோலா"],
    "livon": ["livon", "lavon", "liven", "लिवॉन", "लिवोन", "லிவான்"],
    "set wet": ["set wet", "setwet", "set-wet", "सेट वेट", "செட் வெட்"],
    "nihar": ["nihar", "nihaar", "निहार", "நிஹார்"],
}

# family -> brand, SKUs, distinctive keywords, whether it is the brand default
FAMILIES: dict[str, dict] = {
    "parachute_coconut_oil": dict(brand="parachute", skus=["P001", "P002", "P003"],
                                  keywords=["coconut oil", "nariyal", "thengai"], default=True, oil=True),
    "parachute_jasmine": dict(brand="parachute", skus=["P004"],
                              keywords=["jasmine", "chameli", "malli", "advansed jasmine"]),
    "parachute_aloe": dict(brand="parachute", skus=["P005"],
                           keywords=["aloe", "aloevera", "aloe vera", "ghritkumari"]),
    "parachute_hair_cream": dict(brand="parachute", skus=["P016"],
                                 keywords=["hair cream", "cream"]),
    "saffola_gold": dict(brand="saffola", skus=["P006", "P007"], keywords=["gold"], oil=True),
    "saffola_active": dict(brand="saffola", skus=["P008"], keywords=["active"], oil=True),
    "saffola_oats": dict(brand="saffola", skus=["P009", "P010"], keywords=["oats", "oat", "ots"],
                         exclude=["masala"]),
    "saffola_masala_oats": dict(brand="saffola", skus=["P011"], keywords=["masala oats", "masala"]),
    "saffola_honey": dict(brand="saffola", skus=["P019"], keywords=["honey", "shahad", "shehad", "madhu"]),
    "saffola_peanut_butter": dict(brand="saffola", skus=["P020"],
                                  keywords=["peanut butter", "peanut", "moongphali"]),
    "livon_serum": dict(brand="livon", skus=["P012", "P013"], keywords=["serum"], default=True),
    "setwet_gel": dict(brand="set wet", skus=["P014"], keywords=["gel", "hair gel"]),
    "setwet_deo": dict(brand="set wet", skus=["P015"],
                       keywords=["deo", "deodorant", "spray", "body spray"]),
    "nihar_oil": dict(brand="nihar", skus=["P017", "P018"],
                      keywords=["coconut oil", "naturals"], default=True, oil=True),
}
GENERIC_OIL_WORDS = ["oil", "tel", "tail", "ennai", "तेल", "எண்ணெய்"]
SIZE_HINTS = {"small": "small", "chhota": "small", "chota": "small", "chhoti": "small",
              "sinna": "small", "big": "big", "bada": "big", "badi": "big", "periya": "big"}

# Letters incl. Devanagari/Tamil vowel signs and virama, which `\w` does not cover:
# a plain \b would match लीटर inside मिलीलीटर and never match a word ending in ்.
_L = r"[\w\u0900-\u097F\u0B80-\u0BFF]"


def _w(alternatives: str) -> str:
    """Whole-word pattern that also works for Hindi and Tamil script."""
    return rf"(?<!{_L})({alternatives})(?!{_L})"


# Speech-to-text writes units and product words in the retailer's script
# ("500 मिलीलीटर", "பாராஷூட் ஜெல்"). Map them to the roman words the tables use.
_UNIT_WORDS = [   # ml before litre: "millilitre" contains "litre"
    (_w(r"mls?|millilitres?|milliliters?|मिलीलीटर|मिली लीटर|मिलीलिटर|मिली|मि\.ली\.|एमएल|एम एल|एम\.एल\.|"
        r"மில்லி லிட்டர்|மில்லிலிட்டர்|மில்லி|மிலி|எம்எல்"), "ml"),
    (_w(r"litres?|liters?|ltrs?|lt|l|लीटर|लिटर|லிட்டர்|லிட்டர"), "litre"),
    (_w(r"kgs?|kilos?|kilograms?|किलो|किलोग्राम|கிலோ"), "kg"),
    (_w(r"gms?|grams?|g|ग्राम|கிராம்"), "g"),
]
_NATIVE_WORDS = [
    (_w("पैराशूट|पैराशुट|பாராஷூட்|பாராசூட்|பாரசூட்|பேராசூட்"), "parachute"),
    (_w("सफोला|सफ़ोला|सफोल्ला|சஃபோலா|ஸஃபோலா|சபோலா|சஃப்போலா"), "saffola"),
    (_w("लिवॉन|लिवोन|लिवान|லிவான்|லிவோன்"), "livon"),
    (_w("सेट वेट|सेटवेट|செட் வெட்|செட்வெட்"), "set wet"),
    (_w("निहार|நிஹார்|நிகார்"), "nihar"),
    (_w("गोल्ड|கோல்ட்|கோல்டு"), "gold"),
    (_w("एक्टिव|ऐक्टिव|ஆக்டிவ்"), "active"),
    (_w("सीरम|சீரம்"), "serum"),
    (_w("मसाला|மசாலா"), "masala"),
    (_w("ओट्स|ओट|ஓட்ஸ்"), "oats"),
    (_w("हनी|शहद|ஹனி|தேன்"), "honey"),
    (_w("पीनट बटर|பீனட் பட்டர்"), "peanut butter"),
    (_w("जेल|जैल|ஜெல்"), "gel"),
    (_w("डियोड्रेंट|डिओडोरेंट|डियोडरेंट|டியோடரன்ட்|டியோடரண்ட்"), "deodorant"),
    (_w("डियो|डीओ|டியோ"), "deo"),
    (_w("स्प्रे|ஸ்ப்ரே"), "spray"),
    (_w("हेयर क्रीम|ஹேர் க்ரீம்|ஹேர் கிரீம்"), "hair cream"),
    (_w("क्रीम|க்ரீம்|கிரீம்"), "cream"),
    (_w("हेयर|ஹேர்"), "hair"),
    (_w("एडवांस्ड|एडवांस|அட்வான்ஸ்ட்|அட்வான்ஸ்"), "advansed"),
    (_w("जैस्मिन|जास्मिन|चमेली|ஜாஸ்மின்|மல்லி"), "jasmine"),
    (_w("एलोवेरा|एलो वेरा|अलोवेरा|அலோவேரா|அலோ வேரா"), "aloe vera"),
    (_w("नारियल तेल|कोकोनट ऑयल|தேங்காய் எண்ணெய்|கோகனட் ஆயில்|கோக்கனட் ஆயில்"), "coconut oil"),
    (_w("नेचुरल्स|नैचुरल्स|நேச்சுரல்ஸ்"), "naturals"),
]
_WORD_PACKS = [  # spoken pack sizes, normalised to (value, unit)
    (r"\b(half|aadha|adha|aadhi)\s+(litre)\b", "500 ml"),
    (r"\b(half|aadha|adha|aadhi)\s+(kg)\b", "500 g"),
    (r"\b(one|ek|oru)\s+(litre)\b", "1 litre"),
    (r"\b(one|ek|oru)\s+(kg)\b", "1 kg"),
    (r"\b(five|paanch|panch|anju)\s+(litre)\b", "5 litre"),
]


_ONES = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if i > 1}
_NUM_RUN = re.compile(r"\b(?:(?:%s|hundred|thousand)(?:\s+(?:and\s+)?|\b))+" % "|".join([*_ONES, *_TENS]))


def _words_to_digits(t: str) -> str:
    """English speech-to-text spells numbers out: 'five hundred ml' -> '500 ml'."""
    def value(m: re.Match) -> str:
        total = cur = 0
        prev = None
        for w in m.group(0).split():
            n = _ONES.get(w, _TENS.get(w))
            if n is not None and prev is not None and 1 <= prev <= 9 and n >= 10 and cur == prev:
                cur = prev * 100 + n            # Indian usage: "one fifty" = 150, "two fifty" = 250
            elif w in _ONES:
                cur += _ONES[w]
            elif w in _TENS:
                cur += _TENS[w]
            elif w == "hundred":
                cur = max(cur, 1) * 100
            elif w == "thousand":
                total, cur = total + max(cur, 1) * 1000, 0
            prev = n if w not in ("and",) else prev
        trail = " " if m.group(0)[-1:].isspace() else ""
        return f"{total + cur}{trail}"
    return _NUM_RUN.sub(value, t)


def normalise(text: str) -> str:
    t = (text or "").lower().replace("-", " ").replace("_", " ")
    t = _words_to_digits(t)
    t = re.sub(r"(\d)([^\d\s.])", r"\1 \2", t)          # 500ml -> 500 ml
    for pat, rep in (*_UNIT_WORDS, *_NATIVE_WORDS):
        t = re.sub(pat, rep, t)
    for pat, rep in _WORD_PACKS:
        t = re.sub(pat, rep, t)
    t = re.sub(r"[^\w\s.ऀ-ॿ஀-௿]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def parse_pack(text: str) -> tuple[float, str] | None:
    """Return (amount in ml or g, 'vol'|'wt') for the first pack size in text."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*(ml|litre|g|kg)\b", normalise(text))
    if not m:
        return None
    val, unit = float(m.group(1)), m.group(2)
    if unit == "litre":
        return val * 1000, "vol"
    if unit == "ml":
        return val, "vol"
    if unit == "kg":
        return val * 1000, "wt"
    return val, "wt"


def _has(text: str, phrase: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text) is not None


@dataclass
class Resolution:
    status: str                      # matched | ambiguous | pack_not_available | not_found
    sku: str | None = None
    candidates: list[dict] = field(default_factory=list)
    message: str = ""

    def to_dict(self) -> dict:
        return {"status": self.status, "sku": self.sku,
                "candidates": self.candidates, "message": self.message}


class Catalog:
    def __init__(self, products: dict[str, Product]):
        self.products = products
        self.pack_of = {sku: parse_pack(p.pack_size) for sku, p in products.items()}
        self.family_of = {sku: fam for fam, f in FAMILIES.items() for sku in f["skus"]}

    def _cand(self, sku: str) -> dict:
        p = self.products[sku]
        return {"sku": sku, "product": p.name, "pack_size": p.pack_size,
                "selling_unit": p.selling_unit, "price_inr": p.price}

    def resolve(self, query: str, pack_size: str | None = None) -> Resolution:
        text = normalise(f"{query} {pack_size or ''}")
        brands = {b for b, aliases in BRAND_ALIASES.items()
                  if any(_has(text, normalise(a)) for a in aliases)}

        fams = []
        for name, f in FAMILIES.items():
            if brands and f["brand"] not in brands:
                continue
            if any(_has(text, k) for k in f.get("exclude", [])):
                continue
            if any(_has(text, k) for k in f["keywords"]):
                fams.append(name)
        if not fams and brands:
            generic_oil = any(_has(text, w) for w in GENERIC_OIL_WORDS)
            for b in brands:
                brand_fams = [n for n, f in FAMILIES.items() if f["brand"] == b]
                defaults = [n for n in brand_fams if FAMILIES[n].get("default")]
                oils = [n for n in brand_fams if FAMILIES[n].get("oil")]
                if defaults:
                    fams += defaults
                elif generic_oil and oils:
                    fams += oils
                else:
                    fams += brand_fams
        if not fams:
            return Resolution("not_found", message=(
                "No Marico product matches. It may be a competitor product or unclear "
                "speech: ask the retailer to repeat the product name."))

        skus = [s for f in fams for s in FAMILIES[f]["skus"]]
        pack = parse_pack(text)
        if pack:
            exact = [s for s in skus if self.pack_of[s] == pack]
            if len(exact) == 1:
                return Resolution("matched", exact[0], [self._cand(exact[0])])
            if len(exact) > 1:
                return Resolution("ambiguous", candidates=[self._cand(s) for s in exact],
                                  message="Several products come in this pack size: ask which one.")
            return Resolution("pack_not_available", candidates=[self._cand(s) for s in skus],
                              message=("No such pack size. If the retailer gave a total amount "
                                       "(e.g. '10 litre'), ask which pack and how many, e.g. "
                                       "10 x 1 litre or 2 x 5 litre."))
        if len(skus) == 1:
            return Resolution("matched", skus[0], [self._cand(skus[0])])
        # "Parachute 500": a bare number that is exactly one candidate's pack size.
        # Only for ml/g-sized numbers (>= 50); "Saffola 5" could be 5 pieces.
        bare = {float(n) for n in re.findall(r"(?<![\d.])\d+(?![\d.])", text) if int(n) >= 50}
        by_size = [s for s in skus if self.pack_of[s] and self.pack_of[s][0] in bare]
        if len(by_size) == 1:
            return Resolution("matched", by_size[0], [self._cand(by_size[0])])
        hint =next((v for k, v in SIZE_HINTS.items() if _has(text, k)), None)
        cands = sorted(skus, key=lambda s: self.pack_of[s][0] if self.pack_of[s] else 0,
                       reverse=(hint == "big"))
        msg = "More than one product or pack size matches: ask which one before adding."
        if hint:
            msg += f" The retailer said '{hint}', which is not a pack size; confirm the exact size."
        return Resolution("ambiguous", candidates=[self._cand(s) for s in cands], message=msg)

    def alternatives(self, sku: str, stock: dict[str, int], need: int = 1) -> list[dict]:
        """In-stock substitutes: same family first, then same brand and category."""
        p = self.products[sku]
        fam = self.family_of.get(sku)
        same_family = [s for s in FAMILIES.get(fam, {}).get("skus", []) if s != sku]
        same_cat = [s for s, q in self.products.items()
                    if s != sku and s not in same_family and q.category == p.category
                    and q.brand == p.brand]
        out = []
        for s in same_family + same_cat:
            if stock.get(s, 0) >= need:
                c = self._cand(s)
                c["available_units"] = stock[s]
                out.append(c)
        return out[:3]
