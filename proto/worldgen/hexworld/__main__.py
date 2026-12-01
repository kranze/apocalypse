"""CLI: python -m proto.worldgen.hexworld build-overview --location local/start_location.json
--radius-km 5

Adresse/Koordinaten stehen nur in der lokalen Datei; Cache und Ergebnis unter ``local/``."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from ..osmworld import fetch as ofetch
from . import fetch as hfetch
from .store import OverviewDB


def build_overview(location, radius_km, out, cache_dir, tile_res=hfetch.TILE_RES, post=None,
                   log=print):
    """Uebersicht bauen; ``location`` ist ein Dict mit ``lat``/``lon`` oder ``address``."""
    if "lat" in location and "lon" in location:
        lat0, lon0 = float(location["lat"]), float(location["lon"])
    else:
        lat0, lon0 = ofetch.geocode(location["address"], cache_dir)
    radius_m = radius_km * 1000.0
    t0 = time.time()
    kw = {"post": post} if post else {}
    elements = hfetch.fetch_overview(lat0, lon0, radius_m, cache_dir, tile_res, log=log, **kw)
    t1 = time.time()
    db = OverviewDB.build(out, elements, lat0, lon0, radius_m,
                          {"tile_res": tile_res, "query_version": hfetch.QUERY_VERSION})
    counts = db.meta()["counts"]
    db.close()
    stats = {"radius_km": radius_km, "elements": len(elements), **counts,
             "fetch_s": round(t1 - t0, 1), "build_s": round(time.time() - t1, 1),
             "db_mb": round(Path(out).stat().st_size / 1e6, 1)}
    return stats


def main(argv=None):
    ap = argparse.ArgumentParser(prog="hexworld")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build-overview", help="OSM-Uebersicht fuer einen Umkreis bauen")
    b.add_argument("--location", required=True, help="JSON mit address oder lat/lon (nur lokal)")
    b.add_argument("--radius-km", type=float, default=5.0)
    b.add_argument("--out", help="Ziel-DB (Standard: overview.sqlite neben der Location-Datei)")
    b.add_argument("--cache-dir", help="Overpass-Cache (Standard: osm_cache/overview neben der "
                                       "Location-Datei)")
    b.add_argument("--tile-res", type=int, default=hfetch.TILE_RES)
    a = ap.parse_args(argv)
    loc_path = Path(a.location)
    loc = json.loads(loc_path.read_text(encoding="utf-8"))
    out = a.out or str(loc_path.parent / "overview.sqlite")
    cache = a.cache_dir or str(loc_path.parent / "osm_cache" / "overview")
    stats = build_overview(loc, a.radius_km, out, cache, a.tile_res)
    print(json.dumps(stats))


if __name__ == "__main__":
    main()
