"""Zuordnung von Knoten-POIs zu Gebaeuden (#86), gemeinsam fuer Uebersichts-DB und Detail-Generator.

Regel: liegt der Punkt im Gebaeude-Polygon, gehoert er dem innersten (kleinsten) Gebaeude. Sonst
das naechste Gebaeude im Umkreis von ``RADIUS_M``; dabei werden Handels-/Gewerbegebaeude
(``building=retail/commercial/yes`` ...) vor sonstigen bevorzugt, Wohn-/Garagen-/Schuppen-Gebaeude
nehmen keine Nachbar-POIs auf. Gibt es nichts, bleibt der POI ein einzelner Punkt (``None``).
Ein Gebaeude kann mehrere POIs tragen (Einheiten/Etagen)."""
from __future__ import annotations

from . import classify, geo

RADIUS_M = 25.0
PREFERRED = {"retail", "commercial", "yes", "supermarket", "kiosk", "shop", "mall"}
NO_NEIGHBOUR = (classify.HOUSE_TAGS | classify.GARAGE_TAGS | classify.OPEN_TAGS
                | classify.SOLID_TAGS | classify.SHED_TAGS)


def pick(pt, cands):
    """``pt``: (x, y) in Metern; ``cands``: Liste ``(key, poly, btype, area)`` mit Polygon im
    selben Meter-System. Rueckgabe: ``key`` oder None."""
    x, y = pt
    inside = [(area, str(key), key) for key, poly, _bt, area in cands
              if geo.point_in_poly(x, y, poly)]
    if inside:
        return min(inside)[2]
    best = None
    for key, poly, bt, _area in cands:
        if bt in NO_NEIGHBOUR:
            continue
        d = geo.dist_point_poly(x, y, poly)
        if d <= RADIUS_M:
            rk = (0 if bt in PREFERRED else 1, d, str(key))
            if best is None or rk < best[0]:
                best = (rk, key)
    return best[1] if best else None
