"""Gebaeude der Hex-Welt als Sim-Orte (#92).

``World.sync_cells`` ruft ``add_cell_buildings`` fuer jede neu angelegte Zelle. Jedes Gebaeude der
Zelle (ausser den Sonderfaellen Start, Nachbarhaus 1/2, Supermarkt, Apotheke, die ``world.build``
als grobe Knoten anlegt) wird zu Sim-Knoten mit derselben Logik wie das Starthaus:

* je Raum (aller Ebenen, #83) ein Knoten, Tueren als Kanten, Treppen/Aufzuege als vertikale Portale;
* Behaelter aus Export-Objekten mit ``loot_tag`` (Inhalt entsteht lazy erst beim Oeffnen, Katalog #74
  mit denselben Kappen - jedes Gebaeude ist ein eigener Katalog-Ort, siehe ``catalog.slot_of``);
* die Haustuer als Schloss (fremde Haeuser ueberwiegend verschlossen), Innentueren zu.

Objekte mit ``loot_tag`` ausserhalb von Gebaeuden (z. B. Fahrzeuge) werden an den naechsten Eingang
gehaengt. Alles ist deterministisch (Seed + Zelle + Gebaeude-ID), nur Sim-Daten, idempotent (je
Zelle einmal) und unabhaengig von der Reihenfolge, in der Zellen angelegt werden.
"""
from __future__ import annotations

import math
import random

from proto.worldgen import frames as FR

from . import world as W
from .world import Container, Node

NEAR_TILES = 120            # Sichtweite fuer Klickziele fremder Gebaeude (Kacheln, 0,25 m = 30 m)
KNN = 3                     # Verbindungen eines Eingangs zu den naechsten Aussenknoten der Zelle
P_LOCKED = {"house": 0.8, "supermarket": 0.8}   # Wahrscheinlichkeit einer verschlossenen Haustuer (sonst 0,7)
SHOPS = ("supermarket", "pharmacy")      # Katalog-Orte mit eigenem Slot (``catalog.SLOTS``)

LOCK_TYPES = {
    "supermarket": W.LOCKS["super_door"],
    "pharmacy": W.LOCKS["pharm_door"],
}
LOCK_HOUSE = W.LOCKS["n1_door"]
TYPE_NAMES = {"house": "Haus", "supermarket": "Supermarkt", "pharmacy": "Apotheke",
              "bakery": "Baeckerei", "gas_station": "Tankstelle", "kiosk": "Kiosk",
              "hardware": "Baumarkt", "electronics_shop": "Elektrohandel",
              "flower_shop": "Blumenladen", "warehouse": "Lager"}


def building_label(ex, b):
    """Anzeigename ohne interne ID (#108): nur nummeriert (1-basiert), wenn die Zelle mehrere
    Gebaeude desselben Typs hat, sonst bloss der Typname."""
    name = TYPE_NAMES.get(b["type"], "Gebaeude")
    same = sorted(x["id"] for x in ex.get("buildings", ()) if x["type"] == b["type"])
    if len(same) > 1 and b["id"] in same:
        return f"{name} {same.index(b['id']) + 1}"
    return name


def zone_of(c, b):
    """Katalog-Ort des Gebaeudes: ``super~``/``pharm~`` nutzen die Laden-Slots, sonst ``bld~``."""
    base = {"supermarket": "super", "pharmacy": "pharm"}.get(b["type"], "bld")
    return f"{base}~{c}~{b['id']}"


def _world_xy(frames, frame, x, y):
    return FR.to_world(frames[frame], x, y) if frame is not None else (x, y)


def add_cell_buildings(w, c, ex, gr):
    """Knoten fuer alle Gebaeude der Zelle ``c`` (Export ``ex``, Raster ``gr``) anlegen."""
    if not ex.get("buildings") and not any(o.get("loot_tag") for o in ex.get("objects", ())):
        return
    org = ex["cell"]["origin_tile"]
    frames = {f["id"]: f for f in ex.get("frames", [])}
    rooms_of, levels_of, objs_of = {}, {}, {}
    for r in ex["rooms"]:
        rooms_of.setdefault(r["building"], []).append(r)
    for e in ex.get("levels", []):
        levels_of.setdefault(e["building"], []).append(e)
    loose = []
    for o in ex["objects"]:
        if o.get("loot_tag") and o.get("building") in (None, -1):
            loose.append(o)
        objs_of.setdefault(o.get("building"), []).append(o)
    for e in ex.get("levels", []):
        for o in e["objects"]:
            objs_of.setdefault(e["building"], []).append(o)
    entrances = []
    for b in sorted(ex["buildings"], key=lambda b: b["id"]):
        if (c, b["id"]) in w.placed or not rooms_of.get(b["id"]):
            continue
        ent = _building(w, c, ex, gr, b, rooms_of[b["id"]], levels_of.get(b["id"], []),
                        objs_of.get(b["id"], []), frames, org)
        if ent:
            entrances.append(ent)
    _link_entrances(w, c, gr, entrances)
    for o in sorted(loose, key=lambda o: o["id"]):
        _loose_object(w, c, o, frames, org, entrances)
    from . import dead as DEAD                        # Tote und Haustiere der Zelle (#94)
    cids = [f"{c}:o{o['id']}" for o in loose]
    DEAD.plan_cell(w, c, ex, entrances, [x for x in cids if x in w.containers])
    w.__dict__.pop("_catalog_instances", None)       # Katalog-Orte neu bestimmen (neue Behaelter)


def _building(w, c, ex, gr, b, rooms, lv_entries, objs, frames, org):
    bid, frame = b["id"], b.get("frame")
    key = (c, bid)
    rng = random.Random(f"{w.seed}|bld|{c}|{bid}")
    sp = w.special.get(key)                  # Sonderrolle (super/pharm/n1/n2, #105)
    zone = sp["alias"] if sp else zone_of(c, b)
    label = building_label(ex, b)
    shop = b["type"] in SHOPS
    pre = f"{c}:"
    all_rooms = [dict(r, level=0) for r in rooms]
    for e in lv_entries:
        all_rooms += [dict(r, level=e["level"]) for r in e["rooms"]]
    nid_of = {}
    nodes = []
    alias_rid = None
    if sp:                                   # Eingangsraum der Haustuer bekommt die Rolle als Knoten-ID
        fx, fy, fw_, fh_ = b["front_door"][:4]
        pts = ((fx + fw_ // 2, fy - 1), (fx + fw_ // 2, fy + fh_)) if fw_ > fh_ else             ((fx - 1, fy + fh_ // 2), (fx + fw_, fy + fh_ // 2))
        rms0_ = [r for r in all_rooms if r["level"] == 0]
        alias_rid = next((W._room_at(rms0_, *p) for p in pts if W._room_at(rms0_, *p) is not None),
                         None)
    for r in sorted(all_rooms, key=lambda r: r["id"]):
        if not r["rects"]:
            continue
        nid = sp["alias"] if (sp and r["id"] == alias_rid and r["level"] == 0) else f"{pre}r{r['id']}"
        n = Node(nid, f"{r['name']} ({label})", "room", pos=W._center(r["rects"]))
        n.rects = [tuple(rc) for rc in r["rects"]]
        n.zone, n.frame, n.cell, n.level, n.bld = zone, frame, c, r["level"], key
        if shop:
            n.public, n.cart_ok = True, True
            n.looted_base, n.looted_per_day = (0.30, 0.12) if b["type"] == "supermarket" else (0.25, 0.10)
        else:
            n.looted_base, n.looted_per_day = 0.10, 0.05
        w.add_node(n)
        w.cell_rooms.setdefault(c, []).append(nid)
        nid_of[r["id"]] = nid
        nodes.append(nid)
    if not nodes:
        return None
    # ---- Eingang (Aussenknoten, Raster der Zelle) und Haustuer
    if sp:
        ent = sp["front"]
        w.nodes[ent].bld = key
    else:
        ep = W._outside_point(b)
        if frame is not None:
            ep = gr.world_anchor(frame, ep)
        ent = f"{pre}bf{bid}"
        en = Node(ent, f"Eingang {label}", "outdoor", pos=(int(ep[0]), int(ep[1])))
        en.zone, en.cell, en.bld = zone, c, key
        w.add_node(en)
    doors = []

    def door_edges(dlist, rms, lvl):
        for (x, y, dw, dh, kind) in dlist:
            if dw <= dh:
                pa, pb = (x - 1, y + dh // 2), (x + dw, y + dh // 2)
            else:
                pa, pb = (x + dw // 2, y - 1), (x + dw // 2, y + dh)
            ra, rb = W._room_at(rms, *pa), W._room_at(rms, *pb)
            na, nb = nid_of.get(ra), nid_of.get(rb)
            dc = (x + dw / 2.0, y + dh / 2.0)
            if na and nb and na != nb:
                mins = (W._dist_m(w.nodes[na].pos, dc) + W._dist_m(dc, w.nodes[nb].pos)) / W.SPEED_M_MIN
                w.add_edge(na, nb, max(0.1, mins) + W.DOOR_MIN)
                k = tuple(sorted((na, nb)))
                w.bdoors[k] = dict(rect=[x, y, dw, dh], node=na, level=lvl, bld=key)
                w.add_passage(na, (x, y, dw, dh))
                w.add_passage(nb, (x, y, dw, dh))
                doors.append(k)
            elif kind == "front" and (na or nb) and "front" not in front:
                front["front"] = (na or nb, [x, y, dw, dh], lvl)
            elif kind == "gate" and (na or nb) and "gate" not in front and lvl == 0:
                front["gate"] = (na or nb, [x, y, dw, dh], lvl)       # Ladetor (#105)

    front = {}
    door_edges(b["doors"], [r for r in all_rooms if r["level"] == 0], 0)
    for e in lv_entries:
        door_edges(e["doors"], e["rooms"], e["level"])
    if "front" not in front:                    # Haustuer ohne erkennbaren Raum: erster Raum der Ebene 0
        ground = [nid_of[r["id"]] for r in sorted(all_rooms, key=lambda r: r["id"])
                  if r["level"] == 0 and r["id"] in nid_of]
        entry = ground[0] if ground else nodes[0]
        fd = b["front_door"]
        front["front"] = (entry, [fd[0], fd[1], fd[2], fd[3]], 0)
    entry, rect, lvl = front["front"]
    lid = sp["lock"] if sp else f"{c}:bld{bid}"
    if not sp:
        lk = dict(LOCK_TYPES.get(b["type"], LOCK_HOUSE))
        lk["name"] = f"Haustuer {label}" if not shop else f"Eingang {label}"
        W.LOCKS[lid] = lk
    w.guard[lid] = entry
    w.guard_all[lid] = set(nodes)
    w.foreign_locks.add(lid)
    mins = (W._dist_m(w.nodes[entry].pos, (rect[0], rect[1])) + 2.0) / W.SPEED_M_MIN
    w.add_edge(ent, entry, max(0.1, mins) + W.DOOR_MIN, lock=lid)
    k = tuple(sorted((ent, entry)))
    w.bdoors[k] = dict(rect=rect, node=entry, level=lvl, bld=key)
    w.add_passage(entry, tuple(rect))
    doors.append(k)
    if not sp and rng.random() < P_LOCKED.get(b["type"], 0.7):
        w.locks_init[lid] = "locked"
    gate = front.get("gate")
    gate_lid = None
    if gate and gate[0] != entry and b["type"] not in ("house", "garage"):
        # Ladetor/Anlieferung (#105): zweiter Zugang von aussen, immer verschlossen (Rolltor)
        gate_lid = f"{lid}g"
        gk = dict(W.LOCKS["pharm_door"])
        gk["name"] = f"Ladetor {label}"
        W.LOCKS[gate_lid] = gk
        w.guard[gate_lid] = gate[0]
        w.guard_all[gate_lid] = set(nodes)
        w.foreign_locks.add(gate_lid)
        w.locks_init[gate_lid] = "locked"
        gm = (W._dist_m(w.nodes[gate[0]].pos, (gate[1][0], gate[1][1])) + 2.0) / W.SPEED_M_MIN
        w.add_edge(ent, gate[0], max(0.1, gm) + W.DOOR_MIN, lock=gate_lid)
        kg = tuple(sorted((ent, gate[0])))
        w.bdoors[kg] = dict(rect=gate[1], node=gate[0], level=gate[2], bld=key)
        w.add_passage(gate[0], tuple(gate[1]))
        doors.append(kg)
    from . import windows as WIN                     # Fenster der Ebene 0 (#95)
    rms0 = [r for r in all_rooms if r["level"] == 0]
    WIN.register(w, c, bid, ex, b, lambda x, y: nid_of.get(W._room_at(rms0, x, y)), ent, key)
    # ---- Treppen und Aufzuege
    for sh in b.get("shafts", []):
        lvs = sorted(int(k_) for k_ in sh["rooms"])
        land = {lv: nid_of.get(sh["rooms"][str(lv)]) for lv in lvs}
        if sh["kind"] == "elevator":
            cab = {}
            for lv in (k_ for k_ in lvs if k_ >= 0):
                if not land[lv] or land[lv] not in w.nodes:
                    continue
                cn = Node(f"{pre}lift_{bid}_{sh['id']}_{lv}", f"Aufzug ({label})", "room",
                          pos=w.nodes[land[lv]].pos)
                cn.zone, cn.frame, cn.cell, cn.level, cn.bld = zone, frame, c, lv, key
                w.add_node(cn)
                nodes.append(cn.id)
                w.add_edge(land[lv], cn.id, W.LIFT_DOOR_MIN, vertical="liftdoor")
                cab[lv] = cn.id
            ks = sorted(cab)
            for i, l1 in enumerate(ks):
                for l2 in ks[i + 1:]:
                    w.add_edge(cab[l1], cab[l2],
                               W.ELEVATOR_WAIT_MIN + W.ELEVATOR_MIN_PER_LEVEL * (l2 - l1),
                               vertical="elevator", levels=l2 - l1)
            continue
        for l1, l2 in zip(lvs, lvs[1:]):
            n1, n2 = land[l1], land[l2]
            if n1 and n2 and n1 != n2:
                w.add_edge(n1, n2, W.STAIRS_MIN * (l2 - l1), vertical="stairs", levels=l2 - l1)
    # ---- Behaelter (Inhalt entsteht erst beim Oeffnen)
    conts = []
    for o in sorted(objs, key=lambda o: o["id"]):
        nid = nid_of.get(o.get("room"))
        if nid is None:
            continue
        if o.get("blocks"):
            w.node_objs.setdefault(nid, []).append(
                dict(x=o["x"], y=o["y"], w=o["w"], h=o["h"], blocks=True))
        if o.get("loot_tag"):
            cid = f"{pre}o{o['id']}"
            w.add_container(Container(cid, nid, o["type"], o["loot_tag"], o["type"],
                                      xy=(o["x"], o["y"])))
            w.cont_geo[cid] = dict(rect=[o["x"], o["y"], o["w"], o["h"]], frame=frame,
                                   level=w.nodes[nid].level)
            conts.append(cid)
    for nid in nodes:
        w.finalize_node_names(w.nodes[nid])
    br = b["rect"]
    gx, gy = _world_xy(frames, frame, br[0] + br[2] / 2.0, br[1] + br[3] / 2.0)
    flats = {r.get("flat") for r in all_rooms if r.get("flat") is not None}
    area = sum(rc[2] * rc[3] for r in all_rooms for rc in r["rects"]) * W.TILE_M ** 2
    w.bld[key] = dict(cell=c, id=bid, type=b["type"], zone=zone, label=label, entrance=ent,
                      rooms={nid_of[r["id"]]: (r.get("type", ""), r["level"]) for r in all_rooms
                             if r["id"] in nid_of},
                      area_m2=area, flats=len(flats) or 1,
                      entry=entry, lock=lid, gate_lock=gate_lid, nodes=nodes, containers=conts, doors=sorted(doors),
                      center=(gx + org[0], gy + org[1]), radius=math.hypot(br[2], br[3]) / 2.0)
    return ent


def _link_entrances(w, c, gr, entrances):
    """Eingaenge mit den naechsten Aussenknoten derselben Zelle und dem Gelaendeknoten verbinden
    (Luftlinie x 1,35). Nur Knoten derselben Zelle: unabhaengig von der Anlege-Reihenfolge."""
    if not entrances:
        return
    cellnode = w.nodes.get(f"cell_{c}")
    pts = {}
    for n in w.nodes.values():
        if n.cell != c or n.kind not in ("outside", "outdoor") or not n.pos or n.water_source \
                or n.id.startswith("cell_"):
            continue
        p = n.pos if n.frame is None else gr.world_anchor(n.frame, n.pos)
        pts[n.id] = (p[0], p[1])
    for ent in entrances:
        p = pts[ent]
        near = sorted((math.hypot(p[0] - q[0], p[1] - q[1]), nid) for nid, q in pts.items()
                      if nid != ent)[:KNN]
        for d, nid in near:
            mm = d * W.TILE_M * 1.35
            w.add_edge(ent, nid, max(0.1, mm / W.SPEED_M_MIN), outside=True, meters=mm)
        if cellnode is not None:
            q = cellnode.pos
            mm = math.hypot(p[0] - q[0], p[1] - q[1]) * W.TILE_M * 1.35
            w.add_edge(ent, cellnode.id, max(0.1, mm / W.SPEED_M_MIN), outside=True, meters=mm)


def _loose_object(w, c, o, frames, org, entrances):
    """Objekt mit loot_tag ausserhalb von Gebaeuden (Fahrzeug u. a.): Behaelter am naechsten Eingang
    der Zelle (sonst am Gelaendeknoten)."""
    frame = o.get("frame")
    gx, gy = _world_xy(frames, frame, o["x"] + o["w"] / 2.0, o["y"] + o["h"] / 2.0)
    gx, gy = gx + org[0], gy + org[1]
    node = None
    best = None
    for ent in entrances:
        n = w.nodes[ent]
        d = math.hypot(n.pos[0] + org[0] - gx, n.pos[1] + org[1] - gy)
        if best is None or d < best:
            best, node = d, ent
    node = node or f"cell_{c}"
    if node not in w.nodes:
        return
    cid = f"{c}:o{o['id']}"
    w.add_container(Container(cid, node, o["type"], o["loot_tag"], o["type"], xy=(o["x"], o["y"])))
    w.cont_geo[cid] = dict(rect=[o["x"], o["y"], o["w"], o["h"]], frame=frame, level=0)
    w.loose[cid] = (gx, gy)
    w.finalize_node_names(w.nodes[node])


def near_buildings(sess):
    """Gebaeude-Schluessel und lose Behaelter in Sichtweite der Figur (Klickziele)."""
    w, sim = sess.sim.world, sess.sim
    if not w.bld and not w.loose and not w.coarse_bld:
        return [], []
    cw = w.cells
    pos = w.nodes[sim.pos]
    here = pos.bld
    g = None
    cell, t, frame = getattr(sess, "cell", None), getattr(sess, "tile", None), getattr(sess, "frame", None)
    if cw is not None and cell and t is not None and cw.is_materialized(cell):
        gr = w.cell_grids.get(cell)
        if frame is not None and gr is not None:
            t = gr.world_anchor(frame, t)
        g = cw.global_tile(cell, t)
    keys = []
    for key, bd in sorted(list(w.bld.items()) + list(w.coarse_bld.items())):
        if key == here or (bd.get("coarse") and sim.pos in bd["nodes"]) or (g is not None and
                           math.hypot(bd["center"][0] - g[0], bd["center"][1] - g[1])
                           <= NEAR_TILES + bd["radius"]):
            keys.append(key)
    loose = [cid for cid, (x, y) in sorted(w.loose.items())
             if g is not None and math.hypot(x - g[0], y - g[1]) <= NEAR_TILES]
    return keys, loose
