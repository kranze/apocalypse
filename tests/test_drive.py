"""Fahren per Klick (#97): Gelaende- und Strassenrouten je Fahrzeugtyp, Verbrauch, Festfahren,
Schluessel/Kurzschliessen/Starthilfe, Tanken mit Bilanz, Spielstand mit bewegtem Fahrzeug.
Alles synthetisch (fiktiver Ursprung, kein Netz), deterministisch."""
import math
import random
import shutil
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from proto.housesim import drive as DR
from proto.housesim import driveterrain as DT
from proto.housesim import profile as PROF
from proto.housesim import savegame as SG
from proto.housesim import server as SRV
from proto.housesim import sim as simmod
from proto.housesim import travel as TR
from proto.housesim import world as hw
from proto.worldgen.hexworld import cells as hc
from proto.worldgen.hexworld.store import OverviewDB

from test_hexworld_travel import LAT0, LON0, SEED, synthetic

CELL = 6.0


# ------------------------------------------------------------------ Gelaende (rein, ohne Welt)
def field(cls=DT.GRASS, n=100):
    return DT.Terrain(0.0, 0.0, n, n, CELL, cls)


def band(t, x0, x1, cls, gap=None):
    """Senkrechtes Band ueber die ganze Hoehe; ``gap`` = (y0, y1) bleibt frei."""
    t.paint_rect(x0, 0.0, x1, t.ny * CELL, cls)
    if gap:
        t.paint_rect(x0, gap[0], x1, gap[1], DT.GRASS)


START, GOAL = (30.0, 300.0), (570.0, 300.0)


@pytest.mark.parametrize("vtype,cls,ok", [
    ("car", DT.FENCED, False), ("van", DT.FENCED, False), ("motorcycle", DT.FENCED, False),
    ("tractor", DT.FENCED, True), ("excavator", DT.FENCED, True), ("wheel_loader", DT.FENCED, True),
    ("car", DT.WOOD, False), ("tractor", DT.WOOD, False), ("excavator", DT.WOOD, False),
    ("car", DT.WATER, False), ("tractor", DT.WATER, False), ("excavator", DT.WATER, False),
    ("tractor", DT.BUILDING, False), ("excavator", DT.WALL, True), ("wheel_loader", DT.WALL, False),
    ("tractor", DT.WALL, False), ("car", DT.FARM, True), ("car", DT.SCRUB, False),
    ("tractor", DT.SCRUB, True), ("truck", DT.FARM, True),
])
def test_blockers_per_vehicle_type(vtype, cls, ok):
    t = field()
    band(t, 300.0, 330.0, cls)
    r = DT.route(t, vtype, START, GOAL, "offroad")
    assert (r.get("error") is None) == ok, r.get("error")
    if ok:
        assert r["dist_m"] >= 540.0 - 1.0 and r["minutes"] > 0


def test_blocked_band_with_gap_forces_detour_per_type():
    t = field()
    band(t, 300.0, 330.0, DT.WOOD, gap=(0.0, 60.0))
    direct = math.hypot(GOAL[0] - START[0], GOAL[1] - START[1])
    r = DT.route(t, "car", START, GOAL, "offroad")
    assert r.get("error") is None
    assert r["dist_m"] > direct * 1.25                      # Umweg durch die Luecke
    assert min(p[1] for p in r["points"]) < 90.0           # Route fuehrt durch den Spalt oben
    # Traktor kommt wegen Zaun (nicht Wald) gerade durch: kuerzer als der Pkw-Umweg
    t2 = field()
    band(t2, 300.0, 330.0, DT.FENCED, gap=(0.0, 60.0))
    rt = DT.route(t2, "tractor", START, GOAL, "offroad")
    rc = DT.route(t2, "car", START, GOAL, "offroad")
    assert rt["dist_m"] < rc["dist_m"]


def test_diagonal_cannot_cut_through_wall_corners():
    t = field()
    for i in range(0, 100):                       # diagonale Wand aus Einzelzellen
        t.set(i, 99 - i, DT.WALL)
        if i + 1 < 100:
            t.set(i + 1, 99 - i, DT.WALL)
    r = DT.route(t, "car", (30.0, 30.0), (570.0, 570.0), "offroad")
    assert r.get("error")


def road_field():
    t = field()
    t.paint_line([(6.0, 300.0), (594.0, 300.0)], DT.ROAD, kmh=50.0)
    return t


def test_mixed_uses_road_speed_offroad_does_not():
    t = road_field()
    mixed = DT.route(t, "car", (12.0, 303.0), (588.0, 303.0), "mixed")
    off = DT.route(t, "car", (12.0, 303.0), (588.0, 303.0), "offroad")
    assert mixed["minutes"] < off["minutes"] * 0.75
    share = sum(s[0] for s in mixed["segs"] if s[1] == DT.ROAD) / mixed["dist_m"]
    assert share > 0.9
    # Traktor ist abseits fest genug, auf der Strasse aber bei 30 km/h gedeckelt
    tm = DT.route(t, "tractor", (12.0, 303.0), (588.0, 303.0), "mixed")
    assert tm["minutes"] > mixed["minutes"]


def test_wreck_blocks_road_but_offroad_bypass_exists():
    t = road_field()
    t.paint_disc(300.0, 300.0, 6.0, DT.WRECK, only_over=(DT.ROAD,))
    r = DT.route(t, "car", (12.0, 303.0), (588.0, 303.0), "mixed")
    assert r.get("error") is None
    assert all(t.at(*p) != DT.WRECK for p in r["points"])
    assert r["minutes"] > DT.route(road_field(), "car", (12.0, 303.0), (588.0, 303.0), "mixed")["minutes"]
    assert any(s[1] == DT.GRASS for s in r["segs"])                  # weicht auf die Wiese aus
    walled = field()
    walled.paint_line([(6.0, 300.0), (594.0, 300.0)], DT.ROAD, kmh=50.0)
    band(walled, 300.0, 330.0, DT.WALL)
    assert DT.route(walled, "car", (12.0, 303.0), (588.0, 303.0), "mixed").get("error")


def test_weather_slows_soft_ground_and_hurts_low_grip_more():
    car, tr = DT.PROFILES["car"], DT.PROFILES["tractor"]
    for cls in (DT.GRASS, DT.FARM, DT.TRACK):
        dry = DT.weather_factor(car, cls, 0.0, 0.0)
        wet = DT.weather_factor(car, cls, 1.0, 15.0)
        assert dry == 1.0 and wet < dry
        assert DT.weather_factor(tr, cls, 1.0, 15.0) > wet
    assert DT.weather_factor(car, DT.WOOD, 1.0, 15.0) == 1.0
    assert DT.weather_factor(car, DT.ROAD, 0.0, 15.0) < 1.0
    t = field()
    dry = DT.route(t, "car", START, GOAL, "offroad", 0.0, 0.0)
    wet = DT.route(t, "car", START, GOAL, "offroad", 1.0, 15.0)
    assert wet["minutes"] > dry["minutes"] * 1.3
    assert wet["hazard"] > dry["hazard"] * 3


def test_hazard_depends_on_terrain_vehicle_and_weather():
    car, tr = DT.PROFILES["car"], DT.PROFILES["tractor"]
    h = lambda p, c, w=0.0, s=0.0: DT.hazard_per_km(p, c, w, s)  # noqa: E731
    assert h(car, DT.ROAD) == 0.0
    assert h(car, DT.FARM) > h(car, DT.GRASS) > h(car, DT.TRACK) > 0
    assert h(car, DT.GRASS, 1.0) > h(car, DT.GRASS) and h(car, DT.GRASS, 0.0, 10.0) > h(car, DT.GRASS)
    assert h(tr, DT.FARM) < h(car, DT.FARM) * 0.3
    assert h(car, DT.ROAD, 0.0, 15.0) > 0           # Schnee auf der Strasse


def test_consumption_grows_with_rough_ground():
    road = road_field()
    r_road = DT.route(road, "car", (12.0, 303.0), (588.0, 303.0), "mixed")
    r_grass = DT.route(field(DT.GRASS), "car", START, GOAL, "offroad")
    r_farm = DT.route(field(DT.FARM), "car", START, GOAL, "offroad")
    assert r_road["cons"] == pytest.approx(1.0, abs=0.05)
    assert r_road["cons"] < r_grass["cons"] < r_farm["cons"]
    assert r_grass["cons"] == pytest.approx(DT.CONS[DT.GRASS], abs=0.01)


def test_unreachable_goal_and_out_of_model_are_reported():
    t = field()
    t.paint_rect(500.0, 250.0, 590.0, 350.0, DT.WATER)           # Ziel mitten im See: naechste Zelle
    r = DT.route(t, "car", START, (540.0, 300.0), "offroad")
    assert r.get("error") is None and r["snapped"][1]
    assert DT.route(t, "car", START, (5000.0, 5000.0), "offroad").get("error")


def test_route_is_deterministic():
    t = field()
    band(t, 300.0, 330.0, DT.WOOD, gap=(0.0, 60.0))
    a = DT.route(t, "van", START, GOAL, "mixed", 0.4, 3.0, 0.5)
    b = DT.route(t, "van", START, GOAL, "mixed", 0.4, 3.0, 0.5)
    assert a == b


# ------------------------------------------------------------------ Welt (synthetisch, Zellen)
@pytest.fixture(scope="module")
def template(tmp_path_factory):
    d = tmp_path_factory.mktemp("drive_tpl")
    els = synthetic()
    db = OverviewDB.build(d / "ov.sqlite", els, LAT0, LON0, 2000)
    cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
    cw.ensure_ring(cw.start_cell(), 1)
    cw.store.close()
    db.close() if hasattr(db, "close") else None
    return d


def open_world(d):
    els = synthetic()
    db = OverviewDB(d / "ov.sqlite")
    cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
    cw.start_cell()
    simmod.set_cell_world(cw)
    return cw


@pytest.fixture()
def env(template, tmp_path):
    d = tmp_path / "w"
    shutil.copytree(template, d)
    cw = open_world(d)
    world = hw.build(SEED, cells=cw)
    sim = simmod.Sim(SEED, world=world)
    yield SimpleNamespace(cw=cw, world=world, sim=sim, dir=d, start=cw.start_cell())
    cw.store.close()
    simmod.set_cell_world(None)


def vehicles_of(env, types=("car",)):
    ex = env.cw.export(env.start)
    return [o for o in ex["objects"] if o.get("vehicle") and o["type"] in types]


def pick(env, types=("car",), locked=False, min_level=0.3):
    own = DR.own_vehicle(env.sim)
    for o in vehicles_of(env, types):
        v = o["vehicle"]
        if f"{env.start}:o{o['id']}" == own:
            continue
        lvl = v["fuel"] if v["fuel"] is not None else v["battery"]
        if v["locked"] == locked and (lvl or 0.0) >= min_level and not v["key_in"]:
            return f"{env.start}:o{o['id']}"
    raise AssertionError(f"kein passendes Fahrzeug {types} in der synthetischen Zelle")


def give(sim, item, qty=1):
    """Gegenstand fuer Tests an den Koerper legen (Bilanz: Quelle ``start``)."""
    sim.personal.append(sim._stack(item, qty))
    sim.ledger["source"][("start", item)] += qty


def set_level(sim, vid, lvl):
    """Fuellstand fuer Tests setzen und die Differenz sauber in die Kraftstoffbilanz buchen."""
    o = DR._ov(sim, vid)
    DR._book(sim, o["unit"], "test", vid, (lvl - (o["level"] or 0.0)) * o["cap"])
    o["level"] = lvl


def ready_car(env, locked=False, **kw):
    sim = env.sim
    vid = pick(env, locked=locked, **kw)
    o = DR._ov(sim, vid)
    o["flat"] = False
    o["wired"] = True
    assert DR.enter(sim, vid)["ok"]
    return vid


def dest_ll(sim, dlat, dlon):
    (la, lo), _c = TR.player_ll(sim)
    return {"lat": la + dlat, "lon": lo + dlon}


# ------------------------------------------------------------------ Schluessel, Schloss, Kurzschluss, Starthilfe
def test_locked_vehicle_needs_key_or_break_in(env):
    sim = env.sim
    vid = pick(env, locked=True, min_level=0.0)
    r = DR.enter(sim, vid)
    assert not r["ok"] and "verschlossen" in r["reason"]
    assert not DR.break_in(sim, vid)["ok"]                         # kein Werkzeug
    give(sim, "crowbar")
    for _ in range(20):
        if DR.break_in(sim, vid)["ok"]:
            break
    assert not DR._ov(sim, vid)["locked"]
    assert DR.enter(sim, vid)["ok"] and DR.D(sim)["in"] and DR.D(sim)["vehicle"] == vid


def test_own_car_opens_with_key_ring(env):
    sim = env.sim
    own = DR.own_vehicle(sim)
    if own is None:
        pytest.skip("kein Haushaltsauto in der Testwelt")
    assert DR.held_key(sim, own) == sim.has_key_for("car")
    assert not DR.held_key(sim, pick(env))                       # fremdes Auto: kein Schluessel am Bund


def test_hotwire_needs_tool_skill_and_is_deterministic(env):
    sim = env.sim
    vid = pick(env)
    DR._ov(sim, vid)["flat"] = False
    assert DR.enter(sim, vid)["ok"]
    ok, why = DR.ready(sim, vid)
    assert not ok and "Schlüssel" in why
    assert "Werkzeug" in DR.hotwire(sim, vid)["reason"]
    give(sim, "screwdriver")
    t0 = sim.t
    res = [DR.hotwire(sim, vid) for _ in range(30)]
    assert any(r["ok"] for r in res)
    n_fail = [r["ok"] for r in res].index(True)
    assert sim.t - t0 >= DR.HOTWIRE_MIN * (n_fail + 1) - 1e-6        # jeder Versuch kostet Zeit
    assert DR.ready(sim, vid) == (True, None)
    # gleiche Eingaben auf einer zweiten Sim -> gleiche Versuchsfolge
    sim2 = simmod.Sim(SEED, world=env.world)
    DR._ov(sim2, vid)["flat"] = False
    DR.enter(sim2, vid)
    give(sim2, "screwdriver")
    assert [DR.hotwire(sim2, vid)["ok"] for _ in range(len(res))][:n_fail + 1] == [r["ok"] for r in res][:n_fail + 1]
    # E-Auto: nicht kurzschliessbar
    assert DR.SPEC["car_electric"]["wire"] == 0.0


def test_key_item_in_building_container_appears_only_via_container_generation(env):
    sim = env.sim
    w = sim.world
    keyed = None
    for o in vehicles_of(env, ("car", "van", "motorcycle")):
        vid = f"{env.start}:o{o['id']}"
        cid = DR.assign_key_spot(sim, vid)
        if cid:
            keyed = (vid, cid)
            break
    if keyed is None:                                           # synthetische Haeuser ohne passende Behaelter
        pytest.skip("kein Fahrzeug mit Schluessel-Behaelter in der Testwelt")
    vid, cid = keyed
    assert cid in w.containers and cid not in sim.contents
    before = sim.ledger["source"][("vehicle_key", "car_key")]
    stacks = sim._generate(cid)
    assert any(s["item"] == "car_key" and s.get("vehicle") == vid for s in stacks)
    assert sim.ledger["source"][("vehicle_key", "car_key")] == before + 1
    assert DR.pending_stacks(sim, cid) == []                    # nur einmal
    sim.inv.append(next(s for s in stacks if s["item"] == "car_key"))
    assert DR.held_key(sim, vid)


def test_flat_battery_blocks_start_and_jump_start_fixes_it(env):
    sim = env.sim
    vid = pick(env)
    o = DR._ov(sim, vid)
    o["wired"], o["flat"] = True, True
    assert DR.enter(sim, vid)["ok"]
    ok, why = DR.ready(sim, vid)
    assert not ok and "Starthilfe" in why
    assert "Starthilfekabel" in DR.jump_start(sim, vid)["reason"]
    give(sim, DR.JUMP_LEADS)
    if DR._jump_donor(sim, vid, None) is None:
        assert "Ersatzbatterie" in DR.jump_start(sim, vid)["reason"]
        give(sim, DR.SPARE_BATTERY)
    t0 = sim.t
    r = DR.jump_start(sim, vid)
    assert r["ok"] and sim.t - t0 == pytest.approx(8.0)
    assert DR.ready(sim, vid) == (True, None)


def test_flat_chance_is_deterministic_and_grows_with_days(env):
    sim = env.sim
    vids = [f"{env.start}:o{o['id']}" for o in vehicles_of(env, ("car", "motorcycle"))]
    first = [DR._flat(sim, v) for v in vids]
    assert first == [DR._flat(sim, v) for v in vids]
    n0 = n1 = 0
    for k in range(400):
        p0 = min(0.9, DR.FLAT_BASE + DR.FLAT_PER_DAY * 0)
        p1 = min(0.9, DR.FLAT_BASE + DR.FLAT_PER_DAY * 20)
        u = random.Random(f"x|flat|{k}").random()
        n0 += u < p0
        n1 += u < p1
    assert n1 > n0 * 1.5


# ------------------------------------------------------------------ Planen und Fahren
def test_plan_modes_road_offroad_mixed(env):
    sim = env.sim
    vid = ready_car(env)
    dest = dest_ll(sim, 0.004, 0.004)
    p = DR.plan(sim, dest, at_m=None)
    assert p["available"] and set(p["modes"]) == {"road", "offroad", "mixed"} and p["ready"]
    for m in p["modes"].values():
        assert m["available"], m["reason"]
        assert m["minutes"] > 0 and m["distance_m"] > 100 and m["fuel"]["need"] > 0
        assert m["polyline"][0] != m["polyline"][-1] and "stuck_p" in m and m["noise"] in ("leise", "mittel", "laut")
    assert p["modes"]["mixed"]["minutes"] <= p["modes"]["offroad"]["minutes"] + 1e-6
    assert p["recommended"] in ("road", "offroad", "mixed")
    # ohne Fahrzeug kein Plan
    DR.leave(sim)
    assert not DR.plan(sim, dest)["available"]


def test_go_books_time_fuel_position_and_ledger(env):
    sim = env.sim
    vid = ready_car(env)
    dest = dest_ll(sim, 0.004, 0.004)
    lvl0 = DR.view(sim, vid)["amount"]
    t0 = sim.t
    hunger0 = sim.hunger
    r = DR.go(sim, dest, "road")
    assert r["ok"] and r["arrived"] and not r["stuck"]
    assert sim.t - t0 == pytest.approx(r["minutes"], abs=0.06) and r["minutes"] > 1
    assert sim.hunger < hunger0
    v = DR.view(sim, vid)
    assert v["moved"] and v["amount"] < lvl0 and r["fuel_left"] == v["amount"]
    assert lvl0 - v["amount"] == pytest.approx(r["energy_used"], abs=0.01)
    assert not DR.D(sim)["in"] and DR.D(sim)["vehicle"] == vid          # ausgestiegen, bleibt "dein" Fahrzeug
    here = TR.player_cell(sim)
    assert v["cell"] == here or env.cw.is_materialized(v["cell"])
    # Behaelter wanderte mit (Beute/Ladung bleibt am Fahrzeug)
    c = sim.world.containers[vid]
    assert sim.world.nodes[c.node].cell == v["cell"]
    assert sim.world.cont_geo[vid]["rect"] == [v["x"], v["y"], v["w"], v["h"]]
    sim.audit()
    led = DR.D(sim)["fuel"]
    assert sum(led["sink"].values()) == pytest.approx(r["energy_used"], abs=0.01)


def test_go_is_deterministic_across_equal_sims(env):
    out = []
    for _ in range(2):
        sim = simmod.Sim(SEED, world=env.world)
        vid = ready_car(SimpleNamespace(**{**env.__dict__, "sim": sim}))
        r = DR.go(sim, dest_ll(sim, 0.004, 0.004), "mixed")
        out.append((r["minutes"], r["distance_m"], r["energy_used"], r["vehicle"]["x"], r["vehicle"]["y"],
                    r["vehicle"]["angle"], r["stuck"]))
    assert out[0] == out[1]


def test_go_refuses_without_key_fuel_or_vehicle_and_books_nothing(env):
    sim = env.sim
    vid = pick(env)
    DR._ov(sim, vid)["flat"] = False
    dest = dest_ll(sim, 0.004, 0.004)
    assert DR.go(sim, dest, "road")["reason"] == "Du sitzt in keinem Fahrzeug"
    DR.enter(sim, vid)
    t0 = sim.t
    r = DR.go(sim, dest, "road")
    assert not r["ok"] and "Schlüssel" in r["reason"] and sim.t == t0
    DR._ov(sim, vid)["wired"] = True
    set_level(sim, vid, 0.0)
    r = DR.go(sim, dest, "road")
    assert not r["ok"] and "leer" in r["reason"] and sim.t == t0
    set_level(sim, vid, 0.0004)                          # fast leer: Plan scheitert an der Reichweite
    p = DR.plan(sim, dest)
    assert not p["modes"]["road"]["available"] and "reicht nicht" in p["modes"]["road"]["reason"]
    assert p["modes"]["road"]["fuel"]["range_km"] < 1.0
    r = DR.go(sim, dest, "road")
    assert not r["ok"] and sim.t == t0
    assert not DR.D(sim)["v"][vid]["moved"]


def test_load_raises_consumption(env, monkeypatch):
    sim = env.sim
    vid = ready_car(env)
    dest = dest_ll(sim, 0.004, 0.004)
    net = TR.get_net(env.cw)
    d = TR.resolve_destination(env.cw, dest)
    empty = DR._plan_mode(sim, env.cw, net, vid, d, "road")["fuel"]["per_100km"]
    monkeypatch.setattr(DR, "cargo_frac", lambda s, v: 1.0)
    full = DR._plan_mode(sim, env.cw, net, vid, d, "road")["fuel"]["per_100km"]
    assert full == pytest.approx(empty * (1 + DR.CARGO_FUEL), rel=0.02)


def test_tractor_and_car_have_different_offroad_cost_in_plan(env):
    assert DT.PROFILES["tractor"].fact[DT.FARM] > DT.PROFILES["car"].fact[DT.FARM] * 3
    assert DR.SPEC["truck"]["rate"] > DR.SPEC["car"]["rate"] > DR.SPEC["motorcycle"]["rate"]


# ------------------------------------------------------------------ Festfahren
def test_stuck_fraction_is_deterministic_and_matches_hazard(env):
    sim = env.sim
    vid = pick(env)
    mp = {"_hazard": 0.7, "_segs": [(1000.0, DT.GRASS, 3.0)]}
    assert DR.stuck_fraction(sim, vid, {"_hazard": 0.0, "_segs": mp["_segs"]}) is None
    runs = []
    for n in range(600):
        DR.D(sim)["n"] = n
        a = DR.stuck_fraction(sim, vid, mp)
        assert a == DR.stuck_fraction(sim, vid, mp)
        runs.append(a)
    rate = sum(1 for a in runs if a is not None) / len(runs)
    assert rate == pytest.approx(1 - math.exp(-0.7), abs=0.07)
    assert all(0.0 < a <= 1.0 for a in runs if a is not None)
    DR.D(sim)["n"] = 5
    lo = DR.stuck_fraction(sim, vid, {"_hazard": 40.0, "_segs": mp["_segs"]})
    hi = DR.stuck_fraction(sim, vid, {"_hazard": 80.0, "_segs": mp["_segs"]})
    assert hi < lo                                                    # mehr Gefahr: frueher haengen


def test_getting_stuck_leaves_player_in_vehicle_and_unstick_works(env, monkeypatch):
    sim = env.sim
    vid = ready_car(env)
    monkeypatch.setitem(DT.HAZARD, DT.GRASS, 80.0)
    monkeypatch.setitem(DT.HAZARD, DT.ROAD, 0.0)
    dest = dest_ll(sim, 0.004, 0.004)
    p = DR.plan(sim, dest)
    assert p["modes"]["offroad"]["stuck_p"] > 0.9
    assert any("steckenzubleiben" in w for w in p["modes"]["offroad"]["warnings"])
    r = DR.go(sim, dest, "offroad")
    assert r["ok"] and r["stuck"] and not r["arrived"]
    assert DR.D(sim)["in"] and DR.view(sim, vid)["stuck"] and r["distance_m"] < p["modes"]["offroad"]["distance_m"]
    assert "festgefahren" in DR.go(sim, dest, "road")["reason"] or "steckt fest" in DR.go(sim, dest, "road")["reason"]
    sim.audit()
    # freischaufeln: nach spaetestens drei Versuchen gelingt es sicher
    t0 = sim.t
    for _ in range(3):
        u = DR.unstick(sim)
        if u["ok"]:
            break
    assert u["ok"] and sim.t > t0 and not DR.view(sim, vid)["stuck"]
    assert not DR.unstick(sim)["ok"]


def test_shovel_speeds_up_unsticking(env):
    sim = env.sim
    vid = ready_car(env)
    DR._ov(sim, vid)["stuck"] = 1
    t0 = sim.t
    DR.unstick(sim)
    plain = sim.t - t0
    DR._ov(sim, vid)["stuck"] = 1
    give(sim, "shovel")
    t1 = sim.t
    DR.unstick(sim)
    assert sim.t - t1 < plain


def test_rain_and_snow_raise_stuck_probability(env, monkeypatch):
    sim = env.sim
    vid = ready_car(env)
    net = TR.get_net(env.cw)
    d = TR.resolve_destination(env.cw, dest_ll(sim, 0.004, 0.004))
    monkeypatch.setattr(DR, "_weather", lambda s: (0.0, 0.0))
    dry = DR._plan_mode(sim, env.cw, net, vid, d, "offroad")
    monkeypatch.setattr(DR, "_weather", lambda s: (1.0, 15.0))
    bad = DR._plan_mode(sim, env.cw, net, vid, d, "offroad")
    assert bad["stuck_p"] > dry["stuck_p"] and bad["minutes"] > dry["minutes"]


# ------------------------------------------------------------------ Tanken und Bilanz
def test_refuel_from_canister_books_ledger(env):
    sim = env.sim
    vid = pick(env, min_level=0.0)
    o = DR._ov(sim, vid)
    set_level(sim, vid, 0.1)
    assert not DR.refuel(sim, vid)["ok"]                              # kein Kanister
    st = sim._stack("fuel_canister", 1)
    sim.inv.append(st)
    sim.ledger["source"][("start", "fuel_canister")] += 1
    t0 = sim.t
    r = DR.refuel(sim, vid, "canister")
    assert r["ok"] and r["added_l"] == pytest.approx(TR.CANISTER_L)
    assert sim.t - t0 == pytest.approx(TR.POUR_MIN_PER_CANISTER)
    assert o["level"] == pytest.approx((0.1 * o["cap"] + TR.CANISTER_L) / o["cap"])
    assert st["state"]["fill_level"] == pytest.approx(0.0)
    sim.audit()
    assert DR.D(sim)["fuel"]["source"][f"l|canister|fuel_canister"] == pytest.approx(TR.CANISTER_L)
    assert not DR.refuel(sim, vid, "canister")["ok"]                  # leerer Kanister
    set_level(sim, vid, 1.0)
    assert "voll" in DR.refuel(sim, vid)["reason"]


def test_refuel_at_pump_needs_power_stock_and_proximity(env):
    sim = env.sim
    vid = pick(env, min_level=0.0)
    o = DR._ov(sim, vid)
    set_level(sim, vid, 0.2)
    assert "Zapfsäule" in DR.refuel(sim, vid, "pump")["reason"]          # keine Saeule in der Naehe
    # eine Zapfsaeule direkt neben das Fahrzeug stellen (Export-Objekt, nur im Test)
    ex = env.cw.export(env.start)
    b = DR._base(sim, vid)
    ex["objects"].append({"id": 9999, "type": "fuel_pump", "x": b["x"], "y": b["y"] + b["h"] + 4, "w": 3,
                          "h": 3, "blocks": True, "building": -1, "room": -1, "loot_tag": None, "contents": None})
    assert DR.pumps_near(sim, vid)
    sim.power_ok = lambda: False
    assert "Strom" in DR.refuel(sim, vid, "pump")["reason"]
    sim.power_ok = lambda: True
    r = DR.refuel(sim, vid, "pump")
    assert r["ok"] and r["added_l"] == pytest.approx(0.8 * o["cap"]) and o["level"] == pytest.approx(1.0)
    pid = DR.pumps_near(sim, vid)[0][0]
    assert DR.D(sim)["pump"][pid] == pytest.approx(DR._pump_left(sim, pid))
    left = DR._pump_left(sim, pid)
    assert DR.PUMP_L[0] - 50 <= left + r["added_l"] <= DR.PUMP_L[1]
    assert DR.D(sim)["fuel"]["source"][f"l|pump|{pid}"] == pytest.approx(r["added_l"])
    sim.audit()
    ex["objects"].pop()


def test_fuel_ledger_audit_detects_creation_from_nothing(env):
    from proto.housesim.sim import LedgerError
    sim = env.sim
    vid = pick(env)
    DR._ov(sim, vid)
    sim.audit()
    DR._ov(sim, vid)["level"] = min(1.0, DR._ov(sim, vid)["level"] + 0.3)    # Sprit herbeigezaubert
    with pytest.raises(LedgerError):
        sim.audit()


def test_overlay_moves_vehicle_between_cells_and_shows_state(env):
    sim = env.sim
    vid = ready_car(env)
    r = DR.go(sim, dest_ll(sim, 0.004, 0.004), "road")
    assert r["ok"]
    v = DR.view(sim, vid)
    src = env.start
    assert v["cell"] != src
    a = DR.overlay_export(sim, src, env.cw.export(src))
    assert all(o.get("vid") != vid for o in a["objects"])
    assert any(o["id"] == int(vid.rpartition(":o")[2]) and o.get("vid") == vid for o in env.cw.export(src)["objects"]) is False
    b = DR.overlay_export(sim, v["cell"], env.cw.export(v["cell"]))
    moved = [o for o in b["objects"] if o.get("vid") == vid]
    assert len(moved) == 1 and moved[0]["moved"] and moved[0]["x"] == v["x"] and moved[0]["angle"] == v["angle"]
    assert moved[0]["vehicle"]["fuel"] == pytest.approx(v["level"], abs=1e-3)
    assert moved[0]["id"] != int(vid.rpartition(":o")[2])               # kein ID-Konflikt in der Zielzelle
    # Original-Export unveraendert
    assert any(o["id"] == int(vid.rpartition(":o")[2]) for o in env.cw.export(src)["objects"])


# ------------------------------------------------------------------ Spielstand, API
def test_save_load_keeps_driven_vehicle(env, tmp_path):
    d = env.dir
    s1 = SRV.Session(SEED, PROF.random_profile(SEED), "stub", "template", tmp_path / "log")
    store = SG.store_for(s1.sim.world)
    sim = s1.sim
    vid = pick(env)
    o = DR._ov(sim, vid)
    o["flat"], o["wired"] = False, True
    assert DR.enter(sim, vid)["ok"]
    r = DR.go(sim, dest_ll(sim, 0.004, 0.004), "road")
    assert r["ok"] and r["arrived"]
    v1 = DR.view(sim, vid)
    c1 = (sim.world.containers[vid].node, list(sim.world.cont_geo[vid]["rect"]), sim.world.loose[vid])
    sim.audit()
    SG.save(s1, store)
    h1 = SG.state_hash(s1)
    env.cw.store.close()
    simmod.set_cell_world(None)
    cw2 = open_world(d)
    store2 = SG.store_for(hw.build(SEED, cells=cw2))
    app = SRV.create_app(SEED, "stub", "template", tmp_path / "log2", store2)
    s2 = app.state.holder["session"]
    assert s2 is not None and SG.state_hash(s2) == h1
    v2 = DR.view(s2.sim, vid)
    assert v2 == v1 and v2["moved"]
    w2 = s2.sim.world
    assert (w2.containers[vid].node, list(w2.cont_geo[vid]["rect"]), w2.loose[vid]) == c1
    s2.sim.audit()
    cl = TestClient(app)
    cell = v2["cell"]
    objs = cl.get(f"/api/cell/{cell}").json()["objects"]
    assert any(o.get("vid") == vid for o in objs)
    src_objs = cl.get(f"/api/cell/{env.start}").json()["objects"]
    assert all(o.get("vid") != vid or o["id"] != int(vid.rpartition(':o')[2]) for o in src_objs)
    assert cl.get("/api/drive").json()["moved"][vid]["cell"] == cell
    cw2.store.close()


def test_api_enter_plan_go_leave(env, tmp_path):
    s = SRV.Session(SEED, PROF.random_profile(SEED), "stub", "template", tmp_path / "log")
    app = SRV.create_app(SEED, "stub", "template", tmp_path / "log3", None)
    app.state.holder["session"] = s
    cl = TestClient(app)
    sim = s.sim
    vid = pick(env)
    o = DR._ov(sim, vid)
    o["flat"], o["wired"] = False, True
    # Figur neben das Fahrzeug stellen (Darstellungszustand der Sitzung)
    b = DR._base(sim, vid)
    s.cell, s.tile, s.frame, s.level = env.start, (b["x"] - 2, b["y"] + b["h"] // 2), None, 0
    st = cl.get("/api/drive").json()
    assert st["available"] and not st["in_vehicle"]
    r = cl.post("/api/drive/enter", json={"vehicle": vid}).json()
    assert r["ok"] and r["drive"]["in_vehicle"] and r["state"]["drive"]["in_vehicle"]
    assert cl.post("/api/move", json={"tile": [10, 10]}).status_code == 409         # im Fahrzeug nicht laufen
    plan = cl.post("/api/drive/plan", json={"lat": 12.004, "lon": 34.004}).json()
    assert plan["available"] and set(plan["modes"]) == {"road", "offroad", "mixed"}
    assert cl.post("/api/drive/go", json={"lat": 12.004, "lon": 34.004, "mode": "flying"}).status_code == 400
    go = cl.post("/api/drive/go", json={"lat": 12.004, "lon": 34.004, "mode": "road"}).json()
    assert go["ok"] and go["arrived"] and go["result"]["polyline"] and go["state"]["drive"]["in_vehicle"] is False
    assert go["state"]["player"]["cell"] == go["result"]["arrival"]["cell"]
    assert cl.post("/api/drive/leave", json={}).json()["ok"] is False                 # schon draussen
    assert cl.post("/api/drive/refuel", json={"source": "canister"}).json()["ok"] is False
    assert cl.post("/api/drive/enter", json={"vehicle": "x"}).status_code == 404


def test_single_area_mode_has_no_driving():
    sim = simmod.Sim(SEED)
    assert DR.plan(sim, {"lat": 1.0, "lon": 1.0})["available"] is False
    with pytest.raises(DR.DriveError):
        DR.enter(sim, "a:o1")
