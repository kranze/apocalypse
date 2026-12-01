"""Geometrie fuer die OSM-Weltquelle (#81): Projektion, umschliessendes Rechteck, Rasterisierung,
rechtwinklige Zerlegung. Reine Standardbibliothek; Koordinaten in Metern (x nach Osten,
y nach Sueden = Kachel-y) bzw. in Kacheln (lokal im Frame)."""
from __future__ import annotations

import math

R_EARTH = 6371000.0


def project(lat, lon, lat0, lon0):
    """lat/lon -> lokale Meter um (lat0, lon0); Norden oben (y = -Nord)."""
    x = math.radians(lon - lon0) * R_EARTH * math.cos(math.radians(lat0))
    y = -math.radians(lat - lat0) * R_EARTH
    return x, y


def poly_area(pts):
    s = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def centroid(pts):
    a = 0.0
    cx = cy = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        f = x1 * y2 - x2 * y1
        a += f
        cx += (x1 + x2) * f
        cy += (y1 + y2) * f
    if abs(a) < 1e-9:
        return sum(p[0] for p in pts) / n, sum(p[1] for p in pts) / n
    return cx / (3 * a), cy / (3 * a)


def point_in_poly(x, y, pts):
    inside = False
    n = len(pts)
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def dist_point_poly(x, y, pts):
    """Abstand eines Punktes zum Polygon (0 innen)."""
    if point_in_poly(x, y, pts):
        return 0.0
    best = 1e18
    n = len(pts)
    for i in range(n):
        best = min(best, dist_point_seg(x, y, pts[i], pts[(i + 1) % n]))
    return best


def dist_point_seg(x, y, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / l2))
    return math.hypot(x - (ax + t * dx), y - (ay + t * dy))


def convex_hull(points):
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lo = []
    for p in pts:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    up = []
    for p in reversed(pts):
        while len(up) >= 2 and cross(up[-2], up[-1], p) <= 0:
            up.pop()
        up.append(p)
    return lo[:-1] + up[:-1]


def to_local(pts, angle_deg):
    """Punkte in das um angle_deg gedrehte Koordinatensystem (u = lokal-x, v = lokal-y);
    dieselbe Konvention wie frames.to_local (ohne Verschiebung)."""
    a = math.radians(angle_deg)
    c, s = math.cos(a), math.sin(a)
    return [(c * x + s * y, -s * x + c * y) for x, y in pts]


def extents(pts, angle_deg):
    q = to_local(pts, angle_deg)
    us = [p[0] for p in q]
    vs = [p[1] for p in q]
    return min(us), max(us), min(vs), max(vs)


def min_area_angle(pts):
    """Winkel (Grad, [0,90)) des umschliessenden Rechtecks kleinster Flaeche."""
    hull = convex_hull([(round(x, 6), round(y, 6)) for x, y in pts])
    if len(hull) < 3:
        return 0.0
    best = None
    n = len(hull)
    for i in range(n):
        x1, y1 = hull[i]
        x2, y2 = hull[(i + 1) % n]
        ang = math.degrees(math.atan2(y2 - y1, x2 - x1))
        u0, u1, v0, v1 = extents(hull, ang)
        area = (u1 - u0) * (v1 - v0)
        a = ang % 90.0
        if best is None or area < best[0] - 1e-9:
            best = (area, a)
    return round(best[1], 4)


def rasterize(pts_tiles, w, h):
    """Maske (bytearray w*h): Kachel gesetzt, wenn ihr Mittelpunkt im Polygon (Kachel-Koord.) liegt."""
    mask = bytearray(w * h)
    n = len(pts_tiles)
    for y in range(h):
        yc = y + 0.5
        xs = []
        j = n - 1
        for i in range(n):
            xi, yi = pts_tiles[i]
            xj, yj = pts_tiles[j]
            if (yi > yc) != (yj > yc):
                xs.append((xj - xi) * (yc - yi) / (yj - yi) + xi)
            j = i
        xs.sort()
        for k in range(0, len(xs) - 1, 2):
            a = max(0, int(math.ceil(xs[k] - 0.5)))
            b = min(w, int(math.floor(xs[k + 1] - 0.5)) + 1)
            if b > a:
                mask[y * w + a:y * w + b] = b"\x01" * (b - a)
    return mask


def largest_rect(mask, w, h):
    """Groesstes achsenparalleles Rechteck aus gesetzten Kacheln: (x, y, rw, rh) oder None."""
    heights = [0] * w
    best = (0, 0, 0, 0, 0)
    for y in range(h):
        row = mask[y * w:(y + 1) * w]
        for x in range(w):
            heights[x] = heights[x] + 1 if row[x] else 0
        stack = []
        for x in range(w + 1):
            cur = heights[x] if x < w else 0
            start = x
            while stack and stack[-1][1] >= cur:
                sx, sh = stack.pop()
                area = sh * (x - sx)
                if area > best[0]:
                    best = (area, sx, y - sh + 1, x - sx, sh)
                start = sx
            stack.append((start, cur))
    if best[0] == 0:
        return None
    return best[1:]


def rect_cover(mask, w, h, max_rects=3, min_side=8):
    """Greedy: wiederholt das groesste Rechteck entnehmen. Rueckgabe (rects, abgedeckter Anteil)."""
    rem = bytearray(mask)
    total = sum(mask) or 1
    rects = []
    got = 0
    for _ in range(max_rects):
        r = largest_rect(rem, w, h)
        if r is None or r[2] < min_side or r[3] < min_side:
            break
        x, y, rw, rh = r
        for yy in range(y, y + rh):
            rem[yy * w + x:yy * w + x + rw] = bytes(rw)
        rects.append(r)
        got += rw * rh
    return rects, got / total


def polyline_tiles(pts_m, width_m, tile_m, c0, clip=None):
    """Kacheln (x, y) entlang einer Polylinie (Meter) mit Breite; c0 = Kachel des Ursprungs.
    ``clip`` (Rastergroesse): Abtastpunkte weit ausserhalb des Rasters werden ausgelassen (Kacheln
    innerhalb bleiben gleich, ausserhalb fehlen sie)."""
    out = set()
    r = max(0.5, width_m / 2.0 / tile_m)
    for (x1, y1), (x2, y2) in zip(pts_m, pts_m[1:]):
        L = math.hypot(x2 - x1, y2 - y1)
        n = max(1, int(L / tile_m / max(0.5, r * 0.5)))
        for k in range(n + 1):
            t = k / n
            cx = c0 + (x1 + (x2 - x1) * t) / tile_m
            cy = c0 + (y1 + (y2 - y1) * t) / tile_m
            ri = int(math.ceil(r))
            if clip is not None and (cx < -ri or cy < -ri or cx > clip + ri or cy > clip + ri):
                continue
            for dy in range(-ri, ri + 1):
                for dx in range(-ri, ri + 1):
                    if dx * dx + dy * dy <= r * r + 0.25:
                        out.add((int(math.floor(cx)) + dx, int(math.floor(cy)) + dy))
    return out
