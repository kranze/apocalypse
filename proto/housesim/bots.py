"""Bot-Strategien. Bots rufen NUR die Grundbausteine von sim.Sim auf (kein LLM, kein
direkter Zugriff auf den Zustand); lesen duerfen sie ueber die Sicht-Funktionen."""
from __future__ import annotations

import heapq

from . import items as IT
from .world import LOCKS

HOME_KEYS = {"cellar": "cellar_key", "garage": "house_key"}


# ----------------------------------------------------------------------------- Navigation
def _route(sim, target, allow):
    """Dijkstra ueber den Weltgraph; verschlossene Kanten nur, wenn allow(lock) wahr."""
    w = sim.world
    dist = {sim.pos: 0.0}
    prev = {}
    pq = [(0.0, sim.pos)]
    while pq:
        d, n = heapq.heappop(pq)
        if n == target:
            break
        if d > dist.get(n, 1e18):
            continue
        for nb in w.adj[n]:
            e = w.edges[(n, nb)]
            lk = e["lock"]
            pen = 0.0
            if lk and sim.locks.get(lk) == "locked":
                if not allow(lk):
                    continue
                pen = 30.0
            nd = d + e["minutes"] + pen
            if nd < dist.get(nb, 1e18):
                dist[nb] = nd
                prev[nb] = n
                heapq.heappush(pq, (nd, nb))
    if target not in dist:
        return None
    path = [target]
    while path[-1] != sim.pos:
        path.append(prev[path[-1]])
    return path[::-1][1:]


def _allow(sim, mode):
    def f(lk):
        if sim.count(HOME_KEYS.get(lk, "-")) > 0:
            return True
        tool = sim.best_tool()
        if mode in ("tool", "bare") and tool and IT.info(tool)["force"] >= LOCKS[lk]["difficulty"]:
            return True
        return mode == "bare" and LOCKS[lk]["bare"]
    return f


def _unlock(sim, lk, mode):
    key = HOME_KEYS.get(lk)
    if key and sim.count(key) > 0:
        return sim.open("lock:" + lk).ok
    tool = sim.best_tool()
    if mode in ("tool", "bare") and tool and IT.info(tool)["force"] >= LOCKS[lk]["difficulty"]:
        return sim.force(lk, tool).ok
    if mode == "bare" and LOCKS[lk]["bare"]:
        return sim.force(lk, None).ok
    return False


def go(sim, target, mode="none"):
    """Gehe zu target (Folge von move-Aufrufen). mode: none|tool|bare (wie aufbrechen).
    Schluessel werden immer benutzt. Rueckgabe: angekommen?"""
    while sim.pos != target:
        if sim.done:
            return False
        path = _route(sim, target, _allow(sim, mode))
        if not path:
            return False
        nxt = path[0]
        e = sim.world.edges[(sim.pos, nxt)]
        if e["lock"] and sim.locks.get(e["lock"]) == "locked":
            if not _unlock(sim, e["lock"], mode):
                return False
        if not sim.move(nxt).ok:
            return False
    return True


def tap_node(sim):
    w = sim.world
    taps = [i for i in w.home_rooms if w.nodes[i].tap]
    taps.sort(key=lambda i: (w.nodes[i].rtype != "kueche", i))
    return taps[0] if taps else None


def kitchen(sim):
    w = sim.world
    for i in w.home_rooms:
        if w.nodes[i].rtype == "kueche":
            return i
    return tap_node(sim)


def at_home(sim):
    return sim.pos in sim.world.home_rooms or sim.pos in ("cellar", "garage")


# ----------------------------------------------------------------------------- Aufnehmen
def _prio(sim, item, need_water, need_kcal, power_cook):
    inf = IT.info(item)
    if inf.get("key"):
        return 0
    if inf.get("cap"):
        return 1
    if inf.get("force"):
        return 2 if inf["force"] > (IT.info(sim.best_tool() or "")["force"] if sim.best_tool() else 0) else None
    if inf.get("stove") or inf.get("gas"):
        return 3
    if inf.get("heal"):
        return 4
    if item == "empty_bottle":
        return 5
    if inf.get("water") and need_water > 0:
        return 6
    if inf.get("kcal") and need_kcal > 0:
        return 8 if inf.get("cook") and not power_cook else 7
    return None


def take_useful(sim, water_target=12.0, kcal_target=12000.0):
    """Nimmt Nuetzliches in Prioritaetsreihenfolge, solange es die Traglast erlaubt.
    Kochware zaehlt nur als Vorrat, wenn man Strom/Kocher hat (Strom faellt bald aus)."""
    sim._sweep()
    include_cook = sim.count("camping_stove") > 0
    water_target = min(water_target, 0.5 * sim.capacity())   # Rest der Traglast fuer Nahrung
    away = sim.world.nodes[sim.pos].kind in ("coarse",) or sim.pos in ("super", "pharm", "n1", "n2")
    water = sum(s["qty"] * IT.info(s["item"]).get("water", 0.0) for s in sim.inv)
    kcal = sum(s["qty"] * IT.info(s["item"]).get("kcal", 0.0) for s in sim.inv
               if include_cook or not IT.info(s["item"]).get("cook"))
    here = {}
    for _src, s in sim.visible_here():
        here[s["item"]] = here.get(s["item"], 0) + s["qty"]
    camp = sim.count("camping_stove") > 0
    todo = []
    for item, n in here.items():
        if away and IT.info(item).get("hl") and IT.info(item)["hl"] <= 5.0:
            continue        # Frischware verdirbt unterwegs zu schnell: nicht bevorraten
        p = _prio(sim, item, water_target - water, kcal_target - kcal, camp)
        if p is not None:
            inf = IT.info(item)
            dens = (inf.get("kcal", 0) + 3000 * inf.get("water", 0)) / inf["mass"]
            todo.append((p, -dens, item, n))
    for p, _d, item, n in sorted(todo):
        if sim.done:
            return
        inf = IT.info(item)
        free = sim.capacity() + inf.get("cap", 0.0) - sim.load()
        k = min(n, int(free // inf["mass"]) if inf["mass"] > 0 else n)
        if inf.get("water"):
            k = min(k, max(0, int((water_target - water) // inf["water"]) + 1))
        elif inf.get("kcal"):
            k = min(k, max(0, int((kcal_target - kcal) // inf["kcal"]) + 1))
        elif inf.get("force") or inf.get("cap") or inf.get("key") or inf.get("stove"):
            k = min(k, 1)
        if k >= 1 and sim.take(item, k).ok:
            water += k * inf.get("water", 0.0)
            kcal += k * inf.get("kcal", 0.0)


def take_all(sim):
    """Hamsterer: alles einsacken, was die Traglast erlaubt (Reihenfolge der Entdeckung)."""
    seen = []
    for _src, s in sim.visible_here():
        if s["item"] not in seen:
            seen.append(s["item"])
    for item in seen:
        if sim.done:
            return
        n = sum(s["qty"] for _x, s in sim.visible_here() if s["item"] == item)
        for k in range(n, 0, -1):
            if sim.take(item, k).ok:
                break


def open_all_here(sim, take=None):
    for cid in list(sim.world.nodes[sim.pos].containers):
        if sim.done:
            return
        if cid not in sim.contents and sim.open(cid).ok and take:
            take(sim)


def fill_bottles(sim):
    t = tap_node(sim)
    if t is None or sim.water_pressure() <= 0.2 or sim.count("empty_bottle") < 1:
        return 0
    if not go(sim, t):
        return 0
    free = sim.capacity() - sim.load()
    n = min(sim.count("empty_bottle"), int(free // 0.95))
    done = 0
    while n > 0 and not sim.done:
        if sim.take("tap_water", n).ok:
            done += n
            break
        n -= 1
    return done


# ----------------------------------------------------------------------------- Bedarf
def _water_items(sim):
    return sorted([it for it in sim.inv_counts() if IT.info(it).get("water")],
                  key=lambda it: (not IT.info(it).get("hl"), IT.info(it)["mass"]))


def drink_now(sim, to=0.85):
    acted = False
    for _ in range(12):
        if sim.done or sim.thirst >= to:
            break
        if sim.tap_ok():
            acted |= sim.consume("tap_water", 1).ok
            continue
        items = _water_items(sim)
        if items and sim.consume(items[0], 1).ok:
            acted = True
            continue
        t = tap_node(sim)
        if t and at_home(sim) and sim.water_pressure() > 0.2 and sim.pos != t and go(sim, t):
            continue
        break
    return acted


def _food_items(sim):
    cc = sim.inv_counts()
    out = []
    for it in cc:
        inf = IT.info(it)
        if not inf.get("kcal"):
            continue
        out.append((0 if inf.get("hl") else 1, 1 if inf.get("cook") else 0, it))
    return [x[2] for x in sorted(out)]


def eat_now(sim, to=0.85):
    acted = False
    for _ in range(12):
        if sim.done or sim.hunger >= to:
            break
        done = False
        for it in _food_items(sim):
            inf = IT.info(it)
            if inf.get("cook"):
                if not sim._can_cook():
                    k = kitchen(sim)
                    if k and at_home(sim) and sim.power_ok() and sim.pos != k:
                        go(sim, k)
                    if not sim._can_cook():
                        continue
            if sim.consume(it, 1).ok:
                acted = done = True
                break
        if not done:
            break
    return acted


def maintain(sim, eat=0.55, drink=0.55, rest=0.3):
    for _ in range(30):
        if sim.done:
            return
        acted = False
        if sim.thirst < drink:
            acted |= drink_now(sim)
        if sim.hunger < eat:
            acted |= eat_now(sim)
        if sim.sleep_need < rest:
            acted |= sim.sleep().ok
        if not acted:
            return


def idle_to_end(sim, hook=None):
    while not sim.done:
        maintain(sim)
        if sim.done:
            break
        if hook:
            hook(sim)
            if sim.done:
                break
        sim.wait(int(max(1, min(60, sim.max_t - sim.t))))


def home_order(sim, first=("kueche",)):
    w = sim.world
    ids = list(w.home_rooms)
    return sorted(ids, key=lambda i: (0 if w.nodes[i].rtype in first else 1, i))


def search_home(sim, first=("kueche",), take=take_useful):
    for rid in home_order(sim, first):
        if sim.done:
            return
        if go(sim, rid):
            open_all_here(sim, take)
            maintain(sim)


def open_cellar(sim, mode):
    if go(sim, "cellar", mode):
        open_all_here(sim, take_useful)


def loot_node(sim, node, mode, tgt_water=14.0, tgt_kcal=14000.0, max_open=99):
    if not go(sim, node, mode):
        return False
    n = 0
    for cid in list(sim.world.nodes[node].containers):
        if sim.done or n >= max_open:
            break
        if cid not in sim.contents:
            sim.open(cid)
            n += 1
            maintain(sim, eat=0.3, drink=0.3, rest=0.1)
    take_useful(sim, tgt_water, tgt_kcal)   # erst alles sichten, dann das Beste einpacken
    return True


def return_home(sim):
    return go(sim, kitchen(sim) or sim.world.home_rooms[0])


# ----------------------------------------------------------------------------- Strategien
def open_all_then_wait(sim):
    """Alles im Haus durchsuchen, Nuetzliches nehmen, dann warten (passive Referenz)."""
    search_home(sim, first=("kueche",), take=lambda s: take_useful(s, 5.0, 6000.0))
    idle_to_end(sim)


def kitchen_and_cellar_then_shop(sim):
    """Kueche + Keller (notfalls aufbrechen), Flaschen fuellen, ein Supermarktgang, heim."""
    search_home(sim, first=("kueche", "flur"))
    open_cellar(sim, "bare")
    fill_bottles(sim)
    maintain(sim)
    if loot_node(sim, "super", "bare", 10.0, 9000.0):
        return_home(sim)
    maintain(sim)
    idle_to_end(sim)


def force_garage_for_tools(sim):
    """Zuerst Werkzeug beschaffen (Garage aufbrechen), dann mit Brecheisen Laeden und Nachbarn."""
    w = sim.world
    if "garage" in w.nodes and go(sim, "garage", "bare"):
        open_all_here(sim, take_useful)
    else:
        open_cellar(sim, "bare")
    search_home(sim, first=("kueche",))
    fill_bottles(sim)
    for node in ("super", "pharm", "n1", "n2"):
        if sim.done:
            break
        if sim.t > 3 * 1440:
            break
        if loot_node(sim, node, "tool", 12.0, 10000.0, max_open=10):
            return_home(sim)
            maintain(sim)
    idle_to_end(sim)


def cautious_no_force(sim):
    """Nie aufbrechen: Haus, Schluessel, offene Nachbarn/Laeden, sonst warten."""
    search_home(sim, first=("kueche", "flur"))
    open_cellar(sim, "none")
    fill_bottles(sim)
    for node in ("n1", "n2", "super"):
        if sim.done:
            break
        if loot_node(sim, node, "none", 12.0, 10000.0):
            return_home(sim)
            maintain(sim)
    idle_to_end(sim)


def early_supermarket_run(sim):
    """Sofort los zum Supermarkt, ohne Vorbereitung; erst danach das Haus."""
    if loot_node(sim, "super", "bare", 12.0, 12000.0):
        return_home(sim)
    search_home(sim, first=("kueche",))
    idle_to_end(sim)


def hoarder_everything(sim):
    """Nimmt alles mit, was die Traglast erlaubt, Ballast inklusive; dann Supermarkt."""
    for rid in home_order(sim, ("schlaf", "kueche")):
        if sim.done:
            return
        if go(sim, rid):
            open_all_here(sim, take_all)
            maintain(sim)
    if go(sim, "cellar", "bare"):
        open_all_here(sim, take_all)
    loot_node(sim, "super", "bare", 12.0, 12000.0)
    return_home(sim)
    idle_to_end(sim)


def planner_balanced(sim):
    """Perishables zuerst, Flaschen vor dem Wasserausfall fuellen, Supermarktgang am Tag 1,
    bei Bedarf zweiter Gang; mit Werkzeug statt mit der Schulter."""
    search_home(sim, first=("kueche", "flur"))
    open_cellar(sim, "tool")
    if sim.best_tool() is None and "garage" in sim.world.nodes:
        if go(sim, "garage", "bare"):
            open_all_here(sim, take_useful)
    fill_bottles(sim)
    maintain(sim)
    while sim.t < 1.0 * 1440 and not sim.done:
        maintain(sim)
        sim.wait(int(max(1, min(120, 1440 - sim.t))))
    if loot_node(sim, "super", "tool" if sim.best_tool() else "bare", 12.0, 11000.0):
        return_home(sim)
        fill_bottles(sim)

    def resupply(s):
        if s.reserve_days() < 1.2 and s.t < (s.max_t - 1440) and s.hp > 0.4:
            for node in ("super", "n2", "n1", "pharm"):
                if all(c in s.contents for c in s.world.nodes[node].containers):
                    continue            # dort ist schon alles durchsucht
                if loot_node(s, node, "tool" if s.best_tool() else "bare", 12.0, 11000.0,
                             max_open=12):
                    return_home(s)
                    break

    idle_to_end(sim, resupply)


STRATEGIES = {
    "open_all_then_wait": open_all_then_wait,
    "kitchen_and_cellar_then_shop": kitchen_and_cellar_then_shop,
    "force_garage_for_tools": force_garage_for_tools,
    "cautious_no_force": cautious_no_force,
    "early_supermarket_run": early_supermarket_run,
    "hoarder_everything": hoarder_everything,
    "planner_balanced": planner_balanced,
}
