"""Stockwerke, Keller, Treppenhaeuser und Aufzuege (#83).

Eine **Ebene** ist ein eigenes Kachelraster im Frame bzw. in der Welt eines Gebaeudes: gleiche
Ausrichtung und gleiche Kachel-Koordinaten wie Ebene 0 (das Erdgeschoss liegt unveraendert in
den normalen Rastern ``struct``/``rooms``/``objects``). Ebene ``-1`` = Keller, ``1..n`` =
Obergeschosse. Gebaeude ohne Eintrag verhalten sich wie bisher (nur Ebene 0).

Export (``data["levels"]``, nur Ebenen != 0)::

    {"building": bid, "level": -1, "frame": fid | None,
     "rect": [x, y, w, h],           # Gebaeude-Rechteck im Host-Raster (Frame oder Welt)
     "struct": base64(w*h),          # Struktur-Codes der Legende; "void" = ausserhalb des Grundrisses
     "rooms": [{"id", "name", "type", "level", "rects": [[x, y, w, h]], ("flat")}],  # Host-Koord.
     "objects": [{"id", "type", "x", "y", "w", "h", "blocks", "room", "loot_tag", "contents",
                  "level", ("shaft")}],
     "doors": [[x, y, w, h, kind]], "loose": [{"x", "y", "items"}]}

Je Gebaeude (``buildings[i]``): ``level_range`` [min, max], ``shafts`` (Treppe/Aufzug als
vertikale Portale: ``{"id", "kind": "stairs"|"elevator", "rect", "levels", "rooms": {Ebene: Raum}}``)
und bei Mehrfamilienhaeusern ``flats`` (Wohnungen mit lockbarer Wohnungstuer).
Treppe/Aufzug stehen als begehbare Objekte (``type`` ``stairs``/``elevator``, ``shaft`` = Schacht-ID)
auf **jeder** Ebene an derselben Stelle, ausgerichtet uebereinander.

Alle Zufallszuege laufen ueber eigene ``random.Random(f"{seed}|levels|{bid}...")``-Instanzen: der
Generator-Zufallsstrom (und damit Ebene 0) bleibt unveraendert.
"""
from __future__ import annotations

import base64
import random

from . import generator as g
from . import kids as KIDS
from . import nav
from .data import TILE_M
from .generator import EW, IW, LB, T

S_NONE, S_WALL, S_DOOR, S_WIN = g.S_NONE, g.S_WALL, g.S_DOOR, g.S_WIN
S_VOID = g.S["void"]

MIN_SIDE = T(2.2)               # Mindestkantenlaenge eines Raums (Kacheln)
MIN_TILES = 96                  # Mindestflaeche eines Raums (6 m2)
STAIR_W, STAIR_L = T(1.0), T(2.0)
ELEV = T(1.5)
MAX_UPPER = 11
FLAT_TILES = 900                # Zielflaeche einer Wohnung (~56 m2)
ROOM_TILES = {"house": 230, "cellar": 200, "mfh_cellar": 420, "office": 560, "flat": 190}


def level_label(n):
    return "Keller" if n < 0 else ("Erdgeschoss" if n == 0 else f"{n}. Obergeschoss")


# --------------------------------------------------------------------------- Plan je Gebaeude

PLAN_P = {   # Vorlage -> (p_Obergeschoss, p_Keller)
    "efh_small": (0.30, 0.70), "efh_large": (0.90, 0.80), "dhh": (0.80, 0.60),
    "mfh": (1.0, 1.0),
}
SHOP_OG = {"supermarket": 0.25, "electronics_shop": 0.4, "hardware": 0.35, "pharmacy": 0.3,
           "bakery": 0.2, "flower_shop": 0.15}
SHOP_KELLER = {"supermarket": 0.5, "bakery": 0.5, "hardware": 0.4, "electronics_shop": 0.3,
               "pharmacy": 0.3}


def plan_levels(b, rng, start=False, osm_levels=None):
    """Gewuenschte Ebenen ``(n_obergeschosse, keller, art)``; ``art``: house|mfh|office."""
    tpl, typ = b.get("template", ""), b["type"]
    if typ == "house":
        art = "mfh" if tpl == "mfh" else "house"
        p_og, p_k = PLAN_P.get(tpl, (0.6, 0.6))
        if osm_levels:
            up = max(0, min(MAX_UPPER, osm_levels - 1))
            if art == "house":
                up = min(up, 3)
        elif art == "mfh":
            up = 2 + int(rng.random() < 0.6) + int(rng.random() < 0.3)
        else:
            up = 1 if rng.random() < p_og else 0
        keller = True if (start or art == "mfh") else rng.random() < p_k
        if art == "mfh":
            up = max(up, 1)
        return up, keller, art
    up = max(0, min(MAX_UPPER, osm_levels - 1)) if osm_levels else \
        int(typ in g.SHOP and rng.random() < SHOP_OG.get(typ, 0.0))
    if typ in g.IND or typ == "public":
        up = min(up, 2)
    keller = rng.random() < SHOP_KELLER.get(typ, 0.0)
    return up, keller, "office"


# --------------------------------------------------------------------------- Raster-Kontext

def _sat(arr, w, h):
    s = [0] * ((w + 1) * (h + 1))
    for y in range(h):
        run = 0
        for x in range(w):
            run += 1 if arr[y * w + x] else 0
            s[(y + 1) * (w + 1) + x + 1] = s[y * (w + 1) + x + 1] + run
    return s


def _count(sat, w, x0, y0, x1, y1):
    W = w + 1
    return sat[y1 * W + x1] - sat[y0 * W + x1] - sat[y1 * W + x0] + sat[y0 * W + x0]


class Ctx:
    """Ebene-0-Daten eines Gebaeudes im Host-Raster (alle Koordinaten lokal zu ``rect``)."""

    def __init__(self, world, b):
        self.b = b
        self.fid = b.get("frame")
        if self.fid is None:
            self.hw, self.struct = g.SIZE, world.struct
        else:
            fr = world.frames[self.fid]
            self.hw, self.struct = fr["width"], fr["struct"]
        self.bx, self.by, self.bw, self.bh = b["rect"]
        n = self.bw * self.bh
        self.mask = bytearray(n)
        self.room_map = [-1] * n
        self.rooms0 = [r for r in world.rooms if r["building"] == b["id"]]
        for yy in range(self.bh):
            row = (self.by + yy) * self.hw + self.bx
            for xx in range(self.bw):
                if self.struct[row + xx] in (S_WALL, S_DOOR, S_WIN):
                    self.mask[yy * self.bw + xx] = 1
        for r in self.rooms0:
            for (x, y, w, h) in r["rects"]:
                for yy in range(y - self.by, y - self.by + h):
                    for xx in range(x - self.bx, x - self.bx + w):
                        if 0 <= xx < self.bw and 0 <= yy < self.bh:
                            self.mask[yy * self.bw + xx] = 1
                            self.room_map[yy * self.bw + xx] = r["id"]
        self.occ = bytearray(n)
        for o in world.objects:
            if o["building"] == b["id"] and o.get("frame") == self.fid:
                self._mark(self.occ, o["x"] - self.bx, o["y"] - self.by, o["w"], o["h"])
        self.resv = bytearray(n)
        m = T(1.0)
        for (x, y, w, h, _k) in b["doors"]:
            self._mark(self.resv, x - self.bx - m, y - self.by - m, w + 2 * m, h + 2 * m)
        sat = _sat(self.mask, self.bw, self.bh)
        self.interior = bytearray(n)
        k = 2 * EW + 1
        for y in range(EW, self.bh - EW):
            for x in range(EW, self.bw - EW):
                if _count(sat, self.bw, x - EW, y - EW, x - EW + k, y - EW + k) == k * k:
                    self.interior[y * self.bw + x] = 1
        self.isat = _sat(self.interior, self.bw, self.bh)

    def _mark(self, arr, x, y, w, h):
        for yy in range(max(0, y), min(self.bh, y + h)):
            for xx in range(max(0, x), min(self.bw, x + w)):
                arr[yy * self.bw + xx] = 1

    def interior_bbox(self):
        xs = [i % self.bw for i in range(len(self.interior)) if self.interior[i]]
        if not xs:
            return None
        ys = [i // self.bw for i in range(len(self.interior)) if self.interior[i]]
        return (min(xs), min(ys), max(xs) + 1, max(ys) + 1)


# --------------------------------------------------------------------------- Schacht (Treppe/Aufzug)

def _free_rect(ctx, taken, x, y, w, h, rid, strict=True):
    for yy in range(y, y + h):
        for xx in range(x, x + w):
            i = yy * ctx.bw + xx
            if ctx.room_map[i] != rid or ctx.occ[i] or (strict and ctx.resv[i]) or ctx.struct[
                    (ctx.by + yy) * ctx.hw + ctx.bx + xx] != S_NONE:
                return False
    for (tx, ty, tw, th) in taken:
        if x < tx + tw + 1 and tx < x + w + 1 and y < ty + th + 1 and ty < y + h + 1:
            return False
    return True


# Raumtypen in Reihenfolge der Eignung fuer den Treppenaufgang
_SPOT_TIERS = (("flur", True), ("flur", False), ("wohnzimmer", True), ("kueche", True),
               ("*", True))
_NOT_STAIRS = ("bad", "schlafzimmer", "kinderzimmer", "lager")


def _spot(ctx, w_t, h_t, taken, near=None):
    """Rechteck (lokal) fuer einen Schacht auf Ebene 0: komplett in einem Raum, frei von Objekten,
    (meist) Tuerbereichen und bereits gewaehlten Schaechten. Bevorzugt Flure (``flur``), dort
    moeglichst weit von der Haustuer (``near``: stattdessen moeglichst nah an diesem Punkt).
    Rueckgabe (x, y, w, h, raum_id) oder None."""
    fd = ctx.b["front_door"]
    fx, fy = fd[0] - ctx.bx + fd[2] / 2.0, fd[1] - ctx.by + fd[3] / 2.0
    rooms = sorted(ctx.rooms0, key=lambda r: (-sum(w * h for (_x, _y, w, h) in r["rects"]), r["id"]))
    tiers = ((("flur", False), ("*", False)) if near is not None else _SPOT_TIERS)   # Aufzug: neben die Treppe
    for (rtype, strict) in tiers:
        best = None
        for r in rooms:
            if rtype == "*":
                if r["type"] in _NOT_STAIRS:
                    continue
            elif r["type"] != rtype:
                continue
            for (rx, ry, rw, rh) in r["rects"]:
                for (w, h) in ((w_t, h_t), (h_t, w_t)):
                    for y in range(ry - ctx.by, ry - ctx.by + rh - h + 1):
                        for x in range(rx - ctx.bx, rx - ctx.bx + rw - w + 1):
                            if not _free_rect(ctx, taken, x, y, w, h, r["id"], strict):
                                continue
                            if near is not None:
                                key = (abs(x - near[0]) + abs(y - near[1]), y, x)
                            else:
                                key = (-((x + w / 2.0 - fx) ** 2 + (y + h / 2.0 - fy) ** 2), y, x)
                            if best is None or key < best[0]:
                                best = (key, (x, y, w, h, r["id"]))
        if best:
            return best[1]
    return None


# --------------------------------------------------------------------------- Raumaufteilung

def _split(rect, ctx, rng, target, avoid, cuts, out, depth=0):
    """Rechteck rekursiv teilen (Waende der Dicke IW). Blaetter -> ``out``, Waende -> ``cuts``."""
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    if _count(ctx.isat, ctx.bw, x0, y0, x1, y1) <= target * 1.35 or depth > 8:
        out.append(rect)
        return
    for axis in (("x", "y") if w >= h else ("y", "x")):
        length = w if axis == "x" else h
        lo, hi = MIN_SIDE, length - IW - MIN_SIDE
        if hi < lo:
            continue
        for _try in range(14):
            pos = lo + int(round((hi - lo) * rng.triangular(0.25, 0.75)))
            if axis == "x":
                cx = x0 + pos
                wall, a, b = (cx, y0, cx + IW, y1), (x0, y0, cx, y1), (cx + IW, y0, x1, y1)
            else:
                cy = y0 + pos
                wall, a, b = (x0, cy, x1, cy + IW), (x0, y0, x1, cy), (x0, cy + IW, x1, y1)
            if any(wall[0] < ar[2] and ar[0] < wall[2] and wall[1] < ar[3] and ar[1] < wall[3]
                   for ar in avoid):
                continue
            if any(_count(ctx.isat, ctx.bw, *r) < MIN_TILES for r in (a, b)):
                continue
            cuts.append(wall)
            _split(a, ctx, rng, target, avoid, cuts, out, depth + 1)
            _split(b, ctx, rng, target, avoid, cuts, out, depth + 1)
            return
    out.append(rect)


def _components_ok(cid, bw, bh):
    """Jede Zellen-ID bildet genau eine zusammenhaengende Flaeche?"""
    seen = bytearray(bw * bh)
    got = set()
    for i in range(bw * bh):
        c = cid[i]
        if c < 0 or seen[i]:
            continue
        if c in got:
            return False
        got.add(c)
        stack = [i]
        seen[i] = 1
        while stack:
            j = stack.pop()
            y, x = divmod(j, bw)
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < bw and 0 <= ny < bh:
                    k = ny * bw + nx
                    if cid[k] == c and not seen[k]:
                        seen[k] = 1
                        stack.append(k)
    return True


def _rects_of(cid, bw, bh, c):
    """Zelle als Liste zeilenweise zusammengefasster Rechtecke (x0, y0, x1, y1)."""
    open_, out = {}, []
    for y in range(bh + 1):
        runs = set()
        if y < bh:
            x = 0
            while x < bw:
                if cid[y * bw + x] == c:
                    x0 = x
                    while x < bw and cid[y * bw + x] == c:
                        x += 1
                    runs.add((x0, x))
                else:
                    x += 1
        for k in list(open_):
            if k not in runs:
                out.append((k[0], open_.pop(k), k[1], y))
        for k in runs:
            open_.setdefault(k, y)
    return sorted(out, key=lambda r: (r[1], r[0]))


class LevelBuild:
    """Eine Ebene in Arbeit: LB mit eigener Struktur-/Raumkarte (Koordinaten lokal zu ``rect``)."""

    def __init__(self, ctx, level, windows):
        self.ctx, self.level = ctx, level
        lb = self.lb = LB(ctx.bw, ctx.bh)
        lb.struct = bytearray(ctx.bw * ctx.bh)
        for i in range(ctx.bw * ctx.bh):
            if not ctx.mask[i]:
                lb.struct[i] = S_VOID
            elif not ctx.interior[i]:
                lb.struct[i] = S_WALL
        if windows:           # Fenster der Ebene 0 an derselben Aussenwand uebernehmen
            for yy in range(ctx.bh):
                row = (ctx.by + yy) * ctx.hw + ctx.bx
                for xx in range(ctx.bw):
                    if ctx.struct[row + xx] == S_WIN and lb.struct[yy * ctx.bw + xx] == S_WALL:
                        lb.struct[yy * ctx.bw + xx] = S_WIN
        self.cells = {}            # Zell-ID -> lokale Raum-ID (lb.rooms-Index)
        self.cid = [-1] * (ctx.bw * ctx.bh)
        self.flats = []

    def draw_cut(self, wall):
        c = self.ctx
        x0, y0, x1, y1 = wall
        for y in range(y0, y1):
            for x in range(x0, x1):
                i = y * c.bw + x
                if c.interior[i]:
                    self.lb.struct[i] = S_WALL

    def solid(self, rect):
        c = self.ctx
        for y in range(rect[1], rect[3]):
            for x in range(rect[0], rect[2]):
                if c.interior[y * c.bw + x]:
                    self.lb.struct[y * c.bw + x] = S_WALL

    def set_cells(self, leaves, base=0):
        c = self.ctx
        for k, (x0, y0, x1, y1) in enumerate(leaves):
            for y in range(y0, y1):
                for x in range(x0, x1):
                    i = y * c.bw + x
                    if c.interior[i] and self.lb.struct[i] == S_NONE:
                        self.cid[i] = base + k

    def tiles(self):
        out = {}
        for v in self.cid:
            if v >= 0:
                out[v] = out.get(v, 0) + 1
        return out


def _runs(vals):
    out = []
    for v in sorted(set(vals)):
        if out and v == out[-1][1] + 1:
            out[-1][1] = v
        else:
            out.append([v, v])
    return out


def _wall_pairs(lb, cid, bw, bh, walls):
    """Je Zellenpaar die zusammenhaengenden Wandabschnitte: {(a,b): [("v"|"h", fest, von, bis)]}."""
    pairs = {}
    for (x0, y0, x1, y1) in walls:
        by = {}
        if x1 - x0 == IW:                                  # senkrechte Wand
            if x0 - 1 < 0 or x1 >= bw:
                continue
            for y in range(y0, y1):
                a, b = cid[y * bw + x0 - 1], cid[y * bw + x1]
                if a >= 0 and b >= 0 and a != b and all(lb.struct[y * bw + x] == S_WALL
                                                        for x in range(x0, x1)):
                    by.setdefault((min(a, b), max(a, b)), []).append(y)
            for k, vs in by.items():
                for (r0, r1) in _runs(vs):
                    pairs.setdefault(k, []).append(("v", x0, r0, r1 + 1))
        elif y1 - y0 == IW:                                # waagrechte Wand
            if y0 - 1 < 0 or y1 >= bh:
                continue
            for x in range(x0, x1):
                a, b = cid[(y0 - 1) * bw + x], cid[y1 * bw + x]
                if a >= 0 and b >= 0 and a != b and all(lb.struct[y * bw + x] == S_WALL
                                                        for y in range(y0, y1)):
                    by.setdefault((min(a, b), max(a, b)), []).append(x)
            for k, vs in by.items():
                for (r0, r1) in _runs(vs):
                    pairs.setdefault(k, []).append(("h", y0, r0, r1 + 1))
    return pairs


def _put_door(lb, seg, rng, kind="interior"):
    """Tuer in einen Wandabschnitt setzen (Breite 0,75 oder 1 m). True bei Erfolg."""
    orient, fixed, a0, a1 = seg
    d = rng.choice([3, 4])
    if a1 - a0 < d + 2:
        d = 3
        if a1 - a0 < d + 2:
            return False
    pos = rng.randint(a0 + 1, a1 - d - 1)
    if orient == "v":
        lb._door(fixed, pos, IW, d, kind)
    else:
        lb._door(pos, fixed, d, IW, kind)
    return True


def _connect(lb, cid, bw, bh, walls, cells, root, rng, loops=0.25):
    """Tueren so setzen, dass alle ``cells`` vom ``root`` aus erreichbar sind (Spannbaum + einige
    Schleifen). False, wenn nicht zusammenhaengend."""
    if len(cells) <= 1:
        return True
    pairs = _wall_pairs(lb, cid, bw, bh, walls)
    adj = {}
    for (a, b), segs in pairs.items():
        if max(s[3] - s[2] for s in segs) >= 5:
            adj.setdefault(a, []).append(b)
            adj.setdefault(b, []).append(a)
    seen, order, tree = {root}, [root], []
    for cur in order:
        for nb in sorted(adj.get(cur, []), key=lambda c: (rng.random(), c)):
            if nb not in seen:
                seen.add(nb)
                order.append(nb)
                tree.append((min(cur, nb), max(cur, nb)))
    if seen != set(cells):
        return False
    extra = [k for k in sorted(pairs) if k not in tree and k[0] in seen and k[1] in seen
             and rng.random() < loops and max(s[3] - s[2] for s in pairs[k]) >= 5]
    for k in tree + extra:
        segs = sorted(pairs[k], key=lambda s: (-(s[3] - s[2]), s))
        if not _put_door(lb, segs[0], rng) and k in tree:
            return False
    return True


# --------------------------------------------------------------------------- Raumtypen

def _m2(tiles):
    return tiles * TILE_M * TILE_M


def _names_house(cells, landing, rng, tpl, tiles):
    """{Zelle: (Name, Typ, Einrichtung)} fuer ein Obergeschoss eines Einfamilienhauses."""
    out = {landing: ("Flur", "flur", "flur")}
    rest = sorted([c for c in cells if c != landing], key=lambda c: (-tiles[c], c))
    if not rest:
        return out
    out[rest[0]] = ("Schlafzimmer", "schlafzimmer", "schlafzimmer")
    rest = rest[1:]
    if rest:
        out[rest.pop()] = ("Bad", "bad", "bad")          # kleinster Raum = Bad
    kid = set(KIDS.pick_kids_rooms(rng, [{"id": c, "area_m2": _m2(tiles[c])} for c in rest],
                                   KIDS.KIDS_P.get(tpl, KIDS.KIDS_P["osm"])))
    for c in rest:
        out[c] = KIDS.room_def(c in kid, rng, "schlafzimmer2" if _m2(tiles[c]) >= 11 else
                               "arbeitszimmer")
    return out


def _names_cellar(cells, landing, tiles, mfh):
    out = {landing: ("Kellerflur", "kellerflur", "kellerflur")}
    rest = sorted([c for c in cells if c != landing], key=lambda c: (-tiles[c], c))
    seq = [("Vorratskeller", "vorratskeller", "vorratskeller"),
           ("Heizungsraum", "heizungsraum", "heizungsraum"),
           ("Waschkueche", "waschkueche", "waschkueche"),
           ("Werkstatt", "werkstatt", "werkstatt")]
    if mfh:
        seq = [seq[1], seq[2]] + [("Kellerabteil", "kellerabteil", "kellerabteil")] * 30
    for i, c in enumerate(rest):
        out[c] = seq[i] if i < len(seq) else ("Abstellraum", "vorratskeller", "abstellraum")
    return out


def _names_office(cells, landing, tiles):
    if len(cells) == 1:
        return {cells[0]: ("Lager", "lager", "lagerraum")}
    out = {landing: ("Flur", "flur", "flur")}
    rest = sorted([c for c in cells if c != landing], key=lambda c: (-tiles[c], c))
    for i, c in enumerate(rest):
        out[c] = ("Buero", "buero", "bueroetage") if i % 2 == 0 else \
            ("Lager", "lager", "lagerraum")
    return out


def _names_flat(cells, landing, tiles, rng):
    out = {landing: ("Flur", "flur", "flur")}
    rest = sorted([c for c in cells if c != landing], key=lambda c: (-tiles[c], c))
    roles = [("Wohnzimmer", "wohnzimmer", "wohnzimmer"),
             ("Schlafzimmer", "schlafzimmer", "schlafzimmer"),
             ("Kueche", "kueche", "kueche"), ("Bad", "bad", "bad")]
    if len(rest) == 1:
        out[rest[0]] = ("Wohnschlafzimmer", "schlafzimmer", "schlafzimmer")
    elif len(rest) == 2:
        out[rest[0]], out[rest[1]] = roles[1], roles[3]
    elif rest:
        out[rest.pop()] = roles[3]
        for i, c in enumerate(rest):
            out[c] = roles[i] if i < 3 else KIDS.room_def(
                rng.random() < 0.5, rng, "schlafzimmer2" if _m2(tiles[c]) >= 11 else "arbeitszimmer")
    return out


# --------------------------------------------------------------------------- Ebene bauen

def _finish(lbb, names, shafts, rng):
    """Raeume anlegen, Schaechte reservieren, einrichten. ``names``: {Zelle: (Name, Typ, Furn)}."""
    c, lb = lbb.ctx, lbb.lb
    for ci in sorted(names):
        rects = _rects_of(lbb.cid, c.bw, c.bh, ci)
        nm, ty, fu = names[ci]
        lbb.cells[ci] = lb.add_room(nm, ty, rects, furn=fu)
    lb.reserve_doors()
    for (x, y, w, h, _k) in shafts:
        for yy in range(max(0, y - 1), min(c.bh, y + h + 1)):
            for xx in range(max(0, x - 1), min(c.bw, x + w + 1)):
                lb.resv[yy * c.bw + xx] = 1
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                lb.occ[yy * c.bw + xx] = 1
    g.furnish(lb, rng)
    g.free_loose(lb, rng)


def _level_valid(lbb, shaft_rect):
    """Jeder Raum hat einen von der Treppe aus erreichbaren Anker (gelockert: einzelne, durch
    Moebel eingeschlossene Nischen in grossen Raeumen sind erlaubt)."""
    lb = lbb.lb
    clear = g.local_clear(lb)
    starts = nav.anchors_touching(clear, lb.w, lb.h, tuple(shaft_rect))
    if not starts:
        return False
    seen = nav.reach(clear, lb.w, lb.h, starts)
    reach = set()
    for i in range(lb.w * lb.h):
        if seen[i]:
            r = g.anchor_in_room(lb, i)
            if r >= 0:
                reach.add(r)
    return len(reach) == len(lb.rooms)


def build_floor(ctx, level, kind, rng, shafts, tpl="osm", mfh=False, tries=40):
    """Eine Ebene. ``kind``: house | office | cellar | mfh_floor. ``shafts``: lokale Schacht-
    Rechtecke (x, y, w, h, art). Rueckgabe LevelBuild oder None."""
    box = ctx.interior_bbox()
    if box is None:
        return None
    sx0, sy0 = min(s[0] for s in shafts), min(s[1] for s in shafts)
    sx1, sy1 = max(s[0] + s[2] for s in shafts), max(s[1] + s[3] for s in shafts)
    avoid = [(sx0 - 3, sy0 - 3, sx1 + 3, sy1 + 3)]
    for attempt in range(tries):
        relax = attempt >= tries - 4                # letzte Versuche: keine Teilung
        if kind == "mfh_floor":
            res = None if relax else _mfh_floor(ctx, level, rng, shafts)
        else:
            res = _plain_floor(ctx, level, kind, rng, shafts, avoid, tpl, mfh, box, relax)
        if res is not None and _level_valid(res, shafts[0][:4]):
            return res
    return None


def _plain_floor(ctx, level, kind, rng, shafts, avoid, tpl, mfh, box, relax):
    lbb = LevelBuild(ctx, level, windows=level > 0)
    target = ROOM_TILES[("mfh_cellar" if mfh else "cellar") if kind == "cellar" else
                        "office" if kind == "office" else "house"]
    leaves, cuts = [], []
    if relax:
        leaves = [box]
    else:
        _split(box, ctx, rng, target, avoid, cuts, leaves)
    for wall in cuts:
        lbb.draw_cut(wall)
    lbb.set_cells(leaves)
    if not _components_ok(lbb.cid, ctx.bw, ctx.bh):
        return None
    sx, sy, sw, sh = shafts[0][:4]
    landing = lbb.cid[(sy + sh // 2) * ctx.bw + sx + sw // 2]
    tiles = lbb.tiles()
    present = sorted(tiles)
    if landing < 0 or not _connect(lbb.lb, lbb.cid, ctx.bw, ctx.bh, cuts, present, landing, rng):
        return None
    if kind == "cellar":
        names = _names_cellar(present, landing, tiles, mfh)
    elif kind == "office":
        names = _names_office(present, landing, tiles)
    else:
        names = _names_house(present, landing, rng, tpl, tiles)
    _finish(lbb, names, shafts, rng)
    return lbb


def _mfh_floor(ctx, level, rng, shafts):
    """Mehrfamilienhaus-Geschoss: Mittelgang (Treppenhaus mit Treppe + Aufzug) laengs durch den
    Grundriss, links/rechts davon Wohnungen (Querwaende), jede mit eigener lockbarer Tuer."""
    bx0, by0, bx1, by1 = ctx.interior_bbox()
    sx0, sy0 = min(s[0] for s in shafts), min(s[1] for s in shafts)
    sx1, sy1 = max(s[0] + s[2] for s in shafts), max(s[1] + s[3] for s in shafts)
    alongx = (bx1 - bx0) >= (by1 - by0)
    m = T(0.75)
    if alongx:                     # Gang laeuft in x (a = x), Dicke in y (p = y)
        p0, p1, q0, q1, lo, hi = max(by0, sy0 - m), min(by1, sy1 + m), bx0, bx1, by0, by1
    else:
        p0, p1, q0, q1, lo, hi = max(bx0, sx0 - m), min(bx1, sx1 + m), by0, by1, bx0, bx1
    if p1 - p0 < T(1.5):
        return None
    lbb = LevelBuild(ctx, level, windows=True)
    lb, bw = lbb.lb, ctx.bw

    def R(a0, a1, b0, b1):          # (entlang, quer) -> Rechteck (x0, y0, x1, y1)
        return (a0, b0, a1, b1) if alongx else (b0, a0, b1, a1)

    def at(a, p):                   # (entlang, quer) -> (x, y)
        return (a, p) if alongx else (p, a)

    def inter(a, p):
        x, y = at(a, p)
        return 0 <= x < bw and 0 <= y < ctx.bh and ctx.interior[y * bw + x]

    corridor = R(q0, q1, p0, p1)
    sides = []      # (Rechteck, +1 = hinter dem Gang (hoeheres p), -1 = davor)
    if p0 - IW - lo >= MIN_SIDE:
        sides.append((R(q0, q1, lo, p0 - IW), -1))
        lbb.draw_cut(R(q0, q1, p0 - IW, p0))
    if hi - (p1 + IW) >= MIN_SIDE:
        sides.append((R(q0, q1, p1 + IW, hi), 1))
        lbb.draw_cut(R(q0, q1, p1, p1 + IW))
    if not sides:
        return None
    lbb.set_cells([corridor], 0)
    names = {0: ("Treppenhaus", "flur", "treppenhaus")}
    nxt = 1
    flats = []
    for (sd, sgn) in sides:
        a0, a1 = (sd[0], sd[2]) if alongx else (sd[1], sd[3])
        p_lo, p_hi = (sd[1], sd[3]) if alongx else (sd[0], sd[2])
        k = max(1, int(round(_count(ctx.isat, bw, *sd) / float(FLAT_TILES))))
        if len(sides) == 1:
            k = max(2, k)
        step = (a1 - a0) / float(k)
        edges = [a0]
        for j in range(1, k):
            c = int(a0 + step * j + rng.randint(-2, 2))
            edges += [c, c + IW]
            lbb.draw_cut(R(c, c + IW, p_lo, p_hi))
        edges.append(a1)
        for j in range(0, len(edges), 2):
            e0, e1 = edges[j], edges[j + 1]
            slab = R(e0, e1, p_lo, p_hi)
            # Tuer in der Wand zum Gang: Zeile der Wand, Zeile in der Wohnung, Zeile im Gang
            wall_p = (p_hi if sgn < 0 else p_lo - IW)
            slab_p = (p_hi - 1 if sgn < 0 else p_lo)
            corr_p = (p0 if sgn < 0 else p1 - 1)
            cand = [a for a in range(e0 + 2, e1 - 5)
                    if all(inter(a + dd, slab_p) and inter(a + dd, corr_p) and inter(a + dd, wall_p)
                           for dd in range(4))]
            if not cand or _count(ctx.isat, bw, *slab) < 150:
                lbb.solid(slab)
                continue
            a = cand[rng.randint(len(cand) // 3, (2 * len(cand)) // 3)]
            if alongx:
                lb._door(a, wall_p, 4, IW, "flat")
            else:
                lb._door(wall_p, a, IW, 4, "flat")
            door = (at(a, wall_p) + ((4, IW) if alongx else (IW, 4)) + ("flat",))
            lp_pt = at(a + 2, slab_p)
            av = [(lp_pt[0] - 3, lp_pt[1] - 3, lp_pt[0] + 4, lp_pt[1] + 4)]
            leaves, cuts = [], []
            _split(slab, ctx, rng, ROOM_TILES["flat"], av, cuts, leaves)
            for wall in cuts:
                lbb.draw_cut(wall)
            lbb.set_cells(leaves, nxt)
            cells = sorted({v for v in lbb.cid if nxt <= v < nxt + len(leaves)})
            lp = lbb.cid[lp_pt[1] * bw + lp_pt[0]]
            if lp < 0 or not cells or not _connect(lb, lbb.cid, bw, ctx.bh, cuts, cells, lp, rng):
                return None
            tl = lbb.tiles()
            names.update(_names_flat(cells, lp, {c: tl[c] for c in cells}, rng))
            flats.append({"cells": cells, "door": door, "landing": lp})
            nxt += len(leaves)
    if len(flats) < 2 or not _components_ok(lbb.cid, bw, ctx.bh):
        return None
    _finish(lbb, names, shafts, rng)
    lbb.flats = flats
    return lbb


# --------------------------------------------------------------------------- Hauptlauf

def add_levels(world, seed, osm_levels=None):
    """Stockwerke fuer alle geeigneten Gebaeude der Welt (nach dem Bau von Ebene 0).
    ``osm_levels``: {Gebaeude-ID: building:levels}. Fuellt ``world.levels`` und die Gebaeude-
    Eintraege; fuegt Treppen-/Aufzugsobjekte auf Ebene 0 hinzu. Rueckgabe Statistik-Dict."""
    osm_levels = osm_levels or {}
    stats = {"buildings": 0, "with_levels": 0, "cellars": 0, "upper": 0, "stairs": 0,
             "elevators": 0, "flats": 0, "failed": 0}
    world.levels = []
    plans = []
    # ---- Pass 1: Plan + Schaechte; Pass 2: Ebenen bauen (noch ohne IDs)
    for b in list(world.buildings):
        if b["type"] != "house" and b["type"] not in g.SHOP and b["type"] != "public"                 and b["type"] not in g.IND:
            continue
        stats["buildings"] += 1
        rng = random.Random(f"{seed}|levels|{b['id']}")
        up, keller, art = plan_levels(b, rng, bool(b.get("start")), osm_levels.get(b["id"]))
        if up == 0 and not keller:
            continue
        ctx = Ctx(world, b)
        if ctx.interior_bbox() is None:
            stats["failed"] += 1
            continue
        st = _spot(ctx, STAIR_W, STAIR_L, [])
        if st is None:
            stats["failed"] += 1
            continue
        shafts = [{"id": "s0", "kind": "stairs", "rect": st[:4], "room0": st[4]}]
        if art == "mfh" and (up >= 3 or (up >= 2 and rng.random() < 0.5)):
            ev = _spot(ctx, ELEV, ELEV, [st[:4]], near=(st[0], st[1]))
            if ev is not None:
                shafts.append({"id": "s1", "kind": "elevator", "rect": ev[:4], "room0": ev[4]})
        sh = [tuple(s["rect"]) + (s["kind"],) for s in shafts]
        built = {}
        for L in ([-1] if keller else []) + list(range(1, up + 1)):
            kind = "cellar" if L < 0 else ("mfh_floor" if art == "mfh" else
                                           "office" if art == "office" else "house")
            lbb = build_floor(ctx, L, kind, random.Random(f"{seed}|levels|{b['id']}|{L}"), sh,
                              tpl=b.get("template"), mfh=(art == "mfh"))
            if lbb is None and kind == "mfh_floor":          # Rueckfall: normales Geschoss
                lbb = build_floor(ctx, L, "house", random.Random(f"{seed}|levels|{b['id']}|{L}|f"),
                                  sh, tpl=b.get("template"))
            if lbb is None:
                stats["failed"] += 1
                if L > 0:
                    break                                    # hoehere Ebenen brauchen diese
                continue
            built[L] = lbb
        if built:
            plans.append((b, ctx, art, shafts, built))
    # ---- Pass 3: Schacht-Objekte auf Ebene 0 (neue Objekt-IDs am Ende der Liste)
    for (b, ctx, art, shafts, built) in plans:
        for s in shafts:
            x, y, w, h = s["rect"]
            oid = world.add_object(s["kind"], ctx.bx + x, ctx.by + y, w, h, b["id"], s["room0"],
                                   None, None, blocks=False)
            if ctx.fid is not None:
                world.objects[oid]["frame"] = ctx.fid
            world.objects[oid]["shaft"] = s["id"]
        if art == "mfh":                       # Erdgeschoss-Flur ist das Treppenhaus
            for r in ctx.rooms0:
                if r["id"] == shafts[0]["room0"]:
                    r["name"] = "Treppenhaus"
    # ---- Pass 4: Ebenen exportieren (IDs laufen nach allen Ebene-0-IDs)
    room_id, obj_id = len(world.rooms), len(world.objects)
    for (b, ctx, art, shafts, built) in plans:
        b["shafts"] = _export_levels(world, b, ctx, built, shafts, room_id, obj_id, stats)
        room_id += sum(len(v.lb.rooms) for v in built.values())
        obj_id += sum(len(v.lb.objs) + len(shafts) for v in built.values())
    world.meta["levels_stats"] = stats
    return stats


def _export_levels(world, b, ctx, built, shafts, room_id, obj_id, stats):
    """Gebaute Ebenen in ``world.levels`` eintragen (Host-Koordinaten, globale IDs)."""
    b["level_range"] = [min(min(built), 0), max(max(built), 0)]
    b["flats"] = []
    rid, oid = room_id, obj_id
    shaft_rooms = {s["id"]: {0: s["room0"]} for s in shafts}
    for L in sorted(built):
        lbb = built[L]
        lb = lbb.lb
        gid, rooms = {}, []
        for i, r in enumerate(lb.rooms):
            gid[i] = rid
            rooms.append({"id": rid, "building": b["id"], "name": r["name"], "type": r["type"],
                          "level": L,
                          "rects": [[ctx.bx + x0, ctx.by + y0, x1 - x0, y1 - y0]
                                    for (x0, y0, x1, y1) in r["rects"]]})
            if ctx.fid is not None:
                rooms[-1]["frame"] = ctx.fid
            rid += 1
        objs = []
        for s in shafts:
            x, y, w, h = s["rect"]
            r_at = gid.get(lb.room[(y + h // 2) * lb.w + x + w // 2], -1)
            shaft_rooms[s["id"]][L] = r_at
            objs.append({"id": oid, "type": s["kind"], "x": ctx.bx + x, "y": ctx.by + y, "w": w,
                         "h": h, "blocks": False, "building": b["id"], "room": r_at,
                         "loot_tag": None, "contents": None, "level": L, "shaft": s["id"]})
            oid += 1
        for o in lb.objs:
            objs.append({"id": oid, "type": o["type"], "x": ctx.bx + o["x"], "y": ctx.by + o["y"],
                         "w": o["w"], "h": o["h"], "blocks": o["blocks"], "building": b["id"],
                         "room": gid.get(lb.room[o["y"] * lb.w + o["x"]], -1),
                         "loot_tag": o["loot_tag"], "contents": o["contents"], "level": L})
            oid += 1
        for f in lbb.flats:
            frooms = [gid[lbb.cells[c]] for c in f["cells"] if c in lbb.cells]
            n_here = sum(1 for x in b["flats"] if x["level"] == L)
            for rr in rooms:
                if rr["id"] in frooms:
                    rr["flat"] = len(b["flats"])
            d = f["door"]
            b["flats"].append({"id": len(b["flats"]), "level": L, "rooms": frooms,
                               "name": f"Wohnung {L}{'ABCDEFGH'[n_here % 8]}",
                               "door": [ctx.bx + d[0], ctx.by + d[1], d[2], d[3]],
                               "entry_room": gid.get(lbb.cells.get(f["landing"], -1), -1),
                               "lockable": True})
        world.levels.append({
            "building": b["id"], "level": L, "frame": ctx.fid,
            "rect": [ctx.bx, ctx.by, ctx.bw, ctx.bh],
            "struct": base64.b64encode(bytes(lb.struct)).decode("ascii"),
            "rooms": rooms, "objects": objs,
            "doors": [[ctx.bx + x, ctx.by + y, w, h, k] for (x, y, w, h, k) in lb.doors],
            "loose": [{"x": ctx.bx + x, "y": ctx.by + y, "items": items}
                      for (x, y, items) in lb.loose]})
        stats["upper" if L > 0 else "cellars"] += 1
    stats["with_levels"] += 1
    stats["flats"] += len(b["flats"])
    out = []
    for s in shafts:
        stats["stairs" if s["kind"] == "stairs" else "elevators"] += 1
        x, y, w, h = s["rect"]
        lv = sorted(L for L in shaft_rooms[s["id"]] if L in built or L == 0)
        out.append({"id": s["id"], "kind": s["kind"], "rect": [ctx.bx + x, ctx.by + y, w, h],
                    "levels": lv, "rooms": {str(L): shaft_rooms[s["id"]][L] for L in lv}})
    if not b["flats"]:
        del b["flats"]
    return out


# --------------------------------------------------------------------------- Mehrfamilienhaus: Start

def choose_start_flat(world, b, seed, start_level=None):
    """Spieler startet in einer Wohnung des Mehrfamilienhauses: ``world.player_start`` (Kachel im
    Schlafzimmer der Wohnung) und ``world.player_start_level``. Etage per Seed oder
    ``start_level``. Rueckgabe True, wenn gesetzt."""
    flats = b.get("flats") or []
    if not flats:
        return False
    rng = random.Random(f"{seed}|levels|startflat")
    levels = sorted({f["level"] for f in flats})
    L = start_level if start_level in levels else rng.choice(levels)
    f = rng.choice([f for f in flats if f["level"] == L])
    entry = next(e for e in world.levels if e["building"] == b["id"] and e["level"] == L)
    bx, by, bw, bh = entry["rect"]
    struct = base64.b64decode(entry["struct"])
    objs = [{"x": o["x"] - bx, "y": o["y"] - by, "w": o["w"], "h": o["h"], "blocks": o["blocks"]}
            for o in entry["objects"]]
    clear = nav.clearance(nav.walk_from(struct, g.STRUCT, objs, bw, bh), bw, bh)
    rmap = {}
    for r in entry["rooms"]:
        for (x, y, w, h) in r["rects"]:
            for yy in range(y - by, y - by + h):
                for xx in range(x - bx, x - bx + w):
                    rmap[(xx, yy)] = r["id"]
    mine = [r for r in entry["rooms"] if r["id"] in f["rooms"]]
    beds = [r for r in mine if r["type"] == "schlafzimmer"] or mine
    stairs = next(s for s in b["shafts"] if s["kind"] == "stairs")["rect"]
    seen = nav.reach(clear, bw, bh, nav.anchors_touching(
        clear, bw, bh, (stairs[0] - bx, stairs[1] - by, stairs[2], stairs[3])))
    for bed in beds:
        cand = [(x, y) for y in range(bh - 1) for x in range(bw - 1)
                if clear[y * bw + x] and seen[y * bw + x]
                and all(rmap.get(p) == bed["id"]
                        for p in ((x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)))]
        if cand:
            x, y = rng.choice(cand)
            world.player_start = [bx + x, by + y]
            world.player_start_level = L
            b["start_flat"] = f["id"]
            return True
    return False
