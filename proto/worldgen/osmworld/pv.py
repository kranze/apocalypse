"""Photovoltaik aus OSM-Tags und Dachgeometrie (#84): Klassifikation und Export als ``pv``.

Reine Funktionen ohne Seiteneffekte; die Sim (``proto/housesim/pv.py``) macht daraus Zustand.
Es gehen nur Zahlen/Typen raus, nie Namen oder andere Tag-Werte.

Quellen (OSM): ``generator:source=solar`` (+ ``power=generator``) als Knoten oder Flaeche,
``power=plant`` + ``plant:source=solar`` als Flaeche. ``generator:place=roof`` bzw. Lage im Gebaeude-
Umriss -> Dachanlage; sonst Flaeche >= ``FIELD_MIN_M2`` -> Freiflaechenanlage. Leistung aus
``generator:output:electricity`` (``5 kW``, ``5000 W``, ``1.2 MW``), sonst geschaetzt.

Export (``data["pv"]``, alle Lagen in Kacheln des Rasters, Laengen in Kacheln):
  roofs  [{osm, building, kwp, source (osm|est|sim), tilt, az, year, arrays[]}]
  fields [{id, kwp, tilt, az, arrays[]}]
  array  {x, y (Mitte), ang (Grad, lokale u-Achse), w, h (Gesamtmass), cols, rows}
``building`` ist die Export-ID des Gebaeudes (None, wenn es keinen begehbaren Grundriss hat).
Dachanlagen ohne OSM-Tag entstehen deterministisch je Gebaeudetyp (``source`` = ``sim``)."""
from __future__ import annotations

import math
import random
import re

from . import geo

MODULE_WP = 400.0              # Wp je Modul
MOD_U_M, MOD_V_M = 1.0, 1.7    # Modul (Hochformat: lange Seite entlang der Dachneigung)
FIELD_MIN_M2 = 150.0
FIELD_PITCH_M, FIELD_DEPTH_M = 6.0, 3.3
FIELD_ARRAY_CAP = 260
P_SIM = {"house": 0.10, "warehouse": 0.20, "supermarket": 0.15, "hardware": 0.15,
         "electronics_shop": 0.10, "farm": 0.20}
P_SIM_DEFAULT = 0.04
_NUM = re.compile(r"^\s*([0-9]+(?:[.,][0-9]+)?)\s*([kKmMgG]?)[wW]?[pP]?\s*$")


def is_solar(t):
    """Solarerzeuger-Tags (Knoten/Flaeche)."""
    return t.get("generator:source") == "solar" or t.get("plant:source") == "solar" \
        or (t.get("power") in ("generator", "plant") and t.get("generator:method") == "photovoltaic")


def parse_kwp(t):
    """``generator:output:electricity`` -> kWp oder None (``5 kW``, ``5000 W``, ``1.2 MW``)."""
    for k in ("generator:output:electricity", "plant:output:electricity"):
        v = t.get(k)
        if not v:
            continue
        m = _NUM.match(str(v).replace("kWp", "kW").replace("Wp", "W"))
        if not m:
            continue
        x = float(m.group(1).replace(",", "."))
        f = {"": 1.0, "k": 1000.0, "m": 1e6, "g": 1e9}[m.group(2).lower()]
        w = x * f
        if 100.0 <= w <= 1e9:
            return w / 1000.0
    return None


def _year(t):
    for k in ("start_date", "building:year"):
        m = re.match(r"^\s*(1[5-9][0-9]{2}|20[0-9]{2})", str(t.get(k, "")))
        if m:
            return int(m.group(1))
    return None


def _num(v):
    try:
        return float(str(v).replace(",", "."))
    except ValueError:
        return None


def _compass(v):
    """Himmelsrichtung (``S``, ``SW``, ``180``) -> Grad (im Uhrzeigersinn ab Norden) oder None."""
    d = {"N": 0, "NNE": 22.5, "NE": 45, "ENE": 67.5, "E": 90, "ESE": 112.5, "SE": 135, "SSE": 157.5,
         "S": 180, "SSW": 202.5, "SW": 225, "WSW": 247.5, "W": 270, "WNW": 292.5, "NW": 315,
         "NNW": 337.5}
    s = str(v).strip().upper()
    if s in d:
        return float(d[s])
    n = _num(s)
    return n % 360.0 if n is not None else None


def _to_world(u, v, th):
    a = math.radians(th)
    c, s = math.cos(a), math.sin(a)
    return c * u - s * v, s * u + c * v


def _slope_az(th, axis_u, side):
    """Kompass-Azimut (Grad) der Dachflaeche: Ridge entlang u (``axis_u``) -> Flaechennormale +-v, sonst +-u.
    ``side`` = +1/-1. Lokale Achsen: u = (cos th, sin th), v = (-sin th, cos th) in (x Ost, y Sued)."""
    nx, ny = _to_world(*( (0.0, float(side)) if axis_u else (float(side), 0.0)), th)
    return math.degrees(math.atan2(nx, -ny)) % 360.0


def _inside_corners(poly, cu, cv, hu, hv, th):
    for su in (-1, 1):
        for sv in (-1, 1):
            x, y = _to_world(cu + su * hu, cv + sv * hv, th)
            if not geo.point_in_poly(x, y, poly):
                return False
    return True


def roof_arrays(poly, tags, tile):
    """Dachanlage fuer einen Gebaeudeumriss (Meter, x Ost, y Sued): ``(arrays, tilt, az)`` oder None.
    ``tile(x_m, y_m)`` -> Kachelkoordinate. Satteldach: Firstrichtung entlang der langen Seite (oder
    ``roof:orientation=across``), die Flaeche mit Azimut naechst Sued; Flachdach: aufgestaenderte Reihen nach Sued."""
    th = geo.min_area_angle(poly)
    u0, u1, v0, v1 = geo.extents(poly, th)
    lu, lv = u1 - u0, v1 - v0
    axis_u = lu >= lv
    if str(tags.get("roof:orientation", "")).lower() == "across":
        axis_u = not axis_u
    shape = str(tags.get("roof:shape", "")).lower()
    flat = shape in ("flat", "") and not tags.get("roof:levels") and tags.get("roof:angle") is None \
        and not (tags.get("building") in ("house", "detached", "semidetached_house", "residential", "bungalow", "farm"))
    if shape == "flat":
        flat = True
    tilt = _num(tags.get("roof:angle"))
    tilt = max(5.0, min(60.0, tilt)) if tilt is not None else (12.0 if flat else 32.0)
    hm = 0.35                                                    # Rand
    if flat:
        az = 180.0
        cu, cv = (u0 + u1) / 2.0, (v0 + v1) / 2.0
        hu, hv = (lu / 2.0 - hm), (lv / 2.0 - hm)
    else:
        a_plus, a_minus = _slope_az(th, axis_u, 1), _slope_az(th, axis_u, -1)
        da = lambda a: abs((a - 180.0 + 180.0) % 360.0 - 180.0)  # noqa: E731
        side = 1 if da(a_plus) <= da(a_minus) else -1
        az = a_plus if side == 1 else a_minus
        d = _compass(tags.get("roof:direction") or tags.get("roof:slope:direction") or "")
        if d is not None:
            az = d
        if axis_u:                                                # Firstachse = u, Neigung entlang v
            mid = (v0 + v1) / 2.0
            va, vb = (mid, v1) if side == 1 else (v0, mid)
            cu, cv = (u0 + u1) / 2.0, (va + vb) / 2.0
            hu, hv = lu / 2.0 - hm, (vb - va) / 2.0 - hm
        else:
            mid = (u0 + u1) / 2.0
            ua, ub = (mid, u1) if side == 1 else (u0, mid)
            cu, cv = (ua + ub) / 2.0, (v0 + v1) / 2.0
            hu, hv = (ub - ua) / 2.0 - hm, lv / 2.0 - hm
    for _ in range(8):
        if hu >= MOD_U_M / 2 and hv >= MOD_U_M / 2 and _inside_corners(poly, cu, cv, hu, hv, th):
            break
        hu -= 0.3
        hv -= 0.3
    else:
        return None
    if hu < MOD_U_M / 2 or hv < MOD_U_M / 2:
        return None
    # Modulraster: Hochformat, Neigungsrichtung = Gegenachse zur Firstachse
    if flat or axis_u:
        mu, mv = MOD_U_M, MOD_V_M * math.cos(math.radians(tilt))
        cols, rows = int(2 * hu // mu), int(2 * hv // mv)
        ang, w, h = th, cols * mu, rows * mv
    else:                                                        # Neigung entlang u: Module quer drehen
        mu, mv = MOD_V_M * math.cos(math.radians(tilt)), MOD_U_M
        cols, rows = int(2 * hu // mu), int(2 * hv // mv)
        ang, w, h = th, cols * mu, rows * mv
    if cols < 1 or rows < 1:
        return None
    x, y = _to_world(cu, cv, th)
    tx, ty = tile(x, y)
    tpm = tile(1.0, 0.0)[0] - tile(0.0, 0.0)[0]                  # Kacheln je Meter
    return ([{"x": round(tx, 2), "y": round(ty, 2), "ang": round(ang, 1), "w": round(w * tpm, 2),
              "h": round(h * tpm, 2), "cols": cols, "rows": rows}], tilt, round(az, 1))


def _limit_modules(arrays, kwp):
    """Bei kleiner Leistung (Tag) weniger Modulreihen zeichnen als das Dach hergibt."""
    if not arrays or kwp is None:
        return arrays
    want = max(1, int(round(kwp * 1000.0 / MODULE_WP)))
    a = arrays[0]
    have = a["cols"] * a["rows"]
    if want >= have:
        return arrays
    rows = max(1, min(a["rows"], int(math.ceil(want / a["cols"]))))
    cols = max(1, min(a["cols"], int(math.ceil(want / rows))))
    sx, sy = cols / a["cols"], rows / a["rows"]
    b = dict(a, cols=cols, rows=rows, w=round(a["w"] * sx, 2), h=round(a["h"] * sy, 2))
    return [b]


def modules_of(arrays):
    return sum(a["cols"] * a["rows"] for a in arrays)


def _scan_x(poly, y):
    """x-Schnittpunkte des Polygons mit der Waagerechten y (sortiert)."""
    xs, n = [], len(poly)
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        if (y1 <= y < y2) or (y2 <= y < y1):
            xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
    return sorted(xs)


def field_arrays(poly, tile, pitch=FIELD_PITCH_M):
    """Modulreihen einer Freiflaeche: ost-west-Tische (Neigung nach Sued), Teilstuecke je Scanlinie."""
    ys = [p[1] for p in poly]
    tpm = tile(1.0, 0.0)[0] - tile(0.0, 0.0)[0]
    while True:
        out, y = [], min(ys) + 1.0
        while y + FIELD_DEPTH_M <= max(ys) - 0.5:
            a, b = _scan_x(poly, y + 0.05), _scan_x(poly, y + FIELD_DEPTH_M - 0.05)
            for i in range(0, len(a) - 1, 2):
                for j in range(0, len(b) - 1, 2):
                    lo, hi = max(a[i], b[j]) + 1.0, min(a[i + 1], b[j + 1]) - 1.0
                    if hi - lo >= 2.0:
                        cols = int((hi - lo) // MOD_U_M)
                        w = cols * MOD_U_M
                        cx = (lo + hi) / 2.0
                        tx, ty = tile(cx, y + FIELD_DEPTH_M / 2.0)
                        out.append({"x": round(tx, 2), "y": round(ty, 2), "ang": 0.0,
                                    "w": round(w * tpm, 2), "h": round(FIELD_DEPTH_M * tpm, 2),
                                    "cols": cols, "rows": 2})
            y += pitch
        if len(out) <= FIELD_ARRAY_CAP or pitch > 40:
            return out
        pitch *= 1.5


def collect(pv_els, infos, bld_id_of, tile, in_cell, seed):
    """``pv``-Export fuer ein Raster. ``pv_els``: [{kind pt|area, pt|poly, tags, id, osm}] (Meter, auf
    den Rasterursprung bezogen). ``infos``: Gebaeudeinfos (``poly``, ``tags``, ``type``, ``osm_key``);
    ``bld_id_of(inf)`` -> Export-ID oder None; ``in_cell(x_m, y_m)``: Punkt gehoert zu diesem Raster."""
    roofs, fields, claimed = [], [], {}
    for el in pv_els:
        t = el["tags"]
        if el["kind"] == "pt":
            ref = el["pt"]
        else:
            ref = geo.centroid(el["poly"])
        host = None
        for i, inf in enumerate(infos):
            if geo.point_in_poly(ref[0], ref[1], inf["poly"]):
                host = i
                break
        is_roof = host is not None or t.get("generator:place") == "roof"
        if is_roof:
            if host is None:
                continue
            claimed.setdefault(host, []).append(el)
        elif el["kind"] == "area" and geo.poly_area(el["poly"]) >= FIELD_MIN_M2 \
                and t.get("generator:place") not in ("roof",):
            for f in _field(el, tile, in_cell):
                fields.append(f)
    for i, inf in enumerate(infos):
        els = claimed.get(i, [])
        tags = inf["tags"]
        kw = [parse_kwp(e["tags"]) for e in els]
        kw = [k for k in kw if k]
        src = "osm" if els or is_solar(tags) else None
        if src is None:
            rng = random.Random(f"{seed}|pv|{inf.get('osm_key', inf.get('osm_id'))}")
            if rng.random() >= P_SIM.get(inf["type"], P_SIM_DEFAULT):
                continue
            src = "sim"
        elif is_solar(tags) and parse_kwp(tags):
            kw.append(parse_kwp(tags))
        res = roof_arrays(inf["poly"], tags, tile)
        if res is None:
            continue
        arrays, tilt, az = res
        kwp = sum(kw) if kw else None
        arrays = _limit_modules(arrays, kwp)
        est = modules_of(arrays) * MODULE_WP / 1000.0
        if kwp is None:
            kwp = est
            if src == "osm":
                src = "est"
        roofs.append({"osm": inf.get("osm_key"), "building": bld_id_of(inf), "kwp": round(kwp, 2),
                      "source": src, "tilt": tilt, "az": az, "year": _year(tags), "arrays": arrays})
    roofs.sort(key=lambda r: str(r["osm"]))
    fields.sort(key=lambda f: f["id"])
    return {"roofs": roofs, "fields": fields}


def _field(el, tile, in_cell):
    poly, t = el["poly"], el["tags"]
    arr = field_arrays(poly, tile)
    if not arr:
        return []
    total = modules_of(arr)
    kwp_total = parse_kwp(t) or total * MODULE_WP / 1000.0
    keep = [a for a in arr if in_cell(a["x"], a["y"])]     # Eigentum nach Mittelpunkt (Kacheln)
    if not keep:
        return []
    kwp = kwp_total * modules_of(keep) / max(1, total)
    return [{"id": f"{el['osm']}{el['id']}", "kwp": round(kwp, 2), "tilt": 25.0, "az": 180.0,
             "arrays": keep}]
