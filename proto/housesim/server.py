"""HTTP-API fuer den Phaser-Client (#71): der Haus-Sim-Kern hinter FastAPI.

    python -m proto.housesim.server --port 8160 [--backend claude|stub|channel] [--narrate llm|template]
                                    [--seed 42]

Vertrag: ``docs/CLIENT_API.md``. Eine Sitzung pro Prozess; der Zug-Ablauf ist derselbe wie in der
CLI (``play.Game``: Uebersetzer -> Sim-Kern -> Erzaehler -> Diagnose-Log).

Eisernes Prinzip: Dieses Modul LIEST nur den Sim-Zustand und schreibt ihn nie. Bewegung, Zeit,
Entdeckungen laufen ueber ``Game.move_to``/``Game.submit`` und damit ueber Sim-Kern-Funktionen. Die
Kacheln von Leichen/Tieren sind reine Darstellung (deterministisch gewaehlt, nie Sim-Zustand).
"""
from __future__ import annotations

import argparse
import json
import math
import random
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import bodies as BODIES
from . import interact as IA
from . import climate as CLIM
from . import dead as DEAD
from . import drive as DRIVE
from . import drive_api as DRVAPI
from . import construct as CONS
from . import build_api as BLDAPI
from . import nature as NAT
from . import items as IT
from . import phone as PHONE
from . import contacts as CON
from . import travel as TR
from . import pets as PETS
from . import pv as PV
from . import profile as PROF
from . import savegame as SAVE
from .intent import get_planner
from .names import DE_ITEM, HUNGER, SLEEPY, THIRST, de, de_text, stage  # noqa: F401
from .play import INTRO, SESSIONS, Game, LLMNarrator, clock
from .sim import get_world

DEFAULT_PORT = 8160
RECENT_LOG = 8                       # Zeilen "log_tail"
# Stimmung im Sim-Kern: -1 (Schock) .. +1 (gefasst), Start 0.0. Der Client bekommt wie bei allen
# Statuswerten 0..1 mit 1 = bestmoeglich ((mood + 1) / 2) und ein dazu passendes Wort.
MOOD = [(0.3, "gefasst"), (-0.15, "ruhig"), (-0.45, "gedrückt"), (-0.75, "niedergeschlagen"),
        (-9.0, "verzweifelt")]
HEALTH = [(0.9, "gesund"), (0.6, "angeschlagen"), (0.3, "verletzt"), (-9.0, "schwer verletzt")]
GUI_INTRO = INTRO.split("\nSchreib einfach")[0]       # ohne Hinweis auf CLI-Meta-Befehle


def visual_of(stage_no):
    """Darstellungsstufe einer Leiche: 1-3 frisch, 4-8 verwest, 9-10 Skelett."""
    return "fresh" if stage_no <= 3 else ("decayed" if stage_no <= 8 else "skeleton")


def mood_value(mood):
    """Stimmung -1..1 (Sim-Kern) -> 0..1, 1 = bestmoeglich (wie alle Statuswerte)."""
    return round((max(-1.0, min(1.0, mood)) + 1.0) / 2.0, 2)


def _word(v, table):
    for lim, w in table:
        if v > lim:
            return w
    return table[-1][1]


# ------------------------------------------------------------------ Darstellungs-Kacheln
class Layout:
    """Kacheln fuer Spielfigur, Leichen und Tiere: reine Darstellung (kein Sim-Zustand). Die Wahl
    ist deterministisch (Seed + ID) und wird je (ID, Knoten) gemerkt, damit nichts springt."""

    def __init__(self, world, seed):
        self.w, self.seed = world, seed
        self.cache = {}

    # -- freie Kacheln eines Knotens
    def _blocked(self, node):
        out = set()
        for o in self.w.home_objs:
            if o["node"] == node and o["blocks"]:
                out |= {(x, y) for x in range(o["x"], o["x"] + o["w"])
                        for y in range(o["y"], o["y"] + o["h"])}
        for o in self.w.node_objs.get(node, ()):          # Raeume fremder Gebaeude (#92)
            out |= {(x, y) for x in range(o["x"], o["x"] + o["w"])
                    for y in range(o["y"], o["y"] + o["h"])}
        for cid in self.w.nodes[node].containers:
            xy = self.w.containers[cid].xy
            if xy:
                out.add((int(xy[0]), int(xy[1])))
        return out

    def _tiles(self, node):
        n = self.w.nodes[node]
        return sorted({(x, y) for (rx, ry, rw, rh) in n.rects
                       for x in range(rx, rx + rw) for y in range(ry, ry + rh)})

    def room_tile(self, node, key, taken=(), near_rect=None):
        """Freie Kachel im Raum. ``near_rect`` (x,y,w,h): bevorzugt direkt daneben (z. B. Bett)."""
        n = self.w.nodes[node]
        if not n.rects:                                  # Aussenknoten/Nachbarhaus: Knotenpunkt
            return (int(n.pos[0]), int(n.pos[1]))
        blocked = self._blocked(node) | set(taken)
        tiles = [t for t in self._tiles(node) if t not in blocked]
        if not tiles:
            return (int(n.pos[0]), int(n.pos[1]))
        if near_rect:
            bx, by, bw, bh = near_rect
            cx, cy = bx + bw / 2.0, by + bh / 2.0

            def gap(t):                                   # Abstand zum Rechteck (0 = anliegend)
                dx = max(bx - t[0], 0, t[0] - (bx + bw - 1))
                dy = max(by - t[1], 0, t[1] - (by + bh - 1))
                return (max(dx, dy), (t[0] - cx) ** 2 + (t[1] - cy) ** 2, t[1], t[0])
            return min(tiles, key=gap)
        inner = [t for t in tiles if all((t[0] + dx, t[1] + dy) not in blocked
                                         for dx in (-1, 0, 1) for dy in (-1, 0, 1))
                 and any(rx + 1 <= t[0] < rx + rw - 1 and ry + 1 <= t[1] < ry + rh - 1
                         for (rx, ry, rw, rh) in n.rects)]
        pool = inner or tiles
        return random.Random(f"{self.seed}|{key}|tile").choice(pool)

    def beside(self, node, ref, taken=()):
        """Freie Kachel moeglichst nah an ``ref`` (folgender Hund neben dem Spieler)."""
        n = self.w.nodes[node]
        if not n.rects:
            return (ref[0] + 1, ref[1])
        blocked = self._blocked(node) | set(taken) | {tuple(ref)}
        tiles = [t for t in self._tiles(node) if t not in blocked]
        if not tiles:
            return tuple(ref)
        return min(tiles, key=lambda t: ((t[0] - ref[0]) ** 2 + (t[1] - ref[1]) ** 2, t[1], t[0]))

    def bed_rect(self, node):
        for o in self.w.home_objs:
            if o["node"] == node and o["type"].startswith("bed"):
                return (o["x"], o["y"], o["w"], o["h"])
        return None

    def anchor(self, node, taken=()):
        """Standard-Kachel der Figur in einem Knoten (Mitte des Raums bzw. Knotenpunkt)."""
        n = self.w.nodes[node]
        if not n.rects:
            return (int(n.pos[0]), int(n.pos[1]))
        c = (int(n.pos[0]), int(n.pos[1]))
        blocked = self._blocked(node) | set(taken)
        tiles = [t for t in self._tiles(node) if t not in blocked]
        return min(tiles, key=lambda t: ((t[0] - c[0]) ** 2 + (t[1] - c[1]) ** 2, t[1], t[0])) \
            if tiles else c

    def cell_of(self, node):
        """Zelle (Hex-Welt #88), deren Raster die Kacheln dieses Knotens liegen; None = Einzel-Ausschnitt."""
        return self.w.nodes[node].cell

    def frame_of(self, node):
        """Raster (Frame-ID | None = Welt), in dem die Kacheln dieses Knotens liegen (#76)."""
        return self.w.nodes[node].frame

    def level_of(self, node):
        """Ebene im Gebaeude (#83): -1 Keller, 0 Erdgeschoss/draussen, 1.. Obergeschosse."""
        return self.w.nodes[node].level

    def shaft_tile(self, node):
        """Standkachel im Schacht (Treppe/Aufzug) des Knotens oder None (nach Ebenenwechsel)."""
        for sh in self.w.shafts:
            for lv, rid in sh["rooms"].items():
                nid = "cellar" if int(lv) < 0 else f"r{rid}"
                if nid == node:
                    x, y, w_, h_ = sh["rect"]
                    return (x + max(0, w_ // 2 - 1), y + max(0, h_ // 2 - 1))
        return None

    def contains(self, node, tile):
        n = self.w.nodes[node]
        if not n.rects:
            return True
        tl = tuple(tile)
        if any(rx <= tl[0] < rx + rw and ry <= tl[1] < ry + rh for (rx, ry, rw, rh) in n.passage):
            return True                                   # Tuerkachel beim Durchgehen (kein Moebel in Tueren)
        return tl in set(self._tiles(node)) and tl not in self._blocked(node)

    # -- Objekte
    def object_tile(self, oid, node, near_bed=False, taken_ids=()):
        key = (oid, node)
        if key not in self.cache:
            taken = {t for (o, nd), t in self.cache.items() if nd == node and o != oid}
            near = self.bed_rect(node) if near_bed else None
            self.cache[key] = self.room_tile(node, oid, taken, near)
        return self.cache[key]


# ------------------------------------------------------------------ Sitzung
class Session:
    """Eine laufende Partie: ``play.Game`` + Darstellungszustand (Kachel der Figur)."""

    def __init__(self, seed, profile, backend, narrate, log_dir):
        planner = get_planner(backend)
        narrator = LLMNarrator(planner) if narrate == "llm" and hasattr(planner, "client") \
            else None
        self.game = Game(seed, planner, narrator, inp=lambda _p="": "n", out=lambda _t: None,
                         log_dir=log_dir, confirm=False, backend=backend, narrate=narrate,
                         profile=profile)
        self.seed = seed
        self.layout = Layout(self.game.sim.world, seed)
        w = self.game.sim.world
        start = w.player_start
        if start and self.game.sim.pos in w.home_rooms and \
                w.node_at_tile(*start, frame=w.player_start_frame,
                               level=w.player_start_level) == self.game.sim.pos:
            self.tile = (int(start[0]), int(start[1]))
            self.frame = w.player_start_frame
        else:
            self.tile = self.layout.anchor(self.game.sim.pos)
            self.frame = self.layout.frame_of(self.game.sim.pos)    # None = Welt (#76)
        self.cell = self.layout.cell_of(self.game.sim.pos)          # Hex-Welt (#88)
        self.level = self.layout.level_of(self.game.sim.pos)        # Ebene (#83)
        self.node = self.game.sim.pos
        self.idea_cache = {}                 # LLM-Ideen der letzten Anfrage (interact.ideas)
        self.lock = threading.Lock()

    @property
    def sim(self):
        return self.game.sim

    def _resync_tile(self):
        """Nach einem Freitext-Zug: hat der Sim-Kern die Figur umgesetzt, Kachel im neuen Knoten."""
        if self.sim.pos != self.node:
            self.node = self.sim.pos
            self.tile = self.layout.anchor(self.node, self._occupied(self.node))
            self.frame = self.layout.frame_of(self.node)
            self.cell = self.layout.cell_of(self.node)
            self.level = self.layout.level_of(self.node)

    def _occupied(self, node):
        return {t for (_o, nd), t in self.layout.cache.items() if nd == node}

    # -- Aktionen
    def act(self, text):
        res = self.game.submit(text)
        self._resync_tile()
        return {"narration": res.narration, "events": res.events, "state": self.state()}

    def move(self, tile, frame=None, level=0, cell=None):
        sim, w = self.sim, self.sim.world
        if not sim.alive:
            return {"ok": False, "narration": "Du bist tot.", "events": [], "state": self.state()}
        tile = (int(tile[0]), int(tile[1]))
        cell = cell or self.cell
        if w.cells is not None and frame is None and level == 0:
            # Hex-Welt: eine Kachel jenseits der Zellgrenze gehoert zur Nachbarzelle (Kachel umrechnen)
            cw = w.cells
            nc = cw.cell_at_tile(cell, tile)
            if nc != cell:                    # Nachbarzelle noch nicht da (Vorausladen zu langsam): jetzt anlegen
                cw.materialize([nc])
                w.sync_cells()
                tile = cw.local_tile(nc, cw.global_tile(cell, tile))
                cell = nc
        target = w.node_at_tile(*tile, frame=frame, level=level, cell=cell)
        door = w.passage_at(*tile, frame=frame, level=level, cell=cell)
        if len(door) > 1 and sim.pos in door:     # Tuerkachel zwischen zwei Raeumen: Ziel ist die andere Seite
            target = next(n for n in door if n != sim.pos)
        if target is None:                        # Ebene ohne Raum an dieser Kachel (#83)
            return {"ok": False, "narration": None, "events": [], "state": self.state()}
        if target == sim.pos:                     # gleicher Knoten: Laufen kostet keine Spielzeit
            if self.layout.contains(target, tile):
                self.tile, self.frame, self.level, self.cell = tile, frame, level, cell
                return {"ok": True, "narration": None, "events": [], "state": self.state()}
            return {"ok": False, "narration": None, "events": [], "state": self.state()}
        res = self.game.move_to(target)
        self.node = sim.pos
        if res.ok and self.layout.contains(target, tile):
            self.tile, self.frame, self.level, self.cell = tile, frame, level, cell
        else:
            self.tile = self.layout.anchor(self.node, self._occupied(self.node))
            self.frame = self.layout.frame_of(self.node)
            self.cell = self.layout.cell_of(self.node)
            self.level = self.layout.level_of(self.node)
        return {"ok": res.ok, "narration": res.narration or None, "events": res.events,
                "state": self.state()}

    # -- Interaktion (#73): Optionen/Ausfuehrung ueber interact.py, Ausfuehrung ueber Game.interact
    def _same_raster(self, tgt, node):
        """Liegt die Objekt-Kachel im Raster (Frame/Zelle/Ebene) des Knotens? (#113)
        Sonst waeren Objekt- und Figur-Kachel in verschiedenen Koordinatensystemen."""
        if not tgt.get("tile"):
            return False
        L = self.layout
        if tgt.get("frame", L.frame_of(node)) != L.frame_of(node):
            return False
        if "cell" in tgt and tgt["cell"] != L.cell_of(node):
            return False
        return tgt.get("level", L.level_of(node)) == L.level_of(node)

    def interact_do(self, option_id):
        cand = IA.resolve(self, option_id)
        ok, why, _m = IA.check(self, cand)
        if not ok:
            return {"ok": False, "reason": why, "narration": f"Das geht gerade nicht: {why}",
                    "events": [], "state": self.state()}
        tgt = IA.info(self, cand.ref)
        res = self.game.interact(cand.label, cand.steps)
        if self.sim.pos != self.node:                  # Figur wurde vom Sim-Kern umgesetzt
            self.node = self.sim.pos
            occ = self._occupied(self.node)
            self.frame = self.layout.frame_of(self.node)
            self.cell = self.layout.cell_of(self.node)
            self.level = self.layout.level_of(self.node)
            shaft = self.layout.shaft_tile(self.node) if tgt.get("kind") in ("stairs", "elevator") \
                else None
            self.tile = shaft or (self.layout.beside(self.node, tgt["tile"], occ)
                                  if tgt.get("node") == self.node
                                  and self._same_raster(tgt, self.node)
                                  else self.layout.anchor(self.node, occ))
        elif (not res.rejected and tgt.get("node") == self.node
              and self._same_raster(tgt, self.node)
              and tgt.get("kind") not in ("stairs", "elevator")
              and math.hypot(self.tile[0] - tgt["tile"][0], self.tile[1] - tgt["tile"][1]) > 3.0):
            # Gleicher Knoten, aber die gemeldete Kachel ist veraltet/weit weg (der Client meldet
            # seine Ankunft erst nach dem Zug): die Aktion lief am Objekt, also steht die Figur daneben.
            self.tile = self.layout.beside(self.node, tgt["tile"], self._occupied(self.node))
        return {"ok": not res.rejected, "reason": None, "narration": res.narration,
                "events": res.events, "state": self.state()}

    def travel_go(self, spec, mode):
        """Reise (#89): Sim-Kern fuehrt aus (``Game.travel``); danach steht die Figur am Ziel."""
        from . import travel as TR
        sim = self.sim
        turn, res = self.game.travel(spec, mode)
        if res.get("arrived"):
            a = res["arrival"]
            self.node = sim.pos
            self.cell, self.tile = a["cell"], (a["tile"][0], a["tile"][1])
            self.frame, self.level = None, 0
            self.world_tick()
        elif res.get("died"):
            self._resync_tile()
        return {"ok": bool(res.get("ok")), "reason": res.get("reason"), "died": bool(res.get("died")),
                "arrived": bool(res.get("arrived")), "minutes": res.get("minutes", 0.0),
                "narration": turn.narration or None, "events": turn.events,
                "travel": {k: v for k, v in res.items() if k not in ("events",)},
                "travel_events": res.get("events", []), "state": self.state()}

    def world_tick(self):
        """Hex-Welt (#88): Gelaendeknoten fuer neu angelegte Zellen und Vorausladen, wenn sich die
        Figur dem Zellrand naehert (Hintergrund, ohne Spielstopp)."""
        w = self.sim.world
        cw = w.cells
        if cw is None:
            return
        w.sync_cells()
        CONS.ensure_nav(self.sim)                 # Bauten/Gelaende sperren neu gebaute Raster (#99)
        tile = self.tile
        if self.frame is not None:
            gr = w.cell_grids.get(self.cell)
            tile = gr.world_anchor(self.frame, tile) if gr else None
        if tile is not None and self.cell:
            cw.on_player_moved(self.cell, (int(tile[0]), int(tile[1])))

    def world_info(self):
        """``state.world`` (nur Hex-Welt): Zelle der Figur, Startzelle, angelegte und ausstehende Zellen."""
        cw = self.sim.world.cells
        if cw is None:
            return {"mode": "area"}
        return {"mode": "cells", "cell": self.cell, "start_cell": self.sim.world.home_cell,
                "cells": cw.materialized(), "pending": cw.pending()}

    def _inventory(self):
        sim = self.sim
        out = []
        for it, n in sim.inv_counts().items():
            inf = IT.info(it)
            q = None
            if inf.get("hl"):
                qs = []
                for s in sim.inv:
                    if s["item"] == it:
                        cp = dict(s)
                        sim._decay_stack(cp)          # Kopie: Anzeige veraendert nichts
                        qs.append(cp["q"])
                q = round(min(qs), 2)
            out.append({"id": it, "item": de(it), "qty": n, "unit_kg": inf["mass"],
                        "mass_kg": round(inf["mass"] * n, 2), "quality": q,
                        "state": None if q is None else
                        ("frisch" if q > 0.7 else "noch gut" if q > 0.4 else "angegangen"),
                        "edible": bool(inf.get("kcal") or inf.get("water") or inf.get("heal"))})
        return out

    # -- State
    def state(self):
        sim, g = self.sim, self.game
        self.world_tick()
        CON.update(sim)                       # Verabredungen: Ankunft per Reise/Fahrt (#98)
        prof = sim.profile
        m = int(sim.t + _start_min())
        day = int(m // 1440)
        inv = sim.inv_counts()
        indoor = sim.pos in sim.world.home_rooms or sim.world.nodes[sim.pos].kind == "room"
        temp = CLIM.temp_at(sim, sim.t, indoor, self.layout.level_of(sim.pos))
        corpses = self._corpses()
        return {
            "seed": self.seed,
            "time": {"day": day, "clock": f"{m % 1440 // 60:02d}:{m % 60:02d}",
                     "minutes": round(sim.t, 1)},
            "player": {"node": sim.pos, "node_name": de_text(sim.world.nodes[sim.pos].name),
                       "tile": list(self.tile), "frame": self.frame, "level": self.level,
                       "cell": self.cell, "alive": bool(sim.alive)},
            "building": self._building(),
            "status": {
                "hunger": {"label": stage(sim.hunger, HUNGER), "value": round(sim.hunger, 2)},
                "thirst": {"label": stage(sim.thirst, THIRST), "value": round(sim.thirst, 2)},
                "fatigue": {"label": stage(sim.sleep_need, SLEEPY),
                            "value": round(sim.sleep_need, 2)},
                "mood": {"label": _word(sim.mood, MOOD), "value": mood_value(sim.mood)},
                "health": {"label": _word(sim.hp, HEALTH), "value": round(max(0.0, sim.hp), 2)},
                "illness": "Durchfall" if BODIES.is_ill(sim) else None,
                "load_kg": round(sim.load(), 1), "capacity_kg": round(sim.capacity(), 1),
                "power": bool(sim.power_ok()), "water": bool(sim.water_pressure() > 0.5),
                "indoor_temp_c": round(temp, 1)},
            "profile": ({"name": prof.name, "age": prof.age, "beruf": prof.beruf_label(),
                         "wohnort": PROF.WOHNORT_LABEL[prof.wohnort]} if prof else None),
            "corpses": corpses,
            "pets": self._pets(),
            "inventory": self._inventory(),
            "log_tail": [ln for _d, ln in g.chron.lines][-RECENT_LOG:],
            "ended": g.ended,
            **NAT.state_fields(sim, indoor, bool(sim.power_ok())),
            "pv": PV.state_view(sim),
            "meetings": CON.markers(sim),
            **({"world": self.world_info()} if sim.world.cells is not None else {}),
            **({"drive": DRVAPI.state_field(self)} if sim.world.cells is not None else {}),
        }

    def _building(self):
        """Stockwerke des Starthauses (#83) fuer Etagenanzeige/Aufzugmenue; None ohne Stockwerke."""
        w = self.sim.world
        lo, hi = w.level_range
        if (lo, hi) == (0, 0):
            return None
        return {"level_range": [lo, hi],
                "levels": [{"level": lv, "name": IA.level_name(lv)} for lv in range(lo, hi + 1)],
                "shafts": [{"id": s["id"], "kind": s["kind"], "rect": s["rect"],
                            "levels": sorted(int(k) for k in s["rooms"])} for s in w.shafts],
                "elevator_power": bool(self.sim.power_ok())}

    def _corpses(self):
        sim = self.sim
        w = sim.world
        out = []
        vis = DEAD.visible_nodes(self)                 # Tote der Hex-Welt nur in der Naehe (#94)
        ids = set(sim.discovered.get("corpses", []))
        ids |= {oid for oid, o in sim.objects.items()  # draussen (Strasse, Fahrzeug) schon von weitem
                if o.get("wid") and o["node"] in vis and DEAD.outdoors(sim, o["node"])}
        for oid in sorted(ids):
            o = sim.objects.get(oid)
            if o is None:                              # begraben/entfernt
                continue
            if o.get("wid") and o["node"] not in vis:
                continue
            m = sim.corpse_member(oid)
            st = BODIES.body_stage(sim, oid)
            geo = w.cont_geo.get(o.get("cont")) if o.get("cont") else None
            frame, level = self.layout.frame_of(o["node"]), self.layout.level_of(o["node"])
            if geo:                                    # Fahrzeug-Toter: neben der Fahrertuer (#109)
                tile, frame, level = DEAD.beside_vehicle(geo["rect"]), geo["frame"], geo["level"]
            else:
                tile = self.layout.object_tile(oid, o["node"],
                                               near_bed=bool(m and m.relation == "partner"))
                if o.get("wid") and not w.nodes[o["node"]].rects:       # draussen: nicht aufeinander
                    h = random.Random(f"{oid}|tile").random
                    tile = (tile[0] + int(h() * 9) - 4, tile[1] + int(h() * 9) - 4)
            out.append({"id": oid, "tile": list(tile), "frame": frame,
                        "cell": self.layout.cell_of(o["node"]),
                        "level": level,
                        "name": m.name if m else None,
                        "stage": st, "stage_name": BODIES.stage_name(st), "visual": visual_of(st),
                        "covered": sim.obj_get(oid) == "zugedeckt"})
        return out

    def _pets(self):
        sim = self.sim
        out = []
        taken = {tuple(self.tile)}
        vis = DEAD.visible_nodes(self)                 # Tiere der Hex-Welt nur in der Naehe (#94)
        for pid, p in sorted(sim.pets.items()):
            if p.get("wid") and p["status"] != "folgt" and p["node"] not in vis:
                continue
            seen = p["met"] or p["found_dead"]
            heard = (not seen) and PETS.alive(p) and PETS.can_hear(sim, p)
            if not (seen or heard):
                continue
            ent = {"id": pid, "species": p["species"], "name": p["name"] if seen else None,
                   "tile": None, "alive": PETS.alive(p), "following": p["status"] == "folgt",
                   "own": bool(p["own"])}
            if seen:
                node = PETS.node_of(sim, p)
                if ent["following"]:
                    tile = self.layout.beside(node, self.tile, taken)
                    taken.add(tile)
                else:
                    tile = self.layout.object_tile(pid, node)
                ent["tile"] = list(tile)
                ent["frame"] = self.frame if ent["following"] else self.layout.frame_of(node)
                ent["cell"] = self.cell if ent["following"] else self.layout.cell_of(node)
                ent["level"] = self.level if ent["following"] else self.layout.level_of(node)
            else:
                ent["heard"] = True
            out.append(ent)
        return out


def _start_min():
    from .sources import START_MIN
    return float(START_MIN)


# ------------------------------------------------------------------ App
class NewReq(BaseModel):
    seed: int | None = None
    answers: dict | None = None


class ActReq(BaseModel):
    text: str


class PvInstallReq(BaseModel):
    kind: str                          # island_inverter | transfer_switch (#84)


class MoveReq(BaseModel):
    tile: list[int]
    frame: int | None = None          # Raster der Kachel: None = Welt, sonst Frame-ID (#76)
    level: int = 0                    # Ebene der Kachel (#83): -1 Keller, 0 EG, 1.. Obergeschosse
    cell: str | None = None           # Hex-Welt (#88): Zelle, deren Raster die Kachel meint (None = aktuelle)


class MaterializeReq(BaseModel):
    """Hex-Welt (#88): Zellen anlegen - Liste, Gebaeude/POI (alle beruehrten Zellen) oder Ring."""
    cells: list[str] | None = None
    building: str | None = None
    poi: str | None = None
    around: str | None = None
    ring: int = 1


class TravelReq(BaseModel):
    """Reise (#89): Ziel als Ort (``place``: Gebaeude-/POI-ID), Zelle oder Koordinate."""
    place: str | None = None
    cell: str | None = None
    lat: float | None = None
    lon: float | None = None
    mode: str | None = None           # foot | bicycle | car (plan: leer = alle)


class RefReq(BaseModel):
    kind: str
    id: str


class InteractReq(BaseModel):
    ref: RefReq
    with_item: str | None = None


class DoReq(BaseModel):
    option_id: str


class PhoneOpenReq(BaseModel):
    app: str


class PhoneActReq(BaseModel):
    app: str | None = None
    action: str
    params: dict | None = None


class PreviewReq(BaseModel):
    answers: dict | None = None
    seed: int | None = None


class Utf8JSON(JSONResponse):
    """JSON mit ausdruecklichem Zeichensatz: ohne ``charset`` lesen Clients, die nach HTTP-Standard
    ISO-8859-1 annehmen (z. B. PowerShell), "ungeöffnet" als "ungeÃ¶ffnet" (#92). Die Bytes selbst
    waren immer korrektes UTF-8."""
    media_type = "application/json; charset=utf-8"


def _err(status, msg):
    return Utf8JSON(status_code=status, content={"error": msg})


def create_app(seed=42, backend="stub", narrate="template", log_dir=SESSIONS, saves=None):
    """``saves``: Ablage fuer den Spielstand (#91, ``savegame.SqliteStore``/``FileStore``) oder
    ``None`` = nichts speichern/laden. Mit Ablage wird eine vorhandene Partie beim Start geladen
    und nach jedem abgeschlossenen Zug/Move/Interaktion/Reise atomar gespeichert."""
    app = FastAPI(title="Haus-Sim API (v2-Prototyp)", default_response_class=Utf8JSON)
    holder = app.state.holder = {"session": None, "saves": saves, "save_error": None}
    glock = threading.Lock()

    def persist(s, res=None):
        """Spielstand nach einer abgeschlossenen Aktion schreiben (Fehler brechen den Zug nie ab)."""
        if saves is not None:
            try:
                SAVE.save(s, saves)
                holder["save_error"] = None
            except Exception as e:  # noqa: BLE001
                holder["save_error"] = f"{type(e).__name__}: {e}"
                print(f"WARNUNG: Spielstand nicht gespeichert ({holder['save_error']})")
        return res

    if saves is not None:                       # vorhandene Partie fortsetzen (#91)
        try:
            prof = SAVE.peek_profile(saves, get_world(seed), seed=seed)
            if prof is not None:
                s0 = Session(seed, prof, backend, narrate, log_dir)
                SAVE.load_into(s0, saves)
                s0.world_tick()
                holder["session"] = s0
                print(f"Spielstand geladen (Tag {int(s0.sim.t // 1440)}, "
                      f"{'lebt' if s0.sim.alive else 'tot'}).")
        except Exception as e:  # noqa: BLE001 - alter/beschaedigter Stand: neues Spiel, nie abstuerzen
            holder["session"] = None
            print(f"Spielstand nicht geladen, neues Spiel ({type(e).__name__}: {e})")

    @app.exception_handler(HTTPException)
    async def _http(_r, e):
        return _err(e.status_code, str(e.detail))

    @app.exception_handler(RequestValidationError)
    async def _val(_r, e):
        return _err(400, "ungültige Eingabe: " + "; ".join(
            f"{'.'.join(str(x) for x in er['loc'][1:])}: {er['msg']}" for er in e.errors()))

    @app.exception_handler(Exception)
    async def _boom(_r, e):
        return _err(500, f"{type(e).__name__}: {e}")

    def need():
        s = holder["session"]
        if s is None:
            raise HTTPException(404, "keine Sitzung – zuerst POST /api/new")
        return s

    @app.get("/api/profile/options")
    def profile_options():
        return PROF.options(seed)

    @app.post("/api/profile/preview")
    def profile_preview(req: PreviewReq):
        try:
            return PROF.preview(req.seed if req.seed is not None else seed, req.answers or {})
        except (PROF.ProfileError, KeyError, TypeError, ValueError) as e:
            raise HTTPException(400, f"ungültiges Profil: {e}")

    @app.post("/api/new")
    def new(req: NewReq):
        if req.seed is not None and req.seed != seed:
            raise HTTPException(409, f"Seed {req.seed} passt nicht zur Karte des Servers "
                                     f"(Seed {seed})")
        try:
            profile = PROF.build_profile(seed, req.answers) if req.answers is not None \
                else PROF.random_profile(seed)
        except (PROF.ProfileError, KeyError, TypeError, ValueError, IndexError) as e:
            raise HTTPException(400, f"ungültiges Profil: {e}")
        with glock:
            holder["session"] = s = Session(seed, profile, backend, narrate, log_dir)
        with s.lock:
            return persist(s, {"narration": GUI_INTRO, "state": s.state()})

    @app.get("/api/state")
    def state():
        s = need()
        with s.lock:
            return s.state()

    @app.post("/api/act")
    def act(req: ActReq):
        s = need()
        text = req.text.strip()
        if not text:
            raise HTTPException(400, "leere Eingabe")
        with s.lock:
            return persist(s, s.act(text))

    @app.post("/api/pv/install")
    def pv_install(req: PvInstallReq):
        s = need()
        with s.lock:
            ok, text = PV.install(s.sim, req.kind)
            if ok:
                persist(s)
            return {"ok": ok, "text": text, "pv": PV.state_view(s.sim), "state": s.state()}

    @app.post("/api/move")
    def move(req: MoveReq):
        s = need()
        if len(req.tile) != 2:
            raise HTTPException(400, "tile muss [x, y] sein")
        x, y = req.tile
        size = s.sim.world.meta.get("size", 800)
        if not (0 <= x < size and 0 <= y < size):
            raise HTTPException(400, "Kachel liegt außerhalb der Karte")
        w = s.sim.world
        if req.cell is not None and (w.cells is None or not w.cells.is_materialized(req.cell)):
            raise HTTPException(400, "unbekannte oder nicht angelegte Zelle")
        grids = w.cell_grids.get(req.cell or s.cell) if w.cell_grids else w.grids
        if req.frame is not None and (grids is None or req.frame not in grids.frames):
            raise HTTPException(400, "unbekannter Frame")
        with s.lock:
            if (s.sim.__dict__.get("drive") or {}).get("in"):
                raise HTTPException(409, "Du sitzt im Fahrzeug: erst aussteigen")
            before = (s.sim.t, s.sim.pos, s.tile, s.frame, s.level, s.cell)
            res = s.move((x, y), req.frame, req.level, req.cell)
            if before != (s.sim.t, s.sim.pos, s.tile, s.frame, s.level, s.cell):
                persist(s)
            return res

    # ---- Hex-Welt (#88): Zellen anlegen, Detail je Zelle laden
    def cellworld():
        from .sim import get_cell_world
        cw = get_cell_world()
        if cw is None:
            raise HTTPException(404, "keine Hex-Welt (Server ohne --cells)")
        return cw

    @app.get("/api/world")
    def world_info():
        from .sim import get_cell_world
        cw = get_cell_world()
        if cw is None:
            return {"mode": "area"}
        return {"mode": "cells", "start_cell": cw.start_cell(), "cells": cw.materialized(),
                "pending": cw.pending(), "tile_m": 0.25, "size": 800}

    @app.get("/api/cells")
    def cells_list():
        cw = cellworld()
        return {"start_cell": cw.start_cell(),
                "cells": [cw.store.summary(c) for c in cw.materialized()],
                "pending": cw.pending(), "errors": dict(cw.errors)}

    @app.get("/api/cell/{cell}")
    def cell_detail(cell: str, create: int = 0):
        cw = cellworld()
        if not cw.is_materialized(cell):
            if not create:
                raise HTTPException(404, "Zelle nicht angelegt (create=1 legt sie an)")
            try:
                cw.materialize([cell])
            except Exception as e:  # noqa: BLE001
                raise HTTPException(400, f"Zelle nicht anlegbar: {e}")
        ex = dict(cw.export(cell))
        s = holder["session"]
        if s is not None:                     # bewegte Fahrzeuge (#97) ueber den Export legen
            with s.lock:
                ex = dict(DRIVE.overlay_export(s.sim, cell, ex))
                ex = dict(CONS.overlay_export(s.sim, cell, ex))     # Bauten + Gelaende-Diff (#99)
        if not ex.get("player_start"):        # Zelle ohne Startgebaeude: Client braucht eine Figur-Startkachel
            ex["player_start"] = [ex["width"] // 2, ex["height"] // 2]
        return ex

    @app.post("/api/cells/materialize")
    def cells_materialize(req: MaterializeReq):
        cw = cellworld()
        try:
            if req.building:
                new = cw.materialize_building(req.building)
            elif req.poi:
                new = cw.materialize_poi(req.poi)
            elif req.around:
                new = cw.ensure_ring(req.around, max(0, min(3, req.ring)))
            elif req.cells:
                new = cw.materialize(req.cells)
            else:
                raise HTTPException(400, "cells, building, poi oder around angeben")
        except KeyError as e:
            raise HTTPException(404, str(e))
        s = holder["session"]
        if s is not None:
            with s.lock:
                s.sim.world.sync_cells()
        return {"new": new, "cells": cw.materialized()}

    @app.get("/api/places")
    def places(kind: str = "supermarket", limit: int = 5):
        cw = cellworld()
        return {"places": cw.find_places(kind, None, max(1, min(20, limit)))}

    # ---- Reisen ueber das Strassennetz (#89): der Client fragt, der Sim-Kern rechnet und bucht
    def _travel_spec(req):
        return {"place": req.place, "cell": req.cell, "lat": req.lat, "lon": req.lon}

    @app.get("/api/travel")
    def travel_status():
        s = need()
        with s.lock:
            return TR.status(s.sim)

    @app.post("/api/travel/plan")
    def travel_plan(req: TravelReq):
        s = need()
        if req.mode is not None and req.mode not in TR.MODES:
            raise HTTPException(400, "mode: foot | bicycle | car")
        with s.lock:
            try:
                return TR.plan(s.sim, _travel_spec(req), [req.mode] if req.mode else None)
            except TR.TravelError as e:
                raise HTTPException(e.status, str(e))

    @app.post("/api/travel/go")
    def travel_go(req: TravelReq):
        s = need()
        if req.mode not in TR.MODES:
            raise HTTPException(400, "mode: foot | bicycle | car")
        with s.lock:
            if s.sim.world.cells is None:
                return {"ok": False, "available": False,
                        "reason": "Reisen gibt es nur in der Hex-Welt (Server mit --cells)",
                        "narration": None, "events": [], "state": s.state()}
            try:
                return persist(s, s.travel_go(_travel_spec(req), req.mode))
            except TR.TravelError as e:
                raise HTTPException(e.status, str(e))

    @app.get("/api/objects")
    def objects():
        s = need()
        with s.lock:
            return {"objects": IA.targets(s)}

    def _ia(fn):
        try:
            return fn()
        except IA.InteractError as e:
            raise HTTPException(e.status, str(e))

    @app.post("/api/interact/options")
    def interact_options(req: InteractReq):
        s = need()
        with s.lock:
            return _ia(lambda: IA.options(s, (req.ref.kind, req.ref.id), req.with_item))

    @app.post("/api/interact/ideas")
    def interact_ideas(req: InteractReq):
        s = need()
        with s.lock:
            return _ia(lambda: IA.ideas(s, (req.ref.kind, req.ref.id), req.with_item))

    @app.post("/api/interact/do")
    def interact_do(req: DoReq):
        s = need()
        with s.lock:
            return _ia(lambda: persist(s, s.interact_do(req.option_id)))

    # -- Smartphone-Overlay (#75): Aufbereitung in phone.py, Handlungen = Sim-Kern-Aktionen
    @app.get("/api/phone")
    def phone_state():
        s = need()
        with s.lock:
            return PHONE.view(s)

    @app.post("/api/phone/open")
    def phone_open(req: PhoneOpenReq):
        s = need()
        with s.lock:
            try:
                content = PHONE.content(s, req.app)
            except PHONE.PhoneError as e:
                raise HTTPException(400, str(e))
            ph = PHONE.view(s)
            persist(s)
            return {"ok": ph["available"], "reason": ph["reason"], "minutes": 0.0, "narration": None,
                    "events": [], "phone": ph, "state": s.state(), "content": content}

    @app.post("/api/phone/action")
    def phone_action(req: PhoneActReq):
        s = need()
        with s.lock:
            try:
                return persist(s, PHONE.act(s, req.app, req.action, req.params))
            except PHONE.PhoneError as e:
                raise HTTPException(400, str(e))

    from .overview_api import register
    register(app, holder)
    DRVAPI.register(app, holder, need, persist)           # Fahren (#97)
    BLDAPI.register(app, holder, need, persist)           # Bauen und Graben (#99)
    return app


def _check_client_map(seed):
    """Warnung, wenn die Karte des Clients zu einem anderen Seed gehoert (nur Lesen)."""
    p = Path(__file__).resolve().parents[2] / "client" / "public" / "data" / "start_area.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if d.get("seed") not in (None, seed):
        print(f"WARNUNG: client/public/data/start_area.json hat Seed {d.get('seed')}, "
              f"der Server laeuft mit Seed {seed}.")


def main(argv=None):
    import uvicorn
    ap = argparse.ArgumentParser(description="Haus-Sim als HTTP-API (v2-Prototyp, #71)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--backend", choices=("stub", "claude", "channel"), default="stub")
    ap.add_argument("--narrate", choices=("template", "llm"), default="template")
    ap.add_argument("--log-dir", default=str(SESSIONS))
    ap.add_argument("--rotate-start", type=float, default=0.0,
                    help="Starthaus-Grundstueck um diesen Winkel drehen (Frame, #76); muss zur "
                         "Karte des Clients passen (npm run worldgen -- --rotate-start N)")
    ap.add_argument("--world-file",
                    help="Welt aus exportierter JSON-Datei (python -m proto.worldgen --source osm, "
                         "#81); muss zur Karte des Clients passen (prepare.mjs --source osm)")
    ap.add_argument("--cells", metavar="SAVE.sqlite",
                    help="Hex-Welt (#88): Spielstand (SQLite, z. B. local/saves/welt.sqlite) fuer "
                         "angelegte Zellen; braucht --overview (siehe docs/CLIENT_API.md)")
    ap.add_argument("--overview", help="Uebersichts-DB (python -m proto.worldgen.hexworld "
                                       "build-overview) fuer --cells")
    ap.add_argument("--extracts", help="PBF-Auszuege fuer Detail-Daten (mit --cells)")
    ap.add_argument("--detail-radius-m", type=float, default=700.0,
                    help="Umkreis der Detail-Daten aus --extracts (ausserhalb: Uebersichtsdaten)")
    ap.add_argument("--no-save", action="store_true",
                    help="Partie nicht automatisch speichern/laden (#91); sonst Tabelle game im "
                         "--cells-Spielstand bzw. Datei unter local/saves/")
    ap.add_argument("--start-date", metavar="MM-DD", default=None,
                    help="Spielstart-Datum (Standard 15.05.; #96); beeinflusst Sonne, Jahreszeit, Wetter")
    ap.add_argument("--lat", type=float, default=None,
                    help="Breite des Welt-Ursprungs (Standard: aus --overview, sonst 48.0; #96)")
    ap.add_argument("--lon", type=float, default=None, help="Laenge des Welt-Ursprungs (wie --lat)")
    ap.add_argument("--legacy-only", action="store_true",
                    help="Behaelter nur mit den festen Loot-Tabellen (ohne Objekt-DB, #74)")
    a = ap.parse_args(argv)
    if a.rotate_start:
        from .sim import set_start_rotation
        set_start_rotation(a.rotate_start)
    if a.world_file:
        from .sim import set_world_file
        set_world_file(a.world_file)
    NAT.configure(lat=a.lat, lon=a.lon, start_date=a.start_date)
    if a.cells:
        if not a.overview:
            ap.error("--cells braucht --overview")
        from .sim import set_cell_world
        from proto.worldgen.hexworld import cells as HC
        from proto.worldgen.hexworld.store import OverviewDB
        db = OverviewDB(a.overview)
        o_lat, o_lon = db.meta()["origin"]            # Welt-Ursprung = Standort fuer Sonne/Klima (#96)
        NAT.configure(lat=a.lat if a.lat is not None else o_lat, lon=a.lon if a.lon is not None else o_lon)
        srcs = []
        if a.extracts:
            from proto.worldgen.hexworld import extract as HX
            lat, lon = db.meta()["origin"]
            srcs.append(HC.ExtractSource(HX.list_pbf(a.extracts), lat, lon, a.detail_radius_m,
                                         Path(a.cells).parent / "extract_cache", log=print))
        srcs.append(HC.OverviewSource(db))
        cw = HC.CellWorld(HC.CompositeSource(*srcs), db, HC.CellStore(a.cells), a.seed, log=print)
        cw.start_cell()
        set_cell_world(cw)
    if a.legacy_only:
        from . import items as _IT
        _IT.LEGACY_ONLY = True
    _check_client_map(a.seed)
    saves = None if a.no_save else SAVE.store_for(get_world(a.seed))
    app = create_app(a.seed, a.backend, a.narrate, a.log_dir, saves)
    uvicorn.run(app, host=a.host, port=a.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
