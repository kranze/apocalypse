"""Tests fuer den Startgebiet-Generator (Prototyp, Issues #55/#56). Kein Bezug zu app/."""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from proto.worldgen import T, dumps, generate, render_html
from proto.worldgen import nav
from proto.worldgen.data import GROUND, OBJ, STRUCT, TILE_M

SEEDS = [42, 7, 2026]
N = 800
ROOT = Path(__file__).resolve().parent.parent
_CACHE: dict = {}
_NAV: dict = {}


def world(seed):
    if seed not in _CACHE:
        _CACHE[seed] = generate(seed)
    return _CACHE[seed]


def layer(w, key):
    return bytearray(base64.b64decode(w[key]))


def navmaps(seed):
    """(walk, clear, struct, ground, street-erreichte Anker) einmal pro Seed."""
    if seed not in _NAV:
        w = world(seed)
        walk = nav.walk_map(w)
        clear = nav.clearance(walk, N, N)
        ground = layer(w, "ground")
        st = layer(w, "struct")
        asph = GROUND.index("asphalt")
        start = next((i % N, i // N) for i in range(0, N * N, 3) if ground[i] == asph and clear[i])
        seen = nav.reach(clear, N, N, [start])
        _NAV[seed] = (walk, clear, st, ground, seen)
    return _NAV[seed]


def door_anchors(clear, d):
    return nav.anchors_touching(clear, N, N, tuple(d[:4]))


# --------------------------------------------------------------------------- Raster / Format

def test_tile_constants():
    assert TILE_M == 0.25
    assert T(0.5) == 2 and T(0.25) == 1 and T(1.0) == 4 and T(200.0) == N


@pytest.mark.parametrize("seed", SEEDS)
def test_size_and_compact_json(seed):
    w = world(seed)
    assert w["width"] == N and w["height"] == N and w["tile_m"] == TILE_M
    for key in ("ground", "struct"):
        assert isinstance(w[key], str)
        assert len(layer(w, key)) == N * N
    assert max(layer(w, "ground")) < len(w["legend"]["ground"])
    assert max(layer(w, "struct")) < len(w["legend"]["struct"])
    js = dumps(w)
    assert len(js.encode("utf-8")) < 3_000_000
    assert json.loads(js)["seed"] == seed


@pytest.mark.parametrize("seed", [42])
def test_determinism(seed):
    a = dumps(generate(seed))
    assert a == dumps(world(seed))
    assert render_html(a, seed) == render_html(dumps(world(seed)), seed)


def test_determinism_across_hashseed():
    code = ("import hashlib;from proto.worldgen import generate,dumps;"
            "print(hashlib.sha256(dumps(generate(7)).encode()).hexdigest())")
    outs = []
    for hs in ("0", "12345"):
        env = dict(os.environ, PYTHONHASHSEED=hs)
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True,
                           text=True, check=True)
        outs.append(r.stdout.strip())
    assert outs[0] == outs[1]
    assert outs[0] == __import__("hashlib").sha256(dumps(world(7)).encode()).hexdigest()


def test_other_seed_other_map():
    assert dumps(world(42)) != dumps(world(7)) != dumps(world(2026))


# --------------------------------------------------------------------------- Mass

def test_road_and_object_dimensions():
    for seed in SEEDS:
        w = world(seed)
        mains = [r for r in w["roads"] if r["kind"] == "main"]
        assert mains and all(r["width"] == T(7.0) and r["walk"] == T(2.0) for r in mains)
        sides = [r for r in w["roads"] if r["kind"] in ("side", "side_w", "ind")]
        assert sides and all(r["width"] == T(5.5) and r["walk"] in (0, T(1.5)) for r in sides)
        for o in w["objects"]:
            wm, dm, _b, _t = OBJ[o["type"]]
            assert sorted((o["w"], o["h"])) == sorted((T(wm), T(dm))), o["type"]


@pytest.mark.parametrize("seed", SEEDS)
def test_wall_thickness(seed):
    w = world(seed)
    st = layer(w, "struct")
    wall = {STRUCT.index(n) for n in ("wall", "door", "window")}
    for b in w["buildings"]:
        bx, by, bw, bh = b["rect"]
        # Aussenwand: genau 2 Kacheln (Modus), nie duenner
        th = Counter()
        for k in range(6, max(bw, bh) - 6):
            for (x, y, dx, dy, ok) in ((bx + k, by, 0, 1, k < bw - 6), (bx + k, by + bh - 1, 0, -1, k < bw - 6),
                                       (bx, by + k, 1, 0, k < bh - 6), (bx + bw - 1, by + k, -1, 0, k < bh - 6)):
                if not ok:
                    continue
                n = 0
                while n < 8 and st[(y + n * dy) * N + x + n * dx] in wall:
                    n += 1
                th[n] += 1
        assert min(th) >= 2 and th.most_common(1)[0][0] == 2, (b["name"], th)
        # Innenwaende: 1 Kachel -> im Inneren kein 2x2-Block aus Wand
        wl = STRUCT.index("wall")
        for y in range(by + 2, by + bh - 3):
            for x in range(bx + 2, bx + bw - 3):
                assert not (st[y * N + x] == wl and st[y * N + x + 1] == wl
                            and st[(y + 1) * N + x] == wl and st[(y + 1) * N + x + 1] == wl), \
                    f"Innenwand dicker als 1 Kachel in {b['name']}"


@pytest.mark.parametrize("seed", SEEDS)
def test_doors_and_windows(seed):
    w = world(seed)
    st = layer(w, "struct")
    door = STRUCT.index("door")
    for b in w["buildings"]:
        assert b["doors"]
        for (x, y, dw, dh, kind) in b["doors"]:
            assert max(dw, dh) * TILE_M >= 0.75, "Tuer schmaler als 0,75 m"
            assert min(dw, dh) in (1, 2)
            if kind == "front":
                assert max(dw, dh) * TILE_M >= 1.0
            if kind == "gate":
                assert max(dw, dh) * TILE_M >= 2.5
            assert all(st[yy * N + xx] == door for yy in range(y, y + dh) for xx in range(x, x + dw))
    houses = [b for b in w["buildings"] if b["type"] == "house"]
    assert all(b["windows"] >= 2 for b in houses)


@pytest.mark.parametrize("seed", SEEDS)
def test_room_sizes(seed):
    w = world(seed)
    types = Counter(r["type"] for r in w["rooms"])
    assert types["bad"] and types["schlafzimmer"] and types["flur"]
    for r in w["rooms"]:
        for (x, y, rw, rh) in r["rects"]:
            a, b = sorted((rw, rh))
            if r["type"] == "bad":
                assert a >= T(2.5), r
            elif r["type"] == "schlafzimmer":
                assert a >= T(3.0) and b >= T(3.5), r
            elif r["type"] == "flur":
                assert a * TILE_M >= 1.2, r


# --------------------------------------------------------------------------- Struktur der Welt

@pytest.mark.parametrize("seed", SEEDS)
def test_no_overlaps(seed):
    w = world(seed)
    ground = layer(w, "ground")
    road = {GROUND.index("asphalt"), GROUND.index("sidewalk")}
    owner = bytearray(N * N)
    for p in w["plots"]:
        for y in range(p["y"], p["y"] + p["h"]):
            row = owner[y * N + p["x"]:y * N + p["x"] + p["w"]]
            assert not any(row), "Grundstuecke ueberlappen"
            owner[y * N + p["x"]:y * N + p["x"] + p["w"]] = b"\x01" * p["w"]
            assert not any(ground[y * N + x] in road for x in range(p["x"], p["x"] + p["w"])), \
                "Grundstueck auf Strasse"
    taken = bytearray(N * N)
    for b in w["buildings"]:
        bx, by, bw, bh = b["rect"]
        plot = w["plots"][b["plot"]]
        assert plot["x"] <= bx and bx + bw <= plot["x"] + plot["w"]
        assert plot["y"] <= by and by + bh <= plot["y"] + plot["h"]
        for y in range(by, by + bh):
            assert not any(taken[y * N + bx:y * N + bx + bw]), "Gebaeude ueberlappen"
            taken[y * N + bx:y * N + bx + bw] = b"\x01" * bw
            assert all(ground[y * N + x] == GROUND.index("floor") for x in range(bx, bx + bw))


@pytest.mark.parametrize("seed", SEEDS)
def test_start_house_inside(seed):
    w = world(seed)
    sb = w["buildings"][w["start_building"]]
    bx, by, bw, bh = sb["rect"]
    m = 40.0 / TILE_M
    assert bx >= m and by >= m and bx + bw <= N - m and by + bh <= N - m


@pytest.mark.parametrize("seed", SEEDS)
def test_templates_garages_variety(seed):
    w = world(seed)
    tpls = {b["template"] for b in w["buildings"] if b["type"] == "house"}
    assert len(tpls) >= 3
    ground = layer(w, "ground")
    has_carport = GROUND.index("carport") in set(ground)
    has_garage = any(b["type"] == "garage" for b in w["buildings"])
    assert has_garage or has_carport


def test_garage_and_carport_exist_overall():
    assert any(b["type"] == "garage" for s in SEEDS for b in world(s)["buildings"])
    assert any(GROUND.index("carport") in set(layer(world(s), "ground")) for s in SEEDS)


@pytest.mark.parametrize("seed", SEEDS)
def test_required_types_and_single_start(seed):
    w = world(seed)
    types = {b["type"] for b in w["buildings"]}
    assert {"supermarket", "bakery", "pharmacy", "gas_station", "electronics_shop"} <= types
    industry = types & {"metal_works", "car_repair", "electronics_factory", "warehouse"}
    assert len(industry) >= 3
    assert "house" in types
    starts = [b for b in w["buildings"] if b["start"]]
    assert len(starts) == 1 and starts[0]["type"] == "house"
    assert w["start_building"] == starts[0]["id"]
    px, py = w["player_start"]
    rooms = [r for r in w["rooms"] if r["building"] == starts[0]["id"] and r["name"] == "Schlafzimmer"]
    assert any(x <= px and px + 2 <= x + rw and y <= py and py + 2 <= y + rh
               for r in rooms for (x, y, rw, rh) in r["rects"])
    walk, clear, *_ = navmaps(seed)
    assert clear[py * N + px]
    remains = [o for o in w["objects"] if o["type"] == "remains"]
    assert any(o["building"] == starts[0]["id"] for o in remains)
    assert len({o["building"] for o in remains}) >= 3
    assert any(p["zone"] == "park" for p in w["plots"])


def test_zones_vary_between_seeds():
    edges = {world(s)["network"]["industrial_edge"] for s in SEEDS}
    assert len(edges) >= 2
    for s in SEEDS:
        w = world(s)
        ind = [p for p in w["plots"] if p["zone"] == "ind"]
        assert len(ind) >= 3
        shops = [p for p in w["plots"] if p["zone"] == "com"]
        assert len(shops) >= 5


@pytest.mark.parametrize("seed", SEEDS)
def test_dead_end_and_network_meta(seed):
    w = world(seed)
    assert any(r["kind"] == "turning_circle" for r in w["roads"])
    assert w["network"]["turning_circles"] >= 1


def test_road_network_structurally_different():
    def sig(w):
        segs = sorted((r["kind"], r["orient"], r["a1"] - r["a0"]) for r in w["roads"]
                      if r["kind"] != "turning_circle")
        n = w["network"]
        return segs, (n["transposed"], n["main_jogs"], n["side_streets"], n["loops"],
                      n["turning_circles"], n["industrial_edge"])
    sigs = [sig(world(s)) for s in SEEDS]
    for i in range(len(SEEDS)):
        for j in range(i + 1, len(SEEDS)):
            assert sigs[i][0] != sigs[j][0], "gleiche Segmentlaengen -> nur verschoben?"
            diff = sum(1 for a, b in zip(sigs[i][1], sigs[j][1]) if a != b)
            assert diff >= 1
    # Strassenmasken nicht durch Verschieben/Spiegeln ineinander ueberfuehrbar (grober Check)
    cnt = [sum(1 for c in layer(world(s), "ground") if c == GROUND.index("asphalt")) for s in SEEDS]
    assert len(set(cnt)) == len(cnt)


# --------------------------------------------------------------------------- Containerinhalt

@pytest.mark.parametrize("seed", SEEDS)
def test_containers_and_items(seed):
    w = world(seed)
    tags = {o["loot_tag"] for o in w["objects"] if o["loot_tag"]}
    assert "kitchen_cabinet" in tags
    # Der Elektronikbetrieb ist nur eine von vier Industrie-Vorlagen; ob er entsteht, haengt vom
    # Platz am Industrierand ab (aendert sich mit Haus-Grundflaechen, #82) - Teilebehaelter daher
    # genau dann verlangt, wenn der Betrieb existiert.
    has_factory = any(b["type"] == "electronics_factory" for b in w["buildings"])
    assert ("electronics_parts_bin" in tags) == has_factory
    for o in w["objects"]:
        if o["loot_tag"]:
            assert o["contents"], o["type"]
            for c in o["contents"]:
                assert c["count"] >= 0 and c["item"]
    bins = [o for o in w["objects"] if o["loot_tag"] == "electronics_parts_bin"]
    items = {c["item"] for o in bins for c in o["contents"]}
    assert not has_factory or {"transistor", "resistor"} <= items
    assert all(o["type"] != "transistor" for o in w["objects"])


# --------------------------------------------------------------------------- Clearance / Wegfindung

def _grid(rows):
    h, w = len(rows), len(rows[0])
    walk = bytearray(1 if ch == "." else 0 for r in rows for ch in r)
    return walk, w, h


def test_clearance_gap_sizes():
    # senkrechte Wand (x=5) mit einer Luecke der Breite `gap` Kacheln bei y = 4..4+gap
    for gap, passable in ((1, False), (2, True), (3, True), (4, True)):
        walk, w, h = _grid([("." * 5 + "#" + "." * 6) if not (4 <= y < 4 + gap) else "." * 12
                            for y in range(10)])
        clear = nav.clearance(walk, w, h)
        path = nav.find_path(clear, w, h, (1, 1), (9, 1))
        assert (path is not None) is passable, gap


def test_astar_diagonal_no_corner_cut_and_door():
    rows = ["............",
            "............",
            "######..####",   # Tuer 2 Kacheln breit -> fuer 2x2 passierbar
            "............",
            "............"]
    walk, w, h = _grid(rows)
    clear = nav.clearance(walk, w, h)
    p = nav.find_path(clear, w, h, (0, 0), (10, 3))
    assert p is not None and p[0] == (0, 0) and p[-1] == (10, 3)
    for a, b in zip(p, p[1:]):
        assert max(abs(a[0] - b[0]), abs(a[1] - b[1])) == 1
    rows2 = ["............", "............", "######.#####", "............", "............"]
    walk, w, h = _grid(rows2)
    clear = nav.clearance(walk, w, h)
    assert nav.find_path(clear, w, h, (0, 0), (10, 3)) is None


@pytest.mark.parametrize("seed", SEEDS)
def test_doors_connected_to_street(seed):
    w = world(seed)
    walk, clear, st, ground, street = navmaps(seed)
    for b in w["buildings"]:
        for d in b["doors"]:
            anchors = door_anchors(clear, d)
            assert anchors, f"keine 2x2-Figur passt in Tuer {d} von {b['name']}"
            assert any(street[ay * N + ax] for ax, ay in anchors), \
                f"Tuer {d} von {b['name']} nicht von der Strasse erreichbar (2x2-Figur)"


@pytest.mark.parametrize("seed", SEEDS)
def test_all_rooms_reachable_from_front_door(seed):
    w = world(seed)
    walk, clear, st, ground, street = navmaps(seed)
    for b in w["buildings"]:
        bx, by, bw, bh = b["rect"]
        box = (bx, by, bx + bw - 2, by + bh - 2)
        seen = nav.reach(clear, N, N, door_anchors(clear, b["front_door"]), box)
        for rid in b["rooms"]:
            room = w["rooms"][rid]
            anchors = [(ax, ay) for (x, y, rw, rh) in room["rects"]
                       for ay in range(y, y + rh - 1) for ax in range(x, x + rw - 1)
                       if clear[ay * N + ax]]
            assert anchors, f"Raum {room['name']} ({b['name']}) bietet der 2x2-Figur keinen Platz"
            assert all(seen[ay * N + ax] for ax, ay in anchors), \
                f"Raum {room['name']} in {b['name']} fuer 2x2-Figur nicht (voll) erreichbar"


@pytest.mark.parametrize("seed", SEEDS)
def test_astar_start_to_street(seed):
    w = world(seed)
    walk, clear, st, ground, street = navmaps(seed)
    ps = tuple(w["player_start"])
    sb = w["buildings"][w["start_building"]]
    # Ziel: Strassen-Anker vor der Haustuer
    street_pts = [(ax, ay) for ay in range(0, N, 2) for ax in range(0, N, 2)
                  if ground[ay * N + ax] == GROUND.index("asphalt") and clear[ay * N + ax]]
    fx, fy = sb["front_door"][:2]
    goal = min(street_pts, key=lambda p: (p[0] - fx) ** 2 + (p[1] - fy) ** 2)
    path = nav.find_path(clear, N, N, ps, goal)
    assert path is not None and path[0] == ps and path[-1] == goal
    assert all(clear[y * N + x] for x, y in path)
