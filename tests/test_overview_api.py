"""Uebersichtskarte-API (#90): Vektordaten fuer die Papierkarte. Alles synthetisch (fiktiver
Ursprung), kein Netz. Ausschnitt je Stufe, Detailgrade, Cache/Klemmen, Zustand, Zell- und
Gebaeudeinfo, 404 ohne Hex-Welt."""
import json

import h3
import pytest
from fastapi.testclient import TestClient

from proto.housesim import server as srv
from proto.housesim import sim as simmod
from proto.worldgen.hexworld import cells as hc
from proto.worldgen.hexworld.store import OverviewDB
from tests.test_hexworld_cells import DOIT, LAT0, LON0, SEED, geom, ll, rect, synthetic

SECRET = "GEHEIMNAME"


def elements():
    els = synthetic()
    for e in els:                                       # Namen duerfen nie in Antworten landen
        if e["type"] == "way" and (e.get("tags") or {}).get("shop") == "supermarket":
            e["tags"]["name"] = SECRET
        if e["type"] == "node" and (e.get("tags") or {}).get("amenity") == "pharmacy":
            e["tags"]["name"] = SECRET
    els.append({"type": "way", "id": 3001, "tags": {"building": "shed"},
                "geometry": geom(rect(300, 200, 5, 4))})                  # 20 m2: nur z0
    els.append({"type": "way", "id": 3002, "tags": {"natural": "water", "name": SECRET},
                "geometry": geom(rect(-400, 200, 120, 90))})
    els.append({"type": "way", "id": 3003, "tags": {"waterway": "river", "name": SECRET},
                "geometry": geom([(-450, 250), (0, 270), (450, 250)])})
    els.append({"type": "way", "id": 3004, "tags": {"landuse": "forest"},
                "geometry": geom(rect(-440, -340, 200, 120))})
    return els


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("overview_api")
    els = elements()
    db = OverviewDB.build(d / "ov.sqlite", els, LAT0, LON0, 2000)
    cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
    start = cw.start_cell()
    simmod.set_cell_world(cw)
    app = srv.create_app(SEED, "stub", "template", str(d / "sessions"))
    try:
        yield {"cw": cw, "start": start, "client": TestClient(app), "dir": d}
    finally:
        simmod.set_cell_world(None)


def get(env, x0, y0, x1, y1, z):
    r = env["client"].get("/api/overview", params={"x0": x0, "y0": y0, "x1": x1, "y1": y1, "z": z})
    return r


def ints(flat):
    return all(isinstance(v, int) for v in flat) and len(flat) % 2 == 0


# ------------------------------------------------------------------ Ausschnitt
def test_z0_detail_contract(env):
    r = get(env, -200, -300, 250, 200, 0)
    assert r.status_code == 200 and r.headers["cache-control"] == "max-age=60"
    d = r.json()
    assert d["z"] == 0 and d["u"] == 0.1 and d["res"] == 10 and d["bbox"] == [-200, -300, 250, 200]
    assert {"minor", "path"} <= set(d["roads"])
    assert all(ints(p) for ls in d["roads"].values() for p in ls)
    assert d["buildings"] and all(ints(b["p"]) and b["a"] >= 0 and b["id"][0] in "wr"
                                  for b in d["buildings"])
    groups = {b["t"] for b in d["buildings"]}
    assert "house" in groups and "retail" in groups
    assert "park" in d["areas"] and "residential" in d["areas"]
    types = {p["t"] for p in d["pois"]}
    assert "shop:supermarket" in types and "amenity:pharmacy" in types
    assert all(isinstance(p["x"], float) and p["id"][0] in "nwr" for p in d["pois"])
    assert d["cells"] and all(h3.get_resolution(c["id"]) == 10 and len(c["p"]) == 12
                              and ints(c["p"]) for c in d["cells"])
    # Einheit u = 0,1 m: ganzzahlige Koordinaten sind 10x die Meter
    xs = [v for b in d["buildings"] for v in b["p"][0::2]]
    assert min(xs) >= -2100 and max(xs) <= 3700


def test_zoom_levels_drop_detail(env):
    z0 = get(env, -600, -400, 600, 400, 2)
    assert z0.status_code == 200
    d2 = z0.json()
    assert d2["res"] == 8 and d2["u"] == 4.0
    assert "path" not in d2["roads"] and "minor" in d2["roads"]
    assert all(b["a"] >= 800 for b in d2["buildings"]) and d2["buildings"]
    assert {"water", "river", "wood", "residential"} <= set(d2["areas"])
    assert "park" not in d2["areas"]
    assert all(h3.get_resolution(c["id"]) == 8 for c in d2["cells"])
    assert {p["t"] for p in d2["pois"]} <= {"shop:supermarket", "shop:doityourself",
                                              "amenity:pharmacy"}
    d1 = get(env, -400, -300, 400, 300, 1).json()
    assert d1["res"] == 9 and d1["u"] == 1.0
    assert "path" not in d1["roads"]
    assert d1["buildings"] and all(b["a"] >= 40 for b in d1["buildings"])
    assert not any(b["id"] == "w3001" for b in d1["buildings"])           # 20 m2 weg
    assert all(h3.get_resolution(c["id"]) == 9 for c in d1["cells"])
    d0 = get(env, 250, 150, 350, 250, 0).json()
    assert any(b["id"] == "w3001" and b["t"] == "shed" for b in d0["buildings"])
    # Vereinfachung: weniger Eckpunkte je Gebaeude ist nie mehr als das Original (Rechteck: 4)
    assert all(len(b["p"]) >= 6 for b in d1["buildings"])


def test_z3_coarse(env):
    d = get(env, -2000, -2000, 2000, 2000, 3).json()
    assert d["res"] == 8 and d["u"] == 16.0 and d["buildings"] == [] and d["pois"] == []
    assert set(d["roads"]) <= {"motorway", "trunk", "primary", "secondary"}
    assert d["cells"]                                       # wenige Zellen -> mit Hexfeldern


def test_no_names_and_small(env):
    for z, box in ((0, (-250, -150, 250, 250)), (1, (-600, -400, 600, 400)),
                   (2, (-1500, -1500, 1500, 1500)), (3, (-3000, -3000, 3000, 3000))):
        r = get(env, *box, z)
        assert r.status_code == 200
        assert SECRET not in r.text and '"name"' not in r.text
        assert len(r.content) < 400_000
    # alle Zeichenketten sind Typ-Vokabular bzw. IDs
    d = get(env, -250, -150, 250, 250, 0).json()
    assert all(isinstance(k, str) for k in d["roads"])


def test_clamp_and_validation(env):
    assert get(env, 0, 0, 700, 100, 0).status_code == 400
    assert get(env, 0, 0, 100, 100, 7).status_code == 400
    assert get(env, 0, 0, 2600, 100, 1).status_code == 400
    assert get(env, 0, 0, 10100, 100, 2).status_code == 400
    assert get(env, 0, 0, 60100, 100, 3).status_code == 400
    assert get(env, 0, 0, 600, 600, 0).status_code == 200
    assert env["client"].get("/api/overview", params={"x0": "a"}).status_code == 400
    # vertauschte Ecken werden sortiert
    a = get(env, 100, 100, -100, -100, 0)
    assert a.status_code == 200 and a.json()["bbox"] == [-100, -100, 100, 100]


def test_lru_cache_same_body(env):
    a = get(env, -100, -100, 100, 100, 0)
    b = get(env, -100, -100, 100, 100, 0)
    assert a.content == b.content


# ------------------------------------------------------------------ Gebaeude und Zellen
def test_building_info_and_materialize(env):
    c = env["client"]
    r = c.get(f"/api/overview/building/w{DOIT}")
    assert r.status_code == 200
    b = r.json()
    assert b["id"] == f"w{DOIT}" and b["group"] == "retail" and isinstance(b["type"], str)
    assert b["area_m2"] > 10000 and len(b["center"]) == 2 and len(b["cells"]) >= 2
    assert b["cell"] in b["cells"] and b["materialized"] is False and b["dist_m"] > 100
    assert "shop:doityourself" in b["poi_types"] and SECRET not in r.text
    assert c.get("/api/overview/building/w999999").status_code == 404
    c.post("/api/cells/materialize", json={"building": f"w{DOIT}"})
    assert c.get(f"/api/overview/building/w{DOIT}").json()["materialized"] is True


def test_cell_info(env):
    c = env["client"]
    start = env["start"]
    a = c.get(f"/api/overview/cell/{start}").json()
    assert a["id"] == start and a["res"] == 10 and a["materialized"] is True
    assert a["counts"]["buildings"] >= 1 and a["counts"]["roads"] >= 1
    assert a["dist_m"] < 80 and a["type"] in ("house", "retail", "apartments", "water", "road")
    far = h3.grid_ring(start, 7)[0]
    b = c.get(f"/api/overview/cell/{far}").json()
    assert b["materialized"] is False and b["dist_m"] > 300
    p9 = c.get(f"/api/overview/cell/{h3.cell_to_parent(start, 9)}").json()
    assert p9["res"] == 9 and p9["materialized_count"] >= 1 and "materialized" not in p9
    p8 = c.get(f"/api/overview/cell/{h3.cell_to_parent(start, 8)}").json()
    assert p8["res"] == 8 and p8["materialized_count"] >= p9["materialized_count"]
    assert c.get(f"/api/overview/cell/{h3.cell_to_parent(start, 7)}").status_code == 400
    assert c.get("/api/overview/cell/nonsense").status_code == 400


def test_state_changes_with_materialize_and_player(env):
    c = env["client"]
    s0 = c.get("/api/overview/state").json()
    assert s0["start_cell"] == env["start"] and env["start"] in s0["cells"]
    assert s0["player"] is None
    n0 = len(s0["cells"])
    new = c.post("/api/cells/materialize", json={"around": env["start"], "ring": 1}).json()["new"]
    assert new
    s1 = c.get("/api/overview/state").json()
    assert len(s1["cells"]) == n0 + len(new) and set(new) <= set(s1["cells"])
    assert set(h3.cell_to_parent(x, 9) for x in s1["cells"]) == set(s1["c9"])
    assert set(h3.cell_to_parent(x, 8) for x in s1["cells"]) == set(s1["c8"])
    assert s1["pending"] == [] or isinstance(s1["pending"], list)
    c.post("/api/new", json={})
    s2 = c.get("/api/overview/state").json()
    p = s2["player"]
    assert p and p["cell"] == env["start"]
    assert abs(p["x"]) < 400 and abs(p["y"]) < 400
    # Entfernung ab der Figur
    info = c.get(f"/api/overview/cell/{env['start']}").json()
    assert info["dist_m"] < 120


# ------------------------------------------------------------------ keine Hex-Welt
def test_404_without_cell_world(tmp_path):
    simmod.set_cell_world(None)
    c = TestClient(srv.create_app(SEED, "stub", "template", str(tmp_path / "s")))
    for url in ("/api/overview?x0=0&y0=0&x1=10&y1=10&z=0", "/api/overview/state",
                "/api/overview/cell/8a2a1072b59ffff", "/api/overview/building/w1"):
        r = c.get(url)
        assert r.status_code == 404 and "error" in json.loads(r.text)
