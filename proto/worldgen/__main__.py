"""CLI: python -m proto.worldgen --seed 42 --out proto/worldgen/out"""
from __future__ import annotations

import argparse
from pathlib import Path

from . import dumps, generate, render_html


def main(argv=None):
    ap = argparse.ArgumentParser(description="Startgebiet-Generator (Prototyp)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="proto/worldgen/out")
    ap.add_argument("--rotate-start", type=float, default=0.0,
                    help="Starthaus-Grundstueck um diesen Winkel (Grad) drehen (eigener Frame, #76)")
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    js = dumps(generate(a.seed, a.rotate_start))
    jp = out / f"start_area_{a.seed}.json"
    hp = out / f"start_area_{a.seed}.html"
    with open(jp, "w", encoding="utf-8", newline="\n") as f:
        f.write(js)
    with open(hp, "w", encoding="utf-8", newline="\n") as f:
        f.write(render_html(js, a.seed))
    print(jp)
    print(hp)


if __name__ == "__main__":
    main()
