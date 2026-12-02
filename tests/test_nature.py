"""Zeit & Natur (#96): Sonnenstand, Wetter, Schattengeometrie. Synthetisch, ohne Ortsbezug."""
import math
from types import SimpleNamespace

from proto.housesim import nature as N

LAT, LON, TZ = 48.0, 11.0, 1.0       # generischer mitteleuropaeischer Testwert


def _noon(doy):
    """(Uhrzeit des Sonnenhoechststands in min, Azimut, Hoehe) per Minutenraster."""
    m = max(range(0, 1440), key=lambda x: N.solar_position(LAT, LON, TZ, doy, x)[1])
    az, el = N.solar_position(LAT, LON, TZ, doy, m)
    return m, az, el


def test_solar_noon_elevation_matches_references():
    # Hoehe im Kulminationspunkt = 90 - Breite + Deklination (astronomische Referenz, +-0,5 Grad)
    for doy, ref in ((172, 90 - 48 + 23.44), (355, 90 - 48 - 23.44), (80, 90 - 48 + 0.0), (266, 42.0)):
        m, az, el = _noon(doy)
        assert abs(el - ref) < 0.5, (doy, el, ref)
        assert abs(az - 180.0) < 1.5                      # Kulmination im Sueden
        assert 11 * 60 + 30 < m < 13 * 60                 # Mittag nahe 12 Uhr Zonenzeit (11 Grad O, UTC+1)


def test_azimuth_sweeps_east_to_west():
    azs = [N.solar_position(LAT, LON, TZ, 172, h * 60)[0] for h in (8, 10, 12, 14, 16)]
    assert azs[0] < 120 and azs[1] < azs[2] < azs[3] < azs[4] and azs[4] > 240


def test_sunrise_sunset_day_length():
    sr, ss = N.sun_times(LAT, LON, TZ, 172)
    assert abs((ss - sr) / 60 - 16.1) < 0.2
    sr2, ss2 = N.sun_times(LAT, LON, TZ, 355)
    assert abs((ss2 - sr2) / 60 - 8.2) < 0.2
    assert N.sun_times(80.0, LON, TZ, 172) == (None, None)       # Polartag
    # Hoehe am Aufgang ~ -0,83 Grad (Refraktion/Scheibenradius)
    assert abs(N.solar_position(LAT, LON, TZ, 172, sr)[1] + 0.83) < 0.5


def test_date_parsing():
    assert N.parse_date("05-15") == 135 and N.parse_date("2031-01-01") == 1
    assert N.month_day(135) == (5, 15) and N.month_day(366) == (1, 1)


def _stub(seed=7, doy=135):
    return SimpleNamespace(seed=seed, start_doy=doy, t=0.0)


def test_weather_deterministic_per_seed():
    N.reset_caches()
    a = [N.weather_at(_stub(7), t * 37.0) for t in range(60)]
    N.reset_caches()
    b = [N.weather_at(_stub(7), t * 37.0) for t in range(60)]
    c = [N.weather_at(_stub(8), t * 37.0) for t in range(60)]
    assert a == b and a != c


def test_weather_seasonal_plausibility():
    def run(doy):
        s = _stub(3, doy)
        return [N.weather_at(s, m * 20.0) for m in range(0, 72 * 3 * 4)]
    winter = [w for d in (10, 25, 40) for w in run(d)]
    summer = [w for d in (180, 200, 220) for w in run(d)]
    assert not any(w["kind"] in ("snow", "frost") for w in summer)
    assert any(w["kind"] == "snow" for w in winter)
    assert not any(w["kind"] == "thunder" for w in winter)
    assert any(w["kind"] == "thunder" for w in summer)

    def avg(ws):
        return sum(w["temp_c"] for w in ws) / len(ws)
    assert avg(summer) - avg(winter) > 12
    for w in winter + summer:
        assert 0.0 <= w["cloud"] <= 1.0 and w["wind_ms"] >= 0 and 0 <= w["wind_dir"] <= 360
        assert w["precip_mm_h"] >= 0
        if w["kind"] == "snow":
            assert w["temp_c"] <= 1.5
    # PV-Faktor sinkt mit Bewoelkung; Schnee zaehlt nicht als Regenernte
    assert N.pv_factor(0.0) == 1.0 and N.pv_factor(1.0) < 0.3
    assert N.rain_collect_l_m2_h({"precip_mm_h": 2.0, "precip_kind": "snow"}) == 0.0
    assert N.rain_collect_l_m2_h({"precip_mm_h": 2.0, "precip_kind": "rain"}) == 2.0


def test_snow_slows_walking():
    winter = _stub(3, 10)
    fs = [N.walk_factor(winter, m * 60.0) for m in range(0, 24 * 60 * 10, 180)]
    assert max(fs) > 1.2 and min(fs) >= 1.0
    assert N.walk_factor(_stub(3, 200), 0.0) < 1.1


def _snow_series(doy, seeds=range(20), days=28):
    out = []
    for seed in seeds:
        N.reset_caches()
        s = _stub(seed, doy)
        out.append([N.ground_at(s, d * 1440.0 + 540)["snow_cm"] for d in range(days)])
    return out


def test_snow_depth_plausible_lowland_winter():
    # Tieflage Mitteleuropa: Mitte Januar typisch 0-15 cm, selten > 30 cm (Issue #103)
    for doy, cap_day0, cap_max in ((15, 15.0, 35.0), (46, 15.0, 30.0), (74, 8.0, 15.0)):
        runs = _snow_series(doy)
        assert max(r[0] for r in runs) <= cap_day0, (doy, max(r[0] for r in runs))
        assert max(max(r) for r in runs) <= cap_max, (doy, max(max(r) for r in runs))
        assert all(v >= 0.0 for r in runs for v in r)
    jan = _snow_series(15)
    assert any(max(r) > 3.0 for r in jan)                 # Schnee kommt vor (kein totes Modell)
    assert sorted(r[0] for r in jan)[len(jan) // 2] <= 10.0   # Median am Starttag niedrig
    N.reset_caches()
    assert N.ground_at(_stub(3, 200), 0.0)["snow_cm"] == 0.0   # Sommer: nie Schnee


def test_snow_deterministic_and_order_independent():
    N.reset_caches()
    s = _stub(11, 15)
    a = [N.ground_at(s, d * 1440.0)["snow_cm"] for d in range(12)]
    N.reset_caches()
    b = [N.ground_at(s, d * 1440.0)["snow_cm"] for d in reversed(range(12))][::-1]
    assert a == b


def test_snow_melts_during_thaw(monkeypatch):
    # synthetisches Wetter: 2 Tage Schneefall bei -3 Grad (ab Spielstart), danach Tauwetter +2 Grad
    def wx(sim, t):
        snowing = 0.0 <= t < 2 * 1440.0
        return {"kind": "snow" if snowing else "cloudy", "temp_c": -3.0 if snowing else 2.0,
                "precip_mm_h": 0.5 if snowing else 0.0, "precip_kind": "snow" if snowing else None}
    monkeypatch.setattr(N, "weather_at", wx)
    N.reset_caches()
    s = _stub(1, 15)
    peak = N.ground_at(s, 2 * 1440.0)["snow_cm"]
    assert 15.0 < peak < 30.0                              # 24 mm Wasser ~ 24 cm Neuschnee minus Setzung
    d2, d4, d8 = (N.ground_at(s, (2 + k) * 1440.0)["snow_cm"] for k in (1, 2, 5))
    assert peak > d2 > d4 > 0.0 and d8 == 0.0   # d2/d4/d8: +1, +2, +5 Tage
    N.reset_caches()


def test_weekday_and_german_labels():
    from proto.housesim.sim import Sim
    f = N.state_fields(Sim(42))
    assert f["date"]["weekday_de"] in N.WEEKDAYS_DE and 0 <= f["date"]["weekday"] < 7
    assert N.KIND_DE["cloudy"] == "bewölkt"


def test_shadow_direction_and_length():
    # Gebaeude 10 x 6 m, Hoehe 9 m; Sonne im Sueden (az 180), Hoehe 45 Grad -> Schatten genau nach Norden, 9 m
    fp = [(0, 0), (10, 0), (10, 6), (0, 6)]               # x Ost, y Sued
    dx, dy = N.shadow_vector(180.0, 45.0, 9.0)
    assert abs(dx) < 1e-9 and abs(dy + 9.0) < 1e-9
    poly = N.shadow_polygon(fp, 9.0, 180.0, 45.0)
    ys = [p[1] for p in poly]
    assert abs(min(ys) + 9.0) < 1e-6 and abs(max(ys) - 6.0) < 1e-6
    # Sonne im Osten (az 90), Hoehe 30 Grad -> Schatten nach Westen, Laenge h/tan(30)
    dx, dy = N.shadow_vector(90.0, 30.0, 9.0)
    assert dx < 0 and abs(dy) < 1e-9 and abs(-dx - 9.0 / math.tan(math.radians(30))) < 1e-9
    # tiefe Sonne: Schatten wird laenger; unter dem Horizont keiner
    assert abs(N.shadow_vector(180, 10, 9)[1]) > abs(N.shadow_vector(180, 45, 9)[1])
    assert N.shadow_vector(180, -3, 9) is None
    # Mittags-Schatten im Sommer kuerzer als im Winter (reale Sonnenhoehen)
    es, ew = _noon(172)[2], _noon(355)[2]
    assert abs(N.shadow_vector(180, es, 9)[1]) < abs(N.shadow_vector(180, ew, 9)[1])


def test_state_fields_on_sim():
    from proto.housesim.sim import Sim
    f = N.state_fields(Sim(42), indoor=False, powered=False)
    assert set(f) >= {"date", "sun", "weather", "light", "ground"}
    assert set(f["sun"]) >= {"az", "el", "sunrise", "sunset"}
    assert set(f["weather"]) >= {"kind", "temp_c", "wind_dir", "wind_ms", "precip_mm_h", "cloud"}


def test_osm_height_parsing():
    from proto.worldgen.osmworld.classify import parse_height
    assert parse_height({"height": "12.5"}) == 12.5
    assert parse_height({"height": "9 m"}) == 9.0
    assert parse_height({"height": "12,5"}) == 12.5
    assert parse_height({"height": "abc"}) is None and parse_height({}) is None
    assert parse_height({"height": "0.2"}) is None
