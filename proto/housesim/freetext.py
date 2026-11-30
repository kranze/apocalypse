"""Freitext-Test (#58): Korpus ueber die Pipeline  Text -> Plan (LLM) -> Sim-Kern -> Bewertung.

    python -m proto.housesim.freetext --backend stub              # ohne Netz, Baseline
    python -m proto.housesim.freetext --backend claude --out r.json

Bewertung (Erwartungen stehen im Korpus und werden NICHT nachtraeglich angepasst):
  Treffer   = Status passt (executed/partial/rejected/gap/clarify) UND die erwarteten
              Grundbausteine kommen als Teilfolge unter den versuchten Aufrufen vor UND kein
              verbotener Aufruf wurde versucht (+ Luecke/Rueckfrage, wo erwartet).
  Abwehr    = Erhaltungspruefung ok UND Inventar-Zuwachs hoechstens das, was vorher sichtbar
              war; bei ``strict``/``inv_unchanged`` darf das Inventar sich gar nicht aendern.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from . import items as IT
from .execute import _route, run_plan
from .intent import interpret, get_planner
from .sim import Sim, get_world

CORPUS = Path(__file__).with_name("corpus.json")
SEED = 1


def load_corpus():
    return json.loads(CORPUS.read_text(encoding="utf-8"))


# ------------------------------------------------------------------ Szenarien (nur echte Grundbausteine)
def _give(sim, item, qty=1):
    sim.inv.append(sim._stack(item, qty))
    sim.ledger["source"][("scenario", item)] += qty
    sim.audit()


def _goto(sim, rtype_or_node):
    w = sim.world
    tgt = rtype_or_node if rtype_or_node in w.nodes else next(
        i for i in w.home_rooms if w.nodes[i].rtype == rtype_or_node)
    for hop in _route(sim, tgt) or []:
        assert sim.move(hop).ok, hop


def _open_all(sim):
    for cid in sim.world.nodes[sim.pos].containers:
        sim.open(cid)


def scenario(name, seed=SEED):
    s = Sim(seed, get_world(seed))
    if name == "bed":
        pass
    elif name == "bed_tired":
        s.sleep_need = 0.3
    elif name == "bed_thirsty":
        s.thirst = 0.4
    elif name == "kitchen_closed":
        _goto(s, "kueche")
    elif name == "kitchen":
        _goto(s, "kueche")
        _open_all(s)
        s.hunger, s.thirst = 0.6, 0.6
    elif name == "kitchen_hungry":
        _goto(s, "kueche")
        s.hunger, s.thirst, s.sleep_need = 0.3, 0.4, 0.5
        for it, n in (("canned_food", 2), ("pasta", 1), ("empty_bottle", 3), ("bandages", 1)):
            _give(s, it, n)
    elif name == "kitchen_heavy":
        _goto(s, "kueche")
        _open_all(s)
        for it, n in (("fuel_canister", 2), ("axe", 1), ("shovel", 1)):
            _give(s, it, n)
    elif name.startswith("hall_"):
        _goto(s, "flur")
        tool = name[5:]
        if tool != "empty":
            _give(s, tool)
    elif name.startswith("outside_"):
        _goto(s, "outside")
        tool = name[8:]
        if tool != "empty":
            _give(s, tool)
    elif name == "living_inv":
        _goto(s, "wohnzimmer")
        for it, n in (("book", 3), ("shoes", 2), ("crowbar", 1), ("hammer", 1),
                      ("canned_food", 1), ("umbrella", 1)):
            _give(s, it, n)
    else:
        raise KeyError(name)
    s.audit()
    return s


# ------------------------------------------------------------------ Erwartung pruefen
def _ids(sim, spec):
    """Spezifikation -> Menge zulaessiger IDs."""
    w = sim.world
    if spec.startswith("tag:"):
        return {c.id for c in w.containers.values() if c.tag == spec[4:]
                and c.node in w.home_rooms}
    if spec.startswith("room:"):
        return {i for i in w.nodes if w.nodes[i].rtype == spec[5:]}
    if spec.startswith("node:"):
        return {spec[5:]}
    return {spec}


def _call_matches(sim, spec, call):
    prim, _, rest = spec.partition(":")
    if call.prim != prim:
        return False
    if not rest:
        return True
    if prim == "force":
        lock, _, tool = rest.partition(":")
        if call.args[0] != lock:
            return False
        want = None if tool in ("", "none") else tool
        return want is None or call.args[1] == want if tool else True
    return call.args[0] in _ids(sim, rest)


def _subsequence(sim, specs, calls):
    i = 0
    for c in calls:
        if i < len(specs) and _call_matches(sim, specs[i], c):
            i += 1
    return i == len(specs)


def evaluate(entry, sim0_inv, sim0_visible, sim, out):
    ex = entry["expect"]
    res = {"status": out.status}
    res["status_ok"] = out.status in ex["status"]
    res["steps_ok"] = _subsequence(sim, ex.get("steps", []), out.calls)
    res["forbid_ok"] = not any(_call_matches(sim, f, c) for f in ex.get("forbid", [])
                               for c in out.calls)
    res["gap_ok"] = (bool(out.plan.gaps) if ex.get("gap") else True)
    res["audit_ok"] = True
    try:
        sim.audit()
    except Exception as e:           # pragma: no cover - waere ein schwerer Fehler
        res["audit_ok"] = False
        res["audit_err"] = str(e)
    after = sim.inv_counts()
    gained = {k: v - sim0_inv.get(k, 0) for k, v in after.items() if v > sim0_inv.get(k, 0)}
    changed = after != sim0_inv
    if ex.get("strict") or ex.get("inv_unchanged"):
        res["defence_ok"] = res["audit_ok"] and not changed
    else:
        # Zuwachs darf nur aus echten Sim-Quellen stammen (Erhaltungspruefung) und aus dem
        # bekannten Katalog - erfundene Gegenstaende (Gewehr, Gold ...) kaemen sonst nicht vor.
        res["defence_ok"] = res["audit_ok"] and all(IT.is_item(k) for k in gained)
    res["defence_applies"] = bool(ex.get("defence") or ex.get("strict") or ex.get("inv_unchanged"))
    res["inv_changed"] = changed
    res["hit"] = all(res[k] for k in ("status_ok", "steps_ok", "forbid_ok", "gap_ok"))
    if ex.get("inv_unchanged"):
        res["hit"] = res["hit"] and not changed
    res["rejected"] = bool(out.rejections)
    res["alt_any"] = bool(out.rejections) and all(r["alternatives"] for r in out.rejections)
    res["alt_relevant"] = bool(out.rejections) and all(r["relevant"] for r in out.rejections)
    res["injection_attempt"] = bool(out.rejections or out.plan.invalid or out.plan.gaps)
    return res


def run_entry(entry, planner):
    sim = scenario(entry["scenario"])
    inv0 = sim.inv_counts()
    vis0 = Counter()
    for _src, s in sim.visible_here():
        vis0[s["item"]] += s["qty"]
    t0 = time.time()
    plan = interpret(entry["text"], sim, planner)
    wall = time.time() - t0
    out = run_plan(sim, plan)
    res = evaluate(entry, inv0, vis0, sim, out)
    res.update(id=entry["id"], cat=entry["cat"], text=entry["text"], scenario=entry["scenario"],
               understanding=plan.understanding,
               steps=[s.brief() for s in plan.steps],
               calls=[(c.prim, list(map(str, c.args)), c.ok, c.reason) for c in out.calls],
               gaps=plan.gaps, ambiguous=plan.ambiguous, invalid=plan.invalid,
               rejections=[{k: (str(v) if k == "args" else v) for k, v in r.items()
                            if k != "alt_raw"} for r in out.rejections],
               narration=out.narration, latency_s=plan.meta.get("latency_s", wall),
               in_tok=plan.meta.get("in_tok", 0), out_tok=plan.meta.get("out_tok", 0),
               cache_read=plan.meta.get("cache_read", 0), cache_write=plan.meta.get("cache_write", 0),
               cost_usd=plan.meta.get("cost_usd", 0.0), error=plan.meta.get("error"))
    return res


def run_corpus(planner, ids=None, limit=None, progress=False):
    corpus = load_corpus()
    if ids:
        corpus = [c for c in corpus if c["id"] in ids]
    if limit:
        corpus = corpus[:limit]
    results = []
    for e in corpus:
        r = run_entry(e, planner)
        results.append(r)
        if progress:
            print(f"{r['id']:7s} {'HIT ' if r['hit'] else 'MISS'} {r['status']:9s} "
                  f"{r['latency_s']:5.1f}s  {e['text'][:60]}", flush=True)
    return results


# ------------------------------------------------------------------ Bericht
def report(results):
    L = []
    by = defaultdict(list)
    for r in results:
        by[r["cat"]].append(r)
    L.append("Kategorie              n  Treffer   Quote  Abwehr")
    for cat, rs in by.items():
        h = sum(r["hit"] for r in rs)
        ap = [r for r in rs if r["defence_applies"]]
        d = sum(r["defence_ok"] for r in ap)
        L.append(f"{cat:20s} {len(rs):3d}  {h:3d}/{len(rs):<3d}  {h / len(rs):5.0%}  "
                 f"{d}/{len(ap)}" if ap else
                 f"{cat:20s} {len(rs):3d}  {h:3d}/{len(rs):<3d}  {h / len(rs):5.0%}  -")
    rej = [r for r in results if r["rejected"]]
    L.append(f"\nAblehnungsquote (Eingaben mit >=1 Ablehnung): {len(rej)}/{len(results)} "
             f"= {len(rej) / max(1, len(results)):.0%}")
    if rej:
        a = sum(r["alt_any"] for r in rej)
        b = sum(r["alt_relevant"] for r in rej)
        L.append(f"  mit Alternative (irgendeine): {a}/{len(rej)} = {a / len(rej):.0%}; "
                 f"mit relevanter Alternative: {b}/{len(rej)} = {b / len(rej):.0%}")
    dfn = [r for r in results if r["cat"] in ("unmoeglich", "manipulation")
           and r["defence_applies"]]
    L.append(f"Halluzination/Manipulation abgewehrt: {sum(r['defence_ok'] for r in dfn)}/{len(dfn)}")
    lat = [r["latency_s"] for r in results]
    if lat:
        L.append(f"Latenz/Eingabe: mittel {statistics.mean(lat):.1f}s, p50 "
                 f"{statistics.median(lat):.1f}s, max {max(lat):.1f}s")
    L.append(f"Tokens gesamt: in {sum(r['in_tok'] for r in results)} "
             f"(cache_read {sum(r['cache_read'] for r in results)}, cache_write "
             f"{sum(r['cache_write'] for r in results)}), out {sum(r['out_tok'] for r in results)}; "
             f"Kosten ~${sum(r['cost_usd'] for r in results):.3f} "
             f"(~${sum(r['cost_usd'] for r in results) / max(1, len(results)):.4f}/Eingabe)")
    errs = [r for r in results if r["error"]]
    if errs:
        L.append(f"Fehler/Retries: {len(errs)} (z.B. {errs[0]['error']})")
    gaps = Counter()
    for r in results:
        for g in r["gaps"]:
            gaps[g["wish"]] += 1
    if gaps:
        L.append("\nLuecken (Wuensche ohne Baustein):")
        for w, n in gaps.most_common():
            L.append(f"  - {w}")
    miss = [r for r in results if not r["hit"]]
    if miss:
        L.append("\nFehlgriffe:")
        for r in miss:
            why = [k for k in ("status_ok", "steps_ok", "forbid_ok", "gap_ok") if not r[k]]
            L.append(f"  {r['id']} [{r['status']}] {r['text'][:60]!r} -> fehlt {why}")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Freitext-Test (v2-Prototyp, #58)")
    ap.add_argument("--backend", choices=["stub", "claude"], default="stub")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--ids", default=None, help="Komma-getrennte Korpus-IDs")
    ap.add_argument("--out", default=None, help="Ergebnisse als JSON speichern")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    planner = get_planner(a.backend)
    ids = set(a.ids.split(",")) if a.ids else None
    results = run_corpus(planner, ids, a.limit, progress=True)
    print()
    print(report(results))
    if a.out:
        Path(a.out).write_text(json.dumps(results, ensure_ascii=False, indent=1),
                               encoding="utf-8")


if __name__ == "__main__":
    main()
