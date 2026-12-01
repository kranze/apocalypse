"""CLI: python -m proto.worldgen --seed 42 --out proto/worldgen/out

Zweite Weltquelle (#81): python -m proto.worldgen --source osm --location local/start_location.json
--out local/world   (Adresse/Koordinaten stehen nur in der lokalen Datei, Cache neben ihr)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import dumps, generate, render_html


def main(argv=None):
    ap = argparse.ArgumentParser(description="Startgebiet-Generator (Prototyp)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="proto/worldgen/out")
    ap.add_argument("--rotate-start", type=float, default=0.0,
                    help="Starthaus-Grundstueck um diesen Winkel (Grad) drehen (eigener Frame, #76)")
    ap.add_argument("--source", choices=("gen", "osm"), default="gen",
                    help="gen = fiktiver Generator, osm = echter Ort aus OpenStreetMap (#81)")
    ap.add_argument("--location", help="--source osm: JSON mit address/radius_m (nur lokal, nie committen)")
    ap.add_argument("--cache-dir", help="--source osm: Cache fuer Nominatim/Overpass "
                                        "(Standard: osm_cache neben der Location-Datei)")
    ap.add_argument("--extracts", help="--source osm: Geofabrik-.osm.pbf-Datei/Verzeichnis statt "
                                       "Overpass (Standard: osm_extracts neben der Location-Datei)")
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    jp = out / f"start_area_{a.seed}.json"
    if a.source == "osm":
        if not a.location:
            ap.error("--source osm braucht --location")
        from .osmworld.build import generate_osm
        loc_path = Path(a.location)
        with open(loc_path, encoding="utf-8") as f:
            loc = json.load(f)
        cache = Path(a.cache_dir) if a.cache_dir else loc_path.parent / "osm_cache"
        from .hexworld.extract import find_extracts
        ext = a.extracts or find_extracts(loc_path)
        data = generate_osm(loc, a.seed, cache, extracts=ext)
        with open(jp, "w", encoding="utf-8", newline="\n") as f:
            f.write(dumps(data))
        print(jp)
        return
    js = dumps(generate(a.seed, a.rotate_start))
    hp = out / f"start_area_{a.seed}.html"
    with open(jp, "w", encoding="utf-8", newline="\n") as f:
        f.write(js)
    with open(hp, "w", encoding="utf-8", newline="\n") as f:
        f.write(render_html(js, a.seed))
    print(jp)
    print(hp)


if __name__ == "__main__":
    main()
