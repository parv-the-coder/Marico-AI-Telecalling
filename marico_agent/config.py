"""Central configuration: paths, reference date and the business-rule knobs.

Every threshold the agent's decisions depend on lives here, so the business
logic can be explained (and tuned) from one place.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXCEL_PATH = ROOT / "Marico_Synthetic_Data.xlsx"
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "marico.db"

# The synthetic data is a snapshot: Days_Since_Last_Order and the inventory
# Last_Updated are both computed as of this date, so "today" for planning is it.
REFERENCE_DATE = date(2026, 11, 20)

# ---------------------------------------------------------------- languages
# Languages the prototype speaks end to end (STT + LLM + TTS).
SUPPORTED_LANGUAGES = {"Hindi": "hi-IN", "English": "en-IN", "Tamil": "ta-IN"}
# Until a language is supported, open in the closest widely understood one.
# Production would add the remaining languages (all ten are in the data).
LANGUAGE_FALLBACK = {
    "Gujarati": "Hindi", "Marathi": "Hindi",
    "Telugu": "English", "Kannada": "English", "Malayalam": "English",
    "Bengali": "Hindi", "Odia": "Hindi", "Assamese": "Hindi",
}

# ------------------------------------------------------------ recommendation
# An SKU is "due" when the retailer's estimated shelf stock will not last
# until the next ordering opportunity (their purchase cycle).
DUE_COVER_FACTOR = 1.0          # due if days_of_cover <= cycle * factor
SAFETY_DAYS = 3                 # extra days of cover in the suggested quantity
MAX_DUE_LINES = 5               # keep calls short: at most this many pitched lines
BASKET_VALUE_FACTOR = 1.3       # pitch up to ~1.3x typical order value (AOV growth, not dumping)
UNUSUAL_QTY_FACTOR = 3.0        # warn if qty > 3x the SKU's average monthly qty
CROSS_SELL_MIN_STOCK = 5        # don't pitch a new SKU the distributor can't supply

# Units the order engine converts on its own (count words).
COUNT_UNITS = {"dozen": 12, "dozens": 12, "darjan": 12, "darjen": 12, "dazan": 12,
               "दर्जन": 12, "டஜன்": 12, "pair": 2, "jodi": 2, "जोड़ी": 2}
# Words that mean "one selling unit". Anything not listed here, in COUNT_UNITS,
# in UNCONVERTIBLE_UNITS or a volume/weight unit is unknown: the agent must ask.
PIECE_UNITS = {
    "", "piece", "pieces", "pc", "pcs", "nos", "no", "unit", "units", "packet", "packets",
    "pack", "packs", "pouch", "bottle", "bottles", "sachet", "sachets", "tin", "tins",
    "jar", "jars", "can", "1-litre pack", "5-litre pack", "litre pack", "pack of 1",
    "पीस", "पैकेट", "बोतल", "डिब्बी", "பீஸ்", "பாக்கெட்", "பாட்டில்", "பாக்கெட்டு",
}
# Pack units with no conversion in the master data: the agent must ask (CS07).
UNCONVERTIBLE_UNITS = {
    "box", "boxes", "case", "cases", "carton", "cartons", "peti", "petti",
    "crate", "crates", "dabba", "dabbe", "strip", "strips", "ladi", "bundle",
    "outer", "shipper", "packet of", "patti",
}
