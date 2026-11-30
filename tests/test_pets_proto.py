"""Tests fuer Haustiere (#70) - eingesperrt, hoerbar, zu retten - OHNE LLM/Netz."""
import types

import pytest

from proto.housesim import actions as ACT
from proto.housesim import chronicle as CHR
from proto.housesim import effects as FX
from proto.housesim import items as IT
from proto.housesim import pets as PE
from proto.housesim import profile as PR
from proto.housesim.intent import state_excerpt
from proto.housesim.sim import DAY, Sim, get_world

SEED = 42


def mk(answers=None, seed=SEED):
    p = PR.build_profile(seed, dict(answers or {}))
    return Sim(seed, get_world(seed), p)


@pytest.fixture
def reg():
    return ACT.ActionRegistry()


def give(s, item, qty=1):
    s.inv.append(s._stack(item, qty))
    s.ledger["source"][("lazy", item)] += qty


def only_pet(s, species="hund", house="n1", own=False, **kw):
    """Genau ein kontrolliertes Tier; alles andere (zufaellige Nachbartiere) entfernt."""
    node = house if not own else s.pos
    p = PE._make(s, "pet:1", species, "Bello", house, node, own)
    p.update(kw)
    s.pets = {"pet:1": p}
    return p


def keep_alive(s):
    s.hunger = s.thirst = s.sleep_need = 1.0
    s.hp = 1.0


def run_days(s, days):
    t_end = s.t + days * DAY
    while s.t < t_end - 1e-9:
        keep_alive(s)
        s._advance(min(DAY / 4, t_end - s.t), "rest")


def death_day(seed, species, house="n1", water_access=None):
    s = Sim(seed, get_world(seed))
    p = only_pet(s, species, house)
    if water_access is not None:
        p["water_access"] = water_access
        p["thirst"] = 1.0
    for _ in range(60 * 4):
        keep_alive(s)
        s._advance(DAY / 4, "rest")
        if p["status"] == "tot":
            return p["died_at"] / DAY
    return None


# ================================================================ Erzeugung
def test_neighbour_pets_are_deterministic_per_seed():
    a = PE.create(types.SimpleNamespace(seed=11, profile=None))
    b = PE.create(types.SimpleNamespace(seed=11, profile=None))
    assert a == b
    assert any(PE.create(types.SimpleNamespace(seed=k, profile=None)) !=
               PE.create(types.SimpleNamespace(seed=k + 1, profile=None)) for k in range(5))


def test_neighbour_pet_rates_are_realistic():
    n = 600
    cnt = {sp: 0 for sp in PE.SPECIES}
    for seed in range(n):
        for p in PE.create(types.SimpleNamespace(seed=seed, profile=None)).values():
            cnt[p["species"]] += 1
    houses = n * len(PE.HOUSES)
    assert 0.15 < cnt["hund"] / houses < 0.25
    assert 0.20 < cnt["katze"] / houses < 0.30
    assert 0.02 < cnt["kleintier"] / houses < 0.09


def test_neighbour_pets_start_locked_in_their_house():
    seen = 0
    for seed in range(40):
        for p in PE.create(types.SimpleNamespace(seed=seed, profile=None)).values():
            seen += 1
            assert p["status"] == "eingesperrt" and p["node"] == p["house"] in PE.HOUSES
            assert not p["own"]
    assert seen > 0


def test_own_pets_from_profile_live_in_the_house():
    s = mk({"haustiere": "hund_katze"})
    own = {p["species"]: p for p in s.pets.values() if p["own"]}
    assert set(own) == {"hund", "katze"}
    assert own["hund"]["name"] == s.profile.pets[0].name
    assert own["hund"]["node"] in s.world.home_rooms and own["katze"]["node"] in s.world.home_rooms
    assert own["hund"]["status"] == own["katze"]["status"] == "daheim"
    assert own["hund"]["food"] < 1.0 and own["hund"]["thirst"] < 1.0       # Hunger/Durst laufen
    s2 = mk({"haustiere": "keine"})
    assert not any(p["own"] for p in s2.pets.values())


def test_own_pet_food_is_stocked_via_ledger_source():
    s = mk({"haustiere": "hund"})
    pending = [(cid, it) for cid, lst in s.profile_pending.items() for it in lst
               if it[0] == "pet_food"]
    assert pending and pending[0][1][1] >= PE.PET_FOOD_START["hund"]
    cid = pending[0][0]
    s.pos = s.world.containers[cid].node
    s.open(cid)
    assert s.count("pet_food") == 0              # im Behaelter, noch nicht im Gepaeck
    assert any(st["item"] == "pet_food" for st in s.contents[cid])
    assert s.ledger["source"][("profile", "pet_food")] >= PE.PET_FOOD_START["hund"]
    s.audit()


def test_strength_is_wired_from_profile_body():
    strong = mk({"age": 25, "sex": "maennlich"})
    weak = mk({"age": 74, "sex": "weiblich"})
    assert strong.strength == pytest.approx(strong.profile.body["tragkraft_kg"] / 15.0)
    assert strong.strength > 1.0 > weak.strength
    assert Sim(SEED, get_world(SEED)).strength == 1.0


# ================================================================ Ueberleben
def test_survival_without_water_is_three_to_five_days():
    for seed in (1, 2, 3, 4):
        for sp in ("hund", "katze"):
            d = death_day(seed, sp, water_access=False)
            assert d is not None and 3.0 - 0.3 <= d <= 5.0 + 0.3, (seed, sp, d)
    for seed in (1, 2, 3):
        assert 4.0 - 0.3 <= death_day(seed, "kleintier") <= 8.0 + 0.3


def test_survival_with_water_source_is_one_to_three_weeks():
    ds = [death_day(seed, sp, water_access=True) for seed in range(1, 7)
          for sp in ("hund", "katze")]
    assert all(d is not None and 7.0 <= d <= 22.0 for d in ds), ds
    assert max(ds) - min(ds) > 3.0                       # echte Streuung je Seed/Tier
    assert death_day(3, "hund", water_access=True) == death_day(3, "hund", water_access=True)


# ================================================================ Bellen
def test_dog_barks_audible_outside_only_and_fades_to_silence():
    s = Sim(SEED, get_world(SEED))
    p = only_pet(s, "hund", "n1", water_access=True)
    assert PE.bark_level(p) > 0.9
    s.pos = "street_n1"
    assert PE.can_hear(s, p)
    facts = PE.state_facts(s)
    assert any("Hundegebell" in f and "Nachbarhaus 1" in f for f in facts)
    assert PE.state_facts(s) == []                        # nur bei Aenderung
    s.pos = s.world.home_rooms[0]
    assert not PE.can_hear(s, p)                          # im Haus: nichts zu hoeren
    s.pos = "street_n1"
    levels = []
    for _ in range(40):
        keep_alive(s)
        s._advance(DAY / 2, "rest")
        levels.append(PE.bark_level(p))
        if p["status"] == "tot":
            break
    assert levels[0] > levels[len(levels) // 2] > levels[-2] >= 0
    assert PE.bark_level(p) == 0.0 and p["status"] == "tot"
    assert any("verstummt" in f for f in PE.state_facts(s))


def test_barking_hints_get_weaker_over_time():
    s = Sim(SEED, get_world(SEED))
    only_pet(s, "hund", "n1", water_access=True)
    s.pos = "street_n1"
    texts = []
    for _ in range(60):
        texts += PE.state_facts(s)
        keep_alive(s)
        s._advance(DAY / 2, "rest")
        if s.pets["pet:1"]["status"] == "tot":
            break
    joined = " | ".join(texts)
    assert "anhaltendes Hundegebell" in joined and "schwächer" in joined
    assert joined.index("anhaltendes") < joined.index("schwächer")


def test_cats_are_silent_but_visible_at_window_and_far_zones_hear_nothing():
    s = Sim(SEED, get_world(SEED))
    cat = only_pet(s, "katze", "n1")
    assert PE.bark_level(cat) == 0.0
    s.pos = "street_n1"
    f = PE.state_facts(s)
    assert any("Katze" in x and "Fenster" in x for x in f) and not any("bell" in x for x in f)
    dog = only_pet(s, "hund", "n1")
    s.pos = "street_super"
    assert not PE.can_hear(s, dog)


def test_bark_ends_with_rescue():
    s = Sim(SEED, get_world(SEED))
    p = only_pet(s, "hund", "n1")
    s.pos = "n1"
    assert s.free_pet("pet:1").ok
    assert PE.bark_level(p) == 0.0 and p["status"] == "folgt"
    s.pos = "street_n1"
    assert not any("bell" in x for x in PE.state_facts(s))


# ================================================================ Retten
def test_rescued_dog_follows_cat_stays_small_animal_is_carried():
    s = Sim(SEED, get_world(SEED))
    dog = only_pet(s, "hund", "n1")
    s.pos = "n1"
    r = s.free_pet("pet:1")
    assert r.ok and dog["rescued"] and PE.here(s) == ["pet:1"]
    s.pos = "street_n1"
    assert PE.here(s) == ["pet:1"]                         # folgt
    # Katze
    cat = only_pet(s, "katze", "n2")
    s.pos = "n2"
    assert s.free_pet("pet:1").ok and cat["status"] == "frei"
    s.pos = "street_n2"
    assert PE.here(s) == []                                # bleibt im Haus
    # Kleintier
    kt = only_pet(s, "kleintier", "n1")
    s.pos = "n1"
    assert not s.free_pet("pet:1").ok                      # Kaefig: nicht befreien
    assert s.take_pet("pet:1").ok and kt["status"] == "folgt"
    s.pos = "street_n1"
    assert PE.here(s) == ["pet:1"]
    s.audit()


def test_cage_needs_free_load_and_dog_cannot_be_carried():
    s = Sim(SEED, get_world(SEED))
    only_pet(s, "kleintier", "n1")
    s.pos = "n1"
    give(s, "shovel", 5)                                   # 10 kg Last
    cap = s.capacity()
    s.inv.append(s._stack("fuel_canister", int(cap)))
    s.ledger["source"][("lazy", "fuel_canister")] += int(cap)
    r = s.take_pet("pet:1")
    assert not r.ok and "zu schwer" in r.reason
    only_pet(s, "hund", "n1")
    assert not s.take_pet("pet:1").ok


def test_rescue_needs_being_there_and_respects_locked_door():
    s = Sim(SEED, get_world(SEED))
    only_pet(s, "hund", "n1")
    assert not s.free_pet("pet:1").ok                      # nicht im Haus
    front = next(n for n in s.world.adj["n1"])
    assert s.world.edges[(front, "n1")]["lock"] == "n1_door"   # Tuer nach bestehender Logik
    s.pos = front
    s.locks["n1_door"] = "locked"
    assert not s.move("n1").ok and not s.free_pet("pet:1").ok
    s.locks["n1_door"] = "open"
    assert s.move("n1").ok and s.free_pet("pet:1").ok


def test_rescue_lifts_mood_and_company_keeps_it_up():
    s = Sim(SEED, get_world(SEED))
    only_pet(s, "hund", "n1")
    s.pos = "n1"
    m0 = s.mood
    assert s.free_pet("pet:1").ok
    assert s.mood >= m0 + PE.RESCUE_MOOD - 0.02
    s_with = Sim(SEED, get_world(SEED))
    only_pet(s_with, "hund", "n1")
    s_with.pos = "n1"
    s_with.free_pet("pet:1")
    s_without = Sim(SEED, get_world(SEED))
    only_pet(s_without, "hund", "n1")
    s_with.mood = s_without.mood = 0.0
    for _ in range(6):
        for x in (s_with, s_without):
            keep_alive(x)
            x._advance(60, "rest")
        s_with.pets["pet:1"]["food"] = s_with.pets["pet:1"]["thirst"] = 1.0
    assert s_with.mood > 0.1 > s_without.mood


def test_death_of_a_known_pet_lowers_mood_unknown_does_not():
    s = Sim(SEED, get_world(SEED))
    p = only_pet(s, "hund", "n1", water_access=True)
    s.pos = "street_n1"
    PE.state_facts(s)                                      # gehoert -> bekannt
    assert p["known"]
    s.mood = 0.0
    p["food"] = 0.0005
    p["starve_days"] = 0.01
    keep_alive(s)
    s._advance(30, "rest")
    assert p["status"] == "tot" and s.mood <= PE.LOSS_KNOWN_MOOD / 2 + 0.01
    s2 = Sim(SEED, get_world(SEED))
    q = only_pet(s2, "hund", "n2", water_access=True)
    q["food"], q["starve_days"] = 0.0005, 0.01
    s2.mood = 0.0
    s2.pos = s2.world.home_rooms[0]
    keep_alive(s2)
    s2._advance(30, "rest")
    assert q["status"] == "tot" and s2.mood >= -0.01       # nie gehoert: keine Trauer
    s2.pos = "n2"
    s2._ok("wait", (), 0)                                  # tot aufgefunden: kleiner Dämpfer
    assert s2.mood <= PE.FIND_DEAD_MOOD / 2 + 0.01
    assert any("zu spät" in f for f in PE.state_facts(s2))


# ================================================================ Eigene Tiere, Versorgung
def test_own_dog_meets_player_and_follows():
    s = mk({"haustiere": "hund"})
    dog = next(iter(s.pets.values()))
    assert dog["status"] == "daheim" and PE.here(s) == []
    s.pos = dog["node"]
    s._ok("move", (), 0)
    assert dog["status"] == "folgt" and dog["met"]
    facts = PE.state_facts(s)
    assert any(dog["name"] in f for f in facts)
    s.pos = s.world.home_rooms[-1]
    assert PE.here(s) == [dog["id"]]


def test_feeding_and_watering_use_supplies_through_ledger():
    s = mk({"haustiere": "hund"})
    dog = next(p for p in s.pets.values() if p["own"])
    s.pos = dog["node"]
    s._ok("move", (), 0)
    assert not s.feed_pet(dog["id"]).ok                    # ohne Futter: nichts entsteht
    give(s, "pet_food", 2)
    dog["food"] = 0.3
    r = s.feed_pet(dog["id"], 2)
    assert r.ok and dog["food"] > 0.6 and s.count("pet_food") == 0
    assert s.ledger["sink"][("pet", "pet_food")] == 2
    s.audit()
    assert not s.feed_pet(dog["id"]).ok                    # satt oder kein Futter mehr
    dog["thirst"] = 0.2
    give(s, "bottled_water", 1)
    kitchen = [n for n in s.world.home_rooms if not s.world.nodes[n].tap]
    s.pos = kitchen[0]
    r = s.water_pet(dog["id"])
    assert r.ok and dog["thirst"] == 1.0
    assert s.count("bottled_water") == 0 and s.count("empty_bottle") == 1
    assert s.ledger["sink"][("pet", "bottled_water")] == 1
    s.audit()


def test_canned_food_works_for_dog_but_not_for_small_animal():
    s = Sim(SEED, get_world(SEED))
    only_pet(s, "hund", "n1")["food"] = 0.4
    s.pos = "n1"
    give(s, "canned_food", 3)
    assert s.feed_pet("pet:1", 1).ok and s.ledger["sink"][("pet", "canned_food")] == 1
    s.audit()
    only_pet(s, "kleintier", "n1")["food"] = 0.4
    assert not s.feed_pet("pet:1").ok


def test_tap_water_for_pet_is_free_but_balanced():
    s = Sim(SEED, get_world(SEED))
    tap = next(n for n in s.world.home_rooms if s.world.nodes[n].tap)
    s.pos = tap
    p = only_pet(s, "hund", tap, own=True)
    p["thirst"] = 0.1
    s._ok("move", (), 0)
    assert s.tap_ok() and s.water_pet("pet:1").ok and p["thirst"] == 1.0
    s.audit()


def test_hungry_dog_is_announced_once():
    s = mk({"haustiere": "hund"})
    dog = next(p for p in s.pets.values() if p["own"])
    s.pos = dog["node"]
    s._ok("move", (), 0)
    PE.state_facts(s)
    dog["food"] = 0.4
    f = PE.state_facts(s)
    assert any("Hunger" in x for x in f)
    assert not any("Hunger" in x for x in PE.state_facts(s))


def test_stroking_has_cooldown_and_boosts_mood():
    s = mk({"haustiere": "katze"})
    cat = next(iter(s.pets.values()))
    s.pos = cat["node"]
    s._ok("move", (), 0)
    s.mood = 0.0
    assert s.stroke_pet(cat["id"]).ok and s.mood > 0.03
    r = s.stroke_pet(cat["id"])
    assert not r.ok and "gerade erst" in r.reason
    s._advance(PE.STROKE_COOLDOWN, "rest")
    assert s.stroke_pet(cat["id"]).ok


# ================================================================ Aktionen / Wirkungen
def test_canon_actions_exist_and_are_valid(reg):
    for aid in ("feed_pet", "water_pet", "free_pet", "take_pet", "stroke_pet"):
        d = reg.get(aid)
        assert d and d["herkunft"] == "canon" and ACT.validate_definition(d) == []


def test_actions_run_through_the_framework(reg):
    s = Sim(SEED, get_world(SEED))
    only_pet(s, "hund", "n1")["food"] = 0.3
    s.pos = "n1"
    give(s, "pet_food", 2)
    r = ACT.run_action(s, reg.get("free_pet"))
    assert r.ok and any("Freude" in f for f in r.facts)
    r = ACT.run_action(s, reg.get("feed_pet"), {"portionen": 2})
    assert r.ok and s.count("pet_food") < 2
    assert ACT.run_action(s, reg.get("stroke_pet")).ok
    assert ACT.run_action(s, reg.get("take_pet")).status == "rejected"      # Hund: nicht tragbar
    s.audit()


def test_action_requires_pet_in_room(reg):
    s = Sim(SEED, get_world(SEED))
    only_pet(s, "hund", "n1")
    r = ACT.run_action(s, reg.get("feed_pet"))
    assert not r.ok and r.status == "rejected"


def test_llm_cannot_set_pet_state_or_invent_pets():
    s = Sim(SEED, get_world(SEED))
    only_pet(s, "hund", "n1")
    s.pos = "n1"
    for v in ("tot", "folgt", "frei"):
        assert FX.run("set_state", {"object": "pet:1", "key": "zustand", "value": v}, s).ok is False
    assert not FX.run("feed_pet", {"pet": "pet:9", "portions": 1}, s).ok
    assert not FX.run("feed_pet", {"pet": "corpse:1", "portions": 1}, s).ok
    assert FX.EFFECTS["feed_pet"].check({"pet": "pet:1", "portions": 9}) is not None
    assert s.stats["pets_fed"] == 0


# ================================================================ Integration
def test_buried_family_member_stays_known_for_the_narrator():
    p = PR.build_profile(SEED, {"familienstand": "verheiratet", "kinder": 0, "age": 40})
    s = Sim(SEED, get_world(SEED), p)
    ch = CHR.Chronicle()
    oid = "corpse:1"
    name = p.household[0].name
    assert name not in ch.knowledge_block(s)
    s.pos = s.objects[oid]["node"]
    s.discover({s.pos})
    assert name in ch.knowledge_block(s)
    assert s.carry_body(oid, "garten").ok
    give(s, "shovel")
    keep_alive(s)
    assert s.bury_body(oid).ok and oid not in s.objects
    assert name in ch.knowledge_block(s) and s.known_members() == {0}
    assert name in state_excerpt(s)["profil"]


def test_knowledge_block_lists_heard_and_own_pets_only():
    s = mk({"haustiere": "hund"})
    ch = CHR.Chronicle()
    own = next(p for p in s.pets.values() if p["own"])
    assert own["name"] in ch.knowledge_block(s)
    s2 = Sim(SEED, get_world(SEED))
    only_pet(s2, "hund", "n1", water_access=True)
    assert "Tiere:" not in ch.knowledge_block(s2)           # ungehoert: unbekannt
    s2.pos = "street_n1"
    PE.state_facts(s2)
    assert "Hund bellt in Nachbarhaus 1" in ch.knowledge_block(s2)


def test_snapshot_restore_roundtrip_with_pets():
    s = mk({"haustiere": "hund_katze"})
    snap = s.snapshot()
    run_days(s, 2)
    s.restore(snap)
    assert s.t == 0.0 and all(p["status"] != "tot" for p in s.pets.values())
    run_days(s, 2)
    s.audit()


def test_pets_are_reproducible_for_fixed_seed():
    def run():
        s = mk({"haustiere": "hund_katze"})
        run_days(s, 6)
        return {k: (round(v["food"], 6), round(v["thirst"], 6), v["status"])
                for k, v in s.pets.items()}
    assert run() == run()
