"""Diagnose der OSM-Weltquelle (#84): je Gebaeude Ergebnis und Grund, dazu Zaehler.

    python -m proto.worldgen.osmworld.diagnose --location <start_location.json> --cache-dir <dir> [--seed 42]

Gibt nur Zaehler und Gruende aus (keine Koordinaten, keine Namen). ``count_by_reason`` ist auch fuer
Tests mit dem synthetischen Fixture nutzbar."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path


def count_by_reason(report):
    """Zaehler (status, reason) fuer Gebaeude voll im Gebiet und fuer alle."""
    inside, allb = Counter(), Counter()
    for r in report:
        key = f"{r['status']}:{r['reason'].split('=')[0]}" if r["reason"] else r["status"]
        allb[key] += 1
        if r["fully_inside"]:
            inside[key] += 1
    return inside, allb


def run(raw, lat, lon, radius_m=200, seed=42):
    from .build import generate_osm_from_raw
    report = []
    generate_osm_from_raw(raw, lat, lon, radius_m, seed, report=report)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--location", required=True)
    ap.add_argument("--cache-dir", required=True)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args(argv)
    from . import fetch
    loc = json.loads(Path(a.location).read_text(encoding="utf-8"))
    lat, lon, raw = fetch.load(loc, Path(a.cache_dir))
    report = run(raw, lat, lon, float(loc.get("radius_m", 200)), a.seed)
    inside, allb = count_by_reason(report)
    nin = sum(inside.values())
    print(f"Gebaeude gesamt {len(report)}, voll im Gebiet {nin}")
    print("-- voll im Gebiet:")
    for k, v in sorted(inside.items()):
        print(f"  {k:40s} {v}")
    print("-- alle:")
    for k, v in sorted(allb.items()):
        print(f"  {k:40s} {v}")
    bad = sum(v for k, v in inside.items() if not k.startswith(("enterable", "open", "partial")))
    print(f"NICHT begehbar (voll im Gebiet): {bad}")


if __name__ == "__main__":
    main()
