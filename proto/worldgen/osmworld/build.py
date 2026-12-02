"""OSM-Weltquelle (#81): Overpass-Daten -> Export im Format des Generators.

Schritte (alle deterministisch bei gleichem Seed und gleichen Eingabedaten):
 1. parse        Roh-JSON -> projizierte Objekte (Meter, Norden oben)
 2. Startgebaeude  das Gebaeude, das den geokodierten Punkt enthaelt (sonst naechstes Wohnhaus);
                 Mittelpunkt der Welt = sein Schwerpunkt
 3. paint_outside  Landnutzung, Parkplaetze, Strassen (Fahrbahn + Gehweg), Zaeune/Hecken, Baeume
 4. plan_building  je Gebaeude: Typ, umschliessendes Rechteck (Frame-Winkel, Strassenseite unten),
                 L/T/U-Zerlegung oder Hauptrechteck, Innenraum (layouts.py)
 5. Masken       Footprint-Maske je Frame im Weltraster (Ueberlappung -> massives Gebaeude)
 6. Portale      je Aussentuer ein Anker-Paar (Frame <-> Welt), validiert (Erreichbarkeit zum
                 Strassennetz); Frames ohne Portal werden zu massiven Gebaeuden
 7. Export       gleiche Struktur wie ``generator.export`` (+ ``levels`` je Gebaeude)
"""
from __future__ import annotations

import math
import random
import logging
from collections import Counter

from .. import frames as FR
from .. import generator as g
from .. import nav
from ..data import TILE_M
from . import classify, geo, layouts, parse, poiassign
from . import charging as CHG
from . import vehicles as VEH
from . import pv as PV
from . import water as WATER

SIZE = g.SIZE
C0 = SIZE // 2
APRON = 4                      # Kacheln Vorplatz an der Strassenseite (Portal-Zone)
MAX_HOP = 10
PATH_MIN = 8                   # ab dieser Entfernung (Kacheln) Tuer->Anker wird ein Weg geschnitten
WIDE_HOP = 40                  # Rueckfall-Suchradius (Kacheln) fuer Welt-Anker (Garten/Hof/Weg)
EDGE_M = 2.0                   # Abstand zum Gebietsrand, ab dem ein Gebaeude als "voll im Gebiet" gilt
MASK_OVERLAP_MAX = 160         # so viele Kacheln darf eine Maske in eine fruehere ragen
G, S = g.G, g.S
LOG = logging.getLogger(__name__)
NON_PURPOSE = ("house", "garage", "shed", "solid", "carport")
ACCESS_HALF = 5                # halbe Breite (Kacheln) des Zugangswegs zu einem Zweck-Gebaeude

ROAD_CLASSES = {
    "motorway": (7.0, 2.0), "trunk": (7.0, 2.0), "primary": (7.0, 2.0), "secondary": (7.0, 2.0),
    "tertiary": (6.0, 1.75), "residential": (5.5, 1.5), "unclassified": (5.5, 1.5),
    "living_street": (4.5, 1.0), "service": (3.5, 0.0),
    "motorway_link": (6.0, 0.0), "trunk_link": (6.0, 0.0), "primary_link": (6.0, 1.5),
    "secondary_link": (6.0, 1.5), "tertiary_link": (5.5, 1.5),
}
PATH_CLASSES = {"footway": 1.5, "path": 1.2, "cycleway": 2.0, "pedestrian": 3.0, "steps": 1.5,
                "bridleway": 2.0, "track": 3.0, "corridor": 1.5}
HARD_LANDUSE = {"retail", "commercial", "industrial", "construction", "railway", "garages",
                "brownfield", "quarry"}
PARK_LEISURE = {"park", "garden", "playground", "pitch", "common", "dog_park", "nature_reserve",
                "recreation_ground", "golf_course", "sports_centre"}
TREE_FIELD = {"wood", "scrub", "forest"}
FENCE_TAGS = {"fence": 1, "wall": 2, "retaining_wall": 2, "guard_rail": 1, "city_wall": 2,
              "hedge": 2}
GATE_TAGS = {"gate", "entrance", "lift_gate", "swing_gate", "sliding_gate", "turnstile"}
ROADLIKE = ("asphalt", "sidewalk", "driveway")


class OsmWorldError(RuntimeError):
    pass


# --------------------------------------------------------------------------- Hilfen

def _tile(x_m, y_m):
    return C0 + x_m / TILE_M, C0 + y_m / TILE_M


def _poly_tiles(poly):
    return [_tile(x, y) for x, y in poly]


def fill_poly(arr, poly_m, code, only=None, skip_struct=False):
    """Polygon (Meter) in ein Weltraster-Layer fuellen (nur Kacheln, deren Wert in ``only`` liegt)."""
    pts = _poly_tiles(poly_m)
    x0 = max(0, int(math.floor(min(p[0] for p in pts))))
    x1 = min(SIZE, int(math.ceil(max(p[0] for p in pts))) + 1)
    y0 = max(0, int(math.floor(min(p[1] for p in pts))))
    y1 = min(SIZE, int(math.ceil(max(p[1] for p in pts))) + 1)
    if x1 <= x0 or y1 <= y0:
        return 0
    w, h = x1 - x0, y1 - y0
    m = geo.rasterize([(px - x0, py - y0) for px, py in pts], w, h)
    n = 0
    for y in range(h):
        row = (y0 + y) * SIZE + x0
        for x in range(w):
            if m[y * w + x] and (only is None or arr[row + x] in only):
                arr[row + x] = code
                n += 1
    return n


def paint_tiles(arr, tiles, code, only=None):
    n = 0
    for (x, y) in tiles:
        if 0 <= x < SIZE and 0 <= y < SIZE:
            i = y * SIZE + x
            if only is None or arr[i] in only:
                arr[i] = code
                n += 1
    return n


def _width(tags, default, lo=1.0, hi=14.0):
    v = tags.get("width")
    if v:
        try:
            return max(lo, min(hi, float(str(v).split()[0].replace(",", "."))))
        except ValueError:
            pass
    return default


def _is_tunnel(tags):
    if tags.get("tunnel") in ("yes", "building_passage", "culvert"):
        return True
    try:
        return int(tags.get("layer", 0)) < 0
    except ValueError:
        return False


# --------------------------------------------------------------------------- Aussenwelt

def paint_outside(world, P, rng, stats, owned=None, tree_rng=None):
    """Aussenwelt malen. Zell-Modus (#88): ``owned`` = Maske der Kacheln, die diese Zelle besitzt
    (Baeume/Baenke nur ganz darin), ``tree_rng(poly, i, j)`` = positionsgebundene Zufallsquelle,
    damit Nachbarzellen dieselben Baeume setzen."""
    gr, st = world.ground, world.struct
    # Landnutzung: erst harte Flaechen/Parkplaetze, dann Gruen (kleinere Flaechen spaeter)
    areas = sorted(P["areas"], key=lambda a: -geo.poly_area(a["poly"]))
    tree_fields = []
    for a in areas:
        t = a["tags"]
        lu, lei, nat, am = t.get("landuse"), t.get("leisure"), t.get("natural"), t.get("amenity")
        if lu in HARD_LANDUSE:
            fill_poly(gr, a["poly"], G["lot"], only={G["grass"]})
            stats["area:lot"] += 1
        elif lei in PARK_LEISURE or lu in ("recreation_ground", "village_green"):
            fill_poly(gr, a["poly"], G["park_grass"], only={G["grass"], G["lot"]})
            stats["area:park"] += 1
        elif am == "parking":
            continue
        elif nat in TREE_FIELD:
            tree_fields.append(a)
            stats["area:wood"] += 1
        elif nat in ("water", "wetland") or lei == "swimming_pool" or lu == "basin":
            stats["area:water_skipped"] += 1
        else:
            stats["area:grass"] += 1
    for a in areas:
        if a["tags"].get("amenity") == "parking":
            fill_poly(gr, a["poly"], G["lot"], only={G["grass"], G["park_grass"], G["lot"]})
            stats["area:parking"] += 1
    # Strassen: 1. Gehwege, 2. Pfade, 3. Fahrbahn (breite zuletzt)
    roads, paths = [], []
    for r in P["roads"]:
        t = r["tags"]
        hw = t.get("highway")
        if _is_tunnel(t) or t.get("area") == "yes":
            stats["road:skipped"] += 1
            continue
        if hw in ROAD_CLASSES:
            roads.append(r)
        elif hw in PATH_CLASSES:
            paths.append(r)
        else:
            stats[f"road:unknown:{hw}"] += 1
    for r in roads:
        t = r["tags"]
        asph, walk = ROAD_CLASSES[t["highway"]]
        asph = _width(t, asph, 2.5, 14.0)
        if walk > 0 and t.get("sidewalk") not in ("no", "none") and t.get("service") != "driveway":
            tiles = geo.polyline_tiles(r["pts"], asph + 2 * walk, TILE_M, C0, SIZE)
            paint_tiles(gr, tiles, G["sidewalk"], only={G["grass"], G["park_grass"], G["lot"]})
    for r in paths:
        t = r["tags"]
        w = _width(t, PATH_CLASSES[t["highway"]], 0.8, 6.0)
        code = G["sidewalk"] if t.get("footway") in ("sidewalk", "crossing") else G["path"]
        paint_tiles(gr, geo.polyline_tiles(r["pts"], w, TILE_M, C0, SIZE), code,
                    only={G["grass"], G["park_grass"], G["lot"], G["sidewalk"]})
    for r in sorted(roads, key=lambda r: _width(r["tags"], ROAD_CLASSES[r["tags"]["highway"]][0])):
        t = r["tags"]
        asph = _width(t, ROAD_CLASSES[t["highway"]][0], 2.5, 14.0)
        code = G["driveway"] if t.get("service") == "driveway" else G["asphalt"]
        paint_tiles(gr, geo.polyline_tiles(r["pts"], asph, TILE_M, C0, SIZE), code,
                    only=None if code == G["asphalt"] else
                    {G["grass"], G["park_grass"], G["lot"], G["sidewalk"], G["path"]})
        stats[f"road:{t['highway']}"] += 1
    stats["roads"] = len(roads)
    stats["paths"] = len(paths)
    # Zaeune / Hecken
    soft = {G["grass"], G["park_grass"], G["lot"], G["buffer"], G["path"]}
    for b in P["barriers"]:
        k = b["tags"].get("barrier")
        if k not in FENCE_TAGS:
            if k not in GATE_TAGS and k not in ("kerb", "bollard", "cycle_barrier", "block",
                                               "retaining_wall"):
                stats[f"barrier:ignored:{k}"] += 1
            continue
        code = S["hedge"] if k == "hedge" else S["fence"]
        for (x, y) in geo.polyline_tiles(b["pts"], 0.3 if FENCE_TAGS[k] == 1 else 0.5, TILE_M, C0, SIZE):
            if 0 <= x < SIZE and 0 <= y < SIZE:
                i = y * SIZE + x
                if st[i] == 0 and gr[i] in soft:
                    st[i] = code
        stats[f"barrier:{k}"] += 1
    for p in P["pois"]:
        if p["tags"].get("barrier") in GATE_TAGS:
            carve(world, *_tile(*p["pt"]), 6)
            stats["gate_gaps"] += 1
    # Baeume
    free = {G["grass"], G["park_grass"], G["buffer"], G["lot"]}

    def tree(cx, cy):
        x, y = int(round(cx)) - 1, int(round(cy)) - 1
        if x < 0 or y < 0 or x + 2 > SIZE or y + 2 > SIZE:
            return False
        for yy in (y, y + 1):
            for xx in (x, x + 1):
                i = yy * SIZE + xx
                if st[i] or gr[i] not in free or (owned is not None and not owned[i]):
                    return False
        world.set_struct_rect(x, y, 2, 2, g.S_TREE)
        return True

    for (x, y) in P["trees"]:
        stats["tree:node"] += tree(*_tile(x, y))
    for row in P["tree_rows"]:
        pts = row["pts"]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            n = max(1, int(math.hypot(x2 - x1, y2 - y1) / 4.5))
            for k in range(n + 1):
                tt = k / n
                stats["tree:row"] += tree(*_tile(x1 + (x2 - x1) * tt, y1 + (y2 - y1) * tt))
    for a in tree_fields:
        pts = a["poly"]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x, ci = min(xs), 0
        while x < max(xs):
            y, cj = min(ys), 0
            while y < max(ys):
                rr = tree_rng(a, ci, cj) if tree_rng else rng
                jx, jy = rr.uniform(-2.5, 2.5), rr.uniform(-2.5, 2.5)
                if geo.point_in_poly(x + jx, y + jy, pts) and rr.random() < 0.45:
                    stats["tree:field"] += tree(*_tile(x + jx, y + jy))
                y += 5.0
                cj += 1
            x += 5.0
            ci += 1
    # Baenke
    for p in P["pois"]:
        if p["tags"].get("amenity") == "bench":
            cx, cy = _tile(*p["pt"])
            x, y = int(round(cx)) - 3, int(round(cy)) - 1
            if 0 <= x and x + 7 <= SIZE and 0 <= y and y + 2 <= SIZE \
                    and (owned is None or all(owned[yy * SIZE + xx] for yy in (y, y + 1)
                                              for xx in range(x, x + 7))) \
                    and g.rect_free(st, SIZE, x, y, 7, 2) \
                    and all(gr[yy * SIZE + xx] in (G["grass"], G["park_grass"], G["sidewalk"],
                                                  G["path"], G["lot"])
                            for yy in (y, y + 1) for xx in range(x, x + 7)):
                world.add_object("bench", x, y, 7, 2)
                stats["bench"] += 1


def carve(world, cx, cy, r):
    """Zaeune/Hecken im Umkreis (Kacheln) entfernen (Tore, Luecken fuer Zugang)."""
    n = 0
    for y in range(max(0, int(cy - r)), min(SIZE, int(cy + r) + 1)):
        for x in range(max(0, int(cx - r)), min(SIZE, int(cx + r) + 1)):
            i = y * SIZE + x
            if world.struct[i] in (S["fence"], S["hedge"]) and (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                world.struct[i] = 0
                n += 1
    return n


def carve_line(world, a, b, half=2):
    """Kurzer Weg von der Tuer (a) zum naechsten begehbaren Aussenbereich (b): Zaeune, Hecken und
    Baeume entlang der Strecke entfernen, Gras zu Pfad. True, wenn etwas veraendert wurde."""
    gr, st = world.ground, world.struct
    n = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) * 2))
    changed = False
    for k in range(n + 1):
        t = k / n
        x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        for yy in range(int(y) - half, int(y) + half + 2):
            for xx in range(int(x) - half, int(x) + half + 2):
                if not (0 <= xx < SIZE and 0 <= yy < SIZE) or (xx - x) ** 2 + (yy - y) ** 2 > (half + 0.5) ** 2:
                    continue
                i = yy * SIZE + xx
                if st[i] in (S["fence"], S["hedge"], S["tree"]):
                    st[i] = 0
                    changed = True
                if st[i] == 0 and gr[i] in (G["grass"], G["park_grass"], G["buffer"]):
                    gr[i] = G["path"]
    return changed


def nearest_main(main, px, py, rmax=320):
    """Naechste Kachel der Hauptkomponente ``main`` (Ring-Suche, Schritt 2) um (px, py) oder None."""
    cx, cy = int(px), int(py)
    for r in range(2, rmax, 2):
        best = None
        for dy in range(-r, r + 1, 2):
            step = 2 if abs(dy) == r else 2 * r
            for dx in range(-r, r + 1, step):
                x, y = cx + dx, cy + dy
                if 0 <= x < SIZE and 0 <= y < SIZE and main[y * SIZE + x]:
                    d = dx * dx + dy * dy
                    if best is None or d < best[0]:
                        best = (d, x, y)
        if best:
            return best[1], best[2]
    return None


def carve_access(world, a, b, half=ACCESS_HALF):
    """Zugangsweg fuer ein Zweck-Gebaeude (#105): entlang a->b Zaeune, Hecken, Baeume und massive
    Dachflaechen (Restflaeche eines nur teilweise ueberdeckten Gebaeudes) entfernen, Boden zu Pfad.
    Rahmen, Waende von Frames und ``void`` bleiben unberuehrt. True, wenn etwas geaendert wurde."""
    gr, st = world.ground, world.struct
    clearable = (S["fence"], S["hedge"], S["tree"], g.S_WALL)
    n = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) * 2))
    changed = False
    for k in range(n + 1):
        t = k / n
        x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        for yy in range(int(y) - half, int(y) + half + 2):
            for xx in range(int(x) - half, int(x) + half + 2):
                if not (0 <= xx < SIZE and 0 <= yy < SIZE) or (xx - x) ** 2 + (yy - y) ** 2 > (half + 0.5) ** 2:
                    continue
                i = yy * SIZE + xx
                if st[i] in clearable and gr[i] != ROOF + 1 and (st[i] != g.S_WALL or gr[i] == ROOF):
                    st[i] = 0
                    changed = True
                if st[i] == 0 and gr[i] in (G["grass"], G["park_grass"], G["buffer"], ROOF):
                    gr[i] = G["path"]
                    changed = True
    return changed


def parking_dir(areas, cx, cy, maxd=45.0):
    """Richtung (Einheitsvektor) zum naechsten Parkplatz-Polygon im Umkreis oder None."""
    best = None
    for a in areas:
        if a["tags"].get("amenity") != "parking":
            continue
        d = geo.dist_point_poly(cx, cy, a["poly"])
        if d <= maxd and (best is None or d < best[0]):
            px, py = geo.centroid(a["poly"])
            best = (d, px - cx, py - cy)
    if best is None:
        return None
    n = math.hypot(best[1], best[2])
    return (best[1] / n, best[2] / n) if n > 1e-6 else None


# --------------------------------------------------------------------------- Gebaeude

class Cand:
    """Ein Gebaeude auf dem Weg zum Frame."""
    pass


class _OutOfGrid:
    """``owner``-Ersatz fuer ``clip_geometry``: Kacheln ausserhalb des nutzbaren Rasters gelten als
    belegt (Zweck-Gebaeude am Rand werden auf den Rasterbereich zugeschnitten)."""

    def __contains__(self, t):
        return not (2 <= t[0] <= SIZE - 3 and 2 <= t[1] <= SIZE - 3)


def is_purpose(inf):
    """Gebaeude mit Zweck (Laden, Apotheke, Klinik, Baumarkt, Lager, Schule ...): nie verwerfen."""
    return inf["type"] not in NON_PURPOSE


def landuse_at(P, x, y):
    best = None
    for a in P["areas"]:
        lu = a["tags"].get("landuse")
        if lu and geo.point_in_poly(x, y, a["poly"]):
            ar = geo.poly_area(a["poly"])
            if best is None or ar < best[0]:
                best = (ar, lu)
    return best[1] if best else None


def assign_pois(P):
    """Jeden Laden-/Betriebs-POI einem Gebaeude zuordnen (``poiassign``: im Gebaeude, sonst
    naechstes passendes <= 25 m; mehrere POIs je Gebaeude moeglich)."""
    by = {}
    cands = [(i, b["poly"], b["tags"].get("building", "yes"), geo.poly_area(b["poly"]))
             for i, b in enumerate(P["buildings"])]
    for p in P["pois"]:
        t = p["tags"]
        if classify.poi_type(t)[0] is None:
            continue
        i = poiassign.pick(p["pt"], cands)
        if i is not None:
            by.setdefault(i, []).append(t)
    return by


ENTRANCE_RANK = {"main": 0, "yes": 1, "home": 1, "residence": 1, "service": 2, "garage": 3}
ENTRANCE_MAX_D = 1.5           # m: so nah muss ein entrance-Knoten an der Gebaeudekante liegen


def assign_entrances(entrances, infos, stats):
    """OSM-``entrance=*``-Knoten an der Gebaeudekante dem Gebaeude zuordnen (``inf['entrance']``
    = bester Eingang: main > yes > service > garage). Zaehlt Gebaeude mit Eingang."""
    per = {}
    for e in entrances:
        best = None
        for inf in infos:
            d = geo.dist_point_poly(e["pt"][0], e["pt"][1], inf["poly"])
            if d <= ENTRANCE_MAX_D and (best is None or d < best[0]):
                best = (d, inf)
        if best:
            per.setdefault(id(best[1]), (best[1], []))[1].append(e)
    for inf, es in per.values():
        es.sort(key=lambda e: (ENTRANCE_RANK.get(e["tags"].get("entrance"), 4), e["id"]))
        inf["entrance"] = es[0]["pt"]
        real = [e for e in es if e["tags"].get("entrance") != "shop"]
        stats["entrance:buildings" if real else "entrance:shop_buildings"] += 1
        stats["entrance:nodes"] += len(real)
    stats["entrance:nodes_total"] = sum(1 for e in entrances if e["tags"].get("entrance") != "shop")


def entrance_dir(poly, pt):
    """Nach aussen zeigende Normale der Gebaeudekante, an der der Eingang liegt."""
    cx, cy = geo.centroid(poly)
    best = None
    for a, b in zip(poly, poly[1:] + poly[:1]):
        d = geo.dist_point_seg(pt[0], pt[1], a, b)
        if best is None or d < best[0]:
            best = (d, a, b)
    _d, a, b = best
    nx, ny = -(b[1] - a[1]), b[0] - a[0]
    n = math.hypot(nx, ny) or 1.0
    nx, ny = nx / n, ny / n
    mx, my = (a[0] + b[0]) / 2 - cx, (a[1] + b[1]) / 2 - cy
    if nx * mx + ny * my < 0:
        nx, ny = -nx, -ny
    return (nx, ny)


def entrance_hint_x(geom, pt):
    """Kachel-x des Eingangs im (zugeschnittenen) Frame; None, wenn er nicht an der Unterkante liegt."""
    u, v = geo.to_local([pt], geom["angle"])[0]
    x = (u - geom["u0"]) / TILE_M
    y = (v - geom["v0"]) / TILE_M
    if geom["H"] - y > 8 or not (0 <= x <= geom["W"]):
        return None
    return int(round(x))


def nearest_road_dir(roads, cx, cy, maxd=80.0):
    best = None
    for r in roads:
        pts = r["pts"]
        for a, b in zip(pts, pts[1:]):
            d = geo.dist_point_seg(cx, cy, a, b)
            if d < maxd and (best is None or d < best[0]):
                ax, ay = a
                bx, by = b
                dx, dy = bx - ax, by - ay
                l2 = dx * dx + dy * dy
                t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((cx - ax) * dx + (cy - ay) * dy) / l2))
                best = (d, ax + t * dx - cx, ay + t * dy - cy)
    if best is None or best[0] < 1e-6:
        return (0.0, 1.0)
    n = math.hypot(best[1], best[2]) or 1.0
    return (best[1] / n, best[2] / n)


def norm_angle(a):
    a = (a + 180.0) % 360.0 - 180.0
    return round(a, 4)


def _connected_rects(rects, min_shared=16):
    """Vom groessten Rechteck aus ueber gemeinsame Kanten (>= ``min_shared`` Kacheln, Platz fuer eine
    Innentuer) erreichbare Teilrechtecke; nur solche lassen sich zu einem Grundriss verbinden."""
    if not rects:
        return []
    got, todo = [max(rects, key=lambda r: r[2] * r[3])], [r for r in rects]
    todo.remove(got[0])
    grew = True
    while grew:
        grew = False
        for r in list(todo):
            for q in got:
                br = layouts._borders(q, r)
                if br is not None and br[3] - br[2] >= min_shared:
                    got.append(r)
                    todo.remove(r)
                    grew = True
                    break
    return got


def plan_geometry(poly, road_dir, rng_shape_min=10, purpose=False):
    """Frame-Winkel (Strassenseite unten), lokale Maske und Rechteckzerlegung.
    Rueckgabe Dict mit angle, uv0 (Meter im gedrehten System), mask, W, H, rects, shape, fill."""
    th = geo.min_area_angle(poly)
    best = None
    for k in range(4):
        a = th + 90.0 * k
        c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
        dot = (-s) * road_dir[0] + c * road_dir[1]            # lokale +y in Weltrichtung
        key = (round(dot, 6), -abs(norm_angle(a)))
        if best is None or key > best[0]:
            best = (key, a)
    a = norm_angle(best[1])
    u0, u1, v0, v1 = geo.extents(poly, a)
    lp = geo.to_local(poly, a)
    tiles = [((u - u0) / TILE_M, (v - v0) / TILE_M) for u, v in lp]
    W = max(1, int(round((u1 - u0) / TILE_M)))
    H = max(1, int(round((v1 - v0) / TILE_M)))
    mask = geo.rasterize(tiles, W, H)
    area_t = sum(mask) or 1
    fill = area_t / float(W * H)
    shape = "rect"
    ext = False
    rects = [(0, 0, W, H)]
    if fill < 0.85:
        cov, cf = geo.rect_cover(mask, W, H, 3, rng_shape_min)
        if len(cov) >= 2 and cf >= 0.88:
            shape = "composite"
            rects = cov
        elif cov:
            shape = "fallback"
            rects = [cov[0]]
        else:
            shape = "none"
        if purpose and shape in ("fallback", "none"):
            # Zweck-Gebaeude (#105): mehr/kleinere Teilrechtecke, damit nicht die Haelfte als Dach
            # vor der Tuer bleibt; sonst wenigstens das groesste Rechteck mit kleiner Mindestseite
            cov2, _cf2 = geo.rect_cover(mask, W, H, 5, 20)
            cov2 = _connected_rects(cov2)
            cf2 = sum(r[2] * r[3] for r in cov2) / float(area_t)
            if len(cov2) >= 2 and cf2 > 0.6:
                shape, rects, ext = "composite", cov2, True
            elif shape == "none":
                cov3, _cf3 = geo.rect_cover(mask, W, H, 1, 3)
                if cov3:
                    shape, rects = "fallback", [cov3[0]]
    return {"angle": a, "u0": u0, "v0": v0, "W": W, "H": H, "mask": mask, "rects": rects,
            "shape": shape, "fill": fill, "ext": ext}


def crop_rects(geom):
    """Frame auf die Bounding-Box der Rechtecke verkleinern; Verschiebung in ``u0/v0``."""
    rects = geom["rects"]
    bx0 = min(r[0] for r in rects)
    by0 = min(r[1] for r in rects)
    bx1 = max(r[0] + r[2] for r in rects)
    by1 = max(r[1] + r[3] for r in rects)
    geom["rects"] = [(x - bx0, y - by0, w, h) for (x, y, w, h) in rects]
    geom["u0"] += bx0 * TILE_M
    geom["v0"] += by0 * TILE_M
    geom["W"], geom["H"] = bx1 - bx0, by1 - by0
    return geom


def clip_geometry(geom, owner):
    """Maske um Welt-Kacheln verkleinern, die schon ein anderer Frame belegt; Rechtecke neu
    bestimmen. False, wenn nichts Brauchbares bleibt."""
    fr = {"angle": geom["angle"], "origin": frame_origin(geom)}
    W, H = geom["W"], geom["H"]
    mask = bytearray(geom["mask"])
    for y in range(H):
        for x in range(W):
            if mask[y * W + x]:
                wx, wy = FR.to_world(fr, x + 0.5, y + 0.5)
                if (int(wx), int(wy)) in owner:
                    mask[y * W + x] = 0
    cov, cf = geo.rect_cover(mask, W, H, 3, 10)
    if not cov:
        return False
    geom["mask"] = mask
    geom["rects"] = cov
    geom["shape"] = "composite" if len(cov) > 1 else "fallback"
    return True


def frame_origin(geom):
    a = geom["angle"]
    c, s = FR.rot_cs(a)
    u, v = geom["u0"] / TILE_M, geom["v0"] / TILE_M
    return [round(C0 + c * u - s * v, 4), round(C0 + s * u + c * v, 4)]


ROOF = len(g.GROUND)           # Boden-Code "roof" (nur im OSM-Export in der Legende, #84)


def solid_paint(world, poly):
    """Massives Gebaeude: Struktur blockiert, Boden = Dach (der Client zeichnet es als Dach)."""
    fill_poly(world.ground, poly, ROOF)
    fill_poly(world.struct, poly, g.S_WALL)


def carport_paint(world, poly):
    fill_poly(world.ground, poly, G["carport"])


_LAYOUT_ERRORS = (layouts.LayoutError, ValueError, RuntimeError, IndexError)


def apply_rects(geom, rs):
    """Geometrie auf die Teilrechtecke ``rs`` (Koordinaten im aktuellen Frame) einschraenken."""
    bx0 = min(r[0] for r in rs)
    by0 = min(r[1] for r in rs)
    bx1 = max(r[0] + r[2] for r in rs)
    by1 = max(r[1] + r[3] for r in rs)
    geom["rects"] = [(x - bx0, y - by0, w, h) for (x, y, w, h) in rs]
    geom["u0"] += bx0 * TILE_M
    geom["v0"] += by0 * TILE_M
    geom["W"], geom["H"] = bx1 - bx0, by1 - by0
    geom["shape"] = "composite" if len(rs) > 1 else "fallback"


def make_layout(rng, info, geom, start, remains, hint_x=None, extras=None):
    """Innenraum fuer die geplante Geometrie. Rueckgabe (lb, btype, notes) oder None (massiv).
    Ein Layout gelingt immer, solange das Gebaeude gross genug fuer einen Schuppen ist (#84):
    Typ -> Typ als Halle -> weniger Teilrechtecke -> Hauptrechteck -> offener Einzelraum."""
    btype, tpl = info["type"], info["template"]
    notes = []
    rects0 = list(geom["rects"])
    by_size = sorted(rects0, key=lambda r: -(r[2] * r[3]))

    ext = bool(geom.get("ext"))

    def attempt(bt, tp, rs):
        if len(rs) == 1:
            dr = None
            if hint_x is not None and bt != "garage":      # OSM-Eingang: Tuer moeglichst dort
                dr = (hint_x - rs[0][0] - 5, hint_x - rs[0][0] + 5)
            return layouts.build_rect(rng, bt, tp, rs[0][2], rs[0][3], start, remains, dr,
                                      extras if bt == "supermarket" else None)
        w = max(r[0] + r[2] for r in rs) - min(r[0] for r in rs)
        h = max(r[1] + r[3] for r in rs) - min(r[1] for r in rs)
        shifted = [(r[0] - min(q[0] for q in rs), r[1] - min(q[1] for q in rs), r[2], r[3])
                   for r in rs]
        return layouts.build_composite(rng, bt, tp, shifted, w, h, start, remains,
                                       extras if bt == "supermarket" else None,
                                       8 if ext else 40)

    if info.get("shed"):
        chain = [("shed", "garage")]
    else:
        chain = [(btype, tpl)]
        if btype == "house":
            chain += [("public", "public")]
        elif btype in ("public", "kiosk", "supermarket") or btype in g.SHOP or btype in g.IND:
            chain += [("hall", "hall")]
    if not start:
        chain.append(("shed", "garage"))
    # Teilrechtecke: alle, dann ohne das kleinste, ... bis zum Hauptrechteck
    sets = [rects0]
    k = len(by_size) - 1
    while k >= 1:
        sets.append(by_size[:k])
        k -= 1
    for (bt, tp) in chain:
        for rs in sets:
            if bt == "shed" and len(rs) > 1:
                continue
            try:
                lb = attempt(bt, tp, rs)
            except _LAYOUT_ERRORS:
                notes.append(f"layout_failed:{bt}:{len(rs)}")
                continue
            if len(rs) != len(rects0) or rs[0] != rects0[0]:
                apply_rects(geom, rs)
            return lb, bt, notes
    return None


def frame_arrays(lb, geom):
    W, H = geom["W"], geom["H"]
    apron = geom.get("apron", APRON)
    fh = H + apron
    ground = bytearray(W * fh)
    struct = bytearray(W * fh)
    struct[:W * H] = lb.struct
    for (x, y, rw, rh) in geom["rects"]:
        for yy in range(y, y + rh):
            ground[yy * W + x:yy * W + x + rw] = bytes([G["floor"]]) * rw
    for yy in range(H, fh):
        ground[yy * W:(yy + 1) * W] = bytes([G["path"]]) * W
    return ground, struct, fh


# --------------------------------------------------------------------------- Portale

def local_portals(fr, lb, clear):
    """Lokale Portal-Anker je Aussentuer (front/gate): auf der unteren Frame-Kante."""
    w, h = fr["width"], fr["height"]
    ay = h - 2
    fx, fy, fw, fh, _k = lb.doors[0]
    starts = nav.anchors_touching(clear, w, h, (fx, fy, fw, fh))
    seen = nav.reach(clear, w, h, starts)
    out = []
    for (x, y, dw, dh, kind) in lb.doors:
        if kind not in ("front", "gate"):
            continue
        cx = x + dw // 2 - 1
        pick = None
        for dx in sorted(range(-dw, dw + 1), key=lambda d: (abs(d), d)):
            ax = cx + dx
            if 0 <= ax < w - 1 and clear[ay * w + ax] and seen[ay * w + ax]:
                pick = (ax, ay)
                break
        if pick and pick not in out:
            out.append(pick)
    return out


def world_anchor_for(fr, local, wclear, wide=False):
    """Freier Welt-Anker vor dem unteren Frame-Rand (Strahl in lokaler +y-Richtung, seitlich
    suchen); (x, y) oder None."""
    c, s = FR.rot_cs(fr["angle"])
    lx, ly = local
    px, py = FR.to_world(fr, lx + 1, ly + 1)
    px, py = px - 1, py - 1
    nx, ny = -s, c
    tx, ty = c, s
    best = None
    for k in range(0, MAX_HOP * 2 + 1):
        t = k * 0.5
        for lat in (0, 1, -1, 2, -2, 3, -3, 4, -4, 6, -6):
            wx = int(math.floor(px + t * nx + lat * 0.5 * tx + 0.5))
            wy = int(math.floor(py + t * ny + lat * 0.5 * ty + 0.5))
            if 0 <= wx < SIZE - 1 and 0 <= wy < SIZE - 1 and wclear[wy * SIZE + wx]:
                cost = t + abs(lat) * 0.25
                if best is None or cost < best[0]:
                    best = (cost, wx, wy)
        if best and t >= best[0]:
            break
    if best is None and wide:
        best = _wide_anchor(px, py, wclear)
    return (best[1], best[2]) if best else None


def _wide_anchor(px, py, wclear, radius=WIDE_HOP):
    """Naechster freier Welt-Anker im Umkreis (Kacheln), egal in welcher Richtung (Garten, Hof,
    Weg hinter/neben dem Haus). Rueckgabe (kosten, x, y) oder None."""
    best = None
    cx, cy = int(round(px)), int(round(py))
    for wy in range(max(0, cy - radius), min(SIZE - 1, cy + radius + 1)):
        for wx in range(max(0, cx - radius), min(SIZE - 1, cx + radius + 1)):
            if wclear[wy * SIZE + wx]:
                d = math.hypot(wx - px, wy - py)
                if d <= radius and (best is None or d < best[0]):
                    best = (d, wx, wy)
    return best


def road_score(world, seen):
    gr = world.ground
    n = 0
    for i in range(0, SIZE * SIZE, 3):
        if seen[i] and gr[i] in (G["asphalt"], G["sidewalk"]):
            n += 1
    return n


def world_clear(world, names):
    walk = nav.walk_from(world.struct, names, [o for o in world.objects if o.get("frame") is None],
                         SIZE, SIZE)
    return nav.clearance(walk, SIZE, SIZE)


# --------------------------------------------------------------------------- Hauptfunktion

def buffer_mask(arr, poly_m, buf_m):
    """Kacheln innerhalb ``buf_m`` Metern um das Polygon (inkl. Innenraum) in ``arr`` setzen
    (grobes 1-m-Raster, Zell-Modus #88)."""
    step = int(round(1.0 / TILE_M))
    xs = [p[0] for p in poly_m]
    ys = [p[1] for p in poly_m]
    gx0, gx1 = int(math.floor(min(xs) - buf_m)), int(math.ceil(max(xs) + buf_m))
    gy0, gy1 = int(math.floor(min(ys) - buf_m)), int(math.ceil(max(ys) + buf_m))
    for gy in range(gy0, gy1 + 1):
        for gx in range(gx0, gx1 + 1):
            px, py = gx + 0.5, gy + 0.5
            if geo.point_in_poly(px, py, poly_m) or geo.dist_point_poly(px, py, poly_m) <= buf_m:
                tx, ty = int(round(C0 + gx / TILE_M)), int(round(C0 + gy / TILE_M))
                for yy in range(max(0, ty), min(SIZE, ty + step)):
                    a = yy * SIZE
                    x0, x1 = max(0, tx), min(SIZE, tx + step)
                    if x1 > x0:
                        arr[a + x0:a + x1] = b"\x01" * (x1 - x0)


def generate_osm_from_raw(raw, lat, lon, radius_m=200, seed=42, log=None, start_level=None,
                          report=None, cell=None):
    """Welt-Dict (Export-Format des Generators) aus Overpass-Roh-JSON. (lat, lon) = geokodierter
    Startpunkt (nur Bezugspunkt der Projektion; wird nicht exportiert).

    ``cell`` (Hex-Welt #88; sonst None = bisheriges Verhalten): Detail fuer EINE Zelle im
    gemeinsamen metrischen System um (lat, lon). Dict mit ``origin_m`` (Zellmitte in globalen
    Metern, auf das Kachelraster gerastet = Welt-Ursprung des Rasters), ``hex`` (Zellumriss,
    globale Meter), ``owned(b)`` (gehoert das Gebaeude ``b`` dieser Zelle?), ``start`` (Start-
    gebaeude hier suchen). Gebaeude anderer Zellen werden ausgespart (Kacheln ``void``), eigene
    ganz erzeugt."""
    stats = Counter()
    cellmode = cell is not None
    P = parse.parse(raw, lat, lon)
    stats["holes_ignored"] = P["stats"]["holes_ignored"]
    stats["open_buildings"] = P["stats"]["open_buildings"]
    rng = random.Random(f"{seed}|osm|layout")
    if not P["buildings"] and not cellmode:
        raise OsmWorldError("keine Gebaeude im Ausschnitt")
    # ---- Gebaeude klassifizieren (Geometrie je Gebaeude)
    pois_by = assign_pois(P)
    infos = []
    foreign = []                            # Zell-Modus: Umrisse fremder Gebaeude (ausgespart)
    for i, b in enumerate(P["buildings"]):
        if cellmode and not cell["owned"](b):
            foreign.append(b["poly"])
            continue
        poly = b["poly"]
        cx, cy = geo.centroid(poly)
        th = geo.min_area_angle(poly)
        u0, u1, v0, v1 = geo.extents(poly, th)
        area = geo.poly_area(poly)
        sh, lo = sorted((u1 - u0, v1 - v0))
        info = classify.classify(b["tags"], area, sh, lo, pois_by.get(i, []),
                                 landuse_at(P, cx, cy), stats)
        info.update({"idx": i, "c": (cx, cy), "area": area, "short": sh, "long": lo,
                     "poly": poly, "osm_id": b["id"], "tags": b["tags"],
                     **({"osm_key": f"{b['kind'][0]}{b['id']}"} if cellmode else {}),
                     "roof_levels": classify.parse_levels({"levels": b["tags"].get("roof:levels")})})
        info["poi_tags"] = pois_by.get(i, [])
        infos.append(info)
    # ---- Startgebaeude
    def hosts_house(inf):
        return inf["area"] >= classify.MIN_HOUSE_AREA and inf["short"] >= classify.MIN_HOUSE_SIDE
    order = sorted(infos, key=lambda inf: (0 if geo.point_in_poly(0.0, 0.0, inf["poly"]) else 1,
                                           geo.dist_point_poly(0.0, 0.0, inf["poly"]),
                                           inf["osm_id"]))
    start_info = None
    for inf in (order if (not cellmode or cell.get("start")) else ()):
        if hosts_house(inf) and (inf["type"] == "house" or
                                 geo.point_in_poly(0.0, 0.0, inf["poly"])):
            start_info = inf
            break
    if start_info is None and (not cellmode or cell.get("start")):
        raise OsmWorldError("kein geeignetes Wohnhaus als Startgebaeude")
    if start_info is not None and start_info["type"] != "house":
        stats["start_override"] += 1
        start_info.update({"type": "house", "name": classify.NAMES_OSM["house"],
                           "template": classify.house_template(start_info["tags"],
                                                               start_info["area"],
                                                               start_info["short"],
                                                               start_info["levels"])})
    if start_info is not None and start_info is not order[0]:
        stats["start_not_containing"] += 1
    # ---- Welt um das Startgebaeude (Zell-Modus: um die Zellmitte) zentrieren
    ox, oy = cell["origin_m"] if cellmode else start_info["c"]
    for inf in infos:
        inf["poly"] = [(x - ox, y - oy) for x, y in inf["poly"]]
        inf["c"] = (inf["c"][0] - ox, inf["c"][1] - oy)
    for key in ("areas",):
        for a in P[key]:
            a["poly"] = [(x - ox, y - oy) for x, y in a["poly"]]
    for r in P["roads"]:
        r["pts"] = [(x - ox, y - oy) for x, y in r["pts"]]
    for b in P["barriers"]:
        b["pts"] = [(x - ox, y - oy) for x, y in b["pts"]]
    for r in P["tree_rows"]:
        r["pts"] = [(x - ox, y - oy) for x, y in r["pts"]]
    P["trees"] = [(x - ox, y - oy) for x, y in P["trees"]]
    for w in P["water"]:                    # Wasserquellen (#85), nur Zahlen/Typen
        for k in ("pt", "pts", "poly"):
            if k in w:
                w[k] = (w[k][0] - ox, w[k][1] - oy) if k == "pt" else \
                    [(x - ox, y - oy) for x, y in w[k]]
    for w in P["pv"]:                       # Photovoltaik (#84)
        for k in ("pt", "poly"):
            if k in w:
                w[k] = (w[k][0] - ox, w[k][1] - oy) if k == "pt" else                     [(x - ox, y - oy) for x, y in w[k]]
    for p in P["pois"]:
        p["pt"] = (p["pt"][0] - ox, p["pt"][1] - oy)
    foreign = [[(x - ox, y - oy) for x, y in poly] for poly in foreign]
    for e in P["entrances"]:
        e["pt"] = (e["pt"][0] - ox, e["pt"][1] - oy)
    shop_nodes = [{"pt": p["pt"], "tags": {"entrance": "shop"}, "id": p["id"]}
                  for p in P["pois"] if p["tags"].get("shop") and not any(
                      e["id"] == p["id"] for e in P["entrances"])]
    assign_entrances(P["entrances"] + shop_nodes, infos, stats)
    half = radius_m / 2.0
    # ---- Welt
    world = g.World(seed)
    world._rng = random.Random(f"{seed}|osm|start")
    owned = tree_rng = None
    if cellmode:                            # Eigentum: Sechseck + Hof um eigene Gebaeude - Fremde
        owned = bytearray(SIZE * SIZE)
        fill_poly(owned, [(x - ox, y - oy) for x, y in cell["hex"]], 1)
        for inf in infos:
            buffer_mask(owned, inf["poly"], cell.get("buffer_m", 10.0))
        for poly in foreign:
            fill_poly(owned, poly, 0)
        tree_rng = lambda a, i, j: random.Random(f"{seed}|osm|trees|{a['id']}|{i}|{j}")  # noqa: E731
    paint_outside(world, P, random.Random(f"{seed}|osm|outside"), stats, owned, tree_rng)
    if cellmode:                            # alles ausserhalb: nicht begehbar, nicht gezeichnet
        void_s = FR.struct_names().index("void")
        void_g = ROOF + 1
        for i in range(SIZE * SIZE):
            if not owned[i]:
                world.ground[i] = void_g
                world.struct[i] = void_s
    for inf in infos:                       # nur Gebaeude mit Schwerpunkt im Gebiet bekommen Frames
        inf["inside"] = True if cellmode else (
            abs(inf["c"][0]) <= half - 3 and abs(inf["c"][1]) <= half - 3)
    for inf in infos:                       # Statistik nur ueber Gebaeude im Gebiet
        if inf["inside"]:
            stats[f"type:{inf['type']}"] += 1
            stats[f"reason:{inf['reason']}"] += 1
            for u in inf["unknown"]:
                stats[f"unknown:{u}"] += 1
    # ---- Frames planen
    roads_for_dir = [r for r in P["roads"] if r["tags"].get("highway") in ROAD_CLASSES]
    cands = []
    others = [i for i in infos if i["inside"] and i["type"] == "house" and i is not start_info]
    others.sort(key=lambda i: (math.hypot(*i["c"]), i["osm_id"]))
    remains = {i["idx"]: rng.randint(1, 2) for i in others[:4]}
    todo = sorted([i for i in infos if i["inside"] and i["type"] not in ("solid", "carport")],
                  key=lambda i: (0 if i is start_info else 1,
                                 0 if is_purpose(i) else 1, -i["area"], i["osm_id"]))
    def plan_cand(inf, rd, is_start, shrink=0, apron=APRON, owner=None):
        """Geometrie -> Layout -> Frame-Kandidat (oder None mit ``inf['fail']``)."""
        if inf.get("entrance"):                      # Eingang bestimmt die Tuerseite (Frame unten)
            rd = entrance_dir(inf["poly"], inf["entrance"])
        geom = plan_geometry(inf["poly"], rd, purpose=is_purpose(inf))
        if geom["shape"] == "none":
            inf["fail"] = "keine_zerlegung"
            return None
        if owner:                                    # Ueberlappung: bereits belegte Kacheln abziehen
            if not clip_geometry(geom, owner):
                inf["fail"] = "ueberlappung"
                return None
            geom = crop_rects(geom)
        elif shrink:                                 # Ueberlappung: Hauptrechteck rundum verkleinern
            big = max(geom["rects"], key=lambda r: r[2] * r[3])
            x, y, w, h = big
            if w - 2 * shrink < 10 or h - 2 * shrink < 10:
                inf["fail"] = "ueberlappung"
                return None
            apply_rects(geom, [(x + shrink, y + shrink, w - 2 * shrink, h - 2 * shrink)])
        elif geom["shape"] != "rect":
            geom = crop_rects(geom)
        geom["apron"] = apron
        res = make_layout(rng, inf, geom, is_start, remains.get(inf["idx"], 0),
                          entrance_hint_x(geom, inf["entrance"]) if inf.get("entrance") else None,
                          layouts.extra_areas(inf.get("poi_tags"), inf["type"])
                          if inf["type"] == "supermarket" else None)
        if res is None:
            inf["fail"] = "layout"
            return None
        lb, bt, notes = res
        if is_start and not _start_ok(lb):
            raise OsmWorldError("Startgebaeude zu klein fuer ein Haus mit Schlafzimmer/Bad/Kueche")
        c = Cand()
        c.info, c.geom, c.lb, c.start, c.bt, c.rd = inf, geom, lb, is_start, bt, rd
        ground, struct, fh = frame_arrays(lb, geom)
        c.fr = {"id": -1, "kind": "building", "plot": -1, "angle": float(geom["angle"]),
                "origin": frame_origin(geom), "width": geom["W"], "height": fh,
                "ground": ground, "struct": struct, "portals": []}
        return c

    def count_cand(c):
        inf, geom, bt = c.info, c.geom, c.bt
        stats[f"shape:{geom['shape']}"] += 1
        if geom["shape"] == "composite":
            stats["composite_rects:%d" % len(geom["rects"])] += 1
        if bt == "public" and inf["type"] == "house":
            inf.update({"type": "public", "template": "public",
                        "name": classify.NAMES_OSM["public"]})
            stats["house_as_public"] += 1
        if bt == "hall":
            stats["hall_fallback"] += 1
        if bt == "shed" and not inf.get("shed"):
            stats["shed_fallback"] += 1

    for inf in todo:
        is_start = inf is start_info
        rd = nearest_road_dir(roads_for_dir, *inf["c"])
        if is_purpose(inf) and not inf.get("entrance"):
            rd = parking_dir(P["areas"], *inf["c"]) or rd
        c = plan_cand(inf, rd, is_start)
        if c is not None:
            cands.append(c)
    # ---- Masken (Startgebaeude zuerst); Ueberlappung/Rand -> massiv
    owner = {}
    accepted = []

    def try_place(c):
        """Maske des Kandidaten gegen Rand und Besitzer; (tiles, clash) oder None (Rand)."""
        fr = c.fr
        cs = [FR.to_world(fr, x, y) for x, y in ((0, 0), (fr["width"], 0),
                                                 (fr["width"], fr["height"]), (0, fr["height"]))]
        if min(p[0] for p in cs) < 2 or min(p[1] for p in cs) < 2                 or max(p[0] for p in cs) > SIZE - 3 or max(p[1] for p in cs) > SIZE - 3:
            return None
        tiles = FR.mask_tiles(fr, SIZE)
        return tiles, sum(1 for t in tiles if t in owner)

    for c in cands:
        pl = try_place(c)
        if pl is None and is_purpose(c.info):
            c2 = plan_cand(c.info, c.rd, False, 0, APRON, _OutOfGrid())
            pl2 = try_place(c2) if c2 is not None else None
            if pl2 is not None:
                c.info.pop("fail", None)
                c, pl = c2, pl2
                stats["rand_clipped"] += 1
        if pl is None:
            c.info["fail"] = "rand"
            continue
        tiles, clash = pl
        if clash > MASK_OVERLAP_MAX and not c.start:
            # Ueberlappung aufloesen: kleinerer Vorplatz, dann Rechteck rundum schrumpfen
            for (shrink, apron) in ((0, 2), (0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (-1, 2), (-1, 0)):
                c2 = plan_cand(c.info, c.rd, False, max(shrink, 0), apron, owner if shrink < 0 else None)
                pl2 = try_place(c2) if c2 is not None else None
                if pl2 is not None and pl2[1] <= MASK_OVERLAP_MAX:
                    c.info.pop("fail", None)
                    c, (tiles, clash) = c2, pl2
                    stats["overlap_resolved"] += 1
                    break
        if clash > MASK_OVERLAP_MAX:
            c.info["fail"] = "ueberlappung"
            if c.start:
                raise OsmWorldError("Maske des Startgebaeudes kollidiert")
            continue
        for t in tiles:
            owner.setdefault(t, id(c))
        c.tiles = [t for t in tiles if owner[t] == id(c)]
        accepted.append(c)
    # massive/offene/gescheiterte Gebaeude malen (vor den Masken, diese gewinnen); teilweise
    # abgedeckte Gebaeude (nur ein Teil wurde Frame) bekommen den Rest als Dach
    acc = {id(c.info): c for c in accepted}
    for inf in infos:
        if inf["type"] == "carport":
            carport_paint(world, inf["poly"])
            stats["painted:carport"] += 1
        elif id(inf) not in acc:
            solid_paint(world, inf["poly"])
            stats["painted:solid"] += 1
        else:
            c = acc[id(inf)]
            cov = sum(r[2] * r[3] for r in c.geom["rects"]) * TILE_M * TILE_M / max(1e-6, inf["area"])
            if cov < 0.9:
                solid_paint(world, inf["poly"])
                stats["painted:partial_roof"] += 1
    names = FR.struct_names()
    code = names.index(FR.FRAME_STRUCT)
    for c in accepted:
        for (x, y) in c.tiles:
            world.struct[y * SIZE + x] = code
    # ---- Portale
    for c in accepted:
        c.clear = FR.frame_clear({"width": c.fr["width"], "height": c.fr["height"],
                                  "struct": bytes(c.fr["struct"])}, c.lb.objs)
        c.locals = local_portals(c.fr, c.lb, c.clear)
        if not c.locals:
            c.info["detail"] = "kein_lokaler_anker"
    wclear = world_clear(world, names)
    if start_info is None:
        # Zelle ohne Startgebaeude: Wurzeln = je ein Anker jeder Wegekomponente (>= 100 Punkte);
        # ohne Strasse in der Zelle zaehlen grosse zusammenhaengende Freiflaechen, sonst die groesste
        roots, main, comps, covered = [], bytearray(SIZE * SIZE), [], bytearray(SIZE * SIZE)
        for c in accepted:
            for lp in c.locals:
                anc = world_anchor_for(c.fr, lp, wclear)
                if anc is None or covered[anc[1] * SIZE + anc[0]]:
                    continue
                seen = nav.reach(wclear, SIZE, SIZE, [anc])
                covered = bytearray(a | b for a, b in zip(covered, seen))
                comps.append((anc, seen.count(1), road_score(world, seen)))
        roots = [a for a, _n, sc_ in comps if sc_ >= 100]             or [a for a, n, _s in comps if n >= 1500]             or ([max(comps, key=lambda t: t[1])[0]] if comps else [])
        if roots:
            main = nav.reach(wclear, SIZE, SIZE, roots)
        start_anchor = None
    else:
        first = accepted[0]
        assert first.start
        best = None
        for attempt in range(4):
            best = None
            for lp in first.locals:
                anc = world_anchor_for(first.fr, lp, wclear)
                if anc is None:
                    continue
                seen = nav.reach(wclear, SIZE, SIZE, [anc])
                sc = road_score(world, seen)
                if best is None or sc > best[0]:
                    best = (sc, lp, anc, seen)
            if best and best[0] >= 100:
                break
            ax, ay = best[2] if best else (int(first.fr["origin"][0]), int(first.fr["origin"][1]))
            carve(world, ax + 1, ay + 1, 14)
            wclear = world_clear(world, names)
        if best is None or best[0] < 100:
            raise OsmWorldError("Startgebaeude ist nicht an das Wegenetz angebunden")
        main, start_anchor = best[3], best[2]
        roots = [start_anchor]
    carves = 0
    for c in accepted:
        ok = []
        for lp in c.locals:
            anc = world_anchor_for(c.fr, lp, wclear, wide=True)
            if anc is None:
                c.info["detail"] = "kein_welt_anker"
                continue
            dpx, dpy = FR.to_world(c.fr, lp[0] + 1, lp[1] + 1)
            if math.hypot(anc[0] - (dpx - 1), anc[1] - (dpy - 1)) > PATH_MIN and carve_line(
                    world, (dpx - 1, dpy - 1), anc):
                wclear = world_clear(world, names)
                main = nav.reach(wclear, SIZE, SIZE, roots)
                stats["door_paths"] += 1
            if not main[anc[1] * SIZE + anc[0]] and carves < 80:
                carves += 1
                if carve(world, anc[0] + 1, anc[1] + 1, 14):
                    wclear = world_clear(world, names)
                    main = nav.reach(wclear, SIZE, SIZE, roots)
                    stats["carved_gaps"] += 1
            if main[anc[1] * SIZE + anc[0]]:
                ok.append((lp, anc))
        c.ok = ok
    final = []
    for c in accepted:
        ok = [(lp, a) for (lp, a) in c.ok if main[a[1] * SIZE + a[0]]]
        if not ok and is_purpose(c.info):
            # Portal-Rueckfall (#105): Weg von der Tuer zur Hauptkomponente schneiden (Dach-Rest,
            # Zaun, Hecke), sonst Anker vor der Tuer auch ohne Anschluss - nie verwerfen
            stats["portal_fallback"] += 1
            lps = c.locals or [(c.fr["width"] // 2, c.fr["height"] - 2)]
            for lp in lps[:2]:
                dpx, dpy = FR.to_world(c.fr, lp[0] + 1, lp[1] + 1)
                tgt = nearest_main(main, dpx, dpy)
                if tgt is not None and carve_access(world, (dpx - 1, dpy - 1), tgt):
                    wclear = world_clear(world, names)
                    main = nav.reach(wclear, SIZE, SIZE, roots)
                    stats["access_carved"] += 1
                anc = world_anchor_for(c.fr, lp, wclear, wide=True)
                if anc is not None and main[anc[1] * SIZE + anc[0]]:
                    ok.append((lp, anc))
                    break
            if not ok:
                lp = lps[0]
                dpx, dpy = FR.to_world(c.fr, lp[0] + 1, lp[1] + 1)
                anc = world_anchor_for(c.fr, lp, wclear, wide=True) or (
                    max(1, min(SIZE - 2, int(dpx))), max(1, min(SIZE - 2, int(dpy))))
                ok.append((lp, anc))
                c.info["detail"] = "portal_ohne_anschluss"
                stats["portal_unconnected"] += 1
        if not ok:
            c.info["fail"] = "kein_portal"
            c.info.setdefault("detail", "nicht_verbunden")
            for (x, y) in c.tiles:
                world.struct[y * SIZE + x] = 0
            solid_paint(world, c.info["poly"])
            stats["painted:solid"] += 1
            continue
        c.ok = ok
        final.append(c)
    # ---- ids vergeben, Welt-Listen fuellen
    for fid, c in enumerate(final):
        c.fr["id"] = fid
        c.fr["portals"] = [{"id": k, "frame": fid, "local": [lp[0], lp[1]], "world": [a[0], a[1]]}
                           for k, (lp, a) in enumerate(c.ok)]
        world.frames.append(c.fr)
        _stamp_frame(world, c, fid, stats)
    sc = next((c for c in final if c.start), None) if start_info is not None else None
    stats["frames"] = len(final)
    stats["portals"] = sum(len(c.fr["portals"]) for c in final)
    for c in final:
        count_cand(c)
        stats[f"frame:{c.info['type']}"] += 1
        if c.geom["shape"] != "rect":
            stats[f"frame_shape:{c.geom['shape']}"] += 1
    for inf in infos:
        if inf.get("fail"):
            stats[f"dropped:{inf['fail']}"] += 1
            if is_purpose(inf):
                stats["dropped_purpose"] += 1
                LOG.warning("Zweck-Gebaeude verworfen: Typ=%s Flaeche=%d m2 Grund=%s (%s)",
                            inf["type"], round(inf["area"]), inf["fail"], inf.get("detail", ""))
    world.player_start_frame = sc.fr["id"] if sc is not None else None
    world.roads, world.plots = [], []
    world.meta["network"] = {"source": "osm", "frames": len(final),
                             "portals": stats["portals"]}
    # ---- Stockwerke/Keller/Treppenhaeuser (#83): building:levels uebernehmen, sonst schaetzen
    from .. import levels as LV
    lv = LV.add_levels(world, seed, {b["id"]: b["levels"] for b in world.buildings
                                     if b.get("levels")})
    for k, v in lv.items():
        stats[f"levels:{k}"] = v
    sbld = world.buildings[world.start_building] if start_info is not None else {}
    if sbld.get("flats"):                     # Mehrfamilienhaus: Spieler wohnt in einer Wohnung
        LV.choose_start_flat(world, sbld, seed, start_level)
    if report is not None:
        report.extend(_building_report(infos, final, half))
    if cellmode:
        hexl = [(x - ox, y - oy) for x, y in cell["hex"]]
        wsrc = WATER.collect(P["water"], _tile, lambda x, y: geo.point_in_poly(x, y, hexl), SIZE)
    else:
        wsrc = WATER.collect(P["water"], _tile, lambda x, y: abs(x) <= half and abs(y) <= half,
                             SIZE)
    for s in wsrc:                          # Wasserquellen (#85): Darstellung als freie Objekte
        stats[f"water:{s['type']}"] += 1
        ot = WATER.object_type(s)
        if ot:
            sz = WATER.OBJECT_TILES[ot]
            world.add_object(ot, s["x"] - sz // 2, s["y"] - sz // 2, sz, sz, blocks=False)
    if cellmode:                            # Fahrzeuge (#93): Strassenrand, Parkplaetze, Hoefe, Baustellen
        hexmask = bytearray(SIZE * SIZE)
        fill_poly(hexmask, hexl, 1)
        gcodes = dict(G)
        gcodes["_solid"] = {G["floor"], G["canopy"], G["carport"], ROOF, ROOF + 1}
        vroads = [{"id": r["id"], "pts": r["pts"], "tags": r["tags"],
                   "width": _width(r["tags"], ROAD_CLASSES[r["tags"]["highway"]][0], 2.5, 14.0)}
                  for r in P["roads"]
                  if r["tags"].get("highway") in ROAD_CLASSES and not _is_tunnel(r["tags"])
                  and r["tags"].get("area") != "yes"
                  and r["tags"].get("highway") not in ("motorway", "motorway_link")]
        VEH.place_all(world, SIZE, C0, hexmask, gcodes, vroads, P["areas"], P["pois"],
                      P["entrances"], infos, lambda x, y: landuse_at(P, x, y),
                      f"{seed}", stats)
    data = g.export(world)
    data["source"] = "osm"
    data["water_sources"] = wsrc
    bid_of = {b["osm"]: b["id"] for b in world.buildings if "osm" in b}
    if cellmode:
        hpoly = [_tile(x, y) for x, y in hexl]
        in_cell = lambda tx, ty: geo.point_in_poly(tx, ty, hpoly)  # noqa: E731
    else:
        in_cell = lambda tx, ty: 0 <= tx < SIZE and 0 <= ty < SIZE  # noqa: E731
    data["pv"] = PV.collect(
        P["pv"], infos, lambda inf: bid_of.get(inf.get("osm_key")), _tile, in_cell, f"{seed}")
    chg = CHG.collect(P["pois"], infos, lambda inf: bid_of.get(inf.get("osm_key")), _tile, in_cell)
    if chg:                                 # Ladepunkte (#104); Schluessel nur bei Bedarf -> Export sonst unveraendert
        data["chargers"] = chg
    data["legend"]["ground"] = list(g.GROUND) + ["roof"] + (["void"] if cellmode else [])
    data["osm_stats"] = {k: int(v) for k, v in sorted(stats.items())}
    return data


def _building_report(infos, final, half):
    """Je Gebaeude ein Diagnose-Eintrag (nur Zahlen/Gruende, keine Koordinaten): fuer
    ``diagnose.py`` und Tests."""
    got = {id(c.info): c for c in final}
    out = []
    for inf in infos:
        c = got.get(id(inf))
        full = all(abs(x) <= half - EDGE_M and abs(y) <= half - EDGE_M for x, y in inf["poly"])
        area_t = inf["area"] / (TILE_M * TILE_M)
        if inf["type"] == "carport":
            status, why = "open", "carport"
        elif c is not None:
            cov = sum(r[2] * r[3] for r in c.geom["rects"]) / max(1.0, area_t)
            status, why = ("enterable", "") if cov >= 0.6 else ("partial", f"cov={cov:.2f}")
        elif inf["type"] == "solid":
            status, why = "solid", f"klassifiziert:{inf['reason']}"
        elif not inf["inside"]:
            status, why = "solid", "ausserhalb"
        else:
            status, why = "solid", (inf.get("fail") or "unbekannt") + (
                ":" + inf["detail"] if inf.get("detail") else "")
        out.append({"idx": inf["idx"], "osm_id": inf["osm_id"], "type": inf["type"],
                    "area_m2": round(inf["area"], 1), "fully_inside": full, "status": status,
                    "reason": why})
    return out


def _start_ok(lb):
    types = {r["type"] for r in lb.rooms}
    return {"schlafzimmer", "bad", "kueche", "wohnzimmer"} <= types


def _stamp_frame(world, c, fid, stats):
    """Teil-Grundriss in die Welt-Listen eintragen (lokale Koordinaten, ``frame`` = fid)."""
    lb, inf, geom = c.lb, c.info, c.geom
    bid = len(world.buildings)
    gid = []
    for r in lb.rooms:
        gid.append(len(world.rooms))
        world.rooms.append({"id": len(world.rooms), "building": bid, "name": r["name"],
                            "type": r["type"], "rects": [[x0, y0, x1 - x0, y1 - y0]
                                                         for (x0, y0, x1, y1) in r["rects"]],
                            "frame": fid})
    for o in lb.objs:
        r = lb.room[o["y"] * lb.w + o["x"]]
        oid = world.add_object(o["type"], o["x"], o["y"], o["w"], o["h"], bid,
                               gid[r] if r >= 0 else -1, o["loot_tag"], o["contents"], o["blocks"])
        world.objects[oid]["frame"] = fid
    for x, y, items in lb.loose:
        world.loose.append({"x": x, "y": y, "items": items, "frame": fid})
    doors = [[x, y, w, h, k] for (x, y, w, h, k) in lb.doors]
    if c.start:
        w_, h_ = c.fr["width"], c.fr["height"]
        seen = nav.reach(c.clear, w_, h_,
                         nav.anchors_touching(c.clear, w_, h_, tuple(lb.doors[0][:4])))
        bed = getattr(lb, "_bedroom", None)
        if bed is None:
            bed = 0
        cand = [i for i in range(w_ * h_) if seen[i] and _room_of_anchor(lb, i, w_) == bed]
        if not cand:
            cand = [i for i in range(w_ * h_) if seen[i] and _room_of_anchor(lb, i, w_) >= 0]
        i = world._rng.choice(cand)
        ly, lx = divmod(i, w_)
        world.player_start = [lx, ly]
        world.start_building = bid
    world.buildings.append({
        "id": bid, "type": inf["type"], "name": inf["name"], "template": inf["template"],
        "plot": -1, "rect": [0, 0, geom["W"], geom["H"]], "facing": "S",
        "front_door": doors[0][:4], "doors": doors, "windows": lb.windows, "rooms": gid,
        "start": c.start, "frame": fid, "levels": inf.get("levels"),
        **({"units": inf["units"]} if len(inf.get("units") or ()) > 1 else {}),
        "roof_levels": inf.get("roof_levels"),
        **({"height_m": inf["height_m"]} if inf.get("height_m") else {}),
        **({"osm": inf["osm_key"]} if "osm_key" in inf else {})})


def _room_of_anchor(lb, i, w):
    """Raum-ID, wenn die 2x2-Figur am Anker i (Frame-Breite w) komplett in einem Raum steht."""
    y, x = divmod(i, w)
    if y + 1 >= lb.h or x + 1 >= lb.w:
        return -1
    j = y * lb.w + x
    r = lb.room[j]
    if r < 0 or lb.room[j + 1] != r or lb.room[j + lb.w] != r or lb.room[j + lb.w + 1] != r:
        return -1
    return r


def generate_osm(location, seed=42, cache_dir=None, log=None, extracts=None):
    """Lokation laden (geokodieren + Overpass, gecacht) und die Welt erzeugen."""
    from . import fetch
    if cache_dir is None:
        raise ValueError("cache_dir fehlt (z. B. local/osm_cache)")
    lat, lon, raw = fetch.load(location, cache_dir, extracts=extracts)
    return generate_osm_from_raw(raw, lat, lon, float(location.get("radius_m", 200)), seed, log,
                                 location.get("start_level"))
