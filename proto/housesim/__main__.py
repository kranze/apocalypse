"""CLI: python -m proto.housesim --seeds 20 [--strategy NAME] [-v]"""
from __future__ import annotations

import argparse

from .bots import STRATEGIES
from .runner import gate, run_all, table


def main(argv=None):
    ap = argparse.ArgumentParser(description="Haus-Bot-Test (v2-Prototyp, #57)")
    ap.add_argument("--seeds", type=int, default=20, help="Anzahl Seeds (1..N)")
    ap.add_argument("--first", type=int, default=1, help="erster Seed")
    ap.add_argument("--strategy", choices=sorted(STRATEGIES), default=None)
    ap.add_argument("--catalog", action="store_true",
                    help="Behaelter zusaetzlich aus der Objekt-DB fuellen (#74); Standard: nur alt")
    ap.add_argument("-v", action="store_true", help="je Lauf eine Zeile")
    a = ap.parse_args(argv)
    seeds = list(range(a.first, a.first + a.seeds))
    res = run_all(seeds, [a.strategy] if a.strategy else None, legacy_only=not a.catalog)
    if a.v:
        for n, rs in res.items():
            for r in rs:
                print(f"{n:30s} seed {r['seed']:3d} {'lebt' if r['alive'] else 'tot ':4s} "
                      f"{r['days']:4.1f} d {r['cause']:10s} {r['explain']}")
    print(table(res))
    text, _ok = gate(res)
    print(text)


if __name__ == "__main__":
    main()
