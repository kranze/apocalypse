"""Kachelweise Overpass-Abfrage fuer die Uebersicht (#87), mit Disk-Cache und Backoff.

Kacheln = H3-Zellen einer groben Stufe (Standard 7, ~5 km2), die den Umkreis ueberdecken. Jede
Kachel wird einzeln abgefragt und gecacht (``cache_dir`` liegt ausserhalb des Repos, z. B.
``local/osm_cache/overview``); ein Cache-Treffer braucht nie wieder Netz. Zwischen Abfragen wird
gewartet, Mirrors wechseln bei Fehlern (wie ``osmworld.fetch``)."""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

import h3
import requests

from ..osmworld import fetch as ofetch
from . import h3util

QUERY_VERSION = 2          # 2: Solarerzeuger (generator:source=solar) auch ohne power-Tag (#84)
TILE_RES = 7
PAUSE_S = 3.0

POWER_SKIP = "pole|tower|portal|insulator|terminal"


def tile_cells(lat0, lon0, radius_m, tile_res=TILE_RES):
    """H3-Kacheln (Stufe tile_res), die den Kreis um (lat0, lon0) ueberdecken."""
    centre = h3.latlng_to_cell(lat0, lon0, tile_res)
    edge = h3util.cell_edge_m(tile_res)
    k = int(math.ceil((radius_m + 2 * edge) / (edge * math.sqrt(3)))) + 1
    out = []
    for c in h3.grid_disk(centre, k):
        la, lo = h3.cell_to_latlng(c)
        if h3util.distance_m(lat0, lon0, la, lo) <= radius_m + 1.2 * edge:
            out.append(c)
    return sorted(out)


def tile_bbox(cell, pad_m=0.0):
    """(sued, west, nord, ost) des Zellumrisses (plus Rand)."""
    pts = h3.cell_to_boundary(cell)
    s = min(p[0] for p in pts)
    n = max(p[0] for p in pts)
    w = min(p[1] for p in pts)
    e = max(p[1] for p in pts)
    if pad_m:
        dl = pad_m / 111320.0
        dn = pad_m / (111320.0 * max(0.2, math.cos(math.radians((s + n) / 2))))
        s, n, w, e = s - dl, n + dl, w - dn, e + dn
    return s, w, n, e


def build_query(bbox, timeout=180):
    b = ",".join(f"{v:.6f}" for v in bbox)
    return f"""[out:json][timeout:{timeout}][maxsize:1073741824];
(
  way["building"]({b});
  relation["building"]({b});
  way["highway"]["highway"!~"proposed|construction|raceway"]({b});
  way["landuse"]({b});
  way["natural"~"^(water|wood|scrub|grassland|wetland|heath)$"]({b});
  way["leisure"]({b});
  way["waterway"]({b});
  way["water"]({b});
  node["shop"]({b});
  node["amenity"]({b});
  node["craft"]({b});
  node["office"]({b});
  node["power"]["power"!~"^({POWER_SKIP})$"]({b});
  node["entrance"]({b});
  node["man_made"~"^(water_tower|water_well|water_tap|water_works|pumping_station|wastewater_plant|storage_tank|surveillance|mast)$"]({b});
  node["natural"="spring"]({b});
  way["shop"]({b});
  way["amenity"]({b});
  way["craft"]({b});
  way["power"~"^(substation|plant|generator|transformer)$"]({b});
  way["generator:source"="solar"]({b});
  node["generator:source"="solar"]({b});
);
out geom;"""


def _post(q, retries=6, sleep=time.sleep):
    last = None
    for k in range(retries):
        url = ofetch.OVERPASS[k % len(ofetch.OVERPASS)]
        try:
            ofetch._throttle(PAUSE_S)
            r = requests.post(url, data={"data": q}, headers=ofetch.UA, timeout=300)
            if r.status_code in (429, 502, 503, 504):
                raise RuntimeError(f"HTTP {r.status_code}")
            r.raise_for_status()
            d = r.json()
            if "elements" not in d:
                raise RuntimeError("keine elements")
            if d.get("remark") and "runtime error" in str(d["remark"]).lower():
                raise RuntimeError("Overpass-Laufzeitfehler")
            return d
        except Exception as e:  # noqa: BLE001
            last = type(e).__name__ + " " + str(e)[:80]
            sleep(min(90, 5 * 2 ** k))
    raise RuntimeError(f"Overpass fehlgeschlagen ({last})")


def fetch_tile(cell, cache_dir, post=_post):
    """Roh-JSON einer Kachel; gecacht. ``post(query)`` ist fuer Tests austauschbar."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    q = build_query(tile_bbox(cell))
    f = cache_dir / f"ov_{cell}_{ofetch._key(QUERY_VERSION, q)}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    d = post(q)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    tmp.replace(f)
    return d


def fetch_overview(lat0, lon0, radius_m, cache_dir, tile_res=TILE_RES, post=_post, log=None):
    """Alle Kacheln holen; Rueckgabe: Liste der Elemente, dedupliziert nach (Typ, id)."""
    cells = tile_cells(lat0, lon0, radius_m, tile_res)
    seen = {}
    for i, c in enumerate(cells, 1):
        d = fetch_tile(c, cache_dir, post)
        for e in d.get("elements", []):
            seen.setdefault((e["type"], e["id"]), e)
        if log:
            log(f"Kachel {i}/{len(cells)}: {len(d.get('elements', []))} Elemente")
    return list(seen.values())
