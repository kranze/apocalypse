"""Fasst Laeufe des Haiku-Testspielers (``runs/llm_player/*.json``) zu einer Markdown-Tabelle zusammen (#79).

    python -m proto.housesim.llm_player_report [VERZEICHNIS|DATEIEN...]
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from .llm_player import RUNS


def load(paths):
    files = []
    for p in paths or [RUNS]:
        p = Path(p)
        files += sorted(p.glob("*.json")) if p.is_dir() else [p]
    out = []
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and "outcome" in d and "metrics" in d:
            d["_file"] = f.name
            out.append(d)
    return out


def _pct(x):
    return "-" if x is None else f"{x:.0%}"


def render(runs):
    if not runs:
        return "Keine Läufe gefunden."
    runs = sorted(runs, key=lambda d: (d["run"]["style"], d["run"]["seed"], d["run"]["started"]))
    L = ["| Stil | Seed | Züge | Spielzeit | Ausgang | Freitext abgelehnt | Lücken | Fehler | Bilanz | "
         "Leichen | Tiere | Kontakte | Posts | Kosten |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    reasons, gaps = Counter(), Counter()
    cost = 0.0
    for d in runs:
        o, m, c, r = d["outcome"], d["metrics"], d["cost"], d["run"]
        out = ("tot: " + str(o.get("cause"))) if not o["alive"] else str(o.get("stopped"))
        ft = f"{m['freetext_rejected']}/{m['freetext_turns']} ({_pct(m['freetext_reject_rate'])})"
        L.append(f"| {r['style']} | {r['seed']} | {o['turns']} | T{o['day']} {o['clock']} | {out} | {ft} | "
                 f"{m['gaps']} | {len(d['errors'])} | {m['ledger_violations']} | "
                 f"{m['corpses_discovered']} | {m['pets_met']}/{m['pets_following']} | "
                 f"{m['survivor_contacts']} | {m['posts']} | ${c['total_usd']:.3f} |")
        cost += c["total_usd"]
        for k, v in d.get("top_reject_reasons", []):
            reasons[k] += v
        for k, v in d.get("top_gaps", []):
            gaps[k] += v
    L += ["", f"{len(runs)} Läufe, Gesamtkosten ${cost:.3f}.", "", "## Häufigste Ablehnungsgründe", ""]
    L += [f"- {v}x {k}" for k, v in reasons.most_common(10)] or ["- keine"]
    L += ["", "## Häufigste Lücken", ""]
    L += [f"- {v}x {k}" for k, v in gaps.most_common(10)] or ["- keine"]
    errs = [(d["_file"], e) for d in runs for e in d["errors"]][:10]
    if errs:
        L += ["", "## Fehler (erste 10)", ""]
        L += [f"- {f} Zug {e.get('turn')} [{e.get('where')}]: {e.get('error')}" for f, e in errs]
    return "\n".join(L)


def main(argv=None):
    print(render(load(argv if argv is not None else sys.argv[1:])))
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    sys.exit(main())
