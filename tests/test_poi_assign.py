"""Laeden/Betriebe aus OSM genau zuordnen (#86). Alles synthetisch (fiktiver Ursprung, kein Netz):
Knoten-POI im/am Gebaeude, Gebaeude mit zwei POIs, Typ-Abbildung, Fundorte, kein Supermarkt im
Ausschnitt (keine Umwidmung)."""
import math

import pytest

from proto.worldgen.hexworld import cells as hc
from proto.worldgen.hexworld.store import OverviewDB
from proto.worldgen.osmworld import classify, poiassign
from proto.worldgen.osmworld.build import generate_osm_from_raw

LAT0, LON0 = 12.0, 34.0
MLAT = 1 / 111320.0
MLON = 1 / (111320.0 * math.cos(math.radians(LAT0)))


def ll(x, y):
    return LAT0 - y * MLAT, LON0 + x * MLON


def geom(pts):
    return [{"lat": ll(*p)[0], "lon": ll(*p)[1]} for p in pts]


def rect(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]


class Area:
    def __init__(self):
        self.els, self.n = [], 1000

    def way(self, tags, pts):
        self.n += 1
        self.els.append({"type": "way", "id": self.n, "tags": tags, "geometry": geom(pts)})
        return f"w{self.n}"

    def node(self, tags, p):
        self.n += 1
        self.els.append({"type": "node", "id": self.n, "lat": ll(*p)[0], "lon": ll(*p)[1],
                         "tags": tags})
        return f"n{self.n}"


def base():
    a = Area()
    a.way({"highway": "residential"}, [(-300, 0), (300, 0)])
    a.way({"highway": "residential"}, [(-300, 120), (300, 120)])
    a.way({"highway": "residential"}, [(0, -200), (0, 300)])
    for i, x in enumerate(range(-78, 79, 26)):
        a.way({"building": "house"}, rect(x, -26, 12, 10))
        a.way({"building": "house"}, rect(x, 14, 12, 10))
    return a


def overview(a, tmp_path):
    return OverviewDB.build(tmp_path / "ov.sqlite", a.els, LAT0, LON0, 2000)


def bids(db):
    return {r["pid"]: r["bid"] for r in db.con.execute("SELECT pid, bid FROM pois")}


@pytest.fixture
def area():
    a = base()
    # Supermarkt nur als Knoten innerhalb eines Handelsgebaeudes
    a.inside_b = a.way({"building": "retail"}, rect(40, 40, 36, 24))
    a.inside_n = a.node({"shop": "supermarket"}, (58, 52))
    # Apotheke als Knoten knapp ausserhalb (10 m), daneben ein Wohnhaus naeher (3 m)
    a.near_b = a.way({"building": "yes"}, rect(-50, 40, 20, 14))
    a.near_n = a.node({"amenity": "pharmacy"}, (-20, 47))
    a.way({"building": "house"}, rect(-18, 44, 8, 8))
    # Gebaeude mit zwei POIs (Baeckerei, Schreinerei)
    a.two_b = a.way({"building": "commercial"}, rect(-90, 40, 30, 14))
    a.two_n1 = a.node({"shop": "bakery"}, (-80, 47))
    a.two_n2 = a.node({"craft": "carpenter"}, (-68, 47))
    # zu weit weg: bleibt einzelner POI
    a.far_n = a.node({"shop": "florist"}, (90, 100))
    return a


def test_node_assignment_rules(area, tmp_path):
    db = overview(area, tmp_path)
    b = bids(db)
    assert b[area.inside_n] == area.inside_b                  # Punkt im Polygon
    assert b[area.near_n] == area.near_b                      # <= 25 m, Handelsgebaeude bevorzugt
    assert b[area.two_n1] == b[area.two_n2] == area.two_b     # zwei POIs, ein Gebaeude
    assert b[area.far_n] is None                              # bleibt Einzelpunkt
    assert {p["pid"] for p in db.pois_of_building(area.two_b)} == {area.two_n1, area.two_n2}


def test_assign_is_idempotent_migration(area, tmp_path):
    db = overview(area, tmp_path)
    db.con.execute("UPDATE pois SET bid=NULL WHERE pid LIKE 'n%'")     # "alte" DB
    r = db.assign_node_pois()
    assert r["assigned"] == 4 and r["nodes"] == 5
    assert db.assign_node_pois()["assigned"] == 0


def test_poiassign_pick_rules():
    sq = lambda x, y, s: [(x, y), (x + s, y), (x + s, y + s), (x, y + s)]  # noqa: E731
    c = [("a", sq(0, 0, 10), "house", 100.0), ("b", sq(30, 0, 10), "retail", 100.0),
         ("c", sq(0, 5, 3), "yes", 9.0)]
    assert poiassign.pick((1, 6), c) == "c"                   # innerstes Gebaeude
    assert poiassign.pick((20, 5), c) == "b"                  # Wohnhaus nimmt keine Nachbar-POIs
    assert poiassign.pick((300, 5), c) is None


def test_type_mapping():
    pt = lambda t: classify.poi_type(t)[0]  # noqa: E731
    assert pt({"shop": "supermarket"}) == "supermarket"
    assert pt({"shop": "butcher"}) == "bakery"
    assert pt({"craft": "carpenter"}) == "metal_works"
    assert pt({"craft": "car_repair"}) == "car_repair"
    assert pt({"amenity": "fuel"}) == "gas_station"
    assert pt({"office": "lawyer"}) == "public"
    assert pt({"amenity": "bench"}) is None
    assert classify.poi_location({"shop": "butcher"}) == "butcher"
    assert classify.poi_location({"amenity": "doctors"}) == "doctors_office"
    assert classify.poi_location({"shop": "supermarket"}) == "supermarket"
    assert classify.poi_location({"office": "lawyer"}) == "office"


def test_locations_in_canon():
    from tools.objdb import build_schema as bs
    used = set(classify.LOCATION_OF_TYPE.values()) | set(classify.LOCATION_OF_OSM.values())
    assert used <= set(bs.LOCATIONS)


def test_classify_multi_unit_and_tags():
    st = classify.new_stats()
    r = classify.classify({"building": "yes"}, 200, 10, 20,
                          [{"shop": "bakery"}, {"shop": "supermarket"}], None, st)
    assert r["type"] == "supermarket" and r["units"] == ["bakery", "supermarket"]
    assert classify.classify({"building": "yes", "craft": "carpenter"}, 120, 8, 15, [], None,
                             st)["type"] == "metal_works"


def test_detail_generator_uses_node_poi(area, tmp_path):
    """Detail-Generator: Knoten-Supermarkt im Handelsgebaeude wird Supermarkt-Gebaeude mit Regalen."""
    wd = generate_osm_from_raw({"elements": area.els}, LAT0, LON0, 200, 42)
    types = [b["type"] for b in wd["buildings"]]
    assert "supermarket" in types and "pharmacy" in types
    assert any(b["type"] == "metal_works" for b in wd["buildings"]) or "bakery" in types
    sup = next(b for b in wd["buildings"] if b["type"] == "supermarket")
    assert any(o["building"] == sup["id"] and o["loot_tag"] for o in wd["objects"])
    assert "role_reassigned:supermarket" not in wd["osm_stats"]


def test_cells_path_node_supermarket(area, tmp_path):
    """Zell-Pfad ueber Uebersichts-DB: gleiche Zuordnung, Supermarkt hat Innenraum und Regal."""
    db = overview(area, tmp_path)
    cw = hc.CellWorld(hc.OverviewSource(db), db, hc.CellStore(tmp_path / "w.sqlite"), 42, LAT0, LON0)
    pl = cw.find_places("supermarket", cw.start_cell())
    assert pl and pl[0]["id"] == area.inside_b
    cw.materialize_place(pl[0]["id"])
    found = [b for c in cw.materialized() for b in cw.export(c)["buildings"]
             if b.get("osm") == area.inside_b]
    assert found and found[0]["type"] == "supermarket"
    ex = next(cw.export(c) for c in cw.materialized()
              if any(b.get("osm") == area.inside_b for b in cw.export(c)["buildings"]))
    assert any(o["building"] == found[0]["id"] and o["loot_tag"] for o in ex["objects"])


def test_no_supermarket_no_relabel(tmp_path):
    """Kein Supermarkt im Ausschnitt: kein Gebaeude wird umgewidmet, find_places leer."""
    a = base()
    a.way({"building": "retail"}, rect(40, 40, 36, 24))
    a.way({"building": "yes"}, rect(-50, 40, 20, 14))
    wd = generate_osm_from_raw({"elements": a.els}, LAT0, LON0, 200, 42)
    assert "supermarket" not in {b["type"] for b in wd["buildings"]}
    assert not any(k.startswith("role_reassigned") for k in wd["osm_stats"])
    db = overview(a, tmp_path)
    cw = hc.CellWorld(hc.OverviewSource(db), db, hc.CellStore(tmp_path / "w.sqlite"), 42, LAT0, LON0)
    assert cw.find_places("supermarket", cw.start_cell()) == []


def test_find_places_on_old_db_without_assignment(area, tmp_path):
    """Alte Uebersichts-DB (Knoten ohne bid): find_places nutzt dieselbe Regel."""
    db = overview(area, tmp_path)
    db.con.execute("UPDATE pois SET bid=NULL WHERE pid LIKE 'n%'")
    cw = hc.CellWorld(hc.OverviewSource(db), db, hc.CellStore(tmp_path / "w.sqlite"), 42, LAT0, LON0)
    assert cw.find_places("supermarket", cw.start_cell())[0]["id"] == area.inside_b
    assert cw.find_places("pharmacy", cw.start_cell())[0]["id"] == area.near_b
