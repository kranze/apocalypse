"""Deterministischer Generator fuer ein 200x200-m-Startgebiet einer fiktiven Kleinstadt.

Wegwerf-Prototyp fuer DESIGN v2. Nur Standardbibliothek. Alle Zufallsentscheidungen
laufen ueber eine einzige random.Random(seed)-Instanz.

Raster: 1 Kachel = TILE_M = 0.25 m, Karte 800 x 800 Kacheln. Alle Masse stehen in Metern in
data.py (DIM, OBJ) und werden ueber T() in Kacheln umgerechnet. Moebel/grosse Objekte belegen
ganze Kacheln; kleine Gegenstaende haben keine Rasterposition, sie liegen in Behaeltern
(contents) oder als lose Liste auf einer Kachel (loose_items). Die Spielfigur belegt 2x2
Kacheln (siehe nav.py).
"""
from __future__ import annotations

import base64
import json
import random

from . import nav
from .kids import pick_kids_rooms, room_def, KIDS_P
from .data import (ALWAYS, DIM, GROUND, IND, LOOSE, LOOT, NAMES, OBJ, ROOM_FURN, SHOP,
                   SIZE_M, STRUCT, TILE_M)

SIZE = int(SIZE_M / TILE_M + 0.5)  # 800 Kacheln


def T(m):
    """Meter -> Kacheln (gerundet, mindestens 1)."""
    return max(1, int(m / TILE_M + 0.5))


G = {n: i for i, n in enumerate(GROUND)}
S = {n or "none": i for i, n in enumerate(STRUCT)}
S_NONE, S_WALL, S_DOOR, S_WIN = 0, S["wall"], S["door"], S["window"]
S_FENCE, S_HEDGE, S_TREE, S_POST = S["fence"], S["hedge"], S["tree"], S["post"]

EW = T(DIM["wall_ext"])  # Aussenwand (Kacheln)
IW = T(DIM["wall_int"])  # Innenwand
FIG = nav.FIG


# --------------------------------------------------------------------------- Hilfen

def rect_free(arr, w, x, y, rw, rh):
    for yy in range(y, y + rh):
        i = yy * w + x
        if any(arr[i:i + rw]):
            return False
    return True


def rect_fill(arr, w, x, y, rw, rh, val):
    row = bytes([val]) * rw
    for yy in range(y, y + rh):
        i = yy * w + x
        arr[i:i + rw] = row


def gen_contents(tag, rng):
    key = tag
    if key not in LOOT and key.endswith("_stock"):
        key = key[:-6] + "_shelf"
    table = LOOT.get(key, LOOT["storage_crate"])
    n_always = ALWAYS.get(key, 0)
    chosen = list(range(n_always))
    rest = list(range(n_always, len(table)))
    if rest:
        k = rng.randint(1, min(3, len(rest)))
        chosen += sorted(rng.sample(rest, k))
    out = []
    for i in chosen:
        item, lo, hi = table[i]
        out.append({"item": item, "count": rng.randint(lo, hi)})
    return out


# --------------------------------------------------------------------------- Gebaeude lokal

class LB:
    """Lokales Gebaeude (Kacheln). ly=0 ist die Rueckseite, ly=h-1 die Strassenseite."""

    def __init__(self, w, h):
        self.w, self.h = w, h
        n = w * h
        self.struct = bytearray(n)
        for y in range(h):
            for x in range(w):
                if x < EW or x >= w - EW or y < EW or y >= h - EW:
                    self.struct[y * w + x] = S_WALL
        self.room = [-1] * n
        self.rooms = []  # {"name","type","rects":[(x0,y0,x1,y1)]} (x1,y1 exklusiv)
        self.doors = []  # (x,y,w,h,kind)
        self.occ = bytearray(n)
        self.blk = bytearray(n)
        self.resv = bytearray(n)
        self.objs = []
        self.loose = []
        self.start = None
        self.windows = 0
        self.template = ""
        self.furn_key = {}

    def add_room(self, name, rtype, rects, override=False, furn=None):
        rid = len(self.rooms)
        self.rooms.append({"name": name, "type": rtype, "rects": list(rects)})
        self.furn_key[rid] = furn or rtype
        for (x0, y0, x1, y1) in rects:
            for y in range(y0, y1):
                for x in range(x0, x1):
                    i = y * self.w + x
                    if self.struct[i] == S_NONE and (override or self.room[i] < 0):
                        self.room[i] = rid
        return rid

    def hwall(self, y, x0, x1, th=None):
        th = th or IW
        for yy in range(y, y + th):
            for x in range(x0, x1):
                self.struct[yy * self.w + x] = S_WALL
                self.room[yy * self.w + x] = -1

    def vwall(self, x, y0, y1, th=None):
        th = th or IW
        for xx in range(x, x + th):
            for y in range(y0, y1):
                self.struct[y * self.w + xx] = S_WALL
                self.room[y * self.w + xx] = -1

    def _door(self, x, y, w, h, kind):
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                self.struct[yy * self.w + xx] = S_DOOR
                self.room[yy * self.w + xx] = -1
        self.doors.append((x, y, w, h, kind))

    def door_h(self, y, xa, xb, width, kind, rng, th=None):
        """Tuer in waagrechter Wand (Zeilen y..y+th-1), Start-x im Bereich [xa, xb-width]."""
        th = th or IW
        xs = rng.randint(xa, xb - width)
        self._door(xs, y, width, th, kind)

    def door_v(self, x, ya, yb, width, kind, rng, th=None):
        th = th or IW
        ys = rng.randint(ya, yb - width)
        self._door(x, ys, th, width, kind)

    def reserve_doors(self, margin=T(1.0)):
        for (x, y, w, h, _k) in self.doors:
            for yy in range(max(0, y - margin), min(self.h, y + h + margin)):
                for xx in range(max(0, x - margin), min(self.w, x + w + margin)):
                    self.resv[yy * self.w + xx] = 1


def _fits(lb, rid, x, y, w, h):
    if x < 0 or y < 0 or x + w > lb.w or y + h > lb.h:
        return False
    for yy in range(y, y + h):
        i = yy * lb.w + x
        if any(lb.occ[i:i + w]) or any(lb.resv[i:i + w]) or lb.room[i:i + w].count(rid) != w:
            return False
    return True


def _add_obj(lb, otype, x, y, w, h, tag, rng):
    blocks = OBJ[otype][2]
    for yy in range(y, y + h):
        i = yy * lb.w + x
        lb.occ[i:i + w] = b"\x01" * w
        if blocks:
            lb.blk[i:i + w] = b"\x01" * w
    lb.objs.append({"type": otype, "x": x, "y": y, "w": w, "h": h, "blocks": blocks,
                    "loot_tag": tag, "contents": gen_contents(tag, rng) if tag else None})


def _dims(otype, rng):
    wm, dm, _b, _t = OBJ[otype]
    a, b = T(wm), T(dm)
    o = [(a, b)] if a == b else [(a, b), (b, a)]
    if len(o) == 2 and rng.random() < 0.5:
        o.reverse()
    return o


def place_wall(lb, rid, otype, rng, tag=None):
    """Objekt an die Wand eines Raums stellen (Tuerbereiche bleiben frei)."""
    tag = tag or OBJ[otype][3]
    cand = []
    for (x0, y0, x1, y1) in lb.rooms[rid]["rects"]:
        for (w, h) in _dims(otype, rng):
            for x in range(x0, x1 - w + 1):
                cand.append((x, y0, w, h))
                cand.append((x, y1 - h, w, h))
            for y in range(y0, y1 - h + 1):
                cand.append((x0, y, w, h))
                cand.append((x1 - w, y, w, h))
    rng.shuffle(cand)
    for (x, y, w, h) in cand[:400]:
        if _fits(lb, rid, x, y, w, h):
            _add_obj(lb, otype, x, y, w, h, tag, rng)
            return True
    return False


def place_free(lb, rid, otype, rng, margin=T(0.75), tag=None, tries=40):
    """Freistehendes Objekt mit mindestens `margin` Kacheln Abstand ringsum."""
    tag = tag or OBJ[otype][3]
    rects = lb.rooms[rid]["rects"]
    for _ in range(tries):
        x0, y0, x1, y1 = rects[rng.randrange(len(rects))]
        w, h = _dims(otype, rng)[0]
        if x1 - x0 < w + 2 * margin or y1 - y0 < h + 2 * margin:
            continue
        x = rng.randint(x0 + margin, x1 - w - margin)
        y = rng.randint(y0 + margin, y1 - h - margin)
        if _fits(lb, rid, x - margin, y - margin, w + 2 * margin, h + 2 * margin):
            _add_obj(lb, otype, x, y, w, h, tag, rng)
            return True
    return False


def place_grid(lb, rid, otype, rng, tag, margin, aisle, cross_every=2, cross=T(2.0),
               front_free=T(3.0), max_rows=99):
    """Regalreihen im Raster (Reihen laengs x, Gaenge dazwischen)."""
    tag = tag or OBJ[otype][3]
    w, h = T(OBJ[otype][0]), T(OBJ[otype][1])
    n = 0
    for (x0, y0, x1, y1) in lb.rooms[rid]["rects"]:
        y = y0 + margin
        rows = 0
        while y + h <= y1 - front_free and rows < max_rows:
            x = x0 + margin
            k = 0
            while x + w <= x1 - margin:
                if _fits(lb, rid, x, y, w, h):
                    _add_obj(lb, otype, x, y, w, h, tag, rng)
                    n += 1
                k += 1
                x += w + (cross if k % cross_every == 0 else 0)
            y += h + aisle
            rows += 1
    return n


def add_windows(lb, rng, p):
    w, h = lb.w, lb.h
    sides = [  # (laenge, wand-Tiles(pos)->[(x,y)], innen(pos)->(x,y))
        (w, lambda p_: [(p_, 0), (p_, 1)], lambda p_: (p_, EW)),
        (w, lambda p_: [(p_, h - 1), (p_, h - 2)], lambda p_: (p_, h - EW - 1)),
        (h, lambda p_: [(0, p_), (1, p_)], lambda p_: (EW, p_)),
        (h, lambda p_: [(w - 1, p_), (w - 2, p_)], lambda p_: (w - EW - 1, p_)),
    ]
    for length, wall, inner in sides:
        pos = T(1.5)
        while pos < length - T(1.5):
            ww = rng.randint(T(DIM["window"][0]), T(DIM["window"][1]))
            if pos + ww > length - T(1.5):
                break
            ok = rng.random() < p
            if ok:
                for q in range(pos - 3, pos + ww + 3):
                    for (x, y) in wall(q):
                        if lb.struct[y * w + x] == S_DOOR:
                            ok = False
                for q in range(pos, pos + ww):
                    ix, iy = inner(q)
                    if lb.room[iy * w + ix] < 0 or lb.struct[iy * w + ix] != S_NONE:
                        ok = False
                    for (x, y) in wall(q):
                        if lb.struct[y * w + x] != S_WALL:
                            ok = False
            if ok:
                for q in range(pos, pos + ww):
                    for (x, y) in wall(q):
                        lb.struct[y * w + x] = S_WIN
                lb.windows += 1
                pos += ww + rng.randint(T(1.0), T(2.5))
            else:
                pos += T(0.75)


def local_clear(lb):
    n = lb.w * lb.h
    walk = bytearray(n)
    st, bk = lb.struct, lb.blk
    for i in range(n):
        if (st[i] == S_NONE or st[i] == S_DOOR) and not bk[i]:
            walk[i] = 1
    return nav.clearance(walk, lb.w, lb.h)


def anchor_in_room(lb, i):
    """Raum-ID, wenn alle vier Kacheln der Figur im selben Raum liegen, sonst -1."""
    w = lb.w
    r = lb.room[i]
    if r < 0 or lb.room[i + 1] != r or lb.room[i + w] != r or lb.room[i + w + 1] != r:
        return -1
    return r


def lb_valid(lb):
    """Alle Raum-Anker der 2x2-Figur muessen von der Haustuer aus erreichbar sein."""
    clear = local_clear(lb)
    x, y, dw, dh, _k = lb.doors[0]
    starts = nav.anchors_touching(clear, lb.w, lb.h, (x, y, dw, dh))
    if not starts:
        return False
    seen = nav.reach(clear, lb.w, lb.h, starts)
    have = set()
    for i in range(lb.w * lb.h):
        if clear[i]:
            r = anchor_in_room(lb, i)
            if r >= 0:
                have.add(r)
                if not seen[i]:
                    return False
    return len(have) == len(lb.rooms)


def valid_build(builder, rng, *args):
    for _ in range(400):
        lb = builder(rng, *args)
        if lb_valid(lb):
            return lb
    raise RuntimeError("Gebaeude-Layout nicht erzeugbar")


def free_loose(lb, rng):
    for _ in range(rng.randint(1, 3)):
        rid = rng.randrange(len(lb.rooms))
        tiles = []
        for (x0, y0, x1, y1) in lb.rooms[rid]["rects"]:
            for y in range(y0, y1, 2):
                for x in range(x0, x1, 2):
                    i = y * lb.w + x
                    if lb.room[i] == rid and not lb.occ[i]:
                        tiles.append((x, y))
        if tiles:
            x, y = rng.choice(tiles)
            lb.loose.append((x, y, [rng.choice(LOOSE)]))


def furnish(lb, rng):
    for rid in range(len(lb.rooms)):
        for otype, mode in ROOM_FURN.get(lb.furn_key[rid], []):
            if mode == "wall":
                place_wall(lb, rid, otype, rng)
            else:
                place_free(lb, rid, otype, rng)


def add_remains(lb, rng, rids, n):
    for i in range(n):
        rid = rids[i % len(rids)]
        for _ in range(30):
            x0, y0, x1, y1 = lb.rooms[rid]["rects"][0]
            x, y = rng.randint(x0, x1 - 2), rng.randint(y0, y1 - 2)
            if _fits(lb, rid, x, y, 2, 2):
                _add_obj(lb, "remains", x, y, 2, 2, None, rng)
                break


def finish_house(lb, rng, start, remains, bedroom, others):
    lb.reserve_doors()
    furnish(lb, rng)
    add_windows(lb, rng, 0.5)
    if start:
        add_remains(lb, rng, others, 2)
    elif remains:
        add_remains(lb, rng, others, remains)
    free_loose(lb, rng)
    lb._bedroom = bedroom
    return lb


def add_second_room(lb, rng, tpl, rects, alt="schlafzimmer2"):
    """Zweites Zimmer neben dem Elternschlafzimmer: Kinderzimmer oder Schlafzimmer 2 (#82).
    Die Entscheidung trifft kids.pick_kids_rooms (auch vom OSM-Grundriss genutzt)."""
    x0, y0, x1, y1 = rects[0]
    kid = pick_kids_rooms(rng, [{"id": 0, "area_m2": (x1 - x0) * (y1 - y0) * TILE_M * TILE_M}],
                          KIDS_P[tpl])
    name, rtype, furn = room_def(bool(kid), rng, alt)
    return lb.add_room(name, rtype, rects, furn=furn)


def house_small(rng, start, remains):
    """Kleines EFH 9,5 x 10,5 m: Flur rechts, vier Raeume links."""
    w, h = T(9.5), T(11.25)
    lb = LB(w, h)
    lb.template = "efh_small"
    fw = T(1.5)
    fx0 = w - EW - fw
    wx = fx0 - IW
    xm = EW + T(3.75)
    yh = EW + T(5.25)
    lb.vwall(wx, EW, h - EW)
    lb.vwall(xm, EW, h - EW)
    lb.hwall(yh, EW, wx)
    ys = EW + T(2.5)           # Bad hinten (2,5 m tief), davor das zweite Zimmer (#82)
    lb.hwall(ys, xm + IW, wx)
    r_sl = lb.add_room("Schlafzimmer", "schlafzimmer", [(EW, EW, xm, yh)])
    lb.add_room("Bad", "bad", [(xm + IW, EW, wx, ys)])
    add_second_room(lb, rng, "efh_small", [(xm + IW, ys + IW, wx, yh)], "arbeitszimmer")
    r_wo = lb.add_room("Wohnzimmer", "wohnzimmer", [(EW, yh + IW, xm, h - EW)])
    r_ku = lb.add_room("Kueche", "kueche", [(xm + IW, yh + IW, wx, h - EW)])
    lb.add_room("Flur", "flur", [(fx0, EW, w - EW, h - EW)])
    lb.door_h(h - EW, fx0, w - EW, T(DIM["door_front"]), "front", rng, EW)
    di = lambda: rng.choice([3, 4])  # noqa: E731  (0,75 / 1,0 m)
    lb.door_v(wx, yh + IW + 1, h - EW - 1, di(), "interior", rng)
    lb.door_v(wx, EW + 1, ys - 1, di(), "interior", rng)
    lb.door_v(wx, ys + IW + 1, yh - 1, di(), "interior", rng)
    lb.door_h(yh, EW + 1, xm - 1, di(), "interior", rng)
    lb.door_v(xm, yh + IW + 1, h - EW - 1, di(), "interior", rng)
    return finish_house(lb, rng, start, remains, r_sl, [r_wo, r_ku])


def house_large(rng, start, remains):
    """Grosses EFH 11,5 x 13 m mit zwei Schlafzimmern, T-foermiger Flur."""
    w, h = T(11.5), T(13.0)
    lb = LB(w, h)
    lb.template = "efh_large"
    fh = T(1.5)
    yb = EW + T(5.0)           # Hinterkante hintere Raeume
    yc0 = yb + IW              # Flur oben
    yc1 = yc0 + fh
    yf = yc1 + IW              # vordere Raeume ab
    ex0 = EW + T(6.5) + IW     # Eingangsflur x
    ex1 = ex0 + fh
    lb.hwall(yb, EW, w - EW)
    lb.hwall(yc1, EW, ex0)
    lb.hwall(yc1, ex1, w - EW)
    x1 = EW + T(3.75)
    x2 = x1 + IW + T(2.75)
    lb.vwall(x1, EW, yb)
    lb.vwall(x2, EW, yb)
    lb.vwall(ex0 - IW, yf, h - EW)
    lb.vwall(ex1, yf, h - EW)
    r_s1 = lb.add_room("Schlafzimmer", "schlafzimmer", [(EW, EW, x1, yb)])
    lb.add_room("Bad", "bad", [(x1 + IW, EW, x2, yb)])
    add_second_room(lb, rng, "efh_large", [(x2 + IW, EW, w - EW, yb)])
    r_wo = lb.add_room("Wohnzimmer", "wohnzimmer", [(EW, yf, ex0 - IW, h - EW)])
    r_ku = lb.add_room("Kueche", "kueche", [(ex1 + IW, yf, w - EW, h - EW)])
    lb.add_room("Flur", "flur", [(EW, yc0, w - EW, yc1), (ex0, yc1, ex1, h - EW)])
    lb.door_h(h - EW, ex0, ex1, T(DIM["door_front"]), "front", rng, EW)
    di = lambda: rng.choice([3, 4])  # noqa: E731
    lb.door_h(yb, EW + 1, x1 - 1, di(), "interior", rng)
    lb.door_h(yb, x1 + IW + 1, x2 - 1, di(), "interior", rng)
    lb.door_h(yb, x2 + IW + 1, w - EW - 1, di(), "interior", rng)
    lb.door_v(ex0 - IW, yf + 1, h - EW - 1, di(), "interior", rng)
    lb.door_v(ex1, yf + 1, h - EW - 1, di(), "interior", rng)
    return finish_house(lb, rng, start, remains, r_s1, [r_wo, r_ku])


def house_narrow(rng, start, remains):
    """Doppelhaushaelfte 7,5 x 13,5 m: Flur an der Seite, Raeume gestapelt."""
    w, h = T(7.5), T(15.75)
    lb = LB(w, h)
    lb.template = "dhh"
    fw = T(1.25)
    fx1 = EW + fw
    wx = fx1
    rx = wx + IW
    y1 = EW + T(3.25)
    y2 = y1 + IW + T(2.5)
    y2b = y2 + IW + T(2.5)      # zweites Zimmer (Kinderzimmer oder Schlafzimmer 2, #82)
    y3 = y2b + IW + T(2.5)
    lb.vwall(wx, EW, h - EW)
    lb.hwall(y1, rx, w - EW)
    lb.hwall(y2, rx, w - EW)
    lb.hwall(y2b, rx, w - EW)
    lb.hwall(y3, rx, w - EW)
    r_sl = lb.add_room("Schlafzimmer", "schlafzimmer", [(rx, EW, w - EW, y1)])
    lb.add_room("Bad", "bad", [(rx, y1 + IW, w - EW, y2)])
    add_second_room(lb, rng, "dhh", [(rx, y2 + IW, w - EW, y2b)], "arbeitszimmer")
    r_ku = lb.add_room("Kueche", "kueche", [(rx, y2b + IW, w - EW, y3)])
    r_wo = lb.add_room("Wohnzimmer", "wohnzimmer", [(rx, y3 + IW, w - EW, h - EW)])
    lb.add_room("Flur", "flur", [(EW, EW, fx1, h - EW)])
    lb.door_h(h - EW, EW, fx1, T(DIM["door_front"]), "front", rng, EW)
    di = lambda: rng.choice([3, 4])  # noqa: E731
    lb.door_v(wx, EW + 1, y1 - 1, di(), "interior", rng)
    lb.door_v(wx, y1 + IW + 1, y2 - 1, di(), "interior", rng)
    lb.door_v(wx, y2 + IW + 1, y2b - 1, di(), "interior", rng)
    lb.door_v(wx, y2b + IW + 1, y3 - 1, di(), "interior", rng)
    lb.door_v(wx, y3 + IW + 1, h - EW - 1, di(), "interior", rng)
    return finish_house(lb, rng, start, remains, r_sl, [r_wo, r_ku])


HOUSES = {"efh_small": house_small, "efh_large": house_large, "dhh": house_narrow}
HOUSE_SIZE = {"efh_small": (T(9.5), T(11.25)), "efh_large": (T(11.5), T(13.0)),
              "dhh": (T(7.5), T(15.75))}


def build_garage(rng):
    gw, gh = 2 * EW + T(3.25), 2 * EW + T(6.0)
    lb = LB(gw, gh)
    lb.template = "garage"
    lb.add_room("Garage", "garage", [(EW, EW, gw - EW, gh - EW)])
    gate = T(DIM["door_garage"])
    lb.door_h(gh - EW, EW + 1, gw - EW - 1, gate, "gate", rng, EW)
    lb.reserve_doors()
    w, h = T(OBJ["car"][0]), T(OBJ["car"][1])
    x = rng.randint(EW + 2, gw - EW - w - 2)
    y = rng.randint(EW + 1, gh - EW - h - 1)
    _add_obj(lb, "car", x, y, w, h, "car", rng)
    add_windows(lb, rng, 0.3)
    return lb


def build_shop(rng, w, h, stype):
    lb = LB(w, h)
    lb.template = stype
    ld = T(3.0) if stype != "gas_station" else T(2.0)
    wy = EW + ld
    lb.hwall(wy, EW, w - EW)
    r_lager = lb.add_room("Lager", "lager", [(EW, EW, w - EW, wy)])
    r_sales = lb.add_room("Verkaufsraum", "verkaufsraum", [(EW, wy + IW, w - EW, h - EW)])
    big = stype == "supermarket"
    fw = T(2.0) if big else T(DIM["door_front"])
    lb.door_h(h - EW, EW + T(2.0), w - EW - T(2.0) - fw, fw, "front", rng, EW)
    lb.door_h(wy, EW + 1, w - EW - 1, 4, "interior", rng)
    lb.reserve_doors(T(1.25))
    shelf_tag, stock_tag = SHOP[stype]
    place_wall(lb, r_sales, "counter", rng)
    if stype == "bakery":
        place_wall(lb, r_sales, "oven", rng)
    if stype in ("supermarket", "bakery", "gas_station"):
        place_wall(lb, r_sales, "cooler", rng)
    if big:
        place_grid(lb, r_sales, "shelf", rng, shelf_tag, T(1.5), T(1.5), 2, T(2.0), T(3.5))
        for _ in range(3):
            place_wall(lb, r_sales, "shelf", rng, shelf_tag)
    else:
        place_grid(lb, r_sales, "shelf", rng, shelf_tag, T(1.5), T(1.5), 1, T(1.5), T(2.5), 1)
        for _ in range(2):
            place_wall(lb, r_sales, "shelf", rng, shelf_tag)
    for _ in range(rng.randint(2, 4)):
        place_free(lb, r_lager, "storage_crate", rng, T(0.75))
    for _ in range(2):
        place_wall(lb, r_lager, "storage_rack", rng, stock_tag)
    add_windows(lb, rng, 0.4)
    free_loose(lb, rng)
    return lb


def build_industrial(rng, w, h, itype):
    lb = LB(w, h)
    lb.template = itype
    ow, oh = T(5.0), T(4.0)
    left = rng.random() < 0.5
    if left:
        ox0, ox1 = EW, EW + ow
        vx = ox1
    else:
        ox1 = w - EW
        ox0 = ox1 - ow
        vx = ox0 - IW
    wy = h - EW - oh - IW
    hall_rects = [(EW, EW, w - EW, wy)]
    if left:
        hall_rects.append((vx + IW, wy, w - EW, h - EW))
    else:
        hall_rects.append((EW, wy, vx, h - EW))
    r_hall = lb.add_room("Halle", "halle", [(EW, EW, w - EW, h - EW)])
    lb.rooms[r_hall]["rects"] = hall_rects
    if left:
        lb.hwall(wy, ox0, ox1 + IW)
    else:
        lb.hwall(wy, vx, ox1)
    lb.vwall(vx, wy, h - EW)
    r_off = lb.add_room("Buero", "buero", [(ox0, wy + IW, ox1, h - EW)], override=True)
    lb.door_h(h - EW, ox0 + 1, ox1 - 1, T(DIM["door_front"]), "front", rng, EW)
    lb.door_v(vx, wy + IW + 1, h - EW - 1, 4, "interior", rng)
    gw = T(DIM["door_gate"])
    if left:
        lb.door_h(h - EW, vx + IW + T(2.0), w - EW - T(2.0), gw, "gate", rng, EW)
    else:
        lb.door_h(h - EW, EW + T(2.0), vx - T(2.0), gw, "gate", rng, EW)
    lb.reserve_doors(T(1.5))
    for _ in range(rng.randint(1, 2)):
        place_free(lb, r_off, "office_desk", rng, T(0.5))
    place_wall(lb, r_off, "office_cabinet", rng)
    if itype == "warehouse":
        place_grid(lb, r_hall, "high_rack", rng, None, T(2.0), T(2.0), 2, T(2.0), T(3.5))
        for _ in range(3):
            place_free(lb, r_hall, "storage_crate", rng, T(1.0))
    elif itype == "electronics_factory":
        place_grid(lb, r_hall, "parts_bin_rack", rng, None, T(2.0), T(2.0), 2, T(2.0), T(4.0), 1)
        for otype, cnt in IND[itype]:
            if otype in ("parts_bin_rack", "high_rack"):
                continue
            tag = "electronics_bench" if otype == "workbench" else None
            for _ in range(cnt):
                place_free(lb, r_hall, otype, rng, T(1.5), tag)
    else:
        for otype, cnt in IND[itype]:
            for _ in range(cnt):
                place_free(lb, r_hall, otype, rng, T(1.5))
    add_windows(lb, rng, 0.25)
    free_loose(lb, rng)
    return lb


# --------------------------------------------------------------------------- Welt

class World:
    def __init__(self, seed):
        self.seed = seed
        n = SIZE * SIZE
        self.ground = bytearray(n)       # Code 0 = grass
        self.struct = bytearray(n)
        self.claimed = bytearray(n)      # Strassen + Grundstuecke
        self.roads = []
        self.plots = []
        self.buildings = []
        self.rooms = []
        self.objects = []
        self.loose = []
        self.player_start = None
        self.start_building = None
        self.frames = []                 # gedrehte Grundstuecke (frames.py); leer = wie bisher
        self.player_start_frame = None
        self.levels = []                 # Stockwerke/Keller (levels.py, #83); leer = nur Ebene 0
        self.player_start_level = None
        self.meta = {}

    def add_object(self, otype, x, y, w, h, building=-1, room=-1, tag=None, contents=None,
                   blocks=None):
        oid = len(self.objects)
        self.objects.append({
            "id": oid, "type": otype, "x": x, "y": y, "w": w, "h": h,
            "blocks": OBJ[otype][2] if blocks is None else blocks,
            "building": building, "room": room, "loot_tag": tag, "contents": contents})
        return oid

    def set_struct_rect(self, x, y, w, h, code):
        rect_fill(self.struct, SIZE, x, y, w, h, code)

    def set_ground_rect(self, x, y, w, h, code):
        rect_fill(self.ground, SIZE, x, y, w, h, code)


# ---- Strassennetz (abstrakter Rahmen, danach ggf. transponiert)

def seg_foot(s):
    half = s["aw"] // 2 + s["wk"]
    if s["orient"] == "h":
        return (s["a0"] - half, s["c"] - half, s["a1"] + half, s["c"] + half)
    return (s["c"] - half, s["a0"] - half, s["c"] + half, s["a1"] + half)


def overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def make_seg(kind, orient, c, a0, a1, wk=None):
    main = kind == "main"
    if wk is None:
        wk = T(DIM["main_walk"] if main else DIM["side_walk"])
    return {"kind": kind, "orient": orient, "c": c, "a0": min(a0, a1), "a1": max(a0, a1),
            "aw": T(DIM["main_asphalt"] if main else DIM["side_asphalt"]) // 2 * 2, "wk": wk}


def corridor_ok(segs, rect, skip):
    for s in segs:
        if s in skip:
            continue
        if overlap(seg_foot(s), rect):
            return False
    return True


def build_network(rng):
    """Gewachsenes Strassennetz im abstrakten Rahmen (Hauptstrasse W->O)."""
    lat = T(24.0)
    segs = []
    main = []
    # Hauptstrasse mit 0-2 Knicken
    nj = rng.choice([0, 1, 1, 2])
    while True:
        xs = sorted(rng.sample(range(T(55), T(146), T(5)), nj)) if nj else []
        if all(b - a >= T(32) for a, b in zip(xs, xs[1:])):
            break
    ys = [T(rng.uniform(78, 122))]
    for _ in xs:
        for _try in range(20):
            d = T(rng.uniform(12, 26)) * rng.choice([-1, 1])
            if T(60) <= ys[-1] + d <= T(140):
                break
        else:
            d = -T(15) if ys[-1] > T(100) else T(15)
        ys.append(ys[-1] + d)
    bx = [0] + xs + [SIZE]
    for k in range(len(bx) - 1):
        s = make_seg("main", "h", ys[k], bx[k], bx[k + 1])
        main.append(s)
        segs.append(s)
    for k, x in enumerate(xs):
        segs.append(make_seg("main", "v", x, ys[k], ys[k + 1]))
    ind_edge = rng.choice("NESW")
    cx = T(rng.uniform(70, 130))

    def main_at(x):
        for s in main:
            if s["a0"] <= x <= s["a1"]:
                return s
        return main[-1]

    def far_x_ok(x, par):
        return x - par["a0"] >= T(14) and par["a1"] - x >= T(14)

    side = []   # {"seg","parent","dir","end"}

    def add_side(par, x, dirn, length, kind="side", edge_gap=T(12)):
        """Stichstrasse senkrecht von par (Hauptstrasse) bei x. dirn -1 = N, +1 = S."""
        c0 = par["c"]
        foot = par["aw"] // 2 + par["wk"]
        y_edge = c0 + dirn * foot
        y_end = c0 + dirn * length
        y_end = max(edge_gap, min(SIZE - edge_gap, y_end))
        if abs(y_end - c0) < T(30):
            return None
        lo, hi = (y_end - T(10), y_edge) if dirn < 0 else (y_edge, y_end + T(10))
        if not corridor_ok(segs, (x - lat, lo, x + lat, hi), [par]):
            return None
        wk = rng.choice([0, T(DIM["side_walk"]), T(DIM["side_walk"])]) if kind == "side" else None
        sg = make_seg(kind, "v", x, c0, y_end, wk)
        segs.append(sg)
        rec = {"seg": sg, "par": par, "dir": dirn, "end": y_end, "x": x, "loop": False}
        side.append(rec)
        return rec

    # Industriezufahrt
    ind_streets = []
    if ind_edge in "EW":
        x = T(28) if ind_edge == "W" else SIZE - T(28)
        par = main_at(x)
        for dirn in (-1, 1):
            r = add_side(par, x, dirn, T(rng.uniform(55, 75)), "ind")
            if r:
                ind_streets.append(r)
    else:
        for _try in range(30):
            x = T(rng.uniform(60, 140))
            par = main_at(x)
            if not far_x_ok(x, par):
                continue
            dirn = -1 if ind_edge == "N" else 1
            gap = T(14)
            end = gap if dirn < 0 else SIZE - gap
            r = add_side(par, x, dirn, abs(par["c"] - end), "ind", gap)
            if r:
                ind_streets.append(r)
                s2 = make_seg("ind", "h", r["end"], max(T(6), x - T(45)), min(SIZE - T(6), x + T(45)))
                segs.append(s2)
                break
    # Wohnstrassen
    want = rng.randint(6, 9)
    for _try in range(60):
        if len([r for r in side if r["seg"]["kind"] == "side"]) >= want:
            break
        par = rng.choice(main)
        x = rng.randint(par["a0"] + T(14), par["a1"] - T(14)) if par["a1"] - par["a0"] > T(28) \
            else None
        if x is None:
            continue
        add_side(par, x, rng.choice([-1, 1]), T(rng.uniform(35, 90)))
    # Schleifen (zwei benachbarte Stichstrassen verbinden)
    sides = [r for r in side if r["seg"]["kind"] == "side"]
    groups = {}
    for r in sides:
        groups.setdefault((id(r["par"]), r["dir"]), []).append(r)
    loops = 0
    for key in sorted(groups, key=lambda k: (k[1], min(r["x"] for r in groups[k]))):
        lst = sorted(groups[key], key=lambda r: r["x"])
        for a, b in zip(lst, lst[1:]):
            if a["loop"] or b["loop"] or not (T(40) <= b["x"] - a["x"] <= T(95)):
                continue
            if rng.random() > 0.55:
                continue
            d = a["dir"]
            common = max(a["end"], b["end"]) if d < 0 else min(a["end"], b["end"])
            conn = make_seg("side_w", "h", common, a["x"], b["x"])
            rect = (a["x"] + T(8), common - T(8), b["x"] - T(8), common + T(8))
            if not corridor_ok(segs, rect, [a["seg"], b["seg"]]):
                continue
            for r in (a, b):
                r["end"] = common
                r["seg"]["a1" if d > 0 else "a0"] = common
                r["loop"] = True
            segs.append(conn)
            loops += 1
    circles = []
    for r in sides:
        if not r["loop"]:
            circles.append((r["x"], r["end"]))
    # Zweigstrassen (kurze Wendehammer-Stichstrassen)
    for r in sides:
        sg = r["seg"]
        ln = sg["a1"] - sg["a0"]
        if r["loop"] or ln < T(58) or rng.random() > 0.5:
            continue
        yb = sg["a0"] + int(ln * rng.uniform(0.45, 0.65)) if r["dir"] > 0 else \
            sg["a1"] - int(ln * rng.uniform(0.45, 0.65))
        dx = rng.choice([-1, 1])
        length = T(rng.uniform(30, 42))
        foot = sg["aw"] // 2 + sg["wk"]
        x_edge = r["x"] + dx * foot
        x_end = r["x"] + dx * length
        if not (T(12) <= x_end <= SIZE - T(12)):
            continue
        x_far = x_end + dx * T(10)
        if not corridor_ok(segs, (min(x_edge, x_far), yb - lat, max(x_edge, x_far), yb + lat),
                           [sg]):
            continue
        br = make_seg("side", "h", yb, r["x"], x_end)
        segs.append(br)
        circles.append((x_end, yb, "h"))
    circ = []
    for c in circles:
        circ.append({"x": c[0], "y": c[1]})
    # Industrie-/Pufferbereiche und Gewerbefenster (abstrakt)
    ind_w = T(55)
    buf_w = T(12)
    region = {"E": (SIZE - ind_w, 0, SIZE, SIZE), "W": (0, 0, ind_w, SIZE),
              "N": (0, 0, SIZE, ind_w), "S": (0, SIZE - ind_w, SIZE, SIZE)}[ind_edge]
    buffer = {"E": (SIZE - ind_w - buf_w, 0, SIZE - ind_w, SIZE), "W": (ind_w, 0, ind_w + buf_w, SIZE),
              "N": (0, ind_w, SIZE, ind_w + buf_w), "S": (0, SIZE - ind_w - buf_w, SIZE, SIZE - ind_w)}[ind_edge]
    com = (cx - T(55), 0, cx + T(55), SIZE)
    net = {"segs": segs, "circles": circ, "ind": region, "buf": buffer, "com": com,
           "loops": loops, "jogs": nj, "edge": ind_edge, "cx": cx, "n_side": len(sides)}
    return net


def transpose_net(net):
    for s in net["segs"]:
        s["orient"] = "v" if s["orient"] == "h" else "h"
    for c in net["circles"]:
        c["x"], c["y"] = c["y"], c["x"]
    for k in ("ind", "buf", "com"):
        a = net[k]
        net[k] = (a[1], a[0], a[3], a[2])
    net["edge"] = {"N": "W", "S": "E", "E": "S", "W": "N"}[net["edge"]]


def paint_network(world, net):
    sw = []
    asph = []
    for s in net["segs"]:
        f = seg_foot(s)
        wk = s["wk"]
        a = (f[0] + wk, f[1] + wk, f[2] - wk, f[3] - wk)
        sw.append(f)
        asph.append(a)
        world.roads.append({"kind": s["kind"], "orient": s["orient"], "c": s["c"], "a0": s["a0"],
                            "a1": s["a1"], "width": s["aw"], "walk": wk})
    r_a = T(DIM["turn_radius"])
    r_w = r_a + T(DIM["turn_walk"])
    for c in net["circles"]:
        world.roads.append({"kind": "turning_circle", "x": c["x"], "y": c["y"], "r": r_a})
    for (rects, code, circ_r) in ((sw, G["sidewalk"], r_w), (asph, G["asphalt"], r_a)):
        for (x0, y0, x1, y1) in rects:
            x0, y0, x1, y1 = max(0, x0), max(0, y0), min(SIZE, x1), min(SIZE, y1)
            if x1 > x0 and y1 > y0:
                world.set_ground_rect(x0, y0, x1 - x0, y1 - y0, code)
                rect_fill(world.claimed, SIZE, x0, y0, x1 - x0, y1 - y0, 1)
        for c in net["circles"]:
            for y in range(max(0, c["y"] - circ_r), min(SIZE, c["y"] + circ_r + 1)):
                for x in range(max(0, c["x"] - circ_r), min(SIZE, c["x"] + circ_r + 1)):
                    if (x - c["x"]) ** 2 + (y - c["y"]) ** 2 <= circ_r * circ_r:
                        world.ground[y * SIZE + x] = code
                        world.claimed[y * SIZE + x] = 1


# ---- Grundstuecke

def plot_xy(p, u, d):
    """Lokale Grundstueckskoordinaten (u entlang der Strasse, d = Abstand zur Strasse) -> Welt."""
    f = p["facing"]
    if f == "S":
        return p["x"] + u, p["y"] + p["h"] - 1 - d
    if f == "N":
        return p["x"] + u, p["y"] + d
    if f == "E":
        return p["x"] + p["w"] - 1 - d, p["y"] + u
    return p["x"] + d, p["y"] + u


def in_rect(pt, r):
    return r[0] <= pt[0] < r[2] and r[1] <= pt[1] < r[3]


class Lots:
    def __init__(self, world, net, rng):
        self.w, self.net, self.rng = world, net, rng
        self.shop_q = ["supermarket", "gas_station", "pharmacy", "bakery", "electronics_shop"]
        rng.shuffle(self.shop_q)
        self.ind_q = ["electronics_factory", "metal_works", "car_repair", "warehouse"]
        rng.shuffle(self.ind_q)

    def zone(self, pt, kind):
        net = self.net
        if in_rect(pt, net["ind"]):
            return "ind"
        if in_rect(pt, net["buf"]):
            return "skip"
        if kind == "main" and in_rect(pt, net["com"]):
            return "com"
        return "res"

    def spec(self, zone):
        rng = self.rng
        if zone == "com":
            t = self.shop_q[0] if self.shop_q else rng.choice(["kiosk", "hardware", "flower_shop"])
            if t == "supermarket":
                return {"zone": zone, "type": t, "lw": T(30), "ld": T(26), "ld_min": T(23)}
            if t == "gas_station":
                return {"zone": zone, "type": t, "lw": T(26), "ld": T(22), "ld_min": T(19.5)}
            return {"zone": zone, "type": t, "lw": T(rng.uniform(19, 23)), "ld": T(21), "ld_min": T(18)}
        if zone == "ind":
            t = self.ind_q[0] if self.ind_q else rng.choice(
                ["electronics_factory", "metal_works", "car_repair", "warehouse"])
            return {"zone": zone, "type": t, "lw": T(rng.uniform(28, 34)), "ld": T(21), "ld_min": T(18)}
        if rng.random() < 0.10:
            return {"zone": "park", "type": "park", "lw": T(rng.uniform(34, 44)),
                    "ld": T(rng.uniform(24, 30)), "ld_min": T(16)}
        tpl = rng.choice(sorted(HOUSES))
        hw, hd = HOUSE_SIZE[tpl]
        gk = rng.choice(["garage", "carport", "none", "none"])
        m1, m2 = T(rng.uniform(2.5, 4.5)), T(rng.uniform(2.5, 4.5))
        gw = {"garage": T(3.25) + 2 * EW, "carport": T(3.5), "none": 0}[gk]
        gap = T(1.0) if gk != "none" else 0
        setback = T(rng.uniform(4.0, 6.0))
        garden = T(rng.uniform(5.0, 8.0))
        side = rng.choice(["L", "R"])
        return {"zone": "res", "type": "house", "tpl": tpl, "garage": gk, "m1": m1,
                "gw": gw, "gap": gap, "side": side, "setback": setback,
                "lw": m1 + m2 + hw + gw + gap, "ld": min(T(32), setback + hd + garden),
                "ld_min": setback + hd + T(3.0),
                "mirror": rng.random() < 0.5}

    def commit(self, sp):
        if sp["zone"] == "com" and self.shop_q:
            self.shop_q.pop(0)
        if sp["zone"] == "ind" and self.ind_q:
            self.ind_q.pop(0)

    def run(self):
        world, rng = self.w, self.rng
        for s in sorted(self.net["segs"], key=lambda s: (s["kind"] != "main", s["kind"],
                                                         s["c"], s["a0"])):
            half = s["aw"] // 2 + s["wk"]
            for side in (0, 1):
                u = max(0, s["a0"] - half)
                end = min(SIZE, s["a1"] + half)
                sp = None
                while u < end:
                    ptu = u + T(11)
                    pt = (ptu, s["c"]) if s["orient"] == "h" else (s["c"], ptu)
                    zone = self.zone(pt, s["kind"])
                    if zone == "skip":
                        u += T(4)
                        continue
                    if sp is None or sp["zone"] != zone and not (zone == "res" and
                                                                sp["zone"] == "park"):
                        sp = self.spec(zone)
                    lw = sp["lw"]
                    fit = None
                    if zone == "res" and u + lw > end + T(2.0):   # Grundstueck ragt ueber das Strassenende hinaus
                        u += T(1.5)             # (#82: Tuer waere ohne Strassenanschluss)
                        continue
                    for ld in range(sp["ld"], sp["ld_min"] - 1, -T(2.0)):
                        if s["orient"] == "h":
                            y = s["c"] - half - ld if side == 0 else s["c"] + half
                            rect = (u, y, lw, ld)
                            facing = "S" if side == 0 else "N"
                        else:
                            x = s["c"] - half - ld if side == 0 else s["c"] + half
                            rect = (x, u, ld, lw)
                            facing = "E" if side == 0 else "W"
                        x, y, rw, rh = rect
                        if x >= 0 and y >= 0 and x + rw <= SIZE and y + rh <= SIZE and \
                                rect_free(world.claimed, SIZE, x, y, rw, rh):
                            fit = ld
                            break
                    if fit is not None:
                        sp["ld"] = fit
                        rect_fill(world.claimed, SIZE, x, y, rw, rh, 1)
                        p = dict(sp)
                        p.update({"id": len(world.plots), "x": x, "y": y, "w": rw, "h": rh,
                                  "facing": facing})
                        world.plots.append(p)
                        self.commit(sp)
                        sp = None
                        u += lw + (T(rng.uniform(0, 2)) if zone == "res" else 0)
                        if zone == "res" and rng.random() < 0.06:
                            u += T(rng.uniform(6, 12))
                    else:
                        u += T(1.5)


# --------------------------------------------------------------------------- Stempeln

def tr_rect(mp, x, y, w, h):
    a = mp(x, y)
    b = mp(x + w - 1, y + h - 1)
    x0, x1 = min(a[0], b[0]), max(a[0], b[0])
    y0, y1 = min(a[1], b[1]), max(a[1], b[1])
    return x0, y0, x1 - x0 + 1, y1 - y0 + 1


def stamp(world, lb, mp, plot, btype, start=False):
    bid = len(world.buildings)
    gid = []
    for r in lb.rooms:
        gid.append(len(world.rooms))
        world.rooms.append({"id": len(world.rooms), "building": bid, "name": r["name"],
                            "type": r["type"], "rects": []})
    xs, ys = [], []
    for ly in range(lb.h):
        for lx in range(lb.w):
            x, y = mp(lx, ly)
            i = y * SIZE + x
            world.ground[i] = G["floor"]
            world.struct[i] = lb.struct[ly * lb.w + lx]
            xs.append(x)
            ys.append(y)
    for rid, r in enumerate(lb.rooms):
        for (x0, y0, x1, y1) in r["rects"]:
            world.rooms[gid[rid]]["rects"].append(list(tr_rect(mp, x0, y0, x1 - x0, y1 - y0)))
    for o in lb.objs:
        x, y, w, h = tr_rect(mp, o["x"], o["y"], o["w"], o["h"])
        r = lb.room[o["y"] * lb.w + o["x"]]
        world.add_object(o["type"], x, y, w, h, bid, gid[r] if r >= 0 else -1, o["loot_tag"],
                         o["contents"], o["blocks"])
    for x, y, items in lb.loose:
        wx, wy = mp(x, y)
        world.loose.append({"x": wx, "y": wy, "items": items})
    if start:
        # Spielerstart: erreichbarer 2x2-Anker im Schlafzimmer
        clear = local_clear(lb)
        fx, fy, fw, fh, _k = lb.doors[0]
        seen = nav.reach(clear, lb.w, lb.h, nav.anchors_touching(clear, lb.w, lb.h, (fx, fy, fw, fh)))
        rid = lb._bedroom
        cand = [i for i in range(lb.w * lb.h) if seen[i] and anchor_in_room(lb, i) == rid]
        i = world_rng(world).choice(cand)
        ly, lx = divmod(i, lb.w)
        world.player_start = list(tr_rect(mp, lx, ly, FIG, FIG)[:2])
        world.start_building = bid
    doors = [list(tr_rect(mp, x, y, w, h)) + [k] for (x, y, w, h, k) in lb.doors]
    world.buildings.append({
        "id": bid, "type": btype, "name": NAMES[btype], "template": lb.template,
        "plot": plot["id"] if plot else -1,
        "rect": [min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1],
        "facing": plot["facing"] if plot else "", "front_door": doors[0][:4], "doors": doors,
        "windows": lb.windows, "rooms": gid, "start": start})
    return bid


def world_rng(world):
    return world._rng


def make_mp(plot, ou, setback, bw, bh, mirror=False):
    def mp(lx, ly):
        if mirror:
            lx = bw - 1 - lx
        return plot_xy(plot, ou + lx, setback + (bh - 1 - ly))
    return mp


def fence_ring(world, plot, th, code, lw, ld, gaps):
    """Zaun/Hecke an der Grundstuecksgrenze; gaps: Liste (u0, u1) in der Strassenseite."""
    for u in range(lw):
        for d in range(ld):
            edge = d < th or d >= ld - th or u < th or u >= lw - th
            if not edge:
                continue
            if d < th and any(a <= u < b for a, b in gaps):
                continue
            x, y = plot_xy(plot, u, d)
            i = y * SIZE + x
            if world.ground[i] == G["grass"] and world.struct[i] == 0:
                world.struct[i] = code


def ground_all(world, x, y, w, h, code):
    row = bytes([code]) * w
    return all(world.ground[yy * SIZE + x:yy * SIZE + x + w] == row for yy in range(y, y + h))


def lot_ground(world, plot, code):
    world.set_ground_rect(plot["x"], plot["y"], plot["w"], plot["h"], code)


def lot_dims(plot):
    return (plot["w"], plot["h"]) if plot["facing"] in "NS" else (plot["h"], plot["w"])


def place_tree(world, x, y):
    if x < 0 or y < 0 or x + 2 > SIZE or y + 2 > SIZE:
        return False
    for yy in (y, y + 1):
        for xx in (x, x + 1):
            i = yy * SIZE + xx
            if world.struct[i] or world.ground[i] not in (G["grass"], G["park_grass"], G["buffer"]):
                return False
    world.set_struct_rect(x, y, 2, 2, S_TREE)
    return True


def build_residential(world, plot, rng, start, remains):
    lw, ld = lot_dims(plot)
    tpl, gk = plot["tpl"], plot["garage"]
    hw, hd = HOUSE_SIZE[tpl]
    s = plot["setback"]
    gw, gap = plot["gw"], plot["gap"]
    m1 = plot["m1"]
    if gk == "none":
        ou, gu = m1, None
    elif plot["side"] == "L":
        gu, ou = m1, m1 + gw + gap
    else:
        ou, gu = m1, m1 + hw + gap
    lb = valid_build(HOUSES[tpl], rng, start, remains)
    mirror = plot["mirror"]
    mp = make_mp(plot, ou, s, hw, hd, mirror)
    fd = lb.doors[0]
    fx = (hw - 1 - (fd[0] + fd[2] - 1)) if mirror else fd[0]
    door_u = ou + fx
    gaps = []
    th = (T(DIM["hedge"]) if rng.random() < 0.4 else T(DIM["fence"]))
    pw = T(DIM["path"])
    for d in range(0, s):
        for u in range(door_u, door_u + pw):
            x, y = plot_xy(plot, u, d)
            world.ground[y * SIZE + x] = G["path"]
    gaps.append((door_u - 1, door_u + pw + 1))
    if gk != "none":
        dw = gw if gk == "carport" else T(3.25)
        du0 = gu + (0 if gk == "carport" else EW)
        for d in range(0, s):
            for u in range(du0, du0 + dw):
                x, y = plot_xy(plot, u, d)
                world.ground[y * SIZE + x] = G["driveway"]
        gaps.append((du0, du0 + dw))
        if gk == "garage":
            glb = valid_build(lambda r: build_garage(r), rng)
            gm = make_mp(plot, gu, s, glb.w, glb.h, False)
            stamp(world, glb, gm, plot, "garage")
        else:
            ch = T(6.0)
            for d in range(s, s + ch):
                for u in range(gu, gu + gw):
                    x, y = plot_xy(plot, u, d)
                    world.ground[y * SIZE + x] = G["carport"]
            for (pu, pd) in ((gu, s), (gu + gw - 2, s), (gu, s + ch - 2), (gu + gw - 2, s + ch - 2)):
                xa, ya, wa, ha = tr_rect(lambda a, b: plot_xy(plot, a, b), pu, pd, 2, 2)
                world.set_struct_rect(xa, ya, wa, ha, S_POST)
            cw, chh = T(OBJ["car"][0]), T(OBJ["car"][1])
            xa, ya, wa, ha = tr_rect(lambda a, b: plot_xy(plot, a, b), gu + (gw - cw) // 2,
                                     s + (ch - chh) // 2, cw, chh)
            world.add_object("car", xa, ya, wa, ha, -1, -1, "car", gen_contents("car", rng))
    fence_ring(world, plot, th, S_HEDGE if th > 1 else S_FENCE, lw, ld, gaps)
    stamp(world, lb, mp, plot, "house", start)
    # Baeume, dann Gartenhaus
    bx0, bx1 = min(ou, gu if gu is not None else ou) - T(1.5), \
        max(ou + hw, (gu + gw) if gu is not None else 0) + T(1.5)
    by1 = s + hd + T(1.5)
    for _ in range(rng.randint(2, 4)):
        for _try in range(12):
            u = rng.randint(th + 1, lw - th - 3)
            d = rng.randint(th + 1, ld - th - 3)
            if bx0 <= u <= bx1 and d <= by1:
                continue
            ta = tr_rect(lambda a, b: plot_xy(plot, a, b), u, d, 2, 2)
            if place_tree(world, ta[0], ta[1]):
                break
    if ld - by1 > T(5.5) and rng.random() < 0.6:
        su = rng.randint(T(1.5), lw - T(4.0))
        sd = rng.randint(by1, ld - T(4.5))
        sw_, sh_ = T(OBJ["shed"][0]), T(OBJ["shed"][1])
        xa, ya, wa, ha = tr_rect(lambda a, b: plot_xy(plot, a, b), su, sd, sw_, sh_)
        if rect_free(world.struct, SIZE, xa, ya, wa, ha) and ground_all(
                world, xa, ya, wa, ha, G["grass"]):
            world.add_object("shed", xa, ya, wa, ha, -1, -1, "garden_shed",
                             gen_contents("garden_shed", rng))


def build_shop_plot(world, plot, rng):
    lw, ld = lot_dims(plot)
    t = plot["type"]
    lot_ground(world, plot, G["lot"])
    if t == "gas_station":
        w, h, s = T(10.0), T(8.0), T(11.0)
    elif t == "supermarket":
        w, h, s = T(22.0), T(14.0), T(5.0)
    else:
        w, h, s = T(rng.uniform(11, 13)), T(rng.uniform(10, 11)), T(4.0)
    ou = (lw - w) // 2
    lb = valid_build(build_shop, rng, w, h, t)
    mp = make_mp(plot, ou, s, w, h)
    stamp(world, lb, mp, plot, t)
    if t == "gas_station":
        cu = ou + lb.doors[0][0]
        cw = T(14.0)
        cu0 = max(T(1.0), min(lw - cw - T(1.0), cu - cw // 2))
        ch = T(5.0)
        for d in range(T(2.5), T(2.5) + ch):
            for u in range(cu0, cu0 + cw):
                x, y = plot_xy(plot, u, d)
                world.ground[y * SIZE + x] = G["canopy"]
        for k in range(3):
            u = cu0 + T(2.0) + k * T(4.5)
            xa, ya, wa, ha = tr_rect(lambda a, b: plot_xy(plot, a, b), u, T(2.5) + ch // 2 - T(0.6),
                                     T(0.6), T(1.2))
            world.add_object("fuel_pump", xa, ya, wa, ha)


def build_industrial_plot(world, plot, rng):
    lw, ld = lot_dims(plot)
    lot_ground(world, plot, G["lot"])
    w, h = min(lw - T(6.0), T(26.0)), min(ld - T(7.0), T(14.0))
    ou = (lw - w) // 2
    lb = valid_build(build_industrial, rng, w, h, plot["type"])
    mp = make_mp(plot, ou, T(5.0), w, h)
    fence_ring_sides(world, plot, T(DIM["fence"]), S_FENCE, lw, ld)
    stamp(world, lb, mp, plot, plot["type"])


def fence_ring_sides(world, plot, th, code, lw, ld):
    for u in range(lw):
        for d in range(ld):
            if d >= ld - th or u < th or u >= lw - th:
                x, y = plot_xy(plot, u, d)
                world.struct[y * SIZE + x] = code


def build_park(world, plot, rng):
    x0, y0, w, h = plot["x"], plot["y"], plot["w"], plot["h"]
    lot_ground(world, plot, G["park_grass"])
    pw = T(1.5)
    my, mx = y0 + h // 2, x0 + w // 2
    for yy in range(my, my + pw):
        world.ground[yy * SIZE + x0:yy * SIZE + x0 + w] = bytes([G["path"]]) * w
    for yy in range(y0, y0 + h):
        world.ground[yy * SIZE + mx:yy * SIZE + mx + pw] = bytes([G["path"]]) * pw
    for y in range(y0 + 2, y0 + h - 4, 6):
        for x in range(x0 + 2, x0 + w - 4, 6):
            if rng.random() < 0.3:
                place_tree(world, x + rng.randint(0, 3), y + rng.randint(0, 3))
    for _ in range(3):
        for _try in range(30):
            bw, bh = T(OBJ["bench"][0]), T(OBJ["bench"][1])
            x, y = rng.randint(x0 + 2, x0 + w - bw - 2), rng.randint(y0 + 2, y0 + h - bh - 2)
            if rect_free(world.struct, SIZE, x, y, bw, bh) and \
                    ground_all(world, x, y, bw, bh, G["park_grass"]):
                world.add_object("bench", x, y, bw, bh)
                break


def scatter_trees(world, rng):
    buf = world.meta["buf_rect"]
    for y in range(0, SIZE - 2, 6):
        for x in range(0, SIZE - 2, 6):
            i = y * SIZE + x
            if world.claimed[i] or world.ground[i] != G["grass"]:
                continue
            inbuf = in_rect((x, y), buf)
            if inbuf:
                world.ground[i] = G["buffer"]
            if rng.random() < (0.30 if inbuf else 0.05):
                place_tree(world, x + rng.randint(0, 3), y + rng.randint(0, 3))
    # Puffer-Boden
    bx0, by0, bx1, by1 = buf
    for y in range(by0, by1):
        for x in range(bx0, bx1):
            i = y * SIZE + x
            if not world.claimed[i] and world.ground[i] == G["grass"]:
                world.ground[i] = G["buffer"]


# --------------------------------------------------------------------------- Export

def enc(arr):
    return base64.b64encode(bytes(arr)).decode("ascii")


def export(world):
    data = {
        "seed": world.seed, "tile_m": TILE_M, "width": SIZE, "height": SIZE,
        "legend": {"ground": list(GROUND), "struct": list(STRUCT)},
        "encoding": "base64, ein Byte pro Kachel, zeilenweise (y*width+x), Code = Index in legend",
        "ground": enc(world.ground), "struct": enc(world.struct),
        "roads": world.roads, "network": world.meta["network"],
        "plots": world.plots, "buildings": world.buildings, "rooms": world.rooms,
        "objects": world.objects,
        "loose_items": sorted(world.loose, key=lambda e: (e["y"], e["x"])),
        "player_start": world.player_start, "start_building": world.start_building,
    }
    if world.frames:        # nur bei gedrehtem Grundstueck; ohne Frames bleibt der Export unveraendert
        from . import frames
        data["legend"]["struct"] = frames.struct_names()
        data["frames"] = [frames.export_frame(f) for f in world.frames]
        data["player_start_frame"] = world.player_start_frame
    if world.levels:        # Stockwerke/Keller (#83): Ebenen != 0, Ebene 0 liegt in den Rastern oben
        data["levels"] = world.levels
        if world.player_start_level is not None:
            data["player_start_level"] = world.player_start_level
    return data


def _attempt(seed, rng, rotate_deg=0.0):
    world = World(seed)
    world._rng = rng
    net = build_network(rng)
    if rng.random() < 0.5:
        transpose_net(net)
        transposed = True
    else:
        transposed = False
    paint_network(world, net)
    world.meta["buf_rect"] = net["buf"]
    Lots(world, net, rng).run()
    plots = world.plots
    com = [p for p in plots if p["zone"] == "com"]
    ind = [p for p in plots if p["zone"] == "ind"]
    res = [p for p in plots if p["zone"] == "res"]
    parks = [p for p in plots if p["zone"] == "park"]
    if len({p["type"] for p in com} & {"supermarket", "gas_station", "pharmacy", "bakery",
                                       "electronics_shop"}) < 5:
        return None
    if len({p["type"] for p in ind}) < 3 or not parks or len(res) < 8:
        return None
    if len({p["tpl"] for p in res}) < 3:
        return None
    m = T(DIM["start_margin"]) + T(6)
    starts = [p for p in res if p["x"] >= m and p["y"] >= m and p["x"] + p["w"] <= SIZE - m
              and p["y"] + p["h"] <= SIZE - m]
    if not starts:
        return None
    start = rng.choice(starts)
    if rotate_deg:
        from . import frames
        fit = [p for p in starts if frames.plan(p, rotate_deg, world.ground, SIZE,
                                                 (G["sidewalk"], G["asphalt"])) is not None]
        if not fit:
            return None
        if start not in fit:
            start = fit[0]
    cx, cy = start["x"] + start["w"] / 2, start["y"] + start["h"] / 2
    others = sorted([p for p in res if p is not start],
                    key=lambda p: ((p["x"] + p["w"] / 2 - cx) ** 2 +
                                   (p["y"] + p["h"] / 2 - cy) ** 2, p["id"]))
    remains = {p["id"]: rng.randint(1, 2) for p in others[:4]}
    for p in plots:
        z = p["zone"]
        if z == "park":
            build_park(world, p, rng)
        elif z == "res":
            if rotate_deg and p is start:
                from . import frames
                frames.build_start_frame(world, p, rng, remains.get(p["id"], 0), rotate_deg)
            else:
                build_residential(world, p, rng, p is start, remains.get(p["id"], 0))
        elif z == "com":
            build_shop_plot(world, p, rng)
        else:
            build_industrial_plot(world, p, rng)
    scatter_trees(world, rng)
    if world.frames:
        from . import frames
        if not frames.finalize(world, SIZE, (G["sidewalk"], G["asphalt"])):
            return None
    from . import levels
    levels.add_levels(world, seed)
    n_dead = sum(1 for r in world.roads if r["kind"] == "turning_circle")
    if n_dead < 1:
        return None
    world.meta["network"] = {
        "transposed": transposed, "main_jogs": net["jogs"], "side_streets": net["n_side"],
        "loops": net["loops"], "turning_circles": n_dead, "industrial_edge": net["edge"],
        "commercial_center": net["cx"],
        "segments": len(net["segs"]),
    }
    return world


def generate(seed, rotate_start_deg=0.0):
    """rotate_start_deg: Starthaus-Grundstueck um diesen Winkel gedreht (eigener Frame, #76);
    0 = Export byte-identisch wie vor #76."""
    rng = random.Random(seed)
    for _ in range(400):
        world = _attempt(seed, rng, float(rotate_start_deg))
        if world is not None:
            return export(world)
    raise RuntimeError("Welt nicht erzeugbar")


def dumps(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
