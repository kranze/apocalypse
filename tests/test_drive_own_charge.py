"""Fahren Nacharbeit (#104): Garagen-/Carportautos fahrbar, Haushaltsauto mit Schluessel am Bund,
E-Auto laden (Wallbox, Ladesaeule, Netz, PV-Insel, Ledger), Klickziel ``vehicle``/``charger``.
Alles synthetisch (fiktiver Ursprung, kein Netz), deterministisch."""
import math
import shutil
from types import SimpleNamespace

import pytest

from proto.housesim import charge as CH
from proto.housesim import drive as DR
from proto.housesim import interact as IA
from proto.housesim import profile as PROF
from proto.housesim import pv as PV
from proto.housesim import savegame as SG
from proto.housesim import sim as simmod
from proto.housesim import world as hw
from proto.worldgen.hexworld import cells as hc
from proto.worldgen.hexworld.store import OverviewDB
from proto.worldgen.osmworld import charging as OCH

from test_hexworld_travel import LAT0, LON0, SEED, geom, ll, rect, synthetic

ROOF = {"power": "generator", "generator:source": "solar", "generator:place": "roof",
        "generator:output:electricity": "9.9 kW"}


def els_world():
    els = synthetic()
    wid = 5000
    for i in range(10):                              # Garagen am Strassenrand (je ein Layout mit Auto moeglich)
        wid += 1
        x = -300 + i * 40
        els.append({"type": "way", "id": wid, "tags": {"building": "garage"}, "geometry": geom(rect(x, -60, 7, 7))})
    for i in range(6):
        wid += 1
        els.append({"type": "way", "id": wid, "tags": {"building": "garage"}, "geometry": geom(rect(40 + i * 12, 60, 7, 7))})
    x, y = ll(-2, -21)
    els.append({"type": "node", "id": 9101, "lat": x, "lon": y, "tags": dict(ROOF)})
    # oeffentliche Ladesaeule + Wallbox am Haus (OSM)
    for nid, p, tags in ((9301, (60, 10), {"amenity": "charging_station", "capacity": "4",
                                          "socket:type2": "2", "socket:type2:output": "22 kW"}),
                         (9302, (-2, -21), {"amenity": "charging_station", "access": "private",
                                            "socket:type2": "1", "socket:type2:output": "11 kW"})):
        els.append({"type": "node", "id": nid, "lat": ll(*p)[0], "lon": ll(*p)[1], "tags": tags})
    return els


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    d = tmp_path_factory.mktemp("own104")
    els = els_world()
    db = OverviewDB.build(d / "ov.sqlite", els, LAT0, LON0, 2000)
    cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
    cw.ensure_ring(cw.start_cell(), 1)
    cw.store.close()
    return d


def open_world(d):
    els = els_world()
    db = OverviewDB(d / "ov.sqlite")
    cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
    cw.start_cell()
    simmod.set_cell_world(cw)
    return cw


@pytest.fixture()
def env(template, tmp_path):
    d = tmp_path / "w"
    shutil.copytree(template, d)
    cw = open_world(d)
    world = hw.build(SEED, cells=cw)
    sim = simmod.Sim(SEED, world=world)
    yield SimpleNamespace(cw=cw, world=world, sim=sim, dir=d, start=cw.start_cell())
    cw.store.close()
    simmod.set_cell_world(None)


def garage_cars(env):
    out = []
    for c in env.cw.materialized():
        for o in env.cw.export(c)["objects"]:
            if DR.is_garage_car(o):
                out.append((f"{c}:o{o['id']}", o))
    return out


def give(sim, item, qty=1):
    sim.personal.append(sim._stack(item, qty))
    sim.ledger["source"][("start", item)] += qty


def tc(day, hour):
    return day * 1440.0 + hour * 60.0


# ------------------------------------------------------------------ Generator
def test_export_has_chargers_only_where_osm_has_them(env):
    allc = [(c, ch) for cc in env.cw.materialized() for c in [cc] for ch in env.cw.export(cc).get("chargers", [])]
    assert len(allc) == 2
    kinds = sorted(ch["kind"] for _c, ch in allc)
    assert kinds == ["private", "public"]
    pub = next(ch for _c, ch in allc if ch["kind"] == "public")
    assert pub["kw"] == 22.0 and pub["sockets"] == 4
    priv = next(ch for _c, ch in allc if ch["kind"] == "private")
    assert priv["kw"] == 11.0 and priv["building"] is not None          # Wallbox am Haus
    assert "name" not in priv and "tags" not in priv                    # nur Zahlen/Typen
    # Zellen ohne Ladepunkte behalten den Export unveraendert (kein Schluessel)
    assert any("chargers" not in env.cw.export(c) for c in env.cw.materialized()) or len(env.cw.materialized()) == 1


def test_charger_parse_defaults_and_bounds():
    t = {"amenity": "charging_station"}
    assert OCH.is_charger(t) and not OCH.is_charger({"amenity": "fuel"})
    assert OCH._power_kw(t) is None and OCH._sockets(t) == 1
    assert OCH._power_kw({"socket:ccs:output": "150 kW"}) == 150.0
    assert OCH._power_kw({"socket:type2:output": "3,7 kW", "socket:chademo:output": "50 kW"}) == 50.0
    assert OCH._sockets({"capacity": "6"}) == 6


# ------------------------------------------------------------------ Garagenauto
def test_garage_cars_exist_and_have_deterministic_state(env):
    gc = garage_cars(env)
    assert gc, "kein Garagenauto in der synthetischen Welt"
    vid, o = gc[0]
    assert o.get("vehicle") is None                                     # Generator/Export unveraendert
    t1, v1 = DR.garage_vehicle(SEED, vid)
    t2, v2 = DR.garage_vehicle(SEED, vid)
    assert (t1, v1) == (t2, v2) and t1 in ("car", "car_electric")
    assert (v1["fuel"] is None) == (t1 == "car_electric")
    b = DR._base(env.sim, vid)
    assert b["vehicle"] == v1 and b["garage"] is True and b["type"] == t1
    assert DR.view(env.sim, vid)["drivable"]


def pick_garage(env, locked=None, level=0.2):
    own = set(DR.own_vehicles(env.sim))
    for vid, _o in garage_cars(env):
        if vid in own:
            continue
        v = DR._base(env.sim, vid)["vehicle"]
        lvl = v["fuel"] if v["fuel"] is not None else v["battery"]
        if (locked is None or v["locked"] == locked) and (lvl or 0) >= level:
            return vid
    pytest.skip("kein passendes Garagenauto")


def test_garage_car_is_driveable_and_leaves_the_garage(env):
    sim = env.sim
    vid = pick_garage(env, locked=False)
    o = DR._ov(sim, vid)
    o["flat"] = False
    o["wired"] = True
    sim.pos = sim.world.containers[vid].node                              # Figur steht in der Garage
    assert DR.enter(sim, vid)["ok"]
    ok, why = DR.ready(sim, vid)
    assert ok, why
    # Weltkoordinaten (nicht lokal): Mitte liegt in der Zelle, nahe der Garage
    mx, my = DR.center_m(sim, vid)
    assert math.isfinite(mx) and math.isfinite(my)
    cell = DR.split(vid)[0]
    ov = DR.overlay_export(sim, cell, env.cw.export(cell))
    vo = next(x for x in ov["objects"] if x["id"] == int(vid.rpartition(":o")[2]))
    assert vo["vehicle"]["locked"] is False and vo["type"] in ("car", "car_electric")


def test_garage_car_key_lies_in_a_house_not_in_the_garage(env):
    sim = env.sim
    found = 0
    for vid, _o in garage_cars(env):
        if vid in DR.own_vehicles(sim):
            continue
        cid = DR.assign_key_spot(sim, vid)
        if cid:
            found += 1
            node = sim.world.containers[cid].node
            bd = sim.world.nodes[node].bld
            assert bd is not None and sim.world.bld[bd]["type"] not in ("garage", "carport", "shed")
            assert cid not in sim.contents                                # noch ungeoeffnet: kein Schluessel erfunden
    assert found >= 1


def test_target_view_for_all_drivable_vehicles(env):
    sim = env.sim
    vid = pick_garage(env, level=0.0)
    tv = DR.target_view(sim, vid)
    assert tv and tv["drivable"] and tv["garage"] and tv["type"] in ("car", "car_electric")
    assert tv["level"] is not None and isinstance(tv["locked"], bool) and tv["unit"] in ("l", "kwh")
    # Strassenfahrzeug (aus #93) ebenso
    ex = env.cw.export(env.start)
    street = [o for o in ex["objects"] if o.get("vehicle") and o["type"] in DR.DRIVABLE]
    assert street
    sv = DR.target_view(sim, f"{env.start}:o{street[0]['id']}")
    assert sv and sv["drivable"] and not sv["garage"]


# ------------------------------------------------------------------ Eigenes Auto
def test_own_cars_depend_on_household_and_have_keys_on_the_ring(env):
    sim = env.sim
    own = DR.own_vehicles(sim)
    assert 1 <= len(own) <= 2                                            # ohne Profil: ein Auto
    for vid in own:
        assert DR.held_key(sim, vid) and sim.has_key_for("car")
        assert DR._base(sim, vid)["vehicle"]["locked"] is True           # verschlossen, Bund oeffnet
        assert DR.assign_key_spot(sim, vid) is None
    other = next(v for v, _o in garage_cars(env) if v not in own)
    assert not DR.held_key(sim, other)                                   # fremdes Auto: kein Schluessel
    assert DR.own_vehicles(sim) == own and DR.own_vehicle(sim) == own[0]


def test_own_car_starts_with_key_ring(env):
    sim = env.sim
    vid = DR.own_vehicles(sim)[0]
    sim.pos = sim.world.containers[vid].node
    DR._ov(sim, vid)["flat"] = False
    r = DR.enter(sim, vid)
    assert r["ok"], r
    ok, why = DR.ready(sim, vid)
    assert ok, why                                                       # Schluessel + Fuellstand > 0
    assert DR.view(sim, vid)["mine"] is True


def test_own_car_ev_share_rises_with_pv_and_is_deterministic():
    n_plain = sum(1 for i in range(400) if DR.random.Random(f"{i}|ownev|x").random() < DR.OWN_EV_P)
    n_pv = sum(1 for i in range(400) if DR.random.Random(f"{i}|ownev|x").random() < DR.OWN_EV_PV_P)
    assert 0.08 < n_plain / 400 < 0.25 and 0.4 < n_pv / 400 < 0.6


def test_household_size_and_no_car_households_follow_the_profile(env):
    sizes = {}
    for seed in range(60):
        sim = simmod.Sim(SEED, world=env.world)
        sim.seed = seed                                                  # nur die Zufallsquelle der Haushaltsautos
        sim.profile = SimpleNamespace(household=[object()] if seed % 2 else [], skills={})
        sizes.setdefault(bool(seed % 2), set()).add(len(DR.own_vehicles(sim)))
        assert DR.own_vehicles(sim) == DR.own_vehicles(sim)              # stabil
    assert sizes[True] == {0, 1, 2}                                      # Familie: bis zu zwei Autos
    assert sizes[False] <= {0, 1} and 1 in sizes[False]                  # Single: eins (selten keins)


def test_own_car_survives_save_and_load(env, tmp_path):
    sim = env.sim
    own = DR.own_vehicles(sim)
    d = DR.D(sim)
    assert d["owns"] == own and set(d["ownv"]) == set(own)
    again = simmod.Sim(SEED, world=env.world)
    again.__dict__["drive"] = {k: (dict(v) if isinstance(v, dict) else v) for k, v in d.items()}
    assert DR.own_vehicles(again) == own                                 # aus dem Zustand, nicht neu gewuerfelt


# ------------------------------------------------------------------ Laden
def ev_at_charger(env, kind):
    """Ein E-Auto direkt an den Ladepunkt stellen (Test-Setup ueber den Sim-Kern-Zustand)."""
    sim = env.sim
    chs = [c for cc in env.cw.materialized() for c in CH.in_cell(sim, cc) if c["kind"] == kind]
    assert chs, f"kein Ladepunkt {kind}"
    c = chs[0]
    # ein Garagenauto zum E-Auto machen und an den Ladepunkt versetzen
    vid = garage_cars(env)[0][0]
    ev = DR.D(sim).setdefault("ownv", {})
    DR.D(sim)["owns"] = [vid]
    DR.D(sim)["own_done"], DR.D(sim)["own"] = True, vid
    ev[vid] = {"type": "car_electric", "vehicle": {"fuel": None, "battery": 0.2, "tank_l": None,
                                                   "battery_kwh": 60.0, "locked": True, "key_in": False,
                                                   "doors_open": False, "scene": "own", "charge_cable": True}}
    o = DR._ov(sim, vid)
    ot = env.cw.export(c["cell"])["cell"]["origin_tile"]
    cw = env.cw
    base = DR._base(sim, vid)
    # Position am Ladepunkt (bewegt): Kacheln des Ladepunkts
    o["moved"] = {"cell": c["cell"], "x": c["tile"][0], "y": c["tile"][1], "w": base["w"], "h": base["h"], "angle": 0}
    del ot, cw
    return vid, c


def test_charge_from_grid_at_public_charger_books_ledger(env):
    sim = env.sim
    vid, c = ev_at_charger(env, "public")
    sim.t = tc(0, 10)
    assert CH.supply(sim, c) == "grid"
    lvl0 = DR._ov(sim, vid)["level"]
    t0 = sim.t
    r = CH.charge(sim, vid, c["id"], 0.8)
    assert r["ok"], r
    assert r["supply"] == "grid" and r["drawn_kwh"]["grid"] > 0 and r["drawn_kwh"]["pv"] == 0
    o = DR._ov(sim, vid)
    assert o["level"] == pytest.approx(0.8, abs=0.02) and o["level"] > lvl0
    # 60 kWh * 0,6 = 36 kWh bei <= 11 kW: mind. ~3 h, Zeit vergeht
    assert sim.t - t0 >= 180.0 and r["minutes"] == pytest.approx(sim.t - t0, abs=0.5)
    assert r["loss_kwh"] == pytest.approx(r["drawn_kwh"]["grid"] * (1 - CH.EFF), rel=0.05)
    DR.audit(sim)                                                        # Bilanz gruen
    led = DR.D(sim)["fuel"]
    assert any(k.startswith("kwh|grid|") for k in led["source"]) and any(k.startswith("kwh|charge_loss|") for k in led["sink"])


def test_charge_needs_range_battery_and_room(env):
    sim = env.sim
    vid, c = ev_at_charger(env, "public")
    sim.t = tc(0, 10)
    far = {"x": c["tile"][0] + 200, "y": c["tile"][1], "cell": c["cell"], "w": 7, "h": 18, "angle": 0}
    DR._ov(sim, vid)["moved"].update(far)
    assert "zu weit" in CH.charge(sim, vid, c["id"])["reason"]
    DR._ov(sim, vid)["moved"].update(x=c["tile"][0], y=c["tile"][1])
    DR._ov(sim, vid)["level"] = 1.0
    assert "voll" in CH.charge(sim, vid, c["id"])["reason"]
    street = next(o for o in env.cw.export(env.start)["objects"] if o.get("vehicle") and o["vehicle"]["fuel"] is not None)
    assert not CH.charge(sim, f"{env.start}:o{street['id']}", c["id"])["ok"]       # Verbrenner: kein Akku


def test_public_charger_is_dead_after_grid_failure(env):
    sim = env.sim
    vid, c = ev_at_charger(env, "public")
    sim.t = tc(int(sim.power_off_day) + 3, 12)
    assert CH.supply(sim, c) is None
    r = CH.charge(sim, vid, c["id"])
    assert not r["ok"] and "Strom" in r["reason"]
    assert DR._ov(sim, vid)["level"] == pytest.approx(0.2)               # nichts gebucht
    DR.audit(sim)


def pv_house_charger(env):
    sim = env.sim
    chs = [c for cc in env.cw.materialized() for c in CH.in_cell(sim, cc) if c["kind"] == "private"]
    c = chs[0]
    s = CH.system_of(sim, c)
    assert s is not None, "die Wallbox hat keine Solaranlage am Haus"
    return c, s


def test_ev_charges_at_home_wallbox_with_pv_after_grid_failure(env):
    sim = env.sim
    c, s = pv_house_charger(env)
    vid, _c = ev_at_charger(env, "private")
    assert _c["id"] == c["id"]
    s.update(kwp=9.9, battery_kwh=10.0, island_inverter=True, switch=True, tilt=30.0, az=180.0)
    st = PV._state(sim, s)
    st.update(island_inverter=True, switch=True)
    d = int(sim.power_off_day) + 3
    sim.t = tc(d, 9)
    st["soc"], st["t"] = 5.0, sim.t
    assert CH.supply(sim, c) == "island"
    t0 = sim.t
    r = CH.charge(sim, vid, c["id"], 0.6)
    assert r["ok"], r
    assert r["supply"] == "island" and r["drawn_kwh"]["grid"] == 0.0
    assert r["drawn_kwh"]["pv"] > 0                                      # Solarueberschuss laedt das Auto
    assert DR._ov(sim, vid)["level"] > 0.3 and sim.t > t0
    assert 0.0 <= st["soc"] <= 10.0 and st["t"] == sim.t                 # Speicher in Grenzen, Zeit nachgezogen
    DR.audit(sim)
    assert any(k.startswith("kwh|pv|") for k in DR.D(sim)["fuel"]["source"])


def test_home_battery_covers_the_car_at_night_down_to_reserve(env):
    sim = env.sim
    c, s = pv_house_charger(env)
    vid, _c = ev_at_charger(env, "private")
    s.update(battery_kwh=10.0)
    st = PV._state(sim, s)
    st.update(island_inverter=True, switch=True)
    d = int(sim.power_off_day) + 4
    sim.t = tc(d, 22)
    st["soc"], st["t"] = 9.0, sim.t
    r = CH.charge(sim, vid, c["id"], 1.0)
    assert r["ok"], r
    assert r["drawn_kwh"]["home_battery"] > 0 and r["drawn_kwh"]["grid"] == 0.0
    assert st["soc"] >= CH.RESERVE * 10.0 - 1e-6                         # Reserve bleibt fuers Haus
    assert r["partial"] is True                                          # Strom reicht nicht bis voll
    assert 0 < r["drawn_kwh"]["home_battery"] <= 9.0 * PV.ETA + 1e-6     # nie mehr als der Speicher hergibt
    DR.audit(sim)


def test_no_island_no_charge_at_home_after_failure(env):
    sim = env.sim
    c, s = pv_house_charger(env)
    vid, _c = ev_at_charger(env, "private")
    st = PV._state(sim, s)
    st.update(island_inverter=False, switch=False)
    sim.t = tc(int(sim.power_off_day) + 3, 12)
    assert CH.supply(sim, c) is None
    assert not CH.charge(sim, vid, c["id"])["ok"]


def test_charge_is_deterministic(env):
    sim = env.sim
    vid, c = ev_at_charger(env, "public")
    sim.t = tc(0, 8)
    a = CH.charge(sim, vid, c["id"], 0.7)
    assert a["ok"]
    sim2 = simmod.Sim(SEED, world=env.world)
    vid2, c2 = ev_at_charger(SimpleNamespace(cw=env.cw, sim=sim2), "public")
    sim2.t = tc(0, 8)
    b = CH.charge(sim2, vid2, c2["id"], 0.7)
    assert (a["minutes"], a["added_kwh"], a["drawn_kwh"]) == (b["minutes"], b["added_kwh"], b["drawn_kwh"])


def test_wallbox_at_start_house_with_ev_and_estimated_ones_are_deterministic(env):
    sim = env.sim
    ev_at_charger(env, "public")                                         # macht das Haushaltsauto zum E-Auto
    sb = (sim.world.meta or {}).get("start_building")
    key = (sim.world.home_cell, sb)
    cs = CH.in_cell(sim, sim.world.home_cell)
    assert [c for c in cs if c["building"] == key]                       # Starthaus hat eine Wallbox (hier: OSM)
    est = [c for cc in env.cw.materialized() for c in CH.in_cell(sim, cc) if c["source"] == "est"]
    assert all(c["kind"] == "wallbox" and c["kw"] == CH.WB_KW for c in est)
    assert [c["id"] for c in est] == [c["id"] for cc in env.cw.materialized()
                                      for c in CH.in_cell(sim, cc) if c["source"] == "est"]
    # Haeuser mit OSM-Ladepunkt bekommen keine zweite, geschaetzte Wallbox
    assert not [c for c in est if c["building"] == key]


def test_charger_is_a_click_target_and_vehicle_in_objects(env):
    sim = env.sim
    c = next(c for cc in env.cw.materialized() for c in CH.in_cell(sim, cc) if c["kind"] == "public")
    info = IA.info(SimpleNamespace(sim=sim, cell=c["cell"]), ("charger", c["id"]))
    assert info["name"] == "Ladesäule" and info["rect"][:2] == c["tile"] and info["cell"] == c["cell"]
    assert IA.candidates(SimpleNamespace(sim=sim, cell=c["cell"]), ("charger", c["id"])) == []


def test_api_objects_expose_vehicle_and_charger_and_charge_works(env, tmp_path):
    from fastapi.testclient import TestClient
    from proto.housesim import server as SRV
    s = SRV.Session(SEED, PROF.random_profile(SEED), "stub", "template", tmp_path / "log")
    app = SRV.create_app(SEED, "stub", "template", tmp_path / "log2", None)
    app.state.holder["session"] = s
    cl = TestClient(app)
    sim = s.sim
    # Strassenfahrzeug in der Startzelle: im Umkreis der Figur klickbar mit ``vehicle``
    ex = env.cw.export(env.start)
    street = [o for o in ex["objects"] if o.get("vehicle") and o["type"] in DR.DRIVABLE]
    o0 = street[0]
    vid = f"{env.start}:o{o0['id']}"
    s.cell, s.tile, s.frame, s.level = env.start, (o0["x"] - 2, o0["y"] + o0["h"] // 2), None, 0
    objs = cl.get("/api/objects").json()["objects"]
    veh = [o for o in objs if o["ref"]["id"] == vid]
    assert veh and veh[0]["vehicle"]["drivable"] is True and "level" in veh[0]["vehicle"]
    assert all(o["vehicle"]["drivable"] for o in objs if o.get("vehicle"))
    # E-Auto an der Ladesaeule: Ziel ``charger`` und Laden per API
    vid2, c = ev_at_charger(SimpleNamespace(cw=env.cw, sim=sim), "public")
    sim.t = tc(0, 10)
    s.cell, s.tile = c["cell"], (c["tile"][0] - 2, c["tile"][1])
    objs = cl.get("/api/objects").json()["objects"]
    ch = [o for o in objs if o["ref"]["kind"] == "charger"]
    assert ch and ch[0]["charger"]["power"] == "grid" and ch[0]["name"] == "Ladesäule"
    st = cl.get("/api/drive/chargers").json()
    assert st["chargers"] and st["chargers"][0]["in_reach"]
    r = cl.post("/api/drive/charge", json={"charger": c["id"], "to": 0.5}).json()
    assert r["ok"], r
    assert r["result"]["added_kwh"] > 5 and DR._ov(sim, vid2)["level"] == pytest.approx(0.5, abs=0.02)
    assert cl.post("/api/drive/charge", json={"charger": "x:y"}).status_code == 404
    sim.audit()
