"""Tests fuer Verwesung, Geruch und Gesundheitsrisiken (#69) - ohne LLM/Netz."""
import copy

import pytest

from proto.housesim import actions as ACT
from proto.housesim import bodies as B
from proto.housesim import climate as CLIM
from proto.housesim import items as IT
from proto.housesim.sim import DAY, Sim, get_world

SEED = 42


@pytest.fixture
def sim():
    return Sim(SEED, get_world(SEED))


@pytest.fixture
def reg():
    return ACT.ActionRegistry()


def give(s, item, qty=1):
    s.inv.append(s._stack(item, qty))
    s.ledger["source"][("lazy", item)] += qty


def const_temp(monkeypatch, indoor=20.0, outdoor=None):
    monkeypatch.setattr(CLIM, "indoor_temp", lambda sim, t: indoor)
    monkeypatch.setattr(CLIM, "outdoor_temp", lambda sim, t: indoor if outdoor is None else outdoor)


def force_stage(s, oid, stage):
    b = B.ensure_state(s)[oid]
    b["add"] = B.ADD_START[stage - 1] + 0.1
    b["stage"] = stage
    b["temp"] = 20.0


def keep_alive(s):
    s.hunger = s.thirst = s.sleep_need = 1.0
    s.hp = 1.0


def run_days(s, oid, days):
    """Zeit vorspulen; Beduerfnisse werden aufgefuellt (es geht nur um die Leiche)."""
    t_end = s.t + days * DAY
    while s.t < t_end - 1e-9:
        keep_alive(s)
        s._advance(min(DAY, t_end - s.t), "rest")


def corpse_room(s, oid="corpse:1"):
    s.pos = s.objects[oid]["node"]
    return oid


# ================================================================ Temperaturmodell
def test_climate_is_deterministic_and_seasonal(sim):
    a = [CLIM.outdoor_temp(sim, t) for t in range(0, 5 * 1440, 200)]
    sim2 = Sim(SEED, get_world(SEED))
    assert a == [CLIM.outdoor_temp(sim2, t) for t in range(0, 5 * 1440, 200)]
    # Mitte Mai milder als Winter (Startdatum konfigurierbar)
    may = CLIM.daily_mean(sim, 0.0)
    sim2.start_doy = 15
    assert CLIM.daily_mean(sim2, 0.0) < may - 5
    # Tageskurve: nachmittags waermer als nachts (Spielbeginn = 07:00)
    day = [CLIM.outdoor_temp(sim, m) for m in range(0, 1440, 60)]
    assert max(day) - min(day) > 5


def test_climate_noise_depends_on_seed():
    a, b = Sim(1, get_world(1)), Sim(2, get_world(2))
    assert [round(CLIM.outdoor_temp(a, t), 3) for t in range(0, 4000, 400)] != \
           [round(CLIM.outdoor_temp(b, t), 3) for t in range(0, 4000, 400)]


def test_indoor_heated_then_approaches_outdoor(sim):
    t0 = CLIM.heating_off_t(sim)
    assert CLIM.indoor_temp(sim, 0.0) == pytest.approx(20.0)
    assert CLIM.indoor_temp(sim, t0) == pytest.approx(20.0)
    assert CLIM.indoor_temp(sim, t0 + 1.0) == pytest.approx(20.0, abs=0.1)   # stetig
    late = t0 + 6 * 1440
    gap = abs(CLIM.indoor_temp(sim, late) - CLIM.daily_mean(sim, late))
    assert gap < 3.0 and CLIM.indoor_temp(sim, late) < 19.0


# ================================================================ Stufen / Schwellen
def test_ten_stages_defined_and_monotonic():
    assert [s[0] for s in B.STAGES] == list(range(1, 11))
    assert list(B.ADD_START) == sorted(B.ADD_START)
    assert B.stage_of(0.0) == 1 and B.stage_of(7299.0) == 9 and B.stage_of(7300.0) == 10


@pytest.mark.parametrize("stage,lo,hi", [
    (2, 3 / 24, 3 / 24), (3, 1.5, 1.5), (4, 3, 3), (5, 7, 7), (6, 14, 14), (7, 21, 21),
    (8, 30, 60), (9, 90, 120), (10, 330, 400)])
def test_stage_times_at_20c_match_table(stage, lo, hi):
    d = B.days_to_stage(stage, 20.0, indoor=True)
    assert lo * 0.999 <= d <= hi * 1.001


def test_simulated_stage_times_at_20c(sim, monkeypatch):
    const_temp(monkeypatch, 20.0)
    s = sim
    s.init_corpse_state("corpse:1", died_at=0.0, indoor=True)
    seen = {}
    while s.t < 22 * DAY and 7 not in seen:
        keep_alive(s)
        s._advance(10, "rest")
        st = s.bodies["corpse:1"]["stage"]
        seen.setdefault(st, s.t / DAY)
    for stage, days in ((3, 1.5), (4, 3.0), (5, 7.0), (6, 14.0), (7, 21.0)):
        assert seen[stage] == pytest.approx(days, abs=0.02), (stage, seen)
    assert seen[2] * 24 == pytest.approx(3.0, abs=0.2)


def test_5c_much_slower_and_frost_stops(sim, monkeypatch):
    assert B.days_to_stage(3, 5.0) == pytest.approx(4 * B.days_to_stage(3, 20.0))
    assert B.days_to_stage(5, 5.0) == pytest.approx(28.0)
    assert B.days_to_stage(3, 0.0) == float("inf") and B.days_to_stage(3, -4.0) == float("inf")
    const_temp(monkeypatch, 5.0)
    sim.init_corpse_state("corpse:1", died_at=0.0, indoor=True)
    run_days(sim, "corpse:1", 5)
    assert sim.bodies["corpse:1"]["stage"] == 2          # nach 5 Tagen bei 5 Grad erst Stufe 2
    assert sim.bodies["corpse:1"]["add"] == pytest.approx(25.0, abs=0.5)
    const_temp(monkeypatch, -3.0)
    before = sim.bodies["corpse:1"]["add"]
    run_days(sim, "corpse:1", 30)
    assert sim.bodies["corpse:1"]["add"] == before         # Stillstand


def test_outdoor_faster_than_indoor(sim, monkeypatch):
    const_temp(monkeypatch, 15.0)
    sim.init_corpse_state("corpse:1", died_at=0.0, indoor=True)
    sim.init_corpse_state("corpse:2", died_at=0.0, indoor=False)
    sim.objects["corpse:2"]["node"] = "home_garden"
    run_days(sim, "corpse:1", 4)
    assert sim.bodies["corpse:2"]["add"] == pytest.approx(1.5 * sim.bodies["corpse:1"]["add"],
                                                          rel=1e-6)


def test_init_corpse_state_for_any_corpse_and_old_death(sim):
    s = sim
    s.objects["corpse:9"] = {"klasse": "corpse", "node": s.objects["corpse:1"]["node"]}
    st = s.init_corpse_state("corpse:9", died_at=-30 * DAY, indoor=True)
    assert st["stage"] == 7 and st["indoor"] and not st["buried"]
    # lazy: Leiche ohne expliziten Aufruf bekommt trotzdem einen Zustand
    s.objects["corpse:7"] = {"klasse": "corpse", "node": s.objects["corpse:1"]["node"]}
    s._advance(10, "rest")
    assert "corpse:7" in s.bodies and s.bodies["corpse:7"]["stage"] == 2
    s.audit()


def test_default_death_is_a_few_hours_before_waking(sim):
    for st in B.ensure_state(sim).values():
        assert -400 < st["died_at"] < -250 and st["stage"] == 2


# ================================================================ Geruch
def test_no_smell_before_stage_3_then_grows_and_fades(sim):
    oid = corpse_room(sim)
    assert B.room_smell(sim, sim.pos) == 0.0
    levels = []
    for stage in range(1, 11):
        force_stage(sim, oid, stage)
        levels.append(B.room_smell(sim, sim.pos))
    assert levels[0] == levels[1] == 0.0 and levels[2] > 0
    assert max(levels) == levels[5] and levels[9] == 0.0
    assert levels[5] > levels[6] > levels[7] > levels[8]


def test_smell_door_window_and_count(sim):
    oid = corpse_room(sim)
    force_stage(sim, oid, 6)
    here = sim.pos
    base = B.room_smell(sim, here)
    w = sim.world
    nb = next(n for n in w.adj[here] if not w.edges[(here, n)]["outside"])
    closed = B.room_smell(sim, nb)
    sim.set_obj_state(sim.door_id(here, nb), "zustand", "offen")
    opened = B.room_smell(sim, nb)
    assert 0 < closed < opened < base
    sim.obj_state[f"window:{here}"] = {"zustand": "offen"}
    assert B.room_smell(sim, here) < base * 0.7            # Lueften hilft
    sim.obj_state.pop(f"window:{here}")
    # zweite Leiche im selben Raum: mehr Geruch
    force_stage(sim, oid, 4)
    base = B.room_smell(sim, here)
    sim.objects["corpse:2"]["node"] = here
    force_stage(sim, "corpse:2", 4)
    sim.bodies["corpse:2"]["indoor"] = True
    assert B.room_smell(sim, here) > base


def test_smell_hurts_sleep_appetite_mood_but_never_health(sim):
    oid = corpse_room(sim)
    ctrl = Sim(SEED, get_world(SEED))
    ctrl.pos = sim.pos
    force_stage(sim, oid, 6)
    for x in (sim, ctrl):
        x.sleep_need = 0.3
        x.hunger = 0.4
        x.hp = 0.8
    sim._advance(240, "sleep")
    ctrl._advance(240, "sleep")
    assert sim.sleep_need < ctrl.sleep_need - 0.02          # schlechtere Erholung
    assert sim.mood < ctrl.mood - 0.05                      # schlechtere Stimmung
    assert B.appetite_factor(sim) < 0.8 and B.appetite_factor(ctrl) == 1.0
    assert sim.__dict__["nausea"] > 0                       # kurzzeitige Uebelkeit
    # Gesundheit: nie direkter Schaden durch Geruch (gleicher Verlauf wie ohne Leiche)
    assert sim.hp == pytest.approx(ctrl.hp)
    assert sim.hunger == pytest.approx(ctrl.hunger)


def test_appetite_reduces_food_intake(sim):
    oid = corpse_room(sim)
    ctrl = Sim(SEED, get_world(SEED))
    ctrl.pos = sim.pos
    force_stage(sim, oid, 6)
    for x in (sim, ctrl):
        x.hunger = 0.3
        give(x, "canned_food", 1)
        assert x.consume("canned_food", 1).ok
    assert sim.hunger < ctrl.hunger - 0.03
    sim.audit()


def test_nausea_fades(sim):
    oid = corpse_room(sim)
    force_stage(sim, oid, 6)
    sim._advance(120, "rest")
    assert sim.__dict__["nausea"] > 0.2
    # raus aus dem Haus: klingt ab
    sim.pos = "home_garden"
    sim._advance(300, "rest")
    assert sim.__dict__["nausea"] < 0.05


def test_flies_spoil_open_food_faster(sim):
    oid = corpse_room(sim)
    ctrl = Sim(SEED, get_world(SEED))
    ctrl.pos = sim.pos
    force_stage(sim, oid, 5)
    for x in (sim, ctrl):
        x.floors.setdefault(x.pos, []).append(x._stack("milk", 1))
        x.ledger["source"][("lazy", "milk")] += 1
    sim.sleep_need = ctrl.sleep_need = 1.0
    sim._advance(600, "rest")
    ctrl._advance(600, "rest")
    qs = sim.floors[sim.pos][0]["q"], ctrl.floors[ctrl.pos][0]["q"]
    sim._sweep()
    ctrl._sweep()
    q_s = sim.floors[sim.pos][0]["q"] if sim.floors[sim.pos] else 0.0
    q_c = ctrl.floors[ctrl.pos][0]["q"]
    assert q_s < q_c
    assert B.decay_factor(sim, sim.pos) == 2.0 and B.decay_factor(ctrl, ctrl.pos) == 1.0
    assert qs  # genutzt


# ================================================================ Infektion
def _infected_count(gloves, mask, stage, n=60):
    c = 0
    for seed in range(n):
        s = Sim(seed, get_world(SEED))
        oid = sorted(s.objects)[0] if s.objects else None
        if oid is None:
            s.objects["corpse:1"] = {"klasse": "corpse", "node": s.pos}
            oid = "corpse:1"
        force_stage(s, oid, stage)
        if gloves:
            give(s, "work_gloves")
        if mask:
            give(s, "face_mask")
        r = B.handle_contact(s, oid)
        c += r["infected"]
    return c


def test_no_contact_risk_before_stage_5_or_for_skeleton():
    assert B.contact_risk(4) == 0 and B.contact_risk(10) == 0
    assert all(B.contact_risk(s) > 0 for s in (5, 6, 7, 8, 9))
    assert _infected_count(False, False, 4) == 0


def test_carrying_without_gloves_can_infect_with_gloves_far_less():
    bare = _infected_count(False, False, 6)
    gl = _infected_count(True, False, 6)
    both = _infected_count(True, True, 6)
    assert bare >= 20                       # ~50 % von 60
    assert gl < bare * 0.6
    assert both <= gl
    assert _infected_count(False, False, 6) == bare       # deterministisch


def test_infection_course_incubation_thirst_recovery(sim):
    s = sim
    assert B.infect(s, onset_h=6.0) and not B.infect(s)
    assert not B.is_ill(s)
    ctrl = Sim(SEED, get_world(SEED))
    for x in (s, ctrl):
        x.thirst = x.sleep_need = x.hunger = 1.0
    s._advance(300, "rest")
    ctrl._advance(300, "rest")
    assert s.thirst == pytest.approx(ctrl.thirst)           # noch Inkubation
    s._advance(300, "rest")
    ctrl._advance(300, "rest")
    assert B.is_ill(s) and s.thirst < ctrl.thirst           # Durchfall -> Durst
    # heilbar mit Ruhe und Wasser
    for _ in range(40):
        keep_alive(s)
        s._advance(240, "sleep")
        if not s.__dict__.get("illness"):
            break
    assert not s.__dict__.get("illness") and s.stats["illness_over"] == 1


def test_antibiotics_shorten_illness(sim):
    B.infect(sim, onset_h=0.0)
    before = sim.__dict__["illness"]["remaining"]
    give(sim, "antibiotics")
    assert sim.consume("antibiotics", 1).ok
    assert sim.__dict__["illness"]["remaining"] == pytest.approx(before * 0.5, rel=0.05)


def test_water_near_corpse_contaminated_only_for_real_sources(sim):
    s = sim
    oid = corpse_room(s)
    force_stage(s, oid, 5)
    assert not B.water_contaminated(s, s.pos)               # Leitungsnetz/ohne Quelle: nein
    s.world.nodes[s.pos].water_source = True
    try:
        assert B.water_contaminated(s, s.pos)
        assert B.drink_source(s, s.pos, boiled=True)["risk"] == 0.0
        hits = 0
        for seed in range(30):
            x = Sim(seed, get_world(SEED))
            x.objects["corpse:1"] = {"klasse": "corpse", "node": s.pos}
            force_stage(x, "corpse:1", 5)
            hits += B.drink_source(x, s.pos)["infected"]
        assert hits > 5
    finally:
        del s.world.nodes[s.pos].water_source


# ================================================================ Trauer
def test_grief_on_discovery_decays_and_burial_helps(sim):
    s = sim
    nodes = {s.objects["corpse:1"]["node"]}
    assert s.discover(nodes)
    m0 = s.mood
    assert m0 <= B.GRIEF_FIRST_MOOD + 1e-9
    s._advance(24 * 60, "rest")
    assert -0.3 < s.mood < 0                   # klingt langsam ab, bleibt aber spuerbar
    assert s.__dict__["grief"] > 0.3
    g = s.__dict__["grief"]
    s.pos = "home_garden"
    s.objects["corpse:1"]["node"] = "home_garden"
    give(s, "shovel")
    assert s.bury_body("corpse:1").ok
    assert s.__dict__["grief"] < g * 0.6


# ================================================================ Tragen
def test_carry_to_neighbour_room_and_garden(sim):
    s = sim
    oid = corpse_room(s)
    t0 = s.t
    r = s.carry_body(oid, "nebenan")
    assert r.ok and s.objects[oid]["node"] == s.pos == r.info["target"]
    assert r.minutes > 4 and s.t > t0 + 4
    r = s.carry_body(oid, "garten")
    assert r.ok and s.pos == "home_garden" and s.objects[oid]["node"] == "home_garden"
    assert s.bodies[oid]["indoor"] is False
    s.audit()


def test_carry_limit_uses_load_capacity_and_strength_hook(sim):
    s = sim
    oid = corpse_room(s)
    kg = B.body_mass(s, oid)
    assert B.carry_limit_kg(s) == pytest.approx((s.capacity() - s.load()) * B.BODY_CARRY_FACTOR)
    s.strength = 0.5                                       # HOOK: Profil-Kraft
    assert B.carry_limit_kg(s) < kg
    r = s.carry_body(oid, "nebenan")
    assert not r.ok and "zu schwer" in r.reason
    assert s.objects[oid]["node"] == s.pos                  # unveraendert
    s.strength = 1.4
    assert s.carry_body(oid, "nebenan").ok
    # volle Last verringert die Grenze
    s2 = Sim(SEED, get_world(SEED))
    for _ in range(6):
        give(s2, "fuel_canister")
    assert B.carry_limit_kg(s2) < B.carry_limit_kg(Sim(SEED, get_world(SEED)))


def test_carry_exhausts_and_blocked_door(sim):
    s = sim
    oid = corpse_room(s)
    s.sleep_need = s.thirst = 1.0
    assert s.carry_body(oid, "nebenan").ok
    assert s.sleep_need < 1.0 and s.thirst < 1.0
    s = Sim(SEED, get_world(SEED))
    oid = corpse_room(s)
    flur = next(iter(s.world.adj[s.pos]))
    s.obj_state[s.door_id(s.pos, flur)] = {"zustand": "verbarrikadiert"}
    assert not s.carry_body(oid, "garten").ok


def test_carry_infection_roll_uses_gloves(sim):
    s = sim
    oid = corpse_room(s)
    force_stage(s, oid, 6)
    give(s, "work_gloves")
    r = s.carry_body(oid, "nebenan")
    assert r.ok and r.info["protected"] and r.info["risk"] == pytest.approx(
        B.contact_risk(6, gloves=True))


# ================================================================ Begraben
def test_bury_needs_garden_and_shovel_and_costs_time(sim):
    s = sim
    oid = corpse_room(s)
    assert not s.bury_body(oid).ok                          # im Haus
    assert s.carry_body(oid, "garten").ok
    r = s.bury_body(oid)
    assert not r.ok and "Schaufel" in r.reason
    give(s, "shovel")
    s.sleep_need = s.thirst = s.hunger = 1.0
    t0 = s.t
    r = s.bury_body(oid)
    assert r.ok
    assert 120 <= s.t - t0 <= 240 and r.minutes == pytest.approx(s.t - t0, abs=0.5)
    assert oid not in s.objects and s.bodies[oid]["buried"]
    assert s.sleep_need < 0.95 and s.thirst < 0.95          # Erschoepfung
    assert s.count("shovel") == 1                           # Werkzeug bleibt
    s.audit()                                               # Bilanz gruen


def test_bury_duration_depends_on_strength(sim):
    s = sim
    s.strength = 1.5
    fast = B.bury_minutes(s)
    s.strength = 0.6
    slow = B.bury_minutes(s)
    assert fast == 120.0 and slow == 240.0 and 120 <= B.bury_minutes(Sim(SEED, get_world(SEED))) <= 240


def test_buried_body_no_longer_smells_or_decays(sim):
    s = sim
    oid = corpse_room(s)
    force_stage(s, oid, 6)
    here = s.pos
    assert B.room_smell(s, here) > 0
    s.carry_body(oid, "garten")
    give(s, "shovel")
    s.bury_body(oid)
    add = s.bodies[oid]["add"]
    s._advance(600, "rest")
    assert s.bodies[oid]["add"] == add
    assert B.room_smell(s, here) == 0.0 and B.room_smell(s, s.pos) == 0.0


# ================================================================ Aktionen
def test_new_canon_actions_load_and_validate(reg):
    for aid in ("carry_corpse", "bury_corpse", "ventilate"):
        d = reg.get(aid)
        assert d is not None and ACT.validate_definition(d) == [], aid
        assert d["herkunft"] == "canon"


def test_action_carry_then_bury(sim, reg):
    s = sim
    oid = corpse_room(s)
    give(s, "shovel")
    r = ACT.run_action(s, reg.get("carry_corpse"), {"leiche": oid, "ziel": "garten"})
    assert r.ok, r.reason
    r = ACT.run_action(s, reg.get("bury_corpse"), {"leiche": oid})
    assert r.ok, r.reason
    assert oid not in s.objects and any("begraben" in f for f in r.facts)


def test_action_ventilate_opens_window_and_reduces_smell(sim, reg):
    from proto.housesim.sources import has_window
    s = sim
    oid = None
    for oid_, o in sorted(s.objects.items()):
        s.pos = o["node"]
        if has_window(s):
            oid = oid_
            break
    if oid is None:
        pytest.skip("kein Leichenraum mit Fenster in diesem Seed")
    force_stage(s, oid, 6)
    before = B.room_smell(s, s.pos)
    r = ACT.run_action(s, reg.get("ventilate"), {})
    assert r.ok, r.reason
    assert s.obj_get(f"window:{s.pos}") == "offen"
    assert B.room_smell(s, s.pos) < before


# ================================================================ Erzaehlung / Chronik
def test_state_facts_only_once_per_stage_and_restrained(sim):
    s = sim
    oid = corpse_room(s)
    assert B.state_facts(s) == []                           # noch nicht entdeckt
    s.discover({s.pos})
    f = B.state_facts(s)
    assert len(f) == 1 and f[0] == "Der Körper ist steif und kalt."   # ohne Profil: neutral
    assert B.state_facts(s) == []
    force_stage(s, oid, 6)
    f = B.state_facts(s)
    assert any("Geruch" in x for x in f)
    for text in B.STAGE_FACT.values():                      # zurueckhaltend
        assert not any(w in text.lower() for w in ("blut", "made", "wurm", "eiter", "fleisch"))


def test_knowledge_line_for_chronicle(sim):
    assert B.knowledge_line(sim) == ""
    sim.discover({sim.objects["corpse:1"]["node"]})
    line = B.knowledge_line(sim)
    assert "Stufe 2" in line and "Leichenstarre" in line
    from proto.housesim import chronicle as CHR
    assert hasattr(CHR, "BODIES")


# ================================================================ Determinismus / Snapshot
def test_snapshot_restore_roundtrip_keeps_body_state(sim):
    s = sim
    corpse_room(s)
    B.ensure_state(s)
    snap = s.snapshot()
    s._advance(300, "rest")
    B.infect(s)
    s.restore(snap)
    assert s.bodies == snap["bodies"] and not s.__dict__.get("illness")
    s.audit()


def test_same_seed_same_decomposition():
    def run():
        x = Sim(SEED, get_world(SEED))
        for _ in range(30):
            keep_alive(x)
            x._advance(240, "rest")
        return copy.deepcopy(x.bodies)
    assert run() == run()


def test_mask_item_exists():
    assert "face_mask" in IT.ITEMS and IT.info("face_mask")["mass"] < 0.1
