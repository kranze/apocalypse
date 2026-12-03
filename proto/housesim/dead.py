"""Tote der Hex-Welt (#94): Leichen und Haustiere in allen Zellen (nur Sim-Daten, deterministisch).

Zwei Schichten, damit die Welt klein bleibt:

* **Plan** (``plan_cell``, aus ``buildings.add_cell_buildings``): je Zelle und Gebaeude ein
  Bauplan der Toten aus Seed + Zelle + Gebaeude-ID (unabhaengig von der Anlege-Reihenfolge):
  Haushaltsgroesse aus Wohnungszahl/Wohnflaeche und Schlafzimmern, die meisten sterben zu Hause
  (Schlafzimmer, Wohnzimmer, Bad), einige unterwegs (Strasse, Fahrzeug) oder in Kliniken,
  Apotheken, Supermaerkten (dort gehaeuft). Sterbezeit ueber die Ausbruchstage verteilt.
  Taschen/Geldbeutel der Toten sind Behaelter (Katalog ``corpse_*`` in ``items.LOOT``).
* **Spawn** (``ensure_near``/``ensure_nodes``, im Sim): erst wenn die Figur in der Naehe ist,
  entsteht aus dem Plan eine Leiche in ``sim.objects`` (Verwesungsstufe aus Sterbezeit bis jetzt,
  Temperaturmodell #69) bzw. ein Tier in ``sim.pets`` (Hunger/Durst bis jetzt nachgerechnet).
  Die Zeit der Welt ist damit nie verhaengt: spaeteres Spawnen ergibt dieselbe Stufe.

Nur Sim-Kern-Code schreibt hier; das LLM schlaegt hoechstens Aktionen an Leichen vor.
"""
from __future__ import annotations

import math
import random

from . import world as W
from .world import Container

OUTBREAK_DAYS = 12.0            # Ausbruch: Tote der letzten ~12 Tage vor Spielbeginn
OUTBREAK_PEAK = 0.45            # Gipfel der Sterbekurve (Anteil der Ausbruchsdauer, rueckwaerts)
LATEST_MIN = -420.0             # spaeteste Sterbezeit (die Familie im Starthaus starb in der Nacht)
HOUSEHOLD_SPREAD_H = 36.0       # Haushaltsmitglieder sterben innerhalb dieser Stunden nacheinander

P_DIE_HOME, P_DIE_AWAY = 0.78, 0.15          # Rest: nicht (mehr) hier
HOUSEHOLD_SIZES, HOUSEHOLD_W = (1, 2, 3, 4, 5), (0.18, 0.34, 0.20, 0.18, 0.10)
AWAY_WHERE = (("vehicle", 0.25), ("public", 0.30), ("street", 0.45))
ROOM_W = {"schlafzimmer": 0.45, "wohnzimmer": 0.25, "bad": 0.14, "kueche": 0.08, "flur": 0.04,
          "arbeitszimmer": 0.04}
ROOM_OTHER_W = 0.02

# Orte mit gehaeuften Toten: Typ -> (Grundzahl, m2 je weiterer Toter, Obergrenze)
PUBLIC = {"supermarket": (3, 150.0, 10), "pharmacy": (2, 80.0, 6), "clinic": (4, 60.0, 25),
          "hospital": (12, 40.0, 60), "doctors": (2, 60.0, 8), "doctor": (2, 60.0, 8),
          "healthcare": (3, 60.0, 15)}

# Fahrzeuge: jedes Export-Objekt, dessen loot_tag ein Fahrzeugwort enthaelt (generisch, #93 fuegt
# weitere Typen hinzu); Zwei-/Fahrraeder sind keine Behaelter fuer Tote
VEHICLE_WORDS = frozenset(("car", "truck", "van", "bus", "ambulance", "taxi", "lorry", "vehicle",
                           "camper", "tractor", "suv", "pickup", "minibus", "coach"))
VEHICLE_MAX = {"bus": 3, "coach": 3, "minibus": 2}
P_VEHICLE_BODY = 0.35

P_PET = {"hund": 0.20, "katze": 0.25, "kleintier": 0.05}     # je Haushalt (wie Nachbarhaeuser)
PET_ROOMS = ("wohnzimmer", "kueche", "flur")
P_WALLET, P_BAG = 0.7, 0.3
BAG_KINDS = (("wallet", "corpse_wallet", "Geldbeutel"), ("bag", "corpse_bag", "Tasche"))


def is_vehicle_tag(tag):
    return bool(tag) and any(t in VEHICLE_WORDS for t in str(tag).lower().replace("-", "_").split("_"))


def _vehicle_slots(tag):
    toks = str(tag).lower().split("_")
    return max([VEHICLE_MAX.get(t, 1) for t in toks if t in VEHICLE_WORDS] or [1])


# ------------------------------------------------------------------ Plan (Welt)
def death_time(r):
    """Sterbezeit (Spielminuten, negativ) mit dreieckiger Epidemiekurve ueber ``OUTBREAK_DAYS``."""
    days = r.triangular(0.3, OUTBREAK_DAYS, OUTBREAK_DAYS * OUTBREAK_PEAK)
    return min(LATEST_MIN, -days * 1440.0)


def _pick(r, pairs):
    x, acc = r.random() * sum(w for _k, w in pairs), 0.0
    for k, w in pairs:
        acc += w
        if x < acc:
            return k
    return pairs[-1][0]


def _spec(w, sid, node, died_at, kind, bld=None, cont=None):
    spec = dict(id=sid, node=node, died_at=float(died_at), kind=kind, bld=bld, cont=cont)
    w.dead_specs[sid] = spec
    w.dead_at.setdefault(node, []).append(sid)
    return spec


def beside_vehicle(rect):
    """Kachel der Leiche eines Fahrzeug-Toten (#109): neben der Fahrertuer (links, mittig), damit
    sie die Fahrzeugmitte (Klickziel) nicht verdeckt. ``rect`` = Fahrzeug (x, y, w, h)."""
    rx, ry, rw, rh = rect
    return (rx - 2, ry + rh // 2)


def _bag(w, spec, rect=None, force=False):
    """Taschen/Geldbeutel neben der Leiche als Behaelter (Inhalt lazy beim Oeffnen). ``force``:
    mindestens der Geldbeutel (Fahrer hat Schluessel und Papiere dabei, #109)."""
    r = random.Random(f"{w.seed}|bag|{spec['id']}")
    node = w.nodes[spec["node"]]
    made = False
    for (otype, tag, name), p in zip(BAG_KINDS, (P_WALLET, P_BAG)):
        if r.random() >= p and not (force and otype == "wallet"):
            continue
        cid = f"bag~{spec['id'][7:]}~{otype}"
        w.add_container(Container(cid, spec["node"], otype, tag, otype, name=name))
        pos = node.pos or (0, 0)
        rc = list(rect) if rect else [int(pos[0]), int(pos[1]), 2, 1]
        if otype == "bag":                       # Tasche neben dem Geldbeutel: eigene Klickflaeche (#95)
            rc[0] += 2
        w.cont_geo[cid] = dict(rect=rc, frame=node.frame, level=node.level)
        w.dead_bags[cid] = spec["id"]
        made = True
    return made


def _household(r, beds, flats):
    cap = max(1, int(math.ceil(beds / max(1, flats))) * 2)
    return sum(min(cap, r.choices(HOUSEHOLD_SIZES, HOUSEHOLD_W)[0]) for _ in range(flats))


def _room_for(r, rooms, child=False):
    """Raum (nid, Typ, Ebene) fuer einen Bewohner: Schlafzimmer, Wohnzimmer, Bad ... gewichtet."""
    by = {}
    for nid, (rt, _lv) in sorted(rooms.items()):
        by.setdefault(rt, []).append(nid)
    if child and by.get("kinderzimmer") and r.random() < 0.5:
        return r.choice(by["kinderzimmer"])
    pairs = [(rt, ROOM_W.get(rt, ROOM_OTHER_W) * len(v)) for rt, v in sorted(by.items())
             if rt != "kinderzimmer" or not child]
    if not pairs:
        return sorted(rooms)[0]
    return r.choice(by[_pick(r, pairs)])


def plan_cell(w, c, ex, entrances, loose):
    """Tote der Zelle ``c`` planen. ``entrances`` = Eingangsknoten, ``loose`` = Behaelter-IDs
    ausserhalb von Gebaeuden (Fahrzeuge). Idempotent ueber ``w.dead_cells``."""
    if c in w.dead_cells:
        return
    w.dead_cells.add(c)
    keys = sorted(k for k in w.bld if k[0] == c)
    if not keys and not loose:
        return
    publics, homes, away = [], [], []
    touched = set()
    for key in keys:
        bd = w.bld[key]
        rooms = bd["rooms"]
        if not rooms:
            continue
        r = random.Random(f"{w.seed}|dead|{c}|{key[1]}")
        pub = PUBLIC.get(bd["type"])
        if pub:
            publics.append((key, bd))
            n = min(pub[2], pub[0] + int(bd["area_m2"] / pub[1]))
            for k in range(n):
                nid = r.choice(sorted(rooms))
                sp = _spec(w, f"corpse:w{c}-{key[1]}p{k}", nid, death_time(r), "public", key)
                _bag(w, sp)
                touched.add(nid)
            continue
        if bd["type"] != "house":
            continue
        flats = max(1, bd["flats"])
        beds = sum(1 for rt, _lv in rooms.values() if rt in ("schlafzimmer", "kinderzimmer"))
        base = death_time(r)
        homes_n = _household(r, beds, flats)
        t_first = base
        for k in range(homes_n):
            d = r.random()
            t_k = min(LATEST_MIN, base + r.uniform(0.0, HOUSEHOLD_SPREAD_H * 60.0))
            t_first = min(t_first, t_k)
            if d < P_DIE_HOME:
                nid = _room_for(r, rooms, child=k >= 2)
                sp = _spec(w, f"corpse:w{c}-{key[1]}h{k}", nid, t_k, "home", key)
                _bag(w, sp)
                touched.add(nid)
            elif d < P_DIE_HOME + P_DIE_AWAY:
                away.append((f"{key[1]}h{k}", t_k, r))
        homes.append((key, bd, rooms, t_first, r))
    # ---- Unterwegs gestorbene Bewohner: Fahrzeug, oeffentlicher Ort oder Strasse
    cars = []
    for cid in sorted(loose):
        tag = w.containers[cid].tag
        if is_vehicle_tag(tag):
            cars.append([cid, _vehicle_slots(tag), _vehicle_slots(tag)])
    streets = sorted(entrances) + ([f"cell_{c}"] if f"cell_{c}" in w.nodes else [])
    ra = random.Random(f"{w.seed}|dead|{c}|away")
    for label, t_k, _r in away:
        where = _pick(ra, AWAY_WHERE)
        free = [cv for cv in cars if cv[1] > 0]
        if where == "vehicle" and free:
            cv = free[ra.randrange(len(free))]
            cv[1] -= 1
            _place_vehicle(w, c, cv[0], f"corpse:w{c}-{label}v", t_k, touched)
            continue
        if where == "public" and publics:
            key, bd = publics[ra.randrange(len(publics))]
            nid = ra.choice(sorted(bd["rooms"]))
            sp = _spec(w, f"corpse:w{c}-{label}a", nid, t_k, "public", key)
            _bag(w, sp)
            touched.add(nid)
            continue
        if streets:
            nid = streets[ra.randrange(len(streets))]
            sp = _spec(w, f"corpse:w{c}-{label}s", nid, t_k, "street")
            _bag(w, sp)
            touched.add(nid)
    # ---- Fahrzeuge mit Insassen (unabhaengig von den Bewohnern: Fahrer und Fahrgaeste)
    for cid, free, total in cars:
        rv = random.Random(f"{w.seed}|dead|veh|{cid}")
        if rv.random() < P_VEHICLE_BODY:
            for k in range(min(free, 1 if total == 1 else rv.randint(1, total))):
                _place_vehicle(w, c, cid, f"corpse:w{c}-{cid.split(':', 1)[1]}v{k}",
                               death_time(rv), touched)
    # ---- Haustiere der Haushalte (verwildert/hungrig oder tot - das entscheidet das Alter)
    for key, bd, rooms, t_first, r in homes:
        for sp_ in P_PET:
            if r.random() < P_PET[sp_]:
                cand = sorted(n for n, (rt, _l) in rooms.items() if rt in PET_ROOMS) or sorted(rooms)
                nid = r.choice(cand)
                pid = f"pet:w{c}-{key[1]}{sp_[0]}"
                w.pet_specs[pid] = dict(id=pid, species=sp_, node=nid, t0=t_first, bld=key)
                w.pets_at.setdefault(nid, []).append(pid)
    for nid in sorted(touched):
        w.finalize_node_names(w.nodes[nid])


def _place_vehicle(w, c, cid, sid, died_at, touched):
    cont = w.containers[cid]
    geo = w.cont_geo.get(cid)
    sp = _spec(w, sid, cont.node, died_at, "vehicle", None, cid)
    rect = None
    if geo:                                      # Tasche/Geldbeutel neben der Leiche, nicht auf dem Auto
        bx, by = beside_vehicle(geo["rect"])
        rect = [bx - 2, by, 2, 1]
    _bag(w, sp, rect=rect, force=True)
    touched.add(cont.node)


# ------------------------------------------------------------------ Spawn (Sim)
def _node_ok(sim, node):
    return node in sim.world.nodes


def spawn_corpse(sim, spec):
    from . import bodies as BODIES
    oid, node = spec["id"], spec["node"]
    o = {"klasse": "corpse", "node": node, "wid": True}
    if spec.get("cont"):
        o["cont"] = spec["cont"]
    sim.objects[oid] = o
    sim.obj_state[oid] = {"zustand": "unberuehrt"}
    BODIES.init_corpse_state(sim, oid, died_at=spec["died_at"],
                             indoor=sim.world.nodes[node].kind == "room")
    if spec.get("cont"):
        _driver_key(sim, spec)


P_DRIVER_KEY = 0.85          # der tote Fahrer hat den Fahrzeugschluessel meist bei sich (#109)


def _driver_key(sim, spec):
    """Schluessel des Fahrzeugs in den Geldbeutel/die Tasche des Toten legen (nur vorgemerkt; entsteht
    beim Oeffnen, Ledger-Quelle ``vehicle_key``)."""
    from . import drive as DR
    if random.Random(f"{sim.seed}|dead|vkey|{spec['id']}").random() >= P_DRIVER_KEY:
        return
    bags = sorted(c for c, b in sim.world.dead_bags.items() if b == spec["id"])
    if bags:
        bags.sort(key=lambda c: not c.endswith("~wallet"))
        DR.key_to_corpse(sim, spec["cont"], bags[0])


def spawn_pet(sim, spec):
    from . import pets as PETS
    from .profile import PET_NAMES
    pid, sp = spec["id"], spec["species"]
    r = random.Random(f"{sim.seed}|{pid}|name")
    name = PET_NAMES[sp][r.randrange(len(PET_NAMES[sp]))] if sp in PET_NAMES else PETS.SPECIES_DE[sp]
    p = PETS._make(sim, pid, sp, name, f"{spec['bld'][0]}:{spec['bld'][1]}", spec["node"], False)
    p["wid"] = True
    PETS.age(sim, p, spec["t0"])
    p["feral"] = PETS.alive(p) and p["food"] < 0.6          # halb verhungert: verwildert/misstrauisch
    sim.pets[pid] = p


def ensure_nodes(sim, nodes):
    """Aus dem Plan alles an den Knoten ``nodes`` in Leichen/Tiere der Sim machen (einmalig)."""
    w = sim.world
    if not w.dead_at and not w.pets_at:
        return
    done = sim.__dict__.setdefault("dead_done", set())
    for node in sorted(nodes):
        for sid in w.dead_at.get(node, ()):
            if sid not in done:
                done.add(sid)
                spawn_corpse(sim, w.dead_specs[sid])
        for pid in w.pets_at.get(node, ()):
            if pid not in done:
                done.add(pid)
                spawn_pet(sim, w.pet_specs[pid])


def ensure_near(sim):
    """Toter am Ort der Figur: ihr Gebaeude, Nachbarraeume, Eingang und das Gelaende der Zelle."""
    w = sim.world
    if not w.dead_at and not w.pets_at:
        return
    st = sim.__dict__
    key = (sim.pos, len(w.dead_specs), len(w.pet_specs))
    if st.get("_dead_key") == key:
        return
    st["_dead_key"] = key
    ensure_nodes(sim, here_nodes(sim))


def here_nodes(sim):
    w = sim.world
    n = w.nodes[sim.pos]
    nodes = {sim.pos} | set(w.adj.get(sim.pos, ()))
    if n.bld:
        bd = w.bld[n.bld]
        nodes |= set(bd["nodes"]) | {bd["entrance"]}
    if n.cell and f"cell_{n.cell}" in w.nodes:
        nodes.add(f"cell_{n.cell}")
    return nodes


def visible_nodes(sess):
    """Knoten, deren Tote die Figur sieht: der eigene Ort, das eigene Gebaeude und alles
    Draussen in Sichtweite (Eingaenge naher Gebaeude, Fahrzeuge, Gelaende). Spawnt sie nebenbei."""
    from . import buildings as BL
    sim, w = sess.sim, sess.sim.world
    if not w.dead_at and not w.pets_at:
        return set()
    nodes = here_nodes(sim)
    keys, loose = BL.near_buildings(sess)
    for k in keys:
        nodes.add((w.bld.get(k) or w.coarse_bld[k])["entrance"])        # Grobknoten mitnehmen (#95)
    for cid in loose:
        nodes.add(w.containers[cid].node)
    ensure_nodes(sim, nodes)
    return nodes


def outdoors(sim, node):
    return sim.world.nodes[node].kind in ("outdoor", "outside")
