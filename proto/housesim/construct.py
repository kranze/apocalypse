"""Welt veraendern (#99): graben, Massengrab, Erdwall, Teich und Bauten nach Plan.

Eisernes Prinzip: Nur diese Sim-Kern-Funktionen aendern Gelaende und Bauten; der Client fragt
(``check``/``view``) und loest aus, das LLM kommt nicht vor. Material wird als Senke ``built``
gebucht (Bilanz gruen), Abriss gibt einen Teil als Quelle ``salvaged`` zurueck. Aushub steht in einer
eigenen Erdbilanz (``audit``: Loecher == Aushubhaufen + Waelle).

Zustand ``sim.terra`` (nur Dicts/Listen/Zahlen, wandert mit dem Spielstand; fehlt er in aelteren
Staenden, legt ``T`` Standardwerte an)::

    {"v": 1, "n": Zaehler, "cells": {Zelle: {"g": {"x,y": Code}, "b": {id: Bau}, "pool": m3,
                                             "graves": {id: Grab}}}}

``g`` ist der Gelaende-Diff zur generierten Zelle: nichts davon veraendert den gespeicherten Export.
Mit Hex-Welt wird der Diff je Zelle zusaetzlich in den Zell-Spielstand geschrieben
(``cell_state[Zelle, "terrain"]``) und von dort gelesen, wenn der Sim-Zustand die Zelle nicht kennt.
``overlay_export`` legt Sperren (struct ``post``) und das Feld ``terrain`` ueber den Export.
"""
from __future__ import annotations

import copy
import math
from collections import OrderedDict

from . import bodies as BODIES
from . import catalog as CAT
from . import dead as DEAD
from . import drive as DR
from . import items as IT
from . import nature as NAT
from . import water as WATERQ
from ..worldgen import nav

TILE_M = 0.25
TILE_AREA = TILE_M * TILE_M
REACH_TILES = 32                  # 8 m: so nah muss die Figur an der Baustelle stehen
MACHINE_REACH_M = 14.0
MAX_TILES = 4000                  # eine Aktion bearbeitet hoechstens so viele Kacheln
CODE = {"pit": 1, "trench": 2, "grave": 3, "mass_grave": 4, "wall": 5, "pond": 6, "mound": 7}
NAME_OF = {v: k for k, v in CODE.items()}
KIND_DE = {"pit": "Grube", "trench": "Graben", "grave": "Grab", "mass_grave": "Massengrab",
           "wall": "Erdwall", "pond": "Teich", "mound": "Grabhügel"}
DEPTH_M = {"pit": 1.0, "trench": 0.8, "grave": 1.5, "mass_grave": 2.0, "pond": 1.2}
WALL_H = 0.6
HOLES = tuple(DEPTH_M)
SOLID_KINDS = ("pit", "trench", "grave", "mass_grave", "pond", "wall")       # sperren den Weg
SOIL = ("grass", "park_grass", "path")
HARD = ("driveway", "lot", "sidewalk", "asphalt")                             # nur mit Maschine
# Mindest-/Hoechstgroesse in Kacheln je Grabart (kurze Kante, Flaeche)
DIG_RULES = {
    "pit": dict(min_side=4, min_area=16, max_area=4000),
    "trench": dict(min_side=1, min_area=4, max_side=4, max_area=400),
    "grave": dict(min_side=4, min_area=24, max_area=96),
    "mass_grave": dict(min_side=12, min_area=144, max_area=4000),
    "pond": dict(min_side=16, min_area=256, max_area=4000),
    "wall": dict(min_side=1, min_area=4, max_area=4000),
}
HAND_M3_H = 0.45                  # Spaten/Schaufel (dig 0,7) bei Kraft 1,0
FILL_FACTOR = 1.5                 # Zuschuetten geht schneller als Graben
MAX_HAND_MIN = 600.0              # laenger als 10 h am Stueck schafft man nicht
MACHINES = {                      # Typ: (m3/h, l Diesel/h, erlaubte Arbeiten)
    "excavator": (25.0, 12.0, tuple(CODE)),
    "wheel_loader": (12.0, 10.0, ("pit", "trench", "wall")),
}
TIRED_H, THIRST_H, HUNGER_H = 0.05, 0.03, 0.02          # Erschoepfung je Stunde Handarbeit
BODY_M3 = 0.07
GRAVE_SLOT_M3 = 1.1               # Raum je Leiche (Volumen des Grabs / 1,1)
BURY_MIN = 25.0
BURY_TIRED, BURY_THIRSTY = 0.02, 0.01
OPEN_GRAVE_SMELL_K = 0.35
RAIN_EFFICIENCY = 0.8
STEP_MIN = 30.0
MAX_CATCHUP_MIN = 21 * 1440.0
POND_SEEP_L_H = 20.0
POND_FILL_FRAC = 0.7
DEMOLISH_MIN_K = 0.4
DEMOLISH_TOOLS = ("hammer", "crowbar", "axe", "shovel")
GREENHOUSE_SEASON_DAYS = 42
GREENHOUSE_TEMP_C = 6.0
BED_SOIL_BONUS = 0.3

# ------------------------------------------------------------------ Bauplaene
# w, h in Kacheln (0,25 m); mats: Gegenstand -> Menge; ground: "soil" (nur Boden) | "any"
PLANS = {
    "raised_bed": dict(name="Hochbeet", w=8, h=4, mats={"wood_plank": 4, "wire_nail": 24},
                       tools=("hammer",), minutes=120, people=1, ground="soil", blocks=True,
                       fn="bed", info="Fruchtbarer Boden: bessere Ernte (#100)"),
    "greenhouse": dict(name="Gewächshaus", w=16, h=12,
                       mats={"wooden_post": 4, "wood_plank": 6, "polycarbonate_sheet": 8,
                             "wood_screw": 40},
                       tools=("screwdriver",), minutes=600, people=2, ground="soil", blocks=True,
                       fn="greenhouse", info=f"verlängert die Saison um {GREENHOUSE_SEASON_DAYS} Tage, "
                                             f"+{GREENHOUSE_TEMP_C:.0f} °C innen"),
    "fence": dict(name="Zaun", w=8, h=1, mats={"wooden_post": 1, "wood_plank": 2, "wire_nail": 16},
                  tools=("hammer",), minutes=45, people=1, ground="any", blocks=True, fn="fence",
                  info="sperrt den Weg (2 m Zaunfeld)"),
    "gate": dict(name="Tor", w=6, h=1, mats={"wood_plank": 2, "door_hinge": 2, "wood_screw": 8},
                 tools=("screwdriver",), minutes=60, people=1, ground="any", blocks=True,
                 fn="gate", info="lässt sich öffnen und schließen"),
    "stable": dict(name="Stall", w=20, h=16,
                   mats={"wooden_post": 8, "wood_plank": 16, "wire_nail": 120,
                         "plastic_roofing_membrane": 2},
                   tools=("hammer",), minutes=1200, people=2, ground="soil", blocks=True,
                   fn="housing", capacity=4, size="large", info="Platz für 4 große Tiere (#100)"),
    "coop": dict(name="Hühnerstall", w=8, h=8,
                 mats={"wood_plank": 5, "wire_nail": 40, "reinforcing_mesh": 1},
                 tools=("hammer",), minutes=240, people=1, ground="soil", blocks=True,
                 fn="housing", capacity=8, size="small", info="Platz für 8 kleine Tiere (#100)"),
    "rain_barrel": dict(name="Regentonne", w=4, h=4, mats={"rain_barrel": 1}, tools=(),
                        minutes=15, people=1, ground="any", blocks=True, fn="water",
                        capacity_l=200.0, catch_m2=8.0, risk=0.25,
                        info="sammelt Regen (200 l, 8 m² Dachfläche)"),
    "cistern": dict(name="Zisterne", w=8, h=8, mats={"water_storage_barrel": 4, "rope": 2},
                    tools=("shovel",), minutes=240, people=1, ground="soil", blocks=True,
                    fn="water", capacity_l=800.0, catch_m2=40.0, risk=0.08,
                    info="sammelt Regen (800 l, 40 m² Dachfläche), abgedeckt"),
    "compost_toilet": dict(name="Komposttoilette", w=6, h=6,
                           mats={"wood_plank": 6, "wire_nail": 30, "camping_toilet_bucket": 1},
                           tools=("hammer",), minutes=150, people=1, ground="soil", blocks=True,
                           fn="toilet", capacity=60, info="Hygiene ohne Wasserspülung (60 Nutzungen)"),
    "barricade": dict(name="Barrikade", w=12, h=2, mats={"wood_plank": 4, "wire_nail": 20},
                      tools=("hammer",), minutes=40, people=1, ground="any", blocks=True,
                      fn="barricade", info="sperrt Wege und Zugänge"),
    "wood_store": dict(name="Holzlager", w=12, h=6,
                       mats={"wooden_post": 4, "wood_plank": 6, "wire_nail": 30},
                       tools=("hammer",), minutes=180, people=1, ground="soil", blocks=True,
                       fn="storage", capacity_kg=300.0, store=("firewood", "wood_plank"),
                       info="trockene Lagerung für 300 kg Brennholz"),
}
RETURN_FRAC = {"default": 0.5, "wire_nail": 0.25, "rain_barrel": 1.0, "water_storage_barrel": 1.0,
               "camping_toilet_bucket": 1.0, "door_hinge": 1.0, "rope": 1.0}


class BuildError(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


# ------------------------------------------------------------------ Zustand
def T(sim):
    """``sim.terra``; fehlt es (aelterer Spielstand, neues Spiel), entstehen Standardwerte."""
    t = sim.__dict__.get("terra")
    if t is None:
        t = sim.__dict__["terra"] = {"v": 1, "n": 0, "cells": {}}
    t.setdefault("cells", {})
    t.setdefault("n", 0)
    return t


def _cells_ro(sim):
    return (sim.__dict__.get("terra") or {}).get("cells", {})


def _cw(sim):
    return getattr(sim.world, "cells", None)


def _empty_cell():
    return {"g": {}, "b": {}, "pool": 0.0, "graves": {}}


def cell_data(sim, cell, create=False):
    """Diff einer Zelle: Sim-Zustand, sonst Zell-Spielstand, sonst leer (nur mit ``create`` anlegen)."""
    key = cell or ""
    c = _cells_ro(sim).get(key)          # lesen legt nie ``sim.terra`` an (Spielstand bleibt unveraendert)
    if c is None:
        cw = _cw(sim)
        saved = cw.store.state(cell, "terrain") if (cw is not None and cell) else None
        if saved:
            c = T(sim)["cells"][key] = _normalize(saved)
        elif create:
            c = T(sim)["cells"][key] = _empty_cell()
    return c


def _normalize(d):
    c = _empty_cell()
    c.update({k: copy.deepcopy(v) for k, v in d.items() if k in c})
    return c


def flush(sim, cell):
    """Diff der Zelle in den Zell-Spielstand schreiben (nach erfolgreicher Aktion)."""
    cw = _cw(sim)
    c = _cells_ro(sim).get(cell or "")
    if cw is not None and cell and c is not None:
        cw.store.set_state(cell, "terrain", c)


def _new_id(sim, prefix):
    t = T(sim)
    t["n"] += 1
    return f"{prefix}{t['n']}"


# ------------------------------------------------------------------ Raster der Zelle (Export, nur lesen)
class _Layers:
    def __init__(self, ex):
        self.ex = ex
        self.n = ex["width"]
        h = ex.get("height", self.n)
        self.h = h
        self.ground = nav.decode_layer(ex["ground"], self.n, h)
        self.struct = nav.decode_layer(ex["struct"], self.n, h)
        self.gnames = ex["legend"]["ground"]
        self.snames = ex["legend"]["struct"]
        self.walk = nav.walk_map(ex)
        occ = set()
        for o in ex.get("objects", ()):
            if o.get("blocks") and o.get("frame") is None:
                for y in range(o["y"], o["y"] + o["h"]):
                    for x in range(o["x"], o["x"] + o["w"]):
                        occ.add((x, y))
        self.occupied = occ


_LAYER_CACHE = OrderedDict()


def layers(sim, cell):
    cw = _cw(sim)
    if cw is None:
        raise BuildError("Bauen gibt es nur in der Hex-Welt (Server mit --cells)", 409)
    if not cell or not cw.is_materialized(cell):
        raise BuildError("unbekannte oder nicht angelegte Zelle", 404)
    ex = cw.export(cell)
    key = (id(cw), cell)
    ent = _LAYER_CACHE.get(key)
    if ent is None or ent[0] is not ex:
        ent = _LAYER_CACHE[key] = (ex, _Layers(ex))
        while len(_LAYER_CACHE) > 6:
            _LAYER_CACHE.popitem(last=False)
    else:
        _LAYER_CACHE.move_to_end(key)
    return ent[1]


# ------------------------------------------------------------------ Geometrie / Kollision
def footprint(plan, x, y, rot=0):
    w, h = (plan["h"], plan["w"]) if int(rot) % 180 == 90 else (plan["w"], plan["h"])
    return x, y, w, h


def _tiles(rect):
    x, y, w, h = rect
    return [(i, j) for j in range(y, y + h) for i in range(x, x + w)]


def _rect_center_tile(rect):
    x, y, w, h = rect
    return x + w / 2.0, y + h / 2.0


def _sname(st):
    p = PLANS.get(st["type"])
    return p["name"] if p else "Teich"


def _struct_blocks(st):
    if not st.get("blocks"):
        return False
    return not (st["type"] == "gate" and st.get("open"))


def _occupied_tiles(c):
    """Kacheln, die Bauten und Gelaendeaenderungen belegen (``(x, y) -> Beschreibung``)."""
    occ = {}
    for k, code in c["g"].items():
        x, y = (int(v) for v in k.split(","))
        occ[(x, y)] = KIND_DE[NAME_OF[code]]
    for st in c["b"].values():
        for t in _tiles((st["x"], st["y"], st["w"], st["h"])):
            occ[t] = _sname(st)
    return occ


def blocked_tiles(sim, cell):
    """Kacheln, die Bauten/Gelaendeaenderungen fuer die Figur sperren."""
    c = cell_data(sim, cell)
    out = set()
    if not c:
        return out
    for k, code in c["g"].items():
        if NAME_OF[code] in SOLID_KINDS:
            out.add(tuple(int(v) for v in k.split(",")))
    for st in c["b"].values():
        if _struct_blocks(st):
            out.update(_tiles((st["x"], st["y"], st["w"], st["h"])))
    return out


def _check_tiles(sim, cell, rect, ground_kind, at=None, machine=False, allow=()):
    """Grund, warum die Kacheln nicht frei sind, oder None. ``ground_kind``: soil | any | hard-ok."""
    L = layers(sim, cell)
    x, y, w, h = rect
    if w < 1 or h < 1 or x < 0 or y < 0 or x + w > L.n or y + h > L.h:
        return "außerhalb der Karte"
    if w * h > MAX_TILES:
        return "zu groß für eine Aktion"
    c = cell_data(sim, cell) or _empty_cell()
    occ = _occupied_tiles(c)
    for (i, j) in _tiles(rect):
        idx = j * L.n + i
        gname = L.gnames[L.ground[idx]]
        if gname in ("void", "floor", "roof", "canopy", "buffer", "carport"):
            return "hier gehört der Boden nicht dazu" if gname == "void" else "das ist ein Gebäude"
        if L.struct[idx] != 0 or (i, j) in L.occupied:
            return "etwas steht im Weg (Wand, Zaun, Baum oder Gegenstand)"
        if ground_kind == "soil":
            if gname in SOIL:
                pass
            elif machine and gname in HARD:
                pass
            elif gname in HARD:
                return "der Boden ist befestigt (Pflaster/Asphalt): das schaffst du nur mit einem Bagger"
            else:
                return "hier lässt sich nicht bauen"
        if (i, j) in occ and occ[(i, j)] not in allow:
            return f"belegt: {occ[(i, j)]}"
    if at is not None:
        px, py = at["tile"]
        if at.get("cell") != cell:
            return "zu weit weg: geh näher an die Stelle"
        cx, cy = _rect_center_tile(rect)
        if math.hypot(cx - px, cy - py) - max(w, h) / 2.0 > REACH_TILES:
            return "zu weit weg: geh näher an die Stelle"
        if x - 1 <= px <= x + w and y - 1 <= py <= y + h:
            return "du stehst im Weg: tritt zur Seite"
    return None


def _outdoor_check(sim, at):
    if at is not None and not DEAD.outdoors(sim, sim.pos):
        return "das geht nur draußen"
    return None


# ------------------------------------------------------------------ Nav (Sperren fuer Figur/Weg)
def _patch_nav(sim, cell, rect=None):
    gr = (sim.world.cell_grids or {}).get(cell)
    if gr is None:
        return
    L = layers(sim, cell)
    clear = gr.clear[None]
    blocked = blocked_tiles(sim, cell)
    n, h = L.n, L.h
    if rect is None:
        rect = (0, 0, n, h)
    x0, y0, w, hh = rect
    walk = L.walk
    for ay in range(max(0, y0 - 1), min(h - 1, y0 + hh)):
        for ax in range(max(0, x0 - 1), min(n - 1, x0 + w)):
            ok = 1
            for dy in (0, 1):
                for dx in (0, 1):
                    if not walk[(ay + dy) * n + ax + dx] or (ax + dx, ay + dy) in blocked:
                        ok = 0
            clear[ay * n + ax] = ok


def _patch_all(sim, cell):
    c = cell_data(sim, cell)
    if not c:
        return
    tiles = {tuple(int(v) for v in k.split(",")): code for k, code in c["g"].items()}
    for r in _merge_rects(tiles):
        _patch_nav(sim, cell, tuple(r[:4]))
    for st in c["b"].values():
        _patch_nav(sim, cell, (st["x"], st["y"], st["w"], st["h"]))


def ensure_nav(sim):
    """Sperren auf die Navigation neu gebauter Welten legen (einmal je Raster-Objekt)."""
    for cell, c in list(_cells_ro(sim).items()):
        gr = (sim.world.cell_grids or {}).get(cell)
        if gr is None or getattr(gr, "_cons_patched", False) or not (c["g"] or c["b"]):
            continue
        try:
            _patch_all(sim, cell)
            gr._cons_patched = True
        except BuildError:
            continue


def reapply(sim):
    """Nach dem Laden eines Spielstands: Standardwerte (aeltere Staende ohne ``terra``), Zell-Diffs
    aus dem Zell-Spielstand fuer unbekannte Zellen, Sperren, und den Sim-Zustand in den
    Zell-Spielstand zurueckschreiben (heilt einen Absturz zwischen den beiden Schreibvorgaengen)."""
    cw = _cw(sim)
    if cw is not None:
        for cell in cw.materialized():
            cell_data(sim, cell)
        for cell in list(_cells_ro(sim)):
            flush(sim, cell)
    ensure_nav(sim)


# ------------------------------------------------------------------ Hilfen: Zeit, Material, Werkzeug
def helpers(sim):
    """Anwesende Helfer (Begleiter, #98) einschliesslich der Figur."""
    con = sim.__dict__.get("contacts") or {}
    return 1 + (1 if con.get("companion") else 0)


def _tool_ok(sim, names):
    return all(sim.count(n) >= 1 for n in names)


def _floor_count(sim, item):
    return sum(s["qty"] for s in sim.floors.get(sim.pos, ()) if s["item"] == item)


def avail(sim, item):
    return sim.count(item) + _floor_count(sim, item)


def _consume(sim, item, qty):
    """Material verbrauchen (zuerst vom Boden an der Baustelle, dann aus dem Gepaeck); Senke ``built``."""
    left = qty
    fl = sim.floors.get(sim.pos)
    if fl:
        for s in sim._take_from(fl, item, min(left, _floor_count(sim, item))):
            left -= s["qty"]
    if left > 0:
        for s in sim._take_from(sim.inv, item, left):
            left -= s["qty"]
    if left > 0:
        for s in sim._take_from(sim.personal, item, left):
            left -= s["qty"]
    sim.ledger["sink"][("built", item)] += qty


def _salvage(sim, item, qty):
    if qty <= 0:
        return
    sim.floors.setdefault(sim.pos, []).append(sim._stack(item, qty))
    sim.ledger["source"][("salvaged", item)] += qty


def _tire(sim, hours, k=1.0):
    sim.sleep_need = max(0.0, sim.sleep_need - TIRED_H * hours * k)
    sim.thirst = max(0.0, sim.thirst - THIRST_H * hours * k)
    sim.hunger = max(0.0, sim.hunger - HUNGER_H * hours * k)


def _fail(sim, prim, args, reason):
    sim._fail(prim, args, reason)
    return {"ok": False, "reason": reason, "minutes": 0.0}


def _done(sim, prim, args, minutes, **info):
    sim._ok(prim, args, minutes)
    return dict({"ok": True, "reason": None, "minutes": minutes}, **info)


# ------------------------------------------------------------------ Bauen nach Plan
def plan_view(sim, pid):
    p = PLANS[pid]
    mats = [{"item": it, "name": _de(it), "need": n, "have": avail(sim, it)}
            for it, n in sorted(p["mats"].items())]
    return {"id": pid, "name": p["name"], "w": p["w"], "h": p["h"], "mats": mats,
            "tools": [{"item": t, "name": _de(t), "have": sim.count(t) >= 1} for t in p["tools"]],
            "minutes": round(p["minutes"] / min(helpers(sim), p["people"]), 1),
            "people": p["people"], "blocks": p["blocks"], "info": p["info"],
            "ground": p["ground"], "fn": p["fn"],
            "affordable": all(m["have"] >= m["need"] for m in mats)
            and all(sim.count(t) >= 1 for t in p["tools"])}


def _de(item):
    from .names import de
    return de(item)


def plans(sim):
    return [plan_view(sim, pid) for pid in PLANS]


def check_place(sim, pid, cell, x, y, rot=0, at=None):
    """(ok, Grund, Rechteck) fuer die Vorschau des Bauplatzes; bucht nichts."""
    p = PLANS.get(pid)
    if p is None:
        return False, "unbekannter Bauplan", None
    rect = footprint(p, int(x), int(y), rot)
    try:
        why = _check_tiles(sim, cell, rect, p["ground"], at)
    except BuildError as e:
        return False, str(e), rect
    return why is None, why, rect


def place(sim, pid, cell, x, y, rot=0, at=None):
    """Bauwerk errichten: Platz frei, Werkzeug und Material da -> Zeit vergeht, Material weg."""
    args = (pid, cell, x, y, rot)
    if not sim.alive:
        return _fail(sim, "build", args, "tot")
    p = PLANS.get(pid)
    if p is None:
        return _fail(sim, "build", args, "unbekannter Bauplan")
    why = _outdoor_check(sim, at)
    if why:
        return _fail(sim, "build", args, why)
    ok, why, rect = check_place(sim, pid, cell, x, y, rot, at)
    if not ok:
        return _fail(sim, "build", args, why)
    miss = [f"{n}× {_de(it)}" for it, n in sorted(p["mats"].items()) if avail(sim, it) < n]
    if miss:
        return _fail(sim, "build", args, "dir fehlt Material: " + ", ".join(miss))
    tools = [t for t in p["tools"] if sim.count(t) < 1]
    if tools:
        return _fail(sim, "build", args, "dir fehlt Werkzeug: " + ", ".join(_de(t) for t in tools))
    minutes = p["minutes"] / min(helpers(sim), p["people"])
    sim._advance(minutes, "work")
    if not sim.alive:
        return _done(sim, "build", args, minutes, died=True)
    c = cell_data(sim, cell, create=True)
    _tire(sim, minutes / 60.0, 0.6)
    for it, n in sorted(p["mats"].items()):
        _consume(sim, it, n)
    bid = _new_id(sim, "b")
    st = {"id": bid, "type": pid, "x": rect[0], "y": rect[1], "w": rect[2], "h": rect[3],
          "rot": int(rot) % 180, "t0": sim.t, "blocks": bool(p["blocks"]), "open": False,
          "mats": dict(p["mats"])}
    if p["fn"] == "water":
        st.update(fill_l=0.0, t_upd=sim.t, in_l=0.0, out_l=0.0, lost_l=0.0)
    elif p["fn"] == "storage":
        st["store"] = {}
    elif p["fn"] == "toilet":
        st["uses"] = 0
    c["b"][bid] = st
    sim.stats["built"] += 1
    sim._make_noise(2.0 if "hammer" in p["tools"] else 0.5)
    _patch_nav(sim, cell, rect)
    flush(sim, cell)
    return _done(sim, "build", args, minutes, id=bid, type=pid, rect=list(rect))


def _find(sim, bid):
    for cell, c in _cells_ro(sim).items():
        if bid in c["b"]:
            return cell, c, c["b"][bid]
    return None, None, None


def get(sim, bid):
    cell, _c, st = _find(sim, bid)
    return (cell, st) if st else (None, None)


def demolish(sim, bid, at=None):
    """Bauwerk abreissen: ein Teil des Materials (``RETURN_FRAC``) liegt danach an der Stelle."""
    args = (bid,)
    if not sim.alive:
        return _fail(sim, "demolish", args, "tot")
    cell, c, st = _find(sim, bid)
    if st is None:
        return _fail(sim, "demolish", args, "dieses Bauwerk gibt es nicht")
    why = _outdoor_check(sim, at)
    if why:
        return _fail(sim, "demolish", args, why)
    rect = (st["x"], st["y"], st["w"], st["h"])
    if at is not None and (at.get("cell") != cell or math.hypot(
            rect[0] + rect[2] / 2.0 - at["tile"][0], rect[1] + rect[3] / 2.0 - at["tile"][1])
            - max(rect[2], rect[3]) / 2.0 > REACH_TILES):
        return _fail(sim, "demolish", args, "zu weit weg: geh näher an das Bauwerk")
    if not any(sim.count(t) >= 1 for t in DEMOLISH_TOOLS):
        return _fail(sim, "demolish", args, "zum Abreißen brauchst du Werkzeug (Hammer, Brecheisen, Axt)")
    p = PLANS[st["type"]]
    minutes = p["minutes"] * DEMOLISH_MIN_K / min(helpers(sim), p["people"])
    sim._advance(minutes, "work")
    if not sim.alive:
        return _done(sim, "demolish", args, minutes, died=True)
    _tire(sim, minutes / 60.0, 0.6)
    back = {}
    for it, n in sorted(st["mats"].items()):
        k = int(math.floor(n * RETURN_FRAC.get(it, RETURN_FRAC["default"])))
        if k > 0:
            _salvage(sim, it, k)
            back[it] = k
    for it, n in sorted((st.get("store") or {}).items()):        # Lagerinhalt zurueck auf den Boden
        if n > 0:
            sim.floors.setdefault(sim.pos, []).append(sim._stack(it, n))
    del c["b"][bid]
    sim.stats["demolished"] += 1
    _patch_nav(sim, cell, rect)
    flush(sim, cell)
    return _done(sim, "demolish", args, minutes, returned=back)


# ------------------------------------------------------------------ Graben
def hand_rate(sim):
    d = BODIES.best_dig(sim)
    if d < CAT.DIG_MIN:
        return 0.0
    return HAND_M3_H * (d / CAT.DIG_REF) * BODIES.strength(sim)


def machine_of(sim):
    """(Fahrzeug-ID, Typ) der Maschine, in der die Figur sitzt, sonst (None, None)."""
    d = sim.__dict__.get("drive")
    if not d or not d.get("in") or not d.get("vehicle"):
        return None, None
    try:
        t = DR._base(sim, d["vehicle"])["type"]
    except DR.DriveError:
        return None, None
    return (d["vehicle"], t) if t in MACHINES else (None, None)


def _machine_reach(sim, vid, cell, rect):
    cw = _cw(sim)
    mx, my = DR.center_m(sim, vid)
    cx, cy = _rect_center_tile(rect)
    px, py = cw.frame.tile_to_m(cw.export(cell)["cell"]["origin_tile"], (cx, cy))
    return math.hypot(mx - px, my - py)


def _rules_error(kind, rect):
    r = DIG_RULES[kind]
    x, y, w, h = rect
    if min(w, h) < r["min_side"]:
        return f"{KIND_DE[kind]}: zu schmal"
    if "max_side" in r and min(w, h) > r["max_side"]:
        return f"{KIND_DE[kind]}: zu breit (höchstens {r['max_side'] * TILE_M:.1f} m)"
    if w * h < r["min_area"]:
        return f"{KIND_DE[kind]}: zu klein"
    if w * h > r["max_area"]:
        return f"{KIND_DE[kind]}: zu groß für eine Aktion"
    return None


def dig_plan(sim, kind, cell, rect, at=None, use_machine=True):
    """Kosten einer Grabung (nur lesend): Volumen, Zeit, Treibstoff, Grund, falls nicht moeglich."""
    rect = tuple(int(v) for v in rect)
    out = {"ok": False, "reason": None, "kind": kind, "m3": 0.0, "minutes": 0.0, "fuel_l": 0.0,
           "machine": None, "rect": list(rect)}
    if kind not in DIG_RULES:
        out["reason"] = "unbekannte Art der Grabung"
        return out
    vid, mt = machine_of(sim) if use_machine else (None, None)
    machine = vid is not None and kind in MACHINES[mt][2]
    why = _rules_error(kind, rect)
    if why is None:
        try:
            why = _check_tiles(sim, cell, rect, "soil", None if machine else at, machine)
        except BuildError as e:
            why = str(e)
    out["machine"] = {"id": vid, "type": mt} if machine else None
    if why is not None:
        out["reason"] = why
        return out
    area = rect[2] * rect[3] * TILE_AREA
    depth = DEPTH_M.get(kind, WALL_H)
    m3 = area * depth
    out["m3"] = round(m3, 3)
    if kind == "wall":
        c = cell_data(sim, cell)
        if (c["pool"] if c else 0.0) + 1e-9 < m3:
            out["reason"] = (f"für den Wall fehlt Aushub: {m3:.1f} m³ nötig, "
                             f"{(c['pool'] if c else 0.0):.1f} m³ liegen bereit (erst graben)")
            return out
    if machine:
        rate, lph, _kinds = MACHINES[mt]
        if _machine_reach(sim, vid, cell, rect) > MACHINE_REACH_M:
            out["reason"] = "die Maschine steht zu weit weg: fahr näher an die Stelle"
            return out
        okr, wr = DR.ready(sim, vid)
        if not okr:
            out["reason"] = wr
            return out
        minutes = m3 / rate * 60.0
        fuel = lph * minutes / 60.0
        o = DR._ov(sim, vid)
        have = (o["level"] or 0.0) * (o["cap"] or 0.0)
        if have + 1e-9 < fuel:
            out["reason"] = f"der Tank reicht nicht: {fuel:.1f} l nötig, {have:.1f} l da"
            return out
        out.update(minutes=round(minutes, 1), fuel_l=round(fuel, 2))
    else:
        if at is not None and not DEAD.outdoors(sim, sim.pos):
            out["reason"] = "das geht nur draußen"
            return out
        hr = hand_rate(sim)
        if hr <= 0:
            out["reason"] = "dafür brauchst du einen Spaten oder eine Schaufel (oder eine Maschine)"
            return out
        mins = m3 / (hr * (FILL_FACTOR if kind == "wall" else 1.0)) * 60.0
        if mins > MAX_HAND_MIN:
            out["reason"] = (f"das dauert von Hand {mins / 60.0:.0f} h am Stück - teile es in "
                             f"kleinere Stücke oder nimm einen Bagger")
            return out
        out["minutes"] = round(mins, 1)
    out["ok"] = True
    return out


def dig(sim, kind, cell, rect, at=None, use_machine=True):
    """Graben (Grube, Graben, Grab, Massengrab, Teich) bzw. Wall aufschuetten. Aushub landet im
    Haufen der Zelle (``pool``); ein Wall verbraucht ihn. Zeit, Erschoepfung bzw. Diesel buchen."""
    rect = tuple(int(v) for v in rect)
    args = (kind, cell, rect)
    if not sim.alive:
        return _fail(sim, "dig", args, "tot")
    pl = dig_plan(sim, kind, cell, rect, at, use_machine)
    if not pl["ok"]:
        return _fail(sim, "dig", args, pl["reason"])
    c = cell_data(sim, cell, create=True)
    m3 = pl["m3"]
    minutes = pl["minutes"]
    mach = pl["machine"]
    sim._advance(minutes, "work")
    if not sim.alive:
        return _done(sim, "dig", args, minutes, died=True)
    if mach:
        o = DR._ov(sim, mach["id"])
        DR._burn(sim, mach["id"], o, pl["fuel_l"])
        sim._make_noise(MACHINE_NOISE)
    else:
        _tire(sim, minutes / 60.0)
        sim._make_noise(0.5)
    code = CODE[kind]
    for (i, j) in _tiles(rect):
        c["g"][f"{i},{j}"] = code
    vol = rect[2] * rect[3] * TILE_AREA * DEPTH_M.get(kind, WALL_H)
    if kind == "wall":
        c["pool"] = max(0.0, c["pool"] - vol)
    else:
        c["pool"] += vol
    out = {"m3": round(vol, 3), "kind": kind}
    if kind in ("grave", "mass_grave"):
        gid = _new_id(sim, "g")
        slots = max(1, int(vol / GRAVE_SLOT_M3))
        c["graves"][gid] = {"id": gid, "kind": kind, "x": rect[0], "y": rect[1], "w": rect[2],
                            "h": rect[3], "slots": slots, "bodies": [], "closed": False,
                            "t0": sim.t}
        out.update(grave=gid, slots=slots)
    if kind == "pond":
        bid = _new_id(sim, "b")
        c["b"][bid] = {"id": bid, "type": "pond_water", "x": rect[0], "y": rect[1], "w": rect[2],
                       "h": rect[3], "rot": 0, "t0": sim.t, "blocks": False, "open": False,
                       "mats": {}, "fill_l": 0.0, "t_upd": sim.t, "in_l": 0.0, "out_l": 0.0,
                       "lost_l": 0.0, "cap_l": vol * 1000.0 * POND_FILL_FRAC}
        out["pond"] = bid
    sim.stats["dug_m3"] += vol
    _patch_nav(sim, cell, rect)
    flush(sim, cell)
    return _done(sim, "dig", args, minutes, machine=bool(mach), fuel_l=pl["fuel_l"], **out)


MACHINE_NOISE = 6.0


def restore_ground(sim, cell, rect, at=None, use_machine=True):
    """Loecher zuschuetten und Waelle einebnen (Rechteck). Zuschuetten braucht Aushub im Haufen;
    Waelle liefern welchen zurueck. Gaeber mit Leichen werden zum Huegel (Grab geschlossen)."""
    rect = tuple(int(v) for v in rect)
    args = (cell, rect)
    if not sim.alive:
        return _fail(sim, "fill", args, "tot")
    c = cell_data(sim, cell)
    if not c:
        return _fail(sim, "fill", args, "hier gibt es nichts zuzuschütten")
    inside = {(i, j) for (i, j) in _tiles(rect)}
    hole_vol = wall_vol = 0.0
    tiles = []
    for k, code in c["g"].items():
        t = tuple(int(v) for v in k.split(","))
        if t in inside and code != CODE["mound"]:
            tiles.append((t, NAME_OF[code]))
    if not tiles:
        return _fail(sim, "fill", args, "hier gibt es nichts zuzuschütten")
    for _t, kn in tiles:
        if kn == "wall":
            wall_vol += TILE_AREA * WALL_H
        else:
            hole_vol += TILE_AREA * DEPTH_M[kn]
    for g in c["graves"].values():                 # Graeber nur im Ganzen
        gt = set(_tiles((g["x"], g["y"], g["w"], g["h"])))
        if not g["closed"] and (gt & inside) and not gt <= inside:
            return _fail(sim, "fill", args, "ein Grab schüttest du nur im Ganzen zu")
    for b in c["b"].values():
        if b["type"] == "pond_water" and (set(_tiles((b["x"], b["y"], b["w"], b["h"]))) & inside) \
                and not set(_tiles((b["x"], b["y"], b["w"], b["h"]))) <= inside:
            return _fail(sim, "fill", args, "einen Teich schüttest du nur im Ganzen zu")
    if c["pool"] + wall_vol + 1e-9 < hole_vol:
        return _fail(sim, "fill", args, f"dafür fehlt Erde: {hole_vol:.1f} m³ nötig, "
                                        f"{c['pool'] + wall_vol:.1f} m³ verfügbar")
    vid, mt = machine_of(sim) if use_machine else (None, None)
    machine = vid is not None
    vol = hole_vol + wall_vol
    if machine:
        rate, lph, _k = MACHINES[mt]
        if _machine_reach(sim, vid, cell, rect) > MACHINE_REACH_M:
            return _fail(sim, "fill", args, "die Maschine steht zu weit weg")
        okr, wr = DR.ready(sim, vid)
        if not okr:
            return _fail(sim, "fill", args, wr)
        minutes = vol / rate * 60.0
        fuel = lph * minutes / 60.0
        o = DR._ov(sim, vid)
        if (o["level"] or 0.0) * (o["cap"] or 0.0) + 1e-9 < fuel:
            return _fail(sim, "fill", args, "der Tank reicht nicht")
    else:
        why = _outdoor_check(sim, at)
        if why:
            return _fail(sim, "fill", args, why)
        hr = hand_rate(sim)
        if hr <= 0:
            return _fail(sim, "fill", args, "dafür brauchst du einen Spaten oder eine Schaufel")
        minutes = vol / (hr * FILL_FACTOR) * 60.0
        if minutes > MAX_HAND_MIN:
            return _fail(sim, "fill", args, "das dauert von Hand zu lange am Stück: teile es auf")
        if at is not None:
            cx, cy = _rect_center_tile(rect)
            if at.get("cell") != cell or math.hypot(cx - at["tile"][0], cy - at["tile"][1]) \
                    - max(rect[2], rect[3]) / 2.0 > REACH_TILES:
                return _fail(sim, "fill", args, "zu weit weg: geh näher an die Stelle")
    sim._advance(minutes, "work")
    if not sim.alive:
        return _done(sim, "fill", args, minutes, died=True)
    if machine:
        DR._burn(sim, vid, DR._ov(sim, vid), fuel)
        sim._make_noise(MACHINE_NOISE)
    else:
        _tire(sim, minutes / 60.0)
    closed, gt_of = [], {}
    for g in c["graves"].values():
        gt = set(_tiles((g["x"], g["y"], g["w"], g["h"])))
        if not g["closed"] and gt and gt <= inside:
            g["closed"] = True
            closed.append(g["id"])
            for t in gt:
                gt_of[t] = g
    for (i, j), kn in tiles:
        g = gt_of.get((i, j))
        if g is not None and g["bodies"]:
            c["g"][f"{i},{j}"] = CODE["mound"]
        else:
            del c["g"][f"{i},{j}"]
    for gid in [g["id"] for g in c["graves"].values() if g["closed"] and not g["bodies"]]:
        del c["graves"][gid]                       # leeres Grab: spurlos zugeschuettet
    live = {tuple(int(q) for q in key.split(",")) for key in c["g"]}
    for bid in [b for b, v in c["b"].items() if v["type"] == "pond_water"
                and not set(_tiles((v["x"], v["y"], v["w"], v["h"]))) & live]:
        del c["b"][bid]
    c["pool"] = max(0.0, c["pool"] + wall_vol - hole_vol)
    _patch_nav(sim, cell, rect)
    flush(sim, cell)
    return _done(sim, "fill", args, minutes, m3=round(vol, 3), closed=closed, machine=machine)


# ------------------------------------------------------------------ Massengrab / Bestattung
def graves(sim, cell=None, only_open=True):
    out = []
    for ck, c in sorted(_cells_ro(sim).items()):
        if cell is not None and ck != cell:
            continue
        for g in sorted(c["graves"].values(), key=lambda g: g["id"]):
            if only_open and g["closed"]:
                continue
            out.append((ck, g))
    return out


def grave_free(g):
    return g["slots"] - len(g["bodies"])


def bury_in_grave(sim, oid, gid=None, at=None):
    """Eine Leiche am Ort der Figur in ein offenes Grab/Massengrab legen. Die Leiche muss hier sein
    (tragen: ``bodies.carry``). Kontakt-Infektionsrisiko wie beim Tragen, Zeit, Erschoepfung."""
    args = (oid, gid)
    if not sim.alive:
        return _fail(sim, "bury_grave", args, "tot")
    if oid not in sim.objects_here("corpse"):
        return _fail(sim, "bury_grave", args, f"{oid} ist hier nicht")
    if not DEAD.outdoors(sim, sim.pos):
        return _fail(sim, "bury_grave", args, "bestatten kannst du nur draußen (erst hinaustragen)")
    cand = []
    for ck, g in graves(sim):
        if gid is not None and g["id"] != gid:
            continue
        d = 0.0
        if at is not None:
            if at.get("cell") != ck:
                continue
            cx, cy = g["x"] + g["w"] / 2.0, g["y"] + g["h"] / 2.0
            d = math.hypot(cx - at["tile"][0], cy - at["tile"][1]) - max(g["w"], g["h"]) / 2.0
            if d > REACH_TILES:
                continue
        if grave_free(g) > 0:
            cand.append((d, ck, g))
    if not cand:
        return _fail(sim, "bury_grave", args, "in Reichweite gibt es kein offenes Grab mit freiem Platz")
    cand.sort(key=lambda t: (t[0], t[2]["id"]))
    _d, ck, g = cand[0]
    BODIES.ensure_state(sim)
    sim._advance(BURY_MIN, "work")
    if not sim.alive:
        return _done(sim, "bury_grave", args, BURY_MIN, died=True)
    contact = BODIES.handle_contact(sim, oid, BODIES.BURY_CONTACT_K)
    sim.sleep_need = max(0.0, sim.sleep_need - BURY_TIRED)
    sim.thirst = max(0.0, sim.thirst - BURY_THIRSTY)
    b = BODIES.ensure_state(sim)[oid]
    b["buried"] = True
    b["grave"] = g["id"]
    g["bodies"].append(oid)
    g.setdefault("stages", {})[oid] = b["stage"]
    del sim.objects[oid]
    sim.obj_state.pop(oid, None)
    st = sim.__dict__
    st["grief"] = st.get("grief", 0.0) * BODIES.BURY_GRIEF_K
    sim.mood = max(-1.0, min(1.0, sim.mood + BODIES.BURY_MOOD))
    sim.stats["bodies_buried"] += 1
    flush(sim, ck)
    return _done(sim, "bury_grave", args, BURY_MIN, grave=g["id"], free=grave_free(g), **contact)


def grave_smell(sim, cell=None):
    """Geruch offener Graeber (0..1): Leichen darin riechen gedaempft weiter, bis das Grab
    zugeschuettet ist. Geschlossene Graeber riechen nicht."""
    rest = 1.0
    for _ck, g in graves(sim, cell):
        for oid in g["bodies"]:
            s = BODIES.SMELL_BY_STAGE.get(g.get("stages", {}).get(oid, 1), 0.0) * OPEN_GRAVE_SMELL_K
            rest *= 1.0 - min(1.0, s)
    return 1.0 - rest


# ------------------------------------------------------------------ Funktion der Bauten
def _area_catch(sim, st, p):
    """Regenmenge seit der letzten Aktualisierung aus dem Wettermodell (nature) einsammeln."""
    now = sim.t
    t0 = max(float(st["t_upd"]), now - MAX_CATCHUP_MIN)
    cap = st.get("cap_l") or p["capacity_l"]
    area = p.get("catch_m2") if p else st["w"] * st["h"] * TILE_AREA
    t = t0
    gain_in = lost = 0.0
    fill = st["fill_l"]
    seep = POND_SEEP_L_H if st["type"] == "pond_water" else 0.0
    while t < now - 1e-9:
        dt = min(STEP_MIN, now - t)
        w = NAT.weather_at(sim, t + dt / 2.0)
        g = (NAT.rain_collect_l_m2_h(w) * RAIN_EFFICIENCY * area + seep) * dt / 60.0
        gain_in += g
        take = min(g, max(0.0, cap - fill))
        fill += take
        lost += g - take
        t += dt
    st["fill_l"] = fill
    st["in_l"] += gain_in
    st["lost_l"] += lost
    st["t_upd"] = now


def update_water(sim, st):
    p = PLANS.get(st["type"])
    if st["type"] == "pond_water":
        _area_catch(sim, st, None)
    elif p and p["fn"] == "water":
        _area_catch(sim, st, p)
    return st


def water_level(sim, bid):
    cell, st = get(sim, bid)
    if st is None or "fill_l" not in st:
        return None
    update_water(sim, st)
    return st["fill_l"]


def draw_water(sim, bid, qty, at=None):
    """Flaschen aus Regentonne/Zisterne/Teich fuellen (Quelle ``water_src:<typ>``, Bilanz gruen)."""
    args = (bid, qty)
    if not sim.alive:
        return _fail(sim, "draw_water", args, "tot")
    cell, c, st = _find(sim, bid)
    if st is None or "fill_l" not in st:
        return _fail(sim, "draw_water", args, "hier gibt es kein Wasser zu holen")
    why = _outdoor_check(sim, at)
    if why:
        return _fail(sim, "draw_water", args, why)
    rect = (st["x"], st["y"], st["w"], st["h"])
    if at is not None and (at.get("cell") != cell or math.hypot(
            rect[0] + rect[2] / 2.0 - at["tile"][0], rect[1] + rect[3] / 2.0 - at["tile"][1])
            - max(rect[2], rect[3]) / 2.0 > REACH_TILES):
        return _fail(sim, "draw_water", args, "zu weit weg: geh näher heran")
    update_water(sim, st)
    qty = int(qty)
    if qty < 1:
        return _fail(sim, "draw_water", args, "Menge muss mindestens 1 sein")
    if st["fill_l"] < 0.99 * qty:
        return _fail(sim, "draw_water", args, f"nur {st['fill_l']:.0f} l darin")
    use, need = [], qty
    for it, n in sim.vessels():
        k = min(n, need)
        if k > 0:
            use.append((it, k))
            need -= k
    if need > 0:
        return _fail(sim, "draw_water", args, "dafür fehlen leere Flaschen")
    p = PLANS.get(st["type"])
    risk = p["risk"] if p else WATERQ.BASE_RISK["pond"]
    item = WATERQ.item_for_risk(risk)
    inf = IT.info(item)
    freed = sum(IT.info(it)["mass"] * k for it, k in use)
    if sim.load() - freed + inf["mass"] * qty > sim.capacity() + 1e-9:
        return _fail(sim, "draw_water", args, "zu schwer")
    minutes = 0.7 * qty
    sim._advance(minutes, "work")
    if not sim.alive:
        return _done(sim, "draw_water", args, minutes, died=True)
    for it, k in use:
        sim._take_from(sim.inv, it, k)
        sim.ledger["sink"][("converted", it)] += k
    update_water(sim, st)
    st["fill_l"] = max(0.0, st["fill_l"] - qty)
    st["out_l"] += qty
    sim._add_inv(sim._stack(item, qty))
    typ = "rain_barrel" if st["type"] in ("rain_barrel", "cistern") else "pond"
    sim.ledger["source"][(f"water_src:{typ}", item)] += qty
    sim.stats["water_drawn"] += qty
    flush(sim, cell)
    return _done(sim, "draw_water", args, minutes, item=item, qty=qty, left_l=round(st["fill_l"], 1))


def toggle_gate(sim, bid, at=None):
    args = (bid,)
    cell, c, st = _find(sim, bid)
    if st is None or st["type"] != "gate":
        return _fail(sim, "gate", args, "das ist kein Tor")
    if at is not None:
        rect = (st["x"], st["y"], st["w"], st["h"])
        if at.get("cell") != cell or math.hypot(
                rect[0] + rect[2] / 2.0 - at["tile"][0], rect[1] + rect[3] / 2.0 - at["tile"][1]) \
                > REACH_TILES + 4:
            return _fail(sim, "gate", args, "zu weit weg")
    sim._advance(0.5, "work")
    st["open"] = not st["open"]
    _patch_nav(sim, cell, (st["x"], st["y"], st["w"], st["h"]))
    flush(sim, cell)
    return _done(sim, "gate", args, 0.5, open=st["open"])


def use_toilet(sim, bid, at=None):
    args = (bid,)
    cell, c, st = _find(sim, bid)
    if st is None or st["type"] != "compost_toilet":
        return _fail(sim, "toilet", args, "das ist keine Toilette")
    if st["uses"] >= PLANS["compost_toilet"]["capacity"]:
        return _fail(sim, "toilet", args, "die Toilette ist voll: leere den Eimer")
    sim._advance(4.0, "work")
    st["uses"] += 1
    flush(sim, cell)
    return _done(sim, "toilet", args, 4.0, uses=st["uses"])


def stow(sim, bid, item, qty, at=None):
    """Holz/Bretter ins Holzlager legen (aus dem Gepaeck); bleibt in der Bilanz (``stored_counts``)."""
    args = (bid, item, qty)
    cell, c, st = _find(sim, bid)
    if st is None or st["type"] != "wood_store":
        return _fail(sim, "stow", args, "das ist kein Holzlager")
    p = PLANS["wood_store"]
    qty = int(qty)
    if item not in p["store"]:
        return _fail(sim, "stow", args, "das gehört nicht ins Holzlager")
    if qty < 1 or sim.count(item) < qty:
        return _fail(sim, "stow", args, "so viel hast du nicht dabei")
    used = sum(IT.info(i)["mass"] * n for i, n in st["store"].items())
    if used + IT.info(item)["mass"] * qty > p["capacity_kg"] + 1e-9:
        return _fail(sim, "stow", args, "das Holzlager ist voll")
    sim._advance(1.0 + 0.2 * qty, "work")
    sim._take_from(sim.inv, item, qty)
    st["store"][item] = st["store"].get(item, 0) + qty
    flush(sim, cell)
    return _done(sim, "stow", args, 1.0 + 0.2 * qty)


def fetch(sim, bid, item, qty, at=None):
    args = (bid, item, qty)
    cell, c, st = _find(sim, bid)
    if st is None or st["type"] != "wood_store":
        return _fail(sim, "fetch", args, "das ist kein Holzlager")
    qty = int(qty)
    if qty < 1 or st["store"].get(item, 0) < qty:
        return _fail(sim, "fetch", args, "so viel liegt dort nicht")
    if sim.load() + IT.info(item)["mass"] * qty > sim.capacity() + 1e-9:
        return _fail(sim, "fetch", args, "zu schwer")
    sim._advance(1.0 + 0.2 * qty, "work")
    st["store"][item] -= qty
    if st["store"][item] <= 0:
        del st["store"][item]
    sim._add_inv(sim._stack(item, qty))
    flush(sim, cell)
    return _done(sim, "fetch", args, 1.0 + 0.2 * qty)


def stored_counts(sim):
    """Eingelagerte Gegenstaende fuer die Bestandsbilanz (``Sim._counts``)."""
    out = {}
    t = sim.__dict__.get("terra")
    if not t:
        return out
    for c in t["cells"].values():
        for st in c["b"].values():
            for it, n in (st.get("store") or {}).items():
                out[it] = out.get(it, 0) + n
    return out


# ------------------------------------------------------------------ Wirkungen (fuer andere Systeme)
def _structs(sim, typ=None, cell=None):
    for ck, c in list(_cells_ro(sim).items()):
        if cell is not None and ck != cell:
            continue
        for st in c["b"].values():
            if typ is None or st["type"] == typ:
                yield ck, st


def effects(sim, cell=None):
    """Wirkungs-Flags der Bauten (Hook fuer Landwirtschaft/Tiere/Gemeinschaft)."""
    gh = [st for _c, st in _structs(sim, "greenhouse", cell)]
    housing = {}
    for _c, st in _structs(sim, None, cell):
        p = PLANS.get(st["type"])
        if p and p["fn"] == "housing":
            housing[p["size"]] = housing.get(p["size"], 0) + p["capacity"]
    return {"greenhouse": bool(gh), "greenhouses": len(gh),
            "season_days": GREENHOUSE_SEASON_DAYS if gh else 0,
            "frost_protect_c": GREENHOUSE_TEMP_C if gh else 0.0,
            "raised_beds": sum(1 for _ in _structs(sim, "raised_bed", cell)),
            "soil_bonus": BED_SOIL_BONUS if any(True for _ in _structs(sim, "raised_bed", cell)) else 0.0,
            "toilet": any(st["uses"] < PLANS["compost_toilet"]["capacity"]
                          for _c, st in _structs(sim, "compost_toilet", cell)),
            "animal_housing": housing,
            "water_storage_l": round(sum(st.get("fill_l", 0.0) for _c, st in _structs(sim, None, cell)
                                         if "fill_l" in st), 1),
            "barricades": sum(1 for _ in _structs(sim, "barricade", cell))}


def in_greenhouse(sim, cell, x, y):
    for ck, st in _structs(sim, "greenhouse", cell):
        if st["x"] <= x < st["x"] + st["w"] and st["y"] <= y < st["y"] + st["h"]:
            return st
    return None


def growing_season_days(sim, base_days, cell=None, x=None, y=None):
    """Vegetationsdauer: unter einem Gewaechshaus (bzw. bei ``x is None``: irgendwo) laenger."""
    inside = bool(in_greenhouse(sim, cell, x, y)) if x is not None else effects(sim, cell)["greenhouse"]
    return base_days + (GREENHOUSE_SEASON_DAYS if inside else 0)


# ------------------------------------------------------------------ Darstellung (Client)
def _merge_rects(tiles):
    """Kachel-Dict ``{(x, y): code}`` zu Rechtecken ``[x, y, w, h, code]`` (Zeilenlaeufe, senkrecht verschmolzen)."""
    rows = {}
    for (x, y), code in tiles.items():
        rows.setdefault(y, []).append((x, code))
    runs = []
    for y in sorted(rows):
        xs = sorted(rows[y])
        i = 0
        while i < len(xs):
            x0, c0 = xs[i]
            j = i
            while j + 1 < len(xs) and xs[j + 1][0] == xs[j][0] + 1 and xs[j + 1][1] == c0:
                j += 1
            runs.append([x0, y, xs[j][0] - x0 + 1, 1, c0])
            i = j + 1
    out = []
    open_ = {}
    for r in runs:
        key = (r[0], r[2], r[4])
        prev = open_.get(key)
        if prev is not None and prev[1] + prev[3] == r[1]:
            prev[3] += 1
            open_[key] = prev
        else:
            r2 = list(r)
            out.append(r2)
            open_[key] = r2
    return out


def view_struct(st):
    p = PLANS.get(st["type"])
    d = {"id": st["id"], "type": st["type"], "name": p["name"] if p else "Teich",
         "x": st["x"], "y": st["y"], "w": st["w"], "h": st["h"], "rot": st.get("rot", 0),
         "blocks": _struct_blocks(st), "open": bool(st.get("open"))}
    if "fill_l" in st:
        cap = st.get("cap_l") or (p["capacity_l"] if p else 0.0)
        d["fill_l"] = round(st["fill_l"], 1)
        d["capacity_l"] = round(cap, 1)
    if "store" in st:
        d["store"] = dict(st["store"])
    if "uses" in st:
        d["uses"] = st["uses"]
    return d


def terrain_view(sim, cell):
    """Gelaende-Diff + Bauten der Zelle fuer den Client: Rechtecke ``g`` = ``[x, y, w, h, code]``."""
    c = cell_data(sim, cell)
    if not c:
        return {"cell": cell, "g": [], "b": [], "graves": [], "codes": CODE}
    for st in c["b"].values():
        if "fill_l" in st:
            update_water(sim, st)
    tiles = {tuple(int(v) for v in k.split(",")): code for k, code in c["g"].items()}
    return {"cell": cell, "g": _merge_rects(tiles),
            "b": [view_struct(st) for st in sorted(c["b"].values(), key=lambda s: s["id"])],
            "graves": [dict(g, free=grave_free(g)) for g in sorted(c["graves"].values(),
                                                                  key=lambda g: g["id"])],
            "pool_m3": round(c["pool"], 2), "codes": CODE}


def overlay_export(sim, cell, ex):
    """Export der Zelle mit Sperren (struct ``post`` auf blockierenden Kacheln) und ``terrain``
    (Kopie; das gespeicherte Original bleibt unveraendert)."""
    c = cell_data(sim, cell)
    if not c or not (c["g"] or c["b"]):
        return ex
    out = dict(ex, terrain=terrain_view(sim, cell))
    blocked = blocked_tiles(sim, cell)
    if blocked and "post" in ex["legend"]["struct"]:
        import base64
        code = ex["legend"]["struct"].index("post")
        arr = nav.decode_layer(ex["struct"], ex["width"], ex.get("height", ex["width"]))
        n = ex["width"]
        for (x, y) in blocked:
            if 0 <= x < n and 0 <= y < ex.get("height", n) and arr[y * n + x] == 0:
                arr[y * n + x] = code
        out["struct"] = base64.b64encode(bytes(arr)).decode("ascii")
    return out


def status(sim, cell, at=None):
    vid, mt = machine_of(sim)
    return {"available": _cw(sim) is not None, "cell": cell,
            "plans": plans(sim), "terrain": terrain_view(sim, cell) if cell else None,
            "dig": {"hand_m3_h": round(hand_rate(sim), 2), "tool": BODIES.best_dig(sim) >= CAT.DIG_MIN,
                    "machine": {"id": vid, "type": mt, "m3_h": MACHINES[mt][0],
                                "l_h": MACHINES[mt][1], "kinds": list(MACHINES[mt][2])}
                    if vid else None,
                    "kinds": {k: {"name": KIND_DE[k], "depth_m": DEPTH_M.get(k, WALL_H),
                                  **DIG_RULES[k]} for k in DIG_RULES}},
            "effects": effects(sim, cell), "helpers": helpers(sim)}


# ------------------------------------------------------------------ Bilanz
def audit(sim):
    """Sicherheitsnetz: Erdbilanz je Zelle (Loecher == Haufen + Waelle), Wasserstaende, Belegung."""
    from .sim import LedgerError
    t = sim.__dict__.get("terra")
    if not t:
        return
    for ck, c in t["cells"].items():
        holes = walls = 0.0
        for k, code in c["g"].items():
            kn = NAME_OF.get(code)
            if kn is None:
                raise LedgerError(f"unbekannter Gelaendecode {code} in {ck}")
            if kn in DEPTH_M:
                holes += TILE_AREA * DEPTH_M[kn]
            elif kn == "wall":
                walls += TILE_AREA * WALL_H
        if c["pool"] < -1e-6 or abs(holes - (c["pool"] + walls)) > 1e-6 * max(1.0, holes):
            raise LedgerError(f"Erdbilanz {ck} verletzt: Löcher {holes:.4f} "
                              f"!= Haufen {c['pool']:.4f} + Wälle {walls:.4f}")
        seen = {}
        for st in c["b"].values():
            if st["type"] not in PLANS and st["type"] != "pond_water":
                raise LedgerError(f"unbekannter Bautyp {st['type']}")
            if "fill_l" in st:
                cap = st.get("cap_l") or PLANS[st["type"]]["capacity_l"]
                if not (-1e-6 <= st["fill_l"] <= cap + 1e-6):
                    raise LedgerError(f"Füllstand {st['id']} ausserhalb 0..{cap}")
                if abs(st["fill_l"] - (st["in_l"] - st["out_l"] - st["lost_l"])) > 1e-3:
                    raise LedgerError(f"Wasserbilanz {st['id']} verletzt")
            if "store" in st:
                kg = sum(IT.info(i)["mass"] * n for i, n in st["store"].items())
                if kg > PLANS["wood_store"]["capacity_kg"] + 1e-6 or any(n < 1 for n in st["store"].values()):
                    raise LedgerError(f"Lagerbestand {st['id']} ungültig")
            if st["blocks"]:
                for tl in _tiles((st["x"], st["y"], st["w"], st["h"])):
                    if tl in seen:
                        raise LedgerError(f"Bauten überlappen bei {tl}")
                    seen[tl] = st["id"]
        for g in c["graves"].values():
            if len(g["bodies"]) > g["slots"]:
                raise LedgerError(f"Grab {g['id']} überfüllt")
