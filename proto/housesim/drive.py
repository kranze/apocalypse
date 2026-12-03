"""Fahrzeuge fahren (#97): einsteigen, starten, per Klick fahren (Strasse / Gelaende / gemischt).

Sim-Kern-Modul (eisernes Prinzip): Der Client fragt nur (``plan``) und loest aus (``go``); Zeit,
Verbrauch, Festfahren und Ankunft entscheidet allein dieser Code deterministisch aus dem Seed. Das
LLM kommt nicht vor, nichts entsteht aus dem Nichts: Treibstoff steht in einer eigenen Bilanz
(``audit``), Schluessel liegen nur in Behaeltern, die der Sim-Kern beim Oeffnen ohnehin erzeugt
(Quelle ``vehicle_key``), nie frei.

Fahrzeuge sind die freien Export-Objekte aus #93 (Hex-Welt). Der Export wird nie veraendert, also
haelt ``sim.drive`` nur Abweichungen je Fahrzeug-ID (``"<Zelle>:o<Objekt>"``, zugleich die
Behaelter-ID in der Sim-Welt): Fuellstand, Schloss, Starterbatterie, kurzgeschlossen, festgefahren
und - nach einer Fahrt - die neue Position. ``overlay_export`` legt diese Abweichungen beim Liefern
der Zelle ueber den Export (Fahrzeug verschwindet am alten Ort, erscheint am neuen).
``reapply`` setzt nach dem Laden eines Spielstands die Behaelter an ihre neuen Orte.

Zustand ``sim.drive`` (nur Dicts/Listen/Zahlen, wird mit dem Spielstand gespeichert)::

    {"vehicle": id | None, "in": bool, "v": {id: Abweichung}, "own": id | None, "pending": {cid: [...]},
     "keys": {id: cid | None}, "pump": {id: Restliter}, "fuel": {"source": {..}, "sink": {..}},
     "trips": [..], "n": Fahrtenzaehler}
"""
from __future__ import annotations

import math
import random

from . import items as IT
from . import nature as NATURE
from . import travel as TR
from . import driveterrain as DT
from ..worldgen.data import TILE_M
from ..worldgen.osmworld import vehicles as VEH

MODES = ("road", "offroad", "mixed")
MODE_DE = {"road": "Straße", "offroad": "Gelände", "mixed": "gemischt"}
DRIVABLE = tuple(DT.PROFILES)                   # fahrbare Typen (Anhaenger/Fahrrad nicht)

# l bzw. kWh je 100 km auf der Strasse, Sitze, Ladeflaeche kg, Laerm je Stunde, Kurzschliessen
SPEC = {
    "car": dict(rate=7.0, seats=5, cargo=400.0, noise=3.0, wire=0.35),
    "car_electric": dict(rate=17.0, seats=5, cargo=350.0, noise=1.0, wire=0.0),
    "van": dict(rate=10.5, seats=3, cargo=1000.0, noise=3.5, wire=0.30),
    "truck": dict(rate=28.0, seats=3, cargo=6000.0, noise=5.0, wire=0.25),
    "motorcycle": dict(rate=4.5, seats=2, cargo=60.0, noise=4.0, wire=0.55),
    "tractor": dict(rate=22.0, seats=2, cargo=3000.0, noise=6.0, wire=0.65),
    "excavator": dict(rate=45.0, seats=1, cargo=0.0, noise=6.0, wire=0.55),
    "wheel_loader": dict(rate=40.0, seats=1, cargo=1500.0, noise=6.0, wire=0.55),
}
ENTER_M = 10.0                  # so nah muss die Figur am Fahrzeug stehen
JUMP_NEAR_M = 20.0
PUMP_NEAR_M = 25.0
CARGO_FUEL = 0.3                # Mehrverbrauch bei voller Ladung
ACCESS_KMH = 30.0               # Zugang Fahrzeug <-> naechster Strassenknoten (Knoten nur an Kreuzungen)
MAX_ACCESS_M = 1500.0
FLAT_BASE, FLAT_PER_DAY = 0.25, 0.03
HOTWIRE_MIN, HOTWIRE_TOOLS = 10.0, ("screwdriver", "pliers", "wrench")
BREAKIN_TOOLS = ("crowbar", "hammer", "wrench")
JUMP_LEADS, SPARE_BATTERY = "vehicle_jump_leads", "car_starter_battery"
KEY_ITEM = "car_key"
KEY_HOLDERS = ("nightstand", "kitchen_cabinet", "dresser", "shoe_rack", "sideboard", "desk",
               "wardrobe", "tool_box", "shelf")
KEY_RADIUS_T = 320              # Kacheln (80 m): Haus, in dem der Schluessel liegen kann
KEY_P = {"car": .55, "car_electric": .55, "van": .45, "truck": .35, "motorcycle": .5,
         "tractor": .3, "excavator": .15, "wheel_loader": .15}
GARAGE_EV_P, GARAGE_EMPTY_P, GARAGE_LOCKED_P = .15, .15, .25    # Garagenautos (#104)
GARAGE_KEY_P = .85              # Schluessel im Haus des Besitzers (Garagen-/Carportautos)
OWN_EV_P, OWN_EV_PV_P = .15, .5  # Haushaltsauto ist E-Auto (ohne / mit Solaranlage am Haus)
OWN_SECOND_P = .5               # zweites Auto bei Partner/Kindern im Haushalt
OWN_NO_CAR_P = .12              # Haushalt (mit Profil) ohne Auto
OWN_NEAR_M = 80.0               # zweites Haushaltsauto hoechstens so weit vom Haus
PARK_GROUND = ("grass", "park_grass", "asphalt", "sidewalk", "path", "driveway", "lot")
PUMP_L = (300.0, 4000.0)
UNSTICK_MIN, UNSTICK_SHOVEL_MIN = 25.0, 12.0
MAX_TRIPS = 30


class DriveError(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


# ------------------------------------------------------------------ Zustand
def D(sim):
    d = sim.__dict__.get("drive")
    if d is None:
        d = sim.__dict__["drive"] = {"vehicle": None, "in": False, "v": {}, "own": None,
                                     "pending": {}, "keys": {}, "pump": {},
                                     "fuel": {"source": {}, "sink": {}}, "trips": [], "n": 0}
    return d


def _cw(sim):
    cw = getattr(sim.world, "cells", None)
    if cw is None:
        raise DriveError("Fahren gibt es nur in der Hex-Welt (Server mit --cells)", 409)
    return cw


def split(vid):
    cell, _, o = str(vid).rpartition(":o")
    if not cell or not o.isdigit():
        raise DriveError(f"ungueltige Fahrzeug-ID {vid}", 404)
    return cell, int(o)


def is_garage_car(o):
    """Auto aus einem Gebaeude-Layout (Garage/Carport, #104): Objekt ``car`` im Teil-Grundriss, ohne
    ``vehicle``-Feld im Export (der Generator bleibt unveraendert)."""
    return o.get("type") == "car" and o.get("vehicle") is None and o.get("frame") is not None         and bool(o.get("loot_tag"))


def garage_vehicle(seed, vid):
    """Fahrzeugzustand eines Garagenautos: deterministisch aus Seed + ID (eigene Zufallsquelle).
    Rueckgabe ``(Typ, vehicle-Dict)`` im Format der Strassenfahrzeuge (#93)."""
    rng = random.Random(f"{seed}|gcar|{vid}")
    ev = rng.random() < GARAGE_EV_P
    level = 0.0 if rng.random() < GARAGE_EMPTY_P else round(rng.uniform(0.2, 0.8), 2)
    t = "car_electric" if ev else "car"
    v = VEH.VEHICLES[t]
    return t, {"fuel": None if ev else level, "battery": level if ev else None,
               "tank_l": None if ev else v["cap"], "battery_kwh": v["cap"] if ev else None,
               "locked": rng.random() < GARAGE_LOCKED_P, "key_in": False, "doors_open": False,
               "scene": "garage", "charge_cable": ev and rng.random() < 0.5}


def resolve(sim, vid, o):
    """Export-Objekt ``o`` mit Fahrzeugzustand: Strassenfahrzeug unveraendert, Garagenauto mit
    synthetischem Zustand, Haushaltsauto (``own``) mit dem Besitzerzustand. Sonst ``o``."""
    d = D(sim)
    own = d.get("ownv", {}).get(vid)
    if own is not None:
        return dict(o, type=own["type"], vehicle=dict(own["vehicle"]), angle=o.get("angle") or 0,
                    size_m=o.get("size_m") or [VEH.VEHICLES[own["type"]]["w"], VEH.VEHICLES[own["type"]]["l"]],
                    garage=is_garage_car(o))
    if o.get("vehicle") is not None:
        return o
    if is_garage_car(o):
        t, v = garage_vehicle(sim.seed, vid)
        return dict(o, type=t, vehicle=v, angle=0, size_m=[VEH.VEHICLES[t]["w"], VEH.VEHICLES[t]["l"]],
                    garage=True)
    return o


def _base(sim, vid):
    cell, oid = split(vid)
    cw = _cw(sim)
    if not cw.is_materialized(cell):
        raise DriveError(f"unbekanntes Fahrzeug {vid}", 404)
    for o in cw.export(cell)["objects"]:
        if o["id"] == oid:
            r = resolve(sim, vid, o)
            if r.get("vehicle") is not None:
                return r
            break
    raise DriveError(f"unbekanntes Fahrzeug {vid}", 404)


def _book(sim, unit, kind, key, amount):
    side = "source" if amount >= 0 else "sink"
    led = D(sim)["fuel"][side]
    k = f"{unit}|{kind}|{key}"
    led[k] = led.get(k, 0.0) + abs(amount)


def _ov(sim, vid):
    """Abweichungen eines Fahrzeugs (beim ersten Zugriff aus dem Export, Anfangsfuellung als
    Quelle ``initial`` gebucht)."""
    d = D(sim)
    o = d["v"].get(vid)
    if o is None:
        b = _base(sim, vid)
        v = b["vehicle"]
        unit = "kwh" if v.get("battery") is not None else "l"
        lvl = v.get("battery") if unit == "kwh" else v.get("fuel")
        cap = (v.get("battery_kwh") if unit == "kwh" else v.get("tank_l")) or 0.0
        o = d["v"][vid] = {"level": lvl, "unit": unit, "cap": cap, "locked": bool(v["locked"]),
                           "key_in": bool(v["key_in"]), "flat": None, "wired": False,
                           "attempts": 0, "stuck": 0, "moved": None}
        if lvl is not None and cap:
            _book(sim, unit, "initial", vid, lvl * cap)
    return o


def _flat(sim, vid):
    """Starterbatterie leer? Wird einmal deterministisch ausgewuerfelt (je laenger der Ausbruch
    her ist, desto wahrscheinlicher)."""
    o = _ov(sim, vid)
    if o["flat"] is None:
        p = min(0.9, FLAT_BASE + FLAT_PER_DAY * sim.day())
        o["flat"] = random.Random(f"{sim.seed}|flat|{vid}").random() < p
    return o["flat"]


def kind_of(b):
    return b["type"]


def _geom(sim, vid):
    """(Zelle, x, y, w, h, Winkel) - aktuelle Position (Abweichung vor Export); Garagenautos in
    Weltkacheln der Zelle (nicht im lokalen Raster des Teil-Grundrisses)."""
    o = D(sim)["v"].get(vid)
    if o and o.get("moved"):
        m = o["moved"]
        return m["cell"], m["x"], m["y"], m["w"], m["h"], m["angle"]
    b = _base(sim, vid)
    cell = split(vid)[0]
    x, y, w, h = b["x"], b["y"], b["w"], b["h"]
    if b.get("frame") is not None:
        from . import buildings as BL
        frames = {f["id"]: f for f in _cw(sim).export(cell).get("frames", [])}
        cx, cy = BL._world_xy(frames, b["frame"], x + w / 2.0, y + h / 2.0)
        x, y = int(round(cx - w / 2.0)), int(round(cy - h / 2.0))
    return cell, x, y, w, h, b.get("angle") or 0


def center_m(sim, vid):
    """Mitte des Fahrzeugs in globalen Metern."""
    cw = _cw(sim)
    cell, x, y, w, h, _a = _geom(sim, vid)
    return cw.frame.tile_to_m(cw.export(cell)["cell"]["origin_tile"], (x + w / 2.0 - 0.5, y + h / 2.0 - 0.5))


def view(sim, vid, at_m=None):
    """Zustand eines Fahrzeugs fuer Client und Plan (Export + Abweichungen)."""
    b = _base(sim, vid)
    t = b["type"]
    cell, x, y, w, h, ang = _geom(sim, vid)
    o = D(sim)["v"].get(vid)
    v = b["vehicle"]
    unit = "kwh" if v.get("battery") is not None else "l"
    lvl = (o["level"] if o else (v.get("battery") if unit == "kwh" else v.get("fuel")))
    cap = (v.get("battery_kwh") if unit == "kwh" else v.get("tank_l")) or 0.0
    out = {"id": vid, "type": t, "cell": cell, "x": x, "y": y, "w": w, "h": h, "angle": ang,
           "size_m": b.get("size_m"), "drivable": t in DRIVABLE, "unit": unit, "capacity": cap,
           "level": None if lvl is None else round(lvl, 4),
           "amount": None if lvl is None else round(lvl * cap, 2),
           "locked": o["locked"] if o else bool(v["locked"]),
           "key_in": o["key_in"] if o else bool(v["key_in"]),
           "wired": bool(o and o["wired"]), "stuck": bool(o and o["stuck"]),
           "moved": bool(o and o.get("moved")), "scene": v.get("scene"),
           "mine": vid in own_vehicles(sim), "garage": bool(b.get("garage")),
           "flat": None if not (o and o["flat"] is not None) else bool(o["flat"])}
    if at_m is not None:
        mx, my = center_m(sim, vid)
        out["dist_m"] = round(math.hypot(mx - at_m[0], my - at_m[1]), 1)
    return out


def _is_player(sim, vid):
    return D(sim)["vehicle"] == vid


def _spec(t):
    return SPEC[t]


# ------------------------------------------------------------------ Schluessel
def own_vehicles(sim):
    """Haushaltsautos (#104): je nach Profil keins, eins oder zwei - in der eigenen Garage/Carport
    oder am Strassenrand in der Naehe des Starthauses, mit Schluessel am Bund (``key_ring``).
    Anteil E-Auto: gering, mit Solaranlage am Haus deutlich hoeher. Deterministisch aus Seed und
    Profil; das Ergebnis (inkl. Besitzerzustand) steht in ``sim.drive`` und wird gespeichert."""
    d = D(sim)
    if "owns" in d:
        return list(d["owns"])
    if "own_done" in d:                       # Spielstand aus der Zeit vor #104
        d["owns"] = [d["own"]] if d.get("own") else []
        d.setdefault("ownv", {})
        return list(d["owns"])
    d["own_done"], d["owns"], d["ownv"], d["own"] = True, [], {}, None
    cw = getattr(sim.world, "cells", None)
    home = getattr(sim.world, "home_cell", None)
    w = sim.world
    if cw is None or not home or not cw.is_materialized(home):
        return []
    prof = getattr(sim, "profile", None)
    rng = random.Random(f"{sim.seed}|owncars")
    n = 1
    if prof is not None:
        hh = list(getattr(prof, "household", []) or [])
        n = 0 if rng.random() < OWN_NO_CAR_P else (2 if hh and rng.random() < OWN_SECOND_P else 1)
    if n == 0:
        return []
    ex = cw.export(home)
    sb = (w.meta or {}).get("start_building")
    bd = w.bld.get((home, sb)) if sb is not None else None
    ot = ex["cell"]["origin_tile"]
    if bd is not None:
        g0 = (bd["center"][0] - ot[0], bd["center"][1] - ot[1])
    else:
        g0 = (ex["width"] / 2.0, ex["height"] / 2.0)
    frames = {f["id"]: f for f in ex.get("frames", [])}
    from . import buildings as BL
    cands = []
    for o in ex["objects"]:
        gar = is_garage_car(o)
        if not gar and (o.get("vehicle") is None or o["type"] not in ("car", "car_electric")):
            continue
        cx, cy = BL._world_xy(frames, o.get("frame"), o["x"] + o["w"] / 2.0, o["y"] + o["h"] / 2.0)
        dist = math.hypot(cx - g0[0], cy - g0[1]) * TILE_M
        cands.append((dist, o["id"], o, gar))
    cands.sort(key=lambda t: (t[0], t[1]))
    pvs = getattr(w, "pv_sys", None) or {}
    p_ev = OWN_EV_PV_P if sb is not None and f"{home}:{sb}" in pvs else OWN_EV_P
    for dist, oid, o, gar in cands:
        if len(d["owns"]) >= n or (d["owns"] and dist > OWN_NEAR_M):
            break
        vid = f"{home}:o{oid}"
        r = random.Random(f"{sim.seed}|ownev|{vid}")
        ev = o.get("type") == "car_electric" or r.random() < p_ev
        t = "car_electric" if ev else "car"
        spec = VEH.VEHICLES[t]
        lvl = round(r.uniform(0.45, 0.9), 2)
        d["ownv"][vid] = {"type": t, "vehicle": {
            "fuel": None if ev else lvl, "battery": lvl if ev else None,
            "tank_l": None if ev else spec["cap"], "battery_kwh": spec["cap"] if ev else None,
            "locked": True, "key_in": False, "doors_open": False, "scene": "own",
            "charge_cable": ev}}
        d["owns"].append(vid)
    d["own"] = d["owns"][0] if d["owns"] else None
    return list(d["owns"])


def own_vehicle(sim):
    """Das erste Haushaltsauto (Kompatibilitaet): ID oder None."""
    own = own_vehicles(sim)
    return own[0] if own else None


def held_key(sim, vid):
    """Schluessel in der Hand? Der Bund (``key_ring`` mit ``car``) oeffnet alle Haushaltsautos,
    ein Einzelschluessel (``car_key``) genau sein Fahrzeug."""
    if sim.has_key_for("car") and vid in own_vehicles(sim):
        return True
    for s in sim.inv + sim.personal:
        if s["item"] == KEY_ITEM and s.get("vehicle") == vid:
            return True
    return False


def has_key(sim, vid):
    return held_key(sim, vid) or bool(_ov(sim, vid)["key_in"])


def assign_key_spot(sim, vid):
    """Deterministisch: Liegt der Schluessel in einem Haus in der Naehe, und in welchem Behaelter?
    Nur ungeoeffnete Behaelter; der Schluessel entsteht beim ersten Oeffnen (``pending_stacks``)."""
    d = D(sim)
    if vid in d["keys"]:
        return d["keys"][vid]
    d["keys"][vid] = None
    if vid in own_vehicles(sim):              # Haushaltsauto: Schluessel hat die Figur am Bund
        return None
    b = _base(sim, vid)
    rng = random.Random(f"{sim.seed}|vkey|{vid}")
    if rng.random() >= (GARAGE_KEY_P if b.get("garage") else KEY_P.get(b["type"], 0.3)):
        return None
    w = sim.world
    cell, x, y, ww, hh, _a = _geom(sim, vid)
    cw = _cw(sim)
    g = cw.global_tile(cell, (x + ww / 2.0, y + hh / 2.0))
    cands = []
    for key, bd in sorted(w.bld.items()):
        dist = math.hypot(bd["center"][0] - g[0], bd["center"][1] - g[1])
        if dist > KEY_RADIUS_T or bd.get("type") in ("garage", "carport", "shed"):
            continue
        for cid in bd["containers"]:
            c = w.containers[cid]
            if c.otype in KEY_HOLDERS and cid not in sim.contents:
                cands.append((dist, cid))
    if not cands:
        return None
    cands.sort()
    cid = rng.choice([c for _d, c in cands[:3]])
    d["keys"][vid] = cid
    d["pending"].setdefault(cid, []).append(vid)
    return cid


def pending_stacks(sim, cid):
    """Schluessel-Staende fuer einen Behaelter, der gerade erzeugt wird (Hook in ``Sim._generate``)."""
    d = sim.__dict__.get("drive")
    if not d or cid not in d["pending"]:
        return []
    out = []
    for vid in d["pending"].pop(cid):
        st = sim._stack(KEY_ITEM, 1)
        st["vehicle"] = vid
        out.append(st)
    return out


# ------------------------------------------------------------------ Aktionen am Fahrzeug
def _near(sim, vid, at_m, radius):
    if at_m is None:
        return True
    mx, my = center_m(sim, vid)
    return math.hypot(mx - at_m[0], my - at_m[1]) <= radius


def _tool(sim, names):
    return next((n for n in names if sim.count(n)), None)


def _skill(sim):
    sk = (sim.profile.skills if getattr(sim, "profile", None) else None) or {}
    return max(sk.get("mechanik", 0.0), sk.get("elektrik", 0.0))


def start_state(sim, vid):
    """Was fehlt zum Losfahren? (nur lesend)"""
    b = _base(sim, vid)
    o = _ov(sim, vid)
    t = b["type"]
    sp = SPEC.get(t)
    tool = _tool(sim, HOTWIRE_TOOLS)
    can_wire = bool(sp and sp["wire"] > 0 and tool)
    p_wire = min(0.95, sp["wire"] + 0.5 * _skill(sim)) if can_wire else 0.0
    flat = _flat(sim, vid)
    donor = _jump_donor(sim, vid, None)
    return {"key": has_key(sim, vid), "wired": o["wired"], "flat": flat,
            "empty": not (o["level"] or 0.0) > 0.0, "locked": o["locked"],
            "can_hotwire": can_wire, "p_hotwire": round(p_wire, 2), "hotwire_tool": tool,
            "leads": bool(sim.count(JUMP_LEADS)),
            "can_jump": bool(flat and sim.count(JUMP_LEADS) and (donor or sim.count(SPARE_BATTERY))),
            "can_break_in": bool(o["locked"] and _tool(sim, BREAKIN_TOOLS)),
            "key_spot": D(sim)["keys"].get(vid) is not None}


def ready(sim, vid):
    """(ok, Grund) - kann der Motor jetzt laufen?"""
    st = start_state(sim, vid)
    if not st["key"] and not st["wired"]:
        return False, "Kein Schlüssel: kurzschließen oder den Schlüssel suchen"
    if st["flat"]:
        return False, "Die Starterbatterie ist leer: Starthilfe nötig"
    if st["empty"]:
        return False, "Tank bzw. Akku ist leer"
    return True, None


def enter(sim, vid, at_m=None):
    """Einsteigen. Verschlossene Fahrzeuge lassen sich nur mit Schluessel oeffnen (oder aufbrechen)."""
    if not sim.alive:
        return {"ok": False, "reason": "tot"}
    b = _base(sim, vid)
    if b["type"] not in DRIVABLE:
        return {"ok": False, "reason": "Das lässt sich nicht fahren"}
    d = D(sim)
    if d["in"] and d["vehicle"] != vid:
        return {"ok": False, "reason": "Du sitzt schon in einem anderen Fahrzeug"}
    if not _near(sim, vid, at_m, ENTER_M):
        return {"ok": False, "reason": "Zu weit entfernt: geh näher ans Fahrzeug"}
    o = _ov(sim, vid)
    assign_key_spot(sim, vid)
    if o["locked"] and not held_key(sim, vid):
        return {"ok": False, "reason": "Das Fahrzeug ist verschlossen (Schlüssel suchen oder aufbrechen)",
                "start": start_state(sim, vid)}
    o["locked"] = False
    d["vehicle"], d["in"] = vid, True
    sim._advance(0.5, "work")
    return {"ok": True, "reason": None, "vehicle": view(sim, vid, at_m), "start": start_state(sim, vid)}


def leave(sim):
    d = D(sim)
    if not d["in"]:
        return {"ok": False, "reason": "Du sitzt in keinem Fahrzeug"}
    d["in"] = False
    sim._advance(0.3, "work")
    return {"ok": True, "reason": None}


def break_in(sim, vid, at_m=None):
    """Scheibe einschlagen/aufhebeln: Werkzeug mit Kraft, laut, deterministisch (3 Versuche)."""
    o = _ov(sim, vid)
    if not _near(sim, vid, at_m, ENTER_M):
        return {"ok": False, "reason": "Zu weit entfernt"}
    if not o["locked"]:
        return {"ok": False, "reason": "Das Fahrzeug ist offen"}
    tool = _tool(sim, BREAKIN_TOOLS)
    if not tool:
        return {"ok": False, "reason": "Dazu fehlt ein Werkzeug (Brecheisen, Hammer, Schraubenschlüssel)"}
    o["attempts_in"] = o.get("attempts_in", 0) + 1
    force = IT.info(tool).get("force", 1.0)
    p = min(0.95, 0.35 + 0.2 * force)
    ok = random.Random(f"{sim.seed}|breakin|{vid}|{o['attempts_in']}").random() < p
    sim._advance(3.0, "work")
    sim._make_noise(2.0)
    if ok:
        o["locked"] = False
    return {"ok": ok, "reason": None if ok else "Es klappt nicht, noch einmal versuchen",
            "tool": tool, "minutes": 3.0}


FORCE_MIN_FORCE = 1.0                   # Werkzeug muss mindestens so viel Kraft haben (Scheibe/Tuer aufhebeln)
BREAKIN_TOOL = dict(minutes=4.0, noise=3.0)
BREAKIN_BARE = dict(minutes=8.0, noise=6.0, injury=0.3)     # Faust/Ellbogen gegen die Scheibe


def _vehicle_row(sim, cid):
    """(Basis, Abweichung|None) eines fahrbaren Fahrzeug-Behaelters oder None (ohne Nebenwirkung)."""
    c = sim.world.containers.get(cid)
    if c is None or ":o" not in str(cid) or c.tag not in VEH.VEHICLE_TAGS:
        return None
    try:
        b = _base(sim, cid)
    except DriveError:
        return None
    if b["type"] not in DRIVABLE:
        return None
    return b, D(sim)["v"].get(cid)


def vehicle_locked(sim, cid):
    """Ist ``cid`` ein verschlossenes Fahrzeug, das die Figur nicht mit Schluessel oeffnen kann?
    Dann laesst es sich nicht durchsuchen (#109)."""
    row = _vehicle_row(sim, cid)
    if row is None:
        return False
    b, o = row
    locked = o["locked"] if o else bool(b["vehicle"]["locked"])
    return bool(locked and not held_key(sim, cid))


def force_vehicle(sim, cid, tool=None):
    """Fahrzeug aufbrechen (Sim-Primitiv ``force`` mit Ziel ``veh:<id>``): mit Werkzeug (Brecheisen,
    Hammer ...) oder mit blossen Haenden (laut, Verletzungsrisiko, Handschuhe halbieren es). Wie bei
    Tueren gelingt es sicher; danach ist das Fahrzeug offen (Schluessel/Kurzschliessen wie gehabt)."""
    args = ("veh:" + str(cid), tool)
    if not sim.alive:
        return sim._fail("force", args, "tot")
    row = _vehicle_row(sim, cid)
    if row is None:
        return sim._fail("force", args, "kein Fahrzeug")
    if sim.world.containers[cid].node != sim.pos:
        return sim._fail("force", args, "du bist nicht am Fahrzeug")
    b, o0 = row
    if not (o0["locked"] if o0 else bool(b["vehicle"]["locked"])):
        return sim._fail("force", args, "nicht verschlossen")
    if tool is None:
        spec = BREAKIN_BARE
    else:
        if sim.count(tool) < 1 or IT.info(tool).get("force", 0.0) < FORCE_MIN_FORCE:
            return sim._fail("force", args, f"{tool} taugt nicht zum Aufbrechen")
        spec = dict(BREAKIN_TOOL, injury=0.0)
    o = _ov(sim, cid)
    sim._advance(spec["minutes"], "work")
    if not sim.alive:
        return sim._ok("force", args, spec["minutes"], died=True)
    o["locked"] = False
    sim._make_noise(spec["noise"])
    sim.stats["forced"] += 1
    inj = spec["injury"]
    if inj and any(x["item"] == "work_gloves" and x.get("worn") for x in sim.personal):
        inj *= 0.5
    injured = False
    if inj and sim.rng_force.random() < inj:
        sim.hp -= 0.2
        injured = True
        sim.stats["injuries"] += 1
        if sim.hp <= 0:
            sim._die("injury")
    return sim._ok("force", args, spec["minutes"], noise=spec["noise"], injured=injured, vehicle=cid)


def key_to_corpse(sim, vid, bag_cid):
    """Der Schluessel eines Fahrzeugs liegt beim toten Fahrer (#109): statt im Haus in dessen
    Geldbeutel/Tasche. Nur wenn noch kein Schluessel existiert; entsteht erst beim Oeffnen des
    Behaelters (``pending_stacks``, Quelle ``vehicle_key``). Rueckgabe: ob es geklappt hat."""
    try:
        row = _vehicle_row(sim, vid)
        if row is None or (row[1]["key_in"] if row[1] else row[0]["vehicle"]["key_in"]):
            return False
        d = D(sim)
        if vid in own_vehicles(sim):
            return False
        old = d["keys"].get(vid)
        if old:
            if vid in d["pending"].get(old, ()):
                d["pending"][old].remove(vid)           # Schluessel war fuer ein Haus vorgesehen
            else:
                return False                            # existiert schon (Behaelter schon geoeffnet)
        d["keys"][vid] = bag_cid
        d["pending"].setdefault(bag_cid, []).append(vid)
        return True
    except DriveError:
        return False


def hotwire(sim, vid, at_m=None):
    """Kurzschliessen: Werkzeug + Faehigkeit (Mechanik/Elektrik); Zeit und etwas Laerm je Versuch."""
    if not sim.alive:
        return {"ok": False, "reason": "tot"}
    o = _ov(sim, vid)
    b = _base(sim, vid)
    if not D(sim)["in"] or D(sim)["vehicle"] != vid:
        return {"ok": False, "reason": "Steig erst ein"}
    sp = SPEC.get(b["type"])
    if not sp or sp["wire"] <= 0:
        return {"ok": False, "reason": "Dieses Fahrzeug lässt sich nicht kurzschließen"}
    if o["wired"] or held_key(sim, vid) or o["key_in"]:
        return {"ok": False, "reason": "Das ist nicht nötig"}
    tool = _tool(sim, HOTWIRE_TOOLS)
    if not tool:
        return {"ok": False, "reason": "Dazu fehlt ein Werkzeug (Schraubenzieher, Zange, Schraubenschlüssel)"}
    o["attempts"] += 1
    p = min(0.95, sp["wire"] + 0.5 * _skill(sim))
    ok = random.Random(f"{sim.seed}|hotwire|{vid}|{o['attempts']}").random() < p
    sim._advance(HOTWIRE_MIN, "work")
    sim._make_noise(0.5)
    if ok:
        o["wired"] = True
    return {"ok": ok, "reason": None if ok else "Es funkt nur kurz, kein Leben im Anlasser",
            "p": round(p, 2), "tool": tool, "minutes": HOTWIRE_MIN}


def _jump_donor(sim, vid, at_m):
    """Anderes Fahrzeug mit lebender Starterbatterie in der Naehe (Id oder None)."""
    cw = getattr(sim.world, "cells", None)
    if cw is None:
        return None
    cell, *_ = _geom(sim, vid)
    mx, my = center_m(sim, vid)
    best = None
    for o in cw.export(cell)["objects"]:
        v = o.get("vehicle")
        did = f"{cell}:o{o['id']}"
        if v is None or did == vid or o["type"] not in DRIVABLE:
            continue
        m = D(sim)["v"].get(did)
        if m and m.get("moved"):
            continue
        cx, cy = cw.frame.tile_to_m(cw.export(cell)["cell"]["origin_tile"],
                                    (o["x"] + o["w"] / 2.0 - 0.5, o["y"] + o["h"] / 2.0 - 0.5))
        dist = math.hypot(cx - mx, cy - my)
        if dist <= JUMP_NEAR_M and not _flat(sim, did) and (best is None or (dist, did) < best):
            best = (dist, did)
    return best[1] if best else None


def jump_start(sim, vid, at_m=None):
    """Starthilfe: Starthilfekabel plus ein zweites Fahrzeug in der Naehe oder eine Ersatzbatterie."""
    o = _ov(sim, vid)
    if not _near(sim, vid, at_m, ENTER_M):
        return {"ok": False, "reason": "Zu weit entfernt"}
    if not _flat(sim, vid):
        return {"ok": False, "reason": "Die Starterbatterie ist nicht leer"}
    if not sim.count(JUMP_LEADS):
        return {"ok": False, "reason": "Dazu fehlt ein Starthilfekabel"}
    donor = _jump_donor(sim, vid, at_m)
    src = "vehicle" if donor else ("battery" if sim.count(SPARE_BATTERY) else None)
    if src is None:
        return {"ok": False, "reason": "Dazu braucht es ein zweites Fahrzeug mit voller Batterie "
                                       "oder eine Ersatzbatterie in der Nähe"}
    sim._advance(8.0, "work")
    o["flat"] = False
    return {"ok": True, "reason": None, "source": src, "donor": donor, "minutes": 8.0}


# ------------------------------------------------------------------ Tanken
def _canisters(sim):
    return [s for s in sim.inv if s["item"] == "fuel_canister"]


def canister_l(sim):
    return TR.canister_l(sim)


def pumps_near(sim, vid):
    """Zapfsaeulen im Umkreis des Fahrzeugs (gleiche Zelle): [(id, Abstand_m)]."""
    cw = _cw(sim)
    cell, *_ = _geom(sim, vid)
    ot = cw.export(cell)["cell"]["origin_tile"]
    mx, my = center_m(sim, vid)
    out = []
    for o in cw.export(cell)["objects"]:
        if o["type"] != "fuel_pump":
            continue
        px, py = cw.frame.tile_to_m(ot, (o["x"] + o["w"] / 2.0 - 0.5, o["y"] + o["h"] / 2.0 - 0.5))
        dist = math.hypot(px - mx, py - my)
        if dist <= PUMP_NEAR_M:
            out.append((f"{cell}:p{o['id']}", dist))
    return sorted(out, key=lambda t: (t[1], t[0]))


def _pump_left(sim, pid):
    pumps = D(sim)["pump"]
    if pid not in pumps:
        pumps[pid] = round(random.Random(f"{sim.seed}|pump|{pid}").uniform(*PUMP_L), 1)
    return pumps[pid]


def refuel(sim, vid, source="canister", at_m=None):
    """Tanken aus Kanistern (``source`` ``canister``) oder an einer Zapfsaeule (``pump``; braucht
    Strom, Vorrat je Saeule endlich). Bilanz: Quelle ``canister``/``pump``, kein Gratis-Sprit.
    Elektrofahrzeuge laden hier nicht (kein Netzteil-Modell)."""
    if not sim.alive:
        return {"ok": False, "reason": "tot"}
    o = _ov(sim, vid)
    if o["unit"] != "l" or not o["cap"]:
        return {"ok": False, "reason": "Dieses Fahrzeug tankt keinen Kraftstoff"}
    if not _near(sim, vid, at_m, ENTER_M * 2):
        return {"ok": False, "reason": "Zu weit entfernt"}
    cap = o["cap"]
    room = cap * (1.0 - (o["level"] or 0.0))
    if room < 0.5:
        return {"ok": False, "reason": "Der Tank ist voll"}
    if source == "pump":
        near = pumps_near(sim, vid)
        if not near:
            return {"ok": False, "reason": "Keine Zapfsäule in der Nähe des Fahrzeugs"}
        if not sim.power_ok():
            return {"ok": False, "reason": "Die Zapfsäule hat keinen Strom"}
        pid = near[0][0]
        take = min(room, _pump_left(sim, pid))
        if take <= 0.5:
            return {"ok": False, "reason": "Die Zapfsäule ist leer"}
        D(sim)["pump"][pid] = round(_pump_left(sim, pid) - take, 3)
        o["level"] = min(1.0, (o["level"] or 0.0) + take / cap)
        _book(sim, "l", "pump", pid, take)
        minutes = 3.0 + take / 20.0
        sim._advance(minutes, "refuel")
        return {"ok": True, "reason": None, "added_l": round(take, 2), "minutes": round(minutes, 1),
                "source": "pump", "level": round(o["level"], 4)}
    # Kanister
    added, minutes = 0.0, 0.0
    for s in _canisters(sim):
        for _ in range(s["qty"]):
            fill = (s.get("state") or {}).get("fill_level", 1.0)
            r_now = cap * (1.0 - (o["level"] or 0.0))
            if fill <= 0 or r_now <= 0.05:
                continue
            take = min(r_now, TR.CANISTER_L * fill)
            o["level"] = min(1.0, (o["level"] or 0.0) + take / cap)
            s.setdefault("state", {})["fill_level"] = max(0.0, fill - take / TR.CANISTER_L)
            _book(sim, "l", "canister", "fuel_canister", take)
            added += take
            minutes += TR.POUR_MIN_PER_CANISTER
            if s["qty"] > 1:
                break
    if added <= 0:
        return {"ok": False, "reason": "Kein Kraftstoff im Kanister"}
    sim._advance(minutes, "refuel")
    return {"ok": True, "reason": None, "added_l": round(added, 2), "minutes": round(minutes, 1),
            "source": "canister", "level": round(o["level"], 4)}


def unstick(sim, vid=None):
    """Festgefahrenes Fahrzeug freischaufeln (Schaufel/Seil helfen); nach drei Fehlschlaegen sicher."""
    d = D(sim)
    vid = vid or d["vehicle"]
    if not vid:
        return {"ok": False, "reason": "Kein Fahrzeug"}
    o = _ov(sim, vid)
    if not o["stuck"]:
        return {"ok": False, "reason": "Das Fahrzeug steckt nicht fest"}
    shovel, rope = sim.count("shovel"), sim.count("rope")
    wx = NATURE.ground_at(sim, sim.t)
    p = 0.4 + 0.3 * bool(shovel) + 0.15 * bool(rope) - 0.2 * wx["wet"] - 0.2 * min(1.0, wx["snow_cm"] / 15.0)
    o["stuck_tries"] = o.get("stuck_tries", 0) + 1
    ok = o["stuck_tries"] >= 3 or random.Random(
        f"{sim.seed}|unstick|{vid}|{o['stuck_tries']}").random() < p
    minutes = UNSTICK_SHOVEL_MIN if shovel else UNSTICK_MIN
    sim._advance(minutes, "work")
    sim._make_noise(1.0)
    if ok:
        o["stuck"], o["stuck_tries"] = 0, 0
    return {"ok": ok, "reason": None if ok else "Die Räder drehen durch, noch einmal versuchen",
            "minutes": minutes, "p": round(max(0.05, min(0.95, p)), 2)}


# ------------------------------------------------------------------ Last
def cargo_kg(sim, vid):
    """Masse im Fahrzeugbehaelter (geoeffnet) plus Traglast der Figur."""
    mass = sum(IT.info(s["item"])["mass"] * s["qty"] for s in sim.contents.get(vid, ()))
    return mass + (sim.load() if D(sim)["in"] else 0.0)


def cargo_frac(sim, vid):
    cap = SPEC.get(_base(sim, vid)["type"], {}).get("cargo", 0.0)
    return min(1.0, cargo_kg(sim, vid) / cap) if cap > 0 else 0.0


def passengers(sim):
    """Mitfahrer, die der Figur folgen (Haustiere), Anzahl."""
    return sum(1 for p in getattr(sim, "pets", {}).values() if p.get("status") == "folgt")


# ------------------------------------------------------------------ Unfallszenen (Strassen sperren)
def crash_points(cw):
    """Unfallszenen-Fahrzeuge aller angelegten Zellen: [(x_m, y_m, Zelle)] (Zwischenspeicher je
    Zellmenge)."""
    cells = tuple(sorted(cw.materialized()))
    cache = getattr(cw, "_drive_crash", None)
    if cache and cache[0] == cells:
        return cache[1]
    pts = []
    for c in cells:
        try:
            ex = cw.export(c)
        except Exception:  # noqa: BLE001
            continue
        ot = ex["cell"]["origin_tile"]
        for o in ex["objects"]:
            v = o.get("vehicle")
            if v and v.get("scene") == "crash":
                x, y = cw.frame.tile_to_m(ot, (o["x"] + o["w"] / 2.0 - 0.5, o["y"] + o["h"] / 2.0 - 0.5))
                pts.append((x, y, c))
    cw._drive_crash = (cells, pts)
    return pts


def crash_edges(cw, net, pts=None, radius_m=7.0):
    """Strassenkanten, auf denen eine Unfallszene (>= 2 Wracks im Umkreis) steht."""
    pts = crash_points(cw) if pts is None else pts
    if len(pts) < 2:
        return set()
    key = (len(pts), tuple(p[:2] for p in pts[:3]))
    cache = getattr(net, "_crash", None)
    if cache and cache[0] == key:
        return cache[1]
    close = [p for p in pts if sum(1 for q in pts if math.hypot(p[0] - q[0], p[1] - q[1]) <= 15.0) >= 2]
    out = set()
    fr = cw.frame
    for p in close:
        for e in net.g.edges:
            g0 = e["geom"][0]
            gx, gy = fr.to_m(g0[0], g0[1])
            if abs(gx - p[0]) > 400 or abs(gy - p[1]) > 400:
                continue
            seg = [fr.to_m(la, lo) for la, lo in e["geom"]]
            for a, b in zip(seg, seg[1:]):
                if _dist_seg(p[0], p[1], a, b) <= radius_m:
                    out.add(e["eid"])
                    break
    net._crash = (key, out)
    return out


def _dist_seg(px, py, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = 0.0 if L <= 1e-9 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


# ------------------------------------------------------------------ Planung
def _weather(sim):
    g = NATURE.ground_at(sim, sim.t)
    return g["wet"], g["snow_cm"]


def _terrain(cw, net, bbox, pts):
    key = (tuple(round(v / 50.0) for v in bbox), len(cw.materialized()))
    cache = getattr(cw, "_drive_terrain", None)
    if cache is None:
        cache = cw._drive_terrain = {}
    t = cache.get(key)
    if t is None:
        t = DT.build_from_world(cw, net, bbox)
        for (x, y, _c) in pts:
            t.paint_disc(x, y, t.cell_m, DT.WRECK, only_over=(DT.ROAD,))
        if len(cache) > 3:
            cache.pop(next(iter(cache)))
        cache[key] = t
    return t


def _point_at(points, frac):
    """Punkt bei Anteil ``frac`` der Strecke entlang der Polylinie (Meter)."""
    if not points:
        return None
    total = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))
    if total <= 1e-9 or frac <= 0:
        return points[0], 0.0
    target, acc = total * min(1.0, frac), 0.0
    for a, b in zip(points, points[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if acc + L >= target and L > 0:
            t = (target - acc) / L
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), math.degrees(
                math.atan2(b[0] - a[0], -(b[1] - a[1]))) % 360.0
        acc += L
    a, b = points[-2], points[-1]
    return points[-1], math.degrees(math.atan2(b[0] - a[0], -(b[1] - a[1]))) % 360.0


def _plan_mode(sim, cw, net, vid, dest, mode):
    """Plan eines Modus. Rueckgabe dict (oeffentliche Felder + ``_``-Felder fuer ``go``)."""
    b = _base(sim, vid)
    t = b["type"]
    base = {"mode": mode, "label": MODE_DE[mode], "available": False, "reason": None}
    if t not in DRIVABLE:
        base["reason"] = "Das Fahrzeug lässt sich nicht fahren"
        return base
    prof = DT.PROFILES[t]
    o = _ov(sim, vid)
    sp = SPEC[t]
    wet, snow = _weather(sim)
    load = cargo_frac(sim, vid)
    mx, my = center_m(sim, vid)
    dx, dy = cw.frame.to_m(dest["lat"], dest["lon"])
    air = math.hypot(dx - mx, dy - my)
    pts_m, segs, cons_w, hazard, snapped = None, None, 1.0, 0.0, (False, False)
    if mode == "road":
        vlat, vlon = cw.frame.to_ll(mx, my)
        a, da = net.nearest(vlat, vlon, "car")
        bn, db_ = net.nearest(dest["lat"], dest["lon"], "car")
        if a is None or bn is None:
            base["reason"] = "kein Straßennetz für Fahrzeuge"
            return base
        if (da or 0.0) > MAX_ACCESS_M:
            base["reason"] = "Das Fahrzeug steht weit abseits der Straße: Gelände wählen"
            return base
        blocked = crash_edges(cw, net)
        cap = min(prof.road_cap_kmh, 110.0)
        free = TR.route(net, a, bn, "car", None, cap_kmh=cap, factor=prof.road_factor)
        if free is None:
            base["reason"] = "kein Weg im Straßennetz"
            return base
        real = TR.route(net, a, bn, "car", sim.seed, extra_blocked=blocked, cap_kmh=cap,
                        factor=prof.road_factor)
        hits = [{"eid": e, "hw": net.by_eid[e]["hw"], "lat": round(TR._mid(net, e)[0], 6),
                 "lon": round(TR._mid(net, e)[1], 6),
                 "kind": ("ein Unfall mit Wracks" if e in blocked
                          else TR.block_kind(sim.seed, net.by_eid[e], "car"))}
                for e in free["eids"] if e in blocked or TR.is_blocked(sim.seed, net.by_eid[e], "car")]
        if real is None:
            base.update(reason="Der Weg ist versperrt, kein Umweg möglich", detour={"blocked": hits})
            return base
        acc_m = ((da or 0.0) + (db_ or 0.0)) * TR.ACCESS_DETOUR
        wf = DT.weather_factor(prof, DT.ROAD, wet, snow)
        minutes = real["minutes"] / wf + acc_m / (ACCESS_KMH * 1000.0 / 60.0)
        dist = real["length_m"] + acc_m
        poly_ll = TR.polyline(net, real)
        pts_m = [(mx, my)] + [cw.frame.to_m(la, lo) for la, lo in poly_ll] + [(dx, dy)]
        cons_w = 1.0
        hazard = DT.hazard_per_km(prof, DT.ROAD, wet, snow) * dist / 1000.0
        segs = [(dist, DT.ROAD, minutes)]
        detour = {"extra_m": round(real["length_m"] - free["length_m"], 1),
                  "extra_min": round(real["minutes"] - free["minutes"], 1), "blocked": hits}
    else:
        if air > DT.MAX_AIR_M:
            base["reason"] = f"Zu weit fürs Gelände (höchstens {DT.MAX_AIR_M / 1000:.0f} km Luftlinie)"
            return base
        pad = max(250.0, 0.3 * air)
        bbox = (min(mx, dx) - pad, min(my, dy) - pad, max(mx, dx) + pad, max(my, dy) + pad)
        terr = _terrain(cw, net, bbox, crash_points(cw))
        r = DT.route(terr, t, (mx, my), (dx, dy), mode, wet, snow, load)
        if r.get("error"):
            base["reason"] = r["error"]
            return base
        pts_m, segs, cons_w, hazard, snapped = r["points"], r["segs"], r["cons"], r["hazard"], r["snapped"]
        dist, minutes = r["dist_m"], r["minutes"]
        detour = None
    km = dist / 1000.0
    energy = km * sp["rate"] / 100.0 * cons_w * (1.0 + CARGO_FUEL * load)
    have = (o["level"] or 0.0) * (o["cap"] or 0.0)
    unit = o["unit"] if sp else "l"
    per_km = sp["rate"] / 100.0 * cons_w * (1.0 + CARGO_FUEL * load)
    out = dict(base, distance_m=round(dist, 1), minutes=round(minutes, 1),
               fuel={"unit": unit, "need": round(energy, 2), "have": round(have, 2),
                     "capacity": o["cap"], "range_km": round(have / per_km, 1) if per_km else None,
                     "per_100km": round(per_km * 100, 1)},
               stuck_p=round(1.0 - math.exp(-hazard), 3), noise=_noise_word(sp["noise"] * minutes / 60.0),
               polyline=_thin_ll(cw, pts_m), polyline_m=_thin_m(pts_m), warnings=[], air_m=round(air, 1),
               classes=_class_share(segs), detour=detour,
               _pts=pts_m, _segs=segs, _hazard=hazard, _cons=cons_w, _energy=energy, _load=load,
               _minutes=minutes, _dist=dist)
    out["available"] = True
    if snapped[0] or snapped[1]:
        out["warnings"].append("Start oder Ziel liegt im unbefahrbaren Gelände: Fahrt endet am nächsten befahrbaren Punkt")
    if energy > have + 1e-9:
        out["available"] = False
        out["reason"] = (f"{'Kraftstoff' if unit == 'l' else 'Akku'} reicht nicht: braucht "
                         f"{energy:.1f} {'l' if unit == 'l' else 'kWh'}, vorhanden {have:.1f}")
    elif energy > have * 0.85:
        out["warnings"].append("Der Tank reicht gerade so")
    if out["stuck_p"] >= 0.15:
        out["warnings"].append(f"Gefahr, steckenzubleiben ({round(out['stuck_p'] * 100)} %)")
    return out


def _noise_word(v):
    return "leise" if v < 0.8 else ("mittel" if v < 3.0 else "laut")


def _class_share(segs):
    tot = sum(s[0] for s in segs) or 1.0
    acc = {}
    for d_, cls, _m in segs:
        acc[DT.NAMES[cls]] = acc.get(DT.NAMES[cls], 0.0) + d_
    return {k: round(v / tot, 2) for k, v in sorted(acc.items(), key=lambda kv: -kv[1])}


def _thin_ll(cw, pts, limit=TR.MAX_POLYLINE):
    ll = [list(cw.frame.to_ll(x, y)) for x, y in pts]
    ll = [[round(a, 6), round(b, 6)] for a, b in ll]
    return TR.thin(ll, limit)


def _thin_m(pts, limit=TR.MAX_POLYLINE):
    """Route in globalen Metern (x Ost, y Sued) wie die Uebersichtskarte, fuer die Fahranimation."""
    return TR.thin([[round(x, 1), round(y, 1)] for x, y in pts], limit)


def _cut(pts, frac):
    """Polylinie bis zum Streckenanteil ``frac`` (Ende = interpolierter Punkt)."""
    if frac >= 1.0 or len(pts) < 2:
        return list(pts)
    total = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))
    target, acc, out = total * frac, 0.0, [pts[0]]
    for a, b in zip(pts, pts[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if acc + L >= target and L > 0:
            t = (target - acc) / L
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            return out
        out.append(b)
        acc += L
    return out


def _pub(m):
    return {k: v for k, v in m.items() if not k.startswith("_")}


def plan(sim, spec, mode=None, at_m=None):
    """Plan je Modus (nur lesend). ``mode`` None = alle drei."""
    cw = getattr(sim.world, "cells", None)
    if cw is None:
        return {"available": False, "reason": "Fahren gibt es nur in der Hex-Welt (Server mit --cells)",
                "modes": {}}
    d = D(sim)
    if not d["vehicle"] or not d["in"]:
        return {"available": False, "reason": "Du sitzt in keinem Fahrzeug", "modes": {}}
    vid = d["vehicle"]
    dest = TR.resolve_destination(cw, spec)
    net = TR.get_net(cw)
    ok, why = ready(sim, vid)
    res = {"available": True, "reason": None, "vehicle": view(sim, vid, at_m),
           "start": start_state(sim, vid), "ready": ok, "ready_reason": why,
           "destination": dict(dest, materialized=TR._dest_materialized(cw, dest)), "modes": {},
           "recommended": None}
    for m in ([mode] if mode else MODES):
        if m not in MODES:
            raise DriveError("mode: road | offroad | mixed")
        res["modes"][m] = _pub(_plan_mode(sim, cw, net, vid, dest, m))
    okm = [(v["minutes"], k) for k, v in res["modes"].items() if v["available"]]
    res["recommended"] = min(okm)[1] if okm else None
    if not ok:
        res["reason"] = why
    return res


# ------------------------------------------------------------------ Fahrt
def _park(sim, cell, gx, gy, ang, kind):
    """Freier Stellplatz fuer ``kind`` nahe (gx, gy) (globale Meter) in ``cell`` (Kacheln des
    Zellrasters). Rueckgabe (x, y, w, h) oder None."""
    cw = _cw(sim)
    ex = cw.export(cell)
    W = ex["width"]
    ot = ex["cell"]["origin_tile"]
    tx, ty = gx / TILE_M - ot[0], gy / TILE_M - ot[1]
    gr = sim.world.cell_grids.get(cell)
    clear = gr.clear[None] if gr else None
    import base64
    ground = base64.b64decode(ex["ground"])
    names = ex["legend"]["ground"]
    okg = {i for i, n in enumerate(names) if n in PARK_GROUND}
    v = VEH.VEHICLES[kind]
    occ = set()
    for o in ex["objects"]:
        if o.get("blocks") and o.get("frame") is None:
            for yy in range(o["y"], o["y"] + o["h"]):
                for xx in range(o["x"], o["x"] + o["w"]):
                    occ.add((xx, yy))
    for r in range(0, 70, 2):
        best = None
        for dy in range(-r, r + 1, 2):
            for dx in range(-r, r + 1, 2):
                if max(abs(dx), abs(dy)) != r:
                    continue
                x0, y0, w, h, inner, box = VEH.footprint(tx + dx, ty + dy, ang, v["w"], v["l"])
                if x0 < 2 or y0 < 2 or x0 + w > W - 2 or y0 + h > W - 2:
                    continue
                if all(ground[y * W + x] in okg and (x, y) not in occ
                       and (clear is None or clear[y * W + x]) for (x, y) in inner):
                    dd = (dx * dx + dy * dy, y0, x0)
                    if best is None or dd < best[0]:
                        best = (dd, (x0, y0, w, h))
        if best:
            return best[1]
    return None


def _move_container(sim, vid, cell, x, y, w, h):
    """Behaelter des Fahrzeugs an den neuen Ort setzen (naechster Aussenknoten der Zielzelle)."""
    wd = sim.world
    c = wd.containers.get(vid)
    cw = _cw(sim)
    gt = cw.global_tile(cell, (x + w / 2.0, y + h / 2.0))
    best = None
    for n in wd.nodes.values():
        if n.cell != cell or n.kind not in ("outside", "outdoor") or not n.pos or n.frame is not None \
                or getattr(n, "water_source", None):
            continue
        g = cw.global_tile(cell, n.pos)
        dd = (math.hypot(g[0] - gt[0], g[1] - gt[1]), n.id)
        if best is None or dd < best:
            best = dd
    node = best[1] if best else f"cell_{cell}"
    if node not in wd.nodes:
        return
    if c is None:                          # Fahrzeug ohne Behaelter (z. B. Starthaus-Zelle): anlegen
        from .world import Container
        b = _base(sim, vid)
        if not b.get("loot_tag"):
            return
        c = Container(vid, node, b["type"], b["loot_tag"], b["type"], xy=(x, y))
        wd.add_container(c)
        wd.finalize_node_names(wd.nodes[node])
        wd.__dict__.pop("_catalog_instances", None)
    if c.node != node:
        old = wd.nodes.get(c.node)
        if old is not None and vid in old.containers:
            old.containers.remove(vid)
        c.node = node
        wd.nodes[node].containers.append(vid)
        wd.nodes[node].containers.sort()
    c.xy = (x, y)
    wd.cont_geo[vid] = dict(rect=[x, y, w, h], frame=None, level=0)
    wd.loose[vid] = gt


def reapply(sim):
    """Nach dem Laden: Behaelter bewegter Fahrzeuge an ihre Orte setzen (Welt wird aus den
    Zell-Exporten neu gebaut, dort stehen die Fahrzeuge noch am Ursprungsort)."""
    d = sim.__dict__.get("drive")
    if not d:
        return
    for vid, o in sorted(d["v"].items()):
        m = o.get("moved")
        if m:
            _move_container(sim, vid, m["cell"], m["x"], m["y"], m["w"], m["h"])


def _moved_obj(base, vid, ov, **kw):
    """Export-Objekt eines bewegten Fahrzeugs (frei, ohne Teil-Grundriss), mit aktuellem Zustand."""
    m = ov["moved"]
    n = dict(base, vehicle=_vehicle_dict(base["vehicle"], ov), vid=vid, x=m["x"], y=m["y"], w=m["w"],
             h=m["h"], angle=m["angle"], frame=None, building=-1, moved=True, **kw)
    n.setdefault("size_m", [VEH.VEHICLES[base["type"]]["w"], VEH.VEHICLES[base["type"]]["l"]])
    return n


def overlay_export(sim, cell, ex):
    """Zell-Export mit bewegten Fahrzeugen und aktuellen Zustaenden (Kopie; Original bleibt).
    Garagen-/Carportautos und Haushaltsautos (#104) bekommen ihr ``vehicle``-Feld hier (der Export
    selbst bleibt unveraendert)."""
    d = D(sim)
    cw = getattr(sim.world, "cells", None)
    objs, changed = [], False
    for o in ex["objects"]:
        vid = f"{cell}:o{o['id']}"
        r = resolve(sim, vid, o) if (o.get("vehicle") is not None or is_garage_car(o)
                                     or vid in d.get("ownv", {})) else o
        if r is not o:
            changed = True
        if r.get("vehicle") is None:
            objs.append(o)
            continue
        ov = d["v"].get(vid)
        if ov is None:
            objs.append(r)
            continue
        changed = True
        m = ov.get("moved")
        if m and m["cell"] != cell:
            continue
        if m:
            objs.append(_moved_obj(r, vid, ov))
        else:
            objs.append(dict(r, vehicle=_vehicle_dict(r["vehicle"], ov), vid=vid))
    for vid, ov in sorted(d["v"].items()):
        m = ov.get("moved")
        if not m or m["cell"] != cell or vid.rpartition(":o")[0] == cell or cw is None:
            continue
        src_cell, oid = split(vid)
        try:
            raw = next(o for o in cw.export(src_cell)["objects"] if o["id"] == oid)
        except (StopIteration, KeyError):
            continue
        base = resolve(sim, vid, raw)
        if base.get("vehicle") is None:
            continue
        objs.append(_moved_obj(base, vid, ov, id=1_000_000 + oid))
        changed = True
    if not changed:
        return ex
    return dict(ex, objects=objs)


def _vehicle_dict(v, ov):
    out = dict(v, locked=ov["locked"], key_in=ov["key_in"], stuck=bool(ov["stuck"]))
    if ov["level"] is not None:
        out["battery" if ov["unit"] == "kwh" else "fuel"] = round(ov["level"], 4)
    return out


def _prefix(segs, frac):
    """(Minuten, Anteil des Verbrauchs) bis zum Streckenanteil ``frac`` (Segmente je Klasse)."""
    total = sum(s[0] for s in segs) or 1.0
    target, acc, mins = total * frac, 0.0, 0.0
    for dist, _cls, m in segs:
        if acc + dist >= target:
            part = (target - acc) / dist if dist > 0 else 1.0
            return mins + m * part
        acc += dist
        mins += m
    return mins


def stuck_fraction(sim, vid, mp):
    """Anteil der Strecke, an dem das Fahrzeug haengen bleibt (None = kommt durch). Deterministisch
    aus Seed, Fahrzeug und Fahrtenzaehler (``-ln(1-u)`` gegen die kumulierte Gefahr)."""
    H = mp["_hazard"]
    if H <= 1e-12:
        return None
    u = random.Random(f"{sim.seed}|stuck|{vid}|{D(sim)['n']}").random()
    e = -math.log(max(1e-12, 1.0 - u))
    if e > H:
        return None
    segs = mp["_segs"]
    total = sum(s[0] for s in segs) or 1.0
    prof = DT.PROFILES[_base(sim, vid)["type"]]
    wet, snow = _weather(sim)
    w = [DT.hazard_per_km(prof, cls, wet, snow) * dist / 1000.0 for dist, cls, _m in segs]
    if sum(w) <= 1e-12:                       # Gefahr gleichmaessig ueber die Strecke
        w = [dist for dist, _c, _m in segs]
    k = H / sum(w)                            # Verteilung je Segment, Summe = Plan-Gefahr
    acc_d, acc_h = 0.0, 0.0
    for (dist, _cls, _m), wi in zip(segs, w):
        h = wi * k
        if acc_h + h >= e and h > 0:
            return (acc_d + dist * (e - acc_h) / h) / total
        acc_d += dist
        acc_h += h
    return None


def go(sim, spec, mode, at_m=None):
    """Fahrt ausfuehren (Sim-Kern). ``ok`` False bucht nichts."""
    from . import travel as TRV
    if mode not in MODES:
        raise DriveError("mode: road | offroad | mixed")
    if not sim.alive:
        return {"ok": False, "reason": "tot", "minutes": 0.0, "events": []}
    cw = _cw(sim)
    d = D(sim)
    vid = d["vehicle"]
    if not vid or not d["in"]:
        return {"ok": False, "reason": "Du sitzt in keinem Fahrzeug", "minutes": 0.0, "events": []}
    okr, why = ready(sim, vid)
    if not okr:
        return {"ok": False, "reason": why, "minutes": 0.0, "events": []}
    o = _ov(sim, vid)
    if o["stuck"]:
        return {"ok": False, "reason": "Das Fahrzeug steckt fest: erst freischaufeln", "minutes": 0.0,
                "events": []}
    net = TR.get_net(cw)
    dest = TR.resolve_destination(cw, spec)
    mp = _plan_mode(sim, cw, net, vid, dest, mode)
    if not mp["available"]:
        return {"ok": False, "reason": mp["reason"] or "nicht möglich", "minutes": 0.0, "events": [],
                "plan": _pub(mp)}
    mx, my = center_m(sim, vid)
    dx, dy = cw.frame.to_m(dest["lat"], dest["lon"])
    if math.hypot(dx - mx, dy - my) < 30.0:
        return {"ok": False, "reason": "Das Ziel ist schon hier", "minutes": 0.0, "events": []}
    pts = mp["_pts"]
    frac = stuck_fraction(sim, vid, mp)
    stuck = frac is not None
    end_pt, end_ang = _point_at(pts, 1.0 if not stuck else frac)
    seg_end = cw.frame.cell_of_m(*end_pt)
    # Zielzelle(n) anlegen, bevor etwas gebucht wird (scheitert es, bleibt alles unveraendert)
    try:
        if stuck:
            la, lo = cw.frame.to_ll(*end_pt)
            adest = {"kind": "point", "id": None, "cell": seg_end, "lat": la, "lon": lo,
                     "type": "point", "name": None}
        else:
            adest = dest
        new, arr_cell, tile, node = TRV._arrive(sim, cw, adest)
        if not cw.is_materialized(seg_end):
            cw.materialize([seg_end])
            sim.world.sync_cells()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"Ziel nicht anlegbar: {e}", "minutes": 0.0, "events": []}
    b = _base(sim, vid)
    t0 = sim.t
    total_min = mp["_minutes"] if not stuck else _prefix(mp["_segs"], frac)
    energy = mp["_energy"] * (1.0 if not stuck else frac)
    sp = SPEC[b["type"]]
    trip_no = d["n"]
    evs = TR.schedule_events(sim.seed, trip_no, dest["id"] or dest["cell"], "car", total_min)
    er = random.Random(f"{sim.seed}|drivefx|{trip_no}|{vid}")
    done, events, extra_total = 0.0, [], 0.0
    spent = 0.0
    for at, ev in evs + [(total_min, None)]:
        seg = max(0.0, min(at, total_min) - done)
        if seg > 1e-9 and sim.alive:
            sim._advance(seg, "drive", 0.0)
            part = energy * seg / total_min if total_min else 0.0
            _burn(sim, vid, o, part)
            spent += part
            done += seg
        if ev is None or not sim.alive:
            continue
        fr = min(1.0, done / total_min if total_min else 1.0) * (1.0 if not stuck else frac)
        pt = _point_at(pts, fr)
        text, extra = TR._apply_event(sim, ev, er, "drive", trip_no, len(events))
        extra_total += extra
        la, lo = cw.frame.to_ll(*pt[0]) if pt else (None, None)
        events.append({"kind": "travel", "id": ev["id"], "text": text, "at_min": round(done, 1),
                       "lat": None if la is None else round(la, 6),
                       "lon": None if lo is None else round(lo, 6)})
    minutes = sim.t - t0
    died = not sim.alive
    sim._make_noise(sp["noise"] * minutes / 60.0)
    dist_done = mp["_dist"] * (1.0 if not stuck else frac)
    rec = {"t": t0, "vehicle": vid, "mode": mode, "to": dest["id"] or dest["cell"],
           "minutes": round(minutes, 1), "km": round(dist_done / 1000.0, 2),
           "energy": round(spent, 2), "unit": o["unit"], "stuck": stuck, "arrived": not died and not stuck}
    d["trips"].append(rec)
    d["trips"] = d["trips"][-MAX_TRIPS:]
    d["n"] += 1
    sim.stats["drives"] += 1
    sim.stats_f["drive_km"] += dist_done / 1000.0
    if died:
        sim._ok("drive", (mode, dest["id"] or dest["cell"]), minutes, died=True)
        return {"ok": True, "died": True, "arrived": False, "stuck": False, "reason": None,
                "minutes": round(minutes, 1), "events": events, "arrival": None}
    # Fahrzeug abstellen (Kacheln der Zielzelle), Figur an den Zielort
    vcell = seg_end if cw.is_materialized(seg_end) else arr_cell
    ang = end_ang
    spot = _park(sim, vcell, end_pt[0], end_pt[1], int(round(ang)) % 360, b["type"])
    cur = _geom(sim, vid)
    if spot is None:
        spot = (cur[1], cur[2], cur[3], cur[4]) if cur[0] == vcell else None
    if spot is None:                       # nirgends frei: dort lassen, wo die Fahrt endet (Mitte)
        ex = cw.export(vcell)
        ot = ex["cell"]["origin_tile"]
        v_ = VEH.VEHICLES[b["type"]]
        x0, y0, w_, h_, _i, _b = VEH.footprint(end_pt[0] / TILE_M - ot[0], end_pt[1] / TILE_M - ot[1],
                                                int(round(ang)) % 360, v_["w"], v_["l"])
        spot = (x0, y0, w_, h_)
    o["moved"] = {"cell": vcell, "x": spot[0], "y": spot[1], "w": spot[2], "h": spot[3],
                  "angle": VEH.snap(ang)}
    _move_container(sim, vid, vcell, *spot)
    sim.pos = node
    sim.visited.add(node)
    if stuck:
        o["stuck"], o["stuck_tries"] = 1, 0
        d["in"] = True
    else:
        d["in"] = False
    sim.stats["street_trips"] += 1
    sim._ok("drive", (mode, dest["id"] or dest["cell"]), minutes)
    return {"ok": True, "died": False, "arrived": not stuck, "stuck": stuck, "reason": None,
            "minutes": round(minutes, 1), "distance_m": round(dist_done, 1), "mode": mode,
            "energy_used": round(spent, 2), "unit": o["unit"],
            "fuel_left": round((o["level"] or 0.0) * (o["cap"] or 0.0), 2),
            "events": events, "extra_event_min": round(extra_total, 1),
            "polyline": mp["polyline"], "polyline_m": _thin_m(_cut(pts, 1.0 if not stuck else frac)),
            "vehicle": view(sim, vid),
            "arrival": {"cell": arr_cell, "tile": [int(tile[0]), int(tile[1])], "node": node,
                        "node_name": sim.world.nodes[node].name, "new_cells": new,
                        "destination": adest}}


def _burn(sim, vid, o, amount):
    """Verbrauch buchen (Senke ``burn``); nie unter 0."""
    cap = o["cap"] or 0.0
    if not cap or o["level"] is None:
        return
    take = min(amount, o["level"] * cap)
    o["level"] = max(0.0, o["level"] - take / cap)
    _book(sim, o["unit"], "burn", vid, -take)
    if o["unit"] == "l":
        sim.stats_f["fuel_burned_l"] += take


# ------------------------------------------------------------------ Zustand / Sicherheitsnetz
def status(sim, at_m=None, vid=None):
    """Zustand fuer den Client (nur lesend). ``vid``: Zustand dieses (angeklickten) Fahrzeugs statt
    des benutzten (#109: Typ, Akku/Tank, verschlossen, Schluessel auch vor dem Einsteigen)."""
    cw = getattr(sim.world, "cells", None)
    d = D(sim)
    if cw is None:
        return {"available": False, "reason": "Fahren gibt es nur in der Hex-Welt (Server mit --cells)"}
    v = None
    shown = vid or d["vehicle"]
    if shown:
        try:
            v = view(sim, shown, at_m)
            v["start"] = start_state(sim, shown)
            v["pumps"] = [p for p, _d in pumps_near(sim, shown)]
            v["cargo_kg"] = round(cargo_kg(sim, shown), 1)
            v["seats"] = SPEC[v["type"]]["seats"] if v["type"] in SPEC else 0
        except DriveError:
            v = None
    return {"available": True, "reason": None, "in_vehicle": bool(d["in"] and v and d["vehicle"] == shown), "vehicle": v,
            "passengers": passengers(sim), "canister_l": round(canister_l(sim), 2),
            "moved": {vid: dict(o["moved"]) for vid, o in sorted(d["v"].items()) if o.get("moved")},
            "trips": list(d["trips"])[-5:]}


def target_view(sim, cid):
    """``vehicle``-Angabe fuer ein klickbares Fahrzeug-Ziel (Hook in ``interact.targets``) oder None.
    Gilt fuer alle fahrbaren Fahrzeuge: Strassenfahrzeuge, Garagen-/Carportautos und Haushaltsautos
    (#104): Typ, Antrieb, Fuellstand, verschlossen, eigenes Auto."""
    c = sim.world.containers.get(cid)
    if c is None or ":o" not in cid or c.tag not in VEH.VEHICLE_TAGS:   # billig vorab (kein Export-Scan)
        return None
    try:
        b = _base(sim, cid)
    except DriveError:
        return None
    if b["type"] not in DRIVABLE:
        return None
    o = D(sim)["v"].get(cid)
    v = b["vehicle"]
    unit = "kwh" if v.get("battery") is not None else "l"
    lvl = o["level"] if o else (v.get("battery") if unit == "kwh" else v.get("fuel"))
    return {"drivable": True, "type": b["type"], "unit": unit,
            "level": None if lvl is None else round(lvl, 3),
            "locked": o["locked"] if o else bool(v["locked"]),
            "mine": cid in own_vehicles(sim) or D(sim)["vehicle"] == cid,
            "owned": cid in own_vehicles(sim), "garage": bool(b.get("garage")),
            "stuck": bool(o and o["stuck"])}


def audit(sim):
    """Sicherheitsnetz: Fuellstaende 0..1, Treibstoff/Energie je Einheit == Quellen - Senken."""
    from .sim import LedgerError
    d = sim.__dict__.get("drive")
    if not d:
        return
    tank = {"l": 0.0, "kwh": 0.0}
    for vid, o in d["v"].items():
        if o["level"] is None:
            continue
        if not (-1e-9 <= o["level"] <= 1 + 1e-9):
            raise LedgerError(f"Füllstand von {vid} außerhalb 0..1")
        tank[o["unit"]] += o["level"] * (o["cap"] or 0.0)
    for unit in tank:
        src = sum(v for k, v in d["fuel"]["source"].items() if k.startswith(unit + "|"))
        snk = sum(v for k, v in d["fuel"]["sink"].items() if k.startswith(unit + "|"))
        if abs(tank[unit] - (src - snk)) > 1e-3 * max(1.0, src):
            raise LedgerError(f"Kraftstoffbilanz {unit} verletzt: Tanks {tank[unit]:.3f} "
                              f"!= Quellen {src:.3f} - Senken {snk:.3f}")
