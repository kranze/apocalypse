"""Strassengraph aus OSM-Wegen fuer Reisen (#87, Grundlage fuer #89).

Format (auch in der DB: Tabellen ``graph_nodes`` / ``graph_edges``):
- Knoten: ``nid`` (int), ``lat``, ``lon``, ``cell`` (H3 Stufe 10). Knoten = Wegenden und Punkte, an
  denen mindestens zwei Wege (oder derselbe Weg zweimal) einen Eckpunkt teilen. Identitaet ueber
  die auf 7 Nachkommastellen gerundete Koordinate.
- Kanten: ``eid``, ``a``/``b`` (Knoten), ``length_m``, ``hw`` (highway-Klasse), ``car``/``foot``
  (0/1, nach Klasse und access-Tags), ``oneway`` (1 = nur a->b, gilt nur fuer Fahrzeuge),
  ``rid`` (Quellweg), ``geom`` (Polylinie inkl. Enden als [(lat, lon), ...]).
Zugang: ``access=no|private`` sperrt beide Modi, ausser ``foot``/``vehicle``/``motor_vehicle=yes``."""
from __future__ import annotations

import heapq
from collections import defaultdict

from . import h3util

CAR_CLASSES = {"motorway", "trunk", "primary", "secondary", "tertiary", "unclassified",
               "residential", "service", "living_street", "road", "track", "motorway_link",
               "trunk_link", "primary_link", "secondary_link", "tertiary_link"}
NO_FOOT = {"motorway", "motorway_link", "trunk", "trunk_link"}
NOT_TRAVEL = {"proposed", "construction", "raceway", "bus_guideway", "escape", "corridor",
              "elevator", "services", "rest_area"}
SPEED_KMH = {"car": 40.0, "foot": 4.5}


def _key(p):
    return (round(p[0], 7), round(p[1], 7))


def access_flags(hw, tags):
    """(car, foot) als 0/1."""
    car = hw in CAR_CLASSES
    foot = hw not in NO_FOOT
    if tags.get("foot") == "no":
        foot = False
    if tags.get("motor_vehicle") == "no" or tags.get("vehicle") == "no":
        car = False
    if tags.get("access") in ("no", "private"):
        car = car and (tags.get("motor_vehicle") == "yes" or tags.get("vehicle") == "yes")
        foot = foot and tags.get("foot") in ("yes", "designated", "permissive")
    return int(bool(car)), int(bool(foot))


def oneway_dir(hw, tags):
    """+1 vorwaerts, -1 rueckwaerts, 0 beidseitig (nur Fahrzeuge)."""
    v = tags.get("oneway")
    if v in ("yes", "1", "true"):
        return 1
    if v == "-1":
        return -1
    if v is None and (tags.get("junction") == "roundabout" or hw in ("motorway", "motorway_link")):
        return 1
    return 0


def build_graph(ways):
    """``ways``: Iterable von (rid, hw, tags, pts[(lat, lon)]). Rueckgabe (nodes, edges):
    nodes = {nid: (lat, lon)}, edges = Liste von Dicts (siehe Modul-Doku)."""
    ways = [w for w in ways if w[1] not in NOT_TRAVEL and len(w[3]) >= 2]
    count = defaultdict(int)
    for _rid, _hw, _t, pts in ways:
        seen_here = defaultdict(int)
        for p in pts:
            seen_here[_key(p)] += 1
        for k, n in seen_here.items():
            count[k] += 2 if n > 1 else 1
    nid_of = {}
    nodes = {}

    def node(p):
        k = _key(p)
        if k not in nid_of:
            nid_of[k] = len(nid_of) + 1
            nodes[nid_of[k]] = k
        return nid_of[k]

    edges = []
    for rid, hw, tags, pts in ways:
        car, foot = access_flags(hw, tags)
        if not car and not foot:
            continue
        ow = oneway_dir(hw, tags) if car else 0
        seg = [pts[0]]
        for i in range(1, len(pts)):
            seg.append(pts[i])
            if i == len(pts) - 1 or count[_key(pts[i])] > 1:
                a, b = node(seg[0]), node(seg[-1])
                geom = [_key(p) for p in seg]
                if ow == -1:
                    a, b, geom = b, a, geom[::-1]
                length = sum(h3util.distance_m(p[0], p[1], q[0], q[1])
                             for p, q in zip(geom, geom[1:]))
                if a != b or len(geom) > 2:
                    edges.append({"a": a, "b": b, "length_m": round(length, 2), "hw": hw,
                                  "car": car, "foot": foot, "oneway": 1 if ow else 0,
                                  "rid": rid, "geom": geom})
                seg = [pts[i]]
    for i, e in enumerate(edges, 1):
        e["eid"] = i
    used = {e["a"] for e in edges} | {e["b"] for e in edges}
    return {n: p for n, p in nodes.items() if n in used}, edges


class RoadGraph:
    """Geladener Graph mit Nachbarschaft, Komponenten und kuerzestem Weg."""

    def __init__(self, nodes, edges):
        self.nodes = nodes          # nid -> (lat, lon)
        self.edges = edges          # Liste von Dicts
        self._adj = {}

    def adjacency(self, mode="foot"):
        """nid -> [(nachbar, laenge_m, eid)]; mode 'foot' oder 'car' (beachtet oneway)."""
        if mode in self._adj:
            return self._adj[mode]
        adj = defaultdict(list)
        for e in self.edges:
            if not e[mode]:
                continue
            adj[e["a"]].append((e["b"], e["length_m"], e["eid"]))
            if not (mode == "car" and e["oneway"]):
                adj[e["b"]].append((e["a"], e["length_m"], e["eid"]))
        self._adj[mode] = adj
        return adj

    def components(self, mode="foot"):
        """Zusammenhangskomponenten (schwach, Kanten ungerichtet), groesste zuerst."""
        parent = {}

        def find(x):
            while parent.setdefault(x, x) != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for e in self.edges:
            if e[mode]:
                parent[find(e["a"])] = find(e["b"])
        groups = defaultdict(set)
        for n in list(parent):
            groups[find(n)].add(n)
        return sorted(groups.values(), key=len, reverse=True)

    def nearest_node(self, lat, lon, nodes=None):
        best = None
        for n in (nodes if nodes is not None else self.nodes):
            la, lo = self.nodes[n]
            d = h3util.distance_m(lat, lon, la, lo)
            if best is None or d < best[0]:
                best = (d, n)
        return best[1] if best else None

    def shortest_path(self, a, b, mode="foot"):
        """(laenge_m, [nid...]) oder None."""
        adj = self.adjacency(mode)
        dist = {a: 0.0}
        prev = {}
        pq = [(0.0, a)]
        while pq:
            d, n = heapq.heappop(pq)
            if n == b:
                path = [b]
                while path[-1] != a:
                    path.append(prev[path[-1]])
                return d, path[::-1]
            if d > dist.get(n, 1e18):
                continue
            for m, w, _eid in adj.get(n, ()):
                nd = d + w
                if nd < dist.get(m, 1e18):
                    dist[m] = nd
                    prev[m] = n
                    heapq.heappush(pq, (nd, m))
        return None

    def travel_minutes(self, length_m, mode="foot"):
        return length_m / (SPEED_KMH[mode] * 1000 / 60)
