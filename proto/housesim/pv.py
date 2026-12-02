"""Photovoltaik (#84): Ertrag aus dem Sonnenmodell, Wechselrichter, Speicher, Inselbetrieb.

Eisernes Prinzip: nur der Sim-Kern (diese Funktionen, aufgerufen von ``Sim``/``server``) aendert
Zustand; das LLM kommt nicht vor. Die Anlagen entstehen aus dem Welt-Export (``pv`` je Zelle, OSM-Tags
bzw. deterministisch geschaetzt) und sind statisch (``World.pv_sys``/``World.pv_fields``, werden mit der
Welt neu gebaut). Veraenderlich ist nur ``Sim.pv_state`` (Akkustand, Zeitstempel, Umbauten) - das
steckt im normalen Spielstand (#91), es gibt keine neuen Klassen.

Modell (alles deterministisch aus Seed + Gebaeude-Schluessel + Spielzeit):
* Ertrag W = kWp * 1000 * G / 1000 * PERF * Wolkenfaktor (``nature.pv_factor``) * Schneefaktor; G ist die
  Einstrahlung auf die Modulebene (Klarhimmel nach Meinel, direkt + diffus + Bodenreflexion) aus
  Sonnenhoehe/-azimut und Neigung/Ausrichtung der Anlage.
* Netzbetrieb: das Haus bezieht Strom aus dem Netz; ein Speicher (falls vorhanden) wird aus PV-Ueberschuss
  geladen und deckt die Hauslast nachts. Bei Netzausfall schaltet ein normaler (netzgekoppelter)
  Wechselrichter ab (Anti-Islanding): kein PV-Strom im Haus, der Akku bleibt unberuehrt.
* Inselbetrieb (``island_ready``): Wechselrichter inselfaehig (selten) ODER Speicher plus Umschalter.
  Dann versorgt PV (tagsueber) und Akku das Haus: Strom da, solange PV >= ``ISLAND_MIN_W`` oder der Akku
  Reserve hat. Die Hauslast entlaedt den Akku, PV-Ueberschuss laedt ihn (Wirkungsgrad ``ETA``).
* Nachruesten: ``install`` baut Wechselrichter (``solar_inverter``) bzw. Umschalter (``transfer_switch``)
  plus ein Kabel aus dem Inventar ein (Verbrauch als Senke im Ledger, Zeitaufwand). Gefunden werden sie
  in Baumarkt/Elektrohandel (Loot ``hardware_shelf``/``electronics_shelf``).
"""
from __future__ import annotations

import math
import random

from . import nature as NAT

MODULE_WP = 400.0
PERF = 0.80                    # Systemwirkungsgrad (Wechselrichter, Kabel, Temperatur)
ETA = 0.95                     # Akku: je Richtung
LOAD_W = 450.0                 # mittlere Hauslast bei Strom (Kuehlschrank, Licht, Router, Pumpen)
ISLAND_MIN_W = 150.0           # darunter (ohne Akkureserve) fliegt der Inselbetrieb nicht
SOC_MIN_KWH = 0.05
STEP_MIN = 30.0
MAX_CATCHUP_MIN = 14 * 1440.0
SNOW_FULL_CM = 2.0             # ab dieser Schneehoehe sind die Module zugedeckt
INSTALL_MIN = {"island_inverter": 120.0, "transfer_switch": 60.0}
INSTALL_ITEM = {"island_inverter": "solar_inverter", "transfer_switch": "transfer_switch"}
CABLES = ("inverter_cable", "solar_module_cable", "generator_cable", "outdoor_extension_cord",
          "indoor_extension_cord", "underground_power_cable", "outdoor_cee_extension_cable",
          "indoor_schuko_extension_cable")
P_BATTERY = {"house": 0.30}
P_BATTERY_DEFAULT = 0.08
P_ISLAND_INV = 0.06
P_SWITCH = 0.12                # Umschalter bei vorhandenem Speicher


# ------------------------------------------------------------------ Welt (statisch)
def _key(c, bid):
    return f"{c}:{bid}"


def register(w, c, ex):
    """Anlagen der Zelle ``c`` aus dem Export in die Welt eintragen (idempotent)."""
    pv = ex.get("pv")
    if not pv:
        return
    sysd = w.__dict__.setdefault("pv_sys", {})
    fld = w.__dict__.setdefault("pv_fields", {})
    for r in pv.get("roofs", ()):
        key = _key(c, r["building"]) if r.get("building") is not None else f"{c}:{r.get('osm')}"
        if key in sysd:
            continue
        sysd[key] = dict(key=key, cell=c, bid=r.get("building"), osm=r.get("osm"), kwp=float(r["kwp"]),
                         tilt=float(r["tilt"]), az=float(r["az"]), source=r.get("source", "est"),
                         year=r.get("year"), btype=_btype(ex, r.get("building")))
        _components(w, sysd[key])
    for f in pv.get("fields", ()):
        fld.setdefault(f["id"], dict(id=f["id"], cell=c, kwp=float(f["kwp"]), tilt=float(f["tilt"]),
                                     az=float(f["az"])))


def _btype(ex, bid):
    for b in ex.get("buildings", ()):
        if b["id"] == bid:
            return b.get("type", "yes")
    return "yes"


def _components(w, s):
    """Wechselrichter/Speicher/Umschalter: deterministisch nach Gebaeudetyp, Alter und Groesse."""
    rng = random.Random(f"{getattr(w, 'seed', 0)}|pvsys|{s['key']}")
    p = P_BATTERY.get(s["btype"], P_BATTERY_DEFAULT)
    if s.get("year") and s["year"] >= 2012:
        p += 0.25
    if s["kwp"] >= 8.0:
        p += 0.10
    has_bat = rng.random() < p
    s["battery_kwh"] = round(rng.choice((5.0, 7.5, 10.0, 12.0)) * (1.0 if s["kwp"] < 10 else 1.5), 1) \
        if has_bat else 0.0
    s["island_inverter"] = rng.random() < (P_ISLAND_INV * (2.0 if has_bat else 1.0))
    s["switch"] = has_bat and rng.random() < P_SWITCH


def system_at(sim, node=None):
    """Anlage des Gebaeudes, in dem die Figur (oder ``node``) steht; None, wenn keine."""
    w = sim.world
    sysd = getattr(w, "pv_sys", None)
    if not sysd:
        return None
    n = w.nodes.get(node or sim.pos)
    if n is None:
        return None
    if n.bld is not None:
        return sysd.get(_key(*n.bld))
    if (node or sim.pos) in w.home_rooms or (node or sim.pos) in ("cellar", "garage"):
        sb = (w.meta or {}).get("start_building")
        if sb is not None and w.home_cell is not None:
            return sysd.get(_key(w.home_cell, sb))
    return None


# ------------------------------------------------------------------ Physik
def irradiance(el, az, tilt, panel_az):
    """Klarhimmel-Einstrahlung (W/m2) auf eine geneigte Flaeche; ``el``/``az`` Sonne in Grad."""
    if el <= 0.5:
        return 0.0
    s = math.sin(math.radians(el))
    am = 1.0 / max(s, 0.02)
    dni = 1353.0 * 0.7 ** (am ** 0.678) * 0.93
    t, d = math.radians(tilt), math.radians(az - panel_az)
    cos_i = s * math.cos(t) + math.cos(math.radians(el)) * math.sin(t) * math.cos(d)
    ghi = dni * s * 1.1
    direct = dni * max(0.0, cos_i)
    diffuse = 0.10 * dni * (1 + math.cos(t)) / 2.0
    ground = 0.2 * ghi * (1 - math.cos(t)) / 2.0
    return direct + diffuse + ground


def snow_cover(sim, t=None):
    """Anteil der Module, die unter Schnee liegen (0..1)."""
    g = NAT.ground_at(sim, sim.t if t is None else t)
    return min(1.0, g["snow_cm"] / SNOW_FULL_CM)


def yield_w(sim, t, kwp, tilt, az):
    """Momentaner Ertrag (W) einer Anlage: Sonne x Wolken x Schnee."""
    sun = NAT.sun_at(sim, t)
    g = irradiance(sun["el"], sun["az"], tilt, az)
    if g <= 0.0:
        return 0.0
    cloud = NAT.pv_factor(NAT.weather_at(sim, t)["cloud"])
    return kwp * 1000.0 * (g / 1000.0) * PERF * cloud * (1.0 - snow_cover(sim, t))


# ------------------------------------------------------------------ Sim-Zustand
def _state(sim, s):
    d = sim.__dict__.setdefault("pv_state", {})
    st = d.get(s["key"])
    if st is None:
        st = d[s["key"]] = {"soc": s["battery_kwh"] * 0.5, "t": float(sim.t),
                            "island_inverter": bool(s["island_inverter"]), "switch": bool(s["switch"])}
    return st


def grid_ok(sim, t):
    from .sim import POWER_WARM_BELOW
    return sim.power(t) >= POWER_WARM_BELOW


def island_ready(s, st):
    return bool(st["island_inverter"] or (s["battery_kwh"] > 0 and st["switch"]))


def _catch_up(sim, s, st):
    """Akku bis ``sim.t`` in 30-Minuten-Schritten fortschreiben (lazy, deterministisch)."""
    if s["battery_kwh"] <= 0:
        st["t"] = float(sim.t)
        return
    t0 = max(st["t"], sim.t - MAX_CATCHUP_MIN)
    if t0 >= sim.t:
        return
    isl = island_ready(s, st)
    cap = s["battery_kwh"]
    t = t0
    while t < sim.t - 1e-9:
        dt = min(STEP_MIN, sim.t - t)
        mid = t + dt / 2.0
        h = dt / 60.0
        up = grid_ok(sim, mid)
        if up or isl:
            pv = yield_w(sim, mid, s["kwp"], s["tilt"], s["az"])
            net = (pv - LOAD_W) / 1000.0 * h
            st["soc"] = max(0.0, min(cap, st["soc"] + (net * ETA if net > 0 else net / ETA)))
        t += dt
    st["t"] = float(sim.t)


def status(sim, s):
    """Aktueller Zustand einer Anlage (fuer API und Stromversorgung)."""
    st = _state(sim, s)
    _catch_up(sim, s, st)
    up = grid_ok(sim, sim.t)
    isl = island_ready(s, st)
    w_now = yield_w(sim, sim.t, s["kwp"], s["tilt"], s["az"])
    producing = up or isl
    w_eff = w_now if producing else 0.0
    soc = st["soc"] if s["battery_kwh"] > 0 else 0.0
    powered = up or (isl and (w_now >= ISLAND_MIN_W or soc > SOC_MIN_KWH))
    return {"kwp": round(s["kwp"], 2), "w": round(w_eff), "w_possible": round(w_now),
            "battery_kwh": s["battery_kwh"], "battery_pct": (round(100.0 * soc / s["battery_kwh"])
                                                           if s["battery_kwh"] > 0 else None),
            "island": isl, "island_inverter": bool(st["island_inverter"]),
            "switch": bool(st["switch"]), "grid": bool(up), "powered": bool(powered),
            "source": s["source"], "tilt": s["tilt"], "az": s["az"],
            "snow_cover": round(snow_cover(sim), 2)}


def home_supply(sim):
    """Hat das Gebaeude der Figur Strom aus der eigenen Anlage (Inselbetrieb nach Netzausfall)?"""
    s = system_at(sim)
    if s is None:
        return False
    st = _state(sim, s)
    if not island_ready(s, st):
        return False
    return status(sim, s)["powered"]


def state_view(sim):
    """``pv`` fuer ``GET /api/state``: Anlage am aktuellen Ort plus Freiflaechen in der Naehe."""
    s = system_at(sim)
    out = {"here": status(sim, s) if s else None, "fields": []}
    fl = getattr(sim.world, "pv_fields", None) or {}
    cell = getattr(sim.world.nodes.get(sim.pos), "cell", None)
    for fid in sorted(fl):
        f = fl[fid]
        if cell is not None and f["cell"] != cell:
            continue
        out["fields"].append({"id": fid, "kwp": round(f["kwp"], 1),
                              "w": round(yield_w(sim, sim.t, f["kwp"], f["tilt"], f["az"]))})
        if len(out["fields"]) >= 8:
            break
    return out


# ------------------------------------------------------------------ Nachruesten
def install(sim, kind):
    """Wechselrichter/Umschalter nachruesten (Sim-Kern: Gegenstaende verbrauchen, Zeit vergeht).
    Rueckgabe ``(ok, text)``."""
    if not sim.alive:
        return False, "tot"
    s = system_at(sim)
    if s is None:
        return False, "hier gibt es keine Solaranlage"
    if kind not in INSTALL_ITEM:
        return False, "unbekannter Umbau"
    st = _state(sim, s)
    if kind == "island_inverter" and st["island_inverter"]:
        return False, "der Wechselrichter ist schon inselfaehig"
    if kind == "transfer_switch":
        if st["switch"]:
            return False, "ein Umschalter ist schon eingebaut"
        if s["battery_kwh"] <= 0:
            return False, "ohne Speicher bringt ein Umschalter nichts"
    item = INSTALL_ITEM[kind]
    cable = next((c for c in CABLES if sim.count(c) > 0), None)
    if sim.count(item) < 1:
        return False, f"dir fehlt: {item}"
    if cable is None:
        return False, "dir fehlt ein passendes Kabel"
    if sim.count("screwdriver") < 1 and sim.count("pliers") < 1:
        return False, "dir fehlt Werkzeug (Schraubenzieher oder Zange)"
    _catch_up(sim, s, st)                                     # Zustand vor dem Umbau festschreiben
    sim._advance(INSTALL_MIN[kind], "work")
    if not sim.alive:
        return False, "tot"
    for it in (item, cable):
        sim._take_from(sim.inv, it, 1)
        sim.ledger["sink"][("consumed", it)] += 1
    if kind == "island_inverter":
        st["island_inverter"] = True
    else:
        st["switch"] = True
    return True, "umgebaut"
