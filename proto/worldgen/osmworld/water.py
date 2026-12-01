"""Wasserquellen aus OSM-Tags (#85): Klassifikation und Export als ``water_sources[]``.

Reine Funktionen ohne Seiteneffekte; die Sim (``proto/housesim/water.py``) macht daraus Zustand.
Es gehen nur Typ-Vokabular und Eigenschaften raus, nie Namen oder andere Tag-Werte.

Typen (``type``):
  Entnahme   well spring drinking_water fountain hydrant stream river pond lake
  Infrastruktur (nicht zapfbar, bestimmen den Netzdruck)  water_tower pumping_station
                reservoir_covered
Eigenschaften (``props``): ``pump`` (manual | powered | none, nur well), ``flowing`` (bool),
``drinkable`` (bool, Beschilderung drinking_water=yes/no), ``hydrant`` (pillar | underground | ...),
``area_m2`` (Flaechen)."""
from __future__ import annotations

import math

TAPPABLE = ("well", "spring", "drinking_water", "fountain", "hydrant", "stream", "river", "pond",
            "lake")
INFRA = ("water_tower", "pumping_station", "reservoir_covered")
_WATERWAY = {"stream": "stream", "ditch": "stream", "drain": "stream", "river": "river",
             "canal": "river"}
_PUMP = {"manual": "manual", "yes": "powered", "powered": "powered", "electric": "powered",
         "no": "none"}
LINE_STEP_M = 50.0
LINE_CAP = 5
LAKE_M2 = 20000.0


def classify_point(t):
    """Punktquelle (Knoten oder Schwerpunkt eines Gebaeudes) -> (typ, props) oder None."""
    mm, am = t.get("man_made"), t.get("amenity")
    props = {}
    dr = t.get("drinking_water")
    if dr in ("yes", "no"):
        props["drinkable"] = dr == "yes"
    if mm == "water_well":
        props["pump"] = _PUMP.get(t.get("pump"), "none")
        return "well", props
    if t.get("natural") == "spring":
        props["flowing"] = True
        return "spring", props
    if am in ("drinking_water", "water_point") or mm == "water_tap":
        return "drinking_water", props
    if am == "fountain":
        return "fountain", props
    if t.get("emergency") == "fire_hydrant":
        h = t.get("fire_hydrant:type")
        props["hydrant"] = h if h in ("pillar", "underground", "wall", "pipe") else "pillar"
        return "hydrant", props
    if mm == "water_tower":
        return "water_tower", props
    if mm in ("pumping_station", "water_works"):
        return "pumping_station", props
    if mm == "reservoir_covered":
        return "reservoir_covered", props
    return None


def classify_line(t):
    ww = _WATERWAY.get(t.get("waterway"))
    return (ww, {"flowing": True}) if ww else None


def classify_area(t, area_m2):
    if t.get("natural") == "water" or t.get("landuse") == "reservoir":
        w = t.get("water")
        if w in ("river", "canal", "stream", "stream_pool"):
            return "river", {"flowing": True, "area_m2": int(area_m2)}
        if t.get("natural") == "water" and w in ("wastewater", "basin", "pool", "swimming_pool"):
            return None
        kind = "lake" if area_m2 >= LAKE_M2 or w in ("lake", "reservoir") else "pond"
        return kind, {"flowing": False, "area_m2": int(area_m2)}
    return None


# Darstellung (Objekttyp -> Kantenlaenge in Kacheln zu 0,25 m); Sprites siehe art/ASSETLIST.md
OBJECT_TILES = {"well_hand": 6, "well_pump": 6, "well_open": 6, "drinking_fountain": 4,
                "hydrant": 2, "fountain_deco": 16}


def object_type(s):
    """Objekttyp (Client-Sprite/Platzhalter) einer Quelle oder None (Gewaesser/Infrastruktur
    werden als Boden/Gebaeude gezeichnet)."""
    ty, pump = s["type"], s["props"].get("pump")
    if ty == "well":
        return {"manual": "well_hand", "powered": "well_pump"}.get(pump, "well_open")
    return {"drinking_water": "drinking_fountain", "hydrant": "hydrant",
            "fountain": "fountain_deco"}.get(ty)


def _poly_area(poly):
    a = 0.0
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        a += x1 * y2 - x2 * y1
    return abs(a) / 2.0


def line_samples(pts, step=LINE_STEP_M):
    """Gleichabstaendige Punkte entlang einer Linie (Meter); mindestens ein Punkt."""
    out, nxt = [], 0.0
    run = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        seg = math.hypot(x2 - x1, y2 - y1)
        while seg > 0 and nxt <= run + seg:
            f = (nxt - run) / seg
            out.append((x1 + (x2 - x1) * f, y1 + (y2 - y1) * f))
            nxt += step
        run += seg
    if not out and pts:
        out.append(pts[len(pts) // 2])
    return out


def extract(el):
    """Ein geparstes Roh-Element (parse.py: kind pt|line|area, Tags, Geometrie in Metern) ->
    Liste von Kandidaten ``(id, typ, props, geom)`` OHNE Zellfilter (Flaeche: geom = Ring)."""
    t, i = el["tags"], el["id"]
    out = []
    if el["kind"] == "pt":
        c = classify_point(t)
        if c:
            out.append((f"{i}", c[0], c[1], el["pt"]))
    elif el["kind"] == "line":
        c = classify_line(t)
        if c:
            for k, p in enumerate(line_samples(el["pts"])):
                out.append((f"{i}.{k}", c[0], dict(c[1]), p))
    elif el["kind"] == "area":
        poly = el["poly"]
        c = classify_area(t, _poly_area(poly) if len(poly) >= 3 else 0.0)
        if c:
            out.append((f"{i}", c[0], c[1], poly))
    return out


def collect(elements, to_tile, inside, size, ref=(0.0, 0.0)):
    """``water_sources[]`` fuer ein Raster. ``inside(x_m, y_m)``: Punkt gehoert zu diesem Raster
    (Zelle: Sechseck). Flaechen: ein Uferpunkt (Ringpunkt im Gebiet, der ``ref`` am naechsten ist);
    Linien: hoechstens ``LINE_CAP`` Probepunkte je Linie. Positionen als ganze Kacheln."""
    out, per_line = [], {}
    for el in elements:
        for (sid, typ, props, geom) in extract(el):
            if el["kind"] == "area":
                cand = [p for p in geom if inside(*p)]
                if not cand:
                    continue
                pt = min(cand, key=lambda p: (math.hypot(p[0] - ref[0], p[1] - ref[1]), p))
            else:
                pt = geom
                if not inside(*pt):
                    continue
            if el["kind"] == "line":
                base = sid.split(".")[0]
                if per_line.get(base, 0) >= LINE_CAP:
                    continue
                per_line[base] = per_line.get(base, 0) + 1
            tx, ty = to_tile(*pt)
            tx, ty = int(round(tx)), int(round(ty))
            if not (0 <= tx < size and 0 <= ty < size):
                continue
            out.append({"id": f"{el['osm']}{sid}", "type": typ, "x": tx, "y": ty,
                        "props": props})
    out.sort(key=lambda s: s["id"])
    return out
