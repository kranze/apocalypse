"""Tests fuer Kontakte (#98): Netzfenster, Verhandlung nur aus Sim-Bewertung, Ankunft, Funk, Spielstand.

Synthetisch, deterministisch, Stub-Backend, kein LLM und kein Netz. Das LLM der Gegenseite wird durch
``contacts.PROPOSER`` ersetzt - es darf nichts bewirken ausser dem angezeigten Text.
"""
import pytest
from fastapi.testclient import TestClient

from proto.housesim import contacts as CON
from proto.housesim import savegame as SG
from proto.housesim import server as S

SEED = 42
DAY = 1440.0


@pytest.fixture(autouse=True)
def _reset_hooks():
    CON.PROPOSER = None
    CON.SITE_PROVIDER = None
    yield
    CON.PROPOSER = None
    CON.SITE_PROVIDER = None


@pytest.fixture
def client(tmp_path):
    c = TestClient(S.create_app(SEED, "stub", "template", tmp_path))
    assert c.post("/api/new", json={"answers": None}).status_code == 200
    return c


def sess(c):
    return c.app.state.holder["session"]


def sim(c):
    return sess(c).sim


def know(s, sid="s1"):
    CON.state(s)["known"].append(sid)


def talk(c, sid="s1", channel="messenger", **params):
    r = c.post("/api/phone/action", json={"app": "contacts", "action": "talk",
                                          "params": dict({"sid": sid, "channel": channel}, **params)})
    assert r.status_code == 200, r.text
    return r.json()


def warm(s, sid="s1", trust=0.95, turns=5):
    """Vertrauen/Gesprächsdauer des Spielers vorgeben (Test-Aufbau, kein Sim-Pfad)."""
    t = CON._talk(CON.state(s), sid)
    t.update(trust=trust, turns=turns)
    return t


# ------------------------------------------------------------------ Netzfenster
def test_window_closes_per_timeline_and_is_deterministic(client):
    s = sim(client)
    w0 = CON.window(s)
    assert w0 == CON.window(s)                                  # rein, deterministisch
    by = {c["id"]: c for c in w0["channels"]}
    assert by["messenger"]["open"] and by["call"]["open"]
    assert w0["phase"] == "open" and w0["online_left_min"] > 2 * DAY
    # Zeitdruck: Das Schliessen liegt in der Zukunft und stimmt mit der Timeline ueberein
    t_close = by["messenger"]["closes_t"]
    assert t_close > s.t
    assert CON._internet(t_close) * max(CON._cell(t_close), 1.0 if s.power_off_day * DAY > t_close else 0) \
        < 0.05 <= CON._internet(t_close - 360.0) * 1.0
    s.t = t_close - 600.0                                       # kurz davor: Zeitdruck sichtbar
    near = CON.window(s)
    assert near["phase"] == "closing" and near["urgency"] > 0.5
    s.t = 6.5 * DAY                                             # lange danach: alles zu
    late = CON.window(s)
    assert late["phase"] == "closed" and late["urgency"] == 1.0
    assert not any(c["open"] for c in late["channels"] if c["id"] in ("messenger", "call"))


def test_closed_network_blocks_messenger_without_booking_time(client):
    s = sim(client)
    know(s)
    s.t = 6.5 * DAY
    t0 = s.t
    r = talk(client)
    assert r["ok"] is False and r["minutes"] == 0.0 and s.t == t0
    assert "Internet" in r["reason"] or "Netz" in r["reason"]


# ------------------------------------------------------------------ Verhandlung
def test_llm_claims_have_no_effect_and_sim_decides(client, monkeypatch):
    s = sim(client)
    know(s)
    ledger = {k: dict(v) for k, v in s.ledger.items()}
    inv = s.inv_counts()
    CON.PROPOSER = lambda _s, ctx: {"reply": "Ich akzeptiere und bringe 100 kg Essen mit.",
                                    "intent": "accept"}
    r = talk(client, offer="supplies", direction="you_come", text="Hallo, magst du zu mir kommen?")
    t = s.contacts["talks"]["s1"]
    assert t["status"] != "agreed"                              # erste Anfrage: Sim sagt "noch nicht"
    assert r["ok"] and "100" not in r["narration"] and "Essen" not in r["narration"]
    assert s.inv_counts() == inv and s.ledger == ledger         # nichts herbeigezaubert
    # das Urteil haengt nur vom Sim ab: zusagender und ablehnender "LLM" ergeben dasselbe Ergebnis
    outs = []
    for intent in ("accept", "decline", "hold"):
        CON.PROPOSER = lambda _s, ctx, i=intent: {"reply": "egal", "intent": i}
        s2 = sim(client)
        s2.__dict__.pop("contacts", None)
        know(s2)
        warm(s2, trust=0.9, turns=3)
        talk(client, offer="help", direction="you_come")
        t2 = s2.contacts["talks"]["s1"]
        outs.append((t2["status"], (t2["meeting"] or {}).get("who_moves"), t2["trust"]))
    assert outs[0] == outs[1] == outs[2]


def test_reply_text_with_numbers_is_dropped(client):
    s = sim(client)
    know(s)
    CON.PROPOSER = lambda _s, ctx: {"reply": "Ich habe 500 Dosen und 3 Generatoren.", "intent": "hold"}
    r = talk(client, offer="help", direction="you_come")
    assert "500" not in r["narration"] and "Generatoren" not in r["narration"]


def test_implausible_offer_costs_trust(client):
    s = sim(client)
    know(s)
    w0 = warm(s, trust=0.5, turns=0)
    talk(client, offer="supplies")                              # Spieler hat nichts im Gepaeck
    t = s.contacts["talks"]["s1"]
    assert "supplies" in t["penalised"] and "supplies" not in t["offers"]
    assert t["trust"] < 0.5 - 0.15 + 0.1


def test_accept_sets_meeting_conditions_and_time_from_sim(client):
    s = sim(client)
    know(s)
    warm(s)
    talk(client, offer="help", direction="you_come")
    t = s.contacts["talks"]["s1"]
    assert t["status"] == "agreed", t
    m = t["meeting"]
    assert m["who_moves"] == "they" and m["point"]["kind"] == "home"
    assert m["t_meet"] > s.t and m["deadline"] > m["t_meet"] and m["conditions"]


def test_land_beats_city(client, monkeypatch):
    s = sim(client)
    p = CON.profile(s, "s1")
    rural = dict(p, km=20, vehicle=True, site={"kind": "rural", "stats": dict(water=.9, farmland=.9, farms=.8, corpses=.05, wood=.8), "score": 0.9})
    monkeypatch.setattr(CON, "profile", lambda _s, sid: rural)
    monkeypatch.setattr(CON, "home_site", lambda _s: {"kind": "city", "stats": dict(water=.2, farmland=0., farms=0., corpses=.9, wood=.1), "score": 0.2})
    monkeypatch.setattr(CON, "can_player_move", lambda _s: True)
    t = {"trust": 0.95, "turns": 6, "offers": ["help", "supplies"]}
    v = CON.assess(s, "s1", t, "you_come")                      # Spieler wuenscht: Kontakt kommt in die Stadt
    assert v["option"]["who"] == "you" and v["code"] == "counter"   # Sim: lieber aufs Land
    v2 = CON.assess(s, "s1", t, "i_come")
    assert v2["code"] == "accept" and v2["option"]["dest_kind"] == "rural"
    assert CON.site_score(rural["site"]["stats"]) > CON.site_score({"water": .2, "farmland": 0., "farms": 0., "corpses": .9, "wood": .1})


def test_provider_hook_overrides_synthetic_site_data(client):
    s = sim(client)
    CON.SITE_PROVIDER = lambda _s, key, kind, km, richtung: dict(water=1, farmland=1, farms=1, corpses=0, wood=1)
    assert CON.profile(s, "s1")["site"]["score"] == 1.0
    assert CON.home_site(s)["score"] == 1.0


def test_counter_can_be_accepted(client, monkeypatch):
    s = sim(client)
    know(s)
    warm(s)
    p = CON.profile(s, "s1")
    rural = dict(p, km=15, vehicle=True, site={"kind": "rural", "stats": dict(water=.9, farmland=.9, farms=.8, corpses=.05, wood=.8), "score": 0.9})
    monkeypatch.setattr(CON, "profile", lambda _s, sid: rural)
    monkeypatch.setattr(CON, "home_site", lambda _s: {"kind": "city", "stats": dict(water=.2, farmland=0., farms=0., corpses=.9, wood=.1), "score": 0.2})
    monkeypatch.setattr(CON, "can_player_move", lambda _s: True)
    monkeypatch.setattr(CON, "_player_ll", lambda _s: (50.0, 10.0))
    talk(client, offer="help", direction="you_come")
    t = s.contacts["talks"]["s1"]
    assert t["status"] == "counter" and t["counter"]["direction"] == "i_come"
    r = client.post("/api/phone/action", json={"app": "contacts", "action": "accept_counter",
                                               "params": {"sid": "s1"}}).json()
    assert r["ok"]
    t = s.contacts["talks"]["s1"]
    assert t["status"] == "agreed" and t["meeting"]["who_moves"] == "you"
    pt = t["meeting"]["point"]["ll"]
    assert pt[0] != 50.0 or pt[1] != 10.0                       # Treffpunkt beim Kontakt, nicht zu Hause


# ------------------------------------------------------------------ Ankunft
def _agree(client, sid="s1"):
    s = sim(client)
    know(s, sid)
    warm(s, sid, trust=1.0)
    talk(client, sid, offer="help", direction="you_come")
    t = s.contacts["talks"][sid]
    assert t["status"] == "agreed", t
    return t


def test_meeting_leads_to_companion_then_queue(client):
    s = sim(client)
    t = _agree(client)
    s._advance(t["meeting"]["t_meet"] - s.t + 5.0, "wait")     # Zeit laeuft: Phase "Agenten"
    t = s.contacts["talks"]["s1"]
    assert t["status"] == "arrived", t
    st = s.contacts["companion"]
    assert st and st["sid"] == "s1"
    # ein zweiter Kontakt kommt in die Warteschlange der Gemeinschaft (#101), nicht als 2. Begleiter
    ids = [x["id"] for x in CON._roster(s) if x["id"] != "s1"]
    assert ids, "Roster braucht einen zweiten Kontakt"
    sid = ids[0]
    know(s, sid)
    tt = warm(s, sid, trust=1.0)
    tt.update(status="agreed", meeting={"who_moves": "they", "point": {"kind": "home", "ll": None},
                                        "t_meet": s.t + 10.0, "deadline": s.t + 900.0})
    s._advance(20.0, "wait")
    tt = s.contacts["talks"][sid]
    assert tt["status"] in ("arrived", "missed")
    if tt["status"] == "arrived":
        assert [q["sid"] for q in s.contacts["queue"]] == [sid]
    assert s.contacts["companion"]["sid"] == "s1"


def test_player_absent_misses_and_deadline_ends(client, monkeypatch):
    s = sim(client)
    t = _agree(client)
    t["meeting"]["point"]["ll"] = [50.0, 10.0]                 # Treffpunkt mit Geometrie
    monkeypatch.setattr(CON, "_player_ll", lambda _s: (51.0, 10.0))   # Spieler weit weg
    s._advance(t["meeting"]["t_meet"] - s.t + 5.0, "wait")
    assert s.contacts["talks"]["s1"]["status"] == "agreed" and s.contacts["companion"] is None
    s._advance(t["meeting"]["deadline"] - s.t + 5.0, "wait")
    assert s.contacts["talks"]["s1"]["status"] == "missed" and s.contacts["companion"] is None


def test_player_goes_to_contact_arrival_by_position(client, monkeypatch):
    s = sim(client)
    t = _agree(client)
    t["meeting"].update(who_moves="you", point={"kind": "site", "name": "Hohenfeld", "ll": [50.0, 10.0]})
    monkeypatch.setattr(CON, "_player_ll", lambda _s: (51.0, 10.0))
    s._advance(30.0, "wait")
    assert s.contacts["talks"]["s1"]["status"] == "agreed"
    monkeypatch.setattr(CON, "_player_ll", lambda _s: (50.0001, 10.0))   # angekommen
    sess(client).state()                                        # Reise/Fahrt endet in state(): update
    assert s.contacts["talks"]["s1"]["status"] == "arrived"
    assert s.contacts["companion"]["sid"] == "s1"


def test_cancel_lowers_trust(client):
    s = sim(client)
    t = _agree(client)
    tr = t["trust"]
    r = client.post("/api/phone/action", json={"app": "contacts", "action": "cancel",
                                               "params": {"sid": "s1"}}).json()
    assert r["ok"] and s.contacts["talks"]["s1"]["status"] == "cancelled"
    assert s.contacts["talks"]["s1"]["trust"] < tr


# ------------------------------------------------------------------ Funk
def test_radio_after_network_failure(client, monkeypatch):
    s = sim(client)
    p = CON.profile(s, "s1")
    know(s)
    s.t = 6.5 * DAY
    s.devices["phone"]["battery"] = 0.0
    assert CON.radio_status(s)["cb"]["available"] is False
    monkeypatch.setattr(CON, "_in_truck", lambda _s: True)
    assert CON.radio_status(s)["cb"]["available"] is True
    monkeypatch.setattr(CON, "radio_reach", lambda _s, sid, kind: (True, None))
    t0, bat = s.t, s.devices["phone"]["battery"]
    r = talk(client, channel="cb", offer="help", direction="you_come")
    assert r["ok"], r
    assert s.t == t0 + CON.RADIO_MIN and s.devices["phone"]["battery"] == bat == 0.0
    assert "s1" in s.contacts["talks"]


def test_radio_range_by_terrain_and_scan(client, monkeypatch):
    s = sim(client)
    flat = dict(CON.profile(s, "s1"), terrain=0.0, km=8, cb=True)
    hilly = dict(flat, terrain=1.0)
    assert CON.radio_range("cb", flat) > CON.radio_range("cb", hilly)
    assert CON.radio_range("ham", flat) > CON.radio_range("cb", flat)
    s.t = 6.5 * DAY
    monkeypatch.setattr(CON, "_in_truck", lambda _s: True)
    monkeypatch.setattr(CON, "profile", lambda _s, sid: dict(flat, id=sid))
    s.__dict__.pop("contacts", None)
    r = client.post("/api/phone/action", json={"app": "contacts", "action": "scan",
                                               "params": {"channel": "cb"}}).json()
    assert r["ok"], r
    # Funker in Reichweite werden gefunden (Strom/Geraet/Reichweite entscheiden), Zeit ist gebucht
    assert set(s.contacts["known"]) <= {x["id"] for x in CON._roster(s)}
    assert r["minutes"] == CON.RADIO_MIN


def test_radio_requires_equipment(client):
    s = sim(client)
    know(s)
    r = talk(client, channel="cb")
    assert r["ok"] is False and "Lkw" in r["reason"]


# ------------------------------------------------------------------ Telefon-API / Spielstand
def test_contacts_app_in_phone_api(client):
    s = sim(client)
    know(s)
    r = client.post("/api/phone/open", json={"app": "contacts"}).json()
    assert r["ok"] and r["minutes"] == 0.0
    c = r["content"]
    assert c["window"]["phase"] == "open" and c["people"][0]["sid"] == "s1"
    it = c["people"][0]
    assert {"km", "richtung", "supplies", "skills", "needs", "persona", "site"} <= set(it)
    assert "contacts" in [a["id"] for a in r["phone"]["apps"]]


def test_roundtrip_through_savegame(tmp_path):
    store = SG.FileStore(tmp_path / "saves")
    c1 = TestClient(S.create_app(SEED, "stub", "template", tmp_path / "log", store))
    assert c1.post("/api/new", json={"answers": None}).status_code == 200
    s1 = sim(c1)
    t = _agree(c1)
    assert store.slots() == ["auto"]
    h1 = SG.state_hash(sess(c1))
    c2 = TestClient(S.create_app(SEED, "stub", "template", tmp_path / "log2", store))
    s2 = sim(c2)
    assert s2 is not s1 and SG.state_hash(sess(c2)) == h1
    assert s2.contacts == s1.contacts
    # weiter: die Verabredung wird nach dem Laden genauso erfuellt
    for s in (s1, s2):
        s._advance(t["meeting"]["t_meet"] - s.t + 5.0, "wait")
    assert s1.contacts == s2.contacts and s2.contacts["talks"]["s1"]["status"] == "arrived"


def test_contact_names_avoid_player_first_name(tmp_path):
    from proto.housesim import survivors as SURV
    ref = SURV.roster(SEED, "kleinstadt")
    first = ref[1]["vorname"]
    SURV.avoid_first_name(SEED, first)
    try:
        r2 = SURV.roster(SEED, "kleinstadt")
        assert all(x["vorname"] != first for x in r2 if not x.get("intl"))
        assert r2 == SURV.roster(SEED, "kleinstadt")          # deterministisch
    finally:
        SURV.avoid_first_name(SEED, "")


def test_text_grammar_and_labels():
    from proto.housesim import survivors as SURV
    s = {"vorname": "Anna", "name": "Anna K.", "beruf": "x", "ort": "in Testdorf", "ortname": "Testdorf"}
    assert SURV._fill("Hier ist {vorname} aus {ort}.", s) == "Hier ist Anna aus Testdorf."
    assert SURV._fill("Ich bin {vorname}, {ort}.", s) == "Ich bin Anna, in Testdorf."
    lab = SURV.label({"intl": True, "name": "Li M.", "ortname": "Teststadt, Testland", "km": 6611})
    assert lab == "Li M. (Teststadt, Testland · 6.611 km)"


def test_profile_consistent_and_readable_and_meeting_deadline(client):
    s = sim(client)
    for sid in ("s1",):
        know(s, sid)
    for i in range(1, 6):
        p = CON.profile(s, f"s{i}") if SURV_has(s, f"s{i}") else None
        if p and "nahrung" in p["needs"]:
            assert CON._supplies_label(p["supplies"]["food_days"]) == "wenig"
    assert CON.water_label("leitung/regen") == "Leitung und Regenwasser"
    warm(s)
    talk(client, offer="help", direction="you_come")
    m = s.contacts["talks"]["s1"]["meeting"]
    assert m["deadline_text"].startswith("Tag ") and m["travel"] and m["km"] >= 1
    assert m["deadline_text"] in m["conditions"][0]["text"]


def SURV_has(s, sid):
    from proto.housesim import survivors as SURV
    return SURV.by_id(s.seed, sid, s.wohnort) is not None
