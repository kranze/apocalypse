"""Tests der Objekt-DB-Anbindung (#74): Lader + Ausschluesse, Abbildung der Altgegenstaende,
Behaelterinhalte nach Fundort, Faehigkeits-Aktionen (pry/dig/cover/contain_liquid), Ledger.
Reine Python-Tests, kein Netz. Regression/Bots laufen mit HOUSESIM_LEGACY_ONLY=1 (conftest); hier
schaltet ``legacy_only=False`` je Sim die DB-Inhalte ein."""
import json
import time

import pytest

from proto.housesim import actions as ACT
from proto.housesim import bodies as B
from proto.housesim import catalog as CAT
from proto.housesim import effects as FX
from proto.housesim import interact as INT
from proto.housesim import items as IT
from proto.housesim.names import de, scrub
from proto.housesim.sim import LedgerError, Sim, get_world

SEED = 42


@pytest.fixture(scope="module")
def cat():
    return CAT.get()


@pytest.fixture(scope="module")
def world():
    return get_world(SEED)


def db_sim(seed=SEED, world=None):
    return Sim(seed, world or get_world(seed), legacy_only=False)


def give(s, item, qty=1):
    s.inv.append(s._stack(item, qty))
    s.ledger["source"][("lazy", item)] += qty


# ================================================================ Lader
def test_loader_is_fast_with_cache_and_indexes(cat):
    CAT.get()                                     # Cache sicher warm
    t = time.time()
    c2 = CAT.load()
    assert time.time() - t < 2.0
    assert len(c2) == len(cat) > 9000
    assert cat.by_parent["hand_tool"] and cat.by_loc["home_kitchen"]
    assert cat.by_verb["pry"][0][0] >= cat.by_verb["pry"][-1][0]        # absteigend sortiert
    assert cat.get("claw_hammer")["verbs"]["pry"] > 0.5


def test_invalid_entries_are_excluded_with_reason(cat):
    ex = cat.excluded
    assert 25 <= len(ex) <= 60
    assert "Dichte" in ex["doorbell_wire"][0] and "unmoeglich" in ex["doorbell_wire"][0]
    assert "Li-Ion" in ex["drill_battery_cell"][0]
    assert any("reserviert" in r for r in ex["tap_water"])
    assert "tap_water" not in cat and "doorbell_wire" not in cat
    assert all(why for why in ex.values())
    assert sum(CAT.exclusion_summary(cat).values()) == len(ex)


def test_loader_excludes_bad_entries_from_a_custom_file(tmp_path):
    good = {"id": "test_hammer", "name_de": "Testhammer", "parent": "hand_tool",
            "size_m": {"w": 0.3, "d": 0.1, "h": 0.05}, "mass_kg": 0.8, "placement": "container",
            "stackable": False, "materials": [{"material": "steel", "share": 1.0}],
            "electrical": None, "fuel": None, "container": None, "food": None, "consumes": [],
            "state": [], "affordances": [{"verb": "hammer", "strength": 0.9},
                                         {"verb": "pry", "strength": 0.6}],
            "found_in": [{"location": "home_garage", "count_per_location": 0.5}],
            "lifetime_years": 20, "notes_de": ""}
    flat_cable = dict(good, id="flat_cable", size_m={"w": 0.0, "d": 0.0, "h": 0.0})
    cell = dict(good, id="fat_cell", mass_kg=0.1,
                electrical={"role": "storage", "power_w": 1, "battery_wh": 40, "voltage_v": 3.7,
                            "mains": False}, state=["charge"])
    bad_verb = dict(good, id="bad_verb", affordances=[{"verb": "teleport", "strength": 1}])
    broken = {"id": "broken"}
    p = tmp_path / "objects.json"
    p.write_text(json.dumps({"objects": [good, flat_cable, cell, bad_verb, broken, dict(good)]}),
                 encoding="utf-8")
    c = CAT.load(p, use_cache=False)
    assert set(c.recs) == {"test_hammer"}
    assert "Mass <= 0" in c.excluded["flat_cable"]
    assert any("Li-Ion" in r for r in c.excluded["fat_cell"])
    assert any("unbekanntes Verb" in r for r in c.excluded["bad_verb"])
    assert any("unvollstaendig" in r for r in c.excluded["broken"])
    assert c.get("test_hammer")["game"]["force"] == pytest.approx(1.8)     # pry 0,6 x 3


# ================================================================ Altgegenstaende
def test_every_legacy_item_is_mapped_and_targets_exist(cat):
    assert set(CAT.LEGACY_MAP) == set(IT.ITEMS)
    for old, new in CAT.LEGACY_MAP.items():
        assert new is None or new in cat, (old, new)


def test_legacy_items_keep_ids_and_game_values(cat):
    assert IT.info("crowbar")["force"] == 3.0 and IT.info("hammer")["force"] == 1.5
    assert IT.info("canned_food")["kcal"] == 500 and IT.info("backpack")["cap"] == 10.0
    assert IT.info("bandages")["heal"] == 0.2 and IT.info("milk")["hl"] == 2.0
    # Faehigkeiten kommen aus dem zugeordneten DB-Eintrag
    assert IT.verb_strength("crowbar", "pry") == 1.0
    assert IT.verb_strength("shovel", "dig") > 0.5
    assert IT.verb_strength("jacket", "wear") > 0 and IT.verbs("cellar_key") == {}


def test_db_items_get_derived_game_values(cat):
    k = IT.info("thermos_flask")
    assert k["mass"] == pytest.approx(0.45) and k["contain_liquid"] >= 0.6 and k["vessel_l"] >= 0.9
    assert IT.is_item("electric_kettle") and not IT.is_item("laser_rifle")
    sp = IT.info("spade")
    assert sp["dig"] >= 0.9
    food = next(r for r in cat.recs.values() if r["game"].get("kcal") and r["game"].get("hl"))
    assert IT.info(food["id"])["hl"] > 0
    heal = next(r for r in cat.recs.values() if r["game"].get("heal"))
    assert 0 < IT.info(heal["id"])["heal"] <= 0.3
    assert de("electric_kettle") == "Wasserkocher" and de("pasta") == "Nudeln"
    assert "Wasserkocher" in scrub("Du findest electric_kettle hier.")


# ================================================================ Behaelterinhalte nach Fundort
def home_containers(s, tags):
    w = s.world
    return [c for c, ct in w.containers.items() if ct.tag in tags and w.nodes[ct.node].zone == "home"]


def test_kitchen_contents_come_from_found_in(world):
    kettles = 0
    n = 120
    for seed in range(n):
        s = db_sim(seed, world)
        got = set()
        for cid in home_containers(s, ("kitchen_cabinet", "fridge")):
            got |= {st["item"] for st in s._generate(cid)}
        kettles += "electric_kettle" in got
        assert not got & {"tap_water"}
    assert 0.65 <= kettles / n <= 0.95                      # DB: 0,8 Wasserkocher je Kueche


def test_fridge_only_cold_goods_and_cabinet_none(world):
    s = db_sim(world=world)
    fr = home_containers(s, ("fridge",))[0]
    cab = home_containers(s, ("kitchen_cabinet",))[0]
    cat = CAT.get()
    cold = [x["item"] for x in s._generate(fr) if x["item"] in cat.recs and x["item"] not in IT.ITEMS]
    assert cold and all(CAT.is_cold_type(cat.recs[i]) for i in cold)
    assert not any(CAT.is_cold_type(cat.recs[x["item"]]) for x in s._generate(cab)
                   if x["item"] in cat.recs and x["item"] not in IT.ITEMS)


def test_garage_tools_and_shop_shelves_have_plausible_goods(world):
    s = db_sim(world=world)
    cat = CAT.get()
    toolbox = home_containers(s, ("tool_box",))[0]
    items = [x["item"] for x in s._generate(toolbox) if x["item"] not in IT.ITEMS]
    parents = {cat.recs[i]["parent"] for i in items if i in cat.recs}
    assert parents <= {"hand_tool", "measuring_tool", "tool_accessory", "fastener"}
    assert any(cat.recs[i]["parent"] == "hand_tool" for i in items if i in cat.recs)
    shop = [c for c, ct in s.world.containers.items() if ct.tag == "supermarket_shelf"]
    got = [x["item"] for c in shop for x in s._generate(c)
           if x["item"] in cat.recs and x["item"] not in IT.ITEMS]
    assert got and all("supermarket" in dict(cat.recs[i]["found"]) for i in got)
    ph = [c for c, ct in s.world.containers.items() if ct.tag == "pharmacy_shelf"]
    pg = [x["item"] for c in ph for x in s._generate(c)
          if x["item"] in cat.recs and x["item"] not in IT.ITEMS]
    assert all(cat.recs[i]["parent"] in CAT.LOCATION_PARENTS["pharmacy"] for i in pg)


def test_contents_are_deterministic_and_keep_legacy_base(world):
    a, b = db_sim(world=world), db_sim(world=world)
    for cid in sorted(world.containers):
        assert a._generate(cid) == b._generate(cid)
    # Grundstock bleibt: dieselben Altgegenstaende wie ohne DB, DB ergaenzt nur
    cid = next(c for c, ct in world.containers.items() if ct.tag == "kitchen_cabinet")
    only_old = {x["item"]: x["qty"] for x in Sim(SEED, world, legacy_only=True)._generate(cid)}
    with_db = {x["item"]: x["qty"] for x in db_sim(world=world)._generate(cid)}
    assert all(with_db.get(i) == q for i, q in only_old.items())
    assert len(with_db) > len(only_old)


def test_legacy_only_switch_has_no_catalog_source(world):
    s = Sim(SEED, world, legacy_only=True)
    for cid in world.containers:
        s._generate(cid)
    assert not any(k == "catalog" for k, _ in s.ledger["source"])
    assert Sim(SEED, world).legacy_only == IT.LEGACY_ONLY       # Standard folgt dem Schalter
    assert Sim(SEED, world, legacy_only=False).legacy_only is False


# ================================================================ Ledger / Bilanz
def test_ledger_and_audit_with_db_items(world):
    s = db_sim(world=world)
    s.pos = next(iter(s.world.home_rooms))
    taken = 0
    homes = [c for c in sorted(world.containers) if world.nodes[world.containers[c].node].zone == "home"]
    for cid in homes:
        s.pos = world.containers[cid].node
        s.sleep_need = s.thirst = s.hunger = 1.0
        assert s.open(cid).ok
        for st in list(s.contents[cid]):
            if st["item"] in CAT.get().recs and st["item"] not in IT.ITEMS \
                    and IT.carry_mass(st["item"]) <= 1.0 and taken < 12:
                if s.take(st["item"], 1, cid).ok:
                    taken += 1
        s.audit()
    assert taken
    src = sum(v for (k, _), v in s.ledger["source"].items() if k == "catalog")
    assert src > 100 and s.stats["catalog_items"] == src
    # Zustandsvariablen (Ladung/Fuellstand) bleiben 0..1 und werden mit dem Stueck mitgenommen
    with_state = [x for x in s.inv if x.get("state")]
    for x in with_state:
        assert all(0 <= v <= 1 for v in x["state"].values())
    s.inv.append(dict(s._stack("aa_alkaline_battery", 1), state={"charge": 1.5}))
    s.ledger["source"][("lazy", "aa_alkaline_battery")] += 1
    with pytest.raises(LedgerError):
        s.audit()


def test_audit_catches_catalog_creation_from_nothing(world):
    s = db_sim(world=world)
    s.inv.append(s._stack("electric_kettle", 1))          # ohne Quelle gebucht
    with pytest.raises(LedgerError):
        s.audit()


# ================================================================ Aktionen ueber Faehigkeiten
def pry_items(cat):
    ok = [(r["game"]["force"], i) for i, r in cat.recs.items()
          if "force" in r["game"] and i not in IT.ITEMS]
    return sorted(ok)


def test_door_pry_with_any_item_above_threshold(cat):
    ok = pry_items(cat)
    strong = next(i for f, i in reversed(ok) if f >= 2.5)            # z. B. Klauenhammer
    weak = next(i for f, i in ok if f < 1.0)                         # zu schwach fuer n1_door
    for item, expect_ok in ((strong, True), (weak, False), ("electric_kettle", False)):
        s = db_sim()
        s.pos = "n1_front" if "n1_front" in s.world.nodes else s.pos
        # an die Tuer stellen: Knoten, von dem aus die Tuer erreichbar ist
        lk = "n1_door"
        for nid in s.world.nodes:
            s.pos = nid
            if s._at_lock(lk):
                break
        else:
            pytest.skip("keine Tuer gefunden")
        give(s, item)
        r = s.force(lk, item)
        assert r.ok == expect_ok, (item, r.reason)
        if not expect_ok:
            assert "schwach" in r.reason or "kein Werkzeug" in r.reason
        s.audit()


def test_pry_threshold_is_verb_strength(cat):
    assert INT.pry_need("garage") == pytest.approx(1.5 / CAT.PRY_PER_FORCE)
    assert IT.info("crowbar")["force"] / CAT.PRY_PER_FORCE == IT.verb_strength("crowbar", "pry")
    for i in ("crowbar", "claw_hammer", "nail_puller"):                 # Hebelwerkzeuge
        assert IT.info(i)["force"] == pytest.approx(CAT.PRY_PER_FORCE * IT.verb_strength(i, "pry"),
                                                    abs=0.01) or i == "crowbar"
    s = db_sim()
    msg = INT._lock_reason(s, "pharm_door")
    assert "Hebelwerkzeug" in msg and "1.0" in msg


def test_best_tool_considers_db_items(cat):
    s = db_sim()
    give(s, "hammer")
    give(s, "claw_hammer")
    assert s.best_tool() == "claw_hammer"


def corpse_in_garden(s):
    oid = "corpse:1"
    s.pos = "home_garden"
    s.objects[oid]["node"] = "home_garden"
    s.sleep_need = s.thirst = s.hunger = 1.0
    return oid


def test_bury_with_any_dig_tool_and_time_scales(cat):
    s = db_sim()
    oid = corpse_in_garden(s)
    give(s, "electric_kettle")
    r = s.bury_body(oid)
    assert not r.ok and "Grabwerkzeug" in r.reason
    assert B.best_dig(s) == 0
    give(s, "hoe")
    assert 0.7 <= B.best_dig(s) <= 1.0
    m_hoe = B.bury_minutes(s)
    give(s, "spade")
    assert B.bury_minutes(s) <= m_hoe                      # Spaten graebt schneller als Hacke
    t0 = s.t
    r = s.bury_body(oid)
    assert r.ok and 120 <= s.t - t0 <= 240
    s.audit()


def test_cover_corpse_with_any_cover_item(cat):
    s = db_sim()
    oid, d = sorted(s.objects.items())[0]
    s.pos = d["node"]
    p = {"object": oid, "key": "zustand", "value": "zugedeckt"}
    give(s, "electric_kettle")
    assert "fehlt" in FX.EFFECTS["set_state"].validate(p, s)
    cover_item = next(i for i, r in sorted(cat.recs.items())
                      if r["game"].get("cover") and i not in IT.ITEMS and r["mass"] < 2)
    give(s, cover_item)
    assert FX.run("set_state", p, s).ok
    s.audit()


def test_fill_water_with_db_vessel(cat):
    vessel = next(i for i, r in sorted(cat.recs.items()) if r["game"].get("contain_liquid")
                  and i not in IT.ITEMS and r["mass"] < 1.0)
    s = db_sim()
    s.pos = next(n for n in s.world.home_rooms if s.world.nodes[n].tap)
    assert not s.take("tap_water", 1).ok                    # kein Gefaess
    reg = ACT.ActionRegistry()
    assert ACT.run_action(s, reg.get("fill_water"), {}).status == "rejected"
    give(s, vessel)
    assert [v for v, _ in s.vessels()] == [vessel]
    r = ACT.run_action(s, reg.get("fill_water"), {"anzahl": 1})
    assert r.ok and s.count("tap_water_bottle") == 1 and s.count(vessel) == 0
    s.audit()
    # leere Flasche hat Vorrang
    give(s, vessel)
    give(s, "empty_bottle")
    assert s.vessels()[0][0] == "empty_bottle"


def test_interaction_options_use_verbs_for_needs_and_uses(cat):
    s = db_sim()
    reg = ACT.ActionRegistry()
    assert INT.AFFORDANCE_DE["dig"] and INT.AFFORDANCE_DE["contain_liquid"]
    assert "dig" in ACT.AFFORDANCES and "contain_liquid" in ACT.AFFORDANCES
    d = reg.get("bury_corpse")
    assert d["bedingungen"][0] == {"art": "hat_affordance", "affordance": "dig", "min": 0.6}


# ================================================================ Planer-Kandidaten, Hinweise
def test_planner_gets_candidates_not_the_whole_db(world):
    from proto.housesim import intent as I
    s = db_sim(world=world)
    give(s, "claw_hammer")
    ex = I.state_excerpt(s)
    inv = {e["item"]: e for e in ex["inventory"]}
    assert inv["claw_hammer"]["verbs"] and inv["claw_hammer"]["de"]
    assert len(json.dumps(ex)) < 60000                     # kein DB-Dump
    cands = CAT.candidates(["claw_hammer", "hammer", "nonexistent"])
    assert [c["item"] for c in cands] == ["claw_hammer", "hammer"]
    assert "pry" in cands[0]["verbs"]


def test_where_hint_and_may_hold(world):
    s = db_sim(world=world)
    cab = home_containers(s, ("kitchen_cabinet",))[0]
    assert CAT.may_hold(world, cab, "wine_opener") or CAT.may_hold(world, cab, "electric_kettle")
    assert not CAT.may_hold(world, cab, "claw_hammer")
    assert not CAT.may_hold(world, cab, "pasta")           # Altgegenstand: Grundstock


# ================================================================ Balance, Replay, Bots
def test_db_food_is_capped_per_location(world):
    """Die DB ist dicht; ungedeckelt laegen ~30 Tage Essen im Haus (Spielvorgabe 2-3 Tage)."""
    tot = 0.0
    for seed in (1, 2, 3, 4):
        w = get_world(seed)
        s = db_sim(seed, w)
        for cid, c in w.containers.items():
            if w.nodes[c.node].zone == "home":
                tot += sum(x["qty"] * IT.info(x["item"]).get("kcal", 0) for x in s._generate(cid)
                           if x["item"] not in IT.ITEMS)
    assert tot / 4 <= 3000.0                           # DB-Anteil im Starthaus: ~1 Tag Polster
    assert CAT.RESOURCE_CAPS["home_kitchen"]["kcal"] <= 1500


def test_replay_flag_and_bots_default_to_legacy(tmp_path, monkeypatch):
    from proto.housesim import play as P
    from proto.housesim.intent import RulePlanner
    from proto.housesim.replay import replay
    from proto.housesim.runner import run
    monkeypatch.setattr(IT, "LEGACY_ONLY", False)
    g = P.Game(SEED, RulePlanner(), None, inp=lambda _p="": "/ende", out=lambda _t: None,
               log_dir=tmp_path, confirm=False)
    start = json.loads(g.log_path.read_text(encoding="utf-8").splitlines()[0])
    assert start["catalog"] is True and g.sim.legacy_only is False
    assert replay(g.log_path).legacy_only is False
    old = tmp_path / "old.jsonl"                       # aelteres Log ohne Feld -> nur alt
    old.write_text(json.dumps({"kind": "start", "seed": SEED, "profile": None}) + "\n",
                   encoding="utf-8")
    assert replay(old).legacy_only is True
    from proto.housesim import STRATEGIES
    name = sorted(STRATEGIES)[0]
    a, b = run(name, 2), run(name, 2, legacy_only=True)
    assert a["score"] == b["score"] and a["days"] == b["days"]
