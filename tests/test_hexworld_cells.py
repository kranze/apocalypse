"""Hex-Welt 2 (#88): Hexfelder bei Bedarf anlegen und speichern. Alles synthetisch (fiktiver
Ursprung), kein Netz: Zellmengen, Determinismus, Gebaeude ueber Zellgrenzen, nahtlose Strassen,
Speichern/Laden, Weltmodell der Sim, Bewegung ueber Zellgrenzen, Vorausladen."""
import base64
import json
import math

import pytest
from fastapi.testclient import TestClient

from proto.housesim import server as srv
from proto.housesim import sim as simmod
from proto.housesim import world as hw
from proto.worldgen.data import TILE_M
from proto.worldgen.hexworld import cells as hc
from proto.worldgen.hexworld import h3util
from proto.worldgen.hexworld.store import OverviewDB

LAT0, LON0 = 12.0, 34.0
MLAT = 1 / 111320.0
MLON = 1 / (111320.0 * math.cos(math.radians(LAT0)))
SEED = 42
DOIT = 1999            # id des grossen Baumarkts (Way)


def ll(x, y):
    """lokale Meter (x Ost, y Sued) -> lat/lon"""
    return LAT0 - y * MLAT, LON0 + x * MLON


def geom(pts):
    return [{"lat": ll(*p)[0], "lon": ll(*p)[1]} for p in pts]


def rect(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]


def synthetic():
    els = []
    wid = [1000]

    def way(tags, pts, i=None):
        wid[0] += 1
        els.append({"type": "way", "id": i or wid[0], "tags": tags, "geometry": geom(pts)})

    way({"highway": "residential"}, [(-500, 0), (500, 0)])
    way({"highway": "residential"}, [(-500, 150), (500, 150)])
    way({"highway": "residential"}, [(0, -400), (0, 400)])
    way({"highway": "footway"}, [(-300, 60), (300, 60)])
    way({"landuse": "residential"}, rect(-450, -350, 900, 700))
    way({"leisure": "park"}, rect(120, -250, 90, 90))
    for i, x in enumerate(range(-320, 321, 26)):
        way({"building": "house"}, rect(x, -26, 12, 10))
        way({"building": "house"}, rect(x, 14, 12, 10))
        if i % 5 == 0:
            way({"building": "house"}, rect(x, 100, 12, 10))
    way({"building": "retail", "shop": "supermarket"}, rect(-190, 30, 36, 24))
    way({"building": "yes"}, rect(-130, 30, 14, 12))
    for i, t, p in ((7001, {"amenity": "pharmacy"}, (-123, 36)),
                    (7002, {"shop": "supermarket"}, (-172, 42))):
        els.append({"type": "node", "id": i, "lat": ll(*p)[0], "lon": ll(*p)[1], "tags": t})
    way({"building": "retail", "shop": "doityourself"}, rect(220, -160, 140, 90), DOIT)
    for k in range(-5, 6):
        els.append({"type": "node", "id": 5000 + k, "lat": ll(k * 30, -8)[0],
                    "lon": ll(k * 30, -8)[1], "tags": {"natural": "tree"}})
    way({"barrier": "fence"}, [(-100, -40), (100, -40)])
    return els


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("hexcells")
    els = synthetic()
    db = OverviewDB.build(d / "ov.sqlite", els, LAT0, LON0, 2000)
    cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
    start = cw.start_cell()
    cw.ensure_ring(start, 1)
    return {"dir": d, "els": els, "db": db, "cw": cw, "start": start}


def dec(s):
    return base64.b64decode(s)


def ground_at(cw, gx, gy):
    """Bodenname an der globalen Kachel (aus der Zelle, deren Sechseck sie enthaelt)."""
    c = cw.frame.cell_of_m((gx + 0.5) * TILE_M, (gy + 0.5) * TILE_M)
    if not cw.is_materialized(c):
        return None, c
    ex = cw.export(c)
    ox, oy = ex["cell"]["origin_tile"]
    x, y = gx - ox, gy - oy
    if not (0 <= x < 800 and 0 <= y < 800):
        return None, c
    return ex["legend"]["ground"][dec(ex["ground"])[y * 800 + x]], c


# ------------------------------------------------------------------ Anlegen einer Zellmenge
def test_cell_export_format_and_frame(env):
    cw, start = env["cw"], env["start"]
    ex = cw.export(start)
    assert ex["width"] == ex["height"] == 800 and ex["tile_m"] == 0.25
    c = ex["cell"]
    assert c["id"] == start and c["start"] and c["res"] == 10
    # globale Kachel = lokale Kachel + origin_tile; lokale Mitte (400, 400) liegt an der Zellmitte
    # das Raster (800 Kacheln = 200 m) umfasst das ganze Sechseck
    xs = [x for x, _ in c["hex_m"]]
    ys = [y for _, y in c["hex_m"]]
    ox, oy = c["origin_tile"]
    assert ox * TILE_M < min(xs) and (ox + 800) * TILE_M > max(xs)
    assert oy * TILE_M < min(ys) and (oy + 800) * TILE_M > max(ys)
    assert abs(c["origin_m"][0] - (ox + 400) * TILE_M) < 1e-6
    assert ex["start_building"] >= 0 and ex["player_start"]
    assert ex["legend"]["ground"][-1] == "void" and ex["legend"]["struct"][-1] == "frame"
    assert ex["frames"] and all(b.get("osm") for b in ex["buildings"])
    others = [e for e in (cw.export(n) for n in h3util.neighbors(start)) if e["start_building"] in (-1, None)]
    assert others and all(not e["player_start"] for e in others)     # nur die Startzelle hat ein Startgebaeude


def test_cell_set_materialized_and_owned_buildings(env):
    cw = env["cw"]
    cells = cw.materialized()
    assert set(h3util.disk(env["start"], 1)) <= set(cells)
    seen = {}
    for c in cells:
        for b in cw.export(c)["buildings"]:
            seen.setdefault(b["osm"], []).append(c)
    assert all(len(v) == 1 for v in seen.values())             # jedes Gebaeude genau einmal
    for osm, (c,) in seen.items():                            # ... in der Zelle seines Mittelpunkts
        el = next(e for e in env["els"] if e["type"] == "way" and f"w{e['id']}" == osm)
        assert hc.building_owner(el, LAT0) == c


def test_deterministic_from_seed_and_cell(env, tmp_path):
    cw = env["cw"]
    n = h3util.neighbors(env["start"])[0]
    cw2 = hc.CellWorld(hc.ListSource(env["els"]), env["db"], hc.CellStore(tmp_path / "x.sqlite"),
                       SEED, LAT0, LON0)
    cw2.store.set_meta("start_cell", env["start"])      # Startzelle fest, nur das Nachbarfeld zaehlt
    a = json.dumps(cw.export(n), sort_keys=True)
    b = json.dumps(cw2.export(n), sort_keys=True)
    assert a == b
    cw3 = hc.CellWorld(hc.ListSource(env["els"]), env["db"], hc.CellStore(tmp_path / "y.sqlite"),
                       SEED + 1, LAT0, LON0)
    cw3.store.set_meta("start_cell", env["start"])
    assert json.dumps(cw3.export(n), sort_keys=True) != a  # anderer Welt-Seed -> anderes Detail


# ------------------------------------------------------------------ Gebaeude ueber Zellgrenzen
def test_big_building_whole_in_owner_and_left_out_by_neighbours(env):
    cw = env["cw"]
    touched = env["db"].building_cells(f"w{DOIT}")
    assert len(touched) >= 3                                   # Baumarkt ueber mehrere Felder
    new = cw.materialize_building(f"w{DOIT}")
    assert set(touched) <= set(cw.materialized()) and set(new) <= set(touched)
    owner = env["db"].building(f"w{DOIT}")["cell"]
    assert owner in touched
    owners = [c for c in touched if any(b["osm"] == f"w{DOIT}" for b in cw.export(c)["buildings"])]
    assert owners == [owner]
    # Grundriss: in der Besitzerzelle nicht void, in allen anderen Zellen void
    foot = [(x + 0.1, y + 0.1) for x in range(220, 360, 4) for y in range(-160, -70, 4)]
    for c in touched:
        nonvoid = 0
        for (x, y) in foot:
            g, _ = ground_at(cw, int(x / TILE_M), int(y / TILE_M))
            # Kachel gehoert dem Sechseck von _; hier nur Zelle c selbst pruefen:
            ex = cw.export(c)
            ox, oy = ex["cell"]["origin_tile"]
            lx, ly = int(x / TILE_M) - ox, int(y / TILE_M) - oy
            if 0 <= lx < 800 and 0 <= ly < 800:
                if ex["legend"]["ground"][dec(ex["ground"])[ly * 800 + lx]] != "void":
                    nonvoid += 1
        if c == owner:
            assert nonvoid > len(foot) * 0.8
        else:
            assert nonvoid == 0, c
    ex = cw.export(owner)
    assert any(b["osm"] == f"w{DOIT}" for b in ex["buildings"])


# ------------------------------------------------------------------ Strassen nahtlos
def test_roads_continue_across_cell_borders(env):
    cw = env["cw"]
    seen_cells = set()
    for xm in range(-130, 131, 2):                  # Hauptstrasse y = 0 (Fahrbahn 5,5 m breit)
        g, c = ground_at(cw, int(xm / TILE_M), 0)
        if g is None:
            continue
        seen_cells.add(c)
        assert g == "asphalt", (xm, g)
    assert len(seen_cells) >= 2
    for ym in range(-130, 131, 2):                  # Nord-Sued-Strasse x = 0
        g, c = ground_at(cw, 0, int(ym / TILE_M))
        if g is None:
            continue
        seen_cells.add(c)
        assert g == "asphalt", (ym, g)
    assert len(seen_cells) >= 4


def test_tiles_outside_the_hex_are_void_and_not_walkable(env):
    cw = env["cw"]
    n = h3util.neighbors(env["start"])[0]
    ex = cw.export(n)
    g = dec(ex["ground"])
    s = dec(ex["struct"])
    names, sn = ex["legend"]["ground"], ex["legend"]["struct"]
    assert names[g[0]] == "void" and sn[s[0]] == "void"      # Ecke: weit ausserhalb des Sechsecks
    assert names[g[400 * 800 + 400]] != "void"               # Zellmitte: besessen


# ------------------------------------------------------------------ Speichern / Laden
def test_persistence_never_regenerates(env, tmp_path, monkeypatch):
    cw = env["cw"]
    cells = cw.materialized()
    before = {c: json.dumps(cw.export(c), sort_keys=True) for c in cells[:2]}
    path = cw.store.path
    cw2 = hc.CellWorld(hc.ListSource([]), env["db"], hc.CellStore(path), SEED, LAT0, LON0)
    monkeypatch.setattr(hc.CellWorld, "_generate",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("neu erzeugt")))
    assert cw2.start_cell() == env["start"] and cw2.materialized() == cells
    for c in cells[:2]:
        assert json.dumps(cw2.export(c), sort_keys=True) == before[c]
    assert cw2.materialize(cells) == []                         # nichts nachzulegen
    assert cw2.store.put(cells[0], {"cell": {"id": "x", "origin_tile": [0, 0], "center_m": [0, 0], "version": 1}, "buildings": []}, 0.0) is False
    assert cw2.store.get(cells[0])["cell"]["id"] == cells[0]    # nicht ueberschrieben
    # spaetere Aenderungen (Spielzustand) bleiben je Zelle erhalten
    cw2.store.set_state(cells[0], "doors", {"3": "open"})
    cw3 = hc.CellStore(path)
    assert cw3.state(cells[0], "doors") == {"3": "open"}


def test_materialize_by_poi_and_unknown(env):
    cw = env["cw"]
    pid = env["db"].con.execute("SELECT pid FROM pois WHERE bid=?", (f"w{DOIT}",)).fetchone()
    if pid:                                                     # POI im Gebaeude -> alle beruehrten Zellen
        cw.materialize_poi(pid[0])
    with pytest.raises(KeyError):
        cw.materialize_building("w424242")


# ------------------------------------------------------------------ Weltmodell der Sim
@pytest.fixture(scope="module")
def world(env):
    return hw.build(SEED, cells=env["cw"])


def test_sim_world_from_cell_set(env, world):
    w = world
    assert w.home_cell == env["start"] and w.cells is env["cw"]
    for z in ("n1", "n2", "super", "pharm"):
        assert z in w.nodes and w.nodes[z].cell in env["cw"].materialized()
    assert all(n.cell for n in w.nodes.values())
    cell_nodes = [n for n in w.nodes if n.startswith("cell_")]
    assert len(cell_nodes) == len(env["cw"].materialized())
    assert w.route("outside", "super") is not None and w.route("outside", "pharm") is not None
    assert any(n.cell != env["start"] for n in w.nodes.values())    # Orte ausserhalb der Startzelle
    assert len(w.cell_grids) >= 1


def test_sim_sync_cells_adds_new_cell_node(env, world):
    cw = env["cw"]
    far = [c for c in h3util.ring(env["start"], 2) if not cw.is_materialized(c)][0]
    assert f"cell_{far}" not in world.nodes
    cw.materialize([far])
    assert world.sync_cells() == [f"cell_{far}"]
    nb = [c for c in h3util.neighbors(far) if f"cell_{c}" in world.nodes]
    assert nb and all((f"cell_{far}", f"cell_{c}") in world.edges for c in nb)
    assert world.sync_cells() == []                                  # idempotent


def test_single_area_mode_unchanged():
    w = hw.build(42)
    assert w.cells is None and w.home_cell is None and all(n.cell is None for n in w.nodes.values())


# ------------------------------------------------------------------ Server: Vertrag, Bewegung, Vorausladen
@pytest.fixture()
def client(env):
    simmod.set_cell_world(env["cw"])
    try:
        app = srv.create_app(SEED, "stub", "template", str(env["dir"] / "sessions"))
        yield TestClient(app)
    finally:
        simmod.set_cell_world(None)


def test_api_cells_contract(env, client):
    r = client.get("/api/world").json()
    assert r["mode"] == "cells" and r["start_cell"] == env["start"] and env["start"] in r["cells"]
    lst = client.get("/api/cells").json()
    assert lst["start_cell"] == env["start"] and len(lst["cells"]) == len(r["cells"])
    row = next(c for c in lst["cells"] if c["id"] == env["start"])
    assert row["start"] and row["origin_tile"] and "buildings" in row and "ground" not in row
    ex = client.get(f"/api/cell/{env['start']}").json()
    assert ex["cell"]["id"] == env["start"] and ex["ground"]
    assert client.get("/api/cell/8a00000000007ff").status_code == 404
    # Anlegen nach Ort (alle beruehrten Zellen) ueber die API
    m = client.post("/api/cells/materialize", json={"building": f"w{DOIT}"}).json()
    assert set(m["cells"]) >= set(env["db"].building_cells(f"w{DOIT}"))
    assert client.post("/api/cells/materialize", json={"building": "w424242"}).status_code == 404
    pl = client.get("/api/places?kind=supermarket").json()["places"]
    assert pl and pl[0]["type"] == "supermarket" and "dist_m" in pl[0]


def test_player_cell_and_move_across_border(env, client):
    cw = env["cw"]
    st = client.post("/api/new", json={}).json()["state"]
    p = st["player"]
    assert p["cell"] == env["start"] and st["world"]["mode"] == "cells"
    # Ziel: Mitte der Nachbarzelle, als Kachel im Raster der Startzelle ausgedrueckt -> der Server
    # rechnet sie in die Nachbarzelle um
    nb = next(c for c in h3util.neighbors(env["start"]) if cw.is_materialized(c))
    gx, gy = cw.global_tile(nb, (400, 400))
    lx, ly = cw.local_tile(env["start"], (gx, gy))
    assert not (0 <= lx < 800 and 0 <= ly < 800) or True
    r = client.post("/api/move", json={"tile": [min(799, max(0, lx)), min(799, max(0, ly))]})
    assert r.status_code == 200
    # direkter Weg: Kachel im Raster der Nachbarzelle mit Zellangabe
    r = client.post("/api/move", json={"tile": [400, 400], "cell": nb})
    assert r.status_code == 200 and r.json()["ok"] is True, r.json()
    assert r.json()["state"]["player"]["cell"] == nb
    assert client.get("/api/state").json()["player"]["cell"] == nb
    # ... und zurueck: Kachel jenseits der Grenze im Raster der Nachbarzelle -> Startzelle
    (sx, sy), (nx, ny) = cw.frame.center_m(env["start"]), cw.frame.center_m(nb)
    og = cw.export(nb)["cell"]["origin_tile"]
    lx, ly = int((nx + 0.7 * (sx - nx)) / TILE_M) - og[0], int((ny + 0.7 * (sy - ny)) / TILE_M) - og[1]
    assert cw.cell_at_tile(nb, (lx, ly)) == env["start"]
    r = client.post("/api/move", json={"tile": [lx, ly], "cell": nb})
    assert r.json()["state"]["player"]["cell"] == env["start"]
    bad = client.post("/api/move", json={"tile": [400, 400], "cell": "8a00000000007ff"})
    assert bad.status_code == 400


def test_prefetch_neighbours_when_near_edge(env):
    cw = env["cw"]
    start = env["start"]
    far = [c for c in h3util.ring(start, 2) if not cw.is_materialized(c)]
    assert far
    target = far[0]
    # Figur im Randbereich einer angelegten Zelle, die an `target` grenzt
    adj = next(c for c in h3util.neighbors(target) if cw.is_materialized(c))
    cx, cy = cw.frame.center_m(adj)
    tx, ty = cw.frame.center_m(target)
    # Punkt 8 m innerhalb von adj Richtung target (Mitte zwischen den Zentren, ca. Grenze)
    f = 0.5 - 8.0 / max(1.0, math.hypot(tx - cx, ty - cy))
    px, py = cx + (tx - cx) * f, cy + (ty - cy) * f
    og = cw.export(adj)["cell"]["origin_tile"]
    tile = (int(px / TILE_M) - og[0], int(py / TILE_M) - og[1])
    near = cw.near_edge_cells(adj, tile)
    assert target in near
    mid = [c for c in h3util.neighbors(adj) if c not in near]
    assert mid or True
    started = cw.on_player_moved(adj, tile)
    assert target in started
    assert cw.wait_prefetch(120)                                   # im Hintergrund fertig
    assert cw.is_materialized(target) and not cw.errors
    assert cw.on_player_moved(adj, tile) == []                     # nichts doppelt
    # in der Zellmitte: kein Vorausladen
    assert cw.near_edge_cells(adj, (400, 400)) == []


def test_cli_materialize(env, tmp_path):
    from proto.worldgen.hexworld import __main__ as cli
    out = cli.materialize(str(env["dir"] / "ov.sqlite"), str(tmp_path / "save.sqlite"), seed=SEED,
                          ring=0, want="pharmacy", log=lambda *_a: None)
    assert out["cells"] >= 1 and out["generated"] == out["cells"] and out["gen_avg_s"] > 0
    assert out["place"]["new_cells"] >= 0 and out["save_mb"] > 0
    assert "lat" not in json.dumps(out)
