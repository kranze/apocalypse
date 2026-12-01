"""CLI: python -m proto.worldgen.hexworld build-overview --location local/start_location.json
--radius-km 5

Adresse/Koordinaten stehen nur in der lokalen Datei; Cache und Ergebnis unter ``local/``."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from ..osmworld import fetch as ofetch
from . import extract as hextract
from . import fetch as hfetch
from .store import OverviewDB


def build_overview(location, radius_km, out, cache_dir, tile_res=hfetch.TILE_RES, post=None,
                   log=print, extracts=None):
    """Uebersicht bauen; ``location`` ist ein Dict mit ``lat``/``lon`` oder ``address``.
    ``extracts`` (PBF-Datei oder Verzeichnis) ersetzt Overpass durch lokale Geofabrik-Auszuege."""
    if "lat" in location and "lon" in location:
        lat0, lon0 = float(location["lat"]), float(location["lon"])
    else:
        lat0, lon0 = ofetch.geocode(location["address"], cache_dir)
    radius_m = radius_km * 1000.0
    t0 = time.time()
    kw = {"post": post} if post else {}
    estats = {}
    if extracts:
        files = hextract.list_pbf(extracts)
        elements, estats = hextract.load_elements(
            files, hextract.bbox_around(lat0, lon0, radius_m), "overview",
            Path(cache_dir) / "extract", log=log)
    else:
        elements = hfetch.fetch_overview(lat0, lon0, radius_m, cache_dir, tile_res, log=log, **kw)
    t1 = time.time()
    db = OverviewDB.build(out, elements, lat0, lon0, radius_m,
                          {"tile_res": tile_res, "query_version": hfetch.QUERY_VERSION,
                           "source": "extract" if extracts else "overpass"})
    counts = db.meta()["counts"]
    db.close()
    stats = {"radius_km": radius_km, "elements": len(elements), **counts,
             "fetch_s": round(t1 - t0, 1), "build_s": round(time.time() - t1, 1),
             "db_mb": round(Path(out).stat().st_size / 1e6, 1)}
    if extracts:
        stats["extract"] = estats
        stats["peak_ram_mb"] = hextract.peak_ram_mb()
    return stats


def materialize(overview, save, seed=42, ring=1, building=None, poi=None, want=None,
                extracts=None, detail_radius_m=700.0, cache_dir=None, log=print):
    """Zellen anlegen und im Spielstand ``save`` (SQLite) speichern: Startzelle + ``ring`` Ringe,
    optional ein Gebaeude/POI (alle beruehrten Zellen) oder der naechste Ort eines Typs
    (``want``, z. B. ``pharmacy``). Rueckgabe: Zaehler und Zeiten (keine Koordinaten)."""
    import statistics

    from . import cells as hcells
    db = OverviewDB(overview)
    srcs = []
    if extracts:
        lat, lon = db.meta()["origin"]
        srcs.append(hcells.ExtractSource(hextract.list_pbf(extracts), lat, lon, detail_radius_m,
                                         cache_dir, log=log))
    srcs.append(hcells.OverviewSource(db))
    cw = hcells.CellWorld(hcells.CompositeSource(*srcs), db, hcells.CellStore(save), seed)
    t0 = time.time()
    start = cw.start_cell()
    new = list(cw.ensure_ring(start, ring)) if ring >= 0 else []
    out = {"start_cell_s": round(time.time() - t0, 2), "ring": ring}
    place = None
    if want:
        place = next((p for p in cw.find_places(want, start, 8) if not p["materialized"]), None)
        if place:
            building = place["id"]
    if building or poi:
        t1 = time.time()
        got = cw.materialize_place(building) if building else cw.materialize_poi(poi)
        new += got
        out["place"] = {"dist_m": place["dist_m"] if place else None, "new_cells": len(got),
                        "s": round(time.time() - t1, 2)}
    ts = [t for _c, t, _n in cw.timings]
    out.update({"cells": len(cw.materialized()), "generated": len(ts),
                "gen_avg_s": round(statistics.mean(ts), 2) if ts else None,
                "gen_max_s": round(max(ts), 2) if ts else None,
                "save_mb": round(Path(save).stat().st_size / 1e6, 2)})
    cw.close()
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="hexworld")
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("materialize", help="Hexfelder anlegen und im Spielstand speichern (#88)")
    m.add_argument("--overview", required=True, help="Uebersichts-DB (build-overview)")
    m.add_argument("--save", required=True, help="Spielstand-SQLite, z. B. local/saves/welt.sqlite")
    m.add_argument("--seed", type=int, default=42)
    m.add_argument("--ring", type=int, default=1, help="Ringe um die Startzelle (-1: keine)")
    m.add_argument("--building", help="Gebaeude-ID (w123/r123): alle beruehrten Zellen anlegen")
    m.add_argument("--poi", help="POI-ID: Gebaeude bzw. Zelle des POI anlegen")
    m.add_argument("--want", help="naechsten Ort dieses Typs anlegen (supermarket, pharmacy)")
    m.add_argument("--extracts", help="PBF-Auszuege fuer Detail-Daten (sonst Uebersichtsdaten)")
    m.add_argument("--detail-radius-m", type=float, default=700.0)
    m.add_argument("--cache-dir", help="Cache der Detail-Auszuege (Standard: extract_cache neben --save)")
    b = sub.add_parser("build-overview", help="OSM-Uebersicht fuer einen Umkreis bauen")
    b.add_argument("--location", required=True, help="JSON mit address oder lat/lon (nur lokal)")
    b.add_argument("--radius-km", type=float, default=5.0)
    b.add_argument("--out", help="Ziel-DB (Standard: overview.sqlite neben der Location-Datei)")
    b.add_argument("--cache-dir", help="Overpass-Cache (Standard: osm_cache/overview neben der "
                                       "Location-Datei)")
    b.add_argument("--tile-res", type=int, default=hfetch.TILE_RES)
    b.add_argument("--extracts", help="Geofabrik-.osm.pbf-Datei oder Verzeichnis (Standard: "
                                      "osm_extracts neben der Location-Datei, falls vorhanden)")
    b.add_argument("--overpass", action="store_true",
                   help="Rueckfall: Overpass statt lokaler Auszuege (oeffentliche Server lehnen "
                        "automatisierte Nutzung ab)")
    q = sub.add_parser("assign-pois", help="Knoten-POIs den Gebaeuden zuordnen (#86), fuer eine "
                                           "bestehende Uebersichts-DB (am besten auf einer Kopie)")
    q.add_argument("--overview", required=True)
    q.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "assign-pois":
        db = OverviewDB(a.overview)
        print(json.dumps(db.assign_node_pois(dry_run=a.dry_run)))
        db.close()
        return
    if a.cmd == "materialize":
        cache = a.cache_dir or Path(a.save).parent / "extract_cache"
        print(json.dumps(materialize(a.overview, a.save, a.seed, a.ring, a.building, a.poi, a.want,
                                     a.extracts, a.detail_radius_m, cache)))
        return
    loc_path = Path(a.location)
    loc = json.loads(loc_path.read_text(encoding="utf-8"))
    out = a.out or str(loc_path.parent / "overview.sqlite")
    cache = a.cache_dir or str(loc_path.parent / "osm_cache" / "overview")
    ext = None if a.overpass else (a.extracts or hextract.find_extracts(loc_path))
    if not ext and not a.overpass:
        ap.error("keine Auszuege: --extracts angeben, osm_extracts/ neben die Location-Datei "
                 "legen oder --overpass waehlen")
    stats = build_overview(loc, a.radius_km, out, cache, a.tile_res, extracts=ext)
    print(json.dumps(stats))


if __name__ == "__main__":
    main()
