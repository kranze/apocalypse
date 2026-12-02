"""Photovoltaik (#84): OSM-Tags -> Export (Dachanlagen, Freiflaechen), Ertrag aus dem Sonnenmodell,
Wolken/Schnee, Inselbetrieb nach Netzausfall, Nachruesten, Spielstand. Synthetisch (fiktiver Ursprung)."""
import math
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from proto.housesim import climate as CLIM
from proto.housesim import nature as NAT
from proto.housesim import profile as PROF
from proto.housesim import pv as PV
from proto.housesim import savegame as SG
from proto.housesim import server as SRV
from proto.housesim import sim as simmod
from proto.housesim import world as hw
from proto.worldgen.hexworld import cells as hc
from proto.worldgen.hexworld import extract as EX
from proto.worldgen.hexworld.store import OverviewDB
from proto.worldgen.osmworld import geo
from proto.worldgen.osmworld import pv as OPV

from test_water_sources import LAT0, LON0, SEED, geom, ll, rect, synthetic

ROOF_NODE = {"power": "generator", "generator:source": "solar", "generator:place": "roof",
             "generator:output:electricity": "9.9 kW"}
FIELD = {"power": "generator", "generator:source": "solar", "generator:output:electricity": "1.5 MW"}


def els_with_pv():
    els = synthetic()
    x, y = ll(-2, -21)                                    # Mitte eines Hauses der synthetischen Strasse
    els.append({"type": "node", "id": 9101, "lat": x, "lon": y, "tags": dict(ROOF_NODE)})
    els.append({"type": "way", "id": 9201, "tags": dict(FIELD), "geometry": geom(rect(-100, 80, 50, 30))})
    return els


# ------------------------------------------------------------------ reine Funktionen
def test_kwp_parse_and_extract_filter():
    assert OPV.parse_kwp({"generator:output:electricity": "9.9 kW"}) == 9.9
    assert OPV.parse_kwp({"generator:output:electricity": "5000 W"}) == 5.0
    assert OPV.parse_kwp({"generator:output:electricity": "1,2 MW"}) == 1200.0
    assert OPV.parse_kwp({"generator:output:electricity": "yes"}) is None
    assert OPV.parse_kwp({}) is None
    assert EX.PROFILES["detail"][1]({"generator:source": "solar"})
    assert EX.PROFILES["detail"][0]({"generator:source": "solar"})
    assert EX.PROFILES["overview"][1]({"generator:source": "solar"})
    assert EX.EXTRACT_VERSION >= 3


def test_roof_geometry_south_slope_inside_footprint():
    tile = lambda x, y: (400 + x / 0.25, 400 + y / 0.25)  # noqa: E731
    poly = [(0, 0), (12, 0), (12, 8), (0, 8)]
    arrays, tilt, az = OPV.roof_arrays(poly, {"building": "house"}, tile)
    assert abs(az - 180.0) < 1.0 and 25 <= tilt <= 40                  # Satteldach: Suedseite
    a = arrays[0]
    cx, cy = (a["x"] - 400) * 0.25, (a["y"] - 400) * 0.25
    assert cy > 4.0 and geo.point_in_poly(cx, cy, poly)                # Suedhaelfte (y waechst nach Sueden)
    hw_, hh = a["w"] * 0.125, a["h"] * 0.125
    assert a["cols"] >= 8 and a["rows"] >= 1
    assert geo.point_in_poly(cx - hw_, cy - hh, poly) and geo.point_in_poly(cx + hw_, cy + hh, poly)
    flat, tilt_f, az_f = OPV.roof_arrays(poly, {"building": "yes", "roof:shape": "flat"}, tile)
    assert tilt_f < 20 and az_f == 180.0
    small, *_ = OPV.roof_arrays(poly, dict(building="house", **{"roof:angle": "30"}), tile) or (None,)
    limited = OPV._limit_modules(arrays, 2.0)[0]
    assert limited["cols"] * limited["rows"] <= 6                      # 2 kWp ~ 5 Module


def test_field_rows_cover_polygon():
    tile = lambda x, y: (400 + x / 0.25, 400 + y / 0.25)  # noqa: E731
    poly = [(0, 0), (60, 0), (60, 40), (0, 40)]
    arr = OPV.field_arrays(poly, tile)
    assert len(arr) >= 4 and all(a["rows"] == 2 and a["ang"] == 0.0 for a in arr)
    for a in arr:
        x, y = (a["x"] - 400) * 0.25, (a["y"] - 400) * 0.25
        assert geo.point_in_poly(x, y, poly)


# ------------------------------------------------------------------ Ertragskurve
def tc(day, hour):
    """Spielzeit t (min) fuer Tag ``day`` (0 = Starttag) und Uhrzeit ``hour`` (h, Uhrzeit auf der Spieluhr)."""
    return day * 1440.0 + hour * 60.0 - CLIM._start_min()


def _stub(doy=172):
    return SimpleNamespace(seed=7, start_doy=doy, t=0.0)


@pytest.fixture
def clear(monkeypatch):
    NAT.reset_caches()
    monkeypatch.setattr(NAT, "weather_at", lambda sim, t: {"cloud": 0.0})
    monkeypatch.setattr(NAT, "ground_at", lambda sim, t: {"snow_cm": 0.0, "wet": 0.0})
    yield
    NAT.reset_caches()


def test_yield_curve_over_a_day(clear):
    s = _stub()
    curve = [PV.yield_w(s, tc(0, h), 10.0, 32.0, 180.0) for h in range(24)]
    assert curve[0] == 0.0 and curve[2] == 0.0 and curve[22] == 0.0 and curve[23] == 0.0   # Nacht
    peak = max(range(24), key=lambda h: curve[h])
    assert 11 <= peak <= 14                                                  # Maximum um Mittag
    assert 5500 < curve[peak] < 9500                                         # 10 kWp, Sommer: ~7 kW
    assert curve[8] < curve[peak] and curve[17] < curve[peak] and curve[8] > 0
    win = [PV.yield_w(_stub(355), tc(0, h), 10.0, 32.0, 180.0) for h in range(24)]
    assert max(win) < 0.6 * curve[peak]                                      # Winter: deutlich weniger


def test_orientation_matters(clear):
    s = _stub()
    t = tc(0, 12)
    south = PV.yield_w(s, t, 10.0, 32.0, 180.0)
    north = PV.yield_w(s, t, 10.0, 32.0, 0.0)
    assert north < 0.8 * south
    morning = tc(0, 9)
    assert PV.yield_w(s, morning, 10.0, 32.0, 90.0) > PV.yield_w(s, morning, 10.0, 32.0, 270.0)


def test_clouds_and_snow_reduce_yield(monkeypatch):
    s = _stub()
    t = tc(0, 12)
    NAT.reset_caches()
    monkeypatch.setattr(NAT, "ground_at", lambda sim, tt: {"snow_cm": 0.0, "wet": 0.0})
    monkeypatch.setattr(NAT, "weather_at", lambda sim, tt: {"cloud": 0.0})
    sunny = PV.yield_w(s, t, 10.0, 32.0, 180.0)
    monkeypatch.setattr(NAT, "weather_at", lambda sim, tt: {"cloud": 1.0})
    overcast = PV.yield_w(s, t, 10.0, 32.0, 180.0)
    assert 0 < overcast < 0.4 * sunny
    monkeypatch.setattr(NAT, "weather_at", lambda sim, tt: {"cloud": 0.0})
    monkeypatch.setattr(NAT, "ground_at", lambda sim, tt: {"snow_cm": 1.0, "wet": 0.0})
    half = PV.yield_w(s, t, 10.0, 32.0, 180.0)
    assert 0.3 * sunny < half < 0.7 * sunny and PV.snow_cover(s, t) == 0.5
    monkeypatch.setattr(NAT, "ground_at", lambda sim, tt: {"snow_cm": 5.0, "wet": 0.0})
    assert PV.yield_w(s, t, 10.0, 32.0, 180.0) == 0.0 and PV.snow_cover(s, t) == 1.0
    NAT.reset_caches()


# ------------------------------------------------------------------ Welt mit Anlagen
@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("pv84")
    els = els_with_pv()
    db = OverviewDB.build(d / "ov.sqlite", els, LAT0, LON0, 2000)
    cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
    cw.ensure_ring(cw.start_cell(), 1)
    simmod.set_cell_world(cw)
    try:
        yield {"cw": cw, "world": hw.build(SEED, cells=cw), "dir": d}
    finally:
        simmod.set_cell_world(None)


def test_export_has_roof_and_field_geometry(env):
    cw = env["cw"]
    roofs = [r for c in cw.materialized() for r in cw.export(c).get("pv", {}).get("roofs", [])]
    fields = [f for c in cw.materialized() for f in cw.export(c).get("pv", {}).get("fields", [])]
    osm = [r for r in roofs if r["source"] == "osm"]
    assert len(osm) == 1 and osm[0]["kwp"] == 9.9 and osm[0]["building"] is not None
    a = osm[0]["arrays"][0]
    assert a["cols"] * a["rows"] <= 25 and a["w"] > 0 and a["h"] > 0     # 9,9 kWp ~ 25 Module (begrenzt)
    assert {r["source"] for r in roofs} <= {"osm", "est", "sim"}
    assert fields and abs(sum(f["kwp"] for f in fields) - 1500.0) < 1.0  # Anteile der Zellen summieren sich
    assert all(ar["rows"] == 2 for f in fields for ar in f["arrays"])
    again = [r for c in cw.materialized() for r in cw.export(c).get("pv", {}).get("roofs", [])]
    assert again == roofs                                                # deterministisch


def test_world_registers_systems_and_fields(env):
    w = env["world"]
    assert w.pv_sys and w.pv_fields
    s = next(v for v in w.pv_sys.values() if v["source"] == "osm")
    assert s["kwp"] == 9.9 and 0 <= s["battery_kwh"] <= 18 and isinstance(s["island_inverter"], bool)
    again = hw.build(SEED, cells=env["cw"])
    assert again.pv_sys == w.pv_sys                                      # deterministisch


def _at_system(env):
    """Sim im Haus mit der OSM-Anlage (die liegt am Starthaus: Heimat-Knoten)."""
    w = env["world"]
    s = next(v for v in w.pv_sys.values() if v["source"] == "osm")
    sim = simmod.Sim(SEED, w)
    if (s["cell"], s["bid"]) in w.bld:
        sim.pos = w.bld[(s["cell"], s["bid"])]["entry"]
    assert PV.system_at(sim) is s
    return sim, s


def test_island_logic_after_grid_failure(env, clear):
    sim, s = _at_system(env)
    s.update(battery_kwh=10.0, island_inverter=False, switch=False)
    d = int(sim.power_off_day) + 3                                       # Netz seit Tagen weg
    sim.t = tc(0, 12)
    assert PV.status(sim, s)["grid"] is True and sim.power_ok()          # Netz da: normal
    sim.t = tc(d, 12)
    assert not sim.power_ok() and PV.status(sim, s)["w"] == 0            # kein Insel: Anlage aus, kein Strom
    st = PV._state(sim, s)
    st["switch"] = True                                                  # Speicher + Umschalter: Insel
    st["soc"], st["t"] = 0.0, sim.t
    assert PV.island_ready(s, st) and sim.power_ok()                     # Mittag: PV traegt das Haus
    assert PV.status(sim, s)["w"] > 1000
    sim.t = tc(d, 20)                                                    # Abend: Akku am Tag geladen
    assert PV.status(sim, s)["battery_pct"] > 0 and sim.power_ok()
    st["soc"], st["t"] = 0.0, tc(d + 1, 2)
    sim.t = tc(d + 1, 3)                                                 # Nacht, Akku leer
    assert PV.status(sim, s)["powered"] is False and not sim.power_ok()
    st["switch"], st["island_inverter"] = False, True                    # inselfaehiger Wechselrichter, kein Akku
    s["battery_kwh"] = 0.0
    sim.t = tc(d + 1, 12)
    assert sim.power_ok() and PV.status(sim, s)["battery_pct"] is None   # tagsueber direkter PV-Strom
    sim.t = tc(d + 1, 23.5)
    assert not sim.power_ok()                                            # nachts ohne Akku: dunkel


def test_battery_charges_from_surplus_and_stays_in_bounds(env, clear):
    sim, s = _at_system(env)
    s.update(battery_kwh=10.0, island_inverter=True, switch=False)
    d = int(sim.power_off_day) + 5
    sim.t = tc(d, 6)
    st = PV._state(sim, s)
    st["soc"], st["t"] = 0.0, sim.t
    sim.t = tc(d, 14)
    mid = PV.status(sim, s)["battery_pct"]
    assert 0 < mid <= 100
    sim.t = tc(d + 3, 14)
    assert 0 <= PV.status(sim, s)["battery_pct"] <= 100


def test_install_island_inverter_consumes_items(env):
    sim, s = _at_system(env)
    st = PV._state(sim, s)
    st["island_inverter"], st["switch"] = False, False
    ok, why = PV.install(sim, "island_inverter")
    assert not ok and "solar_inverter" in why
    for it in ("solar_inverter", "inverter_cable", "screwdriver"):
        sim.inv.append(sim._stack(it, 1))
        sim.ledger["source"][("lazy", it)] += 1
    t0 = sim.t
    ok, why = PV.install(sim, "island_inverter")
    assert ok and st["island_inverter"] and sim.t > t0
    assert sim.count("solar_inverter") == 0 and sim.count("inverter_cable") == 0
    assert sim.ledger["sink"][("consumed", "solar_inverter")] == 1
    sim.audit()
    ok, why = PV.install(sim, "island_inverter")
    assert not ok and "schon" in why


# ------------------------------------------------------------------ API und Spielstand
def test_state_and_objects_expose_pv(env):
    sim, s = _at_system(env)
    v = PV.state_view(sim)
    assert v["here"]["kwp"] == 9.9 and {"w", "battery_pct", "island", "grid"} <= set(v["here"])
    assert v["fields"] == []                              # Freiflaechen: nur die der eigenen Zelle
    f = next(iter(env["world"].pv_fields.values()))
    sim.pos = f"cell_{f['cell']}"
    v = PV.state_view(sim)
    assert v["here"] is None and v["fields"] and {"id", "kwp", "w"} <= set(v["fields"][0])


def test_pv_survives_save_and_load(tmp_path):
    d = tmp_path
    els = els_with_pv()
    db = OverviewDB.build(d / "ov.sqlite", els, LAT0, LON0, 2000)

    def open_cells():
        cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
        cw.start_cell()
        simmod.set_cell_world(cw)
        return cw

    cw = open_cells()
    cw.ensure_ring(cw.start_cell(), 1)
    try:
        store = SG.store_for(hw.build(SEED, cells=cw))
        s1 = SRV.Session(SEED, PROF.random_profile(SEED), "stub", "template", d / "log")
        w = s1.sim.world
        key = next(k for k, v in w.pv_sys.items() if v["source"] == "osm")
        sysd = w.pv_sys[key]
        s1.sim.pos = w.bld[(sysd["cell"], sysd["bid"])]["entry"] if (sysd["cell"], sysd["bid"]) in w.bld else s1.sim.pos
        st = PV._state(s1.sim, sysd)
        st.update(soc=3.25, island_inverter=True, switch=True)
        s1.sim.pv_state[key] = st
        SG.save(s1, store)
        h1 = SG.state_hash(s1)
        cw.store.close()
        simmod.set_cell_world(None)
        cw2 = open_cells()
        store2 = SG.store_for(hw.build(SEED, cells=cw2))
        app = SRV.create_app(SEED, "stub", "template", d / "log2", store2)
        s2 = app.state.holder["session"]
        assert s2 is not None and SG.state_hash(s2) == h1
        assert s2.sim.pv_state[key]["soc"] == 3.25 and s2.sim.pv_state[key]["island_inverter"] is True
        assert "pv" in TestClient(app).get("/api/state").json()
        cw2.store.close()
    finally:
        simmod.set_cell_world(None)
