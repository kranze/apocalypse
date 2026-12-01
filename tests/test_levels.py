"""Tests fuer Stockwerke, Keller, Treppenhaeuser und Aufzuege (#83).

Nur ERFUNDENE Daten: fiktiver Generator (Seeds) und der synthetische OSM-Ausschnitt aus tests/fixtures
(mit einem zusaetzlichen erfundenen Mehrfamilienhaus). Kein Netz, kein LLM.
"""
from __future__ import annotations

import base64
import copy
import json
import math
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from proto.housesim import climate as CLIM
from proto.housesim import catalog as CAT
from proto.housesim import server as S
from proto.housesim import sim as SIM
from proto.housesim.sim import DAY, Sim
from proto.housesim.world import build
from proto.worldgen import dumps, generate
from proto.worldgen import levels as LV
from proto.worldgen import nav
from proto.worldgen.grids import Grids
from proto.worldgen.osmworld.build import generate_osm_from_raw

FIX = Path(__file__).parent / "fixtures"
sys.path.insert(0, str(FIX))
import make_osm_fixture as F  # noqa: E402  (erfundener Ausschnitt)

SEEDS = (3, 5, 6)               # Seeds mit mehrstoeckigem Starthaus (Obergeschoss + Keller)
_C: dict = {}


def gen(seed):
    if seed not in _C:
        _C[seed] = generate(seed)
    return _C[seed]


def mfh_raw():
    """Fixture, aber das Haus am Ursprung durch ein erfundenes Mehrfamilienhaus (5 Geschosse) ersetzt."""
    raw = F.build()
    raw.pop("synthetic_origin")
    raw["elements"] = [e for e in raw["elements"]
                       if not (e.get("tags", {}).get("building") == "detached")]
    raw["elements"].append(F.way(9001, F.rect(0, 0, 30, 13, 0),
                                 {"building": "apartments", "building:levels": "5"}, True))
    return raw, F.LAT0, F.LON0


def mfh_world(start_level=None):
    key = ("mfh", start_level)
    if key not in _C:
        raw, lat, lon = mfh_raw()
        _C[key] = generate_osm_from_raw(raw, lat, lon, 200, 42, None, start_level)
    return _C[key]


def start_of(wd):
    return wd["buildings"][wd["start_building"]]


def lv_of(wd, bid, level):
    return next(e for e in wd["levels"] if e["building"] == bid and e["level"] == level)


def multi(wd):
    return [b for b in wd["buildings"] if b.get("level_range") and tuple(b["level_range"]) != (0, 0)]


# ------------------------------------------------------------------ Generator

def test_levels_are_deterministic():
    assert dumps(generate(3)) == dumps(gen(3))


def test_efh_with_ground_upper_and_cellar():
    found = 0
    for s in SEEDS:
        for b in gen(s)["buildings"]:
            if b["type"] == "house" and b.get("level_range") == [-1, 1]:
                found += 1
                names = {lv: [r["name"] for r in lv_of(gen(s), b["id"], lv)["rooms"]] for lv in (-1, 1)}
                assert "Kellerflur" in names[-1]
                assert "Schlafzimmer" in names[1] and "Bad" in names[1] and "Flur" in names[1]
                eg = {r["type"] for r in gen(s)["rooms"] if r["building"] == b["id"]}
                assert {"kueche", "wohnzimmer"} <= eg          # EG unveraendert (Wohnen/Kueche ...)
    assert found >= 3


def test_start_house_always_has_a_cellar():
    for s in (42, 7, 123, 3):
        sb = start_of(gen(s) if s in SEEDS else generate(s))
        assert sb["level_range"][0] == -1 and sb["shafts"]


def test_buildings_without_levels_stay_level_zero():
    wd = gen(3)
    plain = [b for b in wd["buildings"] if not b.get("level_range")]
    assert plain and any(b["type"] == "garage" for b in plain)
    have = {e["building"] for e in wd["levels"]}
    assert all(b["id"] not in have for b in plain)
    assert all(e["level"] != 0 for e in wd["levels"])
    assert all("shaft" not in o or o["building"] in have for o in wd["objects"])


def test_shaft_is_aligned_on_every_level_and_walkable():
    for s in SEEDS:
        wd = gen(s)
        for b in multi(wd):
            for sh in b["shafts"]:
                objs0 = [o for o in wd["objects"] if o.get("shaft") == sh["id"]
                         and o["building"] == b["id"]]
                assert len(objs0) == 1 and objs0[0]["blocks"] is False
                assert [objs0[0][k] for k in "xywh"] == sh["rect"]
                for lv in sh["levels"]:
                    if lv == 0:
                        continue
                    e = lv_of(wd, b["id"], lv)
                    o = [q for q in e["objects"] if q.get("shaft") == sh["id"]]
                    assert len(o) == 1 and [o[0][k] for k in "xywh"] == sh["rect"]


def test_room_and_object_ids_unique_across_levels():
    wd = gen(5)
    rids = [r["id"] for r in wd["rooms"]] + [r["id"] for e in wd["levels"] for r in e["rooms"]]
    oids = [o["id"] for o in wd["objects"]] + [o["id"] for e in wd["levels"] for o in e["objects"]]
    assert len(rids) == len(set(rids)) and len(oids) == len(set(oids))


def test_every_level_room_reachable_from_stairs():
    for s in SEEDS:
        wd = gen(s)
        g = Grids(wd)
        for b in multi(wd):
            st = next(x for x in b["shafts"] if x["kind"] == "stairs")
            for lv in st["levels"]:
                if lv == 0:
                    continue
                e = lv_of(wd, b["id"], lv)
                a0 = g.shaft_anchor(b.get("frame"), st, lv)
                assert a0 is not None
                for r in e["rooms"]:
                    ok = False
                    for (x, y, w, h) in r["rects"]:
                        for ay in range(y, y + h - 1):
                            for ax in range(x, x + w - 1):
                                if g.free(b.get("frame"), (ax, ay), lv) and \
                                        g.tiles(b.get("frame"), a0, (ax, ay), lv) is not None:
                                    ok = True
                                    break
                            if ok:
                                break
                        if ok:
                            break
                    assert ok, (s, b["id"], lv, r["name"])


def test_level_struct_marks_void_outside_footprint():
    wd = gen(3)
    b = next(x for x in multi(wd))
    e = lv_of(wd, b["id"], -1)
    names = wd["legend"]["struct"]
    struct = base64.b64decode(e["struct"])
    bw, bh = e["rect"][2], e["rect"][3]
    assert len(struct) == bw * bh and "void" in names
    assert names[struct[bw * 2 + 2]] in ("", "wall", "door", "void")
    assert names[struct[0]] in ("wall", "void")


# ------------------------------------------------------------------ Mehrfamilienhaus

def test_mfh_has_stairwell_elevator_and_flats():
    wd = mfh_world()
    sb = start_of(wd)
    assert sb["template"] == "mfh" and sb["level_range"] == [-1, 4]
    kinds = {s["kind"] for s in sb["shafts"]}
    assert kinds == {"stairs", "elevator"}
    for lv in range(1, 5):
        flats = [f for f in sb["flats"] if f["level"] == lv]
        assert len(flats) >= 2
        for f in flats:
            assert len(f["rooms"]) >= 3 and f["lockable"]
            e = lv_of(wd, sb["id"], lv)
            assert any(d[4] == "flat" and d[:4] == f["door"] for d in e["doors"])
    e1 = lv_of(wd, sb["id"], 1)
    assert "Treppenhaus" in [r["name"] for r in e1["rooms"]]
    assert any(r["name"] == "Treppenhaus" for r in wd["rooms"] if r["building"] == sb["id"])
    cel = [r["name"] for r in lv_of(wd, sb["id"], -1)["rooms"]]
    assert "Kellerabteil" in cel and "Heizungsraum" in cel


def test_mfh_player_starts_in_a_flat_on_a_seeded_level():
    wd = mfh_world()
    sb = start_of(wd)
    assert wd["player_start_level"] in range(1, 5)
    f = next(f for f in sb["flats"] if f["id"] == sb["start_flat"])
    assert f["level"] == wd["player_start_level"]
    e = lv_of(wd, sb["id"], f["level"])
    px, py = wd["player_start"]
    room = next(r for r in e["rooms"] if any(x <= px < x + w and y <= py < y + h
                                             for (x, y, w, h) in r["rects"]))
    assert room["id"] in f["rooms"] and room["type"] == "schlafzimmer"
    wd2 = mfh_world(2)                                   # Etage per lokaler Einstellung
    assert wd2["player_start_level"] == 2


def test_osm_building_levels_become_floors():
    raw = F.build()
    raw.pop("synthetic_origin")
    wd = generate_osm_from_raw(raw, F.LAT0, F.LON0, 200, 42)
    by = {}
    for b in wd["buildings"]:
        if b.get("levels") and b["type"] == "house":
            by.setdefault(b["levels"], []).append(b)
    assert by.get(2) and by.get(1)
    for b in by[2]:
        assert b["level_range"][1] == 1                    # building:levels=2 -> EG + 1 OG
    for b in by[1]:
        assert b.get("level_range", [0, 0])[1] == 0                    # building:levels=1 -> kein OG
    top = [b for b in wd["buildings"] if b.get("levels") == 4]
    assert top and top[0]["level_range"][1] == 3


# ------------------------------------------------------------------ Navigation

def test_vertical_route_through_stairs_and_elevator():
    wd = mfh_world()
    sb = start_of(wd)
    g = Grids(wd)
    fr = sb["frame"]
    st = next(s for s in sb["shafts"] if s["kind"] == "stairs")
    ev = next(s for s in sb["shafts"] if s["kind"] == "elevator")
    a = (4, g.shaft_anchor(fr, st, 4))
    b0 = (0, g.shaft_anchor(fr, st, 0))
    cost_p, steps_p = g.vertical_route(sb["id"], a, b0, power=True)
    cost_n, steps_n = g.vertical_route(sb["id"], a, b0, power=False)
    assert {s[2] for s in steps_p} >= {"s1"} and cost_p < cost_n    # mit Strom: Aufzug ist schneller
    assert {s[2] for s in steps_n if s[2]} == {"s0"}                   # ohne Strom nur die Treppe
    assert [s[0] for s in steps_n][0] == 4 and [s[0] for s in steps_n][-1] == 0
    assert g.shaft_anchor(fr, ev, 3) is not None


def test_level_nav_blocks_walls_and_furniture():
    wd = gen(3)
    b = next(x for x in multi(wd) if x["level_range"][1] >= 1)
    e = lv_of(wd, b["id"], 1)
    g = Grids(wd)
    bx, by, bw, bh = e["rect"]
    assert not g.free(b.get("frame"), (bx, by), 1)                      # Aussenwand
    assert not g.free(b.get("frame"), (bx - 5, by - 5), 1)               # ausserhalb des Gebaeudes
    blocked = next(o for o in e["objects"] if o["blocks"])
    assert not g.free(b.get("frame"), (blocked["x"], blocked["y"]), 1)


# ------------------------------------------------------------------ Sim-Kern

def sim_for(seed=3):
    return Sim(seed, SIM.get_world(seed))


def hops(w, a, b, **kw):
    """Knoten des kuerzesten Wegs ohne den Start (der Sim geht Hop fuer Hop)."""
    r = w.route(a, b, **kw)
    assert r is not None
    return r[2][1:]


def test_bedroom_upstairs_to_cellar_and_out():
    sim = sim_for(3)
    w = sim.world
    up = [n for n in w.home_rooms if w.nodes[n].level == 1 and w.nodes[n].rtype == "schlafzimmer"]
    assert up and w.level_range == (-1, 1)
    sim.pos = up[0]                                       # Schlafzimmer im Obergeschoss
    sim.locks["cellar"] = "open"                          # Kellerschluessel gefunden/aufgeschlossen
    t0 = sim.t
    for hop in hops(w, sim.pos, "cellar", locked_ok=True):
        assert sim.move(hop).ok
    assert sim.pos == "cellar" and w.nodes["cellar"].level == -1
    assert sim.t - t0 > 0
    seen = []
    for hop in hops(w, sim.pos, "outside"):
        assert sim.move(hop).ok
        seen.append(w.nodes[sim.pos].level)
    assert sim.pos == "outside" and 0 in seen
    path = [up[0]] + hops(w, up[0], "cellar")
    lv = [w.nodes[n].level for n in path]
    assert lv[0] == 1 and lv[-1] == -1 and 0 in lv        # OG -> EG -> Keller


def test_cellar_door_is_locked_until_opened():
    sim = sim_for(3)
    flur = next(n for n in sim.world.adj["cellar"])
    sim.pos = flur
    assert not sim.move("cellar").ok
    assert any(o["prim"] == "move" and o["args"] == ("cellar",) for o in sim.options()) is False


def test_stairs_cost_time_more_with_load_and_less_downhill():
    sim = sim_for(3)
    w = sim.world
    up_edge = next((a, b) for (a, b), e in w.edges.items() if e["vertical"] == "stairs"
                   and w.nodes[b].level > w.nodes[a].level and w.nodes[b].level >= 1)
    a, b = up_edge
    free_up = sim.edge_cost(a, b)
    free_down = sim.edge_cost(b, a)
    assert free_up[0] == pytest.approx(w.edges[(a, b)]["minutes"])
    assert free_down[0] == pytest.approx(free_up[0])                # ohne Last gleich schnell
    sim.load = lambda: sim.capacity()                              # voll beladen
    loaded_up, loaded_down = sim.edge_cost(a, b), sim.edge_cost(b, a)
    assert loaded_up[0] > free_up[0] * 1.5 and loaded_down[0] < loaded_up[0]
    assert loaded_up[1] > free_up[1] > 0                            # Anstrengung (Durst)
    th0 = sim.thirst
    t0 = sim.t
    sim.pos = a
    sim.move(b)
    assert sim.t - t0 == pytest.approx(loaded_up[0]) and sim.thirst < th0


def test_water_and_power_are_building_wide():
    sim = sim_for(3)
    w = sim.world
    up = next(n for n in w.home_rooms if w.nodes[n].level == 1 and w.nodes[n].tap)
    sim.pos = up
    assert sim.tap_ok()                                              # Wasser gilt auch im OG
    sim.t = (sim.water_off_day + 1) * DAY
    assert not sim.tap_ok() and not sim.power_ok()


def test_elevator_needs_power():
    wd = mfh_world(4)
    w = build(42, wd)
    sim = Sim(42, w)
    lifts = {k: e for k, e in w.edges.items() if e["vertical"] == "elevator"}
    assert lifts
    (a, b), e = sorted(lifts.items())[0]
    sim.pos = a
    assert sim.power_ok() and any(o["args"] == (b,) for o in sim.options())
    assert sim.move(b).ok and sim.pos == b
    sim.t = (sim.power_off_day + 1) * DAY                           # Stromausfall
    assert not sim.power_ok()
    sim.pos = a
    r = sim.move(b)
    assert not r.ok and "Aufzug" in r.reason and sim.pos == a
    assert not any(o["args"] == (b,) for o in sim.options())
    alt = w.route(a, b, power=False)                                  # ohne Strom: Treppe
    assert alt is not None and not any(w.edges[(x, y)]["vertical"] == "elevator"
                                       for x, y in zip(alt[2], alt[2][1:]))
    assert any(w.edges[(x, y)]["vertical"] == "stairs" for x, y in zip(alt[2], alt[2][1:]))
    assert any(w.edges[(x, y)]["vertical"] == "elevator"
               for x, y in zip(w.route(a, b)[2], w.route(a, b)[2][1:]))   # mit Strom: Aufzug


def test_flat_doors_are_lockable_and_neighbours_are_coarse():
    wd = mfh_world(4)
    w = build(42, wd)
    sb = start_of(wd)
    others = [f for f in sb["flats"] if f["id"] != sb["start_flat"]]
    for f in others[:5]:
        nid = f"flat{f['id']}"
        assert w.nodes[nid].kind == "coarse"
        e = [(a, w.edges[(a, nid)]) for a in w.adj[nid]]
        assert len(e) == 1 and e[0][1]["lock"] == f"flat_{f['id']}"
    sim = Sim(42, w)
    assert sim.locks[f"flat_{others[0]['id']}"] == "locked"
    assert sim.pos in w.home_rooms and w.nodes[sim.pos].level == wd["player_start_level"]
    assert w.nodes[sim.pos].flat == sb["start_flat"]


def test_discoveries_are_per_level():
    sim = sim_for(3)
    w = sim.world
    up = next(n for n in w.home_rooms if w.nodes[n].level == 1)
    sim.objects["corpse:7"] = {"klasse": "corpse", "node": up}
    sim.obj_state["corpse:7"] = {"zustand": "unberuehrt"}
    assert "corpse:7" not in [n[1] for n in sim.discover({sim.pos})]   # EG-Raum: nichts aus dem OG
    new = sim.discover({up})
    assert ("corpse", "corpse:7", up) in new


# ------------------------------------------------------------------ Klima / Keller

def test_cellar_is_cool_and_steady():
    sim = sim_for(3)
    ts = [0, 600, 5 * DAY, sim.power_off_day * DAY + 3 * DAY, 20 * DAY]
    cel = [CLIM.temp_at(sim, t, True, -1) for t in ts]
    assert all(10.0 <= c <= 14.0 for c in cel)
    assert max(cel) - min(cel) < 2.0                                 # traege, kein Tagesgang
    assert CLIM.temp_at(sim, 100, True, 1) == CLIM.temp_at(sim, 100, True, 0)   # OG = wie EG
    assert CLIM.temp_at(sim, 100, False, -1) == CLIM.outdoor_temp(sim, 100)     # draussen unberuehrt
    assert CLIM.temp_at(sim, 0, True, 0) == CLIM.INDOOR_HEATED_C


def test_food_keeps_longer_in_the_cellar():
    sim = sim_for(3)
    sim.world.nodes["cellar"].level == -1
    st = lambda: sim._stack("bread", 1, 1.0, 0.0, False)         # noqa: E731
    a, b = st(), st()
    sim.t = 2 * DAY
    sim._decay_stack(a, "cellar")
    sim._decay_stack(b, sim.world.home_rooms[0])
    assert a["q"] > b["q"] > 0


def test_corpse_in_cellar_decays_slower():
    sim = sim_for(3)
    from proto.housesim import bodies as BO
    sim.objects["corpse:9"] = {"klasse": "corpse", "node": "cellar"}
    sim.objects["corpse:8"] = {"klasse": "corpse", "node": sim.world.home_rooms[0]}
    sim.obj_state["corpse:9"] = sim.obj_state["corpse:8"] = {"zustand": "unberuehrt"}
    for oid in ("corpse:9", "corpse:8"):
        BO.init_corpse_state(sim, oid, died_at=-300.0)
    sim.t = 3 * DAY
    BO.tick_world(sim, 60.0)
    assert BO._bodies(sim)["corpse:9"]["level"] == -1
    assert BO._bodies(sim)["corpse:9"]["add"] < BO._bodies(sim)["corpse:8"]["add"]


def test_home_cellar_finds_are_in_the_cellar():
    for seed in SEEDS:
        w = SIM.get_world(seed)
        cel = [c for c in w.containers.values() if CAT.slot_of(c.tag, "home")
               and CAT.slot_of(c.tag, "home")[0] == "home_cellar"]
        assert cel and all(c.node == "cellar" for c in cel)
        assert w.nodes["cellar"].level == -1 and w.nodes["cellar"].rects
        assert sum(1 for c in w.containers.values() if c.node == "cellar") >= 4


# ------------------------------------------------------------------ Server-Vertrag

@pytest.fixture
def lclient(tmp_path):
    p = tmp_path / "mfh.json"
    p.write_text(dumps(mfh_world(4)), encoding="utf-8")
    SIM.set_world_file(p)
    try:
        c = TestClient(S.create_app(42, "stub", "template", tmp_path))
        r = c.post("/api/new", json={"answers": {"familienstand": "verheiratet", "kinder": 0,
                                                 "haustiere": "keine"}})
        assert r.status_code == 200, r.text
        yield c
    finally:
        SIM.set_world_file(None)


def test_state_carries_level_and_building(lclient):
    st = lclient.get("/api/state").json()
    assert st["player"]["level"] == 4 and st["player"]["frame"] is not None
    b = st["building"]
    assert b["level_range"] == [-1, 4] and len(b["levels"]) == 6
    assert {s["kind"] for s in b["shafts"]} == {"stairs", "elevator"} and b["elevator_power"] is True
    w = lclient.app.state.holder["session"].sim.world
    assert w.node_at_tile(*st["player"]["tile"], frame=st["player"]["frame"], level=4) == \
        st["player"]["node"]


def test_objects_have_levels_and_shaft_targets(lclient):
    objs = lclient.get("/api/objects").json()["objects"]
    by = {}
    for o in objs:
        by.setdefault(o["ref"]["kind"], []).append(o)
    assert {o["level"] for o in by["stairs"]} == {-1, 0, 1, 2, 3, 4}
    assert {o["level"] for o in by["elevator"]} >= {0, 1, 2, 3, 4}
    assert all(o["ref"]["id"].endswith(f"@{o['level']}") for o in by["elevator"])
    assert all(o["rect"] and o["frame"] is not None for o in by["elevator"])


def opts(c, kind, rid):
    r = c.post("/api/interact/options", json={"ref": {"kind": kind, "id": rid}})
    assert r.status_code == 200, r.text
    return {o["label"]: o for o in r.json()["options"]}


def test_elevator_menu_and_ride_with_power(lclient):
    o = opts(lclient, "elevator", "s1@4")
    assert len(o) == 4 and all(x["available"] for x in o.values())   # EG..3. OG (nicht Keller)
    down = next(x for lab, x in o.items() if "Erdgeschoss" in lab)
    r = lclient.post("/api/interact/do", json={"option_id": down["option_id"]}).json()
    assert r["ok"] and r["state"]["player"]["level"] == 0
    assert r["state"]["player"]["node_name"] == "Treppenhaus"
    assert r["state"]["time"]["minutes"] > 0


def test_elevator_greyed_out_without_power_and_stairs_work(lclient):
    sess = lclient.app.state.holder["session"]
    sess.sim.t = (sess.sim.power_off_day + 1) * DAY
    st = lclient.get("/api/state").json()
    assert st["status"]["power"] is False and st["building"]["elevator_power"] is False
    o = opts(lclient, "elevator", "s1@4")
    assert o and all(not x["available"] and "Strom" in x["reason"] for x in o.values())
    r = lclient.post("/api/interact/do", json={"option_id": next(iter(o.values()))["option_id"]})
    assert r.json()["ok"] is False and lclient.get("/api/state").json()["player"]["level"] == 4
    s = opts(lclient, "stairs", "s0@4")                                # Treppe geht immer
    up = next(x for lab, x in s.items() if "hinab" in lab)
    assert up["available"]
    r = lclient.post("/api/interact/do", json={"option_id": up["option_id"]}).json()
    assert r["ok"] and r["state"]["player"]["level"] == 3


def test_move_with_level_and_wrong_level(lclient):
    st = lclient.get("/api/state").json()
    f = st["player"]["frame"]
    w = lclient.app.state.holder["session"].sim.world
    x, y = st["player"]["tile"]
    r = lclient.post("/api/move", json={"tile": [x, y], "frame": f, "level": 4}).json()
    assert r["ok"] and r["state"]["player"]["level"] == 4
    r = lclient.post("/api/move", json={"tile": [0, 0], "frame": f, "level": 7}).json()
    assert r["ok"] is False and r["state"]["player"]["level"] == 4      # Ebene gibt es nicht
    n = w.node_at_tile(x, y, frame=f, level=3)                           # gleiche Kachel, andere Ebene
    if n:
        r = lclient.post("/api/move", json={"tile": [x, y], "frame": f, "level": 3}).json()
        assert r["state"]["player"]["level"] in (3, 4)


def test_corpses_and_pets_carry_level(lclient):
    sess = lclient.app.state.holder["session"]
    sess.sim.discovered["corpses"] = sorted(sess.sim.objects)
    rows = lclient.get("/api/state").json()["corpses"]
    assert rows and all("level" in c for c in rows)
    assert {c["level"] for c in rows} <= {4}                            # Familie lebt in der Wohnung
