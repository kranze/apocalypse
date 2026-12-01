"""Erzeugt ``synthetic_osm.json``: ein ERFUNDENER Overpass-Ausschnitt (keine echten Daten, #81).

Erfundener Bezugspunkt (mitten in der Wueste, keine reale Adresse). Gebaeude als gedrehte
Rechtecke, ein L-Grundriss, ein Dreieck (unregelmaessig), Laden, Apotheke, Garagen, Betrieb,
drei Strassen, Zaun, Baeume. Aufruf: python tests/fixtures/make_osm_fixture.py"""
from __future__ import annotations

import json
import math
from pathlib import Path

LAT0, LON0 = 12.3456, 23.4567
R = 6371000.0


def ll(x, y):
    return {"lat": LAT0 - math.degrees(y / R),
            "lon": LON0 + math.degrees(x / (R * math.cos(math.radians(LAT0))))}


def rect(cx, cy, w, h, ang):
    a = math.radians(ang)
    c, s = math.cos(a), math.sin(a)
    pts = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
    return [(cx + c * x - s * y, cy + s * x + c * y) for x, y in pts]


def way(i, pts, tags, closed=False):
    pts = list(pts) + ([pts[0]] if closed else [])
    return {"type": "way", "id": i, "tags": tags, "geometry": [ll(x, y) for x, y in pts]}


def build():
    els = []
    n = [1000]

    def nid():
        n[0] += 1
        return n[0]
    # Strassen
    els.append(way(nid(), [(-130, 32), (130, 32)], {"highway": "residential"}))
    els.append(way(nid(), [(-32, -130), (-32, 130)], {"highway": "residential"}))
    els.append(way(nid(), [(44, 32), (44, -70)], {"highway": "service"}))
    els.append(way(nid(), [(-130, -80), (130, -80)], {"highway": "footway"}))
    # Gebaeude
    B = [
        (0, 0, 11, 9, 15, {"building": "detached", "building:levels": "2", "addr:housenumber": "1"}),
        (27, -8, 10, 8, 15, {"building": "house"}),
        (-55, -6, 12, 9, -10, {"building": "yes", "addr:housenumber": "3"}),
        (-58, 58, 10, 9, -10, {"building": "house", "building:levels": "1"}),
        (12, 62, 9, 9, 30, {"building": "semidetached_house"}),
        (-18, -10, 3.2, 6, 15, {"building": "garage"}),
        (52, -20, 3.2, 6, 5, {"building": "garage"}),
        (-80, 70, 22, 12, 0, {"building": "industrial"}),
        (72, 62, 22, 14, 0, {"building": "retail"}),
        (-84, -38, 12, 8, 0, {"building": "retail"}),
        (90, -60, 10, 10, 0, {"building": "apartments", "building:levels": "4"}),
    ]
    for (cx, cy, w, h, ang, tags) in B:
        els.append(way(nid(), rect(cx, cy, w, h, ang), tags, True))
    # L-Grundriss (14 x 10 m, Aussparung oben rechts), um 5 Grad gedreht
    L = [(0, 0), (14, 0), (14, 5), (7, 5), (7, 10), (0, 10)]
    a = math.radians(5)
    pts = [(62 + math.cos(a) * (x - 7) - math.sin(a) * (y - 5),
            -52 + math.sin(a) * (x - 7) + math.cos(a) * (y - 5)) for x, y in L]
    els.append(way(nid(), pts, {"building": "house"}, True))
    # Dreieck (stark unregelmaessig -> Hauptrechteck)
    tri = [(-78, -20), (-64, -20), (-78, -34)]
    els.append(way(nid(), tri, {"building": "yes"}, True))
    # #84: Faelle gegen "schwarze Gebaeude" (alles erfunden)
    els.append(way(nid(), rect(-40, -52, 10, 8, 0), {"building": "house"}, True))
    for k in range(4):        # Haus von Hecke umschlossen (Tuer blickt auf Hecke, Garten dahinter)
        a, b = [(-48, -58), (-32, -58), (-32, -46), (-48, -46), (-48, -58)][k:k + 2]
        els.append(way(nid(), [a, b], {"barrier": "hedge"}))
    els.append(way(nid(), [(-52, -70), (-28, -70), (-28, -60), (-52, -60)],
                   {"leisure": "garden"}, True))
    els.append(way(nid(), rect(32, 82, 2.6, 2.4, 0), {"building": "shed"}, True))      # Schuppen
    els.append(way(nid(), rect(5, -85, 3.0, 1.9, 0), {"building": "hut"}, True))       # winzig
    els.append(way(nid(), rect(94, 20, 14, 8, 0), {"building": "house"}, True))        # Randgebaeude
    els.append(way(nid(), rect(-8, -62, 10, 8, 0), {"building": "house"}, True))       # ueberlappende Teile
    els.append(way(nid(), rect(-2, -60, 10, 8, 0), {"building": "house"}, True))
    els.append(way(nid(), rect(70, 20, 5, 4, 0), {"building": "garage"}, True))        # kleine Garage
    # #84: entrance=main an der Ostkante des Hauses (27, -8), Kante liegt im Frame-Winkel 15 Grad
    a15 = math.radians(15)
    els.append({"type": "node", "id": nid(), "tags": {"entrance": "main"},
                **ll(27 + math.cos(a15) * 5.0, -8 + math.sin(a15) * 5.0)})
    # POIs
    els.append({"type": "node", "id": nid(), "tags": {"shop": "supermarket", "name": "Testmarkt"},
                **ll(72, 62)})
    els.append({"type": "node", "id": nid(), "tags": {"shop": "chemist"}, **ll(-84, -38)})
    for (x, y) in [(10, 18), (-12, 18), (40, -40), (-70, 20)]:
        els.append({"type": "node", "id": nid(), "tags": {"natural": "tree"}, **ll(x, y)})
    els.append({"type": "node", "id": nid(), "tags": {"amenity": "bench"}, **ll(0, 28)})
    # Zaun, Park, Landnutzung
    els.append(way(nid(), [(-62, -14), (-48, -14), (-48, 4), (-62, 4)], {"barrier": "fence"}))
    els.append(way(nid(), [(-130, 90), (-20, 90), (-20, 130), (-130, 130)],
                   {"leisure": "park"}, True))
    els.append(way(nid(), [(60, 40), (130, 40), (130, 100), (60, 100)],
                   {"landuse": "retail"}, True))
    return {"elements": els, "synthetic_origin": {"lat": LAT0, "lon": LON0}}


if __name__ == "__main__":
    out = Path(__file__).with_name("synthetic_osm.json")
    out.write_text(json.dumps(build(), indent=1, sort_keys=True), encoding="utf-8")
    print(out)
