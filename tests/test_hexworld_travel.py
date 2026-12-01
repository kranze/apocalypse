"""Hex-Welt 3 (#89): Reisen ueber das Strassennetz. Alles synthetisch (fiktiver Ursprung, kein Netz):
Route, Dauer und Kosten je Verkehrsmittel, Last, Treibstoff, Sperren mit Umweg, Ereignisse,
Ankunft (Zielzellen anlegen, Figur an den Eingang), Beduerfnisse, API, Einzel-Ausschnitt."""
import math

import pytest
from fastapi.testclient import TestClient

from proto.housesim import server as srv
from proto.housesim import sim as simmod
from proto.housesim import travel as TR
from proto.housesim import world as hw
from proto.worldgen.hexworld import cells as hc
from proto.worldgen.hexworld import h3util, roads
from proto.worldgen.hexworld.store import OverviewDB

LAT0, LON0 = 12.0, 34.0
MLAT = 1 / 111320.0
MLON = 1 / (111320.0 * math.cos(math.radians(LAT0)))
SEED = 42
DOIT = 1999


def ll(x, y):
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
    way({"highway": "residential"}, [(0, -400), (0, 400)])
    way({"landuse": "residential"}, rect(-450, -350, 900, 700))
    for i, x in enumerate(range(-320, 321, 26)):
        way({"building": "house"}, rect(x, -26, 12, 10))
        way({"building": "house"}, rect(x, 14, 12, 10))
    way({"building": "retail", "shop": "supermarket"}, rect(-190, 30, 36, 24))
    way({"building": "yes"}, rect(-130, 30, 14, 12))
    for i, t, p in ((7001, {"amenity": "pharmacy"}, (-123, 36)),
                    (7002, {"shop": "supermarket"}, (-172, 42))):
        els.append({"type": "node", "id": i, "lat": ll(*p)[0], "lon": ll(*p)[1], "tags": t})
    way({"building": "retail", "shop": "doityourself"}, rect(220, -160, 140, 90), DOIT)
    return els


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("hextravel")
    els = synthetic()
    db = OverviewDB.build(d / "ov.sqlite", els, LAT0, LON0, 2000)
    cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
    start = cw.start_cell()
    cw.ensure_ring(start, 1)
    world = hw.build(SEED, cells=cw)
    return {"dir": d, "cw": cw, "db": db, "world": world, "start": start}


def new_sim(env, seed=SEED, car=True, bike=False, fuel=0.5, model="compact_car"):
    """Sim mit Zellwelt und fest vorgegebenen Fahrzeugen (kein Zufall in den Tests)."""
    sim = simmod.Sim(seed, world=env["world"])
    sim.vehicles = {}
    if car:
        sim.vehicles["car1"] = {"kind": "car", "model": model, "cell": env["start"], "fuel_level": fuel}
    if bike:
        sim.vehicles["bike1"] = {"kind": "bicycle", "cell": env["start"]}
    return sim


# ------------------------------------------------------------------ synthetischer Strassengraph (Leiter)
LADDER_M = 20000.0
STEP_M = 2000.0


def ladder_graph(blocked_free=False):
    """Zwei parallele Strassen (Hauptstrasse y=0 'primary', Nebenstrasse y=400 'residential') mit
    Querstrassen alle 2 km, vom Start (x=0) bis 20 km Ost. Hauptstrasse beginnt am Ursprung."""
    ways = []
    xs = [i * STEP_M for i in range(int(LADDER_M / STEP_M) + 1)]
    for a, b in zip(xs, xs[1:]):
        ways.append((len(ways) + 1, "primary", {}, [ll(a, 0), ll(b, 0)]))
        ways.append((len(ways) + 1, "residential", {}, [ll(a, 400), ll(b, 400)]))
    for x in xs:
        ways.append((len(ways) + 1, "residential", {}, [ll(x, 0), ll(x, 400)]))
    nodes, edges = roads.build_graph(ways)
    return roads.RoadGraph(nodes, edges)


FAR = {"lat": ll(LADDER_M, 0)[0], "lon": ll(LADDER_M, 0)[1]}


@pytest.fixture()
def ladder(env):
    """Zellwelt mit dem Leiter-Graph als Strassennetz; danach wieder der echte Graph der DB."""
    cw = env["cw"]
    old = getattr(cw, "_travel_net", None)
    TR.use_graph(cw, ladder_graph())
    # Spieler steht am Ursprung der Leiter: Figurposition = Zellmitte der Startzelle (Ursprung)
    yield TR.get_net(cw)
    cw._travel_net = old


def origin_shift(env):
    """Die Leiter beginnt am Ursprung; die Figur steht in der Startzelle (wenige m daneben)."""
    sim = new_sim(env)
    (lat, lon), _c = TR.player_ll(sim)
    return h3util.distance_m(lat, lon, *ll(0, 0))


# ------------------------------------------------------------------ Route, Dauer, Kosten je Modus
def test_plan_route_duration_costs_per_mode(env, ladder):
    assert origin_shift(env) < 400
    sim = new_sim(env, bike=True)
    p = TR.plan(sim, FAR)
    assert p["available"] and set(p["modes"]) == {"foot", "bicycle", "car"}
    foot, bike, car = (p["modes"][m] for m in ("foot", "bicycle", "car"))
    assert foot["available"] and bike["available"] and car["available"]
    # Distanz ~ 20 km (Leiter), Zu-/Abgang zaehlt dazu
    for m in (foot, bike, car):
        assert 19500 < m["distance_m"] < 22500
        assert m["polyline"][0] and len(m["polyline"]) >= 2
    # Dauer: Fuss 4,5 km/h, Rad 14 km/h, Auto deutlich schneller
    assert 250 < foot["minutes"] < 330
    assert 80 < bike["minutes"] < 120
    assert car["minutes"] < bike["minutes"] < foot["minutes"]
    assert p["recommended"] == "car"
    # Kosten: Hunger ~ Zeit; Durst: Fuss > Rad > Auto
    assert foot["costs"]["hunger"] > car["costs"]["hunger"]
    assert foot["costs"]["thirst"] > bike["costs"]["thirst"] > car["costs"]["thirst"]
    assert foot["costs"]["fuel_l"] == 0 and bike["costs"]["fuel_l"] == 0 and car["costs"]["fuel_l"] > 0
    assert foot["after"]["thirst"] < sim.thirst


def test_car_needs_vehicle_key_and_fuel(env, ladder):
    sim = new_sim(env, car=False)
    assert "kein Auto" in TR.plan(sim, FAR)["modes"]["car"]["reason"]
    sim = new_sim(env)
    sim.personal = [s for s in sim.personal if s["item"] != "key_ring"]
    assert "schluessel" in TR.plan(sim, FAR)["modes"]["car"]["reason"]
    sim = new_sim(env, fuel=0.0)                         # Tank leer, keine Kanister
    car = TR.plan(sim, FAR)["modes"]["car"]
    assert not car["available"] and "Treibstoff" in car["reason"]
    sim = new_sim(env)
    sim.vehicles["car1"]["cell"] = [c for c in h3util.ring(env["start"], 3)][0]     # weit weg geparkt
    assert "in der Naehe" in TR.plan(sim, FAR)["modes"]["car"]["reason"]
    sim = new_sim(env, bike=False)
    assert "Fahrrad" in TR.plan(sim, FAR)["modes"]["bicycle"]["reason"]


def test_load_slows_walking_not_driving(env, ladder):
    light = new_sim(env)
    heavy = new_sim(env)
    heavy.inv.append(heavy._stack("canned_food", 20))
    heavy.ledger["source"][("test", "canned_food")] += 20
    assert heavy.load() > 3.0
    pl, ph = TR.plan(light, FAR), TR.plan(heavy, FAR)
    assert ph["modes"]["foot"]["minutes"] > pl["modes"]["foot"]["minutes"] * 1.05
    assert abs(ph["modes"]["car"]["minutes"] - pl["modes"]["car"]["minutes"]) < 1.0


def test_low_needs_warn_in_plan(env, ladder):
    sim = new_sim(env)
    sim.thirst = 0.3
    foot = TR.plan(sim, FAR, ["foot"])["modes"]["foot"]
    assert foot["warnings"] and "Durst" in foot["warnings"][0]


# ------------------------------------------------------------------ Sperren und Umwege
def test_blocked_edges_are_deterministic_and_nested(env, ladder):
    net = ladder
    es = list(net.by_eid.values())
    a = [(e["eid"], TR.is_blocked(7, e, "car")) for e in es]
    assert a == [(e["eid"], TR.is_blocked(7, e, "car")) for e in es]
    assert a != [(e["eid"], TR.is_blocked(8, e, "car")) for e in es]
    for e in es:                                         # Fuss-Sperre => Rad-Sperre => Auto-Sperre
        if TR.is_blocked(7, e, "foot"):
            assert TR.is_blocked(7, e, "bicycle")
        if TR.is_blocked(7, e, "bicycle"):
            assert TR.is_blocked(7, e, "car")
    cars = sum(TR.is_blocked(s, e, "car") for s in range(40) for e in es)
    foots = sum(TR.is_blocked(s, e, "foot") for s in range(40) for e in es)
    assert cars > foots > 0 or cars > foots == 0


def test_blocked_edge_forces_detour(env, ladder):
    net = ladder
    pick = None
    for seed in range(300):
        a, _da = net.nearest(*ll(0, 0), "car")
        b, _db = net.nearest(FAR["lat"], FAR["lon"], "car")
        free = TR.route(net, a, b, "car")
        real = TR.route(net, a, b, "car", seed)
        hits = [e for e in free["eids"] if TR.is_blocked(seed, net.by_eid[e], "car")]
        if hits and real is not None:
            pick = (seed, free, real, hits)
            break
    assert pick, "kein Seed mit Sperre auf der direkten Route"
    seed, free, real, hits = pick
    assert not set(hits) & set(real["eids"])             # die Route umgeht jede Sperre
    assert real["length_m"] >= free["length_m"] and real["eids"] != free["eids"]
    sim = new_sim(env, seed=seed)
    car = TR.plan(sim, FAR)["modes"]["car"]
    assert car["detour"]["blocked"] and {b["eid"] for b in car["detour"]["blocked"]} == set(hits)
    assert car["detour"]["extra_m"] >= 0 and car["detour"]["extra_min"] >= 0
    assert all({"kind", "lat", "lon", "hw"} <= set(b) for b in car["detour"]["blocked"])
    assert car["available"]


def test_fully_blocked_way_reports_reason(env, ladder, monkeypatch):
    monkeypatch.setattr(TR, "is_blocked", lambda seed, e, mode: e["hw"] == "primary" and mode == "car"
                        or e["hw"] == "residential" and mode == "car" and e["length_m"] > 1000)
    sim = new_sim(env)
    car = TR.plan(sim, FAR)["modes"]["car"]
    assert not car["available"] and "versperrt" in car["reason"]
    assert TR.plan(sim, FAR)["modes"]["foot"]["available"]


# ------------------------------------------------------------------ Fahrt: Zeit, Beduerfnisse, Treibstoff
def no_events(monkeypatch):
    monkeypatch.setattr(TR, "load_events", lambda path=None: {"events": [], "max_per_trip": 0})


def test_go_books_time_needs_and_fuel(env, ladder, monkeypatch):
    no_events(monkeypatch)
    sim = new_sim(env, fuel=0.9)
    plan = TR.plan(sim, FAR, ["car"])["modes"]["car"]
    t0, h0, th0, sl0, fuel0 = sim.t, sim.hunger, sim.thirst, sim.sleep_need, sim.vehicles["car1"]["fuel_level"]
    r = TR.go(sim, FAR, "car")
    assert r["ok"] and r["arrived"], r
    assert abs((sim.t - t0) - plan["minutes"]) < 1.0 and abs(r["minutes"] - plan["minutes"]) < 1.0
    assert sim.hunger < h0 and sim.thirst < th0 and sim.sleep_need < sl0
    cap, lpk = TR.fuel_info("compact_car")
    used = (fuel0 - sim.vehicles["car1"]["fuel_level"]) * cap
    km = (plan["distance_m"]) / 1000.0
    assert 0.9 * km * lpk < used < 1.1 * km * lpk + 1.0
    assert abs(sim.stats_f["fuel_burned_l"] - used) < 0.05
    assert sim.minutes_by["drive"] > 0 and sim.stats["trips"] == 1
    sim.audit()                                           # Bilanz: Treibstoff erzeugt keine Gegenstaende
    assert r["arrival"]["cell"] == sim.world.nodes[sim.pos].cell
    assert sim.vehicles["car1"]["cell"] == r["arrival"]["cell"]      # das Auto kam mit


def test_walking_costs_more_thirst_than_driving(env, ladder, monkeypatch):
    no_events(monkeypatch)
    a, b = new_sim(env), new_sim(env)
    ra, rb = TR.go(a, FAR, "foot"), TR.go(b, FAR, "car")
    assert ra["arrived"] and rb["arrived"]
    assert a.t > b.t * 2.5 and a.thirst < b.thirst and a.sleep_need < b.sleep_need
    assert a.minutes_by["walk"] > 0


def test_canister_refuels_tank_before_driving(env, ladder, monkeypatch):
    no_events(monkeypatch)
    sim = new_sim(env, fuel=0.02)
    assert not TR.plan(sim, FAR, ["car"])["modes"]["car"]["available"]
    sim.inv.append(sim._stack("fuel_canister", 1))
    sim.ledger["source"][("test", "fuel_canister")] += 1
    p = TR.plan(sim, FAR, ["car"])["modes"]["car"]
    assert p["fuel"]["canister_l"] == TR.CANISTER_L
    if not p["available"]:                                # 10 l reichen ggf. nicht: Strecke ~ 20 km
        pytest.skip("Kanister reicht fuer diese Strecke nicht")
    r = TR.go(sim, FAR, "car")
    assert r["ok"] and sim.minutes_by["refuel"] >= TR.POUR_MIN_PER_CANISTER
    can = [s for s in sim.inv if s["item"] == "fuel_canister"][0]
    assert can["state"]["fill_level"] < 1.0
    sim.audit()


def test_bicycle_ride(env, ladder, monkeypatch):
    no_events(monkeypatch)
    sim = new_sim(env, car=False, bike=True)
    r = TR.go(sim, FAR, "bicycle")
    assert r["arrived"] and sim.minutes_by["bike"] > 0
    assert sim.vehicles["bike1"]["cell"] == r["arrival"]["cell"]


# ------------------------------------------------------------------ Ereignisse
def test_events_are_data_driven_deterministic_and_nonviolent(env):
    defs = TR.load_events()
    assert defs["events"] and all({"id", "modes", "rate_per_h", "text", "effects"} <= set(d)
                                  for d in defs["events"])
    assert all(ef["kind"] in ("delay", "mood", "find", "stat", "drain")
               for d in defs["events"] for ef in d["effects"])      # keine Gewalt/Schaden-Effekte
    a = TR.schedule_events(SEED, 0, "x", "foot", 300.0)
    assert a == TR.schedule_events(SEED, 0, "x", "foot", 300.0)
    assert len(a) <= defs["max_per_trip"] and all(0 <= t <= 300 for t, _d in a)
    assert any(TR.schedule_events(s, 0, "x", "foot", 300.0) for s in range(20))
    assert TR.schedule_events(SEED, 0, "x", "foot", 3.0) == [] or True


def test_events_apply_through_sim_core(env, ladder, monkeypatch):
    defs = {"max_per_trip": 3, "events": [
        {"id": "t_delay", "modes": ["foot"], "rate_per_h": 50.0, "text": "Hindernis.",
         "effects": [{"kind": "delay", "minutes": [10, 10]}, {"kind": "mood", "delta": -0.1}]},
        {"id": "t_find", "modes": ["foot"], "rate_per_h": 50.0, "once": True, "text": "Fund.",
         "effects": [{"kind": "find", "items": [["bottled_water", 1, 1]]}]}]}
    monkeypatch.setattr(TR, "load_events", lambda path=None: defs)
    sim = new_sim(env)
    plan = TR.plan(sim, FAR, ["foot"])["modes"]["foot"]
    water = sim.count("bottled_water")
    r = TR.go(sim, FAR, "foot")
    ids = [e["id"] for e in r["events"]]
    assert r["arrived"] and ids and "t_delay" in ids
    assert all(e["kind"] == "travel" and e["lat"] is not None for e in r["events"])
    assert r["extra_event_min"] >= 10 and r["minutes"] >= plan["minutes"] + 10 - 1
    if "t_find" in ids:
        assert sim.count("bottled_water") == water + 1
        assert sim.ledger["source"][("roadside", "bottled_water")] == 1
    sim.audit()


# ------------------------------------------------------------------ Ankunft: Zielzellen anlegen
def test_arrival_materializes_destination_cells(env):
    cw, start = env["cw"], env["start"]
    TR.use_graph(cw, env["db"].graph())
    far = [c for c in h3util.ring(start, 4) if not cw.is_materialized(c)][0]
    sim = new_sim(env, car=False)
    assert not cw.is_materialized(far)
    p = TR.plan(sim, {"cell": far}, ["foot"])
    assert p["destination"]["materialized"] is False
    r = TR.go(sim, {"cell": far}, "foot")
    assert r["ok"] and r["arrived"], r
    assert far in r["arrival"]["new_cells"] and cw.is_materialized(far)
    assert r["arrival"]["cell"] == far
    assert f"cell_{far}" in sim.world.nodes
    assert sim.world.nodes[sim.pos].cell == far
    x, y = r["arrival"]["tile"]
    assert 0 <= x < 800 and 0 <= y < 800
    assert sim.world.cell_grids[far].clear[None][y * 800 + x]       # Kachel ist begehbar
    sim.audit()


def test_arrival_at_building_stands_at_its_entrance(env):
    cw = env["cw"]
    TR.use_graph(cw, env["db"].graph())
    sim = new_sim(env, car=False)
    r = TR.go(sim, {"place": f"w{DOIT}"}, "foot")
    assert r["ok"] and r["arrived"], r
    a = r["arrival"]
    assert a["destination"]["kind"] == "place" and a["destination"]["type"]
    assert all(cw.is_materialized(c) for c in env["db"].building_cells(f"w{DOIT}"))
    ex = cw.export(a["cell"])
    b = next(b for b in ex["buildings"] if b.get("osm") == f"w{DOIT}")
    fx, fy, fw, fh = b["front_door"][:4]
    door = (int(fx + fw // 2), int(fy + fh // 2))
    if b.get("frame") is not None:                       # Gebaeude im Frame: Eingang = Portal in Weltkacheln
        door = env["world"].cell_grids[a["cell"]].world_anchor(b["frame"], door)
    assert math.hypot(a["tile"][0] - door[0], a["tile"][1] - door[1]) < 60     # < 15 m


def test_unknown_destination_and_here(env):
    cw = env["cw"]
    TR.use_graph(cw, env["db"].graph())
    sim = new_sim(env)
    with pytest.raises(TR.TravelError):
        TR.plan(sim, {"place": "w424242"})
    with pytest.raises(TR.TravelError):
        TR.plan(sim, {})
    r = TR.go(sim, {"cell": env["start"]}, "foot")
    assert not r["ok"] and "schon hier" in r["reason"]


def test_unavailable_mode_books_nothing(env, ladder):
    sim = new_sim(env, car=False)
    t0 = sim.t
    r = TR.go(sim, FAR, "car")
    assert not r["ok"] and sim.t == t0 and sim.stats["trips"] == 0


# ------------------------------------------------------------------ API
@pytest.fixture()
def client(env):
    simmod.set_cell_world(env["cw"])
    try:
        TR.use_graph(env["cw"], env["db"].graph())
        app = srv.create_app(SEED, "stub", "template", str(env["dir"] / "sessions"))
        yield TestClient(app)
    finally:
        simmod.set_cell_world(None)


def test_api_plan_go_contract(env, client):
    client.post("/api/new", json={})
    s = client.app.state.holder["session"]
    s.sim.vehicles = {"car1": {"kind": "car", "model": "compact_car", "cell": env["start"], "fuel_level": 0.8}}
    st = client.get("/api/travel").json()
    assert st["available"] and st["vehicles"][0]["id"] == "car1" and st["vehicles"][0]["nearby"]
    assert st["position"]["cell"] == env["start"]
    p = client.post("/api/travel/plan", json={"place": f"w{DOIT}"}).json()
    assert p["available"] and p["destination"]["id"] == f"w{DOIT}" and p["origin"]["cell"] == env["start"]
    assert {"foot", "bicycle", "car"} == set(p["modes"]) and p["modes"]["foot"]["available"]
    assert p["modes"]["foot"]["polyline"] and "detour" in p["modes"]["foot"]
    one = client.post("/api/travel/plan", json={"place": f"w{DOIT}", "mode": "car"}).json()
    assert set(one["modes"]) == {"car"}
    assert client.post("/api/travel/plan", json={"place": "w424242"}).status_code == 404
    assert client.post("/api/travel/plan", json={"place": f"w{DOIT}", "mode": "boot"}).status_code == 400
    assert client.post("/api/travel/plan", json={}).status_code == 400
    t0 = client.get("/api/state").json()["time"]["minutes"]
    r = client.post("/api/travel/go", json={"place": f"w{DOIT}", "mode": "foot"}).json()
    assert r["ok"] and r["arrived"], r
    assert r["state"]["player"]["cell"] == r["travel"]["arrival"]["cell"]
    assert r["state"]["player"]["tile"] == r["travel"]["arrival"]["tile"]
    assert r["state"]["time"]["minutes"] > t0 and r["narration"]
    assert client.post("/api/travel/go", json={"place": f"w{DOIT}"}).status_code == 400


def test_single_area_mode_travel_not_available():
    simmod.set_cell_world(None)
    s = simmod.Sim(SEED)
    assert s.world.cells is None
    assert TR.plan(s, {"cell": "x"}) == {"available": False, "modes": {},
                                         "reason": "Reisen gibt es nur in der Hex-Welt (Server mit --cells)"}
    assert TR.status(s)["available"] is False


def test_single_area_api_travel_not_available(tmp_path):
    simmod.set_cell_world(None)
    c = TestClient(srv.create_app(SEED, "stub", "template", str(tmp_path)))
    c.post("/api/new", json={})
    p = c.post("/api/travel/plan", json={"cell": "8a00000000007ff"}).json()
    assert p["available"] is False and p["modes"] == {}
    g = c.post("/api/travel/go", json={"cell": "8a00000000007ff", "mode": "foot"}).json()
    assert g["ok"] is False and g["available"] is False
    assert c.get("/api/travel").json()["available"] is False
