"""Engine tests. Scenario IDs (CSxx) refer to the Call_Scenarios sheet."""
import pytest

from marico_agent import CallSession, Catalog, Store, build_database, call_brief, call_plan


@pytest.fixture()
def env(tmp_path):
    store = Store(build_database(tmp_path / "test.db"))
    return store, Catalog(store.products)


def session(env, rid="R002"):
    store, catalog = env
    return CallSession(store, catalog, rid)


# ------------------------------------------------------------ data layer
def test_data_loads(env):
    store, _ = env
    assert len(store.retailers) == 100 and len(store.products) == 20
    assert len(store.history) == 1000
    assert store.retailer("R001")["Do_Not_Call_Flag"]


# ------------------------------------------------------ product resolution
@pytest.mark.parametrize("query,pack,sku", [
    ("Parachute", "500 ml", "P001"),
    ("parachute 200ml", None, "P002"),
    ("Parachute coconut oil", "1 litre", "P003"),
    ("Parachute jasmine", None, "P004"),
    ("aloe vera", None, "P005"),
    ("Saffola Gold", "5 litre", "P007"),
    ("Saffola gold ek litre", None, "P006"),
    ("masala oats", None, "P011"),
    ("Saffola oats", "1 kg", "P010"),
    ("set wet deo", None, "P015"),
    ("Nihar", "aadha litre", "P018"),
    ("सफोला गोल्ड", "5 litre", "P007"),
])
def test_resolve_exact(env, query, pack, sku):
    _, catalog = env
    r = catalog.resolve(query, pack)
    assert r.status == "matched" and r.sku == sku, r


def test_small_bottle_is_ambiguous(env):            # CS12
    _, catalog = env
    r = catalog.resolve("Parachute small bottle")
    assert r.status == "ambiguous" and len(r.candidates) >= 2


def test_brand_only_is_ambiguous(env):
    _, catalog = env
    assert catalog.resolve("Saffola").status == "ambiguous"
    assert catalog.resolve("coconut oil", "500 ml").status == "ambiguous"   # Parachute or Nihar


def test_total_litres_is_not_a_pack(env):
    _, catalog = env
    r = catalog.resolve("Saffola Gold", "10 litre")
    assert r.status == "pack_not_available"


def test_competitor_not_found(env):
    _, catalog = env
    assert catalog.resolve("Dabur Amla").status == "not_found"


# ------------------------------------------------------------ order rules
def test_capture_and_confirm(env):                  # CS01
    s = session(env)
    assert s.set_item("P001", 15)["ok"]
    assert s.read_back()["ok"]
    res = s.confirm_order("haan confirm kar do")
    assert res["ok"]
    order = res["order"]
    assert order["distributor_id"] == "D001" and order["total_value_inr"] == 15 * 176
    assert order["confirmation_status"] == "CONFIRMED"
    store, _ = env
    assert store.stock("D001", "P001")[0] == 134 - 15


def test_quantity_change_keeps_latest(env):         # CS04
    s = session(env)
    s.set_item("P001", 10)
    s.set_item("P001", 15)
    s.read_back()
    assert s.confirm_order("yes")["order"]["lines"][0]["quantity"] == 15


def test_add_mode_increments(env):
    s = session(env)
    s.set_item("P002", 10)
    assert s.set_item("P002", 5, mode="add")["line"]["quantity"] == 15


def test_confirm_requires_fresh_read_back(env):     # CS17
    s = session(env)
    s.set_item("P001", 10)
    assert s.confirm_order("yes")["error"] == "read_back_required"
    s.read_back()
    s.set_item("P001", 12)                          # correction after read-back
    assert s.confirm_order("yes")["error"] == "read_back_required"
    s.read_back()
    assert s.confirm_order("yes")["ok"]


def test_out_of_stock_rejected_with_alternative(env):   # CS03
    s = session(env, "R011")                        # D002: P005 has zero stock
    res = s.set_item("P005", 5)
    assert res["error"] == "out_of_stock" and "P005" not in s.lines
    assert all(a["available_units"] > 0 for a in res["alternatives"])


def test_never_exceeds_stock(env):                  # CS13
    s = session(env)                                # D001: P008 has 6 units
    res = s.set_item("P008", 10)
    assert res["error"] == "insufficient_stock" and res["available_units"] == 6
    assert s.set_item("P008", 6)["ok"]


def test_box_is_not_guessed(env):                   # CS07
    s = session(env)
    assert s.set_item("P001", 2, unit="box")["error"] == "unit_needs_clarification"
    assert not s.lines


def test_dozen_and_litre_conversions(env):
    s = session(env)
    assert s.set_item("P002", 1, unit="dozen")["line"]["quantity"] == 12
    assert s.set_item("P006", 10, unit="litre")["line"]["quantity"] == 10   # README rule
    assert s.set_item("P007", 10, unit="litre")["line"]["quantity"] == 2    # 2 x 5 L
    assert s.set_item("P007", 7, unit="litre")["error"] == "unit_needs_clarification"
    assert s.set_item("P010", 2, unit="litre")["error"] == "unit_needs_clarification"


def test_no_changes_after_order_placed(env):
    s = session(env)
    s.set_item("P001", 1)
    s.read_back()
    s.confirm_order("yes")
    assert s.set_item("P002", 1)["error"] == "order_already_placed"


# -------------------------------------------------------- non-order outcomes
def test_callback_creates_task_and_no_order(env):   # CS02
    s = session(env)
    assert s.create_task("CALLBACK", "busy, call after 5 PM")["error"] == "callback_time_required"
    assert s.create_task("CALLBACK", "busy, call after 5 PM", due_at="2026-11-20T17:00")["ok"]
    assert s.end_call("CALLBACK_SCHEDULED")["ok"] and s.order_id is None


def test_cannot_claim_order_without_one(env):       # CS09 (no fabricated order)
    s = session(env)
    assert s.end_call("ORDER_PLACED")["error"] == "no_confirmed_order"


def test_do_not_call_flag(env):                     # CS16
    store, catalog = env
    s = session(env, "R002")
    s.create_task("DO_NOT_CALL", "retailer asked not to be called again")
    assert store.retailer("R002")["Do_Not_Call_Flag"]
    plan = call_plan(store, catalog)
    assert not plan.set_index("retailer_id").loc["R002", "call"]


def test_complaint_shows_in_next_brief(env):        # CS06
    store, catalog = env
    s = session(env)
    s.create_task("COMPLAINT", "last Parachute 500 ml delivery short by 2 pieces")
    assert call_brief(store, catalog, "R002")["open_issues"][0]["task_type"] == "COMPLAINT"


# ---------------------------------------------------------- recommender
def test_dnc_excluded_from_plan(env):
    store, catalog = env
    plan = call_plan(store, catalog).set_index("retailer_id")
    for rid in ("R001", "R025", "R082"):
        assert not plan.loc[rid, "call"]


def test_recommendations_respect_stock_and_history(env):
    store, catalog = env
    for rid in list(store.retailers.index)[:40]:
        b = call_brief(store, catalog, rid)
        dist = b["retailer"]["distributor_id"]
        bought = set(store.retailer_history(rid).SKU_ID)
        for line in b["basket"]:
            assert 0 < line["suggested_qty"] <= store.stock(dist, line["sku"])[0]
        if b["cross_sell"]:
            assert b["cross_sell"]["sku"] not in bought
            assert b["cross_sell"]["trial_qty"] <= store.stock(dist, b["cross_sell"]["sku"])[0]
        if b["trade_up"]:
            assert b["trade_up"]["from_sku"] in bought and b["trade_up"]["sku"] not in bought


# ------------------------------------------- evidence guards (CS11, CS12)
@pytest.mark.parametrize("said,qty,ok", [
    ("Parachute 500 ml ke 15 bhej do", 15, True),
    ("pandrah piece bhej do", 15, True),
    ("Parachute 500 ml ka ek darjan", 1, True),          # unit dozen, count 1
    ("பத்து அனுப்புங்க", 10, True),
    ("send twelve pieces", 12, True),
    ("Parachute 500 ml pichhli baar se thoda zyada bhej dena", 10, False),   # CS11
    ("Parachute bhej do", 2, False),                     # "do" = give, not two
    ("do piece bhej do", 2, True),
    ("haan", 4, False),
])
def test_quantity_must_be_stated(said, qty, ok):
    from marico_agent.evidence import quantity_supported
    assert quantity_supported(said, qty, last_qty=9, available=50)[0] is ok


def test_same_as_last_and_all_available():
    from marico_agent.evidence import quantity_supported
    assert quantity_supported("pichhli baar jitna hi bhej do", 9, last_qty=9, available=50)[0]
    assert not quantity_supported("pichhli baar jitna hi bhej do", 12, last_qty=9, available=50)[0]
    assert quantity_supported("theek hai, jitna hai utna bhej do", 6, last_qty=2, available=6)[0]


def test_guessed_quantity_rejected(env):              # CS11
    s = session(env, "R003")
    r = s.set_item("P001", 10, said="Parachute 500 ml pichhli baar se thoda zyada bhej dena")
    assert r["error"] == "quantity_not_stated" and not s.lines


def test_guessed_pack_rejected(env):                  # CS12
    s = session(env)
    r = s.set_item("P002", 10, said="Parachute ki chhoti bottle 10 bhej do")
    assert r["error"] == "pack_not_confirmed" and not s.lines
    assert s.set_item("P002", 10, said="Parachute ... normal coconut oil wali, 200 ml, 10 piece")["ok"]


def test_words_for_other_product_rejected(env):
    s = session(env)
    r = s.set_item("P001", 10, said="Parachute 1 litre ke 10")
    assert r["error"] == "product_mismatch"


def test_clarification_over_two_turns_is_accepted(env):   # CS12, real flow
    s = session(env)
    s.heard += ["Parachute ki chhoti bottle 10 bhej do.", "Normal coconut oil wali, 200 ml."]
    assert s.set_item("P002", 10, said="Normal coconut oil wali, 200 ml")["ok"]


def test_context_never_overrides_a_clear_mismatch(env):
    s = session(env)
    s.heard += ["Parachute 500 ml chahiye"]
    assert s.set_item("P001", 10, said="Parachute 1 litre ke 10")["error"] == "product_mismatch"


def test_spoken_units_from_speech_recognition(env):
    s = session(env)
    s.heard.append("पैराशूट 200 ml एक दर्जन")
    assert s.set_item("P002", 1, unit="दर्जन", said="पैराशूट 200 ml एक दर्जन")["line"]["quantity"] == 12
    assert s.set_item("P001", 3, unit="crate-ish", said="Parachute 500 ml 3")["error"] == \
        "unit_needs_clarification"
    assert s.set_item("P001", 15, unit="पीस", said="पैराशूट 500 ml पंद्रह पीस")["ok"]


# ------------------------------------------- speech-to-text output (Sarvam, 2026-12-07)
@pytest.mark.parametrize("heard, sku", [
    ("हाँ जी, पैराशूट 500 मिलीलीटर के 10 पीस भेज दीजिए", "P001"),     # real Sarvam transcript
    ("सफोला गोल्ड 1 लीटर के 5", "P006"),
    ("சரி, பாராஷூட் 500 மில்லி லிட்டர் 10 பீஸ் அனுப்புங்க", "P001"),  # real Sarvam transcript
    ("2 दर्जन सेट वेट जेल", "P014"),
    ("நிஹார் 200 மில்லி", "P017"),
])
def test_native_script_transcripts_resolve(heard, sku):
    from marico_agent import open_store
    _, catalog = open_store()
    r = catalog.resolve(heard)
    assert r.status == "matched" and r.sku == sku


def test_native_unit_words_respect_word_boundaries():
    from marico_agent.catalog import normalise
    assert normalise("500 मिलीलीटर") == "500 ml"          # not "500 मिलीlitre"
    assert normalise("1 லிட்டர்") == "1 litre"


@pytest.mark.parametrize("heard, sku", [
    ("ten Parachute five hundred milliliter", "P001"),      # real Sarvam English transcript
    ("Set Wet deo one fifty ml", "P015"),
    ("Saffola Gold five litre", "P007"),
])
def test_spelled_english_numbers_resolve(heard, sku):
    from marico_agent import open_store
    _, catalog = open_store()
    r = catalog.resolve(heard)
    assert r.status == "matched" and r.sku == sku


def test_one_open_callback_per_retailer(tmp_path):
    from marico_agent import Catalog, Store, build_database
    from marico_agent.order import CallSession
    store = Store(build_database(tmp_path / "t.db"))
    catalog = Catalog(store.products)
    first = CallSession(store, catalog, "R087").create_task("CALLBACK", "busy", "2026-12-08T17:00")
    second = CallSession(store, catalog, "R087").create_task("CALLBACK", "call after 6", "2026-12-08T18:00")
    rows = store.con.execute("SELECT * FROM tasks WHERE retailer_id='R087'").fetchall()
    assert len(rows) == 1 and second["rescheduled"] and second["task_id"] == first["task_id"]
    assert rows[0]["due_at"] == "2026-12-08T18:00" and "busy" in rows[0]["details"]
    other = CallSession(store, catalog, "R031").create_task("CALLBACK", "busy", "2026-12-08T17:00")
    assert other["task_id"] != first["task_id"]                 # other retailers unaffected


def test_brand_the_retailer_did_not_say_is_refused(env):
    """Live call 2026-12-08: retailer said Parachute 500, the model added Nihar with
    its own quote as 'evidence'. The retailer's heard words now take precedence."""
    s = session(env, "R032")
    s.heard = ["ஆமாம், நான் தான் பேசுகிறேன்", "பாரசூட் 500-இல் 10 பீஸ் கொடுங்க."]
    s.agent_said = ["உங்களிடம் பேச இரண்டு நிமிடம் இருக்கிறதா?"]
    r = s.set_item("P018", 10, said="Nihar Naturals Coconut Oil 500 ml 10 பீஸ்")
    assert not r["ok"] and r["error"] == "brand_not_said"
    assert r["they_asked_for"]["sku"] == "P001"
    assert s.set_item("P001", 10, said="பாரசூட் 500-இல் 10 பீஸ் கொடுங்க.")["ok"]


def test_yes_to_a_suggested_brand_is_allowed(env):
    s = session(env)
    s.agent_said = ["Nihar Naturals 500 ml ke 3 piece le lein?"]
    s.heard = ["Parachute 500 ml 10 de do", "haan theek hai, aur Parachute 200 ml bhi 5"]
    assert s.set_item("P018", 3, said="Nihar Naturals 500 ml ke 3 piece le lein? haan")["ok"]


@pytest.mark.parametrize("text, sku", [("Parachute 500 ke 10 de do", "P001"),
                                       ("Parachute 200 wala 5", "P002")])
def test_bare_number_names_the_pack(env, text, sku):
    _, catalog = env
    assert catalog.resolve(text).sku == sku
    assert catalog.resolve("Saffola Gold 5 dena").status == "ambiguous"   # 5 may be the quantity


UPSELL = {"sku": "P016", "product": "Parachute Hair Cream", "pack_size": "100 g", "trial_qty": 5}


def test_read_back_asks_for_the_cross_sell_once(env):
    s = session(env)
    s.upsell = dict(UPSELL)
    assert s.set_item("P001", 10, said="Parachute 500 ml ke 10")["ok"]
    r = s.read_back()
    assert not r["ok"] and r["error"] == "cross_sell_first" and "Hair Cream" in r["message"]
    assert s.read_back()["ok"]                                     # never blocks twice


@pytest.mark.parametrize("agent_line", ["Parachute Hair Cream bhi 5 piece try karenge?",
                                        "பாராசூட் hair cream 5 பீஸ் ட்ரை பண்ணலாமா?",
                                        "பாராசூட் ஹேர் கிரீம் 5 பீஸ் ட்ரை பண்ணலாமா?"])
def test_no_nudge_when_cross_sell_already_offered(env, agent_line):
    s = session(env)
    s.upsell, s.agent_said = dict(UPSELL), [agent_line]
    s.set_item("P001", 10, said="Parachute 500 ml ke 10")
    assert s.read_back()["ok"]


def test_no_nudge_when_cross_sell_in_cart(env):
    s = session(env)
    s.upsell = dict(UPSELL)
    s.set_item("P016", 5, said="Parachute Hair Cream 100 g 5 piece")
    assert s.read_back()["ok"]


def test_quantity_refusal_points_to_what_they_said(env):
    """Live run 2026-12-09: the model misread stock 134 as 13 and kept offering 13.
    The refusal now hands back the stated number and the real stock."""
    s = session(env)
    s.heard = ["Parachute 500 ml ka stock kam hai, 15 piece bhej do."]
    r = s.set_item("P001", 13, said="Parachute 500 ml ka stock kam hai, 15 piece bhej do")
    assert r["error"] == "quantity_not_stated" and r["stated_numbers"] == [15.0]
    assert r["available_units"] > 15 and "15" in r["message"]
    # Live run 2026-12-10: the hint alone was ignored, so the refusal now says what to do.
    assert "quantity 15" in r["message"] and "Do not tell them stock is short" in r["message"]
    assert not s.lines


def test_quantity_refusal_when_stated_number_exceeds_stock(env):
    s = session(env)
    n = s._available("P001") + 50
    s.heard = [f"Parachute 500 ml {n} piece bhej do."]
    r = s.set_item("P001", 7, said=f"Parachute 500 ml {n} piece bhej do")
    assert r["error"] == "quantity_not_stated" and r["stated_numbers"] == [float(n)]
    assert f"only {s._available('P001')} are in stock" in r["message"] and not s.lines
