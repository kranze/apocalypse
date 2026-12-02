"""Zeit & Natur (#96): Sonnenstand, Jahreszeiten, Wetter, Licht, Schattengeometrie.

Wie ``climate.py``: reine, deterministische Funktionen von (Seed, Spielzeit t in Minuten, Startdatum,
Standort) ohne eigene Zustandshaltung (nur Caches), daher reproduzierbar und snapshot-sicher. Nur der
Sim-Kern ruft sie auf; der Client bekommt die Ergebnisse ueber ``GET /api/state`` und zeigt sie an.

- Sonne: NOAA-Naeherung (Fourier-Reihen fuer Deklination und Zeitgleichung). Azimut im Uhrzeigersinn
  ab Norden (0 = N, 90 = O, 180 = S), Hoehe ueber dem Horizont in Grad. Die Spielzeit ist die
  Standardzeit der Zone ``tz_h`` (ohne Sommerzeit).
- Standort: Welt-Ursprung (Breite/Laenge) der Hex-Welt, sonst ``DEFAULT_LAT/LON`` (generischer
  mitteleuropaeischer Standard, nur ein Zahlenwert ohne Ortsbezug). Konfiguration: ``configure()``.
- Wetter: Fronten von ``FRONT_H`` Stunden (Seed-abhaengig versetzt); Art je Front aus einer
  Monatstabelle (Mitteleuropa), an den Frontgrenzen weich ueberblendet.
- Folgen: Licht (``light``), Bodenzustand (Schnee/Naesse), Gehfaktor, PV-Faktor, Regenernte.
"""
from __future__ import annotations

import math
import random

from . import climate as CLIM

DEFAULT_LAT, DEFAULT_LON = 48.0, 11.0        # dokumentierter Standard (generisch, mitteleuropaeisch)
DAY_MIN = 1440.0
_SITE = {"lat": DEFAULT_LAT, "lon": DEFAULT_LON, "tz_h": None}
_MDAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def configure(lat=None, lon=None, start_date=None, tz_h=None):
    """Standort/Startdatum fuer neue Sitzungen setzen (CLI). ``start_date``: ``MM-DD`` oder ``JJJJ-MM-DD``."""
    if lat is not None:
        _SITE["lat"] = float(lat)
    if lon is not None:
        _SITE["lon"] = float(lon)
    if tz_h is not None:
        _SITE["tz_h"] = float(tz_h)
    if start_date:
        CLIM.START_DOY = parse_date(start_date)
        reset_caches()


def reset_caches():
    _wx_cache.clear()
    _ground_cache.clear()
    _snow_ck.clear()


def parse_date(s):
    """``MM-DD`` / ``JJJJ-MM-DD`` -> Tag im Jahr (1..365, Jahr ohne Schalttag)."""
    parts = [int(p) for p in str(s).strip().split("-")]
    m, d = parts[-2], parts[-1]
    if not (1 <= m <= 12 and 1 <= d <= _MDAYS[m - 1]):
        raise ValueError(f"ungueltiges Datum: {s}")
    return sum(_MDAYS[:m - 1]) + d


def month_day(doy):
    """Tag im Jahr (auch >365, wird umgebrochen) -> (Monat, Tag)."""
    n = int(math.floor(doy - 1)) % 365
    for m, ln in enumerate(_MDAYS, 1):
        if n < ln:
            return m, n + 1
        n -= ln
    return 12, 31


def site(sim=None):
    """(Breite, Laenge, Zeitzone in h) des Standorts; ``sim.lat/lon/tz_h`` uebersteuern die Konfiguration."""
    lat = getattr(sim, "lat", None)
    lon = getattr(sim, "lon", None)
    lat = _SITE["lat"] if lat is None else lat
    lon = _SITE["lon"] if lon is None else lon
    tz = getattr(sim, "tz_h", None)
    if tz is None:
        tz = _SITE["tz_h"]
    if tz is None:
        tz = round(lon / 15.0)
    return float(lat), float(lon), float(tz)


# ------------------------------------------------------------------------------------------ Sonne
def _gamma(doy, hour):
    return 2.0 * math.pi / 365.0 * (doy - 1.0 + (hour - 12.0) / 24.0)


def _decl_eqtime(doy, hour):
    g = _gamma(doy, hour)
    eq = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                   - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    return decl, eq


def solar_position(lat, lon, tz_h, doy, minutes):
    """(Azimut, Hoehe) in Grad. ``doy``: Tag im Jahr (Ganzzahl), ``minutes``: Uhrzeit in Minuten ab
    Mitternacht (darf >1440 sein, dann naechster Tag)."""
    doy = doy + math.floor(minutes / DAY_MIN)
    minutes = minutes % DAY_MIN
    decl, eq = _decl_eqtime(doy, minutes / 60.0)
    tst = minutes + eq + 4.0 * lon - 60.0 * tz_h             # wahre Sonnenzeit in Minuten
    ha = math.radians(tst / 4.0 - 180.0)
    la = math.radians(lat)
    cz = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)
    zen = math.acos(max(-1.0, min(1.0, cz)))
    el = 90.0 - math.degrees(zen)
    az = math.degrees(math.atan2(math.sin(ha), math.cos(ha) * math.sin(la) - math.tan(decl) * math.cos(la))) + 180.0
    return az % 360.0, el


def sun_times(lat, lon, tz_h, doy):
    """(Aufgang, Untergang) in Minuten ab Mitternacht (Zonenzeit); ``None, None`` bei Polartag/-nacht."""
    decl, eq = _decl_eqtime(doy, 12.0)
    la = math.radians(lat)
    c = (math.cos(math.radians(90.833)) / (math.cos(la) * math.cos(decl)) - math.tan(la) * math.tan(decl))
    if c >= 1.0 or c <= -1.0:
        return None, None
    ha = math.degrees(math.acos(c))
    noon = 720.0 - 4.0 * lon - eq + 60.0 * tz_h
    return noon - 4.0 * ha, noon + 4.0 * ha


def sun_at(sim, t):
    """Sonnenstand zur Spielzeit t: az, el, sunrise/sunset ('HH:MM' oder None), day_length_h, phase."""
    lat, lon, tz = site(sim)
    cm = CLIM._clock_min(t)
    doy = CLIM.start_doy(sim) + math.floor(cm / DAY_MIN)
    mins = cm % DAY_MIN
    az, el = solar_position(lat, lon, tz, doy, mins)
    sr, ss = sun_times(lat, lon, tz, doy)
    hm = (lambda x: None if x is None else f"{int(x // 60) % 24:02d}:{int(x % 60):02d}")
    return {"az": round(az, 1), "el": round(el, 1), "sunrise": hm(sr), "sunset": hm(ss),
            "day_length_h": None if sr is None else round((ss - sr) / 60.0, 2),
            "phase": ("tag" if el > 6 else "daemmerung" if el > -6 else "nacht")}


def shadow_vector(az_deg, el_deg, height_m):
    """Schattenvektor (dx Ost, dy Sued) in Metern fuer ein Objekt der Hoehe ``height_m``: Richtung
    Azimut+180 Grad, Laenge h / tan(el). Bei el <= 0.5 Grad (Sonne am Horizont) keine Schatten (None)."""
    if el_deg <= 0.5:
        return None
    ln = height_m / math.tan(math.radians(el_deg))
    a = math.radians(az_deg)
    return -math.sin(a) * ln, math.cos(a) * ln


def _hull(pts):
    pts = sorted(set(pts))
    if len(pts) < 3:
        return pts

    def half(ps):
        h = []
        for p in ps:
            while len(h) >= 2 and ((h[-1][0] - h[-2][0]) * (p[1] - h[-2][1])
                                   - (h[-1][1] - h[-2][1]) * (p[0] - h[-2][0])) <= 0:
                h.pop()
            h.append(p)
        return h
    lo, up = half(pts), half(pts[::-1])
    return lo[:-1] + up[:-1]


def shadow_polygon(footprint, height_m, az_deg, el_deg):
    """Schattenpolygon eines Gebaeudes (Grundriss in Metern, x Ost, y Sued, Polygon beliebig):
    konvexe Huelle von Grundriss und um den Schattenvektor verschobenem Grundriss. Referenz fuer den
    Client (``client/src/shadows.ts``); None, wenn die Sonne zu tief steht."""
    v = shadow_vector(az_deg, el_deg, height_m)
    if v is None:
        return None
    return _hull([tuple(p) for p in footprint] + [(x + v[0], y + v[1]) for x, y in footprint])


# ------------------------------------------------------------------------------------------ Wetter
KINDS = ("clear", "cloudy", "rain", "thunder", "fog", "snow", "frost")
KIND_DE = {"clear": "klar", "cloudy": "bewölkt", "rain": "Regen", "thunder": "Gewitter",
           "fog": "Nebel", "snow": "Schnee", "frost": "Frost"}
FRONT_H = 30.0                       # mittlere Frontlaenge in Stunden
BLEND_H = 3.0                        # Ueberblendung an den Frontgrenzen
# Gewichte je Monat: klar, bewoelkt, Regen, Gewitter, Nebel, Schnee, Frost (Mitteleuropa, grob)
MONTH_W = (
    (0.14, 0.32, 0.12, 0.00, 0.14, 0.14, 0.14),   # Jan
    (0.18, 0.32, 0.13, 0.00, 0.12, 0.12, 0.13),   # Feb
    (0.26, 0.33, 0.20, 0.01, 0.08, 0.06, 0.06),   # Mar
    (0.32, 0.30, 0.25, 0.03, 0.05, 0.02, 0.03),   # Apr
    (0.32, 0.28, 0.27, 0.08, 0.04, 0.00, 0.01),   # Mai
    (0.30, 0.27, 0.25, 0.14, 0.04, 0.00, 0.00),   # Jun
    (0.34, 0.25, 0.22, 0.15, 0.04, 0.00, 0.00),   # Jul
    (0.34, 0.26, 0.22, 0.13, 0.05, 0.00, 0.00),   # Aug
    (0.32, 0.28, 0.20, 0.06, 0.12, 0.00, 0.02),   # Sep
    (0.24, 0.32, 0.20, 0.02, 0.18, 0.00, 0.04),   # Okt
    (0.14, 0.38, 0.17, 0.00, 0.18, 0.06, 0.07),   # Nov
    (0.13, 0.35, 0.13, 0.00, 0.15, 0.12, 0.12),   # Dez
)
# je Art: Wolkenanteil, Niederschlag mm/h (Mittel in der Front), mittlerer Wind m/s, Tempverschiebung Tag/Nacht
_BASE = {
    "clear": (0.10, 0.0, 2.5, (1.5, -1.5)), "cloudy": (0.85, 0.0, 4.0, (0.0, 0.5)),
    "rain": (0.95, 1.6, 5.5, (-1.5, -0.5)), "thunder": (0.92, 7.0, 8.0, (-1.0, 0.0)),
    "fog": (1.00, 0.0, 1.0, (-1.0, -0.5)), "snow": (0.95, 0.8, 4.5, (-1.5, -0.5)),
    "frost": (0.12, 0.0, 1.5, (-1.0, -4.0)),
}
_wx_cache = {}


def _front_len_min(seed):
    return FRONT_H * 60.0 * (0.8 + 0.4 * random.Random(f"{seed}|frontlen").random())


def _front_kind(sim, seed, k, t_start, flen, cm_start):
    """Art der Front k. ``cm_start``: absolute Uhrminute des Frontbeginns."""
    doy = CLIM.start_doy(sim) + cm_start / DAY_MIN
    month = month_day(doy)[0]
    r = random.Random(f"{seed}|front|{k}")
    kind = r.choices(KINDS, weights=MONTH_W[month - 1])[0]
    base_t = CLIM.daily_mean(sim, cm_start - CLIM._start_min())
    if kind == "snow" and base_t > 2.0:
        kind = "rain"
    if kind == "frost" and base_t > 3.0:
        kind = "clear"
    if kind == "thunder" and base_t < 12.0:
        kind = "rain"
    return kind


def _front_params(sim, seed, k, flen, phase):
    cm_start = k * flen
    kind = _front_kind(sim, seed, k, 0.0, flen, cm_start)
    r = random.Random(f"{seed}|frontp|{k}")
    cloud0, precip0, wind0, _dt = _BASE[kind]
    cloud = min(1.0, max(0.0, cloud0 + r.uniform(-0.08, 0.08)))
    wind = max(0.2, wind0 * r.uniform(0.7, 1.4))
    wdir = (270.0 + r.gauss(0.0, 55.0)) % 360.0              # vorherrschend West
    precip = precip0 * r.uniform(0.5, 1.6)
    # Schauer: Niederschlag schwankt entlang der Front (nur Regen/Gewitter/Schnee)
    if precip0 > 0:
        precip *= max(0.0, 0.55 + 0.6 * math.sin(2 * math.pi * (phase * r.uniform(1.0, 2.5) + r.random())))
    return kind, cloud, precip, wind, wdir


def weather_at(sim, t):
    """Wetter zur Spielzeit t (Minuten): kind, temp_c, wind_dir, wind_ms, precip_mm_h, cloud, ..."""
    seed = getattr(sim, "seed", 0)
    key = (seed, CLIM.start_doy(sim), int(t // 10))
    hit = _wx_cache.get(key)
    if hit is not None:
        return hit
    cm = CLIM._clock_min(t)
    flen = _front_len_min(seed)
    off = random.Random(f"{seed}|frontoff").random() * flen
    x = (cm + off) / flen
    k = math.floor(x)
    phase = x - k
    kind, cloud, precip, wind, wdir = _front_params(sim, seed, k, flen, phase)
    # Ueberblendung zur Nachbarfront
    bw = BLEND_H * 60.0 / flen
    other = None
    if phase < bw:
        other, w = _front_params(sim, seed, k - 1, flen, 1.0), 0.5 - 0.5 * phase / bw
    elif phase > 1.0 - bw:
        other, w = _front_params(sim, seed, k + 1, flen, 0.0), 0.5 * (phase - (1.0 - bw)) / bw
    kind_o = None
    if other is not None:
        kind_o, c2, p2, w2, d2 = other
        cloud = cloud * (1 - w) + c2 * w
        precip = precip * (1 - w) + p2 * w
        wind = wind * (1 - w) + w2 * w
        dd = ((d2 - wdir + 540.0) % 360.0) - 180.0
        wdir = (wdir + dd * w) % 360.0
        if w > 0.5:
            kind = kind_o
    # Tageszeit/Sonne: Nebel nur nachts/morgens, Wind tagsueber etwas staerker
    hour = (cm % DAY_MIN) / 60.0
    if kind == "fog" and 10.0 <= hour < 21.0:
        kind = "cloudy"
        cloud = min(cloud, 0.9)
    wind *= 1.0 + 0.25 * math.cos(2 * math.pi * (hour - 15.0) / 24.0)
    wdir = (wdir + 20.0 * math.sin(2 * math.pi * cm / (DAY_MIN * 1.7))) % 360.0
    base = CLIM.outdoor_temp(sim, t)
    el = sun_at(sim, t)["el"]
    day_s = 1.0 if el > 0 else 0.0
    dtd, dtn = _BASE[kind][3]
    temp = base + dtd * day_s + dtn * (1.0 - day_s)
    if kind in ("snow", "frost") and temp > 1.5:
        temp = 1.5
    if kind not in ("rain", "thunder", "snow"):
        precip = 0.0
    elif kind != "snow" and precip < 0.05:
        precip = 0.0
    solid = kind == "snow" or (precip > 0 and temp <= 0.5)
    if solid and kind != "snow":
        precip = min(precip, 0.3)           # Regen bei Frost: nur leichter Schnee/Graupel, kein Starkniederschlag
    out = {"kind": kind, "label": KIND_DE[kind], "temp_c": round(temp, 1),
           "wind_dir": round(wdir), "wind_ms": round(wind, 1),
           "precip_mm_h": round(precip, 2), "precip_kind": ("snow" if solid else "rain") if precip > 0 else None,
           "cloud": round(max(0.0, min(1.0, cloud)), 2)}
    if len(_wx_cache) > 4096:
        _wx_cache.clear()
    _wx_cache[key] = out
    return out


# ------------------------------------------------------------------------------------------ Folgen
def pv_factor(cloud):
    """Bewoelkung (0..1) -> Anteil des Klarhimmel-Ertrags (Kasten/Czeplak); Grundlage fuer PV (#84)."""
    return 1.0 - 0.75 * cloud ** 3.4


def rain_collect_l_m2_h(w):
    """Auffangbare Regenmenge in Litern je m2 Auffangflaeche und Stunde (1 mm = 1 l/m2); Schnee zaehlt nicht."""
    return float(w["precip_mm_h"]) if w.get("precip_kind") == "rain" else 0.0


def outdoor_light(sim, t):
    """Aussenhelligkeit 0..1 aus Sonnenhoehe (buergerliche Daemmerung) und Bewoelkung."""
    el = sun_at(sim, t)["el"]
    x = max(0.0, min(1.0, (el + 6.0) / 16.0))
    base = x * x * (3 - 2 * x)
    return round(base * (1.0 - 0.55 * weather_at(sim, t)["cloud"] ** 2), 3)


def light_at(sim, t, indoor, powered=False):
    """Licht am Ort: ``outdoor`` immer; drinnen Fensterlicht (gedaempft) oder Lampen bei Strom.
    ``dark``: so dunkel, dass man ohne Lichtquelle (Taschenlampe/Kerze) kaum etwas erkennt."""
    out = outdoor_light(sim, t)
    here = out if not indoor else max(0.35 * out, 0.85 if powered else 0.0)
    return {"outdoor": out, "here": round(here, 3), "dark": here < 0.12}


# Schneemodell (#103): Wasseraequivalent (SWE, mm) und Hoehe (cm) werden ab einem Startzustand 14 Tage vor
# Spielbeginn in 2-h-Schritten fortgeschrieben (Neuschnee 10:1, Setzung ~7 %/Tag bis max. Dichte ~0,3,
# Grad-Tag-Schmelze ~4 mm/K/Tag, Regen auf Schnee schmilzt zusaetzlich). Startzustand: Klimatabelle je Monat
# (Tieflage Mitteleuropa), seed-abhaengig; Fortschreibung inkrementell (Pruefpunkt je Seed/Startdatum).
SNOW_CM_PER_MM = 1.0               # Neuschnee 10:1 (Dichte 0,1): 1 mm Wasser = 1 cm Schnee
MELT_MM_PER_K_DAY = 4.0
SETTLE_PER_DAY = 0.07
MIN_CM_PER_MM = 0.33               # dichteste Schneedecke (~0,3 g/cm3)
SNOW_STEP_MIN = 120.0
SNOW_WARMUP_D = 14
# Monat: (Wahrscheinlichkeit einer Schneedecke zu Beginn, mittlere Hoehe in cm wenn vorhanden)
_SNOW_CLIM = {1: (0.85, 11.0), 2: (0.80, 10.0), 3: (0.35, 6.0), 4: (0.05, 3.0), 10: (0.01, 2.0),
              11: (0.10, 3.0), 12: (0.55, 8.0)}
_ground_cache = {}
_snow_ck = {}


def _snow_init(sim, seed, t0):
    """(swe_mm, snow_cm) zum Warmup-Beginn t0: Klimatabelle des Monats, deterministisch je Seed."""
    m = month_day(CLIM.start_doy(sim) + CLIM._clock_min(t0) / DAY_MIN)[0]
    p, mean = _SNOW_CLIM.get(m, (0.0, 0.0))
    r = random.Random(f"{seed}|snow0")
    u, v = r.random(), r.random()
    if u >= p:
        return 0.0, 0.0
    cm = min(30.0, -mean * math.log(max(1e-6, 1.0 - v)))
    return cm * 1.5, cm   # Dichte ~0,15


def _snow_step(sim, tg, st, h):
    swe, cm, wet = st
    w = weather_at(sim, tg)
    pr = w["precip_mm_h"]
    if pr > 0:
        if w["precip_kind"] == "snow":
            swe += pr * h
            cm += pr * h * SNOW_CM_PER_MM
        else:
            wet = min(1.0, wet + pr * h / 2.0)
    if swe > 0:
        if w["temp_c"] > 0:
            melt = MELT_MM_PER_K_DAY * w["temp_c"] * h / 24.0
            if pr > 0 and w["precip_kind"] != "snow":
                melt += pr * h * 0.0125 * w["temp_c"]
            melt = min(swe, melt)
            if swe - melt <= 1e-6:
                swe = cm = 0.0
            else:
                cm *= (swe - melt) / swe
                swe -= melt
            wet = min(1.0, wet + 0.05 * h)
        cm = max(swe * MIN_CM_PER_MM, cm * (1.0 - SETTLE_PER_DAY * h / 24.0))
    else:
        swe = cm = 0.0
    wet *= math.exp(-h / 10.0)
    return swe, cm, wet


def ground_at(sim, t):
    """Bodenzustand: Schneehoehe ``snow_cm`` (cm), Schneewasseraequivalent ``swe_mm`` und Naesse ``wet`` (0..1)."""
    seed = getattr(sim, "seed", 0)
    base = (seed, CLIM.start_doy(sim))
    tg = math.floor(t / SNOW_STEP_MIN) * SNOW_STEP_MIN
    key = base + (tg,)
    hit = _ground_cache.get(key)
    if hit is not None:
        return hit
    t0 = -SNOW_WARMUP_D * DAY_MIN
    ck = _snow_ck.get(base)
    if ck is None or ck[0] > tg:
        swe, cm = _snow_init(sim, seed, t0)
        ck = (t0, (swe, cm, 0.0))
    cur, st = ck
    h = SNOW_STEP_MIN / 60.0
    while cur < tg:
        cur += SNOW_STEP_MIN
        st = _snow_step(sim, cur, st, h)
    if len(_snow_ck) > 64:
        _snow_ck.clear()
    _snow_ck[base] = (cur, st)
    res = {"snow_cm": round(st[1], 1), "wet": round(st[2], 2), "swe_mm": round(st[0], 1)}
    if len(_ground_cache) > 4096:
        _ground_cache.clear()
    _ground_cache[key] = res
    return res


def walk_factor(sim, t):
    """Zeitfaktor (>= 1) fuer Gehen im Freien: Schnee bremst (bis +60 % bei 15 cm), Nasses kaum."""
    g = ground_at(sim, t)
    return 1.0 + 0.6 * min(1.0, g["snow_cm"] / 15.0) + 0.05 * g["wet"]


def exposure(sim, t, indoor):
    """Kaelte-/Naesse-Belastung des Koerpers 0..1 (nur Anzeige/Anschluss; noch kein Koerpermodell):
    draussen nach Temperatur, Niederschlag und Wind."""
    if indoor:
        return {"cold": 0.0, "wet": 0.0}
    w = weather_at(sim, t)
    chill = w["temp_c"] - 0.7 * w["wind_ms"]
    cold = max(0.0, min(1.0, (10.0 - chill) / 25.0))
    wet = min(1.0, w["precip_mm_h"] / 2.0) if w["precip_mm_h"] > 0 else 0.0
    return {"cold": round(cold, 2), "wet": round(wet, 2)}


WEEKDAY0 = 2                       # Wochentag des 1. Januar (0 = Montag): Mittwoch, fest
WEEKDAYS_DE = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")


def state_fields(sim, indoor=False, powered=False):
    """Schluessel fuer ``GET /api/state``: ``date``, ``sun``, ``weather``, ``light``, ``ground``."""
    t = sim.t
    doy = CLIM.start_doy(sim) + math.floor(CLIM._clock_min(t) / DAY_MIN)
    m, d = month_day(doy)
    w = dict(weather_at(sim, t))
    w["pv_factor"] = round(pv_factor(w["cloud"]), 2)
    w["rain_collect_l_m2_h"] = round(rain_collect_l_m2_h(w), 2)
    wd = int((doy - 1 + WEEKDAY0) % 7)            # 0 = Montag; Jahr ohne Schalttag, Startjahr beliebig
    return {"date": {"month": m, "day": d, "doy": int(doy - 1) % 365 + 1, "text": f"{d:02d}.{m:02d}.",
                     "weekday": wd, "weekday_de": WEEKDAYS_DE[wd]},
            "sun": sun_at(sim, t), "weather": w, "light": light_at(sim, t, indoor, powered),
            "ground": {**ground_at(sim, t), "walk_factor": round(walk_factor(sim, t), 2)}}
