"""Fahrzeuge in der Hex-Welt (#93): Typen, Verteilung aus OSM-Kontext, keine Ueberlappung,
Strasse bleibt frei, Determinismus. Alles synthetisch (fiktiver Ursprung), kein Netz."""
import base64
import math
from collections import Counter

import pytest

from proto.housesim import catalog as CAT
from proto.housesim import items as IT
from proto.worldgen.data import TILE_M
from proto.worldgen.hexworld import cells as hc
from proto.worldgen.hexworld.store import OverviewDB
from proto.worldgen.osmworld import vehicles as V

LAT0, LON0 = 12.0, 34.0
MLAT = 1 / 111320.0
MLON = 1 / (111320.0 * math.cos(math.radians(LAT0)))
SEED = 42


def ll(x, y):
    return LAT0 - y * MLAT, LON0 + x * MLON


def geom(pts):
    return [{"lat": ll(*p)[0], "lon": ll(*p)[1]} for p in pts]


def rect(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]


# Strassen (Mittellinien, Meter) - fuer die Pruefung "Strasse bleibt frei"
ROADS = [
    [(-300, 0), (0, 0), (300, 0)],                 # Wohnstrasse, in (0, 0) T-Kreuzung
    [(0, 0), (0, -250)],
    [(-300, 120), (-200, 120), (300, 120)],         # Strasse mit parking:lane
    [(-300, -120), (-100, -120), (-100, -250)],     # Strasse mit Knick
    [(0, 0), (0, 200)],                             # Suedarm der Kreuzung (0, 0)
    [(-200, 60), (-200, 120), (-200, 230)],         # Servicestrasse am Parkplatz, kreuzt bei (-200, 120)
]


def synthetic():
    els, wid = [], [1000]

    def way(tags, pts):
        wid[0] += 1
        els.append({"type": "way", "id": wid[0], "tags": tags, "geometry": geom(pts)})

    way({"highway": "residential"}, ROADS[0])
    way({"highway": "residential"}, ROADS[1])
    way({"highway": "residential", "parking:lane:both": "parallel"}, ROADS[2])
    way({"highway": "residential"}, ROADS[3])
    way({"highway": "tertiary"}, ROADS[4])
    way({"highway": "service"}, ROADS[5])
    way({"landuse": "residential"}, rect(-450, -350, 900, 700))
    for i, x in enumerate(range(-280, 281, 26)):
        if abs(x) < 20:
            continue
        way({"building": "house"}, rect(x, -26, 12, 10))
        way({"building": "house"}, rect(x, 14, 12, 10))
        els.append({"type": "node", "id": 8000 + i, "lat": ll(x + 6, -16)[0], "lon": ll(x + 6, -16)[1],
                    "tags": {"entrance": "yes"}})
    way({"building": "retail", "shop": "supermarket"}, rect(-190, 20, 36, 24))
    els.append({"type": "node", "id": 7002, "lat": ll(-172, 30)[0], "lon": ll(-172, 30)[1],
                "tags": {"shop": "supermarket"}})
    way({"amenity": "parking"}, rect(-150, 60, 70, 40))                  # Parkplatz am Supermarkt
    way({"landuse": "farmyard"}, rect(60, 160, 60, 50))
    way({"building": "barn"}, rect(70, 170, 20, 12))
    way({"landuse": "construction"}, rect(-250, -200, 50, 40))
    way({"landuse": "industrial"}, rect(-250, 200, 80, 60))
    way({"building": "warehouse"}, rect(-240, 210, 30, 20))
    return els


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("veh")
    els = synthetic()
    db = OverviewDB.build(d / "ov.sqlite", els, LAT0, LON0, 2000)
    cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
    start = cw.start_cell()
    cw.ensure_ring(start, 2)
    exports = {c: cw.export(c) for c in cw.materialized()}
    return {"els": els, "db": db, "cw": cw, "ex": exports, "dir": d, "start": start}


def vehicles(ex):
    return [o for o in ex["objects"] if "vehicle" in o]


def all_vehicles(env):
    return [(c, o) for c, ex in sorted(env["ex"].items()) for o in vehicles(ex)]


def dec(s):
    return base64.b64decode(s)


def test_types_scenes_and_fields(env):
    allv = all_vehicles(env)
    types = Counter(o["type"] for _c, o in allv)
    for t in ("car", "car_electric", "van", "truck", "tractor", "farm_trailer", "excavator",
              "wheel_loader", "bicycle"):
        assert types[t] > 0, f"Typ {t} fehlt: {dict(types)}"
    scenes = Counter(o["vehicle"]["scene"] for _c, o in allv)
    assert scenes["street"] and scenes["lot"] and scenes["yard"] and scenes["site"]
    assert scenes["crash"] + scenes["flight"] >= 1
    for _c, o in allv:
        v, spec = o["vehicle"], V.VEHICLES[o["type"]]
        assert o["loot_tag"] == spec["tag"] and o["building"] == -1 and o.get("frame") is None
        assert o["size_m"] == [spec["w"], spec["l"]] and o["blocks"] == spec["blocks"]
        assert 0 <= o["angle"] < 360 and isinstance(o["angle"], int)
        assert isinstance(v["locked"], bool) and isinstance(v["doors_open"], bool)
        assert not (v["locked"] and v["key_in"])
        if spec["drive"] == "fuel":
            assert 0.0 <= v["fuel"] <= 1.0 and v["battery"] is None and v["tank_l"] == spec["cap"]
        elif spec["drive"] == "battery":
            assert 0.0 <= v["battery"] <= 1.0 and v["fuel"] is None and v["battery_kwh"] == spec["cap"]
        else:
            assert v["fuel"] is None and v["battery"] is None
        for c in o["contents"]:                      # nur Gegenstaende, die der Sim-Kern kennt
            assert c["item"] in IT.ITEMS and c["count"] >= 1
    # nach dem Ausbruch teils leer, teils gefuellt; teils verschlossen, teils offen
    fuel = [o["vehicle"]["fuel"] for _c, o in allv if o["vehicle"]["fuel"] is not None]
    assert any(f == 0.0 for f in fuel) and any(f > 0.0 for f in fuel)
    assert any(o["vehicle"]["locked"] for _c, o in allv) and any(not o["vehicle"]["locked"] for _c, o in allv)


def test_lots_use_stall_grid(env):
    lot = [(c, o) for c, o in all_vehicles(env) if o["vehicle"]["scene"] == "lot"]
    assert len(lot) >= 5
    for c in {c for c, _o in lot}:                       # Deckel je Zelle (ein Parkplatz kann ueber Zellen laufen)
        assert sum(1 for c2, _o in lot if c2 == c) <= V.LOT_CAP
    # Stellplatz-Raster am Rechteck-Parkplatz: Autos stehen quer zur Reihe (0/180 Grad), Abstand >= Stellplatzbreite
    assert {o["angle"] for _c, o in lot} <= {0, 180}


def test_no_overlap_and_inside_free_ground(env):
    for c, ex in env["ex"].items():
        n = ex["width"]
        gr, st = dec(ex["ground"]), dec(ex["struct"])
        leg = ex["legend"]["ground"]
        solid = {leg.index(k) for k in ("floor", "canopy", "carport", "roof", "void")}
        seen = {}
        for o in ex["objects"]:
            if o.get("frame") is not None or o["building"] not in (-1, None):
                continue
            for y in range(o["y"], o["y"] + o["h"]):
                for x in range(o["x"], o["x"] + o["w"]):
                    if "vehicle" in o:
                        assert gr[y * n + x] not in solid and not st[y * n + x], (c, o["id"])
                    key = (x, y)
                    if "vehicle" in o or key in seen:
                        assert key not in seen, f"Ueberlappung in {c}: {o['id']} / {seen[key]}"
                    seen[key] = o["id"]


def test_roads_stay_passable(env):
    """Auf der Mittellinie jeder Strasse liegt nie die Achsenbox eines Fahrzeugs."""
    cw = env["cw"]
    checked = 0
    for c, ex in env["ex"].items():
        ox, oy = ex["cell"]["origin_tile"]
        cover = set()
        for o in vehicles(ex):
            cover.update((x, y) for y in range(o["y"], o["y"] + o["h"]) for x in range(o["x"], o["x"] + o["w"]))
        for line in ROADS:
            for (x1, y1), (x2, y2) in zip(line, line[1:]):
                n = int(math.hypot(x2 - x1, y2 - y1) / 0.5) + 1
                for k in range(n + 1):
                    px, py = x1 + (x2 - x1) * k / n, y1 + (y2 - y1) * k / n
                    if cw.frame.cell_of_m(px, py) != c:
                        continue
                    t = (int(math.floor(px / TILE_M)) - ox, int(math.floor(py / TILE_M)) - oy)
                    checked += 1
                    assert t not in cover, f"Strassenmitte belegt in {c}: {t}"
    assert checked > 500


def test_deterministic_per_cell(env, tmp_path):
    cw = env["cw"]
    cw2 = hc.CellWorld(hc.ListSource(env["els"]), env["db"], hc.CellStore(tmp_path / "x.sqlite"),
                       SEED, LAT0, LON0)
    cw2.store.set_meta("start_cell", env["start"])
    busiest = max(env["ex"], key=lambda c: len(vehicles(env["ex"][c])))
    a = vehicles(env["ex"][busiest])
    b = vehicles(cw2.export(busiest))
    assert a and a == b


def test_stored_cell_roundtrip_keeps_fields(env):
    c = max(env["ex"], key=lambda c: len(vehicles(env["ex"][c])))
    assert vehicles(env["cw"].store.get(c)) == vehicles(env["ex"][c])


def test_gen_source_has_no_vehicles():
    from proto.worldgen import generate
    w = generate(7)
    assert not [o for o in w["objects"] if "vehicle" in o or "angle" in o]


def test_catalog_slots_and_sim_loot_tables():
    cat = CAT.get()
    for t in V.VEHICLE_TAGS:
        s = CAT.slot_of(t, "home")
        assert s is not None and s[0] in CAT.VEH_CAPS and s[2] is not None, t
        assert t in IT.LOOT and IT.LOOT[t], t
        assert all(i in IT.ITEMS for i, *_ in IT.LOOT[t])
    # Deckel: ein Fahrzeug ersetzt nie ein Lager
    for loc in CAT.VEH_CAPS:                       # eigene kleine Fundstellen (#95)
        assert CAT.MAX_STACKS[loc] <= 6 and CAT.RESOURCE_CAPS[loc]["kcal"] <= 150
        assert CAT.VEH_CAPS[loc]["qty"] <= 3 and CAT.DB_LOC[loc] in ("car_repair", "farm")
    assert cat is not None


def test_footprint_geometry():
    x, y, w, h, inner, box = V.footprint(100.0, 100.0, 0, 1.8, 4.5)
    assert (w, h) == (7, 18) and len(inner) == len(box)
    x, y, w, h, inner, box = V.footprint(100.0, 100.0, 90, 1.8, 4.5)
    assert (w, h) == (18, 7)
    x, y, w, h, inner, box = V.footprint(100.0, 100.0, 45, 1.8, 4.5)
    assert w == h and len(inner) < len(box)
    assert V.snap(3) == 0 and V.snap(92) == 90 and V.snap(40) == 40 and V.snap(358) == 0
    assert V.heading(1, 0) == 90.0 and V.heading(0, -1) == 0.0 and V.heading(0, 1) == 180.0
