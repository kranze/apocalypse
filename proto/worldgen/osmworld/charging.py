"""Ladepunkte fuer E-Autos aus OSM (#104): ``amenity=charging_station`` als Export ``chargers``.

Reine Funktion ohne Seiteneffekte; die Sim (``proto/housesim/charge.py``) macht daraus Zustand.
Es gehen nur Zahlen/Typen raus, nie Namen, Betreiber oder andere Tag-Werte.

Export (``data["chargers"]``, nur wenn die Zelle welche hat - ohne Ladepunkte bleibt der Export
byte-identisch), Lage in Kacheln des Rasters::

  [{id, x, y, kw, sockets, kind (public | private), building (Export-ID | None)}]

``kind`` ``private`` = ``access`` private/no (Wallbox am Haus); ``building`` = Gebaeude, in dessen
Umriss bzw. unmittelbarer Naehe (``HOST_M``) der Ladepunkt liegt - das Haus liefert dann auch den
Strom (Netz, nach Ausfall die eigene Solaranlage)."""
from __future__ import annotations

import re

from . import geo

HOST_M = 15.0
DEFAULT_KW = 22.0
MIN_KW, MAX_KW = 3.7, 150.0
_KW = re.compile(r"^\s*([0-9]+(?:[.,][0-9]+)?)\s*([kKmM]?)[wW]?\s*$")


def is_charger(t):
    return t.get("amenity") == "charging_station"


def _power_kw(t):
    best = None
    for k, v in t.items():
        if k.startswith("socket:") and k.endswith(":output"):
            m = _KW.match(str(v))
            if m:
                x = float(m.group(1).replace(",", "."))
                u = m.group(2).lower()
                kw = x * (1000.0 if u == "m" else 1.0 if u == "k" else 0.001)
                best = max(best or 0.0, kw)
    return best


def _sockets(t):
    n = 0
    for k, v in t.items():
        if k.startswith("socket:") and k.count(":") == 1:
            try:
                n += max(1, int(str(v).strip()))
            except ValueError:
                n += 1
    try:
        cap = int(str(t.get("capacity", "")).strip())
    except ValueError:
        cap = 0
    return max(1, min(32, cap or n or 1))


def collect(pois, infos, bld_id_of, tile, in_cell):
    """``pois``: [{pt (Meter, auf den Rasterursprung bezogen), tags, id}]; ``infos``: Gebaeudeinfos
    (``poly``); ``bld_id_of(inf)`` -> Export-ID oder None; ``in_cell(tx, ty)``: Kachel gehoert zu
    diesem Raster. Rueckgabe: Liste (leer, wenn keine)."""
    out = []
    for p in pois:
        t = p["tags"]
        if not is_charger(t):
            continue
        x, y = p["pt"]
        tx, ty = tile(x, y)
        if not in_cell(tx, ty):
            continue
        host, best = None, HOST_M
        for inf in infos:
            inside = geo.point_in_poly(x, y, inf["poly"])
            d = 0.0 if inside else geo.dist_point_poly(x, y, inf["poly"])
            if d < best or (inside and host is None):
                best, host = d, inf
        kw = _power_kw(t) or DEFAULT_KW
        out.append({"id": f"c{p['id']}", "x": int(tx), "y": int(ty),
                    "kw": round(max(MIN_KW, min(MAX_KW, kw)), 1), "sockets": _sockets(t),
                    "kind": "private" if t.get("access") in ("private", "no") else "public",
                    "building": bld_id_of(host) if host is not None else None})
    out.sort(key=lambda c: c["id"])
    return out
