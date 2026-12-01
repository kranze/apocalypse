"""Hex-Welt 1 (#87): H3-Hilfen, kachelweiser Abruf mit Cache, Uebersichts-DB, Strassengraph.
Alles synthetisch (fiktiver Ursprung), kein Netz."""
import json
import math

import pytest
import requests

from proto.worldgen.hexworld import (RES_DETAIL, RES_NEAR, RES_OVERVIEW, cell_at, cell_center,
                                     cell_edge_m, cell_polygon_m, disk, grid_distance, neighbors,
                                     parent, ring)
from proto.worldgen.hexworld import __main__ as cli
from proto.worldgen.hexworld import fetch as hfetch
from proto.worldgen.hexworld import h3util, roads
from proto.worldgen.hexworld.store import OverviewDB

LAT0, LON0 = 12.0, 34.0
MLAT = 1 / 111320.0
MLON = 1 / (111320.0 * math.cos(math.radians(LAT0)))


def ll(x, y):
    """lokale Meter (x Ost, y Nord) -> lat/lon"""
    return LAT0 + y * MLAT, LON0 + x * MLON


def geom(pts):
    return [{"lat": ll(*p)[0], "lon": ll(*p)[1]} for p in pts]


def rect(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]


def synthetic():
    els = []
    # grosses Gebaeude ueber mehrere Zellen, Mittelpunkt bei (0, 0)
    els.append({"type": "way", "id": 1, "tags": {"building": "retail", "shop": "doityourself"},
                "geometry": geom(rect(-120, -60, 240, 120))})
    # kleines Haus weiter weg
    els.append({"type": "way", "id": 2, "tags": {"building": "house"},
                "geometry": geom(rect(400, 10, 10, 8))})
    # Gebaeude ausserhalb des Radius
    els.append({"type": "way", "id": 3, "tags": {"building": "house"},
                "geometry": geom(rect(9000, 0, 10, 8))})
    # Strassen: Ost-West und Nord-Sued kreuzen sich bei (200, 200); Querstrasse getrennt
    els.append({"type": "way", "id": 10, "tags": {"highway": "residential"},
                "geometry": geom([(-300, 200), (0, 200), (200, 200), (600, 200)])})
    els.append({"type": "way", "id": 11, "tags": {"highway": "service"},
                "geometry": geom([(200, -300), (200, 200), (200, 500)])})
    els.append({"type": "way", "id": 12, "tags": {"highway": "footway"},
                "geometry": geom([(600, 200), (600, 500)])})
    els.append({"type": "way", "id": 13, "tags": {"highway": "residential", "oneway": "yes"},
                "geometry": geom([(-300, 500), (200, 500)])})
    els.append({"type": "way", "id": 14, "tags": {"highway": "service", "access": "private"},
                "geometry": geom([(-300, -300), (-300, -400)])})
    # Insel (nicht verbunden)
    els.append({"type": "way", "id": 15, "tags": {"highway": "residential"},
                "geometry": geom([(-1200, -1200), (-1100, -1200)])})
    # POIs
    pts = [(1, {"entrance": "main"}, (-120, 0)),
           (2, {"power": "generator", "generator:source": "solar"}, (402, 12)),
           (3, {"man_made": "water_well"}, (50, 50)),
           (4, {"amenity": "drinking_water"}, (60, 60)),
           (5, {"shop": "bakery", "name": "Test"}, (-200, 300)),
           (6, {"craft": "carpenter"}, (300, 300)),
           (7, {"power": "pole"}, (10, 10))]
    for i, t, p in pts:
        la, lo = ll(*p)
        els.append({"type": "node", "id": i, "lat": la, "lon": lo, "tags": t})
    # Wasserflaeche, Landnutzung
    els.append({"type": "way", "id": 20, "tags": {"natural": "water"},
                "geometry": geom(rect(100, 100, 50, 50))})
    els.append({"type": "way", "id": 21, "tags": {"landuse": "residential"},
                "geometry": geom(rect(-500, -500, 300, 300))})
    return els


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    p = tmp_path_factory.mktemp("ov") / "ov.sqlite"
    d = OverviewDB.build(p, synthetic(), LAT0, LON0, 2000.0)
    yield d
    d.close()


# ---- H3-Hilfen ---------------------------------------------------------------------------------
def test_h3_basics():
    c = cell_at(LAT0, LON0)
    assert h3util.resolution(c) == RES_DETAIL == 10
    assert (RES_NEAR, RES_OVERVIEW) == (9, 8)
    assert 70 < cell_edge_m(10) < 80
    la, lo = cell_center(c)
    assert cell_at(la, lo) == c
    assert len(neighbors(c)) == 6 and c not in neighbors(c)
    assert len(ring(c, 2)) == 12
    assert len(disk(c, 2)) == 19
    assert all(grid_distance(c, n) == 1 for n in neighbors(c))
    assert parent(c, 8) == parent(parent(c, 9), 8)
    assert c in h3util.children(parent(c, 9), 10)


def test_cell_polygon_metric():
    c = cell_at(LAT0, LON0)
    poly = cell_polygon_m(c, LAT0, LON0)
    assert len(poly) == 6
    area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1]))) / 2
    assert 10000 < area < 20000          # ~15.000 m2


# ---- Zuordnung ---------------------------------------------------------------------------------
def test_building_owned_by_centroid_and_touches_many(db):
    b = db.building("w1")
    own = cell_at(b["lat"], b["lon"])
    assert b["cell"] == own
    assert abs(b["lat"] - LAT0) < 1e-5 and abs(b["lon"] - LON0) < 1e-5
    touched = db.building_cells("w1")
    assert own in touched and len(touched) >= 6
    # nur der Besitzer "besitzt" das Gebaeude, alle beruehrten sehen es
    for c in touched:
        assert [x["bid"] for x in db.buildings_in_cell(c)].count("w1") == 1
        owned = [x["bid"] for x in db.buildings_in_cell(c, owned_only=True)]
        assert ("w1" in owned) == (c == own)
    # Zelle ausserhalb sieht es nicht
    far = cell_at(*ll(5000, 5000))
    assert db.buildings_in_cell(far) == []


def test_coarse_levels(db):
    b = db.building("w1")
    c10 = b["cell"]
    c9, c8 = parent(c10, 9), parent(c10, 8)
    assert "w1" in [x["bid"] for x in db.buildings_in_cell(c9)]
    assert "w1" in [x["bid"] for x in db.buildings_in_cell(c8, owned_only=True)]
    assert set(db.building_cells("w1", 9)) >= {c9}
    s8 = db.cell_summary(c8)
    assert s8["buildings_owned"] >= 1 and s8["roads"] >= 1
    with pytest.raises(ValueError):
        db.buildings_in_cell(parent(c10, 7))


def test_radius_filter(db):
    assert db.building("w3") is None
    assert db.building("w2") is not None
    assert db.meta()["counts"]["buildings"] == 2


def test_pois_by_cell_and_kind(db):
    kinds = {}
    for c in db.occupied_cells(10):
        for p in db.pois_in_cell(c):
            kinds.setdefault(p["kind"], []).append(p)
    assert set(kinds) == {"entrance", "power", "water", "shop", "craft"}
    assert len(kinds["water"]) == 2                    # Brunnen + Trinkwasser
    assert len(kinds["power"]) == 2                    # Generator + Mast (Query filtert Masten, Ingest nicht)
    assert any(p["tags"].get("generator:source") == "solar" for p in kinds["power"])
    # das Geschaeft (Gebaeude mit shop=) ist POI am Gebaeude, rohe Tags bleiben erhalten
    shops = [p for p in kinds["shop"] if p["bid"] == "w1"]
    assert shops and shops[0]["tags"]["shop"] == "doityourself"
    ent = kinds["entrance"][0]
    assert db.pois_in_cell(ent["cell"], kind="entrance")
    assert db.pois_in_cell(ent["cell"], kind="craft") == [] or ent["cell"] != kinds["craft"][0]["cell"]
    # Abfrage ueber die grobe Stufe findet dasselbe
    assert ent["pid"] in [p["pid"] for p in db.pois_in_cell(parent(ent["cell"], 8))]


def test_roads_touch_cells(db):
    c = cell_at(*ll(0, 200))
    rs = db.roads_in_cell(c)
    assert [r["rid"] for r in rs] == ["w10"]
    assert rs[0]["hw"] == "residential" and len(rs[0]["geom"]) == 4
    # lange Strasse beruehrt viele Zellen
    n = db.con.execute("SELECT COUNT(*) FROM road_cells WHERE rid='w10'").fetchone()[0]
    assert n >= 8


def test_areas(db):
    cell = cell_at(*ll(125, 125))
    a = db.areas_in_cell(cell)
    assert a and a[0]["cat"] == "water" and a[0]["closed"] == 1
    assert db.areas_in_cell(cell, cat="landuse") == []


# ---- Strassengraph -----------------------------------------------------------------------------
def test_graph_structure_and_connectivity(db):
    g = db.graph()
    comps = g.components("foot")
    # Insel ist getrennt, private Strasse faellt weg, Rest ist EINE Komponente
    assert len(comps) == 2
    main = comps[0]
    assert len(main) > len(comps[1]) == 2
    kinds = {e["hw"] for e in g.edges}
    assert kinds == {"residential", "service", "footway"}
    # Kreuzung (200, 200) ist ein Knoten mit Grad 4 (Ost-West x Nord-Sued)
    cross = g.nearest_node(*ll(200, 200))
    assert len(g.adjacency("foot")[cross]) == 4
    # Kantenlaenge stimmt mit der Geometrie
    e = next(x for x in g.edges if x["rid"] == "w12")
    assert e["length_m"] == pytest.approx(300, rel=0.01)
    assert e["foot"] == 1 and e["car"] == 0


def test_graph_paths_and_modes(db):
    g = db.graph()
    a = g.nearest_node(*ll(-300, 200))
    b = g.nearest_node(*ll(600, 500))
    d, path = g.shortest_path(a, b, "foot")
    assert d == pytest.approx(900 + 300, rel=0.01) and path[0] == a and path[-1] == b
    # Fahrzeuge duerfen den Fussweg nicht benutzen
    assert g.shortest_path(a, b, "car") is None
    # Einbahnstrasse: nur in Richtung der Zeichnung
    w = g.nearest_node(*ll(-300, 500))
    e = g.nearest_node(*ll(200, 500))
    assert g.shortest_path(w, e, "car") is not None
    assert g.shortest_path(e, w, "car") is None
    assert g.shortest_path(e, w, "foot") is not None
    # Insel nicht erreichbar
    isl = g.nearest_node(*ll(-1200, -1200))
    assert g.shortest_path(a, isl, "foot") is None
    assert g.travel_minutes(4500, "foot") == pytest.approx(60)


def test_access_flags():
    assert roads.access_flags("motorway", {}) == (1, 0)
    assert roads.access_flags("steps", {}) == (0, 1)
    assert roads.access_flags("service", {"access": "private"}) == (0, 0)
    assert roads.access_flags("service", {"access": "private", "foot": "yes"}) == (0, 1)


def test_oneway_reverse():
    ways = [(1, "residential", {"oneway": "-1"}, [(0.0, 0.0), (0.0, 0.001)])]
    nodes, edges = roads.build_graph(ways)
    e = edges[0]
    assert nodes[e["a"]] == (0.0, 0.001) and nodes[e["b"]] == (0.0, 0.0)


# ---- Abruf mit Cache ---------------------------------------------------------------------------
def test_tile_cells_cover_radius():
    cells = hfetch.tile_cells(LAT0, LON0, 3000.0)
    assert len(cells) >= 7
    assert h3util.cell_at(LAT0, LON0, hfetch.TILE_RES) in cells
    far = h3util.cell_at(*ll(2900, 0), hfetch.TILE_RES)
    assert far in cells
    b = hfetch.tile_bbox(cells[0])
    assert b[0] < b[2] and b[1] < b[3]
    assert "[out:json]" in hfetch.build_query(b) and "entrance" in hfetch.build_query(b)


def test_fetch_cache_and_dedupe(tmp_path, monkeypatch):
    calls = []
    els = synthetic()

    def fake_post(q):
        calls.append(q)
        return {"elements": els}            # jede Kachel liefert dasselbe -> Duplikate

    got = hfetch.fetch_overview(LAT0, LON0, 1500.0, tmp_path, post=fake_post)
    n = len(calls)
    assert n >= 3 and len(got) == len(els)  # dedupliziert
    # zweiter Lauf: voller Cache, kein Netz
    def boom(*a, **k):
        raise AssertionError("Netz benutzt")
    monkeypatch.setattr(requests, "post", boom)
    got2 = hfetch.fetch_overview(LAT0, LON0, 1500.0, tmp_path, post=boom)
    assert len(got2) == len(els) and len(calls) == n


def test_post_retries_with_backoff(monkeypatch):
    class R:
        def __init__(self, code, body=None):
            self.status_code, self._b = code, body

        def raise_for_status(self):
            pass

        def json(self):
            return self._b
    seq = iter([R(429), R(504), R(200, {"elements": [1]})])
    monkeypatch.setattr(requests, "post", lambda *a, **k: next(seq))
    monkeypatch.setattr(hfetch.ofetch, "_throttle", lambda s: None)
    waits = []
    out = hfetch._post("q", sleep=waits.append)
    assert out == {"elements": [1]} and waits == [5, 10]


# ---- CLI ---------------------------------------------------------------------------------------
def test_cli_build_overview(tmp_path, monkeypatch):
    loc = tmp_path / "loc.json"
    loc.write_text(json.dumps({"lat": LAT0, "lon": LON0}))
    els = synthetic()
    stats = cli.build_overview(json.loads(loc.read_text()), 1.5, tmp_path / "o.sqlite",
                               tmp_path / "cache", post=lambda q: {"elements": els}, log=lambda s: None)
    assert stats["buildings"] == 2 and stats["graph_edges"] > 0
    # CLI nutzt den gefuellten Cache: kein Netz noetig
    monkeypatch.setattr(requests, "post", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    cli.main(["build-overview", "--location", str(loc), "--radius-km", "1.5",
              "--cache-dir", str(tmp_path / "cache"), "--overpass"])
    assert (tmp_path / "overview.sqlite").exists()
