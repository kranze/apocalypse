"""E-Auto laden (#104): Wallbox am Haus, oeffentliche Ladepunkte aus OSM, Strom nur wenn da.

Sim-Kern-Modul (eisernes Prinzip): Der Client fragt nur (``near``/``status``) und loest aus
(``charge``); Leistung, Zeit, Strommenge und Buchung entscheidet allein dieser Code deterministisch.
Das LLM kommt nicht vor, nichts entsteht aus dem Nichts: jede geladene kWh steht in der
Kraftstoff-/Energiebilanz von ``drive`` (``audit``) als Quelle ``grid`` (Netz), ``pv`` (direkter
Solarstrom) oder ``home_battery`` (Heimspeicher, sinkt im Speicherstand) und als Senke ``charge_loss``
(Ladeverlust); der Fahrzeugakku waechst nur um das, was ankommt.

Ladepunkte:
* OSM ``amenity=charging_station`` (Export ``chargers`` der Zelle, ``kind`` public | private). Liegt
  einer an/in einem Haus (``building``), versorgt dieses Haus ihn (Netz, nach Ausfall die eigene
  Solaranlage aus ``pv.py``); freistehende Ladesaeulen haengen nur am Netz.
* Geschaetzte Wallbox (deterministisch aus Seed + Gebaeude): Haeuser mit Solaranlage (haeufig), das
  Starthaus bei E-Haushaltsauto (immer), sonst selten. Sie steht am Gebaeude (Radius ``WB_NEAR_M``).

Strom: Netz bis zum Ausfall (``PV.grid_ok``). Danach nur Inselbetrieb des Hauses (``PV.island_ready``):
Solarueberschuss (Ertrag minus Hauslast) plus Heimspeicher bis ``RESERVE`` (Reserve fuer die Nacht).
Ohne Strom laedt nichts; ein oeffentlicher Ladepunkt ist nach dem Netzausfall tot.
"""
from __future__ import annotations

import math
import random

from . import drive as DR
from . import pv as PV

NEAR_M = 25.0                  # so nah muss das Fahrzeug am OSM-Ladepunkt stehen
TARGET_M = 120.0               # Ladepunkte in dieser Naehe der Figur sind klickbar
WB_NEAR_M = 35.0               # ... bzw. am Haus bei geschaetzter Wallbox
STEP_MIN = 10.0
MAX_MIN = 720.0
EFF = 0.92                     # Ladewirkungsgrad (Netz/Wechselrichter -> Akku)
AC_ACCEPT_KW = 11.0            # Bordlader
DC_ACCEPT_KW = 80.0            # Gleichstrom-Ladepunkte (> 22 kW)
WB_KW = 11.0
TAPER_FROM = 0.8               # ab hier sinkt die Ladeleistung linear auf TAPER_MIN
TAPER_MIN = 0.2
RESERVE = 0.2                  # Anteil des Heimspeichers, der fuer die Hauslast bleibt
BAT_MAX_KW = 3.0               # Entladeleistung des Heimspeichers
P_WB_PV, P_WB_HOUSE = .6, .08  # geschaetzte Wallbox: Haus mit / ohne Solaranlage
HOUSE_TYPES = ("house", "detached", "terrace", "semidetached_house", "residential")


# ------------------------------------------------------------------ Ladepunkte
def _pos_m(cw, cell, tile):
    ot = cw.export(cell)["cell"]["origin_tile"]
    return cw.frame.tile_to_m(ot, tile)


def _own_ev(sim):
    return any(DR.D(sim).get("ownv", {}).get(v, {}).get("type") == "car_electric"
               for v in DR.own_vehicles(sim))


def in_cell(sim, cell):
    """Alle Ladepunkte der Zelle: OSM (``kind`` public | private) und geschaetzte Wallboxen."""
    cw = DR._cw(sim)
    w = sim.world
    ex = cw.export(cell)
    out, hosted = [], set()
    for c in ex.get("chargers", ()):
        b = (cell, c["building"]) if c.get("building") is not None else None
        if b:
            hosted.add(b)
        out.append({"id": f"{cell}:{c['id']}", "cell": cell, "kind": c["kind"], "source": "osm",
                    "kw": float(c["kw"]), "sockets": int(c.get("sockets", 1)), "building": b,
                    "tile": [c["x"], c["y"]], "pos_m": _pos_m(cw, cell, (c["x"] + .5, c["y"] + .5)),
                    "near_m": NEAR_M})
    pvs = getattr(w, "pv_sys", None) or {}
    sb = (w.meta or {}).get("start_building")
    frames = {f["id"]: f for f in ex.get("frames", [])}
    from . import buildings as BL
    for b in sorted(ex["buildings"], key=lambda b: b["id"]):
        key = (cell, b["id"])
        if key in hosted or b.get("type") not in HOUSE_TYPES:
            continue
        has_pv = f"{cell}:{b['id']}" in pvs
        if key == (w.home_cell, sb) and _own_ev(sim):
            on = True
        else:
            p = P_WB_PV if has_pv else P_WB_HOUSE
            on = random.Random(f"{sim.seed}|wallbox|{cell}|{b['id']}").random() < p
        if not on:
            continue
        r = b["rect"]
        loc = BL._world_xy(frames, b.get("frame"), r[0] + r[2] / 2.0, r[1] + r[3] / 2.0)
        out.append({"id": f"{cell}:wb{b['id']}", "cell": cell, "kind": "wallbox", "source": "est",
                    "kw": WB_KW, "sockets": 1, "building": key,
                    "tile": [int(loc[0]), int(loc[1])], "pos_m": _pos_m(cw, cell, loc),
                    "near_m": WB_NEAR_M})
    return out


def find(sim, cid):
    """Ladepunkt mit dieser ID oder None."""
    cell, _, _rest = str(cid).rpartition(":")
    cw = getattr(sim.world, "cells", None)
    if cw is None or not cell or not cw.is_materialized(cell):
        return None
    return next((c for c in in_cell(sim, cell) if c["id"] == cid), None)


def near(sim, at_m, radius=None, cell=None):
    """Ladepunkte in Reichweite von ``at_m`` (globale Meter) in der Zelle ``cell`` (sonst Heimatzelle
    der Figur): [(Ladepunkt, Abstand_m)], sortiert."""
    if at_m is None:
        return []
    cw = getattr(sim.world, "cells", None)
    if cw is None:
        return []
    cell = cell or cw.frame.cell_of_m(*at_m)
    if not cw.is_materialized(cell):
        return []
    out = []
    for c in in_cell(sim, cell):
        dist = math.hypot(c["pos_m"][0] - at_m[0], c["pos_m"][1] - at_m[1])
        if dist <= (radius if radius is not None else c["near_m"]):
            out.append((c, dist))
    return sorted(out, key=lambda t: (t[1], t[0]["id"]))


def pick_vehicle(sim, c):
    """E-Auto am Ladepunkt: das aktuelle Fahrzeug, sonst ein Haushalts-/bewegtes Auto in Reichweite
    (das naechste). ID oder None."""
    d = DR.D(sim)
    cands = ([d["vehicle"]] if d.get("vehicle") else []) + list(DR.own_vehicles(sim))         + sorted(v for v, o in d["v"].items() if o.get("moved"))
    best = None
    for vid in dict.fromkeys(cands):
        try:
            b = DR._base(sim, vid)
        except DR.DriveError:
            continue
        if b["vehicle"].get("battery") is None:
            continue
        vx, vy = DR.center_m(sim, vid)
        dist = math.hypot(c["pos_m"][0] - vx, c["pos_m"][1] - vy)
        if dist <= c["near_m"] and (best is None or (dist, vid) < best):
            best = (dist, vid)
    return best[1] if best else None


def view(c, dist=None):
    out = {"id": c["id"], "kind": c["kind"], "kw": c["kw"], "sockets": c["sockets"],
           "source": c["source"], "cell": c["cell"], "tile": c["tile"]}
    if dist is not None:
        out["dist_m"] = round(dist, 1)
    return out


# ------------------------------------------------------------------ Strom
def system_of(sim, c):
    """Solaranlage des versorgenden Hauses (oder None)."""
    b = c.get("building")
    if not b:
        return None
    return (getattr(sim.world, "pv_sys", None) or {}).get(f"{b[0]}:{b[1]}")


def supply(sim, c):
    """Woher kommt gerade der Strom? ``grid`` | ``island`` | None (nur lesend, ohne Zustand zu aendern)."""
    if PV.grid_ok(sim, sim.t):
        return "grid"
    s = system_of(sim, c)
    if s is not None:
        st = PV._state(sim, s)
        if PV.island_ready(s, st) and PV.status(sim, s)["powered"]:
            return "island"
    return None


def _taper(level):
    if level <= TAPER_FROM:
        return 1.0
    return max(TAPER_MIN, 1.0 - (1.0 - TAPER_MIN) * (level - TAPER_FROM) / (1.0 - TAPER_FROM))


def accept_kw(c):
    return min(c["kw"], AC_ACCEPT_KW if c["kw"] <= 22.0 else DC_ACCEPT_KW)


def status(sim, at_m=None):
    """Fuer den Client: Ladepunkte in der Naehe der Figur samt Stromquelle (nur lesend)."""
    out = []
    for c, dist in near(sim, at_m, radius=60.0):
        v = view(c, dist)
        v["power"] = supply(sim, c)
        v["in_reach"] = dist <= c["near_m"]
        out.append(v)
    return {"chargers": out}


# ------------------------------------------------------------------ Laden
def charge(sim, vid, cid, to=1.0, max_min=MAX_MIN, at_m=None):
    """E-Auto ``vid`` an Ladepunkt ``cid`` laden - bis ``to`` (Anteil 0..1) oder ``max_min``
    Minuten. Zeit vergeht, der Strom wird je 10-Minuten-Schritt aus Netz bzw. (nach Ausfall)
    Solar/Heimspeicher genommen und gebucht. ``ok`` False bucht nichts."""
    if not sim.alive:
        return {"ok": False, "reason": "tot"}
    try:
        b = DR._base(sim, vid)
    except DR.DriveError as e:
        return {"ok": False, "reason": str(e)}
    o = DR._ov(sim, vid)
    if o["unit"] != "kwh" or not o["cap"]:
        return {"ok": False, "reason": "Das Fahrzeug hat keinen Akku zum Laden"}
    c = find(sim, cid)
    if c is None:
        return {"ok": False, "reason": "Unbekannter Ladepunkt"}
    if at_m is not None and math.hypot(c["pos_m"][0] - at_m[0], c["pos_m"][1] - at_m[1]) > c["near_m"] + DR.ENTER_M:
        return {"ok": False, "reason": "Zu weit entfernt: geh näher an den Ladepunkt"}
    vx, vy = DR.center_m(sim, vid)
    if math.hypot(c["pos_m"][0] - vx, c["pos_m"][1] - vy) > c["near_m"]:
        return {"ok": False, "reason": "Das Fahrzeug steht zu weit vom Ladepunkt entfernt"}
    if DR.D(sim)["in"] and DR.D(sim)["vehicle"] != vid:
        return {"ok": False, "reason": "Du sitzt in einem anderen Fahrzeug"}
    to = max(0.05, min(1.0, float(to)))
    cap = o["cap"]
    start_kwh = (o["level"] or 0.0) * cap
    if start_kwh >= to * cap - 1e-6:
        return {"ok": False, "reason": "Der Akku ist schon voll genug"}
    if supply(sim, c) is None:
        why = "Der Ladepunkt hat keinen Strom" if c["kind"] != "public" else \
            "Die Ladesäule hat keinen Strom (Netz ausgefallen)"
        return {"ok": False, "reason": why}
    s = system_of(sim, c)
    st = PV._state(sim, s) if s is not None else None
    if s is not None:
        PV._catch_up(sim, s, st)                           # Speicherstand bis jetzt festschreiben
    soc = st["soc"] if st is not None and s["battery_kwh"] > 0 else 0.0
    bcap = s["battery_kwh"] if s is not None else 0.0
    isl = bool(s is not None and PV.island_ready(s, st))
    acc = accept_kw(c)
    level_kwh, elapsed = start_kwh, 0.0
    drawn = {"grid": 0.0, "pv": 0.0, "home_battery": 0.0}
    partial = False
    t0 = sim.t
    while elapsed < max_min - 1e-9:
        dt = min(STEP_MIN, max_min - elapsed)
        mid = t0 + elapsed + dt / 2.0
        h = dt / 60.0
        pmax = acc * _taper(level_kwh / cap)
        room = max(0.0, to * cap - level_kwh)
        want = min(pmax * h, room / EFF)
        frac_step = 1.0
        if want < pmax * h and pmax > 0:                   # letzter, kuerzerer Schritt
            frac_step = want / (pmax * h)
        up = PV.grid_ok(sim, mid)
        pv_w = PV.yield_w(sim, mid, s["kwp"], s["tilt"], s["az"]) if s is not None and (up or isl) else 0.0
        net_kwh = (pv_w - PV.LOAD_W) / 1000.0 * h          # Hausbilanz ohne Auto (wie PV._catch_up)
        if up:
            e_grid, e_pv, e_bat = want, 0.0, 0.0
            if bcap > 0:
                soc += net_kwh * PV.ETA if net_kwh > 0 else net_kwh / PV.ETA
        elif isl:
            direct = max(0.0, net_kwh)
            bat_out = 0.0
            if bcap > 0 and soc > RESERVE * bcap:
                bat_out = min((soc - RESERVE * bcap) * PV.ETA, BAT_MAX_KW * h)
            e_pv = min(want, direct)
            e_bat = min(want - e_pv, bat_out)
            e_grid = 0.0
            left = net_kwh - e_pv                          # Rest nach dem Auto: >0 laedt, <0 entlaedt
            if bcap > 0:
                soc += left * PV.ETA if left > 0 else left / PV.ETA
                soc -= e_bat / PV.ETA
        else:
            break
        if bcap > 0:
            soc = max(0.0, min(bcap, soc))
        draw = e_grid + e_pv + e_bat
        if draw <= 1e-9:
            partial = True
            break
        drawn["grid"] += e_grid
        drawn["pv"] += e_pv
        drawn["home_battery"] += e_bat
        level_kwh += draw * EFF
        elapsed += dt * frac_step
        if draw < want - 1e-9:                             # Strom reicht nicht fuer volle Leistung
            partial = True
        if level_kwh >= to * cap - 1e-6:
            break
    if elapsed <= 1e-9:
        return {"ok": False, "reason": "Der Ladepunkt liefert gerade keine Leistung"}
    level_kwh = min(level_kwh, cap)
    delivered = level_kwh - start_kwh
    total = sum(drawn.values())
    for src, e in drawn.items():
        if e > 1e-12:
            DR._book(sim, "kwh", src, c["id"], e)
    if total - delivered > 1e-12:
        DR._book(sim, "kwh", "charge_loss", vid, -(total - delivered))
    o["level"] = level_kwh / cap
    sim._advance(elapsed, "work")
    if st is not None:
        if bcap > 0:
            st["soc"] = soc
        st["t"] = float(sim.t)                             # Fenster ist oben schon eingerechnet
    return {"ok": True, "reason": None, "minutes": round(elapsed, 1), "added_kwh": round(delivered, 2),
            "drawn_kwh": {k: round(v, 3) for k, v in drawn.items()}, "loss_kwh": round(total - delivered, 3),
            "level": round(o["level"], 4), "full": bool(o["level"] >= 0.999),
            "partial": bool(partial and o["level"] < to - 1e-3), "charger": view(c),
            "supply": "grid" if drawn["grid"] > 0 else "island",
            "vehicle_type": b["type"]}
