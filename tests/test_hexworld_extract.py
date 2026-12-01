"""Lokale OSM-Auszuege (#88): synthetische .pbf (osmium.SimpleWriter) -> Elemente -> Uebersichts-DB
und Detail-Parser, gleichwertig zum Overpass-JSON-Pfad. Fiktiver Ursprung, kein Netz."""
import json
import math

import pytest

osmium = pytest.importorskip("osmium")

from proto.worldgen.hexworld import __main__ as cli  # noqa: E402
from proto.worldgen.hexworld import extract as hx  # noqa: E402
from proto.worldgen.hexworld.store import OverviewDB  # noqa: E402
from proto.worldgen.osmworld import fetch as ofetch  # noqa: E402
from proto.worldgen.osmworld import parse as oparse  # noqa: E402

LAT0, LON0 = 12.0, 34.0
MLAT = 1 / 111320.0
MLON = 1 / (111320.0 * math.cos(math.radians(LAT0)))


def ll(x, y):
    """lokale Meter -> lat/lon, auf PBF-Aufloesung (1e-7 Grad) gerundet"""
    return round(LAT0 + y * MLAT, 7), round(LON0 + x * MLON, 7)


def rect(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]


# (id, tags, [lokale Meter])
WAYS = [
    (1, {"building": "retail", "shop": "doityourself"}, rect(-120, -60, 240, 120)),
    (2, {"building": "house"}, rect(400, 10, 10, 8)),
    (3, {"building": "house"}, rect(9000, 0, 10, 8)),                    # ausserhalb der Box
    (10, {"highway": "residential"}, [(-300, 200), (0, 200), (200, 200), (600, 200)]),
    (11, {"highway": "service"}, [(200, -300), (200, 200), (200, 500)]),
    (12, {"highway": "footway"}, [(600, 200), (600, 500)]),
    (13, {"highway": "residential", "oneway": "yes"}, [(-300, 500), (200, 500)]),
    (20, {"natural": "water"}, rect(100, 100, 50, 50)),
    (21, {"landuse": "residential"}, rect(-500, -500, 300, 300)),
    (22, {"barrier": "fence"}, [(0, 700), (50, 700)]),                   # nur Detail-Profil
    (23, {"name": "irrelevant", "foo": "bar"}, [(0, 800), (50, 800)]),   # weder noch
]
NODES = [
    (1, {"entrance": "main"}, (-120, 0)),
    (2, {"power": "generator", "generator:source": "solar"}, (402, 12)),
    (3, {"man_made": "water_well"}, (50, 50)),
    (4, {"amenity": "drinking_water"}, (60, 60)),
    (5, {"shop": "bakery", "name": "Test"}, (-200, 300)),
    (6, {"craft": "carpenter"}, (300, 300)),
    (7, {"power": "pole"}, (10, 10)),                                    # Overpass-Abfrage laesst aus
    (8, {"natural": "tree"}, (20, 700)),                                 # nur Detail-Profil
]
# Multipolygon (Gebaeude mit Hof), Aussenring aus zwei getaglosen Wegen
MP_A = [(800, 0), (900, 0), (900, 100)]
MP_B = [(900, 100), (800, 100), (800, 0)]
MP_IN = rect(830, 30, 20, 20)
MP_TAGS = {"type": "multipolygon", "building": "apartments"}


def write_pbf(path, ways=WAYS, nodes=NODES, with_mp=True):
    coords = {}

    def nid(p):
        return coords.setdefault(ll(*p), 1000 + len(coords))

    way_defs = [(i, t, [nid(p) for p in pts]) for i, t, pts in ways]
    if with_mp:
        way_defs += [(100, {}, [nid(p) for p in MP_A]), (101, {}, [nid(p) for p in MP_B]),
                     (102, {}, [nid(p) for p in MP_IN])]
    with osmium.SimpleWriter(str(path)) as w:
        allnodes = [(i, t, ll(*p)) for i, t, p in nodes] + \
                   [(n, {}, c) for c, n in coords.items()]
        for i, t, (la, lo) in sorted(allnodes, key=lambda x: x[0]):
            w.add_node(osmium.osm.mutable.Node(id=i, location=(lo, la), tags=t))
        for i, t, refs in sorted(way_defs, key=lambda x: x[0]):
            w.add_way(osmium.osm.mutable.Way(id=i, nodes=refs, tags=t))
        if with_mp:
            w.add_relation(osmium.osm.mutable.Relation(
                id=7, tags=MP_TAGS,
                members=[("w", 100, "outer"), ("w", 101, "outer"), ("w", 102, "inner")]))


def geom(pts):
    return [{"lat": ll(*p)[0], "lon": ll(*p)[1]} for p in pts]


def overpass_equivalent(profile="overview"):
    """Was Overpass (``out geom``) fuer dieselben Daten liefern wuerde."""
    els = []
    for i, t, pts in WAYS:
        els.append({"type": "way", "id": i, "tags": t, "geometry": geom(pts)})
    for i, t, p in NODES:
        els.append({"type": "node", "id": i, "lat": ll(*p)[0], "lon": ll(*p)[1], "tags": t})
    ring = MP_B + MP_A[1:]                   # Reihenfolge, in der ``extract`` die Teile verkettet
    els.append({"type": "relation", "id": 7, "tags": MP_TAGS, "members": [
        {"type": "way", "role": "outer", "geometry": geom(ring)},
        {"type": "way", "role": "inner", "geometry": geom(MP_IN)}]})
    keep = {"overview": lambda e: not (e["type"] == "way" and e["id"] in (22, 23, 3)
                                       or e["type"] == "node" and e["id"] in (7, 8)),
            "detail": lambda e: not (e["type"] == "way" and e["id"] in (3, 23)
                                     or e["type"] == "node" and e["id"] in (2, 3, 6, 7))}
    return [e for e in els if keep[profile](e)]


BBOX = hx.bbox_around(LAT0, LON0, 2000.0)


@pytest.fixture(scope="module")
def pbf(tmp_path_factory):
    p = tmp_path_factory.mktemp("pbf") / "mini.osm.pbf"
    write_pbf(p)
    return p


def dump(db):
    out = {}
    for t in ("buildings", "building_cells", "pois", "roads", "road_cells", "areas",
              "graph_nodes", "graph_edges"):
        out[t] = sorted(tuple(r) for r in db.con.execute(f"SELECT * FROM {t}"))
    return out


def test_extract_element_structure(pbf):
    els, stats = hx.extract([pbf], BBOX, "overview")
    by = {(e["type"], e["id"]): e for e in els}
    assert ("way", 3) not in by and ("way", 23) not in by      # Box bzw. Tag-Filter
    assert ("node", 7) not in by and ("node", 8) not in by
    assert by[("way", 1)]["tags"]["shop"] == "doityourself"
    assert len(by[("way", 1)]["geometry"]) == 5
    assert by[("node", 1)]["tags"] == {"entrance": "main"}
    rel = by[("relation", 7)]
    roles = sorted(m["role"] for m in rel["members"])
    assert roles == ["inner", "outer"]
    outer = next(m for m in rel["members"] if m["role"] == "outer")["geometry"]
    assert outer[0] == outer[-1] and len(outer) == 5
    assert stats["elements"] == len(els) and stats["peak_ram_mb"] >= 0


def test_overview_db_equals_overpass_path(pbf, tmp_path):
    els, _ = hx.extract([pbf], BBOX, "overview")
    a = OverviewDB.build(tmp_path / "a.sqlite", els, LAT0, LON0, 2000.0)
    b = OverviewDB.build(tmp_path / "b.sqlite", overpass_equivalent("overview"), LAT0, LON0, 2000.0)
    try:
        da, dbb = dump(a), dump(b)
        assert da["buildings"] and da["pois"] and da["roads"] and da["areas"]
        assert "r7" in {r[0] for r in da["buildings"]}
        assert da == dbb
        assert a.meta()["counts"] == b.meta()["counts"]
    finally:
        a.close()
        b.close()


def test_detail_parse_equals_overpass_path(pbf):
    box = hx.bbox_around(LAT0, LON0, 900.0)
    els, _ = hx.extract([pbf], box, "detail")
    got = oparse.parse({"elements": els}, LAT0, LON0)
    want = oparse.parse({"elements": overpass_equivalent("detail")}, LAT0, LON0)
    for k in ("buildings", "roads", "areas", "barriers", "trees", "pois", "entrances"):
        assert len(got[k]) == len(want[k]), k
    assert len(got["trees"]) == 1 and len(got["barriers"]) == 1 and len(got["entrances"]) == 1
    gb = sorted((b["id"], round(sum(p[0] for p in b["poly"]), 3)) for b in got["buildings"])
    wb = sorted((b["id"], round(sum(p[0] for p in b["poly"]), 3)) for b in want["buildings"])
    assert gb == wb


def test_multiple_files_dedupe_and_dir(pbf, tmp_path):
    d = tmp_path / "ext"
    d.mkdir()
    write_pbf(d / "a-latest.osm.pbf")
    write_pbf(d / "b-latest.osm.pbf")
    files = hx.list_pbf(d)
    assert [f.name for f in files] == ["a-latest.osm.pbf", "b-latest.osm.pbf"]
    one, _ = hx.extract(files[:1], BBOX)
    two, _ = hx.extract(files, BBOX)
    assert len(one) == len(two)
    with pytest.raises(FileNotFoundError):
        hx.list_pbf(tmp_path / "nope")


def test_cache_hit_needs_no_pbf_read(pbf, tmp_path, monkeypatch):
    els, st = hx.load_elements([pbf], BBOX, "overview", tmp_path / "c")
    assert st["cached"] is False
    monkeypatch.setattr(hx, "_read_one", lambda *a, **k: pytest.fail("PBF erneut gelesen"))
    els2, st2 = hx.load_elements([pbf], BBOX, "overview", tmp_path / "c")
    assert st2["cached"] is True and els2 == json.loads(json.dumps(els))
    other = hx.bbox_around(LAT0, LON0, 1000.0)
    monkeypatch.undo()
    _, st3 = hx.load_elements([pbf], other, "overview", tmp_path / "c")
    assert st3["cached"] is False


def test_cli_build_overview_with_extracts(pbf, tmp_path, monkeypatch):
    d = tmp_path / "loc"
    (d / "osm_extracts").mkdir(parents=True)
    write_pbf(d / "osm_extracts" / "x.osm.pbf")
    loc = d / "loc.json"
    loc.write_text(json.dumps({"lat": LAT0, "lon": LON0}), encoding="utf-8")
    assert hx.find_extracts(loc) == d / "osm_extracts"
    monkeypatch.setattr(ofetch, "overpass", lambda *a, **k: pytest.fail("Overpass benutzt"))
    cli.main(["build-overview", "--location", str(loc), "--radius-km", "2"])
    db = OverviewDB(d / "overview.sqlite")
    try:
        assert db.meta()["counts"]["buildings"] >= 3
        assert db.meta()["source"] == "extract"
    finally:
        db.close()
    # ohne Auszuege und ohne --overpass: klare Fehlermeldung
    loc2 = tmp_path / "loc2" / "loc.json"
    loc2.parent.mkdir()
    loc2.write_text(json.dumps({"lat": LAT0, "lon": LON0}), encoding="utf-8")
    with pytest.raises(SystemExit):
        cli.main(["build-overview", "--location", str(loc2)])


def test_detail_load_from_extracts(pbf, tmp_path):
    lat, lon, raw = ofetch.load({"lat": LAT0, "lon": LON0, "radius_m": 200}, tmp_path / "c",
                                extracts=pbf)
    assert (lat, lon) == (LAT0, LON0)
    assert any(e["type"] == "way" and e["id"] == 1 for e in raw["elements"])
