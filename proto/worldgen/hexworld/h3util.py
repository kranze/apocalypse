"""H3-Hilfen (h3 v4): Koordinate <-> Zelle, Nachbarn, Ringe, Distanz, Zellumriss in lokalen Metern.

Stufe 10 (~66 m Kantenlaenge, ~15.000 m2) ist die Detail-Stufe, 9 und 8 dienen der Uebersicht
und Reiseplanung. Zellen sind Hex-Strings (h3-Standard)."""
from __future__ import annotations

import math

import h3

from ..osmworld import geo

RES_DETAIL = 10
RES_NEAR = 9
RES_OVERVIEW = 8


def cell_at(lat, lon, res=RES_DETAIL):
    return h3.latlng_to_cell(lat, lon, res)


def cell_center(cell):
    """(lat, lon) des Zellmittelpunkts."""
    return h3.cell_to_latlng(cell)


def cell_edge_m(res=RES_DETAIL):
    return h3.average_hexagon_edge_length(res, unit="m")


def neighbors(cell):
    """Die direkten Nachbarn (6, bei Pentagonen 5), ohne die Zelle selbst."""
    return sorted(h3.grid_ring(cell, 1))


def ring(cell, k):
    """Zellen im Abstand genau k Schritten."""
    return sorted(h3.grid_ring(cell, k))


def disk(cell, k):
    """Zelle plus alle bis k Schritte entfernten."""
    return sorted(h3.grid_disk(cell, k))


def grid_distance(a, b):
    """Anzahl Schritte zwischen zwei Zellen gleicher Stufe."""
    return h3.grid_distance(a, b)


def parent(cell, res):
    return h3.cell_to_parent(cell, res)


def children(cell, res):
    return sorted(h3.cell_to_children(cell, res))


def resolution(cell):
    return h3.get_resolution(cell)


def cell_polygon_m(cell, lat0, lon0):
    """Zellumriss als Liste (x, y) in lokalen Metern (x Ost, y Sued) um (lat0, lon0)."""
    return [geo.project(la, lo, lat0, lon0) for la, lo in h3.cell_to_boundary(cell)]


def distance_m(lat1, lon1, lat2, lon2):
    """Grosskreisabstand (Haversine) in Metern."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * geo.R_EARTH * math.asin(min(1.0, math.sqrt(a)))


def sample_segment(a, b, step_m=20.0):
    """Punkte (lat, lon) entlang a->b, hoechstens step_m auseinander (inkl. beider Enden)."""
    d = distance_m(a[0], a[1], b[0], b[1])
    n = max(1, int(math.ceil(d / step_m)))
    return [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)]


def path_cells(pts, res, step_m=20.0, closed=False):
    """Menge der Zellen, die eine Polylinie beruehrt (Abtastung alle step_m)."""
    out = set()
    seq = list(pts) + ([pts[0]] if closed and pts else [])
    if len(seq) == 1:
        out.add(h3.latlng_to_cell(seq[0][0], seq[0][1], res))
    for a, b in zip(seq, seq[1:]):
        for la, lo in sample_segment(a, b, step_m):
            out.add(h3.latlng_to_cell(la, lo, res))
    return out


def polygon_cells(ring_latlon, res):
    """Zellen, die ein Polygon beruehren: Rand (abgetastet) plus Innenraum (Zellmittelpunkte darin)."""
    out = path_cells(ring_latlon, res, closed=True)
    if len(ring_latlon) >= 3:
        try:
            out.update(h3.polygon_to_cells(h3.LatLngPoly(list(ring_latlon)), res))
        except Exception:  # noqa: BLE001 (entartete Polygone: Rand genuegt)
            pass
    return out
