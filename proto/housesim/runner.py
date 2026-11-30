"""Lauf, Tabelle, Gate-Auswertung."""
from __future__ import annotations

from collections import Counter

from . import items as IT
from .bots import STRATEGIES
from .sim import DAY, Sim, get_world


def run(strategy, seed, legacy_only=True):
    """Bots laufen standardmaessig NUR mit den festen Loot-Tabellen (#74, deterministisch)."""
    sim = Sim(seed, get_world(seed), legacy_only=legacy_only)
    STRATEGIES[strategy](sim)
    if sim.alive and sim.t < sim.max_t:       # Bot ist fertig: Rest der Woche verstreicht
        while not sim.done:
            sim.wait(int(max(1, min(240, sim.max_t - sim.t))))
    sim.audit()
    r = sim.summary()
    r["strategy"] = strategy
    r["explain"] = explain(sim, r)
    r["score"] = (round(r["days"], 2), round(min(r["reserve"], 5.0)), r["hp"])
    return r


def explain(sim, r):
    """Ein Satz, woran der Ausgang haengt (aus dem Verlauf, nicht aus Zufall geraten)."""
    st = sim.stats
    bits = []
    if st["tap_filled"]:
        bits.append(f"Flaschen am Hahn gefuellt: {st['tap_filled']}")
    elif sim.alive is False and r["cause"] == "thirst":
        bits.append("kein Wasservorrat vor dem Hahn-Ausfall (Tag %.1f)" % sim.water_off_day)
    if st["forced_bare"]:
        bits.append(f"{st['forced_bare']}x ohne Werkzeug aufgebrochen")
    if st["injuries"]:
        bits.append(f"{st['injuries']} Verletzung(en)")
    if sim.heard_by_survivors:
        bits.append(f"Laerm {sim.heard_by_survivors:.0f} (Signal, ohne Folge)")
    if st["sick_meals"]:
        bits.append(f"{st['sick_meals']} verdorbene Mahlzeit(en)")
    if sim.stats_f["spoiled_kcal"]:
        bits.append(f"{int(sim.stats_f['spoiled_kcal'])} kcal verdorben")
    junk = sum(s["qty"] * IT.info(s["item"])["mass"] for s in sim.inv
               if not (IT.info(s["item"]).get("kcal") or IT.info(s["item"]).get("water")
                       or IT.info(s["item"]).get("heal") or IT.info(s["item"]).get("force")
                       or IT.info(s["item"]).get("cap")))
    if not sim.alive and r["cause"] == "hunger":
        kc = sum(x["qty"] * IT.info(x["item"]).get("kcal", 0) for x in sim.inv)
        cook = sum(x["qty"] * IT.info(x["item"]).get("kcal", 0) for x in sim.inv
                   if IT.info(x["item"]).get("cook"))
        bits.append(f"bei Tod {int(kc)} kcal im Gepaeck" + (f" (davon {int(cook)} nur kochbar)"
                                                          if cook else ""))
    if not sim.alive and r["cause"] == "thirst":
        bits.append(f"bei Tod {sum(x['qty'] * IT.info(x['item']).get('water', 0) for x in sim.inv):.1f}"
                    " l Wasser im Gepaeck")
    if "super" not in sim.visited:
        bits.append("Supermarkt nie besucht")
    if junk > 4:
        bits.append(f"{junk:.0f} kg Ballast im Gepaeck")
    return "; ".join(bits) or "-"


def run_all(seeds, strategies=None, legacy_only=True):
    strategies = strategies or list(STRATEGIES)
    return {s: [run(s, seed, legacy_only) for seed in seeds] for s in strategies}


def dominance(res):
    """Strategie A dominiert, wenn sie auf JEDER Seed >= allen anderen ist (Score-Tupel).
    Rueckgabe: (Gewinn-Zaehler je Strategie (Bestwert, auch geteilt), dominierende Liste,
    Anzahl Seeds mit alleinigem Sieger)."""
    names = list(res)
    seeds = [r["seed"] for r in res[names[0]]]
    wins = Counter()
    sole = 0
    doms = set(names)
    for i, seed in enumerate(seeds):
        sc = {n: res[n][i]["score"] for n in names}
        best = max(sc.values())
        winners = [n for n in names if sc[n] == best]
        for n in winners:
            wins[n] += 1
        if len(winners) == 1:
            sole += 1
        doms &= set(winners)
    return wins, sorted(doms), sole


def table(res):
    seeds = len(next(iter(res.values())))
    lines = [f"{'Strategie':30s} {'ueberl.':>8s} {'Tage':>5s} {'Reserve':>7s} {'geoeff.':>7s} "
             f"{'aktiv-min':>9s} {'Laerm':>6s} {'Hauptursache':>14s}"]
    for n, rs in res.items():
        surv = sum(1 for r in rs if r["alive"])
        causes = Counter(r["cause"] for r in rs if not r["alive"])
        top = ", ".join(f"{c} {k}" for c, k in causes.most_common(2)) or "-"
        mean = lambda key: sum(r[key] for r in rs) / len(rs)
        lines.append(f"{n:30s} {surv:>4d}/{seeds:<3d} {mean('days'):5.2f} {mean('reserve'):7.2f} "
                     f"{mean('opened'):7.1f} {mean('active_min'):9.0f} {mean('noise'):6.1f} "
                     f"{top:>14s}")
    return "\n".join(lines)


def gate(res):
    wins, doms, sole = dominance(res)
    seeds = len(next(iter(res.values())))
    lines = ["", "Gewinn-Zaehler (Bestwert je Seed, Gleichstand zaehlt fuer alle):"]
    for n, k in sorted(wins.items(), key=lambda x: (-x[1], x[0])):
        lines.append(f"  {n:30s} {k:3d}/{seeds}")
    passed = not doms
    lines.append("")
    lines.append("Dominierend (auf jeder Seed >= allen anderen): " + (", ".join(doms) or "keine"))
    lines.append(f"Seeds mit alleinigem Sieger: {sole}/{seeds}")
    lines.append("GATE: " + ("BESTANDEN" if passed else "DURCHGEFALLEN"))
    return "\n".join(lines), passed
