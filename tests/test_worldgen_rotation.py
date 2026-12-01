"""Tests fuer das gedrehte Starthaus-Grundstueck (Frame + Portale, #76).

Generator (Export, Maske, Portale), Sim-Kern (frame-bewusste Knoten) und HTTP-Vertrag
(``{frame, tile}``). Stub-Backend, kein LLM, kein Netz.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import math

import pytest
from fastapi.testclient import TestClient

from proto.housesim import server as S
from proto.housesim import sim as SIM
from proto.housesim.world import build
from proto.worldgen import dumps, frames as FR, generate, nav
from proto.worldgen.data import GROUND, STRUCT
from proto.worldgen.grids import Grids

# SHA-256 des Exports bei 0 Grad (Regression: byte-identisch zwischen Laeufen und zum Rotations-
# Pfad). Bewusst neu festgeschrieben mit #82 (Kinderzimmer): kleine/schmale Haeuser bekamen ein
# zweites Zimmer (Kinderzimmer oder Arbeitszimmer) und neue Grundflaechen, alle Haeuser haben
# neue Moebel/Zufallszuege, Grundstuecke ragen nicht mehr ueber das Strassenende hinaus. Vorher
# (#76): 42 = 089979cb..., 7 = 26b31b78..., 123 = 1ba9146f...
#
# #83 (Stockwerke): Der Export enthaelt jetzt zusaetzlich Ebenen (``levels``), Schacht-Objekte
# (Treppe/Aufzug auf Ebene 0), ``level_range``/``shafts`` an den Gebaeuden und "void" in der
# Struktur-Legende - die Gesamt-SHA aendert sich dadurch bewusst (BASELINE, neu festgeschrieben).
# Die Regression bleibt aussagekraeftig: ``BASELINE_L0`` ist die SHA des Exports OHNE diese
# Zusaetze (``strip_levels``) und blieb **unveraendert** gegenueber #82 - Ebene 0 (Strassen,
# Grundstuecke, Erdgeschoss, Moebel, Zufallsstrom) ist byte-identisch.
BASELINE = {
    42: "17a798da53957240d07198222ffa844e3741613f064fc2a35798d59cdeac0ecd",
    7: "1136a735ad16aeb1c1d1cd3547eb7bd89be90a71912e31daffa4504a16f5bd8f",
    123: "80c72caec6e5bd1162507ea1d43b823c0674045d95c0a5080e52e2dace85a9a7",
}
BASELINE_L0 = {
    42: "4b535c1b2047534c18d81bc0f342d419f7dd296407073b2c672aca2623f7c9f6",
    7: "0d2ba5862461755d7e3e60fefc5eee9e69306fdeb2b8f6346e39fb31ac02d262",
    123: "35e03065dcc5d86ca23278161786826e9283c454025428f43e1ba133522e8558",
}
ANGLE = 17.0
SEEDS = [42, 7, 2026]
N = 800
_CACHE: dict = {}


def rot(seed, angle=ANGLE):
    if (seed, angle) not in _CACHE:
        _CACHE[(seed, angle)] = generate(seed, angle)
    return _CACHE[(seed, angle)]


def dec(s):
    return bytearray(base64.b64decode(s))


# ------------------------------------------------------------------ Regression 0 Grad

def strip_levels(d):
    """Export ohne die Stockwerke-Zusaetze (#83): Ebenen, Schacht-Objekte, Gebaeude-Felder, 'void'."""
    d = copy.deepcopy(d)
    d.pop("levels", None)
    d.pop("player_start_level", None)
    d["objects"] = [o for o in d["objects"] if "shaft" not in o]
    for b in d["buildings"]:
        for k in ("level_range", "shafts", "flats"):
            b.pop(k, None)
    d["legend"]["struct"] = [n for n in d["legend"]["struct"] if n != "void"]
    return d


@pytest.mark.parametrize("seed", sorted(BASELINE))
def test_zero_degrees_export_is_byte_identical(seed):
    js = dumps(generate(seed))
    assert hashlib.sha256(js.encode()).hexdigest() == BASELINE[seed]
    assert dumps(generate(seed, 0.0)) == js
    # Ebene 0 unveraendert: ohne die Stockwerke-Zusaetze die alte SHA (vor #83)
    assert hashlib.sha256(dumps(strip_levels(generate(seed))).encode()).hexdigest() ==         BASELINE_L0[seed]
    d = generate(seed, 0)
    assert "frames" not in d and "player_start_frame" not in d
    assert d["legend"]["struct"] == list(STRUCT)
    assert all("frame" not in e for k in ("buildings", "rooms", "objects") for e in d[k])


# ------------------------------------------------------------------ Export 17 Grad

@pytest.mark.parametrize("seed", SEEDS)
def test_rotated_export_structure(seed):
    d = rot(seed)
    assert d["legend"]["struct"] == list(STRUCT) + ["frame"]
    assert len(d["frames"]) == 1 and d["player_start_frame"] == 0
    f = d["frames"][0]
    assert f["angle"] == ANGLE and f["kind"] == "plot"
    assert len(dec(f["ground"])) == len(dec(f["struct"])) == f["width"] * f["height"]
    sb = d["buildings"][d["start_building"]]
    assert sb["frame"] == 0 and sb["start"]
    mine = [b for b in d["buildings"] if b.get("frame") == 0]
    assert sb in mine and all(b["id"] != d["start_building"] for b in d["buildings"]
                              if b.get("frame") is None)
    # alles andere bleibt im globalen Raster
    assert all(b.get("frame") is None for b in d["buildings"] if b not in mine)
    # lokale Koordinaten liegen im Frame
    w, h = f["width"], f["height"]
    for o in d["objects"]:
        if o.get("frame") == 0:
            assert 0 <= o["x"] and o["x"] + o["w"] <= w and 0 <= o["y"] and o["y"] + o["h"] <= h
    for r in d["rooms"]:
        if r.get("frame") == 0:
            for x, y, rw, rh in r["rects"]:
                assert 0 <= x and x + rw <= w and 0 <= y and y + rh <= h
    ps = d["player_start"]
    assert 0 <= ps[0] < w - 1 and 0 <= ps[1] < h - 1
    # lokal achsparallel: Aussenwand des Starthauses liegt auf dem Frame-Raster
    st = dec(f["struct"])
    bx, by, bw, bh = sb["rect"]
    shell = {STRUCT.index(n) for n in ("wall", "door", "window")}
    assert all(st[by * w + x] in shell for x in range(bx, bx + bw))
    assert all(st[(by + bh - 1) * w + x] in shell for x in range(bx, bx + bw))
    assert all(st[y * w + bx] in shell and st[y * w + bx + bw - 1] in shell
               for y in range(by, by + bh))


def test_rotated_export_is_deterministic():
    assert dumps(generate(42, ANGLE)) == dumps(rot(42))


# ------------------------------------------------------------------ Transformation + Maske

def test_transform_roundtrip_and_orientation():
    fr = {"angle": ANGLE, "origin": [100.0, 50.0]}
    for lx, ly in ((0, 0), (10.5, 3.25), (60, 70)):
        wx, wy = FR.to_world(fr, lx, ly)
        ux, uy = FR.to_local(fr, wx, wy)
        assert abs(ux - lx) < 1e-9 and abs(uy - ly) < 1e-9
    # +x lokal zeigt um +17 Grad im Uhrzeigersinn (y nach unten)
    ex, ey = FR.to_world(fr, 1, 0)
    assert abs(math.atan2(ey - 50.0, ex - 100.0) - math.radians(ANGLE)) < 1e-9


@pytest.mark.parametrize("seed", SEEDS)
def test_footprint_mask(seed):
    d = rot(seed)
    f = d["frames"][0]
    code = d["legend"]["struct"].index("frame")
    st = dec(d["struct"])
    ground = dec(d["ground"])
    masked = {(i % N, i // N) for i in range(N * N) if st[i] == code}
    assert masked == set(FR.mask_tiles(f, N))
    for (x, y) in masked:                          # nie auf Strasse oder Gehweg
        assert GROUND[ground[y * N + x]] not in ("asphalt", "sidewalk")
    assert len(masked) > 0.7 * f["width"] * f["height"] * 0.9
    # unter dem Frame ist nichts begehbar
    clear = nav.clearance(nav.walk_map(d), N, N)
    assert not any(clear[y * N + x] for (x, y) in masked)


# ------------------------------------------------------------------ Portale

@pytest.mark.parametrize("seed", SEEDS)
def test_portals_reachable_both_sides(seed):
    d = rot(seed)
    g = Grids(d)
    f = d["frames"][0]
    assert f["portals"]
    sb = d["buildings"][d["start_building"]]
    w, h = f["width"], f["height"]
    fx, fy, fw, fh = sb["front_door"][:4]
    starts = nav.anchors_touching(g.clear[0], w, h, (fx, fy, fw, fh))
    seen = nav.reach(g.clear[0], w, h, starts)
    ground = dec(d["ground"])
    ps = tuple(d["player_start"])
    assert seen[ps[1] * w + ps[0]]                  # Spielerstart im Frame erreichbar
    for p in f["portals"]:
        lx, ly = p["local"]
        wx, wy = p["world"]
        assert g.free(0, (lx, ly)) and seen[ly * w + lx]          # lokaler Anker frei + erreichbar
        assert g.free(None, (wx, wy))                              # Welt-Anker frei
        assert g.hop(p) <= FR.MAX_HOP + 3
        box = (max(0, wx - 150), max(0, wy - 150), min(N - 2, wx + 150), min(N - 2, wy + 150))
        reached = nav.reach(g.clear[None], N, N, [(wx, wy)], box)
        assert any(reached[i] and GROUND[ground[i]] in ("asphalt", "sidewalk")
                   for i in range(N * N) if reached[i])
        # Weg Spielerstart -> Welt-Anker ueber das Portal
        assert g.length(0, ps, None, (wx, wy)) is not None
        assert g.length(None, (wx, wy), 0, ps) is not None


@pytest.mark.parametrize("seed", SEEDS)
def test_portal_anchor_is_right_next_to_frame(seed):
    d = rot(seed)
    f = d["frames"][0]
    for p in f["portals"]:
        lx, ly = FR.to_world(f, p["local"][0] + 1, p["local"][1] + 1)
        assert math.hypot(lx - (p["world"][0] + 1), ly - (p["world"][1] + 1)) <= 6


# ------------------------------------------------------------------ Sim-Kern

def test_sim_world_nodes_and_frame_aware_lookup():
    d = rot(42)
    w = build(42, d)
    assert w.home_frame == 0 and w.player_start_frame == 0
    assert all(w.nodes[n].frame == 0 for n in w.home_rooms)
    assert w.nodes["outside"].frame == 0 and w.nodes["street_home"].frame is None
    rx, ry, rw, rh = w.nodes[w.home_rooms[0]].rects[0]
    assert w.node_at_tile(rx + 1, ry + 1, frame=0) == w.home_rooms[0]
    # dieselbe Zahlenkachel in der Welt ist KEIN Raum des Starthauses
    assert w.node_at_tile(rx + 1, ry + 1, frame=None) not in w.home_rooms
    assert w.node_at_tile(*w.player_start, frame=0) == w.home_rooms[0]
    r = w.route("outside", "super")
    assert r is not None and r[1] > 0                 # Weg ueber Portal -> Strasse -> Supermarkt
    assert w.route(w.home_rooms[0], "street_home") is not None


def test_zero_degree_sim_world_unchanged():
    w = build(42)
    assert w.home_frame is None and all(n.frame is None for n in w.nodes.values())
    rx, ry, rw, rh = w.nodes[w.home_rooms[0]].rects[0]
    assert w.node_at_tile(rx + 1, ry + 1) == w.home_rooms[0]


# ------------------------------------------------------------------ HTTP-Vertrag

@pytest.fixture
def rclient(tmp_path):
    SIM.set_start_rotation(ANGLE)
    try:
        c = TestClient(S.create_app(42, "stub", "template", tmp_path))
        r = c.post("/api/new", json={"answers": {"familienstand": "verheiratet", "kinder": 0,
                                                 "haustiere": "hund"}})
        assert r.status_code == 200, r.text
        yield c
    finally:
        SIM.set_start_rotation(0.0)


def center(w, node):
    rx, ry, rw, rh = w.nodes[node].rects[0]
    return [rx + rw // 2, ry + rh // 2]


def test_state_positions_carry_frame(rclient):
    st = rclient.get("/api/state").json()
    assert st["player"]["frame"] == 0
    w = rclient.app.state.holder["session"].sim.world
    assert w.node_at_tile(*st["player"]["tile"], frame=0) == st["player"]["node"]


def test_objects_have_frame_and_local_rects(rclient):
    objs = rclient.get("/api/objects").json()["objects"]
    home = set(rclient.app.state.holder["session"].sim.world.home_rooms)
    homes = [o for o in objs if o["node"] in home and o["rect"]]
    assert homes and all(o["frame"] == 0 for o in homes)
    d = rot(42)
    f = d["frames"][0]
    for o in homes:
        x, y, w, h = o["rect"]
        assert 0 <= x and x + w <= f["width"] and 0 <= y and y + h <= f["height"]


def test_move_through_house_to_street_and_back(rclient):
    s = rclient.app.state.holder["session"]
    w = s.sim.world
    bed = s.sim.pos
    kueche = next(n for n in w.home_rooms if w.nodes[n].rtype == "kueche")
    r = rclient.post("/api/move", json={"tile": center(w, kueche), "frame": 0}).json()
    assert r["ok"] and r["state"]["player"]["node"] == kueche
    assert r["state"]["player"]["frame"] == 0
    assert r["state"]["time"]["minutes"] > 0
    assert any(c["frame"] == 0 for c in r["state"]["corpses"])     # Partner im Schlafzimmer
    # durch die Haustuer auf die Strasse (Welt-Kachel, frame null)
    street = w.nodes["street_home"]
    t = [int(street.pos[0]), int(street.pos[1])]
    r = rclient.post("/api/move", json={"tile": t}).json()
    assert r["ok"] and r["state"]["player"]["node"] == "street_home"
    assert r["state"]["player"]["frame"] is None
    assert r["state"]["player"]["tile"] == t
    t1 = r["state"]["time"]["minutes"]
    # und zurueck ins Schlafzimmer
    r = rclient.post("/api/move", json={"tile": center(w, bed), "frame": 0}).json()
    assert r["ok"] and r["state"]["player"]["node"] == bed and r["state"]["player"]["frame"] == 0
    assert r["state"]["time"]["minutes"] > t1


def test_same_numbers_in_world_and_frame_are_different_places(rclient):
    s = rclient.app.state.holder["session"]
    w = s.sim.world
    kueche = next(n for n in w.home_rooms if w.nodes[n].rtype == "kueche")
    c = center(w, kueche)
    # frame null: dieselben Zahlen treffen keinen Raum des Hauses (Welt-Knoten)
    r = rclient.post("/api/move", json={"tile": c}).json()
    assert r["state"]["player"]["node"] not in w.home_rooms


def test_unknown_frame_rejected(rclient):
    assert rclient.post("/api/move", json={"tile": [5, 5], "frame": 7}).status_code == 400


def test_interact_in_rotated_house(rclient):
    objs = rclient.get("/api/objects").json()["objects"]
    cont = next(o for o in objs if o["ref"]["kind"] == "container" and o["rect"]
                and o["frame"] == 0 and o["node"] != "cellar")     # Keller: eigene Ebene (#83)
    r = rclient.post("/api/interact/options", json={"ref": cont["ref"]})
    assert r.status_code == 200
    opts = [o for o in r.json()["options"] if o["available"]]
    assert opts
    r = rclient.post("/api/interact/do", json={"option_id": opts[0]["option_id"]}).json()
    assert r["ok"] and r["state"]["player"]["frame"] == 0
    assert w_node(rclient, r) in rclient.app.state.holder["session"].sim.world.home_rooms


def w_node(client, r):
    return r["state"]["player"]["node"]
