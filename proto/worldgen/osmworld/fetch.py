"""Geokodierung (Nominatim) und Overpass-Abfrage mit Disk-Cache und Retry (#81).

Alles Netz-Wissen steht hier; der Rest der Pipeline arbeitet auf dem Roh-JSON (Dict) und ist
offline testbar. Der Cache liegt **ausserhalb des Repos** (``cache_dir``, z. B. ``local/osm_cache``).
User-Agent ohne persoenliche Daten; Overpass wird gedrosselt, mehrere Mirrors als Rueckfall.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path

import requests

UA = {"User-Agent": "WastelandSim-worldgen/0.1 (single-player OSM loader)"}
NOMINATIM = "https://nominatim.openstreetmap.org/search"
OVERPASS = ("https://overpass-api.de/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter",
            "https://lz4.overpass-api.de/api/interpreter",
            "https://z.overpass-api.de/api/interpreter")
QUERY_VERSION = 1
_last = {"t": 0.0}


def _throttle(min_s):
    d = time.monotonic() - _last["t"]
    if d < min_s:
        time.sleep(min_s - d)
    _last["t"] = time.monotonic()


def _key(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:16]


def geocode(address, cache_dir, retries=5):
    """(lat, lon) einer Adresse; gecacht. RuntimeError, wenn nicht aufloesbar."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    f = cache_dir / f"geo_{_key(address.strip().lower())}.json"
    if f.exists():
        d = json.loads(f.read_text(encoding="utf-8"))
        if d:
            return d["lat"], d["lon"]
    last = None
    for k in range(retries):
        try:
            _throttle(1.1)
            r = requests.get(NOMINATIM, params={"q": address, "format": "json", "limit": 1},
                             headers=UA, timeout=30)
            r.raise_for_status()
            res = r.json()
            if res:
                d = {"lat": float(res[0]["lat"]), "lon": float(res[0]["lon"])}
                f.write_text(json.dumps(d), encoding="utf-8")
                return d["lat"], d["lon"]
            last = "keine Treffer"
            break
        except Exception as e:  # noqa: BLE001 (Netz: alles wiederholbar)
            last = type(e).__name__
            time.sleep(2 ** k)
    raise RuntimeError(f"Geokodierung fehlgeschlagen ({last})")


def bbox_around(lat, lon, half_m):
    dlat = half_m / 111320.0
    dlon = half_m / (111320.0 * math.cos(math.radians(lat)))
    return lat - dlat, lon - dlon, lat + dlat, lon + dlon


def build_query(bbox, timeout=90):
    b = ",".join(f"{v:.6f}" for v in bbox)
    return f"""[out:json][timeout:{timeout}];
(
  way["building"]({b});
  relation["building"]({b});
  way["highway"]({b});
  way["landuse"]({b});
  way["natural"]({b});
  way["leisure"]({b});
  way["amenity"="parking"]({b});
  way["barrier"]({b});
  way["railway"]({b});
  way["waterway"]({b});
  node["natural"="tree"]({b});
  node["shop"]({b});
  node["amenity"]({b});
  node["barrier"]({b});
);
out geom;"""


def build_entrance_query(bbox, timeout=60):
    b = ",".join(f"{v:.6f}" for v in bbox)
    return f"""[out:json][timeout:{timeout}];
node["entrance"]({b});
out;"""


def entrances(bbox, cache_dir, retries=2):
    """Eingangs-Knoten (entrance=*) der Box; eigener Cache neben dem Hauptcache, damit dessen
    Eintraege gueltig bleiben. Bei Netzfehlern leere Liste (Heuristik-Rueckfall)."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    q = build_entrance_query(bbox)
    f = cache_dir / f"ent_{_key(QUERY_VERSION, q)}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8")).get("elements", [])
    for k in range(retries):
        try:
            _throttle(2.0)
            r = requests.post(OVERPASS[k % len(OVERPASS)], data={"data": q}, headers=UA, timeout=90)
            r.raise_for_status()
            d = r.json()
            if "elements" in d:
                f.write_text(json.dumps(d), encoding="utf-8")
                return d["elements"]
        except Exception:  # noqa: BLE001
            time.sleep(3 * 2 ** k)
    return []


def overpass(bbox, cache_dir, retries=6):
    """Overpass-Roh-JSON fuer die Box; gecacht (ein Treffer = nie wieder Netz)."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    q = build_query(bbox)
    f = cache_dir / f"ovp_{_key(QUERY_VERSION, q)}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    last = None
    for k in range(retries):
        url = OVERPASS[k % len(OVERPASS)]
        try:
            _throttle(2.0)
            r = requests.post(url, data={"data": q}, headers=UA, timeout=120)
            if r.status_code in (429, 502, 503, 504):
                raise RuntimeError(f"HTTP {r.status_code}")
            r.raise_for_status()
            d = r.json()
            if "elements" not in d:
                raise RuntimeError("keine elements")
            f.write_text(json.dumps(d), encoding="utf-8")
            return d
        except Exception as e:  # noqa: BLE001
            last = type(e).__name__ + " " + str(e)[:80]
            time.sleep(min(60, 3 * 2 ** k))
    raise RuntimeError(f"Overpass fehlgeschlagen ({last})")


def load(location, cache_dir, half_m=None, extracts=None):
    """location: Dict mit ``address`` (oder ``lat``/``lon``) und ``radius_m``.
    Rueckgabe: (lat, lon, raw) mit raw = Overpass-JSON fuer Radius + Rand."""
    radius = float(location.get("radius_m", 200))
    if "lat" in location and "lon" in location:
        lat, lon = float(location["lat"]), float(location["lon"])
    else:
        lat, lon = geocode(location["address"], cache_dir)
    half = half_m or (radius / 2.0 + 80.0)
    bbox = bbox_around(lat, lon, half)
    if extracts:
        from ..hexworld import extract as hx
        els, _ = hx.load_elements(hx.list_pbf(extracts), bbox, "detail",
                                  Path(cache_dir) / "extract")
        return lat, lon, {"elements": els}
    raw = overpass(bbox, cache_dir)
    ents = entrances(bbox, cache_dir)
    if ents:
        raw = dict(raw)
        raw["elements"] = list(raw.get("elements", [])) + ents
    return lat, lon, raw
