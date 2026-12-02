"""Lokale OSM-Auszuege (Geofabrik ``*.osm.pbf``) als Quelle statt Overpass (#88).

Liest ein oder mehrere PBF-Dateien mit pyosmium und liefert Elemente in genau der Struktur der
Overpass-JSON-Ausgabe (``out geom``): Knoten mit lat/lon, Wege mit ``geometry``, Gebaeude-
Relationen mit ``members`` (je ein geschlossener Ring pro Mitglied). ``OverviewDB.build`` und
``osmworld.parse`` brauchen daher keine Aenderung.

Speicher: kein Knoten-Index ueber die ganze Datei. Ein einziger sequentieller Durchlauf
(PBF ist nach Knoten, Wegen, Relationen sortiert):
  1. Knoten: nur solche in der (gepolsterten) Box landen in drei flachen ``array``s (id, lat,
     lon); getaggte Knoten, die das Profil will, werden direkt als Element ausgegeben.
  2. Wege: frueh nach Tags gefiltert; nur passende Wege (und getaglose Wege, die als
     Multipolygon-Ring dienen koennen) schlagen ihre Knoten per Bisektion nach.
  3. Relationen: Gebaeude-Multipolygone setzen ihre Ringe aus den gemerkten Wegen zusammen.
Der Spitzenverbrauch ist so proportional zur Box, nicht zur Dateigroesse."""
from __future__ import annotations

import gzip
import json
import math
import sys
import time
from array import array
from bisect import bisect_left
from pathlib import Path

from ..osmworld import fetch as ofetch

EXTRACT_VERSION = 3          # 2: Wasserquellen im Detailprofil (#85); 3: Solaranlagen (#84)
PAD_M = 1500.0

_POWER_SKIP = {"pole", "tower", "portal", "insulator", "terminal"}
_MM_OVERVIEW = {"water_tower", "water_well", "water_tap", "water_works", "pumping_station",
                "reservoir_covered", "wastewater_plant", "storage_tank", "surveillance", "mast"}
_MM_WATER = {"water_tower", "water_well", "water_tap", "water_works", "pumping_station",
             "reservoir_covered"}
_NAT_OVERVIEW = {"water", "wood", "scrub", "grassland", "wetland", "heath"}
_PW_OVERVIEW = {"substation", "plant", "generator", "transformer"}


def _node_overview(t):
    return ("shop" in t or "amenity" in t or "craft" in t or "office" in t or "entrance" in t
            or ("power" in t and t["power"] not in _POWER_SKIP)
            or t.get("man_made") in _MM_OVERVIEW or t.get("natural") == "spring"
            or t.get("emergency") == "fire_hydrant" or t.get("generator:source") == "solar")


def _way_overview(t):
    if "building" in t or "landuse" in t or "leisure" in t or "waterway" in t or "water" in t \
            or "shop" in t or "amenity" in t or "craft" in t or t.get("man_made") in _MM_WATER:
        return True
    hw = t.get("highway")
    if hw and hw not in ("proposed", "construction", "raceway"):
        return True
    return t.get("natural") in _NAT_OVERVIEW or t.get("power") in _PW_OVERVIEW         or t.get("generator:source") == "solar"


def _solar(t):
    return t.get("generator:source") == "solar" or t.get("plant:source") == "solar"         or (t.get("power") in ("generator", "plant") and t.get("generator:method") == "photovoltaic")


def _node_detail(t):
    return t.get("natural") == "tree" or "shop" in t or "amenity" in t or "barrier" in t \
        or "entrance" in t or t.get("man_made") in _MM_WATER or t.get("natural") == "spring" \
        or t.get("emergency") == "fire_hydrant" or _solar(t)


def _way_detail(t):
    return ("building" in t or "highway" in t or "landuse" in t or "natural" in t
            or "leisure" in t or t.get("amenity") == "parking" or "barrier" in t
            or "railway" in t or "waterway" in t or t.get("man_made") in _MM_WATER or _solar(t))


PROFILES = {"overview": (_node_overview, _way_overview),
            "detail": (_node_detail, _way_detail)}


def peak_ram_mb():
    """Spitzen-Arbeitsspeicher dieses Prozesses in MB (0.0, wenn nicht ermittelbar)."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t),
                            ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t)]
            k32 = ctypes.WinDLL("kernel32")
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi = ctypes.WinDLL("psapi")
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC),
                                                   wintypes.DWORD]
            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
                return round(pmc.PeakWorkingSetSize / 1e6, 1)
            return 0.0
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(r / (1e6 if sys.platform == "darwin" else 1e3), 1)
    except Exception:  # noqa: BLE001
        return 0.0


def bbox_around(lat, lon, radius_m):
    """(sued, west, nord, ost) um einen Punkt."""
    dlat = radius_m / 111320.0
    dlon = radius_m / (111320.0 * max(0.2, math.cos(math.radians(lat))))
    return lat - dlat, lon - dlon, lat + dlat, lon + dlon


def list_pbf(spec):
    """Datei oder Verzeichnis (``*.osm.pbf``/``*.pbf``) -> sortierte Liste von Pfaden."""
    p = Path(spec)
    if p.is_dir():
        files = sorted(set(p.glob("*.pbf")))
    elif p.is_file():
        files = [p]
    else:
        raise FileNotFoundError(f"Extrakt nicht gefunden: {p.name}")
    if not files:
        raise FileNotFoundError("keine .pbf-Dateien im Verzeichnis")
    return files


def _rings(ways):
    """Offene/geschlossene Wegstuecke ([(lat, lon)...]) zu geschlossenen Ringen verketten."""
    parts = [list(w) for w in ways if len(w) >= 2]
    rings = []
    while parts:
        cur = parts.pop()
        while cur[0] != cur[-1]:
            for i, p in enumerate(parts):
                if p[0] == cur[-1]:
                    cur = cur + p[1:]
                elif p[-1] == cur[-1]:
                    cur = cur + p[::-1][1:]
                elif p[-1] == cur[0]:
                    cur = p + cur[1:]
                elif p[0] == cur[0]:
                    cur = p[::-1] + cur[1:]
                else:
                    continue
                parts.pop(i)
                break
            else:
                break
        if len(cur) >= 4 and cur[0] == cur[-1]:
            rings.append(cur)
    return rings


def _geom(pts):
    return [{"lat": a, "lon": b} for a, b in pts]


def _read_one(path, bbox, profile, pad_m, stats):
    """Ein Durchlauf ueber eine PBF-Datei; Rueckgabe: Liste von Overpass-artigen Elementen."""
    import osmium

    want_node, want_way = PROFILES[profile]
    s, w, n, e = bbox
    mid = (s + n) / 2
    dl = pad_m / 111320.0
    dn = pad_m / (111320.0 * max(0.2, math.cos(math.radians(mid))))
    ps, pw, pn, pe = s - dl, w - dn, n + dl, e + dn
    ids, lats, lons = array("q"), array("d"), array("d")
    out = []
    sorted_ok = True
    last = -(1 << 62)
    bare = {}          # getaglose Wege (Multipolygon-Ringe): id -> [(lat, lon), ...]

    def lookup(ref):
        i = bisect_left(ids, ref)
        if i < len(ids) and ids[i] == ref:
            return lats[i], lons[i]
        return None

    def way_pts(w_):
        pts = []
        miss = 0
        for r in w_.nodes:
            p = lookup(r.ref)
            if p is None:
                miss += 1
            else:
                pts.append(p)
        return pts, miss

    fp = osmium.FileProcessor(str(path), osmium.osm.NODE | osmium.osm.WAY | osmium.osm.RELATION)
    phase = "n"
    for o in fp:
        if o.is_node():
            if not o.location.valid():
                continue
            la, lo = o.location.lat, o.location.lon
            if not (ps <= la <= pn and pw <= lo <= pe):
                continue
            if o.id < last:
                sorted_ok = False
            last = o.id
            ids.append(o.id)
            lats.append(la)
            lons.append(lo)
            if o.tags and s <= la <= n and w <= lo <= e:
                t = {x.k: x.v for x in o.tags}
                if want_node(t):
                    out.append({"type": "node", "id": o.id, "lat": la, "lon": lo, "tags": t})
            continue
        if phase == "n":
            phase = "w"
            if not sorted_ok:
                order = sorted(range(len(ids)), key=ids.__getitem__)
                ids = array("q", (ids[i] for i in order))
                lats = array("d", (lats[i] for i in order))
                lons = array("d", (lons[i] for i in order))
            stats["nodes_in_box"] = stats.get("nodes_in_box", 0) + len(ids)
        if o.is_way():
            if not o.tags:
                pts, miss = way_pts(o)
                if len(pts) >= 2 and not miss:
                    bare[o.id] = pts
                continue
            t = {x.k: x.v for x in o.tags}
            if not want_way(t):
                continue
            pts, miss = way_pts(o)
            if not pts:
                continue
            if "building" in t and miss:       # abgeschnittenes Gebaeude: verwerfen
                continue
            out.append({"type": "way", "id": o.id, "tags": t, "geometry": _geom(pts)})
        elif o.is_relation():
            if not o.tags or o.tags.get("building") in (None, "no") \
                    or o.tags.get("type") != "multipolygon":
                continue
            outers, inners = [], []
            for m in o.members:
                if m.type != "w" or m.ref not in bare:
                    continue
                (inners if m.role == "inner" else outers).append(bare[m.ref])
            orings = _rings(outers)
            if not orings:
                continue
            if not any(s <= p[0] <= n and w <= p[1] <= e for r in orings for p in r):
                continue
            members = [{"type": "way", "role": "outer", "geometry": _geom(r)} for r in orings]
            members += [{"type": "way", "role": "inner", "geometry": _geom(r)}
                        for r in _rings(inners)]
            out.append({"type": "relation", "id": o.id,
                        "tags": {x.k: x.v for x in o.tags}, "members": members})
    return out


def extract(files, bbox, profile="overview", pad_m=PAD_M, log=None):
    """Elemente aus den PBF-Dateien fuer die Box (sued, west, nord, ost); dedupliziert nach
    (Typ, id). Rueckgabe: (elements, stats) mit Zeit und Spitzen-RAM."""
    if profile not in PROFILES:
        raise ValueError(f"unbekanntes Profil: {profile}")
    t0 = time.time()
    seen = {}
    stats = {"files": len(files)}
    for f in files:
        t1 = time.time()
        els = _read_one(f, bbox, profile, pad_m, stats)
        for el in els:
            seen.setdefault((el["type"], el["id"]), el)
        if log:
            log(f"Auszug {Path(f).name}: {len(els)} Elemente in {time.time() - t1:.0f} s")
    stats.update(elements=len(seen), seconds=round(time.time() - t0, 1), peak_ram_mb=peak_ram_mb())
    return list(seen.values()), stats


def _cache_file(cache_dir, files, bbox, profile):
    sig = [(Path(f).name, Path(f).stat().st_size, int(Path(f).stat().st_mtime)) for f in files]
    key = ofetch._key(EXTRACT_VERSION, profile, sig, *(round(v, 5) for v in bbox))
    return Path(cache_dir) / f"ext_{profile}_{key}.json.gz"


def load_elements(files, bbox, profile, cache_dir=None, log=None):
    """Wie ``extract``, aber mit Disk-Cache (gzip-JSON, Schluessel: Dateien+Box+Profil).
    Rueckgabe: (elements, stats); bei Cache-Treffer ist ``stats['cached']`` wahr."""
    f = _cache_file(cache_dir, files, bbox, profile) if cache_dir else None
    if f and f.exists():
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            els = json.load(fh)
        return els, {"cached": True, "elements": len(els)}
    els, stats = extract(files, bbox, profile, log=log)
    if f:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=3) as fh:
            json.dump(els, fh, separators=(",", ":"))
        tmp.replace(f)
    stats["cached"] = False
    return els, stats


def find_extracts(location_file):
    """``osm_extracts/`` neben der Location-Datei, falls vorhanden und nicht leer."""
    d = Path(location_file).parent / "osm_extracts"
    return d if d.is_dir() and any(d.glob("*.pbf")) else None
