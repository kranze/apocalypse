"""Ausfuehrung eines Plans im Sim-Kern (#58, #63). Hier geschieht jede Wirkung - und nur ueber die
Grundbausteine von ``Sim``. Der Executor erfindet nichts: er expandiert nur Filter ("nimm alles
Nicht-Verderbliche") ueber das, was der Sim-Kern tatsaechlich sichtbar haelt, und routet
Mehrschritt-Wege ueber echte move()-Aufrufe. Antworten/Alternativen stammen aus Result-Objekten
und ``Sim.options()``.

#63 Voraussetzungen automatisch: der Executor ergaenzt HARMLOSE Vorstufen selbst - hingehen,
Behaelter durchsuchen, bevor etwas genommen wird, mit dem eigenen Schluessel aufschliessen, den
bekannten Haus-Schluessel holen. FOLGENREICHES (Aufbrechen) fuehrt er nie von sich aus aus: ein
``force`` bleibt ein Schritt des Spielers mit konkretem Ziel (Rueckfrage im Client). Eine Kette aus
automatischen Vorstufen + Hauptschritt ist ATOMAR: scheitert der Hauptschritt, nachdem Vorstufen
etwas gebucht haben, wird der Zustand vor der Kette wiederhergestellt (commit-or-rollback) und der
Fehlschlag als EINE Ablehnung gemeldet. Ziel + Aufbrechen ("zum Supermarkt und die Tuer
aufbrechen") ordnet der Executor richtig: hingehen -> aufbrechen -> eintreten."""
from __future__ import annotations

from dataclasses import dataclass, field

from . import actions as ACT
from . import catalog as CAT
from . import effects as FX
from . import items as IT
from .names import de, de_text
from .sim import Sim
from .world import LOCKS

# welche Optionen sind als Alternative zu einem abgelehnten Baustein "relevant"?
RELATED = {"take": {"take", "open"}, "open": {"open", "force", "move"},
           "force": {"force", "open"}, "move": {"move", "force", "open"},
           "consume": {"consume", "take", "open"}, "drop": {"drop"},
           "sleep": {"wait"}, "wait": {"wait", "sleep"}}
MAX_AUTO_OPEN = 8      # hoechstens so viele Behaelter durchsucht der Executor selbst


@dataclass
class Call:
    prim: str
    args: tuple
    ok: bool
    reason: str
    minutes: float
    step: int
    info: dict = field(default_factory=dict)   # Result.info des Sim-Kerns (z.B. contents)
    auto: bool = False                         # vom Executor ergaenzte Voraussetzung


@dataclass
class Outcome:
    plan: object
    calls: list = field(default_factory=list)       # alle versuchten Primitive (Call)
    rejections: list = field(default_factory=list)  # dict(step, call, reason, alternatives, relevant)
    skipped: list = field(default_factory=list)     # Schritte ohne Wirkung (schon geoeffnet ...)
    not_run: list = field(default_factory=list)     # nach einer Ablehnung nicht mehr ausgefuehrt
    rolled_back: list = field(default_factory=list)  # dict(step, undone) - atomare Ketten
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


def _route(sim, target, avoid_locked=True):
    """Kuerzester Weg (Knotenliste ohne Start, Dijkstra nach Minuten). Zuerst ohne verschlossene
    Schloesser; gibt es keinen, mit (der Sim-Kern lehnt am gesperrten Hop ab)."""
    if target == sim.pos:
        return []
    w = sim.world
    pw = sim.power_ok()
    r = w.route(sim.pos, target, locked_ok=False, locks=sim.locks, power=pw) if avoid_locked else None
    r = r or w.route(sim.pos, target, power=pw)
    return r[2][1:] if r else None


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


def where_hint(sim, item):
    """Ausweg bei fehlendem Gegenstand - NUR aus Sim-Daten: wurde er schon gesehen, wo liegt er;
    sonst welche bekannten, noch nicht durchsuchten Behaelter ihn laut Katalog fuehren koennen.
    Erfindet nichts (LOOT ist die Tabelle, aus der der Sim-Kern selbst auswuerfelt)."""
    if not item or not IT.is_item(item):
        return ""
    w = sim.world
    name = de(item)
    seen = [cid for cid, st in sim.contents.items() if any(s["item"] == item for s in st)]
    if seen:
        c = seen[0]
        return (f"{name}: du hast es in {de_text(w.container_name(c))} "
                f"({de_text(w.nodes[w.containers[c].node].name)}) gesehen.")
    cands = []
    for nid in sorted(w.nodes):
        for cid in sim.known_containers(nid):
            c = w.containers[cid]
            if cid in sim.contents:
                continue
            tag = c.tag if c.tag in IT.LOOT or not c.tag.endswith("_stock") else c.tag[:-6] + "_shelf"
            if any(x[0] == item for x in IT.LOOT.get(tag, ())) or                     (not sim.legacy_only and CAT.may_hold(w, cid, item)):
                if w.nodes[nid].zone == "home" or w.nodes[nid].public:
                    cands.append((0 if w.nodes[nid].zone == "home" else 1, nid, cid))
    cands.sort()
    bits = [f"{de_text(w.container_name(cid))} ({de_text(w.nodes[nid].name)})"
            for _, nid, cid in cands[:2]]
    txt = f"{name} hast du bisher nicht gesehen"
    if bits:
        txt += "; " + " und ".join(bits) + " hast du noch nicht durchsucht"
    return txt + "."


def _try(sim, out, i, prim, args, auto=False, **kw):
    at = sim.pos
    r = FX.apply_primitive(sim, prim, args)        # Grundbaustein -> Wirkung (#60)
    info = dict(r.info)
    info["at"] = at                                # Ort beim Ausfuehren (Chronik: "am richtigen Ort")
    out.calls.append(Call(prim, tuple(args) if not kw else tuple(args) + tuple(kw.values()),
                          r.ok, r.reason, r.minutes, i, info, auto))
    return r


def _plan_locks(steps, i):
    """Schloesser, um die sich ein SPAETERER Schritt des Plans kuemmert (aufbrechen/aufschliessen)."""
    ls = set()
    for st in steps[i + 1:]:
        if st.prim == "force" and st.target:
            ls.add(st.target)
        elif st.prim == "open" and st.target and str(st.target).startswith("lock:"):
            ls.add(str(st.target)[5:])
    return ls


def run_plan(sim: Sim, plan) -> Outcome:
    out = Outcome(plan=plan)
    steps = plan.steps
    ctx = {"deferred": None}
    for i, st in enumerate(steps):
        if not sim.alive:
            out.not_run += steps[i:]
            break
        ctx["later"] = _plan_locks(steps, i)
        r = _exec_step(sim, out, i, st, ctx)
        if r is not None:       # Ablehnung -> abbrechen (Folgeschritte haengen davon ab)
            out.not_run += steps[i + 1:]
            break
        if ctx["deferred"] and not _pending_lock_open(sim, ctx):
            continue
        if ctx["deferred"]:     # das wartende Schloss ist jetzt offen/aufgebrochen: weitergehen
            tgt = ctx["deferred"][0]
            ctx["deferred"] = None
            r = _walk(sim, out, i, st, tgt, ctx)
            if r is not None:
                out.not_run += steps[i + 1:]
                _reject(sim, out, i, st, r)
                break
    if ctx["deferred"] and sim.alive and not out.rejections:
        # Der Plan kam nicht mehr zum Schloss (z. B. nur "geh zum Supermarkt"): Ablehnung wie
        # vorher, aber am richtigen Ort (vor der Tuer).
        lk = ctx["deferred"][1]
        c = Call("move", (ctx["deferred"][0],), False,
                 f"{de_text(LOCKS[lk]['name'])} ist verschlossen", 0.0, len(steps))
        out.calls.append(c)
        sim.stats["rejected"] += 1
        _reject(sim, out, len(steps) - 1, steps[-1], c)
    for inv in plan.invalid:           # Schicht 1: ID nicht im Zustandsauszug -> wie Ablehnung
        if inv.get("prim"):
            alts, rel = alternatives(sim, inv["prim"], inv.get("target"))
            out.rejections.append(dict(step=-1, prim=inv["prim"], args=(inv.get("target"),),
                                       reason="das lässt sich hier nicht eindeutig zuordnen",
                                       why=inv["why"], layer="validator",
                                       alternatives=[describe(a) for a in alts],
                                       alt_raw=alts, relevant=rel))
    out.status = _status(out)
    out.narration = narrate(sim, out)
    return out


def _pending_lock_open(sim, ctx):
    lk = ctx["deferred"][1]
    return sim.locks.get(lk) in ("open", "broken")


def _reject(sim, out, i, st, call):
    item = st.item if st.prim in ("take", "consume", "drop", "wear", "declare") else None
    alts, rel = alternatives(sim, st.prim, st.target or st.item)
    missing = ("nicht (geoeffnet) vorhanden" in call.reason or "nichts zu finden" in call.reason
               or "nicht plausibel" in call.reason or "nicht dabei" in call.reason)
    hint = where_hint(sim, item) if (item and missing and st.prim in ("take", "wear", "declare"))         else ""
    out.rejections.append(dict(step=i, prim=call.prim, args=call.args, reason=call.reason,
                               alternatives=[describe(a) for a in alts], alt_raw=alts,
                               relevant=rel, hint=hint))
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


# ------------------------------------------------------------------ Voraussetzungen (harmlos)
def _fail_call(sim, out, i, prim, args, reason):
    c = Call(prim, tuple(args), False, reason, 0.0, i)
    out.calls.append(c)
    sim.stats["rejected"] += 1
    return c


def _approach_nodes(sim, lid):
    """Knoten, von denen aus das Schloss erreichbar ist (die Seite ausserhalb des Ziels)."""
    return sorted(n for n in sim.world.nodes if n != sim._guard_node(lid)
                  and (n, sim._guard_node(lid)) in sim.world.edges
                  and sim.world.edges[(n, sim._guard_node(lid))]["lock"] == lid)


def _fetch_key(sim, out, i, lid):
    """Eigener Haus-Schluessel (Keller): die Figur weiss, wo er liegt (home_knowledge) - hingehen,
    durchsuchen, nehmen. Nur Sim-Grundbausteine. Rueckgabe None=ok, sonst gescheiterter Call."""
    if sim.can_unlock(lid):
        return None
    key = {"cellar": "cellar_key", "garage": "house_key"}.get(lid)
    cid = sim.world.key_container if lid == "cellar" else None
    if not key or not cid:
        return _fail_call(sim, out, i, "open", ("lock:" + lid,), "dafuer fehlt der Schluessel")
    node = sim.world.containers[cid].node
    if sim.pos != node:
        for hop in (_route(sim, node) or []):
            r = _try(sim, out, i, "move", (hop,), auto=True)
            if not r.ok:
                return out.calls[-1]
    if cid not in sim.contents:
        r = _try(sim, out, i, "open", (cid,), auto=True)
        if not r.ok:
            return out.calls[-1]
    r = _try(sim, out, i, "take", (key, 1), auto=True)
    return None if r.ok else out.calls[-1]


def _walk(sim, out, i, st, target, ctx, auto=False):
    """Zum Knoten gehen (Hop fuer Hop). Verschlossene Durchgaenge: kuemmert sich ein spaeterer
    Schritt des Plans darum (aufbrechen/aufschliessen) -> hier vor der Tuer stehen bleiben und
    nach diesem Schritt weitergehen; sonst mit vorhandenem/bekanntem Schluessel selbst
    aufschliessen (harmlos); sonst Ablehnung. Rueckgabe None=ok, sonst gescheiterter Call."""
    path = _route(sim, target)
    if path is None:
        return _fail_call(sim, out, i, "move", (target,),
                          f"{de_text(sim.world.nodes[target].name)} ist von hier nicht erreichbar")
    for hop in path:
        e = sim.world.edges[(sim.pos, hop)]
        lk = e["lock"]
        if lk and sim.locks.get(lk) == "locked":
            if lk in ctx["later"]:
                ctx["deferred"] = (target, lk)      # ein spaeterer Schritt oeffnet/bricht auf
                return None
            if sim.can_unlock(lk) or (lk == "cellar" and sim.world.key_container):
                frm = sim.pos
                bad = _fetch_key(sim, out, i, lk)
                if bad is not None:
                    return bad
                if sim.pos != frm:
                    for h2 in (_route(sim, frm) or []):
                        r = _try(sim, out, i, "move", (h2,), auto=True)
                        if not r.ok:
                            return out.calls[-1]
                r = _try(sim, out, i, "open", ("lock:" + lk,), auto=True)
                if not r.ok:
                    return out.calls[-1]
        r = _try(sim, out, i, "move", (hop,), auto=auto)
        if not r.ok:
            return out.calls[-1]
    return None


def _unlock_prereq(sim, out, i, lid, bare_ok=False):
    """Zum Schloss gehen (harmlos). Rueckgabe None=ok, sonst gescheiterter Call."""
    if sim._at_lock(lid):
        return None
    app = _approach_nodes(sim, lid)
    best = None
    for n in app:
        r = sim.world.route(sim.pos, n, locked_ok=False, locks=sim.locks)
        if r and (best is None or r[0] < best[0]):
            best = (r[0], n)
    if best is None:
        return _fail_call(sim, out, i, "force", (lid,), "dorthin kommst du von hier nicht")
    for hop in _route(sim, best[1]) or []:
        r = _try(sim, out, i, "move", (hop,), auto=True)
        if not r.ok:
            return out.calls[-1]
    return None


def _visible_count(sim, item=None, filt=None):
    n = 0
    for _src, s in sim.visible_here():
        if item is not None and s["item"] == item:
            n += s["qty"]
        elif filt is not None and _matches(filt, s["item"], False):
            n += s["qty"]
    return n


def _container_may_hold(sim, cid, item):
    c = sim.world.containers[cid]
    tag = c.tag if c.tag in IT.LOOT or not c.tag.endswith("_stock") else c.tag[:-6] + "_shelf"
    if item is None:
        return True
    if cid == sim.world.key_container and item == "cellar_key":
        return True
    if cid in sim.declared_pending and any(it == item for it, _ in sim.declared_pending[cid]):
        return True
    return any(x[0] == item for x in IT.LOOT.get(tag, ())) or         (not sim.legacy_only and CAT.may_hold(sim.world, cid, item))


def _search_prereq(sim, out, i, item=None, filt=None):
    """Bevor genommen wird: sichtbar? sonst die (passenden) unberuehrten Behaelter HIER
    durchsuchen, bis der Gegenstand sichtbar ist. Rueckgabe None=ok, sonst gescheiterter Call."""
    if _visible_count(sim, item, filt):
        return None
    opened = 0
    for cid in sim.known_containers(sim.pos):
        if cid in sim.contents or not _container_may_hold(sim, cid, item):
            continue
        if opened >= MAX_AUTO_OPEN:
            break
        r = _try(sim, out, i, "open", (cid,), auto=True)
        opened += 1
        if not r.ok:
            return out.calls[-1]
        if _visible_count(sim, item, filt):
            return None
    return None


MAX_AUTO_WALK_MIN = 6.0    # so weit geht der Executor fuer eine Vorstufe selbst


def _passable(sim, path):
    """Der Weg fuehrt nur ueber offene Durchgaenge oder solche, die die Figur mit ihrem (bekannten)
    Schluessel selbst oeffnen kann - nie ueber etwas, das Aufbrechen braucht."""
    for a, b in zip(path, path[1:]):
        lk = sim.world.edges[(a, b)]["lock"]
        if lk and sim.locks.get(lk) == "locked":
            if not (sim.can_unlock(lk) or (lk == "cellar" and sim.world.key_container)):
                return False
    return True


def _next_source(sim, item):
    """Naechster Knoten mit bekanntem, noch nicht durchsuchtem Behaelter, der den Gegenstand
    fuehren kann (zuerst die, in denen eine Festlegung liegt; dann nach Weg)."""
    w = sim.world
    best = None
    for nid in sorted(w.nodes):
        if nid == sim.pos:
            continue
        cids = [c for c in sim.known_containers(nid)
                if c not in sim.contents and _container_may_hold(sim, c, item)]
        if not cids:
            continue
        r = w.route(sim.pos, nid)
        if not r or not _passable(sim, r[2]) or r[0] > MAX_AUTO_WALK_MIN:
            continue
        declared = any(c in sim.declared_pending for c in cids)
        key = (0 if declared else 1, r[0], nid)
        if best is None or key < best[0]:
            best = (key, nid)
    return best[1] if best else None


def _acquire_prereq(sim, out, i, item):
    """Bevor ein Gegenstand genommen wird: hier suchen; sonst zum naechsten bekannten Behaelter
    gehen, der ihn fuehren kann (Laden hinter der offenen Tuer, Garage mit eigenem Schluessel)
    und dort suchen - harmlos, nur Sim-Grundbausteine. Max. 4 Orte."""
    for _ in range(4):
        if _visible_count(sim, item):
            return None
        bad = _search_prereq(sim, out, i, item)
        if bad is not None:
            return bad
        if _visible_count(sim, item):
            return None
        nxt = _next_source(sim, item)
        if nxt is None:
            return None
        bad = _walk(sim, out, i, None, nxt, {"later": set(), "deferred": None}, auto=True)
        if bad is not None:
            return bad
    return None


# ------------------------------------------------------------------ Schritte
def _chain(sim, out, i, st, ctx, body):
    """Fuehrt ``body`` als atomare Kette aus: hat eine automatische Vorstufe schon etwas
    gebucht und scheitert danach der Hauptschritt, wird der Zustand vor der Kette
    wiederhergestellt (Rollback) und der Fehlschlag als EINE Ablehnung gemeldet."""
    snap = sim.snapshot()
    mark = len(out.calls)
    bad = body()
    if bad is None:
        return None
    done = [c for c in out.calls[mark:] if c.ok]
    if done:
        sim.restore(snap)
        undone = len(done)
        del out.calls[mark:]
        sim.stats["rejected"] += 1
        out.calls.append(Call(bad.prim, bad.args, False, bad.reason, 0.0, i, dict(bad.info)))
        out.rolled_back.append(dict(step=i, undone=undone))
        return _reject(sim, out, i, st, out.calls[-1])
    return _reject(sim, out, i, st, bad)


def _exec_step(sim, out, i, st, ctx):
    p = st.prim
    if p == "action":
        return _exec_action(sim, out, i, st)
    if p == "move":
        def body():
            return _walk(sim, out, i, st, st.target, ctx)
        if st.target == sim.pos:
            out.skipped.append((i, f"schon in {de_text(sim.world.nodes[st.target].name)}"))
            return None
        bad = body()
        return None if bad is None else _reject(sim, out, i, st, bad)
    if p == "open":
        lock = str(st.target).startswith("lock:")
        if not lock and st.target in sim.contents:
            out.skipped.append((i, f"{de_text(sim.world.container_name(st.target))} "
                                   "schon durchsucht"))
            return None

        def body():
            if lock:
                lid = st.target[5:]
                if sim.locks.get(lid) != "locked":
                    out.skipped.append((i, f"{de_text(LOCKS[lid]['name'])} ist schon offen"))
                    return None
                bad = _fetch_key(sim, out, i, lid)
                if bad is not None:
                    return bad
                bad = _unlock_prereq(sim, out, i, lid)
                if bad is not None:
                    return bad
                r = _try(sim, out, i, "open", (st.target,))
                return None if r.ok else out.calls[-1]
            c = sim.world.containers.get(st.target)
            if c is not None and c.node != sim.pos:        # erst hingehen (Executor-Routing)
                bad = _walk(sim, out, i, st, c.node, ctx)
                if bad is not None:
                    return bad
            r = _try(sim, out, i, "open", (st.target,))
            return None if r.ok else out.calls[-1]
        r = _chain(sim, out, i, st, ctx, body)
        if r is None and lock and ctx["deferred"] and ctx["deferred"][1] == st.target[5:]:
            pass
        return r
    if p == "take":
        def body():
            if st.filter:
                bad = _search_prereq(sim, out, i, None, st.filter)
                if bad is not None:
                    return bad
                pool = {}
                for _src, s in sim.visible_here():
                    if _matches(st.filter, s["item"], False):
                        pool[s["item"]] = pool.get(s["item"], 0) + s["qty"]
                if not pool:
                    return _fail_call(sim, out, i, "take", (st.filter,),
                                      "hier ist nichts zu finden, das dazu passt")
                rej = False
                for item, n in sorted(pool.items()):
                    r = _try(sim, out, i, "take", (item, n))
                    if not r.ok and not rej:
                        rej = True
                        _reject(sim, out, i, st, out.calls[-1])
                return None   # Teil-Ablehnungen sind dokumentiert, Plan laeuft weiter
            if st.item != "tap_water":
                bad = _acquire_prereq(sim, out, i, st.item)
                if bad is not None:
                    return bad
            r = _try(sim, out, i, "take", (st.item, st.qty or 1))
            return None if r.ok else out.calls[-1]
        return _chain(sim, out, i, st, ctx, body)
    if p == "drop":
        if st.filter:
            inv = sim.inv_counts()
            todo = [(it, n) for it, n in inv.items() if _matches(st.filter, it, True)]
            if not todo:
                c = _fail_call(sim, out, i, "drop", (st.filter,), "nichts Passendes im Gepaeck")
                return _reject(sim, out, i, st, c)
            for it, n in todo:
                r = _try(sim, out, i, "drop", (it, n))
                if not r.ok:
                    return _reject(sim, out, i, st, out.calls[-1])
            return None
        r = _try(sim, out, i, "drop", (st.item, st.qty or 1))
        return None if r.ok else _reject(sim, out, i, st, out.calls[-1])
    if p == "force":
        def body():
            if st.target in LOCKS and sim.locks.get(st.target) == "locked":
                bad = _unlock_prereq(sim, out, i, st.target)   # nur hingehen, nie von selbst aufbrechen
                if bad is not None:
                    return bad
            r = _try(sim, out, i, "force", (st.target, st.tool))
            return None if r.ok else out.calls[-1]
        r = _chain(sim, out, i, st, ctx, body)
        return r
    if p == "consume":
        r = _try(sim, out, i, "consume", (st.item, st.qty or 1))
        return None if r.ok else _reject(sim, out, i, st, out.calls[-1])
    if p == "wear":
        def body():
            if not any(x["item"] == st.item for x in sim.inv) and st.item in IT.ITEMS                     and IT.info(st.item).get("wearable")                     and not any(x["item"] == st.item and x.get("worn") for x in sim.personal):
                bad = _acquire_prereq(sim, out, i, st.item)      # erst besorgen (harmlos)
                if bad is not None:
                    return bad
                if _visible_count(sim, st.item):
                    r = _try(sim, out, i, "take", (st.item, 1), auto=True)
                    if not r.ok:
                        return out.calls[-1]
            r = _try(sim, out, i, "wear", (st.item,))
            return None if r.ok else out.calls[-1]
        return _chain(sim, out, i, st, ctx, body)
    if p == "declare":
        r = _try(sim, out, i, "declare", (st.item, st.qty or 1, st.target))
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
    """Text NUR aus Sim-Ergebnissen (Calls, Ablehnungsgruende, options()) - Diagnosetext
    fuer Tests/Log, nicht fuer den Spieler (der bekommt play.events/problems)."""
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
