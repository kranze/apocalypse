"""Replay einer Sitzung OHNE LLM (#60): das Log speichert je Zug die akzeptierten Intentionen
(Schritte inkl. eingefrorener Aktions-Definitionen). Mit gleichem Seed ergibt die erneute
Ausfuehrung ueber den Sim-Kern exakt denselben Verlauf (alle Zufaelle sind geseedet)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .execute import run_plan
from .intent import Plan, Step
from .sim import Sim, get_world


def replay(path):
    recs = [json.loads(ln) for ln in Path(path).read_text(encoding="utf-8").splitlines()
            if ln.strip()]
    start = next(r for r in recs if r.get("kind") == "start")
    sim = Sim(start["seed"], get_world(start["seed"]))
    for r in recs:
        if r.get("kind") != "turn" or r.get("status") in ("cancelled", "clarify") \
                or not r.get("plan"):
            continue
        plan = Plan(text=r.get("input", ""), steps=[Step(**d) for d in r["plan"]])
        run_plan(sim, plan)
        sim.audit()
    return sim


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    sim = replay(argv[0])
    print(json.dumps(sim.summary(), ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
