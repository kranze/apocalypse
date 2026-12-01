"""Weltgraph aus dem Worldgen-Ergebnis: Raeume des Starthauses als Knoten, Tueren als Kanten,
dazu grobe Knoten (2 Nachbarhaeuser, Supermarkt, Apotheke) mit Reisezeit. Statisch: aller
veraenderliche Zustand lebt in sim.Sim."""
from __future__ import annotations

import math
import random

import heapq

from proto.worldgen import generate
from proto.worldgen import nav
from proto.worldgen import frames as FR
from proto.worldgen.grids import Grids

from .names import container_label, de_text

TILE_M = 0.25
SPEED_M_MIN = 83.0       # v1: WALK_SPEED_M_PER_MIN (app/sim/constants.py)
DOOR_MIN = 0.1           # Zeit fuer das Durchqueren einer Tuer

# Schloesser: id -> Eigenschaften. difficulty = noetige Werkzeug-Kraft; bare = ohne Werkzeug
# moeglich; Zeiten in Minuten, Laerm in Einheiten (siehe sim.NOISE_*).
LOCKS = {
    "cellar": dict(name="Kellertuer", difficulty=1.0, bare=True, min_bare=15, min_tool=5,
                   noise_bare=5.0, noise_tool=2.0, injury_bare=0.25, home=False),
    "garage": dict(name="Garagen-Seitentuer", difficulty=1.5, bare=True, min_bare=15,
                   min_tool=6, noise_bare=6.0, noise_tool=3.0, injury_bare=0.25, home=True),
    "n1_door": dict(name="Nachbarhaus 1 Haustuer", difficulty=2.0, bare=True, min_bare=15,
                    min_tool=6, noise_bare=7.0, noise_tool=3.0, injury_bare=0.25, home=False),
    "n2_door": dict(name="Nachbarhaus 2 Haustuer", difficulty=2.0, bare=True, min_bare=15,
                    min_tool=6, noise_bare=7.0, noise_tool=3.0, injury_bare=0.25, home=False),
    "super_door": dict(name="Supermarkt-Glastuer", difficulty=1.0, bare=True, min_bare=8,
                       min_tool=4, noise_bare=10.0, noise_tool=6.0, injury_bare=0.30,
                       home=False),
    "pharm_door": dict(name="Apotheken-Rolltor", difficulty=3.0, bare=False, min_bare=0,
                       min_tool=12, noise_bare=0.0, noise_tool=5.0, injury_bare=0.0,
                       home=False),
}


STREET_OF = {"super": "dem Supermarkt", "pharm": "der Apotheke"}


class Node:
    """kind: room (Raum im Haus) | outside (Vor dem Haus) | outdoor (Aussenbereich: Strasse,
    Garten, Einfahrt, Eingangsbereich, Parkplatz) | coarse (Innenraum eines Hauses/Ladens)."""
    def __init__(self, nid, name, kind, pos=None, tap=False):
        self.id, self.name, self.kind, self.pos, self.tap = nid, name, kind, pos, tap
        self.public = False     # Laden: Regale sind von aussen bekannt (Typ, nicht Inhalt)
        self.cart_ok = kind in ("outside", "outdoor")   # Einkaufswagen nutzbar (draussen/eben)
        self.zone = ""          # home | n1 | n2 | super | pharm (zu welchem Grundstueck)
        self.containers = []   # Container-IDs (sortiert)
        self.looted_base = 0.0  # Anteil bereits gepluenderter Behaelter bei t=0
        self.looted_per_day = 0.0
        self.rtype = ""
        self.rects = []         # Raum-Rechtecke (x, y, w, h) in Kacheln (nur Raeume des Starthauses)
        self.frame = None       # Raster, in dem pos/rects liegen: None = Welt, sonst Frame-ID (#76)


class Container:
    def __init__(self, cid, node, otype, tag, label, xy=None, name=None):
        self.id, self.node, self.otype, self.tag, self.label = cid, node, otype, tag, label
        self.fridge = (otype == "fridge")
        self.xy = xy
        self.name = name or container_label(otype, tag)   # eindeutig je Raum (finalize)


class World:
    def __init__(self, seed):
        self.seed = seed
        self.nodes = {}
        self.containers = {}
        self.edges = {}     # (a,b) -> dict(minutes, lock, outside)
        self.adj = {}       # node -> sorted [nachbarn]
        self.home_rooms = []
        self.key_container = None   # Behaelter, in dem der Kellerschluessel liegt
        self.locks_init = {}
        self.meta = {}
        self.home_objs = []         # Moebel/Objekte des Starthauses: dict(type,x,y,w,h,blocks,node)
        self.player_start = None    # Start-Kachel der Figur (Generator)
        self.door_rects = {}        # (Knoten, Knoten) sortiert -> [x, y, w, h] der Tuer (Darstellung, #73)
        self.grids = None           # worldgen.grids.Grids (Wegfindung ueber Raster/Portale)
        self.home_frame = None      # Frame des Starthauses (gedrehtes Grundstueck, #76) oder None
        self.player_start_frame = None

    def add_node(self, node):
        self.nodes[node.id] = node
        self.adj.setdefault(node.id, [])

    def add_edge(self, a, b, minutes, lock=None, outside=False, meters=0.0):
        for x, y in ((a, b), (b, a)):
            self.edges[(x, y)] = dict(minutes=minutes, lock=lock, outside=outside, m=meters)
            if y not in self.adj[x]:
                self.adj[x].append(y)
                self.adj[x].sort()

    def add_container(self, c):
        self.containers[c.id] = c
        self.nodes[c.node].containers.append(c.id)
        self.nodes[c.node].containers.sort()

    def node_at_tile(self, x, y, frame=None):
        """Kachel -> Knoten (Darstellung/Klick-Bewegung, #71): der Raum des Starthauses, dessen
        Rechteck die Kachel enthaelt, sonst der naechste Aussenknoten (outside/outdoor) nach
        Luftlinie zwischen Kachel und Knotenposition. ``frame`` = Raster der Kachel (None =
        Welt, sonst Frame-ID, #76): Raeume gelten nur im Raster ihres Frames, Aussenknoten
        werden im Raster der Kachel gesucht (hat der Frame keinen, zaehlt das naechste Portal)."""
        if frame == self.home_frame:
            for nid in self.home_rooms:
                for (rx, ry, rw, rh) in self.nodes[nid].rects:
                    if rx <= x < rx + rw and ry <= y < ry + rh:
                        return nid
        outs = [n for n in self.nodes.values() if n.kind in ("outside", "outdoor") and n.pos
                and n.frame == frame]
        if not outs:
            outs = [n for n in self.nodes.values() if n.kind in ("outside", "outdoor") and n.pos
                    and n.frame is None]
            if frame is not None and self.grids is not None:
                x, y = self.grids.world_anchor(frame, (int(x), int(y)))
        best = min(outs, key=lambda n: (math.hypot(n.pos[0] - x, n.pos[1] - y), n.id))
        if frame is None and self.home_frame is not None and self.grids is not None                 and "outside" in self.nodes:
            # Welt-Kacheln direkt vor dem Tor des gedrehten Grundstuecks gehoeren zu "Vor dem Haus"
            gate = min((math.hypot(p["world"][0] - x, p["world"][1] - y)
                        for p in self.grids.portals[self.home_frame]), default=1e9)
            if gate <= 12 and gate < math.hypot(best.pos[0] - x, best.pos[1] - y):
                return "outside"
        return best.id

    def container_name(self, cid):
        c = self.containers.get(cid)
        return c.name if c else str(cid)

    def finalize_names(self):
        """Gleichnamige Behaelter im selben Raum eindeutig benennen (links/rechts, hinten ...)."""
        for n in self.nodes.values():
            groups = {}
            for cid in n.containers:
                groups.setdefault(self.containers[cid].name, []).append(cid)
            for base, cids in groups.items():
                if len(cids) < 2:
                    continue
                pts = [self.containers[c].xy for c in cids]
                if all(p is not None for p in pts):
                    xs = [p[0] for p in pts]
                    ys = [p[1] for p in pts]
                    axis = 0 if (max(xs) - min(xs)) >= (max(ys) - min(ys)) else 1
                    words = (("links", "rechts") if axis == 0 else ("hinten", "vorne"))
                    order = sorted(cids, key=lambda c: (self.containers[c].xy[axis], c))
                else:
                    words = ("links", "rechts")
                    order = sorted(cids)
                labels = ([words[0], words[1]] if len(order) == 2 else
                          [words[0], "Mitte", words[1]] if len(order) == 3 else
                          [f"Nr. {i + 1}" for i in range(len(order))])
                for cid, lab in zip(order, labels):
                    self.containers[cid].name = f"{base} ({lab})"

    def route(self, a, b, locked_ok=True, locks=None):
        """Kuerzester Weg (Dijkstra, Minuten). Rueckgabe (minuten, meter, pfad) oder None.
        Schloesser zaehlen als begehbar, ausser ``locks`` (dict id->Zustand) sperrt sie und
        ``locked_ok`` ist False."""
        dist = {a: 0.0}
        prev = {}
        pq = [(0.0, a)]
        while pq:
            d, n = heapq.heappop(pq)
            if n == b:
                break
            if d > dist.get(n, 1e18):
                continue
            for nb in self.adj[n]:
                e = self.edges[(n, nb)]
                if not locked_ok and e["lock"] and (locks or {}).get(e["lock"]) == "locked":
                    continue
                nd = d + e["minutes"]
                if nd < dist.get(nb, 1e18):
                    dist[nb] = nd
                    prev[nb] = n
                    heapq.heappush(pq, (nd, nb))
        if b not in dist:
            return None
        path = [b]
        while path[-1] != a:
            path.append(prev[path[-1]])
        path = path[::-1]
        meters = sum(self.edges[(x, y)].get("m", 0.0) for x, y in zip(path, path[1:]))
        return dist[b], meters, path


def _room_at(rooms, x, y):
    for r in rooms:
        for (rx, ry, rw, rh) in r["rects"]:
            if rx <= x < rx + rw and ry <= y < ry + rh:
                return r["id"]
    return None


def _center(rects):
    rx, ry, rw, rh = max(rects, key=lambda r: r[2] * r[3])
    return (rx + rw / 2.0, ry + rh / 2.0)


def _dist_m(p, q):
    return math.hypot(p[0] - q[0], p[1] - q[1]) * TILE_M


def _anchor_near(clear, W, H, px, py, rmax=8):
    for r in range(0, rmax + 1):
        best = None
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if max(abs(dx), abs(dy)) != r:
                    continue
                x, y = px + dx, py + dy
                if 0 <= x < W - 1 and 0 <= y < H - 1 and clear[y * W + x]:
                    d = dx * dx + dy * dy
                    if best is None or d < best[0]:
                        best = (d, x, y)
        if best:
            return best[1], best[2]
    return None


def _outside_point(b):
    x, y, w, h = b["front_door"]
    bx, by, bw, bh = b["rect"]
    cx, cy = x + w / 2.0, y + h / 2.0
    dx, dy = cx - (bx + bw / 2.0), cy - (by + bh / 2.0)
    if abs(dx) > abs(dy):
        return (int(x + w + 6) if dx > 0 else int(x - 8), int(cy) - 1)
    return (int(cx) - 1, int(y + h + 6) if dy > 0 else int(y - 8))


def _path_minutes(clear, W, H, a, b):
    if a is None or b is None:
        return None
    p = nav.find_path(clear, W, H, a, b)
    if not p:
        return None
    steps = 0.0
    for (x0, y0), (x1, y1) in zip(p, p[1:]):
        steps += 1.41421356 if (x0 != x1 and y0 != y1) else 1.0
    return steps * TILE_M / SPEED_M_MIN


def build(seed, wd=None):
    wd = wd or generate(seed)
    W = H = wd["width"]
    w = World(seed)
    rng = random.Random(f"{seed}|housesim|world")
    B = {b["id"]: b for b in wd["buildings"]}
    sb = B[wd["start_building"]]
    rooms = [r for r in wd["rooms"] if r["building"] == sb["id"]]
    hf = sb.get("frame")                 # gedrehtes Starthaus (#76): lokale Kacheln im Frame
    w.home_frame = hf
    w.player_start_frame = wd.get("player_start_frame")
    # ---- Raeume
    for r in sorted(rooms, key=lambda r: r["id"]):
        n = Node(f"r{r['id']}", r["name"], "room", pos=_center(r["rects"]),
                 tap=r["type"] in ("kueche", "bad"))
        n.rtype = r["type"]
        n.rects = [tuple(rc) for rc in r["rects"]]
        n.zone = "home"
        n.frame = hf
        w.add_node(n)
        w.home_rooms.append(n.id)
    w.player_start = tuple(wd["player_start"]) if wd.get("player_start") else None
    for o in wd["objects"]:
        if o["building"] == sb["id"] and o["room"] in {r["id"] for r in rooms}:
            w.home_objs.append(dict(type=o["type"], x=o["x"], y=o["y"], w=o["w"], h=o["h"],
                                    blocks=bool(o.get("blocks")), node=f"r{o['room']}"))
    out = Node("outside", "Vor dem Haus", "outside", pos=_outside_point(sb))
    out.zone = "home"
    out.frame = hf
    w.add_node(out)
    # ---- Tueren
    for (x, y, dw, dh, kind) in sb["doors"]:
        if dw <= dh:
            pa, pb = (x - 1, y + dh // 2), (x + dw, y + dh // 2)
        else:
            pa, pb = (x + dw // 2, y - 1), (x + dw // 2, y + dh)
        ra, rb = _room_at(rooms, *pa), _room_at(rooms, *pb)
        dc = (x + dw / 2.0, y + dh / 2.0)
        na = f"r{ra}" if ra is not None else None
        nb = f"r{rb}" if rb is not None else None
        if na and nb:
            m = (_dist_m(w.nodes[na].pos, dc) + _dist_m(dc, w.nodes[nb].pos)) / SPEED_M_MIN
            w.add_edge(na, nb, max(0.1, m) + DOOR_MIN)
            w.door_rects[tuple(sorted((na, nb)))] = [x, y, dw, dh]
        else:
            room = na or nb
            if room:
                m = (_dist_m(w.nodes[room].pos, dc) + _dist_m(dc, out.pos)) / SPEED_M_MIN
                w.add_edge(room, "outside", max(0.1, m) + DOOR_MIN)
                w.door_rects.setdefault(tuple(sorted((room, "outside"))), [x, y, dw, dh])
    # ---- Behaelter des Starthauses (Inhalt entsteht erst beim Oeffnen)
    room_node = {r["id"]: f"r{r['id']}" for r in rooms}
    for o in wd["objects"]:
        if o["building"] == sb["id"] and o["loot_tag"] and o["room"] in room_node:
            w.add_container(Container(f"o{o['id']}", room_node[o["room"]], o["type"],
                                      o["loot_tag"], o["type"], xy=(o["x"], o["y"])))
    flur = next((i for i in w.home_rooms if w.nodes[i].rtype == "flur"), w.home_rooms[0])
    # ---- Keller (synthetisch, abgeschlossen)
    cel = Node("cellar", "Keller", "room", pos=w.nodes[flur].pos)
    cel.zone = "home"
    cel.frame = hf
    w.add_node(cel)
    w.add_edge(flur, "cellar", 0.4, lock="cellar")
    for i, (otype, label) in enumerate([("cellar_shelf", "Kellerregal"),
                                        ("cellar_shelf", "Vorratsregal"),
                                        ("cellar_crate", "Kiste"), ("tool_box", "Werkzeugkasten")]):
        w.add_container(Container(f"cel{i}", "cellar", otype, otype, label, name=label))
    has_garage = rng.random() < 0.6     # (Garage wird erst nach dem Aussengraph angelegt;
                                        #  die Reihenfolge der Zufallszuege bleibt wie vor #63)
    # ---- Schluessel fuer den Keller: in einem Behaelter des Hauses (nicht immer)
    cands = sorted(c.id for c in w.containers.values()
                   if c.tag in ("kitchen_cabinet", "hallway_cabinet", "nightstand"))
    w.key_container = rng.choice(cands) if (cands and rng.random() < 0.7) else None
    # ---- Aussengraph aus dem Generator (#63): Grundstuecke, Eingangsbereiche, Parkplaetze,
    # Strassenabschnitte; Entfernungen = A*-Weglaenge auf dem echten Raster.
    sc = (sb["rect"][0] + sb["rect"][2] / 2.0, sb["rect"][1] + sb["rect"][3] / 2.0)
    if hf is not None:                   # Starthaus im Frame: Mittelpunkt in Weltkacheln
        sc = FR.to_world(next(f for f in wd["frames"] if f["id"] == hf), *sc)

    frames_by_id = {f["id"]: f for f in wd.get("frames", [])}

    def b_center(b):
        """Gebaeudemitte in Weltkacheln (Gebaeude in Frames liegen in lokalen Kacheln, #81)."""
        cx, cy = b["rect"][0] + b["rect"][2] / 2.0, b["rect"][1] + b["rect"][3] / 2.0
        if b.get("frame") is not None:
            return FR.to_world(frames_by_id[b["frame"]], cx, cy)
        return cx, cy

    def dist(b):
        bx, by = b_center(b)
        return math.hypot(bx - sc[0], by - sc[1])

    neigh = sorted([b for b in wd["buildings"] if b["type"] == "house" and b["id"] != sb["id"]],
                   key=lambda b: (dist(b), b["id"]))[:2]
    super_b = sorted([b for b in wd["buildings"] if b["type"] == "supermarket"],
                     key=lambda b: (dist(b), b["id"]))[0]
    pharm_b = sorted([b for b in wd["buildings"] if b["type"] == "pharmacy"],
                     key=lambda b: (dist(b), b["id"]))[0]
    clear = nav.clearance(nav.walk_map(wd), W, H)
    grids = w.grids = Grids(wd, clear)
    gnd = nav.decode_layer(wd["ground"], W, H)
    gcode = {nm: i for i, nm in enumerate(wd["legend"]["ground"])}
    plots = {p["id"]: p for p in wd["plots"]}
    streets = _street_tiles(gnd, gcode, clear, W, H)

    def anchor(pt, frame=None):
        fw, fh = grids.dims[frame]
        return _anchor_near(grids.clear[frame], fw, fh, int(pt[0]), int(pt[1]))

    pts = {"outside": anchor(w.nodes["outside"].pos, hf)}
    ptf = {"outside": hf}                # Raster (Frame-ID | None) je Ankerpunkt

    def plen(a, b):
        """Weglaenge in Metern zwischen zwei Ankerpunkten (A* je Raster, Spruenge ueber Portale)."""
        if pts[a] is None or pts[b] is None:
            return None
        t = grids.length(ptf[a], pts[a], ptf[b], pts[b])
        return None if t is None else t * TILE_M

    def add_outdoor(nid, name, pt, zone, frame=None):
        n = Node(nid, name, "outdoor", pos=pt)
        n.zone = zone
        n.frame = frame
        w.add_node(n)
        pts[nid] = anchor(pt, frame)
        ptf[nid] = frame
        return n

    def link(a, b, minutes_min=0.1):
        mm = plen(a, b)
        if mm is None:      # Fallback Luftlinie
            mm = _dist_m(w.nodes[a].pos, w.nodes[b].pos) * 1.35
        w.add_edge(a, b, max(minutes_min, mm / SPEED_M_MIN), outside=True, meters=mm)

    def plot_nodes(zone, b, label, kinds):
        """Eingang + optional Einfahrt/Garten/Parkplatz + Strassenpunkt eines Grundstuecks."""
        pl = plots.get(b["plot"])
        front = "outside" if zone == "home" else f"{zone}_front"
        zf = hf if zone == "home" else None          # Raster der Grundstuecks-Knoten
        if zone != "home":
            ep = _outside_point(b)
            if b.get("frame") is not None:      # Gebaeude in eigenem Frame: Eingang = Welt-Anker
                ep = grids.world_anchor(b["frame"], ep)
            add_outdoor(front, f"Eingang {label}", ep, zone)
        z_gnd, z_clear, z_w = gnd, clear, W
        if zf is not None:                           # gedrehtes Grundstueck: lokales Raster
            fr = grids.frames[zf]
            pl = {"x": 0, "y": 0, "w": fr["width"], "h": fr["height"]}
            z_gnd, z_clear, z_w = nav.decode_layer(fr["ground"], fr["width"], fr["height"]),                 grids.clear[zf], fr["width"]
        made = []
        if pl is not None:
            for kind in kinds:
                pt = _zone_tile(kind, z_gnd, gcode, z_clear, z_w, pl, b)
                if pt is None:
                    continue
                nid = f"{zone}_{kind}"
                if kind == "drive":
                    nm = "Einfahrt"
                elif kind == "garden":
                    nm = "Garten" if zone == "home" else f"Garten {label}"
                else:
                    nm = f"Parkplatz {label}"
                add_outdoor(nid, nm, pt, zone, zf)
                made.append(nid)
        sid = f"street_{zone}"
        st = _nearest_street(streets, grids.world_anchor(ptf[front], pts[front])
                             if pts[front] else pts[front])
        sn = Node(sid, "Strasse vor dem Haus" if zone == "home" else f"Strasse vor {STREET_OF.get(zone, label)}",
                  "outdoor", pos=st)
        sn.zone = zone
        w.add_node(sn)
        pts[sid] = st
        ptf[sid] = None
        for nid in made:
            link(front, nid)
        link(front, sid)
        return front

    plot_nodes("home", sb, "Haus", ("drive", "garden"))
    specs = [("n1", "Nachbarhaus 1", neigh[0], "n1_door", rng.random() < 0.5, "house"),
             ("n2", "Nachbarhaus 2", neigh[1], "n2_door", rng.random() < 0.5, "house"),
             ("super", "Supermarkt", super_b, "super_door", rng.random() < 0.8, "shop"),
             ("pharm", "Apotheke", pharm_b, "pharm_door", True, "shop")]
    coarse = []
    for (nid, name, b, lock, locked, kind) in specs:
        front = plot_nodes(nid, b, name, ("garden",) if kind == "house" else ("lot",))
        n = Node(nid, name, "coarse", pos=w.nodes[front].pos)
        n.zone = nid
        if kind == "house":
            n.looted_base, n.looted_per_day = 0.10, 0.05
        else:
            n.looted_base, n.looted_per_day = (0.30, 0.12) if nid == "super" else (0.25, 0.10)
            n.public = True
            n.cart_ok = True
        w.add_node(n)
        for o in wd["objects"]:
            if o["building"] == b["id"] and o["loot_tag"]:
                w.add_container(Container(f"o{o['id']}", nid, o["type"], o["loot_tag"], o["type"],
                                          xy=(o["x"], o["y"])))
        w.add_edge(front, nid, DOOR_MIN + 0.2, lock=lock, outside=True)
        coarse.append((nid, lock, locked))
    # Strassenabschnitte verbinden: Spannbaum (Prim) + je Strasse die 2 naechsten
    sids = [f"street_{z}" for z in ("home", "n1", "n2", "super", "pharm")]
    pair = {}
    for i, a in enumerate(sids):
        for b in sids[i + 1:]:
            mm = plen(a, b)
            if mm is None:
                mm = _dist_m(w.nodes[a].pos, w.nodes[b].pos) * 1.35
            pair[(a, b)] = pair[(b, a)] = mm
    chosen = set()
    seen = {sids[0]}
    while len(seen) < len(sids):
        a, b = min(((a, b) for a in sorted(seen) for b in sids if b not in seen),
                   key=lambda e: (pair[e], e))
        chosen.add(tuple(sorted((a, b))))
        seen.add(b)
    for a in sids:
        for b in sorted((x for x in sids if x != a), key=lambda x: (pair[(a, x)], x))[:2]:
            chosen.add(tuple(sorted((a, b))))
    for a, b in sorted(chosen):
        mm = pair[(a, b)]
        w.add_edge(a, b, max(0.1, mm / SPEED_M_MIN), outside=True, meters=mm)
    # ---- Garage (nicht in jedem Haus; synthetisch, von der Einfahrt bzw. vor dem Haus)
    if has_garage:
        g = Node("garage", "Garage", "room", pos=out.pos)
        g.zone = "home"
        g.frame = hf
        w.add_node(g)
        gate = "home_drive" if "home_drive" in w.nodes else "outside"
        w.add_edge(gate, "garage", 0.4, lock="garage")
        for i, (otype, tag) in enumerate([("garage_shelf", "garage_shelf"),
                                          ("workbench", "workbench"),
                                          ("tool_chest", "tool_chest")]):
            w.add_container(Container(f"gar{i}", "garage", otype, tag, otype))
    # ---- Einkaufswagen-Stellplatz am Supermarkt-Eingang
    w.add_container(Container("cart_super", "super_front", "cart_park", "cart_park", "cart_park"))
    locks_init = {"cellar": "locked"}
    if "garage" in w.nodes:
        locks_init["garage"] = "locked"
    for (nid, lid, locked) in coarse:
        if locked:
            locks_init[lid] = "locked"
    w.locks_init = locks_init
    w.finalize_names()
    r_super = w.route("outside", "super")
    w.meta = {"size": W, "start_building": sb["id"], "template": sb["template"],
              "garage": "garage" in w.nodes, "key_container": w.key_container,
              "n_home_containers": sum(1 for c in w.containers.values()
                                       if c.node in w.home_rooms),
              "super_min": round(r_super[0], 1) if r_super else None,
              "super_m": round(r_super[1]) if r_super else None,
              "locked": sorted(k for k, v in locks_init.items() if v == "locked")}
    return w


# ------------------------------------------------------------------ Zonen-Helfer (Aussengraph)
def _path_len_m(clear, W, H, a, b):
    if a is None or b is None:
        return None
    p = nav.find_path(clear, W, H, a, b)
    if not p:
        return None
    steps = 0.0
    for (x0, y0), (x1, y1) in zip(p, p[1:]):
        steps += 1.41421356 if (x0 != x1 and y0 != y1) else 1.0
    return steps * TILE_M


def _street_tiles(gnd, gcode, clear, W, H):
    """Freie Gehweg-Kacheln (Strassenrand) als Kandidaten fuer Strassenpunkte."""
    code = gcode.get("sidewalk")
    out = []
    for y in range(0, H - 1, 2):
        row = y * W
        for x in range(0, W - 1, 2):
            if gnd[row + x] == code and clear[row + x]:
                out.append((x, y))
    return out


def _nearest_street(streets, pt):
    px, py = pt if pt else (0, 0)
    return min(streets, key=lambda t: ((t[0] - px) ** 2 + (t[1] - py) ** 2, t))


def _zone_tile(kind, gnd, gcode, clear, W, plot, b):
    """Anker eines Grundstuecks-Bereichs: drive (Einfahrt), lot (Parkplatz), garden (Garten
    hinter dem Haus). None, wenn das Grundstueck so etwas nicht hat."""
    code = gcode.get({"drive": "driveway", "lot": "lot", "garden": "grass"}[kind])
    if code is None:
        return None
    x0, y0, pw, ph = plot["x"], plot["y"], plot["w"], plot["h"]
    bx, by, bw, bh = b["rect"]
    cands = []
    for y in range(y0, y0 + ph):
        row = y * W
        for x in range(x0, x0 + pw):
            if gnd[row + x] == code and clear[row + x]:
                if kind == "garden" and (bx - 6 <= x <= bx + bw + 6 and by - 6 <= y <= by + bh + 6):
                    continue        # nicht direkt an der Hauswand
                cands.append((x, y))
    if len(cands) < 8:
        return None
    fx, fy, fw, fh = b["front_door"]
    if kind == "garden":       # hinter dem Haus: Spiegelpunkt der Haustuer am Hausmittelpunkt
        cx, cy = bx + bw / 2.0, by + bh / 2.0
        tx, ty = 2 * cx - (fx + fw / 2.0), 2 * cy - (fy + fh / 2.0)
    else:
        tx = sum(c[0] for c in cands) / len(cands)
        ty = sum(c[1] for c in cands) / len(cands)
    return min(cands, key=lambda c: ((c[0] - tx) ** 2 + (c[1] - ty) ** 2, c))
