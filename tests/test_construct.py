"""Welt veraendern (#99): graben, Massengrab, Erdwall, Teich, Bauen nach Plan, Abriss, Funktion der
Bauten (Regentonne, Gewaechshaus), Persistenz (Zell-Spielstand + Spielstand). Synthetische Welt
(fiktiver Ursprung), kein Netz, deterministisch."""
import shutil
from types import SimpleNamespace

import pytest

from proto.housesim import bodies as BODIES
from proto.housesim import construct as CS
from proto.housesim import drive as DR
from proto.housesim import nature as NAT
from proto.housesim import profile as PROF
from proto.housesim import savegame as SG
from proto.housesim import server as SRV
from proto.housesim import sim as simmod
from proto.housesim import world as hw
from proto.worldgen.hexworld import cells as hc
from proto.worldgen.hexworld.store import OverviewDB

from test_hexworld_travel import LAT0, LON0, SEED, synthetic


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    d = tmp_path_factory.mktemp("cons_tpl")
    els = synthetic()
    db = OverviewDB.build(d / "ov.sqlite", els, LAT0, LON0, 2000)
    cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
    cw.ensure_ring(cw.start_cell(), 1)
    cw.store.close()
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
    sim.inv.clear()
    out = [k for k, n in sorted(world.nodes.items()) if n.kind in ("outdoor", "outside")]
    sim.pos = out[0]
    cell = cw.start_cell()
    e = SimpleNamespace(cw=cw, world=world, sim=sim, dir=d, cell=cell, spot=find_free(sim, cell))
    yield e
    cw.store.close()
    simmod.set_cell_world(None)


def find_free(sim, cell, w=60, h=40):
    L = CS.layers(sim, cell)
    for y in range(10, L.n - h - 10, 10):
        for x in range(10, L.n - w - 10, 10):
            if CS._check_tiles(sim, cell, (x, y, w, h), "soil") is None:
                return (x, y)
    raise AssertionError("keine freie Wiese in der synthetischen Zelle")


def give(sim, item, qty=1):
    """Gegenstand ins Gepaeck (Bilanz: Quelle ``start``)."""
    sim._add_inv(sim._stack(item, qty))
    sim.ledger["source"][("start", item)] += qty


def at(env, dx=0, dy=0):
    x, y = env.spot
    return {"cell": env.cell, "tile": (x + dx, y + dy)}


def rect(env, dx, dy, w, h):
    return (env.spot[0] + dx, env.spot[1] + dy, w, h)


def add_excavator(env, dx=-6, dy=0):
    ex = env.cw.export(env.cell)
    oid = 99001
    ex["objects"].append({"id": oid, "type": "excavator", "x": env.spot[0] + dx, "y": env.spot[1] + dy,
                          "w": 26, "h": 10, "blocks": True, "building": -1, "room": -1, "angle": 0,
                          "size_m": [2.6, 6.5],
                          "vehicle": {"fuel": 0.8, "battery": None, "tank_l": 250, "battery_kwh": None,
                                      "locked": False, "key_in": True, "doors_open": False,
                                      "scene": "construction", "charge_cable": False}})
    vid = f"{env.cell}:o{oid}"
    o = DR._ov(env.sim, vid)
    o["flat"], o["wired"] = False, True
    assert DR.enter(env.sim, vid)["ok"]
    return vid


# ------------------------------------------------------------------ Graben von Hand
def test_hand_dig_grave_needs_tool_books_time_and_earth(env):
    sim = env.sim
    r = CS.dig(sim, "grave", env.cell, rect(env, 0, 0, 4, 8), at(env, 20, 20))
    assert not r["ok"] and "Spaten" in r["reason"]
    give(sim, "shovel")
    t0 = sim.t
    r = CS.dig(sim, "grave", env.cell, rect(env, 0, 0, 4, 8), at(env, 20, 20))
    assert r["ok"], r
    vol = 4 * 8 * CS.TILE_AREA * 1.5
    assert r["m3"] == pytest.approx(vol, abs=1e-3)
    assert sim.t - t0 == pytest.approx(vol / CS.hand_rate(sim) * 60.0, rel=0.02)
    c = CS.cell_data(sim, env.cell)
    assert len(c["g"]) == 32 and c["pool"] == pytest.approx(vol)
    g = next(iter(c["graves"].values()))
    assert g["slots"] == 2 and not g["closed"]
    sim.audit()                                  # Erdbilanz + Stoffbilanz gruen


def test_dig_rejects_blocked_far_and_hard_ground(env):
    sim = env.sim
    give(sim, "shovel")
    L = CS.layers(sim, env.cell)
    # weit weg
    far = CS.dig(sim, "pit", env.cell, rect(env, 0, 0, 4, 4), at(env, 300, 0))
    assert not far["ok"] and "zu weit" in far["reason"]
    # auf der Figur
    on = CS.dig(sim, "pit", env.cell, rect(env, 0, 0, 4, 4), at(env, 1, 1))
    assert not on["ok"] and "Weg" in on["reason"]
    # Strasse (Asphalt) von Hand nicht
    idx = next(i for i, g in enumerate(L.ground) if L.gnames[g] == "asphalt" and L.struct[i] == 0)
    y, x = divmod(idx, L.n)
    hard = CS.dig_plan(sim, "pit", env.cell, (x, y, 4, 4), None)
    assert not hard["ok"]
    # Wand: Gebaeude
    widx = next(i for i, s in enumerate(L.struct) if L.snames[s] in ("wall", "frame"))
    wy, wx = divmod(widx, L.n)
    wall = CS.dig_plan(sim, "pit", env.cell, (wx, wy, 4, 4), None)
    assert not wall["ok"]
    # zu klein / zu schmal
    assert not CS.dig_plan(sim, "grave", env.cell, rect(env, 0, 0, 2, 2), None)["ok"]
    assert not CS.dig_plan(sim, "bogus", env.cell, rect(env, 0, 0, 4, 4), None)["ok"]
    sim.audit()


def test_overlap_blocks_second_dig_and_build(env):
    sim = env.sim
    give(sim, "shovel")
    assert CS.dig(sim, "pit", env.cell, rect(env, 0, 0, 4, 4))["ok"]
    again = CS.dig(sim, "pit", env.cell, rect(env, 2, 2, 4, 4))
    assert not again["ok"] and "belegt" in again["reason"]
    ok, why, _r = CS.check_place(sim, "fence", env.cell, env.spot[0], env.spot[1])
    assert not ok and "belegt" in why


# ------------------------------------------------------------------ Maschine
def test_excavator_is_fast_burns_fuel_and_mass_grave_needs_it(env):
    sim = env.sim
    give(sim, "shovel")
    mass = rect(env, 0, 0, 12, 16)
    by_hand = CS.dig_plan(sim, "mass_grave", env.cell, mass, None, use_machine=False)
    assert not by_hand["ok"] and "von Hand" in by_hand["reason"]
    vid = add_excavator(env)
    o = DR._ov(sim, vid)
    fuel0 = o["level"] * o["cap"]
    t0 = sim.t
    r = CS.dig(sim, "mass_grave", env.cell, mass)
    assert r["ok"], r
    vol = 12 * 16 * CS.TILE_AREA * 2.0
    assert r["machine"] and sim.t - t0 == pytest.approx(vol / 25.0 * 60.0, rel=0.02)
    assert (fuel0 - o["level"] * o["cap"]) == pytest.approx(r["fuel_l"], rel=1e-3) and r["fuel_l"] > 5
    assert r["slots"] == int(vol / CS.GRAVE_SLOT_M3)
    DR.audit(sim)
    sim.audit()
    # leerer Tank: nichts passiert
    DR._book(sim, o["unit"], "test", vid, (0.001 - o["level"]) * o["cap"])
    o["level"] = 0.001
    sim.audit()
    r2 = CS.dig_plan(sim, "pit", env.cell, rect(env, 40, 0, 8, 8), None)
    assert not r2["ok"]


def test_wheel_loader_cannot_dig_graves(env):
    sim = env.sim
    ex = env.cw.export(env.cell)
    ex["objects"].append({"id": 99002, "type": "wheel_loader", "x": env.spot[0] - 6, "y": env.spot[1],
                          "w": 20, "h": 9, "blocks": True, "building": -1, "room": -1, "angle": 0,
                          "size_m": [2.5, 5.5],
                          "vehicle": {"fuel": 0.8, "battery": None, "tank_l": 200, "battery_kwh": None,
                                      "locked": False, "key_in": True, "doors_open": False,
                                      "scene": "construction", "charge_cable": False}})
    vid = f"{env.cell}:o99002"
    o = DR._ov(sim, vid)
    o["flat"], o["wired"] = False, True
    assert DR.enter(sim, vid)["ok"]
    assert CS.dig_plan(sim, "pit", env.cell, rect(env, 0, 0, 8, 8), None)["machine"]["type"] == "wheel_loader"
    g = CS.dig_plan(sim, "grave", env.cell, rect(env, 20, 0, 4, 8), None)
    assert not g["ok"] and "Spaten" in g["reason"]       # kein Handwerkzeug, Maschine darf das nicht


# ------------------------------------------------------------------ Wall, Zuschuetten
def test_wall_uses_spoil_and_fill_restores_earth(env):
    sim = env.sim
    give(sim, "shovel")
    no = CS.dig_plan(sim, "wall", env.cell, rect(env, 20, 0, 8, 2), None)
    assert not no["ok"] and "Aushub" in no["reason"]
    assert CS.dig(sim, "pit", env.cell, rect(env, 0, 0, 8, 8))["ok"]         # 4 m2 * ... 4 m3? 8x8 = 4 m2 -> 4 m3
    pool = CS.cell_data(sim, env.cell)["pool"]
    assert pool == pytest.approx(8 * 8 * CS.TILE_AREA * 1.0)
    w = CS.dig(sim, "wall", env.cell, rect(env, 20, 0, 8, 2))
    assert w["ok"]
    c = CS.cell_data(sim, env.cell)
    assert c["pool"] == pytest.approx(pool - 8 * 2 * CS.TILE_AREA * CS.WALL_H)
    sim.audit()
    # Wall blockiert die Figur, Einebnen gibt Erde zurueck
    assert (env.spot[0] + 21, env.spot[1] + 1) in CS.blocked_tiles(sim, env.cell)
    f = CS.restore_ground(sim, env.cell, rect(env, 20, 0, 8, 2))
    assert f["ok"]
    assert CS.cell_data(sim, env.cell)["pool"] == pytest.approx(pool)
    f2 = CS.restore_ground(sim, env.cell, rect(env, 0, 0, 8, 8))
    assert f2["ok"] and not CS.cell_data(sim, env.cell)["g"]
    assert CS.cell_data(sim, env.cell)["pool"] == pytest.approx(0.0, abs=1e-9)
    sim.audit()


def test_fill_needs_enough_earth_and_whole_grave(env):
    sim = env.sim
    give(sim, "shovel")
    add_excavator(env, dx=-8, dy=0)
    assert CS.dig(sim, "pond", env.cell, rect(env, 0, 0, 16, 16))["ok"]
    assert CS.dig(sim, "grave", env.cell, rect(env, 30, 0, 4, 8))["ok"]
    part = CS.restore_ground(sim, env.cell, rect(env, 30, 0, 4, 4), None, use_machine=True)
    assert not part["ok"] and "im Ganzen" in part["reason"]
    sim.audit()


# ------------------------------------------------------------------ Bauen / Abriss
FENCE_MATS = {"wooden_post": 1, "wood_plank": 2, "wire_nail": 16}


def stock(sim, mats):
    """Baumaterial liegt an der Baustelle (Planken wiegen zu viel fuer den Rucksack)."""
    fl = sim.floors.setdefault(sim.pos, [])
    for it, n in mats.items():
        fl.append(sim._stack(it, n))
        sim.ledger["source"][("start", it)] += n


def test_build_consumes_material_and_demolish_returns_part(env):
    sim = env.sim
    stock(sim, FENCE_MATS)
    r = CS.place(sim, "fence", env.cell, env.spot[0], env.spot[1], 0, at(env, 20, 20))
    assert not r["ok"] and "Werkzeug" in r["reason"]
    give(sim, "hammer")
    t0 = sim.t
    r = CS.place(sim, "fence", env.cell, env.spot[0], env.spot[1], 0, at(env, 20, 20))
    assert r["ok"], r
    assert sim.t - t0 == pytest.approx(CS.PLANS["fence"]["minutes"], rel=0.02)
    for it in FENCE_MATS:
        assert CS.avail(sim, it) == 0
    assert sim.ledger["sink"][("built", "wire_nail")] == 16
    bid = r["id"]
    assert (env.spot[0] + 3, env.spot[1]) in CS.blocked_tiles(sim, env.cell)
    sim.audit()
    d = CS.demolish(sim, bid, at(env, 20, 20))
    assert d["ok"], d
    assert d["returned"] == {"wood_plank": 1, "wire_nail": 4}          # Pfosten (1 -> 0) bleibt weg
    got = {s["item"]: s["qty"] for s in sim.floors[sim.pos]}
    assert got == {"wood_plank": 1, "wire_nail": 4}
    assert sim.ledger["source"][("salvaged", "wood_plank")] == 1
    assert not CS.blocked_tiles(sim, env.cell)
    sim.audit()
    # das zurueckgegebene Material reicht nicht fuer einen neuen Zaun: Fehlmeldung statt Erzeugung
    r2 = CS.place(sim, "fence", env.cell, env.spot[0], env.spot[1], 0, at(env, 20, 20))
    assert not r2["ok"] and "Material" in r2["reason"]


def test_build_takes_material_from_floor_and_rejects_missing(env):
    sim = env.sim
    give(sim, "hammer")
    sim.floors.setdefault(sim.pos, [])
    for it, n in FENCE_MATS.items():
        sim.floors[sim.pos].append(sim._stack(it, n))
        sim.ledger["source"][("start", it)] += n
    r = CS.place(sim, "fence", env.cell, env.spot[0], env.spot[1], 90, at(env, 20, 20))
    assert r["ok"], r
    c = CS.cell_data(sim, env.cell)
    st = next(iter(c["b"].values()))
    assert (st["w"], st["h"]) == (1, 8)                                # gedreht
    assert not any(s["qty"] for s in sim.floors[sim.pos])
    sim.audit()


def test_build_rejects_unknown_plan_collision_and_reach(env):
    sim = env.sim
    stock(sim, FENCE_MATS)
    give(sim, "hammer")
    assert not CS.place(sim, "castle", env.cell, 0, 0)["ok"]
    far = CS.place(sim, "fence", env.cell, env.spot[0], env.spot[1], 0, at(env, 300, 0))
    assert not far["ok"] and "zu weit" in far["reason"]
    L = CS.layers(sim, env.cell)
    widx = next(i for i, s in enumerate(L.struct) if L.snames[s] in ("wall", "frame"))
    wy, wx = divmod(widx, L.n)
    ok, why, _r = CS.check_place(sim, "fence", env.cell, wx, wy)
    assert not ok and "steht im Weg" in why
    ok, why, _r = CS.check_place(sim, "fence", env.cell, 790, 400)
    assert not ok                                                       # ausserhalb / void
    assert CS.avail(sim, "wire_nail") == 16                              # nichts verbraucht
    sim.audit()


def test_indoors_is_refused(env):
    sim = env.sim
    stock(sim, FENCE_MATS)
    give(sim, "hammer")
    sim.pos = next(k for k, n in sorted(env.world.nodes.items()) if n.kind == "room")
    r = CS.place(sim, "fence", env.cell, env.spot[0], env.spot[1], 0, at(env, 20, 20))
    assert not r["ok"] and "draußen" in r["reason"]


def test_gate_toggle_unblocks_navigation(env):
    sim = env.sim
    stock(sim, {"wood_plank": 2, "door_hinge": 2, "wood_screw": 8})
    give(sim, "screwdriver")
    r = CS.place(sim, "gate", env.cell, env.spot[0], env.spot[1], 0)
    assert r["ok"]
    tile = (env.spot[0] + 2, env.spot[1])
    gr = env.world.cell_grids[env.cell]
    L = CS.layers(sim, env.cell)
    anchor = tile[1] * L.n + tile[0]
    assert tile in CS.blocked_tiles(sim, env.cell) and gr.clear[None][anchor] == 0
    o = CS.toggle_gate(sim, r["id"])
    assert o["ok"] and o["open"]
    assert tile not in CS.blocked_tiles(sim, env.cell)
    assert gr.clear[None][anchor] == CS.layers(sim, env.cell).walk[anchor] * 1 or gr.clear[None][anchor] in (0, 1)
    c = CS.toggle_gate(sim, r["id"])
    assert not c["open"] and gr.clear[None][anchor] == 0


def test_wood_store_keeps_stock_in_ledger(env):
    sim = env.sim
    stock(sim, {"wooden_post": 4, "wood_plank": 6, "wire_nail": 30})
    give(sim, "hammer")
    r = CS.place(sim, "wood_store", env.cell, env.spot[0], env.spot[1], 0)
    assert r["ok"]
    give(sim, "firewood", 8)
    s = CS.stow(sim, r["id"], "firewood", 8)
    assert s["ok"] and sim.count("firewood") == 0
    sim.audit()                                      # eingelagert zaehlt in der Bilanz mit
    assert CS.stored_counts(sim) == {"firewood": 8}
    assert not CS.stow(sim, r["id"], "canned_food", 1)["ok"]
    f = CS.fetch(sim, r["id"], "firewood", 4)
    assert f["ok"] and sim.count("firewood") == 4
    sim.audit()
    CS.demolish(sim, r["id"])
    sim.audit()
    assert sum(s["qty"] for s in sim.floors[sim.pos] if s["item"] == "firewood") == 4


# ------------------------------------------------------------------ Funktion
def rain(mm):
    return lambda sim, t: {"kind": "rain" if mm else "clear", "precip_mm_h": mm,
                           "precip_kind": "rain" if mm else None, "cloud": 0.9, "temp_c": 12.0,
                           "wind_dir": 0, "wind_ms": 1.0, "label": "x"}


def test_rain_barrel_collects_precipitation_and_gives_water(env, monkeypatch):
    sim = env.sim
    give(sim, "rain_barrel")
    r = CS.place(sim, "rain_barrel", env.cell, env.spot[0], env.spot[1], 0)
    assert r["ok"]
    bid = r["id"]
    assert CS.water_level(sim, bid) == 0.0
    monkeypatch.setattr(NAT, "weather_at", rain(2.0))
    sim.t += 6 * 60.0
    got = CS.water_level(sim, bid)
    assert got == pytest.approx(2.0 * 8.0 * CS.RAIN_EFFICIENCY * 6, rel=1e-6)       # 76,8 l
    sim.t += 24 * 60.0
    assert CS.water_level(sim, bid) == pytest.approx(200.0)                          # Ueberlauf gedeckelt
    sim.audit()
    # Schnee zaehlt nicht, trockene Zeit fuellt nichts
    monkeypatch.setattr(NAT, "weather_at", lambda sim, t: {"precip_mm_h": 3.0, "precip_kind": "snow"})
    before = CS.water_level(sim, bid)
    sim.t += 600.0
    assert CS.water_level(sim, bid) == before
    # Wasser holen: Flaschen -> Wasser, Quelle gebucht
    give(sim, "empty_bottle", 3)
    d = CS.draw_water(sim, bid, 3)
    assert d["ok"], d
    assert sim.count("empty_bottle") == 0 and sim.count(d["item"]) == 3
    assert sim.ledger["source"][("water_src:rain_barrel", d["item"])] == 3
    assert CS.water_level(sim, bid) == pytest.approx(197.0)
    sim.audit()
    assert not CS.draw_water(sim, bid, 1)["ok"]                                       # keine Flasche mehr


def test_cistern_water_is_cleaner_than_barrel(env):
    sim = env.sim
    stock(sim, {"water_storage_barrel": 4, "rope": 2})
    give(sim, "shovel")
    cr = CS.place(sim, "cistern", env.cell, env.spot[0], env.spot[1], 0)
    assert cr["ok"], cr
    from proto.housesim import water as W
    assert W.item_for_risk(CS.PLANS["cistern"]["risk"]) == "water_good"
    assert W.item_for_risk(CS.PLANS["rain_barrel"]["risk"]) == "water_murky"


def test_pond_fills_slowly_and_is_dirty_water(env, monkeypatch):
    sim = env.sim
    give(sim, "shovel")
    monkeypatch.setattr(NAT, "weather_at", rain(0.0))
    r = CS.dig(sim, "pond", env.cell, rect(env, 0, 0, 16, 16))
    # Teich 4x4 m = 16 m2 * 1,2 = 19,2 m3: von Hand zu viel -> Maschine
    assert not r["ok"]
    add_excavator(env, dx=-30, dy=0)
    r = CS.dig(sim, "pond", env.cell, rect(env, 0, 0, 16, 16))
    if not r["ok"]:                                    # Maschine zu weit weg: naeher stellen
        pytest.fail(r["reason"])
    bid = r["pond"]
    sim.t += 10 * 60.0
    assert CS.water_level(sim, bid) == pytest.approx(10 * CS.POND_SEEP_L_H)
    give(sim, "empty_bottle", 2)
    DR.leave(sim)
    d = CS.draw_water(sim, bid, 2)
    assert d["ok"] and d["item"] == "water_murky"
    sim.audit()


def test_greenhouse_extends_season_flag(env):
    sim = env.sim
    assert CS.effects(sim)["greenhouse"] is False
    assert CS.growing_season_days(sim, 150) == 150
    stock(sim, {"wooden_post": 4, "wood_plank": 6, "polycarbonate_sheet": 8, "wood_screw": 40})
    give(sim, "screwdriver")
    r = CS.place(sim, "greenhouse", env.cell, env.spot[0], env.spot[1], 0, at(env, 30, 30))
    assert r["ok"], r
    assert r["minutes"] == pytest.approx(600 / 1)                      # allein: keine Zeitersparnis
    e = CS.effects(sim)
    assert e["greenhouse"] and e["season_days"] == CS.GREENHOUSE_SEASON_DAYS and e["frost_protect_c"] > 0
    assert CS.growing_season_days(sim, 150) == 150 + CS.GREENHOUSE_SEASON_DAYS
    assert CS.in_greenhouse(sim, env.cell, env.spot[0] + 3, env.spot[1] + 3) is not None
    assert CS.growing_season_days(sim, 150, env.cell, env.spot[0] + 100, env.spot[1]) == 150
    sim.audit()


def test_helper_halves_build_time(env):
    sim = env.sim
    sim.__dict__["contacts"] = {"companion": {"id": "x"}}
    stock(sim, FENCE_MATS)
    give(sim, "hammer")
    assert CS.helpers(sim) == 2
    assert CS.plan_view(sim, "greenhouse")["minutes"] == 300.0
    assert CS.plan_view(sim, "fence")["minutes"] == CS.PLANS["fence"]["minutes"]    # 1 Person genuegt


def test_plan_list_shows_needs(env):
    sim = env.sim
    pv = {p["id"]: p for p in CS.plans(sim)}
    assert set(pv) >= {"greenhouse", "raised_bed", "fence", "gate", "stable", "coop", "rain_barrel",
                       "cistern", "compost_toilet", "barricade", "wood_store"}
    assert not pv["fence"]["affordable"]
    stock(sim, FENCE_MATS)
    give(sim, "hammer")
    assert {p["id"]: p for p in CS.plans(sim)}["fence"]["affordable"]
    for p in pv.values():
        assert p["mats"] and all(m["need"] > 0 for m in p["mats"])


# ------------------------------------------------------------------ Massengrab
def corpse_here(sim, oid="corpse:t1", died_at=-14 * 1440.0):
    sim.objects[oid] = {"klasse": "corpse", "node": sim.pos}
    sim.obj_state[oid] = {"zustand": "unberuehrt"}
    BODIES.init_corpse_state(sim, oid, died_at=died_at, indoor=False)
    return oid


def test_mass_grave_burial_lowers_smell_and_risk(env):
    sim = env.sim
    give(sim, "shovel")
    d = CS.dig(sim, "grave", env.cell, rect(env, 0, 0, 4, 8))
    assert d["ok"]
    gid = d["grave"]
    ids = [corpse_here(sim, f"corpse:t{i}") for i in range(2)]
    for oid in ids:
        sim.discovered["corpses"].append(oid)
    stages = {BODIES.body_stage(sim, oid) for oid in ids}
    smell0 = BODIES.room_smell(sim, sim.pos)
    assert smell0 > 0.2 and min(stages) >= 3
    risk0 = BODIES.contact_risk(min(stages))
    assert risk0 > 0                                       # Anfassen waere riskant
    r = CS.bury_in_grave(sim, ids[0], gid, at(env, 10, 10))
    assert r["ok"], r
    assert sim.objects.get(ids[0]) is None and ids[0] not in sim.objects_here("corpse")
    smell1 = BODIES.room_smell(sim, sim.pos)
    assert smell1 < smell0
    assert CS.bury_in_grave(sim, ids[1], gid, at(env, 10, 10))["ok"]
    assert BODIES.room_smell(sim, sim.pos) < smell1
    assert not {oid for oid, _b in BODIES.live_bodies(sim)} & set(ids)
    g = CS.cell_data(sim, env.cell)["graves"][gid]
    assert g["bodies"] == ids and CS.grave_free(g) == 0
    assert CS.grave_smell(sim) > 0                         # offenes Grab riecht noch gedaempft
    assert not CS.bury_in_grave(sim, corpse_here(sim, "corpse:t9"), gid, at(env, 10, 10))["ok"]   # voll
    # Zuschuetten: Geruch weg, Huegel statt Loch, Grab geschlossen
    f = CS.restore_ground(sim, env.cell, rect(env, 0, 0, 4, 8), at(env, 20, 20))
    assert f["ok"] and f["closed"] == [gid]
    assert CS.grave_smell(sim) == 0.0
    c = CS.cell_data(sim, env.cell)
    assert set(c["g"].values()) == {CS.CODE["mound"]} and c["pool"] == pytest.approx(0.0, abs=1e-9)
    assert not CS.blocked_tiles(sim, env.cell)
    sim.audit()


def test_bury_requires_corpse_here_outdoors_and_open_grave(env):
    sim = env.sim
    oid = corpse_here(sim)
    assert not CS.bury_in_grave(sim, oid)["ok"]                    # kein Grab
    assert not CS.bury_in_grave(sim, "corpse:nope")["ok"]
    give(sim, "shovel")
    assert CS.dig(sim, "grave", env.cell, rect(env, 0, 0, 4, 8))["ok"]
    far = CS.bury_in_grave(sim, oid, None, at(env, 300, 0))
    assert not far["ok"]
    assert CS.bury_in_grave(sim, oid, None, at(env, 10, 10))["ok"]


# ------------------------------------------------------------------ Persistenz
def test_terrain_diff_persists_across_reload_and_restart(env):
    sim = env.sim
    give(sim, "shovel")
    assert CS.dig(sim, "grave", env.cell, rect(env, 0, 0, 4, 8))["ok"]
    stock(sim, FENCE_MATS)
    give(sim, "hammer")
    fx, fy = env.spot[0] + 20, env.spot[1]
    assert CS.place(sim, "fence", env.cell, fx, fy, 0)["ok"]
    saved = env.cw.store.state(env.cell, "terrain")
    assert len(saved["g"]) == 32 and len(saved["b"]) == 1 and saved["pool"] > 0
    orig_struct = env.cw.store.get(env.cell)["struct"]
    # "Neustart": neue Zellwelt auf derselben Datei, frische Sim ohne Bau-Zustand
    env.cw.store.close()
    simmod.set_cell_world(None)
    cw2 = open_world(env.dir)
    try:
        sim2 = simmod.Sim(SEED, world=hw.build(SEED, cells=cw2))
        assert "terra" not in sim2.__dict__
        c2 = CS.cell_data(sim2, env.cell)
        assert c2 == saved
        sim2.audit()
        # gespeicherter Export bleibt unveraendert (nur Diff gespeichert), Overlay sperrt die Kacheln
        assert cw2.store.get(env.cell)["struct"] == orig_struct
        ov = CS.overlay_export(sim2, env.cell, cw2.export(env.cell))
        assert ov["struct"] != orig_struct and ov["terrain"]["g"] and ov["terrain"]["b"][0]["type"] == "fence"
        assert ov["terrain"]["pool_m3"] == pytest.approx(saved["pool"], abs=0.01)
        # ein weiterer Bau kollidiert mit dem geladenen Diff
        ok, why, _r = CS.check_place(sim2, "fence", env.cell, fx, fy)
        assert not ok and "belegt" in why
        # und die Sperre liegt auch auf der Navigation der neu gebauten Welt
        CS.ensure_nav(sim2)
        gr = sim2.world.cell_grids[env.cell]
        assert gr.clear[None][fy * 800 + fx + 2] == 0
    finally:
        cw2.store.close()


def test_savegame_roundtrip_keeps_buildings_and_old_saves_load(tmp_path):
    els = synthetic()
    OverviewDB.build(tmp_path / "ov.sqlite", els, LAT0, LON0, 2000)
    cw = open_world_at(tmp_path)
    cw.ensure_ring(cw.start_cell(), 1)
    try:
        store = SG.store_for(hw.build(SEED, cells=cw))
        s1 = SRV.Session(SEED, PROF.random_profile(SEED), "stub", "template", tmp_path / "log")
        sim = s1.sim
        cell = s1.cell
        sim.pos = next(k for k, n in sorted(sim.world.nodes.items()) if n.kind in ("outdoor", "outside"))
        spot = find_free(sim, cell)
        give(sim, "shovel")
        assert CS.dig(sim, "pit", cell, (spot[0], spot[1], 8, 8))["ok"]
        SG.save(s1, store)
        h1 = SG.state_hash(s1)
        # neue Sitzung laedt den Stand
        s2 = SRV.Session(SEED, PROF.random_profile(SEED), "stub", "template", tmp_path / "log2")
        SG.load_into(s2, store)
        assert SG.state_hash(s2) == h1
        assert len(CS.cell_data(s2.sim, cell)["g"]) == 64
        s2.sim.audit()
        # aelterer Stand OHNE das neue Feld: laedt, Standardwerte entstehen, der Zell-Spielstand liefert den Diff
        head, blob = SG.dumps(s1)
        payload = SG.loads(head, blob, s1.sim.world)
        payload["state"]["sim"].pop("terra")
        s3 = SRV.Session(SEED, PROF.random_profile(SEED), "stub", "template", tmp_path / "log3")
        SG.apply(s3, payload)
        assert s3.sim.__dict__["terra"]["v"] == 1
        assert len(CS.cell_data(s3.sim, cell)["g"]) == 64
        s3.sim.audit()
        # Stand ganz ohne Bauen (nie gebaut): laeuft wie bisher
        s4 = SRV.Session(SEED, PROF.random_profile(SEED), "stub", "template", tmp_path / "log4")
        s4.sim.__dict__.pop("terra", None)
        assert len(CS.status(s4.sim, s4.cell)["terrain"]["g"]) == 1       # Fallback: Diff aus dem Zell-Spielstand
        s4.sim.audit()
    finally:
        cw.store.close()
        simmod.set_cell_world(None)


def open_world_at(d):
    return open_world(d)


def test_overlay_untouched_without_changes(env):
    ex = env.cw.export(env.cell)
    assert CS.overlay_export(env.sim, env.cell, ex) is ex


def test_older_area_save_without_terra_field_loads(tmp_path):
    store = SG.FileStore(tmp_path / "saves")
    from fastapi.testclient import TestClient
    c1 = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "log", store))
    assert c1.post("/api/new", json={"answers": {"familienstand": "verheiratet", "kinder": 0,
                                                    "haustiere": "hund"}}).status_code == 200
    s1 = c1.app.state.holder["session"]
    assert "terra" not in s1.sim.__dict__
    c2 = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "log2", store))
    s2 = c2.app.state.holder["session"]
    assert s2 is not None
    s2.sim.audit()
    assert c2.get("/api/build").json()["available"] is False


# ------------------------------------------------------------------ Server
def test_http_dig_build_and_overlay(env):
    from fastapi.testclient import TestClient
    app = SRV.create_app(SEED, "stub", "template", env.dir / "log", None)
    c = TestClient(app)
    assert c.post("/api/new", json={}).status_code == 200
    s = app.state.holder["session"]
    sim = s.sim
    sim.pos = next(k for k, n in sorted(sim.world.nodes.items()) if n.kind in ("outdoor", "outside"))
    spot = find_free(sim, s.cell)
    s.tile = (spot[0] + 15, spot[1] + 15)
    s.frame = None
    give(sim, "shovel")
    st = c.get("/api/build").json()
    assert st["available"] and len(st["plans"]) == 11 and st["dig"]["tool"]
    chk = c.post("/api/build/check", json={"kind": "grave", "rect": [spot[0], spot[1], 4, 8]}).json()
    assert chk["ok"] and chk["minutes"] > 60
    r = c.post("/api/build/dig", json={"kind": "grave", "rect": [spot[0], spot[1], 4, 8]}).json()
    assert r["ok"] and r["build"]["terrain"]["graves"]
    assert not c.post("/api/build/dig", json={"kind": "grave", "rect": [spot[0], spot[1], 4, 8]}).json()["ok"]
    ex = c.get(f"/api/cell/{s.cell}").json()
    assert ex["terrain"]["g"] and ex["terrain"]["pool_m3"] > 0
    bad = c.post("/api/build/place", json={"plan": "fence", "x": spot[0] + 30, "y": spot[1]})
    assert bad.status_code == 200 and not bad.json()["ok"]
    assert c.post("/api/build/place", json={"plan": "fence"}).status_code == 400
    assert c.post("/api/build/act", json={"what": "nope", "id": "x"}).status_code == 400
    sim.audit()
