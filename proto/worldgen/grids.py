"""Raster-Verbund fuer die Sim (#76): Welt + gedrehte Frames mit Wegfindung ueber Portale.

Nutzt nur die exportierten Anker (``portals``); die Transformation Lokal <-> Welt wird nur fuer
die kurze Strecke Frame-Anker -> Welt-Anker (Hop-Laenge) gebraucht.
"""
from __future__ import annotations

import base64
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

    def free(self, frame, a):
        w, h = self.dims[frame]
        return 0 <= a[0] < w - 1 and 0 <= a[1] < h - 1 and bool(self.clear[frame][a[1] * w + a[0]])

    def tiles(self, frame, a, b):
        """A*-Weglaenge (Kacheln) innerhalb eines Rasters oder None."""
        w, h = self.dims[frame]
        p = nav.find_path(self.clear[frame], w, h, a, b)
        if not p:
            return None
        steps = 0.0
        for (x0, y0), (x1, y1) in zip(p, p[1:]):
            steps += 1.41421356 if (x0 != x1 and y0 != y1) else 1.0
        return steps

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
