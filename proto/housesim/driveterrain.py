"""Gelaendemodell und Routenrechnung fuer Fahrten abseits der Strasse (#97).

Reiner Rechenkern ohne Sim-Zustand: ein grobes Raster (``cell_m`` Meter je Zelle) mit einer
Bodenklasse je Zelle, ein Fahrzeugprofil (``Profile``) und ein A*, das je Fahrzeugtyp und Wetter
Zeit, Verbrauch und Festfahr-Risiko je Wegstueck liefert. Deterministisch, ohne Zufall; der
Zufall (Steckenbleiben) wird erst im Sim-Kern (``drive.py``) aus dem Seed gezogen.

Klassen (``cls``): Strasse, Feldweg, Pfad, Wiese, Acker, Gebuesch, Wald, Wasser, eingezaeunte
Flaechen (Gaerten/Grundstuecke), befestigter Hof, Gebaeude, Bach, Wrack, Mauer. Jedes Profil
gibt je Klasse einen Tempofaktor 0..1 (0 = blockiert): Pkw kaum abseits fester Wege, Traktor
ueber Wiese/Acker/Gebuesch und durch Zaeune, Bagger/Radlader langsam aber geländegaengig.

Gelaende aus der Uebersichts-DB (``build_from_world``): Flaechen (Landnutzung), Gewaesser,
Gebaeude, Strassengraph; fuer angelegte Zellen verfeinert aus dem Zell-Export (Mauern, Zaeune,
Hecken, Baeume, Bodenart), damit Grundstuecke dort wirklich zu sind."""
from __future__ import annotations

import base64
import heapq
import math
import zlib

ROAD, TRACK, PATH, GRASS, FARM, SCRUB, WOOD, WATER, FENCED, LOT, BUILDING, STREAM, WRECK, WALL = \
    range(1, 15)
NAMES = {ROAD: "Strasse", TRACK: "Feldweg", PATH: "Pfad", GRASS: "Wiese", FARM: "Acker",
         SCRUB: "Gebuesch", WOOD: "Wald", WATER: "Wasser", FENCED: "Grundstueck", LOT: "Hof",
         BUILDING: "Gebaeude", STREAM: "Bach", WRECK: "Wrack", WALL: "Mauer"}
N_CLS = 15

# Verbrauchsfaktor je Klasse (gegenueber Strasse) und Festfahr-Gefahr je km fuer ein Fahrzeug
# ohne Grip (``grip`` 0); das Profil skaliert mit (1 - grip).
CONS = {ROAD: 1.0, TRACK: 1.3, PATH: 1.4, GRASS: 1.5, FARM: 1.8, SCRUB: 2.2, WOOD: 3.0,
        WATER: 3.0, FENCED: 2.2, LOT: 1.1, BUILDING: 3.0, STREAM: 2.5, WRECK: 3.0, WALL: 3.0}
HAZARD = {ROAD: 0.0, TRACK: 0.03, PATH: 0.05, GRASS: 0.10, FARM: 0.30, SCRUB: 0.45, WOOD: 0.8,
          WATER: 0.8, FENCED: 0.5, LOT: 0.0, BUILDING: 0.0, STREAM: 0.6, WRECK: 0.0, WALL: 0.6}
SOFT = (TRACK, PATH, GRASS, FARM, SCRUB, STREAM, FENCED)   # Klassen, die Naesse/Schnee verschlechtert

MAX_AIR_M = 12000.0
MAX_CELLS = 520
MIN_CELL_M = 6.0
MAX_CELL_M = 30.0
SNAP_R = 14                      # Zellen: Start/Ziel auf die naechste befahrbare Zelle ruecken


def _f(**kw):
    t = [0.0] * N_CLS
    for k, v in kw.items():
        t[globals()[k.upper()]] = v
    return t


class Profile:
    """Fahrverhalten eines Fahrzeugtyps. ``fact``: Tempofaktor je Klasse; ``off_kmh``: Tempo bei
    Faktor 1 abseits fester Wege; ``road_cap_kmh``: Hoechsttempo auf Strassen; ``grip`` 0..1
    (Traktion, mindert Festfahr-Risiko und Wetterbremse)."""

    def __init__(self, fact, off_kmh, road_cap_kmh, grip, road_factor=0.8):
        self.fact, self.off_kmh, self.road_cap_kmh = fact, off_kmh, road_cap_kmh
        self.grip, self.road_factor = grip, road_factor


PROFILES = {
    "car": Profile(_f(road=1, track=.5, path=.15, grass=.4, farm=.25, lot=.8), 45.0, 200.0, .2),
    "car_electric": Profile(_f(road=1, track=.45, path=.1, grass=.35, farm=.22, lot=.8), 45.0, 200.0,
                            .2),
    "van": Profile(_f(road=1, track=.45, path=.1, grass=.35, farm=.2, lot=.8), 40.0, 130.0, .2),
    "truck": Profile(_f(road=1, track=.35, grass=.25, farm=.15, lot=.6), 35.0, 80.0, .15),
    "motorcycle": Profile(_f(road=1, track=.7, path=.6, grass=.55, farm=.35, scrub=.15, lot=.9),
                          50.0, 130.0, .1, 0.9),
    "tractor": Profile(_f(road=.55, track=1, path=.3, grass=1, farm=1, scrub=.45, fenced=.5, lot=.8,
                          stream=.6), 25.0, 30.0, .85, 1.0),
    "excavator": Profile(_f(road=.4, track=.8, grass=.8, farm=.7, scrub=.5, fenced=.5, lot=.8,
                            stream=.4, wall=.25), 10.0, 15.0, .6, 1.0),
    "wheel_loader": Profile(_f(road=.6, track=.8, grass=.8, farm=.7, scrub=.45, fenced=.5, lot=.8,
                               stream=.4), 22.0, 35.0, .7, 1.0),
}


def passable(profile_name, cls):
    return PROFILES[profile_name].fact[cls] > 0.0


def weather_factor(prof, cls, wet, snow_cm):
    """Tempo-/Griffwirkung des Wetters (0.25..1): Naesse und Schnee bremsen weiche Klassen und
    wirken auf Fahrzeuge mit wenig Grip staerker; auf der Strasse nur Schnee."""
    if cls == ROAD:
        return max(0.25, 1.0 - (1.0 - prof.grip) * 0.3 * min(1.0, snow_cm / 10.0))
    if cls in SOFT:
        return max(0.25, 1.0 - (1.0 - prof.grip) * (0.35 * wet + 0.5 * min(1.0, snow_cm / 15.0)))
    return 1.0


def hazard_per_km(prof, cls, wet, snow_cm):
    """Festfahr-Gefahr je km auf einer Klasse (Rate fuer ``1 - exp(-Summe)``)."""
    base = HAZARD[cls]
    if cls == ROAD:
        base = 0.08 * min(1.0, snow_cm / 15.0)
    elif cls == LOT:
        base = 0.0
    return base * (1.0 - prof.grip) * (1.0 + 2.5 * wet) * (1.0 + 2.0 * min(1.0, snow_cm / 10.0))


# ------------------------------------------------------------------ Raster
class Terrain:
    """Raster ueber ``[x0, x0 + nx * cell_m) x [y0, ...)`` in globalen Metern (x Ost, y Sued)."""

    def __init__(self, x0, y0, nx, ny, cell_m, default=GRASS):
        self.x0, self.y0, self.nx, self.ny, self.cell_m = x0, y0, nx, ny, float(cell_m)
        self.cls = bytearray([default]) * (nx * ny)
        self.kmh = {}                    # Index -> Strassentempo (km/h) fuer ROAD-Zellen

    # -- Zugriff
    def cell(self, x, y):
        ix, iy = int((x - self.x0) // self.cell_m), int((y - self.y0) // self.cell_m)
        return (ix, iy) if 0 <= ix < self.nx and 0 <= iy < self.ny else None

    def center(self, ix, iy):
        return self.x0 + (ix + 0.5) * self.cell_m, self.y0 + (iy + 0.5) * self.cell_m

    def at(self, x, y):
        c = self.cell(x, y)
        return self.cls[c[1] * self.nx + c[0]] if c else None

    def set(self, ix, iy, cls, kmh=None):
        if 0 <= ix < self.nx and 0 <= iy < self.ny:
            i = iy * self.nx + ix
            self.cls[i] = cls
            if kmh is not None:
                self.kmh[i] = kmh
            elif i in self.kmh:
                del self.kmh[i]

    # -- Malen
    def paint_rect(self, x0, y0, x1, y1, cls):
        ix0 = max(0, int((x0 - self.x0) // self.cell_m))
        iy0 = max(0, int((y0 - self.y0) // self.cell_m))
        ix1 = min(self.nx - 1, int((x1 - self.x0) // self.cell_m))
        iy1 = min(self.ny - 1, int((y1 - self.y0) // self.cell_m))
        for iy in range(iy0, iy1 + 1):
            for ix in range(ix0, ix1 + 1):
                self.set(ix, iy, cls)

    def paint_poly(self, pts, cls, only_over=None):
        """Polygon (Meter) fuellen (Mittelpunkt der Zelle im Polygon). ``only_over``: nur Zellen
        dieser Klassen ueberschreiben."""
        if len(pts) < 3:
            return
        ys = [p[1] for p in pts]
        iy0 = max(0, int((min(ys) - self.y0) // self.cell_m))
        iy1 = min(self.ny - 1, int((max(ys) - self.y0) // self.cell_m))
        n = len(pts)
        for iy in range(iy0, iy1 + 1):
            y = self.y0 + (iy + 0.5) * self.cell_m
            xs = []
            for k in range(n):
                (xa, ya), (xb, yb) = pts[k], pts[(k + 1) % n]
                if (ya <= y < yb) or (yb <= y < ya):
                    xs.append(xa + (y - ya) * (xb - xa) / (yb - ya))
            xs.sort()
            for a, b in zip(xs[0::2], xs[1::2]):
                ia = max(0, int(math.ceil((a - self.x0) / self.cell_m - 0.5)))
                ib = min(self.nx - 1, int(math.floor((b - self.x0) / self.cell_m - 0.5)))
                row = iy * self.nx
                for ix in range(ia, ib + 1):
                    if only_over is None or self.cls[row + ix] in only_over:
                        self.cls[row + ix] = cls
                        self.kmh.pop(row + ix, None)

    def paint_line(self, pts, cls, kmh=None, width_m=None, only_over=None):
        """Polylinie (Meter) als Kette von Zellen; ``width_m`` > Zellbreite malt Nachbarn mit."""
        r = 0 if not width_m else int(max(0, round(width_m / self.cell_m / 2.0)))
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            L = math.hypot(x2 - x1, y2 - y1)
            n = max(1, int(L / (self.cell_m * 0.5)))
            for k in range(n + 1):
                t = k / n
                c = self.cell(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)
                if c is None:
                    continue
                for dy in range(-r, r + 1):
                    for dx in range(-r, r + 1):
                        ix, iy = c[0] + dx, c[1] + dy
                        if 0 <= ix < self.nx and 0 <= iy < self.ny and (
                                only_over is None or self.cls[iy * self.nx + ix] in only_over):
                            self.set(ix, iy, cls, kmh)

    def paint_disc(self, x, y, rad_m, cls, only_over=None):
        r = int(math.ceil(rad_m / self.cell_m))
        c = self.cell(x, y)
        if c is None:
            return
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                ix, iy = c[0] + dx, c[1] + dy
                if 0 <= ix < self.nx and 0 <= iy < self.ny and (
                        only_over is None or self.cls[iy * self.nx + ix] in only_over):
                    self.set(ix, iy, cls)

    def counts(self):
        out = {}
        for v in self.cls:
            out[v] = out.get(v, 0) + 1
        return out


# ------------------------------------------------------------------ Route
def _speed_m_min(terr, prof, i, cls, mode, wet, snow_cm, load):
    """Tempo (m/min) auf Zelle ``i`` der Klasse ``cls``; 0 = blockiert."""
    if cls == ROAD:
        if mode == "mixed":
            kmh = min(terr.kmh.get(i, 40.0) * prof.road_factor, prof.road_cap_kmh)
            return kmh * 1000.0 / 60.0 * weather_factor(prof, ROAD, wet, snow_cm)
        f = prof.fact[TRACK]                  # Gelaendemodus: Strasse zaehlt nur als fester Weg
        if f <= 0.0:
            f = prof.fact[GRASS]
        cls = TRACK
    else:
        f = prof.fact[cls]
    if f <= 0.0:
        return 0.0
    return (prof.off_kmh * f * weather_factor(prof, cls, wet, snow_cm) * (1.0 - 0.15 * load)
            * 1000.0 / 60.0)


def _snap(terr, prof, c, mode, wet, snow_cm, load):
    """Naechste befahrbare Zelle um ``c`` (Ringsuche) oder None."""
    for r in range(0, SNAP_R + 1):
        best = None
        for iy in range(c[1] - r, c[1] + r + 1):
            for ix in range(c[0] - r, c[0] + r + 1):
                if max(abs(ix - c[0]), abs(iy - c[1])) != r:
                    continue
                if not (0 <= ix < terr.nx and 0 <= iy < terr.ny):
                    continue
                i = iy * terr.nx + ix
                if _speed_m_min(terr, prof, i, terr.cls[i], mode, wet, snow_cm, load) > 0:
                    d = (ix - c[0]) ** 2 + (iy - c[1]) ** 2
                    if best is None or (d, iy, ix) < best:
                        best = (d, iy, ix)
        if best:
            return best[2], best[1]
    return None


def route(terr, prof_name, start, goal, mode="mixed", wet=0.0, snow_cm=0.0, load=0.0):
    """Schnellste Route ``start`` -> ``goal`` (Meter) ueber das Raster. ``mode``: ``offroad``
    (Strassen nur als fester Weg) oder ``mixed`` (Strassen mit Strassentempo). Rueckgabe None (kein
    Weg) oder dict mit ``points`` [(x, y)], ``segs`` [(dist_m, cls, minutes)], ``dist_m``,
    ``minutes``, ``cons`` (Verbrauch in Einheiten der Strasse je km, gewichtet), ``hazard``
    (Summe) und ``reason``-freien Daten; ``snapped`` meldet verschobene Enden."""
    prof = PROFILES[prof_name]
    cs, cg = terr.cell(*start), terr.cell(*goal)
    if cs is None or cg is None:
        return {"error": "Start oder Ziel liegt ausserhalb des Gelaendemodells"}
    s = _snap(terr, prof, cs, mode, wet, snow_cm, load)
    g = _snap(terr, prof, cg, mode, wet, snow_cm, load)
    if s is None:
        return {"error": "Das Fahrzeug steht im Gelaende, das es nicht befahren kann"}
    if g is None:
        return {"error": "Das Ziel ist fuer dieses Fahrzeug nicht erreichbar"}
    nx = terr.nx
    spd = {}

    def v(i):
        r = spd.get(i)
        if r is None:
            r = spd[i] = _speed_m_min(terr, prof, i, terr.cls[i], mode, wet, snow_cm, load)
        return r
    vmax = max(prof.off_kmh, min(prof.road_cap_kmh, 130.0) * prof.road_factor if mode == "mixed"
               else 0.0) * 1000.0 / 60.0
    gx, gy = g
    cm = terr.cell_m
    si, gi = s[1] * nx + s[0], gy * nx + gx
    best, prev = {si: 0.0}, {}
    pq = [(0.0, 0.0, si)]
    DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))
    found = False
    while pq:
        _f, gc, i = heapq.heappop(pq)
        if i == gi:
            found = True
            break
        if gc > best.get(i, 1e18):
            continue
        ix, iy = i % nx, i // nx
        va = v(i)
        for dx, dy in DIRS:
            jx, jy = ix + dx, iy + dy
            if not (0 <= jx < nx and 0 <= jy < terr.ny):
                continue
            j = jy * nx + jx
            vb = v(j)
            if vb <= 0.0:
                continue
            if dx and dy and (v(iy * nx + jx) <= 0.0 or v(jy * nx + ix) <= 0.0):
                continue                    # keine Diagonale durch Eckpunkte blockierter Zellen
            d = cm * (1.4142135 if dx and dy else 1.0)
            ng = gc + d / 2.0 * (1.0 / va + 1.0 / vb)
            if ng < best.get(j, 1e18):
                best[j] = ng
                prev[j] = i
                h = math.hypot(jx - gx, jy - gy) * cm / vmax
                heapq.heappush(pq, (ng + h, ng, j))
    if not found:
        return {"error": "Kein Weg: Wald, Wasser, Mauern oder Gebaeude versperren das Gelaende"}
    idx = [gi]
    while idx[-1] != si:
        idx.append(prev[idx[-1]])
    idx.reverse()
    pts = [start] + [terr.center(i % nx, i // nx) for i in idx[1:-1]] + [goal] if len(idx) > 1 \
        else [start, goal]
    segs, total_d, total_m, cons_w, haz = [], 0.0, 0.0, 0.0, 0.0
    # Zugang Start -> erste Zelle und letzte Zelle -> Ziel laufen mit dem Tempo der Nachbarzelle
    for k in range(len(idx) - 1):
        i, j = idx[k], idx[k + 1]
        d = math.hypot(pts[k + 1][0] - pts[k][0], pts[k + 1][1] - pts[k][1])
        vs = 2.0 / (1.0 / v(i) + 1.0 / v(j))
        minutes = d / vs
        cls = terr.cls[j]
        segs.append((d, cls, minutes))
        total_d += d
        total_m += minutes
        cons_w += CONS[cls] * d
        haz += hazard_per_km(prof, cls, wet, snow_cm) * d / 1000.0
    pts = _thin(pts)
    return {"points": pts, "segs": segs, "dist_m": total_d, "minutes": total_m,
            "cons": cons_w / total_d if total_d else 1.0, "hazard": haz,
            "snapped": (s != cs, g != cg)}


def _thin(pts):
    """Kollineare Zwischenpunkte entfernen (Polylinie bleibt in Zellen-Treppen sonst sehr lang)."""
    if len(pts) <= 2:
        return pts
    out = [pts[0]]
    for a, b, c in zip(pts, pts[1:], pts[2:]):
        cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
        if abs(cross) > 1e-6:
            out.append(b)
    out.append(pts[-1])
    return out


def cum_hazard(res, prof_name, wet, snow_cm):
    """Liste (Strecke_m_kumuliert, Gefahr_kumuliert) je Segmentende, fuer das Festfahr-Ziehen."""
    prof = PROFILES[prof_name]
    d_acc, h_acc, out = 0.0, 0.0, []
    for d, cls, _m in res["segs"]:
        d_acc += d
        h_acc += hazard_per_km(prof, cls, wet, snow_cm) * d / 1000.0
        out.append((d_acc, h_acc))
    return out


# ------------------------------------------------------------------ Gelaende aus der Welt
_AREA_CLS = {"wood": WOOD, "farmland": FARM, "grass": GRASS, "park": GRASS, "pitch": GRASS,
             "scrub": SCRUB, "water": WATER, "residential": FENCED, "industrial": LOT}
_PAINT_ORDER = ("grass", "park", "pitch", "farmland", "residential", "industrial", "scrub", "wood",
                "water")
_FOOT_HW = {"footway", "path", "cycleway", "steps", "pedestrian", "bridleway", "corridor"}


def grid_for(bbox, air_m=None):
    """(x0, y0, nx, ny, cell_m) fuer eine Box (Meter); Zellgroesse waechst mit der Ausdehnung."""
    x0, y0, x1, y1 = bbox
    span = max(x1 - x0, y1 - y0)
    cm = min(MAX_CELL_M, max(MIN_CELL_M, span / MAX_CELLS))
    return x0, y0, int(math.ceil((x1 - x0) / cm)), int(math.ceil((y1 - y0) / cm)), cm


def build_from_world(cw, net, bbox):
    """Raster der Box (globale Meter) aus Uebersichts-DB, Strassengraph und angelegten Zellen.
    ``net``: ``travel.Net``."""
    import json
    from . import overview_api as OV
    x0, y0, nx, ny, cm = grid_for(bbox)
    t = Terrain(x0, y0, nx, ny, cm, GRASS)
    fr = cw.frame
    c8 = sorted(OV.bbox_cells(fr, bbox, 8, 1))
    areas, blds = [], []
    lock = getattr(cw, "_db_lock", None)
    if lock is not None:
        lock.acquire()
    try:
        for k in range(0, len(c8), 400):
            ch = c8[k:k + 400]
            q = ",".join("?" * len(ch))
            areas += cw.db.con.execute(
                f"SELECT cat, kind, closed, geom FROM areas WHERE c8 IN ({q})", ch).fetchall()
            blds += cw.db.con.execute(
                f"SELECT geom FROM buildings WHERE c8 IN ({q})", ch).fetchall()
    finally:
        if lock is not None:
            lock.release()

    def pts_of(geom):
        return [fr.to_m(a, b) for a, b in json.loads(geom)]
    by = {}
    for cat, kind, closed, geom in areas:
        k = OV.area_kind(cat, kind)
        if k is None:
            continue
        by.setdefault(k, []).append((bool(closed), geom))
    for k in _PAINT_ORDER:
        for closed, geom in by.get(k, ()):
            if closed:
                t.paint_poly(pts_of(geom), _AREA_CLS[k])
    for k, cls, wid in (("river", WATER, 8.0), ("stream", STREAM, 2.0)):
        for _c, geom in by.get(k, ()):
            t.paint_line(pts_of(geom), cls, width_m=wid)
    for (geom,) in blds:
        t.paint_poly(pts_of(geom), BUILDING)
    _paint_roads(t, cw, net, bbox)
    for z in sorted(cw.materialized()):
        _refine_cell(t, cw, z)
    return t


def _paint_roads(t, cw, net, bbox):
    """Strassengraph ins Raster (Strasse/Feldweg/Pfad) - ueberschreibt alles (Bruecken)."""
    from . import travel as TR
    fr = cw.frame
    x0, y0, x1, y1 = bbox
    pad = 60.0
    for e in net.g.edges:
        geom = e["geom"]
        pts = [fr.to_m(la, lo) for la, lo in geom]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        if max(xs) < x0 - pad or min(xs) > x1 + pad or max(ys) < y0 - pad or min(ys) > y1 + pad:
            continue
        hw = e["hw"]
        if not e.get("car"):
            t.paint_line(pts, PATH, width_m=0.0)
        elif hw == "track":
            t.paint_line(pts, TRACK, width_m=0.0)
        else:
            kmh = TR.CAR_KMH.get(hw, TR.CAR_KMH_DEFAULT)
            t.paint_line(pts, ROAD, kmh=kmh, width_m=0.0)


_REFINE_OK = ("wall", "fence", "hedge", "tree")


def _refine_cell(t, cw, cell):
    """Mauern, Zaeune, Hecken, Baeume und Boden einer angelegten Zelle ins Raster uebernehmen."""
    try:
        ex = cw.export(cell)
        W = ex["width"]
        otx, oty = ex["cell"]["origin_tile"]
        names = ex["legend"]["struct"]
        gnames = ex["legend"]["ground"]
        struct = base64.b64decode(ex["struct"])
        ground = base64.b64decode(ex["ground"])
    except Exception:  # noqa: BLE001 - Verfeinerung ist optional
        return
    from ..worldgen.data import TILE_M
    code = {n: i for i, n in enumerate(names) if n in _REFINE_OK}
    gcode = {n: i for i, n in enumerate(gnames)}
    floorish = {gcode[n] for n in ("floor", "canopy", "carport", "roof") if n in gcode}
    lotish = {gcode[n] for n in ("lot", "driveway", "asphalt") if n in gcode}
    # Raster-Zellen, die diese Zelle ueberdecken
    gx0, gy0 = (otx) * TILE_M, (oty) * TILE_M
    ix0 = max(0, int((gx0 - t.x0) // t.cell_m))
    iy0 = max(0, int((gy0 - t.y0) // t.cell_m))
    ix1 = min(t.nx - 1, int((gx0 + W * TILE_M - t.x0) // t.cell_m))
    iy1 = min(t.ny - 1, int((gy0 + W * TILE_M - t.y0) // t.cell_m))
    per = max(1, int(round(t.cell_m / TILE_M)))
    for iy in range(iy0, iy1 + 1):
        ty0 = int((t.y0 + iy * t.cell_m - gy0) // TILE_M)
        for ix in range(ix0, ix1 + 1):
            i = iy * t.nx + ix
            if t.cls[i] == ROAD or t.cls[i] == WATER:
                continue
            tx0 = int((t.x0 + ix * t.cell_m - gx0) // TILE_M)
            if tx0 < 0 or ty0 < 0 or tx0 + per > W or ty0 + per > W:
                continue
            n = {k: 0 for k in code}
            nfloor = nlot = 0
            for ty in range(ty0, ty0 + per):
                srow = struct[ty * W + tx0: ty * W + tx0 + per]
                grow = ground[ty * W + tx0: ty * W + tx0 + per]
                for nm, c in code.items():
                    n[nm] += srow.count(c)
                for c in floorish:
                    nfloor += grow.count(c)
                for c in lotish:
                    nlot += grow.count(c)
            area = per * per
            if n.get("wall", 0) >= 6 or nfloor > area * 0.5:
                t.set(ix, iy, BUILDING if nfloor > area * 0.5 else WALL)
            elif n.get("tree", 0) >= 14:
                t.set(ix, iy, WOOD)
            elif n.get("fence", 0) + n.get("hedge", 0) >= 8:
                t.set(ix, iy, FENCED)
            elif nlot > area * 0.5 and t.cls[i] in (GRASS, FENCED, FARM):
                t.set(ix, iy, LOT)


def signature(*parts):
    """Kurzer stabiler Schluessel fuer Zwischenspeicher."""
    return zlib.crc32("|".join(str(p) for p in parts).encode())
