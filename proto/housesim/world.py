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
WATER_INFRA = ("water_tower", "pumping_station", "reservoir_covered")
WATER_CLICK_TILES = 12                   # Klickradius auf eine Wasserstelle (Kacheln)
WATER_PER_TYPE, WATER_MAX = 2, 12        # Wasserquellen (#85): je Typ die naechsten, insgesamt
WATER_NAMES = {"well": "Brunnen", "spring": "Quelle", "drinking_water": "Trinkwasserstelle",
               "fountain": "Zierbrunnen", "hydrant": "Hydrant", "stream": "Bach", "river": "Fluss",
               "pond": "Teich", "lake": "See"}
SPEED_M_MIN = 83.0       # v1: WALK_SPEED_M_PER_MIN (app/sim/constants.py)
DOOR_MIN = 0.1           # Zeit fuer das Durchqueren einer Tuer
STAIRS_MIN = 0.3         # Minuten je Stockwerk ueber die Treppe (ohne Last), #83
STAIRS_M = 3.0           # Hoehenmeter je Stockwerk (Last/Durst beim Steigen)
ELEVATOR_WAIT_MIN = 0.25     # Warten + Einsteigen im Aufzug
LIFT_DOOR_MIN = 0.05         # Flur <-> Aufzugkabine
ELEVATOR_MIN_PER_LEVEL = 0.08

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
        self.passage = []       # Tuerkacheln (x, y, w, h), die an den Raum grenzen (Wegkachel, nicht Raum)
        self.frame = None       # Raster, in dem pos/rects liegen: None = Welt, sonst Frame-ID (#76)
        self.cell = None        # Hex-Welt (#88): Zelle, deren Raster pos/frame gehoeren; None = Einzel-Ausschnitt
        self.level = 0          # Ebene im Gebaeude (#83): -1 Keller, 0 EG, 1.. Obergeschosse
        self.flat = None        # Wohnung (Mehrfamilienhaus, #83): Wohnungs-ID, sonst None
        self.water_source = False   # Wasserstelle (#85): Haken fuer bodies.water_contaminated
        self.bld = None             # Hex-Welt (#92): Gebaeude-Schluessel (Zelle, ID) fremder Gebaeude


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
        self.player_start_level = 0    # Ebene der Startkachel (#83)
        self.start_node = None         # Start-Knoten, wenn nicht das erste Schlafzimmer (Wohnung, #83)
        self.guard = {}                # Schloss-ID -> Knoten dahinter (dynamische Schloesser, #83)
        self.shafts = []               # Treppen/Aufzuege des Starthauses: dict(id, kind, rect, rooms)
        self.level_range = (0, 0)      # (tiefste, hoechste) Ebene des Starthauses
        self.home_cell = None          # Hex-Welt (#88): Zelle des Starthauses (None = Einzel-Ausschnitt)
        self.cells = None              # hexworld.cells.CellWorld oder None
        self.cell_grids = {}           # Zelle -> Grids (Hex-Welt)
        self.water_sources = {}        # Wasserquellen (#85): id -> dict(type, props, node, cell, tile)
        self.water_infra = {}          # Wasserturm/Pumpwerk (#85): Typ -> Anzahl (Netzdruck)
        # Hex-Welt (#92): alle Gebaeude der angelegten Zellen als Sim-Orte (buildings.py)
        self.special = {}              # Hex-Welt: (Zelle, ID) -> Sonderrolle (super, pharm, n1, n2) eines echten Gebaeudes (#105)
        self.placed = set()            # (Zelle, Gebaeude-ID) mit eigenem Sonderknoten (Start, n1, n2, super, pharm)
        self.bld = {}                  # (Zelle, ID) -> dict(Gebaeude-Daten, Knoten, Behaelter, Tueren)
        self.bdoors = {}               # (Knoten, Knoten) sortiert -> dict(rect, node, level, bld) fremder Tueren
        self.cont_geo = {}             # Behaelter-ID -> dict(rect, frame, level) fremder Behaelter
        self.loose = {}                # Behaelter-ID -> globale Kachel (Objekte ausserhalb von Gebaeuden)
        self.dead_specs = {}           # Tote der Hex-Welt (#94): Leichen-ID -> Bauplan (dead.py)
        self.dead_at = {}              # Knoten -> Leichen-IDs (Plan)
        self.dead_bags = {}            # Behaelter-ID (Tasche/Geldbeutel) -> Leichen-ID
        self.dead_cells = set()        # Zellen, deren Tote schon geplant sind
        self.pet_specs = {}            # Haustiere der Hex-Welt: Tier-ID -> Bauplan
        self.pets_at = {}              # Knoten -> Tier-IDs (Plan)
        self.node_objs = {}            # Knoten -> blockierende Objekte fremder Raeume (Darstellung)
        self.cell_rooms = {}           # Zelle -> Raum-Knoten fremder Gebaeude (Kachel -> Knoten)
        self.guard_all = {}            # Schloss-ID -> alle Knoten hinter dem Schloss (Gebaeude)
        self.foreign_locks = set()     # Schloss-IDs fremder Gebaeude
        self.windows = {}              # Fenster der Hex-Welt (#95): ID -> dict(rect, frame, inner, outer ...)
        self.coarse_bld = {}           # (Zelle, ID) -> Gebaeude-Eintrag der Grobknoten (Nachbarhaus 1/2, Laeden)

    def add_node(self, node):
        self.nodes[node.id] = node
        self.adj.setdefault(node.id, [])

    def add_edge(self, a, b, minutes, lock=None, outside=False, meters=0.0, vertical=None,
                 levels=0):
        """``vertical``: None | "stairs" | "elevator" (Portal zwischen Ebenen, #83); ``levels`` =
        Anzahl ueberbrueckter Stockwerke."""
        for x, y in ((a, b), (b, a)):
            self.edges[(x, y)] = dict(minutes=minutes, lock=lock, outside=outside, m=meters,
                                      vertical=vertical, levels=levels)
            if y not in self.adj[x]:
                self.adj[x].append(y)
                self.adj[x].sort()

    def add_container(self, c):
        self.containers[c.id] = c
        self.nodes[c.node].containers.append(c.id)
        self.nodes[c.node].containers.sort()

    def passage_at(self, x, y, frame=None, level=0, cell=None):
        """Raeume, an deren Tuerkachel (``Node.passage``) die Kachel liegt (sortiert). Der Anker der Figur
        steht beim Durchgehen kurz auf der Tuerkachel, die in keinem Raumrechteck liegt: ohne diese Zuordnung
        wuerde die Kachel als Aussenkachel gelten und die Bewegung abgelehnt (Kellertueren, Haustuer)."""
        cell = cell or self.home_cell
        out = []
        for n in self.nodes.values():
            if n.passage and n.level == level and n.frame == frame and (n.cell is None or n.cell == cell)                     and any(rx <= x < rx + rw and ry <= y < ry + rh for (rx, ry, rw, rh) in n.passage):
                out.append(n.id)
        return sorted(out)

    def add_passage(self, nid, rect):
        n = self.nodes.get(nid)
        if n is not None and n.rects:
            n.passage.append(tuple(rect))

    def node_at_tile(self, x, y, frame=None, level=0, cell=None):
        """Kachel -> Knoten (Darstellung/Klick-Bewegung, #71): der Raum (bzw. Wohnung/Keller, #83), dessen
        Rechteck die Kachel auf ``level`` enthaelt, sonst der naechste Aussenknoten (outside/outdoor)
        nach Luftlinie zwischen Kachel und Knotenposition. ``frame`` = Raster der Kachel (None =
        Welt, sonst Frame-ID, #76): Raeume gelten nur im Raster ihres Frames, Aussenknoten
        werden im Raster der Kachel gesucht (hat der Frame keinen, zaehlt das naechste Portal).
        Auf Ebenen != 0 ohne passenden Raum: None (kein Aussenknoten). ``cell`` (Hex-Welt #88): Zelle,
        deren Raster die Kachel meint (None = Zelle des Starthauses bzw. Einzel-Ausschnitt)."""
        cell = cell or self.home_cell
        home = cell == self.home_cell
        grids = self.cell_grids.get(cell) if self.cell_grids else self.grids
        if home and frame == self.home_frame:
            for nid in self.home_rooms:
                n = self.nodes[nid]
                if n.level != level:
                    continue
                for (rx, ry, rw, rh) in n.rects:
                    if rx <= x < rx + rw and ry <= y < ry + rh:
                        return nid
            for n in self.nodes.values():            # Keller, fremde Wohnungen (#83)
                if n.rects and n.level == level and n.frame == frame and n.id not in self.home_rooms \
                        and n.bld is None and (n.cell is None or n.cell == cell):
                    for (rx, ry, rw, rh) in n.rects:
                        if rx <= x < rx + rw and ry <= y < ry + rh:
                            return n.id
        for nid in self.cell_rooms.get(cell, ()):    # Raeume fremder Gebaeude (#92)
            n = self.nodes[nid]
            if n.level != level or n.frame != frame:
                continue
            for (rx, ry, rw, rh) in n.rects:
                if rx <= x < rx + rw and ry <= y < ry + rh:
                    return nid
        door = self.passage_at(x, y, frame, level, cell)
        if door:
            return door[0]
        if level != 0:
            return None
        wnear = [n for n in self.nodes.values() if n.water_source and n.cell == cell
                 and n.frame == frame and math.hypot(n.pos[0] - x, n.pos[1] - y) <= WATER_CLICK_TILES]
        if wnear:                       # Wasserstelle direkt angeklickt (#85)
            return min(wnear, key=lambda n: (math.hypot(n.pos[0] - x, n.pos[1] - y), n.id)).id
        outs = [n for n in self.nodes.values() if n.kind in ("outside", "outdoor") and n.pos
                and n.frame == frame and n.cell == cell and not n.water_source]
        if not outs:
            outs = [n for n in self.nodes.values() if n.kind in ("outside", "outdoor") and n.pos
                    and n.frame is None and n.cell == cell and not n.water_source]
            if frame is not None and grids is not None:
                x, y = grids.world_anchor(frame, (int(x), int(y)))
        if not outs:                    # Zelle ohne Aussenknoten: naechste Zelle mit welchen
            outs = [n for n in self.nodes.values() if n.kind in ("outside", "outdoor") and n.pos]
            return min(outs, key=lambda n: (n.cell != cell, n.id)).id
        best = min(outs, key=lambda n: (math.hypot(n.pos[0] - x, n.pos[1] - y), n.id))
        if home and frame is None and self.home_frame is not None and grids is not None                 and "outside" in self.nodes:
            # Welt-Kacheln direkt vor dem Tor des gedrehten Grundstuecks gehoeren zu "Vor dem Haus"
            gate = min((math.hypot(p["world"][0] - x, p["world"][1] - y)
                        for p in grids.portals[self.home_frame]), default=1e9)
            if gate <= 12 and gate < math.hypot(best.pos[0] - x, best.pos[1] - y):
                return "outside"
        return best.id

    def sync_cells(self):
        """Hex-Welt (#88): fuer jede angelegte Zelle ohne Knoten einen Gelaendeknoten ``cell_<id>``
        anlegen (damit jede Kachel einen Ort hat) und ihn mit den Nachbarzellen sowie den
        Aussenknoten derselben Zelle verbinden (Luftlinie x 1,35). Idempotent, monoton. Rueckgabe:
        neue Knoten-IDs. Wird nach dem Vorausladen und vor jedem Zug aufgerufen."""
        cw = self.cells
        if cw is None:
            return []
        new = []
        for c in cw.materialized():
            nid = f"cell_{c}"
            if nid in self.nodes:
                continue
            ex = cw.export(c)
            gr = self.cell_grids.get(c)
            if gr is None:
                gr = self.cell_grids[c] = Grids(ex)
            W = gr.size
            clr = gr.clear[None]
            best = min((((x - W // 2) ** 2 + (y - W // 2) ** 2, y, x) for y in range(0, W - 1, 4)
                        for x in range(0, W - 1, 4) if clr[y * W + x]), default=None)
            pos = (best[2], best[1]) if best else (W // 2, W // 2)
            n = Node(nid, "Gelände", "outdoor", pos=pos)
            n.zone, n.cell = "cell", c
            self.add_node(n)
            org = ex["cell"]["origin_tile"]
            g = (pos[0] + org[0], pos[1] + org[1])
            for o in self.nodes.values():
                if o.id == nid or o.kind not in ("outside", "outdoor") or not o.pos or o.cell is None:
                    continue
                oo = cw.export(o.cell)["cell"]["origin_tile"]
                op = o.pos
                if o.frame is not None and o.cell in self.cell_grids:
                    op = self.cell_grids[o.cell].world_anchor(o.frame, op)
                gg = (op[0] + oo[0], op[1] + oo[1])
                d = math.hypot(g[0] - gg[0], g[1] - gg[1]) * TILE_M
                if o.cell == c or o.id.startswith("cell_"):
                    if o.cell != c and d > 400.0:         # nur echte Nachbarn verbinden
                        continue
                    mm = d * 1.35
                    self.add_edge(nid, o.id, max(0.1, mm / SPEED_M_MIN), outside=True, meters=mm)
            new.append(nid)
            from . import buildings as BL
            BL.add_cell_buildings(self, c, ex, gr)
            from . import pv as PV                          # Solaranlagen der Zelle (#84)
            PV.register(self, c, ex)
        return new

    def container_name(self, cid):
        c = self.containers.get(cid)
        return c.name if c else str(cid)

    def finalize_names(self):
        """Gleichnamige Behaelter im selben Raum eindeutig benennen (links/rechts, hinten ...)."""
        for n in self.nodes.values():
            self.finalize_node_names(n)

    def finalize_node_names(self, n):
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

    def route(self, a, b, locked_ok=True, locks=None, power=True):
        """Kuerzester Weg (Dijkstra, Minuten). Rueckgabe (minuten, meter, pfad) oder None.
        Schloesser zaehlen als begehbar, ausser ``locks`` (dict id->Zustand) sperrt sie und
        ``locked_ok`` ist False. Aufzuege (``vertical == "elevator"``) nur mit ``power`` (#83)."""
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
                if not power and e.get("vertical") == "elevator":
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


def _cell_pool(cells):
    """Angelegte Zellen der Hex-Welt: [(Zell-ID, Export)] (Startzelle zuerst)."""
    st = cells.start_cell()
    ids = [st] + [c for c in cells.materialized() if c != st]
    return [(c, cells.export(c)) for c in ids]


class PlaceMissing(IndexError):
    """Pflichtort (Supermarkt/Apotheke) existiert weder im angelegten Gebiet noch in der
    Uebersicht: \"nicht im Ort\" (#86), keine Umwidmung anderer Gebaeude."""

    def __init__(self, want):
        super().__init__(f"kein Gebaeude fuer {want} (nicht im Ort)")
        self.want = want


def _ensure_cell_places(cells, want_types=("supermarket", "pharmacy"), ring=1):
    """Hex-Welt (#88): Startzelle samt Ring anlegen; fehlende Pflichtorte (Supermarkt, Apotheke)
    aus den Uebersichtsdaten suchen und nach Ort anlegen (alle beruehrten Zellen)."""
    st = cells.start_cell()
    cells.ensure_ring(st, ring)
    for want in want_types:
        if any(b["type"] == want for _c, wd in _cell_pool(cells) for b in wd["buildings"]):
            continue
        for pl in cells.find_places(want, st, limit=3):
            cells.materialize_place(pl["id"])
            if any(b["type"] == want for _c, wd in _cell_pool(cells) for b in wd["buildings"]):
                break


class _Ctx:
    """Raster-Kontext einer Zelle (bzw. des Einzel-Ausschnitts): Export, Begehbarkeit, Raster-
    Verbund, Boden-Codes und Strassenpunkte."""

    def __init__(self, cid, wd, origin):
        self.cid, self.wd, self.origin = cid, wd, origin      # origin: globale Kachel von (0, 0)
        self.W = wd["width"]
        self.clear = nav.clearance(nav.walk_map(wd), self.W, self.W)
        self.grids = Grids(wd, self.clear)
        self.gnd = nav.decode_layer(wd["ground"], self.W, self.W)
        self.gcode = {nm: i for i, nm in enumerate(wd["legend"]["ground"])}
        self.plots = {p["id"]: p for p in wd["plots"]}
        self.streets = _street_tiles(self.gnd, self.gcode, self.clear, self.W, self.W)
        self.frames_by_id = {f["id"]: f for f in wd.get("frames", [])}

    def b_center(self, b):
        """Gebaeudemitte in Kacheln des Welt-Rasters dieser Zelle (Gebaeude in Frames liegen in
        lokalen Kacheln, #81)."""
        cx, cy = b["rect"][0] + b["rect"][2] / 2.0, b["rect"][1] + b["rect"][3] / 2.0
        if b.get("frame") is not None:
            return FR.to_world(self.frames_by_id[b["frame"]], cx, cy)
        return cx, cy

    def g_center(self, b):
        """Gebaeudemitte in globalen Kacheln."""
        x, y = self.b_center(b)
        return x + self.origin[0], y + self.origin[1]


def build(seed, wd=None, cells=None):
    """Weltgraph. ``cells`` (Hex-Welt #88): ``hexworld.cells.CellWorld`` - Starthaus aus der
    Startzelle, Nachbarhaeuser/Supermarkt/Apotheke aus allen angelegten Zellen; ohne ``cells``
    (Standard) der bisherige Einzel-Ausschnitt."""
    if cells is not None:
        _ensure_cell_places(cells)
        wd = cells.export(cells.start_cell())
    wd = wd or generate(seed)
    W = H = wd["width"]
    w = World(seed)
    home_cell = wd["cell"]["id"] if cells is not None else None
    w.home_cell = home_cell
    w.cells = cells
    rng = random.Random(f"{seed}|housesim|world")
    B = {b["id"]: b for b in wd["buildings"]}
    sb = B[wd["start_building"]]
    rooms = [r for r in wd["rooms"] if r["building"] == sb["id"]]
    hf = sb.get("frame")                 # gedrehtes Starthaus (#76): lokale Kacheln im Frame
    w.home_frame = hf
    w.player_start_frame = wd.get("player_start_frame")
    # ---- Raeume (Ebene 0 + Obergeschosse; Keller und fremde Wohnungen sind je ein Knoten, #83)
    lv_entries = sorted((e for e in wd.get("levels", []) if e["building"] == sb["id"]),
                        key=lambda e: e["level"])
    shafts = sb.get("shafts", [])
    flats = {f["id"]: f for f in sb.get("flats", [])}
    start_flat = sb.get("start_flat")
    w.shafts = [dict(sh) for sh in shafts]
    w.level_range = tuple(sb.get("level_range", (0, 0)))
    landing = {L: set() for L in range(w.level_range[0], w.level_range[1] + 1)}
    for sh in shafts:
        for lv, rid in sh["rooms"].items():
            landing[int(lv)].add(rid)
    mfh = bool(flats)
    flat_rooms = {}          # Wohnungs-ID -> Raeume (nur Wohnungen, die NICHT dem Spieler gehoeren)
    up_rooms = [dict(r, level=e["level"]) for e in lv_entries if e["level"] > 0 for r in e["rooms"]]
    cel_rooms = [r for e in lv_entries if e["level"] < 0 for r in e["rooms"]]
    nid_of = {}              # Raum-ID -> Knoten-ID
    home_def = []            # Raeume, die eigene Knoten bekommen: (Ebene, Raum)
    for r in sorted(rooms, key=lambda r: r["id"]):
        if mfh and r["id"] not in landing[0]:
            flat_rooms.setdefault("eg", []).append(r)
            nid_of[r["id"]] = "flat_eg"
        else:
            home_def.append((0, r))
            nid_of[r["id"]] = f"r{r['id']}"
    for r in sorted(up_rooms, key=lambda r: r["id"]):
        fl = r.get("flat")
        if mfh and fl is not None and fl != start_flat:
            flat_rooms.setdefault(fl, []).append(r)
            nid_of[r["id"]] = f"flat{fl}"
        else:
            home_def.append((r["level"], r))
            nid_of[r["id"]] = f"r{r['id']}"
    for r in cel_rooms:
        nid_of[r["id"]] = "cellar"
    for (lv, r) in home_def:
        n = Node(f"r{r['id']}", r["name"], "room", pos=_center(r["rects"]),
                 tap=r["type"] in ("kueche", "bad"))
        n.rtype = r["type"]
        n.rects = [tuple(rc) for rc in r["rects"]]
        n.zone = "home"
        n.frame = hf
        n.level = lv
        n.flat = r.get("flat")
        w.add_node(n)
        w.home_rooms.append(n.id)
    w.player_start = tuple(wd["player_start"]) if wd.get("player_start") else None
    w.player_start_level = wd.get("player_start_level", 0) or 0
    home_ids = {r["id"] for (_lv, r) in home_def}
    lv_objs = [o for e in lv_entries for o in e["objects"]]
    for o in list(wd["objects"]) + lv_objs:
        if o["building"] == sb["id"] and (o["room"] in home_ids or nid_of.get(o["room"]) == "cellar"):
            w.home_objs.append(dict(type=o["type"], x=o["x"], y=o["y"], w=o["w"], h=o["h"],
                                    blocks=bool(o.get("blocks")),
                                    node=nid_of.get(o["room"], f"r{o['room']}"),
                                    level=o.get("level", 0), shaft=o.get("shaft")))
    out = Node("outside", "Vor dem Haus", "outside", pos=_outside_point(sb))
    out.zone = "home"
    out.frame = hf
    w.add_node(out)
    # Keller (#83): ein Knoten fuer alle Kellerraeume (Schloss "cellar" an der Kellertuer/Treppe)
    has_cellar_level = bool(cel_rooms)
    if has_cellar_level:
        crects = [tuple(rc) for r in cel_rooms for rc in r["rects"]]
        cel = Node("cellar", "Keller", "room", pos=_center(crects))
        cel.zone, cel.frame, cel.level, cel.rects = "home", hf, -1, crects
        w.add_node(cel)
    # fremde Wohnungen (Mehrfamilienhaus): je ein grober Knoten wie ein Nachbarhaus
    flat_lock = {}
    for key, rms in sorted(flat_rooms.items(), key=lambda kv: str(kv[0])):
        nm = "Wohnung EG" if key == "eg" else flats[key]["name"]
        nid = "flat_eg" if key == "eg" else f"flat{key}"
        rcs = [tuple(rc) for r in rms for rc in r["rects"]]
        fn = Node(nid, nm, "coarse", pos=_center(rcs))
        fn.zone, fn.frame, fn.rects = nid, hf, rcs
        fn.level = 0 if key == "eg" else flats[key]["level"]
        fn.flat = None if key == "eg" else key
        fn.looted_base, fn.looted_per_day = 0.10, 0.05
        w.add_node(fn)
        lid = f"flat_{key}"
        LOCKS[lid] = dict(name=f"Wohnungstuer {nm}", difficulty=2.0, bare=True, min_bare=15,
                          min_tool=6, noise_bare=7.0, noise_tool=3.0, injury_bare=0.25, home=False)
        w.guard[lid] = nid
        flat_lock[nid] = lid
    # ---- Tueren
    def door_edges(doors, rms, lvl):
        for (x, y, dw, dh, kind) in doors:
            if dw <= dh:
                pa, pb = (x - 1, y + dh // 2), (x + dw, y + dh // 2)
            else:
                pa, pb = (x + dw // 2, y - 1), (x + dw // 2, y + dh)
            ra, rb = _room_at(rms, *pa), _room_at(rms, *pb)
            dc = (x + dw / 2.0, y + dh / 2.0)
            na = nid_of.get(ra) if ra is not None else None
            nb = nid_of.get(rb) if rb is not None else None
            if na and nb:
                if na == nb or "cellar" in (na, nb):
                    if na == nb:
                        w.add_passage(na, (x, y, dw, dh))      # Tuer zwischen Raeumen desselben Knotens (Keller)
                    continue
                coarse = [n for n in (na, nb) if n in flat_lock]
                if coarse:
                    other = nb if coarse[0] == na else na
                    if (other, coarse[0]) not in w.edges:
                        w.add_edge(other, coarse[0], DOOR_MIN + 0.3, lock=flat_lock[coarse[0]])
                    w.door_rects.setdefault(tuple(sorted((other, coarse[0]))), [x, y, dw, dh])
                    continue
                m = (_dist_m(w.nodes[na].pos, dc) + _dist_m(dc, w.nodes[nb].pos)) / SPEED_M_MIN
                w.add_edge(na, nb, max(0.1, m) + DOOR_MIN)
                w.door_rects[tuple(sorted((na, nb)))] = [x, y, dw, dh]
                w.add_passage(na, (x, y, dw, dh))
                w.add_passage(nb, (x, y, dw, dh))
            elif lvl == 0:
                room = na or nb
                if room and room in w.nodes and w.nodes[room].kind == "room":
                    m = (_dist_m(w.nodes[room].pos, dc) + _dist_m(dc, out.pos)) / SPEED_M_MIN
                    w.add_passage(room, (x, y, dw, dh))
                    w.add_edge(room, "outside", max(0.1, m) + DOOR_MIN)
                    w.door_rects.setdefault(tuple(sorted((room, "outside"))), [x, y, dw, dh])
    door_edges(sb["doors"], rooms, 0)
    for e in lv_entries:
        if e["level"] != 0:
            door_edges(e["doors"], e["rooms"], e["level"])
    # ---- Treppen und Aufzuege (vertikale Portale, #83)
    def shaft_node(lv, rid):
        return "cellar" if lv < 0 else nid_of.get(rid)
    for sh in shafts:
        lvs = sorted(int(k) for k in sh["rooms"])
        if sh["kind"] == "elevator":
            # Aufzug: je Ebene ein Kabinen-Knoten (nicht in den abgeschlossenen Keller); Treppe und Aufzug
            # teilen sich dieselben Flur-Knoten, daher eigene Knoten fuer die Fahrt
            cab = {}
            for lv in (k for k in lvs if k >= 0):
                land = shaft_node(lv, sh["rooms"][str(lv)])
                if not land or land not in w.nodes:
                    continue
                cn = Node(f"lift_{sh['id']}_{lv}", "Aufzug", "room", pos=w.nodes[land].pos)
                cn.zone, cn.frame, cn.level = "home", hf, lv
                w.add_node(cn)
                w.add_edge(land, cn.id, LIFT_DOOR_MIN, vertical="liftdoor")
                cab[lv] = cn.id
            ks = sorted(cab)
            for i, l1 in enumerate(ks):
                for l2 in ks[i + 1:]:
                    w.add_edge(cab[l1], cab[l2], ELEVATOR_WAIT_MIN + ELEVATOR_MIN_PER_LEVEL * (l2 - l1),
                               vertical="elevator", levels=l2 - l1)
            continue
        for i, l1 in enumerate(lvs[:-1]):
            l2 = lvs[i + 1]                          # Treppe nur zwischen benachbarten Ebenen
            n1, n2 = shaft_node(l1, sh["rooms"][str(l1)]), shaft_node(l2, sh["rooms"][str(l2)])
            if not n1 or not n2 or n1 == n2 or n1 not in w.nodes or n2 not in w.nodes:
                continue
            w.add_edge(n1, n2, STAIRS_MIN * (l2 - l1), vertical="stairs", levels=l2 - l1,
                       lock="cellar" if "cellar" in (n1, n2) else None)
    # ---- Behaelter des Starthauses (Inhalt entsteht erst beim Oeffnen)
    for o in list(wd["objects"]) + lv_objs:
        if o["building"] == sb["id"] and o["loot_tag"] and o["room"] in nid_of:
            nid = nid_of[o["room"]]
            if nid == "cellar":
                continue                             # Kellerbehaelter: cel<n> (unten)
            w.add_container(Container(f"o{o['id']}", nid, o["type"], o["loot_tag"], o["type"],
                                      xy=(o["x"], o["y"])))
    flur_ids = [i for i in w.home_rooms if w.nodes[i].rtype == "flur" and w.nodes[i].level == 0]
    st0 = next((sh for sh in shafts if sh["kind"] == "stairs"), None)
    flur = (nid_of.get(st0["rooms"]["0"]) if st0 else None) or (flur_ids or w.home_rooms)[0]
    # ---- Keller: Behaelter aus den Kellerraeumen (sonst synthetisch, abgeschlossen)
    if not has_cellar_level:
        cel = Node("cellar", "Keller", "room", pos=w.nodes[flur].pos)
        cel.zone = "home"
        cel.frame = hf
        cel.level = -1
        w.add_node(cel)
        w.add_edge(flur, "cellar", STAIRS_MIN, lock="cellar", vertical="stairs", levels=1)
    base = [("cellar_shelf", "Kellerregal"), ("cellar_shelf", "Vorratsregal"),
            ("cellar_crate", "Kiste"), ("tool_box", "Werkzeugkasten")]
    pool = sorted((o for o in lv_objs if o["building"] == sb["id"] and o["level"] < 0
                   and o["loot_tag"]), key=lambda o: o["id"])
    for ci, (otype, label) in enumerate(base):       # die vier Kellerbehaelter stehen an echten Objekten
        o = next((q for q in pool if q["type"] == otype), None)
        if o is not None:
            pool.remove(o)
        w.add_container(Container(f"cel{ci}", "cellar", otype, otype, label,
                                  xy=(o["x"], o["y"]) if o else None, name=label))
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

    # Raster-Kontexte: Einzel-Ausschnitt = ein Kontext (Zelle None); Hex-Welt = je angelegte Zelle
    ctxs = {}

    def ctx_of(cid):
        if cid not in ctxs:
            if cells is None:
                ctxs[cid] = _Ctx(None, wd, (0, 0))
            else:
                ex = cells.export(cid)
                ctxs[cid] = _Ctx(cid, ex, tuple(ex["cell"]["origin_tile"]))
        return ctxs[cid]

    C0x = ctx_of(home_cell)
    pool = [(home_cell, wd)] if cells is None else _cell_pool(cells)

    def dist(cb):
        cid, b = cb
        bx, by = ctx_of(cid).g_center(b)
        return math.hypot(bx - (sc[0] + C0x.origin[0]), by - (sc[1] + C0x.origin[1]))

    allb = [(cid, b) for cid, e in pool for b in e["buildings"]]
    neigh = sorted([cb for cb in allb if cb[1]["type"] == "house"
                    and not (cb[0] == home_cell and cb[1]["id"] == sb["id"])],
                   key=lambda cb: (dist(cb), cb[0] or "", cb[1]["id"]))[:2]
    def pick(want):
        """Naechstes Gebaeude des Typs - echt (#86), keine Umwidmung anderer Gebaeude. Fehlt es im
        angelegten Gebiet, wurde es vorher ueber die Uebersicht gesucht (``_ensure_cell_places``);
        gibt es auch dort keines, ist es \"nicht im Ort\"."""
        pool_ = sorted([cb for cb in allb if cb[1]["type"] == want and cb[1] is not sb],
                       key=lambda cb: (dist(cb), cb[0] or "", cb[1]["id"]))
        if pool_:
            return pool_[0]
        raise PlaceMissing(want)

    super_b = pick("supermarket")
    pharm_b = pick("pharmacy")
    clear = C0x.clear
    grids = w.grids = C0x.grids
    w.cell_grids = {home_cell: grids}
    gnd, gcode, plots, streets = C0x.gnd, C0x.gcode, C0x.plots, C0x.streets

    def anchor(pt, frame=None, cid=None):
        gr = ctx_of(cid).grids
        fw, fh = gr.dims[frame]
        return _anchor_near(gr.clear[frame], fw, fh, int(pt[0]), int(pt[1]))

    pts = {"outside": anchor(w.nodes["outside"].pos, hf, home_cell)}
    ptf = {"outside": hf}                # Raster (Frame-ID | None) je Ankerpunkt
    ptc = {"outside": home_cell}         # Zelle je Ankerpunkt (None = Einzel-Ausschnitt)

    def gpos(nid):
        """Globale Kachel eines Ankerpunkts (nur Hex-Welt)."""
        z = ctx_of(ptc[nid])
        p = pts[nid]
        if ptf[nid] is not None:
            p = z.grids.world_anchor(ptf[nid], p)
        return p[0] + z.origin[0], p[1] + z.origin[1]

    def plen(a, b):
        """Weglaenge in Metern zwischen zwei Ankerpunkten (A* je Raster, Spruenge ueber Portale;
        zwischen Zellen: Luftlinie der globalen Kacheln x 1,35)."""
        if pts[a] is None or pts[b] is None:
            return None
        if ptc[a] != ptc[b]:
            (ax, ay), (bx, by) = gpos(a), gpos(b)
            return math.hypot(ax - bx, ay - by) * TILE_M * 1.35
        t = ctx_of(ptc[a]).grids.length(ptf[a], pts[a], ptf[b], pts[b])
        return None if t is None else t * TILE_M

    def add_outdoor(nid, name, pt, zone, frame=None, cid=None):
        n = Node(nid, name, "outdoor", pos=pt)
        n.zone = zone
        n.frame = frame
        n.cell = cid
        w.add_node(n)
        pts[nid] = anchor(pt, frame, cid)
        ptf[nid] = frame
        ptc[nid] = cid
        return n

    def link(a, b, minutes_min=0.1):
        mm = plen(a, b)
        if mm is None:      # Fallback Luftlinie
            mm = _dist_m(w.nodes[a].pos, w.nodes[b].pos) * 1.35
        w.add_edge(a, b, max(minutes_min, mm / SPEED_M_MIN), outside=True, meters=mm)

    def plot_nodes(zone, b, label, kinds, cid=None):
        """Eingang + optional Einfahrt/Garten/Parkplatz + Strassenpunkt eines Grundstuecks
        (``cid``: Zelle des Gebaeudes in der Hex-Welt)."""
        Z = ctx_of(cid)
        grids, clear, gnd, gcode, plots, streets = (Z.grids, Z.clear, Z.gnd, Z.gcode, Z.plots,
                                                    Z.streets)
        pl = plots.get(b["plot"])
        front = "outside" if zone == "home" else f"{zone}_front"
        zf = hf if zone == "home" else None          # Raster der Grundstuecks-Knoten
        if zone != "home":
            ep = _outside_point(b)
            if b.get("frame") is not None:      # Gebaeude in eigenem Frame: Eingang = Welt-Anker
                ep = grids.world_anchor(b["frame"], ep)
            add_outdoor(front, f"Eingang {label}", ep, zone, None, cid)
        z_gnd, z_clear, z_w = gnd, clear, Z.W
        if zf is not None:                           # gedrehtes Grundstueck: lokales Raster
            fr = grids.frames[zf]
            pl = {"x": 0, "y": 0, "w": fr["width"], "h": fr["height"]}
            z_gnd, z_clear, z_w = nav.decode_layer(fr["ground"], fr["width"], fr["height"]), \
                grids.clear[zf], fr["width"]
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
                add_outdoor(nid, nm, pt, zone, zf, cid)
                made.append(nid)
        sid = f"street_{zone}"
        st = _nearest_street(streets, grids.world_anchor(ptf[front], pts[front])
                             if pts[front] else pts[front])
        sn = Node(sid, "Strasse vor dem Haus" if zone == "home" else f"Strasse vor {STREET_OF.get(zone, label)}",
                  "outdoor", pos=st)
        sn.zone = zone
        sn.cell = cid
        w.add_node(sn)
        pts[sid] = st
        ptf[sid] = None
        ptc[sid] = cid
        for nid in made:
            link(front, nid)
        link(front, sid)
        return front

    plot_nodes("home", sb, "Haus", ("drive", "garden"), home_cell)
    p_house = 0.8 if cells is not None else 0.5    # Hex-Welt: dieselbe Regel wie buildings.P_LOCKED
    specs = [("n1", "Nachbarhaus 1", neigh[0], "n1_door", rng.random() < p_house, "house"),
             ("n2", "Nachbarhaus 2", neigh[1], "n2_door", rng.random() < p_house, "house"),
             ("super", "Supermarkt", super_b, "super_door", rng.random() < 0.8, "shop"),
             ("pharm", "Apotheke", pharm_b, "pharm_door", True, "shop")]
    coarse = []
    for (nid, name, (bcid, b), lock, locked, kind) in specs:
        front = plot_nodes(nid, b, name, ("garden",) if kind == "house" else ("lot",), bcid)
        if cells is not None:
            # Hex-Welt (#105): kein Grobknoten - das echte Gebaeude (#92) traegt die Rolle; sein
            # Eingangsraum heisst ``nid`` (super/pharm/n1/n2), Schloss ``lock``, Eingang ``front``
            w.special[(bcid, b["id"])] = dict(alias=nid, lock=lock, front=front, name=name)
            coarse.append((nid, lock, locked))
            continue
        n = Node(nid, name, "coarse", pos=w.nodes[front].pos)
        n.zone = nid
        n.cell = bcid
        if kind == "house":
            n.looted_base, n.looted_per_day = 0.10, 0.05
        else:
            n.looted_base, n.looted_per_day = (0.30, 0.12) if nid == "super" else (0.25, 0.10)
            n.public = True
            n.cart_ok = True
        w.add_node(n)
        pre = "" if bcid == home_cell else f"{bcid}:"       # IDs je Zelle eindeutig
        cids = []
        for o in ctx_of(bcid).wd["objects"]:
            if o["building"] == b["id"] and o["loot_tag"]:
                cid_ = f"{pre}o{o['id']}"
                w.add_container(Container(cid_, nid, o["type"], o["loot_tag"],
                                          o["type"], xy=(o["x"], o["y"])))
                if cells is not None:                # Klickziel im Client (#95): Rechteck im Frame
                    w.cont_geo[cid_] = dict(rect=[o["x"], o["y"], o["w"], o["h"]],
                                            frame=o.get("frame", b.get("frame")), level=0)
                    cids.append(cid_)
        w.add_edge(front, nid, DOOR_MIN + 0.2, lock=lock, outside=True)
        if cells is not None:
            _coarse_building(w, ctx_of(bcid), bcid, b, nid, name, kind, front, lock, cids)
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
    if cells is not None:                 # Wasserquellen (#85): naechste Quellen als Aussenknoten
        og = gpos("outside")
        cand, infra = [], {}
        for cid, ex in pool:
            org = ex["cell"]["origin_tile"]
            for s in ex.get("water_sources", []):
                if s["type"] in WATER_INFRA:
                    infra[s["type"]] = infra.get(s["type"], 0) + 1
                    continue
                d = math.hypot(s["x"] + org[0] - og[0], s["y"] + org[1] - og[1]) * TILE_M
                cand.append((d, s["id"], cid, s))
        cand.sort(key=lambda c: (c[0], c[1], c[2] or ""))
        per, nth, chosen = {}, {}, []
        for d, sid, cid, s in cand:
            if per.get(s["type"], 0) < WATER_PER_TYPE and len(chosen) < WATER_MAX:
                per[s["type"]] = per.get(s["type"], 0) + 1
                chosen.append((sid, cid, s))
        for sid, cid, s in chosen:
            ty = s["type"]
            key = f"{sid}_{(cid or '')[-5:]}"
            nid = f"water_{key}"
            nth[ty] = nth.get(ty, 0) + 1
            label = WATER_NAMES.get(ty, "Wasserstelle") + (f" ({nth[ty]})" if per[ty] > 1 else "")
            nd = add_outdoor(nid, label, (s["x"], s["y"]), "water", None, cid)
            nd.water_source = True
            link("outside", nid)
            w.water_sources[key] = dict(id=key, type=ty, props=dict(s.get("props", {})), node=nid,
                                        cell=cid, tile=[s["x"], s["y"]], osm=sid)
        w.water_infra = infra
    locks_init = {"cellar": "locked"}
    for lid in flat_lock.values():           # fremde Wohnungen (#83): Wohnungstueren verschlossen
        locks_init[lid] = "locked"
    if "garage" in w.nodes:
        locks_init["garage"] = "locked"
    for (nid, lid, locked) in coarse:
        if locked:
            locks_init[lid] = "locked"
    w.locks_init = locks_init
    if cells is not None:                 # Hex-Welt: jeder Knoten gehoert zu einer Zelle
        for n in w.nodes.values():
            if n.cell is None:
                n.cell = home_cell
        w.cell_grids = {c: ctx_of(c).grids for c in ctxs}
    w.finalize_names()
    if cells is not None:                 # Fenster des Starthauses (#95)
        from . import windows as WIN
        WIN.register(w, home_cell, sb["id"], wd, sb,
                     lambda x, y: nid_of.get(_room_at(rooms, x, y)), "outside")
    w.placed = {(home_cell, sb["id"])} | (set() if cells is not None else
                                          {(bcid, b["id"]) for (_n, _nm, (bcid, b), *_r) in specs})
    w.sync_cells()
    if w.player_start and w.player_start_level:      # Wohnung im Obergeschoss: dort starten
        w.start_node = w.node_at_tile(*w.player_start, frame=hf, level=w.player_start_level)
    r_super = w.route("outside", "super")
    w.meta = {"size": W, "start_building": sb["id"], "template": sb["template"],
              "garage": "garage" in w.nodes, "key_container": w.key_container,
              "n_home_containers": sum(1 for c in w.containers.values()
                                       if c.node in w.home_rooms),
              "super_min": round(r_super[0], 1) if r_super else None,
              "super_m": round(r_super[1]) if r_super else None,
              "locked": sorted(k for k, v in locks_init.items() if v == "locked")}
    return w


def _coarse_building(w, ctx, cid, b, nid, name, kind, front, lock, cids):
    """Grobknoten (Nachbarhaus 1/2, Supermarkt, Apotheke) wie ein fremdes Gebaeude fuer Klicks (#95):
    Haustuer als Portal (``bdoors``), Behaelter mit Geometrie, Fenster. Reine Weltdaten."""
    from . import windows as WIN
    wd = ctx.wd
    frames = {f["id"]: f for f in wd.get("frames", [])}
    key = (cid, b["id"])
    fd = b["front_door"]
    k = tuple(sorted((front, nid)))
    w.bdoors[k] = dict(rect=[fd[0], fd[1], fd[2], fd[3]], node=front, level=0, bld=key,
                       frame=b.get("frame"), coarse=True)
    br = b["rect"]
    cx, cy = br[0] + br[2] / 2.0, br[1] + br[3] / 2.0
    fr = b.get("frame")
    if fr is not None:
        cx, cy = FR.to_world(frames[fr], cx, cy)
    org = ctx.origin
    rms = [r for r in wd["rooms"] if r["building"] == b["id"]]
    w.coarse_bld[key] = dict(cell=cid, id=b["id"], type=kind, zone=nid, label=name, entrance=front,
                             entry=nid, lock=lock, nodes=[nid], containers=list(cids), doors=[k],
                             rooms={}, center=(cx + org[0], cy + org[1]),
                             radius=math.hypot(br[2], br[3]) / 2.0, coarse=True)
    WIN.register(w, cid, b["id"], wd, b, lambda x, y: nid if _room_at(rms, x, y) is not None else None,
                 front, key)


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
    for name in ("sidewalk", "asphalt", None):
        code = gcode.get(name) if name else None
        out = []
        for y in range(0, H - 1, 2):
            row = y * W
            for x in range(0, W - 1, 2):
                if clear[row + x] and (code is None or gnd[row + x] == code):
                    out.append((x, y))
        if out:
            return out
    return [(W // 2, H // 2)]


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
