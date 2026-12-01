"""Uebersichtskarte-API (#90): Vektordaten fuer eine Papierkarten-Ansicht im Client.

Liest die Uebersichts-DB (``OverviewDB``, #87) ueber eine eigene, nur lesende Verbindung (kein
Konflikt mit dem Generator) und liefert Strassen, Gebaeude, Flaechen, POIs und Hexfelder eines
Ausschnitts in **globalen Metern** (gleiches System wie das Spiel: x Ost, y Sued, ``cw.frame``).
Nur Typ-Vokabular wird weitergegeben, nie Namen oder andere Tag-Werte. Alles nur lesend: die
Karte schreibt nichts in die Welt."""
from __future__ import annotations

import json
import math
import os
import re
import threading
from collections import Counter, OrderedDict

import h3
from fastapi import HTTPException
from fastapi.responses import Response

from ..worldgen.hexworld import h3util
from ..worldgen.hexworld.store import OverviewDB

# ---------------------------------------------------------------- Stufen
Z_RES = {0: 10, 1: 9, 2: 8, 3: 8}
Z_UNIT = {0: 0.1, 1: 1.0, 2: 4.0, 3: 16.0}
Z_MAXSPAN = {0: 600.0, 1: 2500.0, 2: 10000.0, 3: 60000.0}
Z_TOL = {0: 0.4, 1: 1.5, 2: 6.0, 3: 0.0}            # Gebaeude
Z_ATOL = {0: 0.4, 1: 4.0, 2: 25.0, 3: 120.0}        # Flaechen
Z_BMIN = {0: 0.0, 1: 40.0, 2: 800.0}
Z3_AREA_MIN = 20000.0                               # m2: nur grosse Flaechen bei z3
Z3_MAX_CELLS = 2500
Z_ROAD_MINLEN = {0: 0.0, 1: 0.0, 2: 12.0, 3: 120.0}   # m: kurze Wegstuecke sind auf grober Stufe unsichtbar
Z_AREA_MINGEOM = {0: 0, 1: 0, 2: 0, 3: 400}           # Zeichen im Geometrie-JSON (grobe Groessen-Vorauswahl)
CAPS = {"roads": 6000, "buildings": 4000, "areas": 1500, "pois": 800}
LRU_SIZE = 64
CHUNK = 400

# ---------------------------------------------------------------- Vokabular
ROAD_CLASS = {
    "motorway": "motorway", "motorway_link": "motorway", "trunk": "trunk", "trunk_link": "trunk",
    "primary": "primary", "primary_link": "primary", "secondary": "secondary",
    "secondary_link": "secondary", "tertiary": "tertiary", "tertiary_link": "tertiary",
    "residential": "minor", "unclassified": "minor", "living_street": "minor",
    "service": "service",
    "footway": "path", "path": "path", "steps": "path", "cycleway": "path", "track": "path",
    "pedestrian": "path", "bridleway": "path", "corridor": "path",
}
ROAD_ORDER = ("motorway", "trunk", "primary", "secondary", "tertiary", "minor", "service", "path")
Z_ROADS = {0: ROAD_ORDER, 1: ROAD_ORDER[:6], 2: ROAD_ORDER[:6], 3: ROAD_ORDER[:4]}

_B_GROUPS = {
    "house": ("house", "detached", "semidetached_house", "terrace", "residential", "bungalow",
              "cabin", "villa", "townhouse"),
    "apartments": ("apartments", "dormitory", "flats"),
    "garage": ("garage", "garages", "carport", "parking"),
    "shed": ("shed", "hut", "outbuilding", "kiosk_hut"),
    "retail": ("retail", "commercial", "supermarket", "kiosk", "shop", "office", "hotel"),
    "industrial": ("industrial", "warehouse", "factory", "service", "manufacture", "hangar"),
    "public": ("school", "hospital", "church", "civic", "public", "government", "university",
               "kindergarten", "chapel", "mosque", "fire_station", "train_station", "college",
               "cathedral", "synagogue", "temple", "transportation", "sports_hall"),
    "farm": ("farm", "barn", "stable", "greenhouse", "farm_auxiliary", "silo", "cowshed",
             "sty", "livestock"),
    "roof": ("roof", "canopy"),
}
_B_OF = {v: g for g, vs in _B_GROUPS.items() for v in vs}

_LANDUSE = {"residential": "residential", "industrial": "industrial", "commercial": "industrial",
            "retail": "industrial", "reservoir": "water", "forest": "wood", "farmland": "farmland",
            "orchard": "farmland", "vineyard": "farmland", "meadow": "grass", "grass": "grass",
            "village_green": "grass", "recreation_ground": "grass", "farmyard": "farmland"}
_NATURAL = {"wood": "wood", "scrub": "scrub", "heath": "scrub", "grassland": "grass"}
_LEISURE = {"park": "park", "garden": "park", "playground": "park", "pitch": "pitch",
            "sports_centre": "pitch", "stadium": "pitch", "golf_course": "park"}
_Z2_AREAS = {"water", "river", "stream", "residential", "industrial", "wood", "farmland",
             "grass", "scrub"}
_Z3_AREAS = {"water", "river", "wood", "residential", "industrial", "farmland"}

# POI-Whitelists je Stufe
_Z1_AMENITY = {"pharmacy", "hospital", "clinic", "doctors", "fuel", "school", "police",
               "fire_station", "drinking_water", "water_point", "fountain", "bank",
               "marketplace", "kindergarten"}
_Z2_SHOP = {"supermarket", "mall", "department_store", "hardware", "doityourself"}
_Z2_AMENITY = {"pharmacy", "fuel", "hospital"}
_VOCAB = re.compile(r"^[a-z0-9_]{1,32}$")


def b_group(btype):
    return _B_OF.get(btype or "", "other")


def area_kind(cat, kind):
    """(cat, kind) einer Flaeche -> Kartenart (water, river, stream, wood, ...) oder None."""
    if cat == "water":
        return "water"
    if cat == "waterway":
        if kind in ("river", "canal"):
            return "river"
        if kind in ("stream", "ditch", "drain"):
            return "stream"
        if kind in ("riverbank", "dock", "boatyard"):
            return "water"
        return None
    if cat == "landuse":
        return _LANDUSE.get(kind)
    if cat == "natural":
        return _NATURAL.get(kind)
    if cat == "leisure":
        return _LEISURE.get(kind)
    return None


def poi_type(kind, tags):
    """``"<kind>:<wert>"`` aus Tags (nur Typ-Vokabular, nie Namen); None, wenn kein sauberer Wert."""
    if kind == "water":
        v = tags.get("amenity") or tags.get("man_made") or tags.get("natural") or tags.get("emergency") or "water"
    else:
        v = tags.get(kind)
    if not isinstance(v, str):
        return None
    v = v.strip().lower()
    if not _VOCAB.match(v):
        return None
    return f"{kind}:{v}"


def poi_allowed(z, kind, val):
    if z == 0:
        return True
    if kind == "water" and val == "fire_hydrant":
        return z == 0                       # Hydranten nur im Nahbereich (sonst Symbolflut)
    if z == 1:
        return kind in ("shop", "water") or (kind == "amenity" and val in _Z1_AMENITY)
    if z == 2:
        return kind == "water" or (kind == "shop" and val in _Z2_SHOP) \
            or (kind == "amenity" and val in _Z2_AMENITY)
    return False


# ---------------------------------------------------------------- Geometrie
def simplify(pts, tol):
    """Douglas-Peucker (iterativ) auf [(x, y)], Endpunkte bleiben."""
    n = len(pts)
    if tol <= 0 or n <= 2:
        return pts
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    t2 = tol * tol
    while stack:
        a, b = stack.pop()
        ax, ay = pts[a]
        bx, by = pts[b]
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        best, bi = -1.0, -1
        for i in range(a + 1, b):
            px, py = pts[i]
            if L2 == 0:
                d = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = ((px - ax) * dx + (py - ay) * dy) / L2
                t = 0.0 if t < 0 else 1.0 if t > 1 else t
                d = (px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2
            if d > best:
                best, bi = d, i
        if best > t2:
            keep[bi] = True
            stack.append((a, bi))
            stack.append((bi, b))
    return [p for p, k in zip(pts, keep) if k]


def _flat(pts, u):
    """Punkte -> flache Liste ganzzahliger Einheiten (aufeinanderfolgende Duplikate entfernt)."""
    out, last = [], None
    for x, y in pts:
        q = (int(round(x / u)), int(round(y / u)))
        if q != last:
            out.extend(q)
            last = q
    return out


def _ring_area(pts):
    s = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def _bbox_hit(pts, b):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return not (max(xs) < b[0] or min(xs) > b[2] or max(ys) < b[1] or min(ys) > b[3])


def _chunks(seq, n=CHUNK):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


# ---------------------------------------------------------------- Zellmengen
def bbox_cells(frame, bbox, res, ring=0):
    """H3-Zellen der Stufe ``res``, die die Box (globale Meter) beruehren (Abtastung im Kantenabstand,
    dazu ``ring`` Nachbarschaftsringe)."""
    x0, y0, x1, y1 = bbox
    step = max(10.0, h3util.cell_edge_m(res))
    nx = max(1, int(math.ceil((x1 - x0) / step)))
    ny = max(1, int(math.ceil((y1 - y0) / step)))
    out = set()
    for i in range(nx + 1):
        x = x0 + (x1 - x0) * i / nx
        for j in range(ny + 1):
            y = y0 + (y1 - y0) * j / ny
            la, lo = frame.to_ll(x, y)
            out.add(h3.latlng_to_cell(la, lo, res))
    if ring:
        grown = set(out)
        for c in out:
            grown.update(h3.grid_disk(c, ring))
        out = grown
    return out


# ---------------------------------------------------------------- Abfrage
class Overview:
    """Lesende Abfragen gegen die Uebersichts-DB einer ``CellWorld``."""

    def __init__(self, cw):
        self.cw = cw
        self.frame = cw.frame
        self.lock = threading.RLock()
        path = getattr(cw.db, "path", ":memory:")
        if path and path != ":memory:" and os.path.exists(path):
            self.db = OverviewDB(path)
            self.db.con.execute("PRAGMA query_only=1")
            self.own = True
        else:                                    # Notbehelf: gemeinsame Verbindung samt Sperre
            self.db = cw.db
            self.lock = getattr(cw, "_db_lock", self.lock)
            self.own = False
        self.kx = math.radians(1.0) * 6371000.0 * math.cos(math.radians(self.frame.lat0))
        self.ky = math.radians(1.0) * 6371000.0

    def close(self):
        if self.own:
            self.db.close()

    def m(self, lat, lon):
        return (lon - self.frame.lon0) * self.kx, -(lat - self.frame.lat0) * self.ky

    def _pts(self, geom_json):
        return [self.m(a, b) for a, b in json.loads(geom_json)]

    # -- Ausschnitt
    def query(self, bbox, z):
        res, u = Z_RES[z], Z_UNIT[z]
        cells = bbox_cells(self.frame, bbox, res, 1)
        out = {"z": z, "u": u, "res": res, "bbox": [int(round(v)) for v in bbox]}
        with self.lock:
            out["roads"] = self._roads(cells, bbox, z, res, u)
            out["buildings"] = self._buildings(cells, bbox, z, res, u)
            out["areas"] = self._areas(bbox, z, u)
            out["pois"] = self._pois(cells, bbox, z, res)
        out["cells"] = self._hexes(bbox, z, res, u)
        return out

    def _roads(self, cells, bbox, z, res, u):
        classes = Z_ROADS[z]
        hws = [h for h, c in ROAD_CLASS.items() if c in classes]
        col = {10: "cell", 9: "c9", 8: "c8"}[res]
        qm = ",".join("?" * len(hws))
        seen, found = set(), []
        minlen = Z_ROAD_MINLEN[z]

        def take(rows):
            for rid, hw, ln, geom in rows:
                if rid not in seen:
                    seen.add(rid)
                    found.append((ROAD_ORDER.index(ROAD_CLASS[hw]), -(ln or 0.0), geom))

        con = self.db.con
        if z == 3:
            # road_cells hat je Weg viele Zeilen und roads keinen Zellindex: auf der groessten Stufe
            # genuegt ein Durchlauf ueber die wenigen Hauptstrassen (Klasse + Mindestlaenge)
            take(con.execute(f"SELECT rid, hw, length_m, geom FROM roads WHERE hw IN ({qm}) "
                             f"AND length_m>=?", hws + [minlen]))
        else:
            for ch in _chunks(cells):
                take(con.execute(
                    f"SELECT r.rid, r.hw, r.length_m, r.geom FROM roads r WHERE r.hw IN ({qm}) AND "
                    f"r.length_m>=? AND r.rid IN (SELECT rid FROM road_cells WHERE {col} IN "
                    f"({','.join('?' * len(ch))}))", hws + [minlen] + ch))
        found.sort(key=lambda r: (r[0], r[1]))
        out = {}
        tol = max(0.0, u * 0.5) if z else 0.0
        n = 0
        for ci, _ln, geom in found:
            if n >= CAPS["roads"]:
                break
            pts = self._pts(geom)
            if not _bbox_hit(pts, bbox):
                continue
            flat = _flat(simplify(pts, tol), u)
            if len(flat) < 4:
                continue
            out.setdefault(ROAD_ORDER[ci], []).append(flat)
            n += 1
        return out

    def _buildings(self, cells, bbox, z, res, u):
        if z == 3:
            return []
        col = {10: "cell", 9: "c9", 8: "c8"}[res]
        amin = Z_BMIN[z]
        rows, seen = [], set()
        for ch in _chunks(cells):
            q = (f"SELECT bid, area_m2, btype, geom FROM buildings WHERE {col} IN "
                 f"({','.join('?' * len(ch))}) AND area_m2>=?")
            for r in self.db.con.execute(q, ch + [amin]):
                if r[0] not in seen:
                    seen.add(r[0])
                    rows.append(r)
        rows.sort(key=lambda r: -(r[1] or 0.0))
        out = []
        for bid, area, btype, geom in rows:
            if len(out) >= CAPS["buildings"]:
                break
            pts = self._pts(geom)
            if pts and pts[0] == pts[-1]:
                pts = pts[:-1]
            if len(pts) < 3 or not _bbox_hit(pts, bbox):
                continue
            ring = simplify(pts + [pts[0]], Z_TOL[z])[:-1]
            flat = _flat(ring, u)
            if len(flat) < 6:
                continue
            out.append({"id": bid, "t": b_group(btype), "a": int(round(area or 0)), "p": flat})
        return out

    def _areas(self, bbox, z, u):
        c8 = bbox_cells(self.frame, bbox, 8, 1)         # Flaechen sind nur ueber ihren Schwerpunkt indiziert
        tol = Z_ATOL[z]
        found, seen = [], set()
        for ch in _chunks(c8):
            q = (f"SELECT aid, cat, kind, closed, geom FROM areas WHERE c8 IN "
                 f"({','.join('?' * len(ch))}) AND length(geom)>={Z_AREA_MINGEOM[z]}")
            for r in self.db.con.execute(q, ch):
                if r[0] in seen:
                    continue
                seen.add(r[0])
                k = area_kind(r[1], r[2])
                if k is None:
                    continue
                if z == 1 and k == "stream" and r[2] in ("ditch", "drain"):
                    continue
                if z == 2 and (k not in _Z2_AREAS or (k == "stream" and r[2] != "stream")):
                    continue
                if z == 3 and k not in _Z3_AREAS:
                    continue
                found.append((k, bool(r[3]), r[4]))
        items = []
        for k, closed, geom in found:
            pts = self._pts(geom)
            if closed and pts[0] == pts[-1]:
                pts = pts[:-1]
            if (closed and len(pts) < 3) or len(pts) < 2 or not _bbox_hit(pts, bbox):
                continue
            if closed:
                size = _ring_area(pts)
                if z == 3 and k != "water" and size < Z3_AREA_MIN:
                    continue
                if z == 3 and k == "water" and size < 2000.0:
                    continue
                pts = simplify(pts + [pts[0]], tol)[:-1]
                if len(pts) < 3:
                    continue
            else:
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                size = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
                pts = simplify(pts, tol)
            flat = _flat(pts, u)
            if len(flat) >= 4:
                items.append((size, k, flat))
        items.sort(key=lambda t: -t[0])
        out = {}
        for _s, k, flat in items[:CAPS["areas"]]:
            out.setdefault(k, []).append(flat)
        return out

    def _pois(self, cells, bbox, z, res):
        if z == 3:
            return []
        col = {10: "cell", 9: "c9", 8: "c8"}[res]
        out, seen = [], set()
        for ch in _chunks(cells):
            q = (f"SELECT pid, kind, lat, lon, tags, bid FROM pois WHERE {col} IN "
                 f"({','.join('?' * len(ch))})")
            for pid, kind, la, lo, tags, bid in self.db.con.execute(q, ch):
                if pid in seen:
                    continue
                seen.add(pid)
                x, y = self.m(la, lo)
                if not (bbox[0] <= x <= bbox[2] and bbox[1] <= y <= bbox[3]):
                    continue
                t = poi_type(kind, json.loads(tags))
                if t is None or not poi_allowed(z, kind, t.split(":", 1)[1]):
                    continue
                poi = {"id": pid, "t": t, "x": round(x, 1), "y": round(y, 1)}
                if bid:
                    poi["b"] = bid          # Gebaeude, dem der POI zugeordnet ist (#86): Ort zum Anlegen
                out.append(poi)
        prio = {"shop": 0, "water": 1, "amenity": 2}
        out.sort(key=lambda p: (prio.get(p["t"].split(":", 1)[0], 3), p["id"]))
        return out[:CAPS["pois"]]

    def _hexes(self, bbox, z, res, u):
        cells = bbox_cells(self.frame, bbox, res, 0)
        if z == 3 and len(cells) > Z3_MAX_CELLS:
            return []
        out = []
        for c in sorted(cells):
            poly = self.frame.hex_m(c)
            if not _bbox_hit(poly, bbox):
                continue
            out.append({"id": c, "p": _flat(poly, u)})
        return out

    # -- Einzelabfragen
    def player_origin(self):
        """Bezugspunkt fuer Entfernungen: Figur, sonst Mitte der Startzelle, sonst (0, 0)."""
        p = self.player_xy()
        if p:
            return p
        sc = self.cw.store.meta("start_cell")
        return self.frame.center_m(sc) if sc else (0.0, 0.0)

    def player_xy(self):
        return getattr(self, "_player_fn", lambda: None)()

    def cell_info(self, cell, origin):
        res = h3.get_resolution(cell)
        col = {10: "cell", 9: "c9", 8: "c8"}[res]
        cx, cy = self.frame.center_m(cell)
        with self.lock:
            con = self.db.con
            summ = self.db.cell_summary(cell)
            kinds = con.execute(f"SELECT cat, kind FROM areas WHERE {col}=?", (cell,)).fetchall()
            btypes = con.execute(
                f"SELECT btype, COUNT(*) FROM buildings WHERE {col}=? GROUP BY btype", (cell,)).fetchall()
        groups = Counter()
        for bt, n in btypes:
            groups[b_group(bt)] += n
        akinds = Counter(k for k in (area_kind(c, kd) for c, kd in kinds) if k)
        if akinds.get("water") or akinds.get("river"):
            typ = "water"
        elif groups:
            typ = sorted(groups.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        elif akinds:
            typ = sorted(akinds.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        elif summ["roads"]:
            typ = "road"
        else:
            typ = "open"
        out = {"id": cell, "res": res, "center": [round(cx, 1), round(cy, 1)], "type": typ,
               "counts": {"buildings": summ["buildings_touching"], "roads": summ["roads"],
                          "pois": summ["pois"]},
               "dist_m": round(math.hypot(cx - origin[0], cy - origin[1]), 1)}
        store = self.cw.store
        if res == 10:
            out["materialized"] = store.has(cell)
        else:
            n = sum(1 for c in store.cells() if h3.cell_to_parent(c, res) == cell)
            out["materialized_count"] = n
            out["children"] = n
            out["children_total"] = 7 ** (10 - res)
        return out

    def building_info(self, bid, origin):
        with self.lock:
            row = self.db.building(bid)
            if row is None:
                return None
            cells = self.db.building_cells(bid)
            prow = [dict(r, tags=json.loads(r["tags"])) for r in self.db.con.execute(
                "SELECT * FROM pois WHERE bid=? ORDER BY pid", (bid,))]
        group = b_group(row["btype"])
        try:
            typ = self.cw.place_type(row, prow)
        except Exception:  # noqa: BLE001 (Klassifikator unerwartet: Gruppe genuegt)
            typ = group
        x, y = self.m(row["lat"], row["lon"])
        pt = [t for t in (poi_type(p["kind"], p["tags"]) for p in prow) if t]
        store = self.cw.store
        return {"id": bid, "type": typ, "group": group, "area_m2": int(round(row["area_m2"] or 0)),
                "center": [round(x, 1), round(y, 1)], "cell": row["cell"], "cells": cells,
                "materialized": bool(cells) and all(store.has(c) for c in cells),
                "dist_m": round(math.hypot(x - origin[0], y - origin[1]), 1), "poi_types": pt}


# ---------------------------------------------------------------- Registrierung
def register(app, holder):
    state = {"key": None, "ov": None}
    glock = threading.Lock()
    lru = OrderedDict()
    llock = threading.Lock()

    def world():
        from .sim import get_cell_world
        cw = get_cell_world()
        if cw is None:
            raise HTTPException(404, "keine Hex-Welt (Server ohne --cells)")
        return cw

    def overview(cw):
        key = (id(cw), getattr(cw.db, "path", None))
        with glock:
            if state["key"] != key:
                if state["ov"] is not None:
                    state["ov"].close()
                    lru.clear()
                ov = Overview(cw)
                ov._player_fn = lambda: player_xy(cw)
                state["key"], state["ov"] = key, ov
            return state["ov"]

    def player_xy(cw):
        s = holder.get("session")
        if s is None or not getattr(s, "cell", None):
            return None
        try:
            w = s.sim.world
            tile = s.tile
            if s.frame is not None:
                gr = w.cell_grids.get(s.cell)
                tile = gr.world_anchor(s.frame, tile) if gr else None
            if tile is None:
                return None
            ot = cw.export(s.cell)["cell"]["origin_tile"]
            return cw.frame.tile_to_m(ot, (float(tile[0]), float(tile[1])))
        except Exception:  # noqa: BLE001 (Anzeige darf nie den Spielstand stoeren)
            return None

    def reply(data, cache=True):
        body = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
        return Response(body, media_type="application/json",
                        headers={"Cache-Control": "max-age=60"} if cache else {})

    @app.get("/api/overview/state")
    def ov_state():
        cw = world()
        cells = cw.materialized()
        p = player_xy(cw)
        s = holder.get("session")
        return reply({
            "player": {"x": round(p[0], 1), "y": round(p[1], 1), "cell": s.cell} if p else None,
            "start_cell": cw.store.meta("start_cell"),
            "cells": cells,
            "c9": sorted({h3.cell_to_parent(c, 9) for c in cells}),
            "c8": sorted({h3.cell_to_parent(c, 8) for c in cells}),
            "pending": cw.pending()}, cache=False)

    @app.get("/api/overview")
    def ov_bbox(x0: float, y0: float, x1: float, y1: float, z: int = 1):
        cw = world()
        if z not in Z_RES:
            raise HTTPException(400, "z muss 0..3 sein")
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))
        if max(x1 - x0, y1 - y0) > Z_MAXSPAN[z] or not all(
                math.isfinite(v) for v in (x0, y0, x1, y1)):
            raise HTTPException(400, f"Ausschnitt zu gross fuer z={z} (max {int(Z_MAXSPAN[z])} m)")
        key = (z, round(x0), round(y0), round(x1), round(y1))
        ov = overview(cw)
        with llock:
            hit = lru.get(key)
            if hit is not None:
                lru.move_to_end(key)
        if hit is None:
            data = ov.query((x0, y0, x1, y1), z)
            hit = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
            with llock:
                lru[key] = hit
                while len(lru) > LRU_SIZE:
                    lru.popitem(last=False)
        return Response(hit, media_type="application/json", headers={"Cache-Control": "max-age=60"})

    @app.get("/api/overview/cell/{cell}")
    def ov_cell(cell: str):
        cw = world()
        try:
            ok = h3.is_valid_cell(cell)
            res = h3.get_resolution(cell) if ok else -1
        except Exception:  # noqa: BLE001
            ok, res = False, -1
        if not ok or res not in (8, 9, 10):
            raise HTTPException(400, "Zelle ungueltig oder Stufe nicht unterstuetzt (8, 9, 10)")
        ov = overview(cw)
        return reply(ov.cell_info(cell, ov.player_origin()), cache=False)

    @app.get("/api/overview/building/{bid}")
    def ov_building(bid: str):
        cw = world()
        ov = overview(cw)
        info = ov.building_info(bid, ov.player_origin())
        if info is None:
            raise HTTPException(404, "unbekanntes Gebaeude")
        return reply(info, cache=False)
