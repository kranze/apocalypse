"""Ausfuehrung eines Plans im Sim-Kern (#58). Hier geschieht jede Wirkung - und nur ueber die
Grundbausteine von ``Sim``. Der Executor erfindet nichts: er expandiert nur Filter ("nimm alles
Nicht-Verderbliche") ueber das, was der Sim-Kern tatsaechlich sichtbar haelt, und routet
Mehrschritt-Wege ueber echte move()-Aufrufe. Antworten/Alternativen stammen aus Result-Objekten
und ``Sim.options()``."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from . import actions as ACT
from . import effects as FX
from . import items as IT
from .sim import Sim

# welche Optionen sind als Alternative zu einem abgelehnten Baustein "relevant"?
RELATED = {"take": {"take", "open"}, "open": {"open", "force", "move"},
           "force": {"force", "open"}, "move": {"move", "force", "open"},
           "consume": {"consume", "take", "open"}, "drop": {"drop"},
           "sleep": {"wait"}, "wait": {"wait", "sleep"}}


@dataclass
class Call:
    prim: str
    args: tuple
    ok: bool
    reason: str
    minutes: float
    step: int
    info: dict = field(default_factory=dict)   # Result.info des Sim-Kerns (z.B. contents)


@dataclass
class Outcome:
    plan: object
    calls: list = field(default_factory=list)       # alle versuchten Primitive (Call)
    rejections: list = field(default_factory=list)  # dict(step, call, reason, alternatives, relevant)
    skipped: list = field(default_factory=list)     # Schritte ohne Wirkung (schon geoeffnet ...)
    not_run: list = field(default_factory=list)     # nach einer Ablehnung nicht mehr ausgefuehrt
    status: str = "empty"
    narration: str = ""
    clarify_options: list = field(default_factory=list)

    @property
    def ok_calls(self):
        return [c for c in self.calls if c.ok]


def _matches(filt, item, is_inv):
    inf = IT.info(item)
    food = inf.get("kcal", 0) > 0
    perish = bool(inf.get("hl"))
    if filt == "everything":
        return True
    if filt == "food":
        return food
    if filt == "nonperishable_food":
        return food and not perish
    if filt == "nonperishable":
        return not perish
    if filt == "water":
        return inf.get("water", 0) > 0
    if filt == "tools":
        return inf.get("force", 0) > 0
    if filt == "medicine":
        return inf.get("heal", 0) > 0
    if filt == "junk":
        return not (food or inf.get("water") or inf.get("heal") or inf.get("force")
                    or inf.get("cap") or inf.get("key") or inf.get("stove") or inf.get("gas")
                    or item in ("flashlight", "batteries", "rope", "fuel_canister", "candle",
                                "empty_bottle"))
    return False


def _route(sim, target):
    """Kuerzester Weg (Knotenliste ohne Start) ueber den Graphen, Schloesser ignoriert (der
    Sim-Kern lehnt am gesperrten Hop ab)."""
    if target == sim.pos:
        return []
    prev = {sim.pos: None}
    dq = deque([sim.pos])
    while dq:
        u = dq.popleft()
        for v in sim.world.adj[u]:
            if v not in prev:
                prev[v] = u
                dq.append(v)
    if target not in prev:
        return None
    path = []
    n = target
    while n != sim.pos:
        path.append(n)
        n = prev[n]
    return path[::-1]


def alternatives(sim, prim, target=None, limit=5):
    """Alternativen aus options() (Sim-Kern-Wahrheit): zuerst gleicher Baustein/Ziel, dann
    verwandte Bausteine. Rueckgabe (liste, relevant:bool)."""
    opts = sim.options()
    rel = RELATED.get(prim, {prim})
    scored = []
    for o in opts:
        if o["prim"] == "wait":
            continue
        s = 0
        if o["prim"] == prim:
            s += 2
        if target and (o["args"] and (o["args"][0] == target
                                      or o["args"][0] == "lock:" + str(target))):
            s += 3
        if o["prim"] in rel:
            s += 1
        if prim in ("force", "open") and o["prim"] in ("force", "open") and \
                o["args"] and "lock" in str(o["args"][0]) + o["note"].lower():
            s += 1
        if s:
            scored.append((-s, o["minutes"], o["prim"], str(o["args"]), o))
    scored.sort(key=lambda x: x[:4])
    alts = [x[4] for x in scored[:limit]]
    relevant = any(a["prim"] in rel for a in alts)
    return alts, relevant


def describe(o):
    m = o["minutes"] if "minutes" in o else o["min"]   # options() bzw. Zustandsauszug
    return f"{o['note']} ({m:g} min)"


def _try(sim, out, i, prim, args, **kw):
    r = FX.apply_primitive(sim, prim, args)        # Grundbaustein -> Wirkung (#60)
    out.calls.append(Call(prim, tuple(args) if not kw else tuple(args) + tuple(kw.values()),
                          r.ok, r.reason, r.minutes, i, dict(r.info)))
    return r


def run_plan(sim: Sim, plan) -> Outcome:
    out = Outcome(plan=plan)
    plan = plan
    steps = plan.steps
    for i, st in enumerate(steps):
        if not sim.alive:
            out.not_run += steps[i:]
            break
        r = _exec_step(sim, out, i, st)
        if r is not None:       # Ablehnung -> abbrechen (Folgeschritte haengen davon ab)
            out.not_run += steps[i + 1:]
            break
    for inv in plan.invalid:           # Schicht 1: ID nicht im Zustandsauszug -> wie Ablehnung
        if inv.get("prim"):
            alts, rel = alternatives(sim, inv["prim"], inv.get("target"))
            out.rejections.append(dict(step=-1, prim=inv["prim"], args=(inv.get("target"),),
                                       reason=inv["why"], layer="validator",
                                       alternatives=[describe(a) for a in alts],
                                       alt_raw=alts, relevant=rel))
    out.status = _status(out)
    out.narration = narrate(sim, out)
    return out


def _reject(sim, out, i, st, call):
    alts, rel = alternatives(sim, st.prim, st.target or st.item)
    out.rejections.append(dict(step=i, prim=call.prim, args=call.args, reason=call.reason,
                               alternatives=[describe(a) for a in alts], alt_raw=alts,
                               relevant=rel))
    return call


def _exec_action(sim, out, i, st):
    """Aktion = Daten (Definition) -> Wirkungen -> Sim-Kern. Rejected: nichts ist passiert;
    partial: ein Teil lief (Zeit/Zustand ist gebucht), der Rest wurde abgelehnt."""
    res = ACT.run_action(sim, st.definition, st.args)
    info = {"facts": res.facts, "provisional": res.provisional, "status": res.status,
            "outcome": res.outcome, "new": st.new}
    ok = res.status != "rejected"
    out.calls.append(Call("action", (st.action,), ok, res.reason, res.minutes, i, info))
    if res.status == "executed":
        return None
    if res.status == "rejected":
        sim.stats["rejected"] += 1
        return _reject(sim, out, i, st, out.calls[-1])
    out.rejections.append(dict(step=i, prim="action", args=(st.action,), reason=res.reason,
                               alternatives=[], alt_raw=[], relevant=False))
    return out.calls[-1]


def _exec_step(sim, out, i, st):
    p = st.prim
    if p == "action":
        return _exec_action(sim, out, i, st)
    if p == "move":
        path = _route(sim, st.target)
        if path is None:
            c = Call("move", (st.target,), False, f"{st.target} ist nicht erreichbar", 0.0, i)
            out.calls.append(c)
            sim.stats["rejected"] += 1
            return _reject(sim, out, i, st, c)
        if not path:
            out.skipped.append((i, f"schon in {st.target}"))
            return None
        for hop in path:
            r = _try(sim, out, i, "move", (hop,))
            if not r.ok:
                return _reject(sim, out, i, st, out.calls[-1])
        return None
    if p == "open":
        if st.target in sim.contents:
            out.skipped.append((i, f"{st.target} schon geoeffnet"))
            return None
        c = sim.world.containers.get(st.target)
        if c is not None and c.node != sim.pos:        # erst hingehen (Executor-Routing)
            for hop in (_route(sim, c.node) or []):
                r = _try(sim, out, i, "move", (hop,))
                if not r.ok:
                    return _reject(sim, out, i, st, out.calls[-1])
        r = _try(sim, out, i, "open", (st.target,))
        return None if r.ok else _reject(sim, out, i, st, out.calls[-1])
    if p == "take":
        if st.filter:
            pool = {}
            for src, s in sim.visible_here():
                if _matches(st.filter, s["item"], False):
                    pool[s["item"]] = pool.get(s["item"], 0) + s["qty"]
            if not pool:
                c = Call("take", (st.filter,), False,
                         f"hier ist nichts sichtbar, das zu '{st.filter}' passt "
                         "(Behaelter geoeffnet?)", 0.0, i)
                out.calls.append(c)
                sim.stats["rejected"] += 1
                return _reject(sim, out, i, st, c)
            rej = None
            for item, n in sorted(pool.items()):
                r = _try(sim, out, i, "take", (item, n))
                if not r.ok and rej is None:
                    rej = _reject(sim, out, i, st, out.calls[-1])
            return None   # Teil-Ablehnungen sind dokumentiert, Plan laeuft weiter
        r = _try(sim, out, i, "take", (st.item, st.qty or 1))
        return None if r.ok else _reject(sim, out, i, st, out.calls[-1])
    if p == "drop":
        if st.filter:
            inv = sim.inv_counts()
            todo = [(it, n) for it, n in inv.items() if _matches(st.filter, it, True)]
            if not todo:
                c = Call("drop", (st.filter,), False, "nichts Passendes im Gepaeck", 0.0, i)
                out.calls.append(c)
                sim.stats["rejected"] += 1
                return _reject(sim, out, i, st, c)
            for it, n in todo:
                r = _try(sim, out, i, "drop", (it, n))
                if not r.ok:
                    return _reject(sim, out, i, st, out.calls[-1])
            return None
        r = _try(sim, out, i, "drop", (st.item, st.qty or 1))
        return None if r.ok else _reject(sim, out, i, st, out.calls[-1])
    if p == "force":
        r = _try(sim, out, i, "force", (st.target, st.tool))
        return None if r.ok else _reject(sim, out, i, st, out.calls[-1])
    if p == "consume":
        r = _try(sim, out, i, "consume", (st.item, st.qty or 1))
        return None if r.ok else _reject(sim, out, i, st, out.calls[-1])
    if p == "wait":
        r = _try(sim, out, i, "wait", (st.minutes,))
        return None if r.ok else _reject(sim, out, i, st, out.calls[-1])
    if p == "sleep":
        r = _try(sim, out, i, "sleep", ())
        return None if r.ok else _reject(sim, out, i, st, out.calls[-1])
    return None


def _status(out):
    plan = out.plan
    ok = bool(out.ok_calls)
    if out.rejections and ok:
        return "partial"
    if out.rejections:
        return "rejected"
    if ok:
        return "executed"
    if plan.ambiguous and not plan.steps:
        return "clarify"
    if plan.gaps:
        return "gap"
    if plan.steps and out.skipped:
        return "executed"
    return "empty"


def narrate(sim, out):
    """Text NUR aus Sim-Ergebnissen (Calls, Ablehnungsgruende, options())."""
    lines = []
    plan = out.plan
    for c in out.calls:
        if c.ok and c.prim == "action":
            lines.append(f"ok: action{c.args} ({c.minutes:.1f} min)")
            lines += ["  " + f for f in c.info.get("facts", [])]
        elif c.ok:
            lines.append(f"ok: {c.prim}{c.args} ({c.minutes:.1f} min)")
    for s in out.skipped:
        lines.append(f"uebersprungen: {s[1]}")
    for rj in out.rejections:
        lines.append(f"abgelehnt: {rj['prim']}{rj['args']} - {rj['reason']}")
        if rj["alternatives"]:
            lines.append("  stattdessen moeglich: " + "; ".join(rj["alternatives"][:3]))
    if out.not_run:
        lines.append(f"{len(out.not_run)} Folgeschritt(e) nicht ausgefuehrt")
    for g in plan.gaps:
        lines.append(f"Luecke (kein Baustein): {g['wish']}")
    if plan.ambiguous:
        opts = plan.options_snapshot
        alts = [describe(opts[a]) for a in plan.ambiguous["alternatives"]]
        out.clarify_options = alts
        lines.append("Rueckfrage: " + plan.ambiguous["question"])
        if alts:
            lines.append("  Optionen: " + "; ".join(alts))
    for inv in plan.invalid:
        lines.append(f"verworfen: {inv['why']}")
    return "\n".join(lines) or "(nichts geschehen)"
