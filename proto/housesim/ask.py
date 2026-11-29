"""Fragen statt Handlungen (#62): Antworten NUR aus Sim-Daten und Chronik, ohne Nebenwirkung.

Der Uebersetzer klassifiziert jede Eingabe als ``question`` | ``action`` | ``meta``. Fragen
laufen hierher: weder Zeit noch Zustand aendern sich (``answer`` liest nur; Tests pruefen den
unveraenderten Zustand). "Kann ich X?" nennt Moeglichkeiten und Kosten aus den Sim-Daten
(``Sim.options()``, ``LOCKS``) und fuehrt NICHTS aus.
"""
from __future__ import annotations

import heapq

from . import items as IT
from . import sources as SRC
from .effects import _net_text
from .names import DE_ITEM, DE_OTYPE, HUNGER, SLEEPY, THIRST, de, de_text, stage
from .world import LOCKS, SPEED_M_MIN

TOPICS = ("distance", "can_do", "inventory", "seen", "network", "time", "status", "where",
          "history", "other")
META_TOPICS = ("notes", "help", "other")
LOCK_NODE = {"cellar": "cellar", "garage": "garage", "n1_door": "n1", "n2_door": "n2",
             "super_door": "super", "pharm_door": "pharm"}


def _name(sim, nid):
    return de_text(sim.world.nodes[nid].name)


def route(sim, target):
    """Kuerzester Weg nach Minuten (Dijkstra, Schloesser zaehlen als begehbar).
    Rueckgabe (minuten, meter, pfad, gesperrte_schloesser) oder None."""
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
            nd = d + w.edges[(n, nb)]["minutes"]
            if nd < dist.get(nb, 1e18):
                dist[nb] = nd
                prev[nb] = n
                heapq.heappush(pq, (nd, nb))
    if target not in dist:
        return None
    path = [target]
    while path[-1] != sim.pos:
        path.append(prev[path[-1]])
    path = path[::-1]
    meters, locked = 0.0, []
    for a, b in zip(path, path[1:]):
        e = w.edges[(a, b)]
        if e["outside"]:
            meters += e["minutes"] * SPEED_M_MIN
        if e["lock"] and sim.locks.get(e["lock"]) == "locked":
            locked.append(e["lock"])
    return dist[target], meters, path, locked


def _slow(sim):
    from .sim import LOAD_SLOWDOWN
    return 1.0 + LOAD_SLOWDOWN * min(1.0, sim.load() / max(1.0, sim.capacity()))


def _dist_line(sim, target):
    if target == sim.pos:
        return f"Du bist schon bei „{_name(sim, target)}“."
    r = route(sim, target)
    if r is None:
        return f"Einen Weg nach {_name(sim, target)} gibt es von hier nicht."
    mins, meters, path, locked = r
    mins *= _slow(sim)
    txt = f"{_name(sim, target)}: etwa {mins:.0f} min zu Fuß"
    if meters >= 50:
        txt += f" (rund {round(meters, -1):.0f} m)"
    txt += "."
    if locked:
        txt += (" Der Zugang (" + ", ".join(de_text(LOCKS[x]["name"]) for x in locked)
                + ") ist verschlossen.")
    return txt


def _lock_options(sim, lid):
    lk = LOCKS[lid]
    name = de_text(lk["name"])
    st = sim.locks.get(lid)
    if st != "locked":
        return [f"{name}: ist nicht mehr verschlossen ({'aufgebrochen' if st == 'broken' else 'offen'})."]
    out = []
    target = LOCK_NODE.get(lid)
    if not sim._at_lock(lid) and target:
        r = route(sim, target)
        far = f"etwa {r[0] * _slow(sim):.0f} min Weg" if r else "kein Weg"
        out.append(f"Du bist gerade nicht an der {name} ({far}); aufbrechen geht nur direkt davor.")
    tool = sim.best_tool()
    key = {"cellar": "cellar_key", "garage": "house_key"}.get(lid)
    opts = []
    if key and sim.count(key):
        opts.append("mit dem Schlüssel aufschließen (kurz, leise)")
    if tool and IT.info(tool)["force"] >= lk["difficulty"]:
        opts.append(f"mit {de(tool)} aufbrechen: etwa {lk['min_tool']} min, Lärm {lk['noise_tool']:g}"
                    + (", Tür danach kaputt" if lk["home"] else ""))
    elif tool:
        opts.append(f"{de(tool)} im Gepäck ist dafür zu schwach")
    if lk["bare"]:
        opts.append(f"ohne Werkzeug aufbrechen: etwa {lk['min_bare']} min, Lärm "
                    f"{lk['noise_bare']:g}, {lk['injury_bare']:.0%} Verletzungsrisiko"
                    + (", Tür danach kaputt" if lk["home"] else ""))
    else:
        opts.append("ohne Werkzeug lässt sie sich nicht aufbrechen")
    out.append(f"{name} (verschlossen): " + "; ".join(opts) + ".")
    out.append("Lärm hören höchstens andere Überlebende – das wäre eher eine Hoffnung als "
               "eine Gefahr. Ich führe nichts aus; sag, wenn du es tun willst.")
    return out


def _can_do(sim, target):
    if target in LOCKS:
        return _lock_options(sim, target)
    if target in sim.world.nodes:
        locks = [lid for lid, node in LOCK_NODE.items()
                 if node == target and sim.locks.get(lid) == "locked"]
        if not locks:
            return [_dist_line(sim, target)]
        return [line for lid in locks for line in _lock_options(sim, lid)]
    if target in sim.world.containers:
        c = sim.world.containers[target]
        mins = IT.OPEN_MIN.get(c.otype, IT.DEFAULT_OPEN_MIN)
        here = "hier" if c.node == sim.pos else f"in {_name(sim, c.node)}"
        state = "schon durchsucht" if target in sim.contents else f"durchsuchen dauert etwa {mins} min"
        return [f"{de_text(DE_OTYPE.get(c.otype, c.label))} liegt {here}: {state}."]
    if target and target in IT.ITEMS:
        have = sim.count(target)
        seen = sum(s["qty"] for _, s in sim.visible_here() if s["item"] == target)
        return [f"{de(target)}: {have}x im Gepäck, {seen}x hier sichtbar."]
    opts = [o for o in sim.options() if o["prim"] != "wait"][:6]
    if not opts:
        return ["Gerade fällt mir nichts Naheliegendes ein."]
    return ["Hier ist möglich: " + "; ".join(
        f"{de_text(o['note'])} ({o['minutes']:g} min)" for o in opts) + ". Ich führe nichts aus."]


def _inventory(sim):
    inv = sim.inv_counts()
    out = ["Gepäck: " + (", ".join(f"{n}x {de(i)}" for i, n in inv.items()) or "leer")
           + f" (Last {sim.load():.1f}/{sim.capacity():.0f} kg)."]
    out.append("Am Körper: " + ", ".join(de(s["item"]) for s in sim.personal) + (
        f"; Handy-Akku {sim.devices['phone']['battery']:.0%}." if sim.phone_reachable() else "."))
    return out


def _seen(sim):
    out = []
    for cid, stacks in sim.contents.items():
        c = sim.world.containers[cid]
        cnt = ", ".join(f"{s['qty']}x {de(s['item'])}" for s in stacks) or "leer"
        out.append(f"{de_text(DE_OTYPE.get(c.otype, c.label))} ({_name(sim, c.node)}): {cnt}")
    vis = {}
    for _, s in sim.visible_here():
        vis[s["item"]] = vis.get(s["item"], 0) + s["qty"]
    head = ["Bisher durchsucht: " + ("; ".join(out) if out else "noch nichts") + "."]
    head.append("Hier liegt sichtbar: " + (", ".join(f"{n}x {de(i)}" for i, n in vis.items())
                                           or "nichts") + ".")
    return head


def _status(sim):
    return [f"Hunger: {stage(sim.hunger, HUNGER)}; Durst: {stage(sim.thirst, THIRST)}; "
            f"Müdigkeit: {stage(sim.sleep_need, SLEEPY)}; Gesundheit {max(0, sim.hp):.0%}."]


def _where(sim):
    ex = [f"{_name(sim, nb)} ({sim.world.edges[(sim.pos, nb)]['minutes']:.1f} min)"
          for nb in sim.world.adj[sim.pos]]
    return [f"Du bist in: {_name(sim, sim.pos)}. Von hier aus: " + ", ".join(ex) + "."]


def answer(sim, chron, question, notes_info=None):
    """Antwortzeilen (Liste) zu ``question`` = {topic, target}. Liest nur."""
    topic = question.get("topic", "other")
    target = question.get("target")
    if topic == "distance":
        if target in LOCKS:
            target = LOCK_NODE.get(target, target)
        if target in sim.world.nodes:
            return [_dist_line(sim, target)]
        places = [n for n in sim.world.nodes if n not in sim.world.home_rooms
                  and n != sim.pos and sim.world.nodes[n].kind == "coarse"]
        return ["Bekannte Orte: " + "; ".join(_dist_line(sim, n).rstrip(".") for n in places)
                + "."] if places else _where(sim)
    if topic == "can_do":
        return _can_do(sim, target)
    if topic == "inventory":
        return _inventory(sim)
    if topic == "seen":
        return _seen(sim)
    if topic == "network":
        n = SRC.network(sim)
        ph = sim.devices["phone"]["battery"]
        return [_net_text(n) + (f" Handy-Akku {ph:.0%}." if sim.phone_reachable()
                                else " Das Handy ist nicht bei dir.")]
    if topic == "time":
        return [f"Es ist {SRC.clock(sim.t)} ({SRC.daylight(sim.t)})."]
    if topic == "status":
        return _status(sim)
    if topic == "where":
        return _where(sim)
    if topic == "history":
        lines = chron.recent(8) if chron else []
        return ["Bisher: " + " | ".join(lines)] if lines else ["Bisher ist noch nichts geschehen."]
    return ["Das lässt sich aus dem, was du erlebt hast, nicht beantworten. Fragen zu Weg, "
            "Gepäck, Zeit, Netz oder dazu, was du schon gesehen hast, kann ich beantworten."]


def resolve_target(sim, chron, question):
    """Bezug aufloesen: "kann ich die Tuer aufbrechen?" ohne Ziel meint zuerst die zuletzt
    genannte Tuer bzw. den zuletzt genannten Ort mit verschlossener Tuer (Chronik-Bezuege)."""
    q = dict(question or {})
    if q.get("topic") == "can_do" and not q.get("target") and chron is not None:
        for kind, ident in chron.focus:
            if kind == "lock":
                q["target"] = ident
                break
            if kind == "node" and any(node == ident and sim.locks.get(lid) == "locked"
                                      for lid, node in LOCK_NODE.items()):
                q["target"] = ident
                break
    return q
