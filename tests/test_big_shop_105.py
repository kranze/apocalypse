"""Grosse Laeden (#105): Zweck-Gebaeude werden nie verworfen, auch ohne Eingangsknoten und mit
unregelmaessigem Umriss; Supermarkt-Innenraum (Verkaufsraum, Kassen, Lager, Personalraum,
Zusatzlaeden, Ladetor); Sim-Knoten, Tueren und Behaelter; Gebaeude ueber mehrere Zellen genau einmal.
Alles synthetisch (fiktiver Ursprung), kein Netz."""
import random

import pytest

from proto.housesim import sim as simmod
from proto.housesim import world as hw
from proto.worldgen import dumps, generate
from proto.worldgen.generator import T
from proto.worldgen.hexworld import cells as hc
from proto.worldgen.hexworld.store import OverviewDB
from proto.worldgen.osmworld import layouts

from test_water_sources import LAT0, LON0, SEED, geom, ll, synthetic

BIG_ID = 777001
BIG_KEY = f"w{BIG_ID}"
# Treppenfoermiger Umriss ~4750 m2 (Fuellgrad ~0.66), ohne Eingangsknoten; Parkplatz suedlich
BIG_POLY = [(300, 40), (420, 40), (420, 65), (350, 65), (350, 100), (300, 100), (300, 40)]


def big_elements():
    els = synthetic()
    els.append({"type": "way", "id": BIG_ID, "geometry": geom(BIG_POLY),
                "tags": {"building": "retail", "shop": "supermarket"}})
    els.append({"type": "way", "id": 777002, "geometry": geom([(300, 105), (420, 105), (420, 130),
                                                                (300, 130), (300, 105)]),
                "tags": {"amenity": "parking"}})
    la, lo = ll(315, 80)
    els.append({"type": "node", "id": 777003, "lat": la, "lon": lo, "tags": {"shop": "chemist"}})
    return els


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("big105")
    els = big_elements()
    db = OverviewDB.build(d / "ov.sqlite", els, LAT0, LON0, 2000)
    cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
    cw.ensure_ring(cw.start_cell(), 1)
    touched = cw.materialize_building(BIG_KEY)
    near = db.con.execute("SELECT bid FROM pois WHERE pid='n7002'").fetchone()
    cw.materialize_building(near["bid"])               # naeheres Gebaeude: das grosse ist nicht "super"
    simmod.set_cell_world(cw)
    try:
        yield {"cw": cw, "world": hw.build(SEED, cells=cw), "touched": touched, "db": db}
    finally:
        simmod.set_cell_world(None)


def found(env):
    out = []
    for c in env["cw"].materialized():
        ex = env["cw"].export(c)
        for b in ex["buildings"]:
            if b.get("osm") == BIG_KEY:
                out.append((c, ex, b))
    return out


def test_big_building_spans_cells_and_appears_exactly_once(env):
    assert len(env["db"].building_cells(BIG_KEY)) >= 2
    got = found(env)
    assert len(got) == 1                                       # genau einmal (Eigentuemer-Zelle)
    c, ex, b = got[0]
    assert b["type"] == "supermarket"
    assert ex["osm_stats"].get("dropped_purpose", 0) == 0


def test_no_purpose_building_dropped_anywhere(env):
    for c in env["cw"].materialized():
        st = env["cw"].export(c)["osm_stats"]
        assert st.get("dropped_purpose", 0) == 0, (c, st)
        assert not any(k.startswith("dropped:kein_portal") for k in st)


def test_big_shop_without_entrance_is_walkable(env):
    _c, ex, b = found(env)[0]
    fr = ex["frames"][b["frame"]]
    assert fr["portals"], "mindestens ein Portal"
    rooms = {r["name"] for r in ex["rooms"] if r["building"] == b["id"]}
    assert {"Verkaufsraum", "Lager", "Personalraum"} <= rooms
    assert "Drogerie" in rooms                                 # weiterer Laden im selben Gebaeude
    kinds = [d[4] for d in b["doors"]]
    assert "front" in kinds
    objs = [o for o in ex["objects"] if o.get("building") == b["id"]]
    tags = {o["loot_tag"] for o in objs if o.get("loot_tag")}
    assert {"cash_register", "supermarket_shelf", "cooler"} <= tags


def test_supermarket_has_sim_nodes_doors_and_clickable_containers(env):
    w = env["world"]
    c, _ex, b = found(env)[0]
    key = (c, b["id"])
    assert key in w.bld, "Supermarkt wird Sim-Ort"
    bd = w.bld[key]
    assert len(bd["nodes"]) >= 5 and bd["containers"]
    assert w.route(bd["entrance"], bd["entry"]) is not None
    assert bd["lock"] in w.locks_init or bd["lock"] in w.foreign_locks
    if any(d[4] == "gate" for d in _ex["buildings"][[x["id"] for x in _ex["buildings"]].index(b["id"])]["doors"]):
        assert bd["gate_lock"] and w.locks_init[bd["gate_lock"]] == "locked"     # Ladetor
    tags = {w.containers[cid].tag for cid in bd["containers"]}
    assert {"cash_register", "supermarket_shelf"} <= tags
    # Behaelter sind lazy (Inhalt erst beim Oeffnen) und aus dem Katalog des Ortes "super"
    sim = simmod.Sim(SEED, w)
    shelf = next(cid for cid in bd["containers"] if w.containers[cid].tag == "supermarket_shelf")
    assert sim._generate(shelf) == simmod.Sim(SEED, w)._generate(shelf)       # deterministisch
    # alle Raeume vom Eingang aus erreichbar (Kasse, Regale, Lager, Personalraum)
    assert all(w.route(bd["entrance"], n) is not None for n in bd["nodes"])


def test_supermarket_layout_all_rooms_reachable_and_deterministic():
    from proto.worldgen import generator as g
    for seed in range(4):
        lb = layouts._valid(layouts.supermarket_big, random.Random(seed), T(40.0), T(28.0),
                            [("Drogerie", "pharmacy"), ("Friseur", "kiosk")], None)
        assert g.lb_valid(lb) or layouts.valid_relaxed(lb)
        kinds = [d[4] for d in lb.doors]
        assert kinds[0] == "front" and "gate" in kinds        # Ladetor als zweites Portal
        names = [r["name"] for r in lb.rooms]
        assert {"Verkaufsraum", "Lager", "Personalraum", "Anlieferung",
                "Drogerie", "Friseur"} <= set(names)
        a = layouts.supermarket_big(random.Random(seed), T(40.0), T(28.0))
        b = layouts.supermarket_big(random.Random(seed), T(40.0), T(28.0))
        assert [o["type"] for o in a.objs] == [o["type"] for o in b.objs]


def test_gen_source_still_byte_identical():
    import hashlib
    from tests.test_worldgen_rotation import BASELINE
    for seed, sha in BASELINE.items():
        assert hashlib.sha256(dumps(generate(seed)).encode()).hexdigest() == sha


def test_nearest_supermarket_is_walkable_and_lootable(env):
    """Der naechste Supermarkt (Rolle ``super``) ist ein echtes Gebaeude: Eingangsraum = Knoten
    ``super``, Behaelter im Verkaufsraum, Regal pluenderbar."""
    w = env["world"]
    assert not w.coarse_bld and "super" in w.nodes and w.nodes["super"].kind == "room"
    bd = next(b for b in w.bld.values() if b["zone"] == "super")
    s = simmod.Sim(SEED, w)
    s.inv.clear()
    s.pos = bd["entrance"]
    if s.locks.get(bd["lock"]) == "locked":
        s.locks[bd["lock"]] = "broken"
    assert s.move("super").ok and s.pos == "super"
    shelf = next(cid for cid in w.nodes["super"].containers
                 if w.containers[cid].tag == "supermarket_shelf")
    assert s.open(shelf).ok and s.contents[shelf]
    st = s.contents[shelf][0]
    assert s.take(st["item"], 1, shelf).ok
    s.audit()
