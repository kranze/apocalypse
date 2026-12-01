"""Wasserquellen aus OSM (#85). Alles synthetisch (fiktiver Ursprung), kein Netz: Extrakt-Filter,
Klassifikation, Export (water_sources[]), Weltgraph, Qualitaet/Verfuegbarkeit, Entnahme,
Aufbereitung, Krankheitsrisiko, Leichen-Haken, Klickoptionen, Uebersichtskarte."""
import math

import pytest

from proto.housesim import bodies as B
from proto.housesim import interact as IA
from proto.housesim import overview_api as OV
from proto.housesim import sim as simmod
from proto.housesim import water as W
from proto.housesim import world as hw
from proto.worldgen.hexworld import cells as hc
from proto.worldgen.hexworld import extract as EX
from proto.worldgen.hexworld.store import OverviewDB
from proto.worldgen.osmworld import water as OW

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


def synthetic():
    els = []
    wid = [1000]

    def way(tags, pts):
        wid[0] += 1
        els.append({"type": "way", "id": wid[0], "tags": tags, "geometry": geom(pts)})

    def node(i, tags, p):
        els.append({"type": "node", "id": i, "lat": ll(*p)[0], "lon": ll(*p)[1], "tags": tags})

    way({"highway": "residential"}, [(-500, 0), (500, 0)])
    way({"highway": "residential"}, [(0, -400), (0, 400)])
    way({"landuse": "residential"}, rect(-450, -350, 900, 700))
    for i, x in enumerate(range(-320, 321, 26)):
        way({"building": "house"}, rect(x, -26, 12, 10))
        way({"building": "house"}, rect(x, 14, 12, 10))
    way({"building": "retail", "shop": "supermarket"}, rect(-190, 30, 36, 24))
    way({"building": "yes"}, rect(-130, 30, 14, 12))
    node(7001, {"amenity": "pharmacy"}, (-123, 36))
    node(7002, {"shop": "supermarket"}, (-172, 42))
    # Wasser (nahe am Start): Handpumpe, elektrische Pumpe, Hydrant, Trinkwasser, Zierbrunnen,
    # Bach, Teich, Quelle, Wasserturm
    node(8001, {"man_made": "water_well", "pump": "manual"}, (6, 30))
    node(8002, {"man_made": "water_well", "pump": "powered"}, (-8, 33))
    node(8003, {"emergency": "fire_hydrant", "fire_hydrant:type": "pillar"}, (12, 34))
    node(8004, {"amenity": "drinking_water"}, (-14, 36))
    node(8005, {"amenity": "fountain"}, (18, 38))
    node(8006, {"natural": "spring"}, (-20, 40))
    node(8007, {"man_made": "water_tower"}, (30, 60))
    way({"waterway": "stream"}, [(-60, 70), (60, 70)])
    way({"natural": "water", "water": "pond"}, rect(40, 40, 12, 10) + [])
    return els


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("water")
    els = synthetic()
    db = OverviewDB.build(d / "ov.sqlite", els, LAT0, LON0, 2000)
    cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
    cw.ensure_ring(cw.start_cell(), 1)
    simmod.set_cell_world(cw)
    try:
        w = hw.build(SEED, cells=cw)
        yield {"cw": cw, "world": w, "db": db}
    finally:
        simmod.set_cell_world(None)


def mk(env, seed=SEED):
    s = simmod.Sim(seed, env["world"])
    s.inv.clear()
    return s


def give(s, item, qty=1):
    s.inv.append(s._stack(item, qty))
    s.ledger["source"][("lazy", item)] += qty


def src(env, typ, idx=0):
    ids = sorted(k for k, v in env["world"].water_sources.items() if v["type"] == typ)
    return env["world"].water_sources[ids[idx]]


def go(s, node):
    s.pos = node


# ------------------------------------------------------------------ Import
def test_extract_profiles_include_water_things():
    nd = EX.PROFILES["detail"][0]
    no = EX.PROFILES["overview"][0]
    for t in ({"emergency": "fire_hydrant"}, {"man_made": "water_well"}, {"natural": "spring"},
              {"amenity": "drinking_water"}, {"amenity": "fountain"},
              {"man_made": "water_tower"}, {"man_made": "pumping_station"},
              {"man_made": "water_works"}, {"man_made": "reservoir_covered"}):
        assert nd(t) and no(t), t
    wd, wo = EX.PROFILES["detail"][1], EX.PROFILES["overview"][1]
    assert wd({"waterway": "stream"}) and wo({"waterway": "ditch"})
    assert wd({"natural": "water", "water": "pond"}) and wo({"landuse": "reservoir"})
    assert wd({"man_made": "water_tower"}) and wo({"man_made": "reservoir_covered"})
    assert not nd({"man_made": "surveillance"})


def test_classify_point_line_area():
    assert OW.classify_point({"man_made": "water_well", "pump": "manual"}) == ("well", {"pump": "manual"})
    assert OW.classify_point({"man_made": "water_well"})[1]["pump"] == "none"
    assert OW.classify_point({"man_made": "water_well", "pump": "yes"})[1]["pump"] == "powered"
    assert OW.classify_point({"natural": "spring"})[0] == "spring"
    assert OW.classify_point({"amenity": "drinking_water", "drinking_water": "no"})[1] == \
        {"drinkable": False}
    assert OW.classify_point({"emergency": "fire_hydrant"})[1]["hydrant"] == "pillar"
    assert OW.classify_point({"man_made": "water_works"})[0] == "pumping_station"
    assert OW.classify_point({"shop": "bakery"}) is None
    assert OW.classify_line({"waterway": "ditch"})[0] == "stream"
    assert OW.classify_line({"waterway": "canal"})[0] == "river"
    assert OW.classify_area({"natural": "water", "water": "pond"}, 400.0)[0] == "pond"
    assert OW.classify_area({"natural": "water"}, 50000.0)[0] == "lake"
    assert OW.classify_area({"natural": "water", "water": "pool"}, 30.0) is None


def test_export_has_water_sources(env):
    cw = env["cw"]
    got = []
    for c in cw.materialized():
        ex = cw.export(c)
        assert isinstance(ex["water_sources"], list)
        for s in ex["water_sources"]:
            assert set(s) == {"id", "type", "x", "y", "props"}
            assert 0 <= s["x"] < ex["width"] and 0 <= s["y"] < ex["height"]
            got.append(s["type"])
    for t in ("well", "hydrant", "drinking_water", "fountain", "spring", "water_tower",
              "stream", "pond"):
        assert t in got, t
    wells = [s for c in cw.materialized() for s in cw.export(c)["water_sources"]
             if s["type"] == "well"]
    assert {s["props"]["pump"] for s in wells} == {"manual", "powered"}
    assert "name" not in str(got)


def test_each_source_in_one_cell(env):
    cw = env["cw"]
    ids = [(s["id"]) for c in cw.materialized() for s in cw.export(c)["water_sources"]]
    point_ids = [i for i in ids if "." not in i]
    # Punktquellen genau einmal; Flaechen/Linien je Zelle hoechstens einmal je Zelle+Id
    assert len({i for i in point_ids if i.startswith("n")}) == len([i for i in point_ids if i.startswith("n")])


# ------------------------------------------------------------------ Weltgraph
def test_world_has_water_nodes_and_infra(env):
    w = env["world"]
    types = {s["type"] for s in w.water_sources.values()}
    assert {"well", "hydrant", "drinking_water", "fountain", "spring", "stream", "pond"} <= types
    assert w.water_infra.get("water_tower") == 1
    for s in w.water_sources.values():
        n = w.nodes[s["node"]]
        assert n.water_source and n.kind == "outdoor" and w.route("outside", s["node"])
    assert not any(n.water_source for n in hw.build(42).nodes.values())      # Einzel-Ausschnitt: keine


# ------------------------------------------------------------------ Qualitaet / Verfuegbarkeit
def test_quality_by_type(env):
    s = mk(env)
    r = {t: W.risk(s, src(env, t)) for t in ("well", "spring", "drinking_water", "hydrant",
                                             "fountain", "stream", "pond")}
    assert r["spring"] < W.GOOD_BELOW and r["well"] < W.GOOD_BELOW
    assert r["drinking_water"] < W.GOOD_BELOW and r["hydrant"] < W.GOOD_BELOW
    assert W.GOOD_BELOW <= r["stream"] < W.MURKY_BELOW and W.GOOD_BELOW <= r["pond"] < W.MURKY_BELOW
    assert r["fountain"] >= W.GOOD_BELOW
    assert W.item_for_risk(r["well"]) == "water_good" and W.item_for_risk(r["stream"]) == "water_murky"


def test_fountain_turns_after_power_off(env):
    s = mk(env)
    f = src(env, "fountain")
    r0 = W.risk(s, f)
    s.t = (s.power_off_day + 4) * simmod.DAY
    assert W.risk(s, f) > r0 + 0.4
    assert W.item_for_risk(W.risk(s, f)) == "water_foul"


def test_availability_pump_hydrant_flowing(env):
    s = mk(env)
    manual = next(x for x in env["world"].water_sources.values()
                  if x["type"] == "well" and x["props"]["pump"] == "manual")
    powered = next(x for x in env["world"].water_sources.values()
                   if x["type"] == "well" and x["props"]["pump"] == "powered")
    hyd, dw, stream = src(env, "hydrant"), src(env, "drinking_water"), src(env, "stream")
    give(s, "hydrant_key")
    assert all(W.available(s, x)[0] for x in (manual, powered, hyd, dw, stream))
    s.t = (s.power_off_day + 0.5) * simmod.DAY
    assert W.available(s, manual)[0] and W.available(s, stream)[0]
    assert not W.available(s, powered)[0]                      # elektrische Pumpe: kein Strom
    s.t = (s.water_off_day + 0.1) * simmod.DAY                 # Netzdruck weg (Turm: etwas spaeter)
    s.t = (s.water_off_day + 2.0 + W.TOWER_BUFFER_DAYS) * simmod.DAY
    ok, why = W.available(s, hyd)
    assert not ok and "trocken" in why
    assert not W.available(s, dw)[0] and W.available(s, stream)[0]


def test_water_tower_delays_pressure_loss(env):
    s = mk(env)
    d = s.water_off_day - 0.5
    s.t = d * simmod.DAY
    assert W.network_pressure(s) > s.water_pressure()
    saved = env["world"].water_infra
    try:
        env["world"].water_infra = {}
        assert W.network_pressure(s) == pytest.approx(s.water_pressure())
        env["world"].water_infra = {"pumping_station": 1}
        s.t = (s.power_off_day + 0.2) * simmod.DAY
        assert W.network_pressure(s) == pytest.approx(min(s.water_pressure(), s.power()))
    finally:
        env["world"].water_infra = saved


def test_hydrant_needs_tool(env):
    s = mk(env)
    hyd = src(env, "hydrant")
    ok, why = W.available(s, hyd)
    assert not ok and "Standrohr" in why
    give(s, "crowbar")                                           # Hebelwerkzeug geht auch
    assert W.available(s, hyd)[0]


# ------------------------------------------------------------------ Entnahme
def test_draw_needs_vessel_and_books_ledger(env):
    s = mk(env)
    st = src(env, "stream")
    go(s, st["node"])
    r = W.draw(s, st["id"], 1)
    assert not r.ok and "Flaschen" in r.reason
    give(s, "empty_bottle", 2)
    r = W.draw(s, st["id"], 2)
    assert r.ok and r.info["item"] == "water_murky" and s.count("water_murky") == 2
    assert s.count("empty_bottle") == 0
    s.audit()
    assert s.ledger["source"][("water_src:stream", "water_murky")] == 2


def test_draw_only_at_the_place(env):
    s = mk(env)
    give(s, "empty_bottle")
    st = src(env, "stream")
    assert not W.draw(s, st["id"], 1).ok            # nicht am Ort


def test_draw_from_well_is_good_and_smell_fact(env):
    s = mk(env)
    wl = src(env, "well")
    go(s, wl["node"])
    give(s, "empty_bottle")
    r = W.draw(s, wl["id"], 1)
    assert r.ok and r.info["item"] == "water_good" and "klar" in r.info["smell"]
    st = src(env, "stream")
    go(s, st["node"])
    give(s, "empty_bottle")
    r = W.draw(s, st["id"], 1)
    assert "modrig" in r.info["smell"]


# ------------------------------------------------------------------ Aufbereitung + Krankheit
def drink_all(s, item, n):
    give(s, item, n)
    for _ in range(n):
        s.thirst = 0.1
        assert s.consume(item, 1).ok


def infections(env, item, runs=40):
    hit = 0
    for seed in range(runs):
        s = mk(env, seed)
        drink_all(s, item, 1)
        hit += bool(s.__dict__.get("illness"))
    return hit


def test_untreated_stream_water_makes_sick_boiled_does_not(env):
    assert infections(env, "water_murky") > 5
    assert infections(env, "water_foul") > infections(env, "water_murky")
    assert infections(env, "water_boiled") == 0
    assert infections(env, "water_good") <= 3


def test_boil_needs_heat_and_improves(env):
    s = mk(env)
    give(s, "water_murky", 2)
    r = W.treat(s, "boil", 2)
    assert not r.ok and "Wärmequelle" in r.reason
    give(s, "camping_stove")
    give(s, "gas_cartridge")
    r = W.treat(s, "boil", 2)
    assert r.ok and s.count("water_boiled") == 2 and s.count("water_murky") == 0
    assert s.count("gas_cartridge") == 0
    s.audit()
    assert W.ITEM_RISK["water_boiled"] < W.ITEM_RISK["water_murky"]


def test_filter_and_purify(env):
    s = mk(env)
    give(s, "water_foul", 2)
    assert not W.treat(s, "filter", 1).ok               # kein Filter
    give(s, "water_filter")
    assert W.treat(s, "filter", 1).ok and s.count("water_filtered") == 1
    assert W.ITEM_RISK["water_filtered"] < W.ITEM_RISK["water_foul"]
    assert not W.treat(s, "purify", 1).ok               # keine Tabletten
    give(s, "purification_tablets", 1)
    assert W.treat(s, "purify", 1).ok and s.count("water_purified") == 1
    assert s.count("purification_tablets") == 0
    s.audit()


def test_treat_skips_clean_water(env):
    s = mk(env)
    give(s, "water_boiled", 1)
    give(s, "camping_stove")
    give(s, "gas_cartridge")
    assert not W.treat(s, "boil", 1).ok


# ------------------------------------------------------------------ Leichen-Haken (#69)
def test_corpse_contaminates_open_sources_only(env):
    s = mk(env)
    st = src(env, "stream")
    dw = src(env, "drinking_water")
    pump = next(x for x in env["world"].water_sources.values()
                if x["type"] == "well" and x["props"]["pump"] == "manual")
    assert W.risk(s, st) < W.MURKY_BELOW
    s.objects["corpse:1"] = {"klasse": "corpse", "node": st["node"]}
    b = B.ensure_state(s)["corpse:1"]
    b["add"] = B.ADD_START[4] + 0.1
    b["stage"] = 5
    assert W.corpse_near(s, st) and W.risk(s, st) == 1.0
    assert "Verwesung" in W.smell(s, st)
    assert W.item_for_risk(W.risk(s, st)) == "water_foul"
    assert not W.corpse_near(s, dw) and not W.corpse_near(s, pump)


# ------------------------------------------------------------------ Aktionen / Klickoptionen
class FakeGame:
    def __init__(self):
        from proto.housesim import actions as ACT
        self.registry = ACT.ActionRegistry()


class FakeSess:
    def __init__(self, sim):
        self.sim, self.game = sim, FakeGame()
        self.layout = type("L", (), {"object_tile": staticmethod(lambda rid, node: (1, 1))})()

    def _corpses(self):
        return []

    def _pets(self):
        return []


def test_click_options_for_water_and_items(env):
    s = mk(env)
    sess = FakeSess(s)
    st = src(env, "stream")
    ref = ("water", f"water:{st['id']}")
    tg = IA.targets(sess)
    row = next(t for t in tg if t["ref"] == {"kind": "water", "id": ref[1]})
    assert row["name"].startswith("Bach") and row["state"] in ("läuft", "trüb", "sauber", "faulig")
    ids = [c.id for c in IA.candidates(sess, ref)]
    assert any("draw_water" in i for i in ids) and any(i.endswith("/drink") for i in ids)
    go(s, st["node"])
    give(s, "empty_bottle")
    ok, why, m = IA.check(sess, next(c for c in IA.candidates(sess, ref) if "draw_water" in c.id))
    assert ok, why
    # Aufbereitung als Optionen am Wasser-Gegenstand
    give(s, "water_murky")
    labels = {c.label for c in IA.candidates(sess, ("item", "water_murky"))}
    assert {"Wasser abkochen", "Wasser filtern", "Wasser entkeimen"} <= labels


def test_draw_action_runs_via_registry(env):
    from proto.housesim import actions as ACT
    s = mk(env)
    st = src(env, "stream")
    go(s, st["node"])
    give(s, "empty_bottle", 2)
    reg = ACT.ActionRegistry()
    res = ACT.run_action(s, reg.get("draw_water"), {"quelle": f"water:{st['id']}", "anzahl": 2})
    assert res.ok and s.count("water_murky") == 2
    assert any("modrig" in f for f in res.facts)
    assert not ACT.run_action(s, reg.get("draw_water"), {"quelle": "water:nope"}).ok


def test_click_on_water_tile_selects_water_node(env):
    w = env["world"]
    st = src(env, "stream")
    n = w.nodes[st["node"]]
    got = w.node_at_tile(n.pos[0] + 2, n.pos[1], cell=n.cell)
    assert got == n.id


# ------------------------------------------------------------------ Uebersichtskarte
def test_overview_water_types():
    assert OV.poi_type("water", {"emergency": "fire_hydrant"}) == "water:fire_hydrant"
    assert OV.poi_type("water", {"man_made": "water_well"}) == "water:water_well"
    assert OV.poi_type("water", {"natural": "spring"}) == "water:spring"
    assert OV.poi_type("water", {"amenity": "drinking_water"}) == "water:drinking_water"
    assert OV.poi_allowed(0, "water", "fire_hydrant")
    assert not OV.poi_allowed(1, "water", "fire_hydrant") and not OV.poi_allowed(2, "water", "fire_hydrant")
    assert OV.poi_allowed(2, "water", "water_tower")
    assert OV.area_kind("landuse", "reservoir") == "water"


def test_overview_db_keeps_hydrant_poi(env):
    rows = env["db"].con.execute("SELECT kind, tags FROM pois WHERE tags LIKE '%fire_hydrant%'").fetchall()
    assert rows and rows[0][0] == "water"
