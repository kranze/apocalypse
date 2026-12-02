"""Overpass-Roh-JSON -> projizierte Objekte (Meter, Norden oben) (#81).

Rueckgabe von ``parse``: Dict mit ``buildings`` (Polygone + Tags), ``roads``, ``areas``,
``barriers``, ``trees``, ``tree_rows``, ``pois``. Alle Koordinaten sind lokale Meter um den
Mittelpunkt (lat0, lon0)."""
from __future__ import annotations

from . import geo, pv as PV, water as WATER

AREA_KEYS = ("landuse", "leisure", "natural", "amenity")


def _ring(geom, lat0, lon0):
    pts = [geo.project(p["lat"], p["lon"], lat0, lon0) for p in geom if "lat" in p]
    if len(pts) >= 2 and pts[0] == pts[-1]:
        pts = pts[:-1]
    return pts


def _is_closed(geom):
    return len(geom) >= 4 and geom[0].get("lat") == geom[-1].get("lat") \
        and geom[0].get("lon") == geom[-1].get("lon")


def parse(raw, lat0, lon0):
    out = {"buildings": [], "roads": [], "areas": [], "barriers": [], "trees": [],
           "tree_rows": [], "pois": [], "entrances": [], "water": [], "pv": [], "stats": {"holes_ignored": 0, "open_buildings": 0}}
    for e in raw.get("elements", []):
        t = e.get("tags", {}) or {}
        typ = e["type"]
        if typ == "node":
            p = geo.project(e["lat"], e["lon"], lat0, lon0)
            if t.get("entrance") not in (None, "no"):
                out["entrances"].append({"pt": p, "tags": t, "id": e["id"]})
            if WATER.classify_point(t):
                out["water"].append({"kind": "pt", "pt": p, "tags": t, "id": e["id"], "osm": "n"})
            if PV.is_solar(t) and "building" not in t:
                out["pv"].append({"kind": "pt", "pt": p, "tags": t, "id": e["id"], "osm": "n"})
            if t.get("natural") == "tree":
                out["trees"].append(p)
            elif any(k in t for k in ("shop", "amenity", "craft", "office", "barrier")):
                out["pois"].append({"pt": p, "tags": t, "id": e["id"]})
            continue
        if typ == "way":
            geom = e.get("geometry") or []
            if len(geom) < 2:
                continue
            closed = _is_closed(geom)
            pts = _ring(geom, lat0, lon0)
            if WATER.classify_line(t) and not closed:
                out["water"].append({"kind": "line", "pts": pts, "tags": t, "id": e["id"],
                                     "osm": "w"})
            elif closed and len(pts) >= 3 and (t.get("natural") == "water"
                                               or t.get("landuse") == "reservoir"):
                out["water"].append({"kind": "area", "poly": pts, "tags": t, "id": e["id"],
                                     "osm": "w"})
            elif closed and len(pts) >= 3 and WATER.classify_point(t):
                out["water"].append({"kind": "pt", "pt": geo.centroid(pts), "tags": t,
                                     "id": e["id"], "osm": "w"})
            if closed and len(pts) >= 3 and PV.is_solar(t) and "building" not in t:
                out["pv"].append({"kind": "area", "poly": pts, "tags": t, "id": e["id"],
                                  "osm": "w"})
            if "building" in t and t["building"] != "no":
                if closed and len(pts) >= 3:
                    out["buildings"].append({"id": e["id"], "kind": "way", "poly": pts, "tags": t})
                else:
                    out["stats"]["open_buildings"] += 1
            elif "highway" in t:
                out["roads"].append({"id": e["id"], "pts": _ring(geom, lat0, lon0) if not closed
                                     else pts + [pts[0]], "tags": t})
            elif "barrier" in t:
                out["barriers"].append({"pts": pts + ([pts[0]] if closed else []), "tags": t})
            elif t.get("natural") == "tree_row":
                out["tree_rows"].append({"pts": pts})
            elif closed and any(k in t for k in AREA_KEYS):
                out["areas"].append({"poly": pts, "tags": t, "id": e["id"]})
            if any(k in t for k in ("shop", "craft", "office")) and "building" not in t \
                    and closed:
                out["pois"].append({"pt": geo.centroid(pts), "tags": t, "id": e["id"]})
        elif typ == "relation" and "building" in t:
            rings = []
            holes = 0
            for m in e.get("members", []):
                if m.get("type") != "way" or not m.get("geometry"):
                    continue
                if m.get("role") == "inner":
                    holes += 1
                elif m.get("role") in ("outer", ""):
                    if _is_closed(m["geometry"]):
                        rings.append(_ring(m["geometry"], lat0, lon0))
            if rings:
                poly = max(rings, key=geo.poly_area)
                out["stats"]["holes_ignored"] += holes
                out["buildings"].append({"id": e["id"], "kind": "relation", "poly": poly, "tags": t})
            else:
                out["stats"]["open_buildings"] += 1
    return out
