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
from collections import Counter

from .. import frames as FR
from .. import generator as g
from .. import nav
from ..data import TILE_M
from . import classify, geo, layouts, parse

SIZE = g.SIZE
C0 = SIZE // 2
APRON = 4                      # Kacheln Vorplatz an der Strassenseite (Portal-Zone)
MAX_HOP = 10
MASK_OVERLAP_MAX = 160         # so viele Kacheln darf eine Maske in eine fruehere ragen
G, S = g.G, g.S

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

def paint_outside(world, P, rng, stats):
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
            tiles = geo.polyline_tiles(r["pts"], asph + 2 * walk, TILE_M, C0)
            paint_tiles(gr, tiles, G["sidewalk"], only={G["grass"], G["park_grass"], G["lot"]})
    for r in paths:
        t = r["tags"]
        w = _width(t, PATH_CLASSES[t["highway"]], 0.8, 6.0)
        code = G["sidewalk"] if t.get("footway") in ("sidewalk", "crossing") else G["path"]
        paint_tiles(gr, geo.polyline_tiles(r["pts"], w, TILE_M, C0), code,
                    only={G["grass"], G["park_grass"], G["lot"], G["sidewalk"]})
    for r in sorted(roads, key=lambda r: _width(r["tags"], ROAD_CLASSES[r["tags"]["highway"]][0])):
        t = r["tags"]
        asph = _width(t, ROAD_CLASSES[t["highway"]][0], 2.5, 14.0)
        code = G["driveway"] if t.get("service") == "driveway" else G["asphalt"]
        paint_tiles(gr, geo.polyline_tiles(r["pts"], asph, TILE_M, C0), code,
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
        for (x, y) in geo.polyline_tiles(b["pts"], 0.3 if FENCE_TAGS[k] == 1 else 0.5, TILE_M, C0):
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
                if st[i] or gr[i] not in free:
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
        x = min(xs)
        while x < max(xs):
            y = min(ys)
            while y < max(ys):
                jx, jy = rng.uniform(-2.5, 2.5), rng.uniform(-2.5, 2.5)
                if geo.point_in_poly(x + jx, y + jy, pts) and rng.random() < 0.45:
                    stats["tree:field"] += tree(*_tile(x + jx, y + jy))
                y += 5.0
            x += 5.0
    # Baenke
    for p in P["pois"]:
        if p["tags"].get("amenity") == "bench":
            cx, cy = _tile(*p["pt"])
            x, y = int(round(cx)) - 3, int(round(cy)) - 1
            if 0 <= x and x + 7 <= SIZE and 0 <= y and y + 2 <= SIZE \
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


# --------------------------------------------------------------------------- Gebaeude

class Cand:
    """Ein Gebaeude auf dem Weg zum Frame."""
    pass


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
    """Jedem POI das naechste Gebaeude (im Gebaeude oder <= 10 m) zuordnen."""
    by = {}
    for p in P["pois"]:
        t = p["tags"]
        if "shop" not in t and t.get("amenity") not in classify.OTHER_AMENITY_SHOP:
            continue
        best = None
        for i, b in enumerate(P["buildings"]):
            d = geo.dist_point_poly(p["pt"][0], p["pt"][1], b["poly"])
            if d <= 10.0 and (best is None or d < best[0]):
                best = (d, i)
        if best:
            by.setdefault(best[1], []).append(t)
    return by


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


def plan_geometry(poly, road_dir, rng_shape_min=10):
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
    return {"angle": a, "u0": u0, "v0": v0, "W": W, "H": H, "mask": mask, "rects": rects,
            "shape": shape, "fill": fill}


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


def frame_origin(geom):
    a = geom["angle"]
    c, s = FR.rot_cs(a)
    u, v = geom["u0"] / TILE_M, geom["v0"] / TILE_M
    return [round(C0 + c * u - s * v, 4), round(C0 + s * u + c * v, 4)]


def solid_paint(world, poly):
    fill_poly(world.ground, poly, G["floor"])
    fill_poly(world.struct, poly, g.S_WALL)


def carport_paint(world, poly):
    fill_poly(world.ground, poly, G["carport"])


def make_layout(rng, info, geom, start, remains):
    """Innenraum fuer die geplante Geometrie. Rueckgabe (lb, btype, notes) oder None (massiv)."""
    btype, tpl = info["type"], info["template"]
    rects = geom["rects"]
    W, H = geom["W"], geom["H"]
    notes = []

    def attempt(bt, tp, rs, w, h):
        if len(rs) > 1:
            return layouts.build_composite(rng, bt, tp, rs, w, h, start, remains)
        return layouts.build_rect(rng, bt, tp, rs[0][2], rs[0][3], start, remains)

    chain = [(btype, tpl)]
    if btype == "house":
        chain += [("public", "public")]
    elif btype in ("public", "kiosk", "supermarket") or btype in g.SHOP or btype in g.IND:
        chain += [("hall", "hall")]
    for (bt, tp) in chain:
        try:
            return attempt(bt, tp, rects, W, H), bt, notes
        except (layouts.LayoutError, ValueError, RuntimeError, IndexError):
            notes.append(f"layout_failed:{bt}")
            if len(rects) > 1:                                   # Rueckfall: nur Hauptrechteck
                big = max(rects, key=lambda r: r[2] * r[3])
                try:
                    lb = layouts.build_rect(rng, bt, tp, big[2], big[3], start, remains)
                    geom["rects"] = [(0, 0, big[2], big[3])]
                    geom["shape"] = "fallback"
                    geom["u0"] += big[0] * TILE_M
                    geom["v0"] += big[1] * TILE_M
                    geom["W"], geom["H"] = big[2], big[3]
                    return lb, bt, notes
                except (layouts.LayoutError, ValueError, RuntimeError, IndexError):
                    pass
    return None


def frame_arrays(lb, geom):
    W, H = geom["W"], geom["H"]
    fh = H + APRON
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


def world_anchor_for(fr, local, wclear):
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
    return (best[1], best[2]) if best else None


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

def generate_osm_from_raw(raw, lat, lon, radius_m=200, seed=42, log=None, start_level=None):
    """Welt-Dict (Export-Format des Generators) aus Overpass-Roh-JSON. (lat, lon) = geokodierter
    Startpunkt (nur Bezugspunkt der Projektion; wird nicht exportiert)."""
    stats = Counter()
    P = parse.parse(raw, lat, lon)
    stats["holes_ignored"] = P["stats"]["holes_ignored"]
    stats["open_buildings"] = P["stats"]["open_buildings"]
    rng = random.Random(f"{seed}|osm|layout")
    if not P["buildings"]:
        raise OsmWorldError("keine Gebaeude im Ausschnitt")
    # ---- Gebaeude klassifizieren (Geometrie je Gebaeude)
    pois_by = assign_pois(P)
    infos = []
    for i, b in enumerate(P["buildings"]):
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
                     "roof_levels": classify.parse_levels({"levels": b["tags"].get("roof:levels")})})
        infos.append(info)
    # ---- Startgebaeude
    def hosts_house(inf):
        return inf["area"] >= classify.MIN_HOUSE_AREA and inf["short"] >= classify.MIN_HOUSE_SIDE
    order = sorted(infos, key=lambda inf: (0 if geo.point_in_poly(0.0, 0.0, inf["poly"]) else 1,
                                           geo.dist_point_poly(0.0, 0.0, inf["poly"]),
                                           inf["osm_id"]))
    start_info = None
    for inf in order:
        if hosts_house(inf) and (inf["type"] == "house" or
                                 geo.point_in_poly(0.0, 0.0, inf["poly"])):
            start_info = inf
            break
    if start_info is None:
        raise OsmWorldError("kein geeignetes Wohnhaus als Startgebaeude")
    if start_info["type"] != "house":
        stats["start_override"] += 1
        start_info.update({"type": "house", "name": classify.NAMES_OSM["house"],
                           "template": classify.house_template(start_info["tags"],
                                                               start_info["area"],
                                                               start_info["short"],
                                                               start_info["levels"])})
    if start_info is not order[0]:
        stats["start_not_containing"] += 1
    # ---- Welt um das Startgebaeude zentrieren
    ox, oy = start_info["c"]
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
    for p in P["pois"]:
        p["pt"] = (p["pt"][0] - ox, p["pt"][1] - oy)
    half = radius_m / 2.0
    # ---- Welt
    world = g.World(seed)
    world._rng = random.Random(f"{seed}|osm|start")
    paint_outside(world, P, random.Random(f"{seed}|osm|outside"), stats)
    for inf in infos:                       # nur Gebaeude mit Schwerpunkt im Gebiet bekommen Frames
        inf["inside"] = abs(inf["c"][0]) <= half - 3 and abs(inf["c"][1]) <= half - 3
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
                  key=lambda i: (0 if i is start_info else 1, -i["area"], i["osm_id"]))
    for inf in todo:
        is_start = inf is start_info
        rd = nearest_road_dir(roads_for_dir, *inf["c"])
        geom = plan_geometry(inf["poly"], rd)
        stats[f"shape:{geom['shape']}"] += 1
        if geom["shape"] == "none":
            inf["fail"] = "keine_zerlegung"
            continue
        if geom["shape"] != "rect":
            geom = crop_rects(geom) if geom["shape"] != "rect" else geom
        res = make_layout(rng, inf, geom, is_start, remains.get(inf["idx"], 0))
        if res is None:
            inf["fail"] = "layout"
            continue
        lb, bt, notes = res
        if is_start and not _start_ok(lb):
            raise OsmWorldError("Startgebaeude zu klein fuer ein Haus mit Schlafzimmer/Bad/Kueche")
        if geom["shape"] == "composite":
            stats["composite_rects:%d" % len(geom["rects"])] += 1
        if bt == "public" and inf["type"] == "house":
            inf.update({"type": "public", "template": "public",
                        "name": classify.NAMES_OSM["public"]})
            stats["house_as_public"] += 1
        if bt == "hall":
            stats["hall_fallback"] += 1
        c = Cand()
        c.info, c.geom, c.lb, c.start = inf, geom, lb, is_start
        ground, struct, fh = frame_arrays(lb, geom)
        c.fr = {"id": -1, "kind": "building", "plot": -1, "angle": float(geom["angle"]),
                "origin": frame_origin(geom), "width": geom["W"], "height": fh,
                "ground": ground, "struct": struct, "portals": []}
        cands.append(c)
    # ---- Masken (Startgebaeude zuerst); Ueberlappung/Rand -> massiv
    owner = {}
    accepted = []
    for c in cands:
        fr = c.fr
        cs = [FR.to_world(fr, x, y) for x, y in ((0, 0), (fr["width"], 0),
                                                 (fr["width"], fr["height"]), (0, fr["height"]))]
        if min(p[0] for p in cs) < 2 or min(p[1] for p in cs) < 2 \
                or max(p[0] for p in cs) > SIZE - 3 or max(p[1] for p in cs) > SIZE - 3:
            c.info["fail"] = "rand"
            continue
        tiles = FR.mask_tiles(fr, SIZE)
        clash = sum(1 for t in tiles if t in owner)
        if clash > MASK_OVERLAP_MAX:
            c.info["fail"] = "ueberlappung"
            if c.start:
                raise OsmWorldError("Maske des Startgebaeudes kollidiert")
            continue
        for t in tiles:
            owner.setdefault(t, id(c))
        c.tiles = [t for t in tiles if owner[t] == id(c)]
        accepted.append(c)
    # massive/offene/gescheiterte Gebaeude malen (vor den Masken, diese gewinnen)
    acc_infos = {id(c.info) for c in accepted}
    for inf in infos:
        if inf["type"] == "carport":
            carport_paint(world, inf["poly"])
            stats["painted:carport"] += 1
        elif id(inf) not in acc_infos:
            solid_paint(world, inf["poly"])
            stats["painted:solid"] += 1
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
    wclear = world_clear(world, names)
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
    carves = 0
    for c in accepted:
        ok = []
        for lp in c.locals:
            anc = world_anchor_for(c.fr, lp, wclear)
            if anc is None:
                continue
            if not main[anc[1] * SIZE + anc[0]] and carves < 25:
                carves += 1
                if carve(world, anc[0] + 1, anc[1] + 1, 14):
                    wclear = world_clear(world, names)
                    main = nav.reach(wclear, SIZE, SIZE, [start_anchor])
                    stats["carved_gaps"] += 1
            if main[anc[1] * SIZE + anc[0]]:
                ok.append((lp, anc))
        c.ok = ok
    final = []
    for c in accepted:
        ok = [(lp, a) for (lp, a) in c.ok if main[a[1] * SIZE + a[0]]]
        if not ok:
            c.info["fail"] = "kein_portal"
            for (x, y) in c.tiles:
                world.struct[y * SIZE + x] = 0
            solid_paint(world, c.info["poly"])
            stats["painted:solid"] += 1
            continue
        c.ok = ok
        final.append(c)
    # Supermarkt/Apotheke muessen unter den Frames existieren (die Sim erwartet sie)
    ensure_required_types([c.info for c in final], start_info, stats)
    # ---- ids vergeben, Welt-Listen fuellen
    for fid, c in enumerate(final):
        c.fr["id"] = fid
        c.fr["portals"] = [{"id": k, "frame": fid, "local": [lp[0], lp[1]], "world": [a[0], a[1]]}
                           for k, (lp, a) in enumerate(c.ok)]
        world.frames.append(c.fr)
        _stamp_frame(world, c, fid, stats)
    sc = next(c for c in final if c.start)
    stats["frames"] = len(final)
    stats["portals"] = sum(len(c.fr["portals"]) for c in final)
    for c in final:
        stats[f"frame:{c.info['type']}"] += 1
        if c.geom["shape"] != "rect":
            stats[f"frame_shape:{c.geom['shape']}"] += 1
    for inf in infos:
        if inf.get("fail"):
            stats[f"dropped:{inf['fail']}"] += 1
    world.player_start_frame = sc.fr["id"]
    world.roads, world.plots = [], []
    world.meta["network"] = {"source": "osm", "frames": len(final),
                             "portals": stats["portals"]}
    # ---- Stockwerke/Keller/Treppenhaeuser (#83): building:levels uebernehmen, sonst schaetzen
    from .. import levels as LV
    lv = LV.add_levels(world, seed, {b["id"]: b["levels"] for b in world.buildings
                                     if b.get("levels")})
    for k, v in lv.items():
        stats[f"levels:{k}"] = v
    sbld = world.buildings[world.start_building]
    if sbld.get("flats"):                     # Mehrfamilienhaus: Spieler wohnt in einer Wohnung
        LV.choose_start_flat(world, sbld, seed, start_level)
    data = g.export(world)
    data["source"] = "osm"
    data["osm_stats"] = {k: int(v) for k, v in sorted(stats.items())}
    return data


def _start_ok(lb):
    types = {r["type"] for r in lb.rooms}
    return {"schlafzimmer", "bad", "kueche", "wohnzimmer"} <= types


def ensure_required_types(infos, start_info, stats):
    """Die Sim braucht mind. einen Supermarkt und eine Apotheke. Fehlen sie im Ausschnitt, werden
    die groessten geeigneten Nicht-Wohngebaeude umgewidmet (protokolliert)."""
    for want, order in (("supermarket", ("supermarket", "kiosk", "warehouse", "public", "metal_works",
                                         "bakery", "hardware", "electronics_shop", "flower_shop")),
                        ("pharmacy", ("pharmacy", "kiosk", "bakery", "flower_shop", "hardware",
                                      "electronics_shop", "public", "warehouse", "metal_works"))):
        if any(i["inside"] and i["type"] == want for i in infos):
            continue
        pool = [i for i in infos if i["inside"] and i is not start_info
                and i["type"] in order and i["area"] >= classify.MIN_SHOP_AREA
                and i["short"] >= classify.MIN_SHOP_SIDE]
        if not pool:
            pool = [i for i in infos if i["inside"] and i is not start_info
                    and i["type"] == "house" and i["area"] >= 60]
        if not pool:
            raise OsmWorldError(f"kein Gebaeude fuer Rolle {want}")
        pool.sort(key=lambda i: (order.index(i["type"]) if i["type"] in order else 99,
                                 -i["area"], i["osm_id"]))
        pick = pool[0]
        pick.update({"type": want, "template": want, "name": classify.NAMES_OSM[want]})
        stats[f"role_reassigned:{want}"] += 1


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
        "roof_levels": inf.get("roof_levels")})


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


def generate_osm(location, seed=42, cache_dir=None, log=None):
    """Lokation laden (geokodieren + Overpass, gecacht) und die Welt erzeugen."""
    from . import fetch
    if cache_dir is None:
        raise ValueError("cache_dir fehlt (z. B. local/osm_cache)")
    lat, lon, raw = fetch.load(location, cache_dir)
    return generate_osm_from_raw(raw, lat, lon, float(location.get("radius_m", 200)), seed, log,
                                 location.get("start_level"))
