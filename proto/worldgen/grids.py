"""Raster-Verbund fuer die Sim (#76): Welt + gedrehte Frames mit Wegfindung ueber Portale.

Nutzt nur die exportierten Anker (``portals``); die Transformation Lokal <-> Welt wird nur fuer
die kurze Strecke Frame-Anker -> Welt-Anker (Hop-Laenge) gebraucht.
"""
from __future__ import annotations

import base64
import heapq
import math

from . import nav
from .frames import frame_clear, frame_objects, to_world


class Grids:
    def __init__(self, wd, world_clear=None):
        self.size = wd["width"]
        if world_clear is None:
            world_clear = nav.clearance(nav.walk_map(wd), self.size, self.size)
        self.clear = {None: world_clear}
        self.dims = {None: (self.size, self.size)}
        self.frames = {f["id"]: f for f in wd.get("frames", [])}
        self.portals = {}
        for fid, f in self.frames.items():
            fr = {"width": f["width"], "height": f["height"],
                  "struct": base64.b64decode(f["struct"])}
            self.clear[fid] = frame_clear(fr, frame_objects(wd["objects"], fid))
            self.dims[fid] = (f["width"], f["height"])
            self.portals[fid] = f["portals"]
        # Stockwerke (#83): je (Frame, Ebene) die Ebenen der Gebaeude; Koordinaten bleiben die des
        # Hosts (Frame bzw. Welt), die Karte ist nur so gross wie das Gebaeude-Rechteck.
        names = wd["legend"]["struct"]
        self.levels = {}              # (frame, level) -> [Eintrag]
        self.buildings = {b["id"]: b for b in wd["buildings"]}
        for e in wd.get("levels", []):
            bx, by, bw, bh = e["rect"]
            objs = [dict(o, x=o["x"] - bx, y=o["y"] - by) for o in e["objects"]]
            clear = nav.clearance(nav.walk_from(base64.b64decode(e["struct"]), names, objs, bw, bh),
                                  bw, bh)
            self.levels.setdefault((e["frame"], e["level"]), []).append(
                {"building": e["building"], "rect": e["rect"], "clear": clear})

    def level_entry(self, frame, level, a):
        """Ebenen-Karte (Eintrag mit ``clear``/``rect``), die den Anker ``a`` enthaelt, sonst None."""
        for e in self.levels.get((frame, level), []):
            bx, by, bw, bh = e["rect"]
            if bx <= a[0] < bx + bw and by <= a[1] < by + bh:
                return e
        return None

    def free(self, frame, a, level=0):
        if level != 0:
            e = self.level_entry(frame, level, a)
            if e is None:
                return False
            bx, by, bw, bh = e["rect"]
            x, y = a[0] - bx, a[1] - by
            return 0 <= x < bw - 1 and 0 <= y < bh - 1 and bool(e["clear"][y * bw + x])
        w, h = self.dims[frame]
        return 0 <= a[0] < w - 1 and 0 <= a[1] < h - 1 and bool(self.clear[frame][a[1] * w + a[0]])

    def tiles(self, frame, a, b, level=0):
        """A*-Weglaenge (Kacheln) innerhalb eines Rasters (bzw. einer Ebene) oder None."""
        if level != 0:
            e = self.level_entry(frame, level, a)
            if e is None or self.level_entry(frame, level, b) is not e:
                return None
            bx, by, bw, bh = e["rect"]
            p = nav.find_path(e["clear"], bw, bh, (a[0] - bx, a[1] - by), (b[0] - bx, b[1] - by))
            return self._len(p)
        w, h = self.dims[frame]
        p = nav.find_path(self.clear[frame], w, h, a, b)
        return self._len(p)

    @staticmethod
    def _len(p):
        if not p:
            return None
        steps = 0.0
        for (x0, y0), (x1, y1) in zip(p, p[1:]):
            steps += 1.41421356 if (x0 != x1 and y0 != y1) else 1.0
        return steps

    # ---- vertikale Wege (Treppe/Aufzug, #83)
    STAIR_TILES = 12.0            # Ersatz-Weglaenge (Kacheln) je Stockwerk ueber die Treppe
    ELEV_TILES = (8.0, 2.0)       # (Warten + Einsteigen, je Stockwerk) im Aufzug

    def shaft_anchor(self, frame, sh, level):
        """Begehbarer Anker im Schacht-Rechteck auf ``level`` (oder None)."""
        x, y, w, h = sh["rect"]
        for ay in range(y, y + h - 1):
            for ax in range(x, x + w - 1):
                if self.free(frame, (ax, ay), level):
                    return (ax, ay)
        return None

    def vertical_route(self, bid, a, b, power=True):
        """Weg innerhalb eines Gebaeudes ueber Ebenen. ``a``/``b`` = ``(ebene, (x, y))`` in Host-
        Koordinaten. Treppe immer, Aufzug nur mit ``power``. Rueckgabe ``(kosten, schritte)`` mit
        ``schritte`` = [(ebene, anker, schacht_id | None)] oder None."""
        bld = self.buildings[bid]
        frame = bld.get("frame")
        (la, pa), (lb, pb) = a, b
        nodes = {("start",): (la, pa), ("goal",): (lb, pb)}
        edges = {}
        for sh in bld.get("shafts", []):
            for L in sh["levels"]:
                anc = self.shaft_anchor(frame, sh, L)
                if anc is not None:
                    nodes[(sh["id"], L)] = (L, anc)
        keys = sorted(nodes, key=str)
        for i, k1 in enumerate(keys):
            for k2 in keys[i + 1:]:
                if nodes[k1][0] == nodes[k2][0]:
                    c = self.tiles(frame, nodes[k1][1], nodes[k2][1], nodes[k1][0])
                    if c is not None:
                        edges.setdefault(k1, []).append((k2, c))
                        edges.setdefault(k2, []).append((k1, c))
        for sh in bld.get("shafts", []):
            lv = [L for L in sh["levels"] if (sh["id"], L) in nodes]
            for i, l1 in enumerate(lv):
                for l2 in lv[i + 1:]:
                    if sh["kind"] == "stairs":
                        if l2 != lv[i + 1]:                  # nur benachbarte Ebenen
                            continue
                        c = self.STAIR_TILES * abs(l2 - l1)
                    elif power:
                        c = self.ELEV_TILES[0] + self.ELEV_TILES[1] * abs(l2 - l1)
                    else:
                        continue
                    edges.setdefault((sh["id"], l1), []).append(((sh["id"], l2), c))
                    edges.setdefault((sh["id"], l2), []).append(((sh["id"], l1), c))
        dist, prev, pq = {("start",): 0.0}, {}, [(0.0, ("start",))]
        while pq:
            d, k = heapq.heappop(pq)
            if k == ("goal",):
                break
            if d > dist.get(k, 1e18):
                continue
            for k2, c in edges.get(k, []):
                if d + c < dist.get(k2, 1e18):
                    dist[k2], prev[k2] = d + c, k
                    heapq.heappush(pq, (d + c, k2))
        if ("goal",) not in dist:
            return None
        path, k = [], ("goal",)
        while True:
            lv, anc = nodes[k]
            path.append((lv, anc, k[0] if len(k) == 2 else None))
            if k == ("start",):
                break
            k = prev[k]
        return dist[("goal",)], path[::-1]

    def hop(self, portal):
        fr = self.frames[portal["frame"]]
        lx, ly = to_world(fr, portal["local"][0] + 1, portal["local"][1] + 1)
        return math.hypot(lx - (portal["world"][0] + 1), ly - (portal["world"][1] + 1))

    def length(self, fa, a, fb, b):
        """Weglaenge in Kacheln (A* je Raster, Spruenge ueber Portale) oder None."""
        if fa == fb:
            return self.tiles(fa, a, b)
        if fa is None:                       # symmetrisch
            return self.length(fb, b, fa, a)
        best = None
        for p in self.portals[fa]:
            l1 = self.tiles(fa, a, tuple(p["local"]))
            if l1 is None:
                continue
            rest = None
            if fb is None:
                l2 = self.tiles(None, tuple(p["world"]), b)
                rest = None if l2 is None else self.hop(p) + l2
            else:
                for q in self.portals[fb]:
                    m = self.tiles(None, tuple(p["world"]), tuple(q["world"]))
                    l3 = self.tiles(fb, tuple(q["local"]), b)
                    if m is not None and l3 is not None:
                        c = self.hop(p) + m + self.hop(q) + l3
                        rest = c if rest is None or c < rest else rest
            if rest is not None and (best is None or l1 + rest < best):
                best = l1 + rest
        return best

    def world_anchor(self, frame, a):
        """Welt-Anker zu einem Punkt im Frame (naechstes Portal nach Luftlinie)."""
        if frame is None:
            return a
        p = min(self.portals[frame], key=lambda q: ((q["local"][0] - a[0]) ** 2 +
                                                    (q["local"][1] - a[1]) ** 2, q["id"]))
        return tuple(p["world"])
