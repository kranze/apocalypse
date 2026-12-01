"""Tests fuer die OSM-Weltquelle (#81) mit einem ERFUNDENEN Ausschnitt (tests/fixtures).

Keine echten Daten, kein Netz. Prueft Export, Startgebaeude, Frames/Portale, Routing ueber mehrere
Frames, parametrische Innenraeume, Typ-Zuordnung, Sim-Aufbau und dass der Generator unveraendert ist.
"""
from __future__ import annotations

import base64
import copy
import json
import math
import random
from pathlib import Path

import pytest

from proto.housesim.world import build
from proto.worldgen import dumps, frames as FR, generate, nav
from proto.worldgen.generator import T
from proto.worldgen.grids import Grids
from proto.worldgen.osmworld import classify, fetch, geo, layouts
from proto.worldgen.osmworld.build import OsmWorldError, generate_osm_from_raw

FIX = Path(__file__).parent / "fixtures" / "synthetic_osm.json"
_C = {}


def raw_fix():
    d = json.loads(FIX.read_text(encoding="utf-8"))
    o = d.pop("synthetic_origin")
    return d, o["lat"], o["lon"]


def world():
    if "w" not in _C:
        raw, lat, lon = raw_fix()
        _C["w"] = generate_osm_from_raw(raw, lat, lon, 200, 42)
    return _C["w"]


def dec(s):
    return bytearray(base64.b64decode(s))


# ------------------------------------------------------------------ Export

def test_deterministic():
    raw, lat, lon = raw_fix()
    a = dumps(generate_osm_from_raw(copy.deepcopy(raw), lat, lon, 200, 42))
    assert a == dumps(world())


def test_export_format_like_generator():
    wd, ref = world(), generate(42)
    assert set(ref) - {"network"} <= set(wd) | {"network"}
    assert wd["width"] == wd["height"] == 800 and wd["tile_m"] == 0.25
    assert wd["legend"]["struct"][-1] == "frame" and wd["legend"]["ground"] == ref["legend"]["ground"] + ["roof"]
    n = 800
    assert len(dec(wd["ground"])) == n * n and len(dec(wd["struct"])) == n * n
    for lst in ("buildings", "rooms", "objects"):
        assert [e["id"] for e in wd[lst]] == list(range(len(wd[lst])))
    assert [f["id"] for f in wd["frames"]] == list(range(len(wd["frames"])))
    assert len(wd["frames"]) >= 10                         # viele Frames gleichzeitig
    nb = len(wd["buildings"])
    for r in wd["rooms"]:
        assert 0 <= r["building"] < nb and r["frame"] is not None
        f = wd["frames"][r["frame"]]
        for (x, y, w, h) in r["rects"]:
            assert 0 <= x and x + w <= f["width"] and 0 <= y and y + h <= f["height"]
    for o in wd["objects"]:
        if o.get("frame") is not None:
            f = wd["frames"][o["frame"]]
            assert o["x"] + o["w"] <= f["width"] and o["y"] + o["h"] <= f["height"]


def test_levels_passed_through():
    lv = sorted(b["levels"] for b in world()["buildings"] if b.get("levels"))
    assert 2 in lv and 4 in lv and 1 in lv


# ------------------------------------------------------------------ Startgebaeude

def test_start_building_contains_geocoded_point():
    wd = world()
    sb = wd["buildings"][wd["start_building"]]
    fr = wd["frames"][sb["frame"]]
    assert sb["start"] and sb["type"] == "house" and wd["player_start_frame"] == fr["id"]
    # Mittelpunkt der Welt = Schwerpunkt des Startgebaeudes
    cx, cy = FR.to_world(fr, sb["rect"][2] / 2, sb["rect"][3] / 2)
    assert abs(cx - 400) < 6 and abs(cy - 400) < 6
    rooms = {r["id"]: r for r in wd["rooms"] if r["building"] == sb["id"]}
    ps = wd["player_start"]
    inside = [r for r in rooms.values()
              if any(x <= ps[0] and ps[0] + 1 < x + w and y <= ps[1] and ps[1] + 1 < y + h
                     for (x, y, w, h) in r["rects"])]
    assert inside and inside[0]["type"] == "schlafzimmer"
    assert {"bad", "kueche", "wohnzimmer", "flur"} <= {r["type"] for r in rooms.values()}
    assert sum(1 for b in wd["buildings"] if b["start"]) == 1


# ------------------------------------------------------------------ Portale / Routing

def test_portals_valid_and_reachable():
    wd = world()
    grids = Grids(wd)
    n = 800
    anchors = []
    for f in wd["frames"]:
        assert f["portals"], f"Frame {f['id']} ohne Portal"
        for p in f["portals"]:
            assert grids.free(f["id"], tuple(p["local"]))
            assert grids.free(None, tuple(p["world"]))
            assert math.hypot(*(a - b for a, b in zip(
                FR.to_world(f, p["local"][0] + 1, p["local"][1] + 1),
                (p["world"][0] + 1, p["world"][1] + 1)))) <= 40   # WIDE_HOP (#84)
            anchors.append(tuple(p["world"]))
    sb = wd["buildings"][wd["start_building"]]
    start = tuple(wd["frames"][sb["frame"]]["portals"][0]["world"])
    seen = nav.reach(grids.clear[None], n, n, [start])
    assert all(seen[a[1] * n + a[0]] for a in anchors)
    # Footprint-Masken blockieren die Welt
    code = wd["legend"]["struct"].index("frame")
    st = dec(wd["struct"])
    assert st.count(code) > 1000


def test_routing_between_many_frames():
    wd = world()
    grids = Grids(wd)
    ids = [f["id"] for f in wd["frames"]]
    rng = random.Random(1)
    pairs = [(a, b) for a in ids for b in ids if a < b]
    rng.shuffle(pairs)
    for a, b in pairs[:40]:
        pa = tuple(wd["frames"][a]["portals"][0]["local"])
        pb = tuple(wd["frames"][b]["portals"][-1]["local"])
        l1 = grids.length(a, pa, b, pb)
        l2 = grids.length(b, pb, a, pa)
        assert l1 is not None and l2 is not None
        assert abs(l1 - l2) < 12                         # Hin- und Rueckweg ungefaehr gleich
        assert l1 >= 0
    # Frame -> Welt -> Frame ist laenger als der direkte Weltweg der Anker
    a, b = ids[0], ids[-1]
    pa, pb = wd["frames"][a]["portals"][0], wd["frames"][b]["portals"][0]
    world_len = grids.length(None, tuple(pa["world"]), None, tuple(pb["world"]))
    full = grids.length(a, tuple(pa["local"]), b, tuple(pb["local"]))
    assert full >= world_len


def test_every_room_reachable_from_front_door():
    wd = world()
    for f in wd["frames"]:
        objs = FR.frame_objects(wd["objects"], f["id"])
        clear = FR.frame_clear({"width": f["width"], "height": f["height"],
                                "struct": bytes(dec(f["struct"]))}, objs)
        w, h = f["width"], f["height"]
        b = next(b for b in wd["buildings"] if b.get("frame") == f["id"])
        seen = nav.reach(clear, w, h, nav.anchors_touching(clear, w, h, tuple(b["front_door"])))
        assert any(seen), f"Frame {f['id']}: Haustuer nicht erreichbar"
        for p in f["portals"]:
            assert seen[p["local"][1] * w + p["local"][0]]
        for rid in b["rooms"]:
            rects = wd["rooms"][rid]["rects"]
            ok = any(seen[y * w + x] for (rx, ry, rw, rh) in rects
                     for y in range(ry, ry + rh - 1) for x in range(rx, rx + rw - 1))
            assert ok, f"Raum {rid} in Frame {f['id']} unerreichbar"


# ------------------------------------------------------------------ Typen / Formen

def test_classification_counts():
    s = world()["osm_stats"]
    types = {b["type"] for b in world()["buildings"]}
    assert {"house", "garage", "supermarket", "pharmacy"} <= types
    assert s.get("shape:fallback", 0) >= 1                # Dreieck: Hauptrechteck
    assert s.get("frame_shape:composite", 0) >= 1         # L-Grundriss: Zerlegung
    assert s.get("type:house", 0) >= 6


def test_classify_rules():
    st = classify.new_stats()
    c = lambda tags, a, sh=8.0, pois=(), lu=None: classify.classify(  # noqa: E731
        tags, a, sh, a / sh, list(pois), lu, st)["type"]
    assert c({"building": "garage"}, 18, 3) == "garage"
    assert c({"building": "house"}, 120) == "house"
    assert c({"building": "yes"}, 2, 1.0) == "solid"
    assert c({"building": "yes"}, 5) == "garage"            # Schuppen (ein Raum)
    assert c({"building": "silo"}, 40, 6) == "solid"
    assert c({"building": "yes"}, 22, 4) == "garage"
    assert c({"building": "yes"}, 90) == "house"
    assert c({"building": "retail"}, 300, 12, [{"shop": "supermarket"}]) == "supermarket"
    assert c({"building": "yes"}, 80, 7, [{"shop": "chemist"}]) == "pharmacy"
    assert c({"building": "yes"}, 80, 7, [{"shop": "clothes"}]) == "kiosk"
    assert c({"building": "industrial"}, 400, 15) == "warehouse"
    assert c({"building": "school"}, 400, 15) == "public"
    assert c({"building": "carport"}, 20, 3) == "carport"
    assert classify.house_template({"building": "apartments"}, 200, 12, None) == "mfh"
    assert classify.parse_levels({"building:levels": "3"}) == 3


def test_geometry_helpers():
    sq = [(0, 0), (10, 0), (10, 4), (0, 4)]
    a = geo.min_area_angle([(x * math.cos(0.5) - y * math.sin(0.5), x * math.sin(0.5) + y * math.cos(0.5))
                            for x, y in sq])
    assert abs(a - (math.degrees(0.5) % 90)) < 0.5
    mask = geo.rasterize([(0, 0), (20, 0), (20, 10), (10, 10), (10, 20), (0, 20)], 20, 20)
    rects, cov = geo.rect_cover(mask, 20, 20, 3, 4)
    assert len(rects) == 2 and cov > 0.99                 # L-Form = 2 Rechtecke


# ------------------------------------------------------------------ Parametrische Innenraeume

@pytest.mark.parametrize("wm,hm,bt", [(5.5, 6, "house"), (6, 12, "house"), (9, 10, "house"),
                                      (12, 9, "house"), (20, 12, "house"), (28, 14, "house"),
                                      (3, 5.5, "garage"), (13, 6, "garage"), (9, 8, "kiosk"),
                                      (14, 10, "supermarket"), (16, 11, "warehouse"),
                                      (18, 12, "public"), (6, 5, "warehouse")])
def test_parametric_interiors_fit_arbitrary_rectangles(wm, hm, bt):
    rng = random.Random(7)
    w, h = T(wm), T(hm)
    lb = layouts.build_rect(rng, bt, "efh_small", w, h, start=(bt == "house"), remains=1)
    assert (lb.w, lb.h) == (w, h)
    assert lb.doors[0][4] in ("front", "gate")            # Haustuer zuerst
    assert lb.doors[0][1] >= h - 2 * 2                    # unten (Strassenseite)
    for r in lb.rooms:
        for (x0, y0, x1, y1) in r["rects"]:
            assert 0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h


def test_room_assignment_is_separate_function():
    d = [{"rid": i, "area": a, "side": "L"} for i, a in enumerate([300, 200, 150, 60, 120])]
    out = layouts.assign_rooms(d, "house", random.Random(0))
    types = [out[i][1] for i in range(5)]
    assert types[0] == "wohnzimmer" and types[3] == "bad" and "schlafzimmer" in types \
        and "kueche" in types


def test_composite_l_shape():
    rng = random.Random(2)
    rects = [(0, 0, 28, 40), (28, 20, 28, 20)]
    lb = layouts.build_composite(rng, "house", "efh_small", rects, 56, 40, True, 0)
    assert layouts.lb_valid(lb) or layouts.valid_relaxed(lb)
    assert any(d[4] == "interior" and (d[2] >= 4 and d[3] >= 4) for d in lb.doors)


# ------------------------------------------------------------------ Sim / Server / Generator

def test_sim_builds_on_osm_world():
    wd = world()
    w = build(42, wd)
    assert w.home_frame == wd["buildings"][wd["start_building"]]["frame"]
    for t in ("super", "pharm", "n1", "n2"):
        r = w.route("outside", t)
        assert r is not None and r[1] > 0


def test_missing_start_building_is_error():
    raw, lat, lon = raw_fix()
    raw["elements"] = [e for e in raw["elements"] if "building" not in e.get("tags", {})]
    with pytest.raises(OsmWorldError):
        generate_osm_from_raw(raw, lat, lon)


def test_fetch_load_uses_cache_layer(monkeypatch, tmp_path):
    raw, lat, lon = raw_fix()
    monkeypatch.setattr(fetch, "overpass", lambda bbox, cache: raw)
    monkeypatch.setattr(fetch, "entrances", lambda bbox, cache: [])
    la, lo, r = fetch.load({"lat": lat, "lon": lon, "radius_m": 200}, tmp_path)
    assert (la, lo) == (lat, lon) and r is raw


# Eine Quelle fuer die Generator-Regression: die Werte aus test_worldgen_rotation (#76/#82).
from tests.test_worldgen_rotation import BASELINE  # noqa: E402


def test_gen_source_unchanged():
    import hashlib
    for seed, sha in BASELINE.items():
        assert hashlib.sha256(dumps(generate(seed)).encode()).hexdigest() == sha


# ------------------------------------------------------------------ #84: keine schwarzen Gebaeude

def _report():
    if "rep" not in _C:
        from proto.worldgen.osmworld.diagnose import run
        raw, lat, lon = raw_fix()
        _C["rep"] = run(raw, lat, lon)
    return _C["rep"]


def test_every_building_inside_area_is_enterable():
    bad = [r for r in _report() if r["fully_inside"] and r["status"] == "solid"]
    assert not bad, bad
    assert sum(1 for r in _report() if r["fully_inside"]) >= 15


def test_fixture_cases_have_a_frame():
    s = world()["osm_stats"]
    assert s.get("overlap_resolved", 0) >= 1                   # ueberlappende Teile
    assert s.get("shape:composite", 0) + s.get("shape:fallback", 0) >= 2   # L / Dreieck
    assert not any(k.startswith("dropped:kein_portal") for k in s)        # Tuer zur Hecke/Garten
    assert any(b["name"] == "Schuppen" for b in world()["buildings"])     # kleiner Schuppen


def test_edge_and_tiny_buildings_render_as_roof_not_black():
    wd = world()
    roof = wd["legend"]["ground"].index("roof")
    wall = wd["legend"]["struct"].index("wall")
    g, st = dec(wd["ground"]), dec(wd["struct"])
    n_roof = sum(1 for v in g if v == roof)
    assert n_roof > 0                                          # Randgebaeude / winzige Huette
    # jede massive Wandkachel im Weltraster liegt auf Dach-Boden (Client zeichnet sie nie schwarz)
    stray = [i for i in range(len(st)) if st[i] == wall and g[i] != roof]
    assert not stray


def test_small_layouts_always_succeed():
    import random
    for w, h in ((9, 9), (10, 14), (11, 31), (12, 12)):
        lb = layouts.build_rect(random.Random(1), "shed", "garage", w, h)
        assert lb.rooms and lb.doors
    for w, h in ((11, 20), (11, 31), (37, 10)):
        assert layouts.build_rect(random.Random(1), "garage", "garage", w, h).doors


def test_entrance_node_places_front_door():
    """OSM entrance=main (#84): die Haustuer des Gebaeudes liegt am Eingangsknoten, die Tuerseite
    ist dessen Kante (Frame unten)."""
    from proto.worldgen import frames as FR
    from proto.worldgen.osmworld import geo
    raw, lat, lon = raw_fix()
    ent = next(e for e in raw["elements"] if e["type"] == "node" and e.get("tags", {}).get("entrance"))
    ex, ey = geo.project(ent["lat"], ent["lon"], lat, lon)       # Startgebaeude liegt im Ursprung
    wd = world()
    assert wd["osm_stats"].get("entrance:buildings") == 1
    best = None
    for b in wd["buildings"]:
        fr = wd["frames"][b["frame"]]
        x, y, w, h = b["front_door"]
        wx, wy = FR.to_world(fr, x + w / 2.0, y + h / 2.0)
        d = math.hypot((wx - 400) * 0.25 - ex, (wy - 400) * 0.25 - ey)
        if best is None or d < best[0]:
            best = (d, fr)
    assert best[0] <= 3.0, best[0]
    c, s = FR.rot_cs(best[1]["angle"])                         # lokale +y (Tuerseite) zeigt nach Osten (15 Grad)
    assert (-s) * math.cos(math.radians(15)) + c * math.sin(math.radians(15)) > 0.9
