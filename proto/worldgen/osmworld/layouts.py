"""Parametrische Innenraeume fuer beliebige Rechtecke (#81).

Die festen Vorlagen des Generators (``house_small`` ...) gelten nur fuer ihre Groesse. Hier
entstehen Grundrisse aus (w, h) in Kacheln: Wohnhaus/oeffentliches Gebaeude per Flur-Raster
(``corridor_rooms``), Garage, Halle; Laeden und Betriebe nutzen die Generator-Builder, die schon
beliebige Groessen koennen, mit Rueckfall auf eine Halle. L/T/U-Formen: je Rechteck ein Teil-
Grundriss, ``compose`` setzt sie zusammen und verbindet sie mit Innentueren.

Zuordnung der Raumtypen: **ausschliesslich** ``assign_rooms`` (eigene Funktion, damit sie
unabhaengig von den Raster-/Wandbauteilen erweitert werden kann, z. B. um Kinderzimmer).
Konvention wie im Generator: Rueckseite ly=0, Strassenseite ly=h-1, Haustuer unten.
"""
from __future__ import annotations

from .. import generator as g
from .. import kids as KIDS
from .. import nav
from ..data import OBJ
from ..generator import (EW, IW, LB, S_DOOR, S_NONE, S_WALL, S_WIN, T, add_windows, lb_valid,
                         place_free, place_wall)


class LayoutError(ValueError):
    pass


FW = T(1.5)            # Flurbreite
FW_NARROW = T(1.25)
RMIN_W = T(2.6)        # Mindestbreite eines Raums neben dem Flur
RMIN_N = T(2.2)
RMIN_D = 8             # Mindesttiefe gestapelter Raeume (2 m)


# --------------------------------------------------------------------------- Raumtypen

ROOM_NAMES = {"wohnzimmer": "Wohnzimmer", "schlafzimmer": "Schlafzimmer", "kueche": "Kueche",
              "bad": "Bad", "arbeitszimmer": "Arbeitszimmer", "flur": "Flur", "buero": "Raum"}


TILE_M2 = 0.25 * 0.25      # Flaeche einer Rasterzelle in m2


def assign_rooms(descs, kind, rng, start=False):
    """Raumtypen fuer die Raeume neben dem Flur. ``descs``: [{"rid", "area", "side"}].
    Rueckgabe: {rid: (name, rtype, furn_key)}. Nur diese Funktion kennt die Rollen
    (Wohnzimmer, Schlafzimmer, Kueche, Bad ...); die Wand-/Tuerlogik bleibt davon unberuehrt."""
    n = len(descs)
    order = sorted(descs, key=lambda d: (-d["area"], d["rid"]))
    if kind == "public":
        return {d["rid"]: (f"Raum {i + 1}", "buero", "buero") for i, d in enumerate(order)}
    first = ["wohnzimmer", "schlafzimmer", "kueche"]
    cycle = ["schlafzimmer", "arbeitszimmer", "wohnzimmer", "kueche", "bad", "schlafzimmer"]
    pool = list(order)
    role = {}
    if n >= 4:
        role[pool.pop()["rid"]] = "bad"                 # kleinster Raum = Bad
    for i, d in enumerate(pool):
        role[d["rid"]] = first[i] if i < len(first) else cycle[(i - len(first)) % len(cycle)]
    out, count = {}, {}
    for d in sorted(descs, key=lambda d: d["rid"]):     # stabile Benennung nach Raum-ID
        r = role[d["rid"]]
        count[r] = count.get(r, 0) + 1
        k = count[r]
        out[d["rid"]] = (ROOM_NAMES[r] + (f" {k}" if k > 1 else ""), r,
                         "schlafzimmer2" if (r == "schlafzimmer" and k > 1) else r)
    # Kinderzimmer (#82): zusaetzliche Schlafraeume und Arbeitszimmer sind Kandidaten; dieselbe
    # Regel wie im Generator (worldgen/kids.py). Das erste Schlafzimmer bleibt das Elternzimmer.
    first_bed = next((d["rid"] for d in sorted(descs, key=lambda d: d["rid"])
                      if role[d["rid"]] == "schlafzimmer"), None)
    cands = [{"id": d["rid"], "area_m2": d["area"] * TILE_M2}
             for d in sorted(descs, key=lambda d: d["rid"])
             if role[d["rid"]] in ("schlafzimmer", "arbeitszimmer") and d["rid"] != first_bed]
    for rid in KIDS.pick_kids_rooms(rng, cands):
        out[rid] = KIDS.room_def(True, rng)
    return out


def apply_assignment(lb, assignment):
    for rid, (name, rtype, furn) in assignment.items():
        lb.rooms[rid]["name"] = name
        lb.rooms[rid]["type"] = rtype
        lb.furn_key[rid] = furn


# --------------------------------------------------------------------------- Flur-Raster

def _stack_count(ih):
    n = max(1, min(4, int(round(ih / T(3.6)))))
    while n > 1 and (ih - (n - 1) * IW) // n < RMIN_D:
        n -= 1
    return n


def _bay(lb, rng, x0, x1, y0, y1, fw, descs, door_range=None):
    """Senkrechter Flur mit Raeumen links/rechts im Feld [x0,x1) x [y0,y1). Legt Waende, Raeume
    (Platzhalter-Typ) und Tueren zum Flur an; gibt (flur_x0, flur_x1) zurueck."""
    iw, ih = x1 - x0, y1 - y0
    if iw >= 2 * RMIN_W + fw + 2 * IW:
        span = iw - fw - 2 * IW
        lw = int(round(rng.uniform(0.38, 0.62) * span))
        lw = max(RMIN_W, min(span - RMIN_W, lw))
        if door_range:                      # Flur ueber der freien Aussenkante (L/T/U)
            lo = max(RMIN_W, door_range[0] - x0 - IW)
            hi = min(span - RMIN_W, door_range[1] - fw - x0 - IW)
            if lo <= hi:
                lw = max(lo, min(hi, lw))
        cx0 = x0 + lw + IW
        regions = [(x0, x0 + lw, "L"), (cx0 + fw + IW, x1, "R")]
    elif iw >= fw + IW + RMIN_N:
        left = rng.random() < 0.5
        if door_range:
            fits_l = door_range[0] <= x0 and x0 + fw <= door_range[1]
            fits_r = door_range[0] <= x1 - fw and x1 <= door_range[1]
            if fits_l != fits_r:
                left = fits_l
        if left:
            cx0 = x0
            regions = [(x0 + fw + IW, x1, "R")]
        else:
            cx0 = x1 - fw
            regions = [(x0, x1 - fw - IW, "L")]
    else:
        raise LayoutError("zu schmal")
    di = lambda: rng.choice([3, 4])  # noqa: E731
    for (rx0, rx1, side) in regions:
        wx = rx1 if side == "L" else rx0 - IW
        lb.vwall(wx, y0, y1)
        n = _stack_count(ih)
        rd = (ih - (n - 1) * IW) // n
        for k in range(n):
            ya = y0 + k * (rd + IW)
            yb = ya + rd if k < n - 1 else y1
            if k < n - 1:
                lb.hwall(yb, rx0, rx1)
            rid = lb.add_room("Raum", "buero", [(rx0, ya, rx1, yb)])
            descs.append({"rid": rid, "area": (rx1 - rx0) * (yb - ya), "side": side})
            lb.door_v(wx, ya + 1, yb - 1, di(), "interior", rng)
    return cx0, cx0 + fw


def corridor_rooms(lb, rng, kind, door_range=None):
    """Flur-Raster in ein leeres LB (nur Aussenwaende): Raeume mit Platzhalter-Typ, Flur,
    Haustuer unten. Rueckgabe: (descs, flur_rid)."""
    w, h = lb.w, lb.h
    ix0, iy0, ix1, iy1 = EW, EW, w - EW, h - EW
    iw, ih = ix1 - ix0, iy1 - iy0
    fw = FW if iw >= T(6.0) else FW_NARROW
    descs = []
    if iw > T(17.0) and ih >= T(7.0) + fw:
        nb = max(2, min(5, int(round(iw / T(8.5)))))
        hy = iy1 - fw                                   # Querflur unten
        wy = hy - IW
        lb.hwall(wy, ix0, ix1)
        bw = (iw - (nb - 1) * IW) // nb
        flur_rects = [(ix0, hy, ix1, iy1)]
        for i in range(nb):
            bx0 = ix0 + i * (bw + IW)
            bx1 = bx0 + bw if i < nb - 1 else ix1
            if i < nb - 1:
                lb.vwall(bx1, iy0, wy)
            c0, c1 = _bay(lb, rng, bx0, bx1, iy0, wy, fw, descs)
            flur_rects.append((c0, iy0, c1, wy))
            lb.door_h(wy, c0, c1, 4, "interior", rng)
        flur = lb.add_room("Flur", "flur", flur_rects)
        lb.door_h(h - EW, ix0 + T(1.0), ix1 - T(1.0) - 4, 4, "front", rng, EW) \
            if False else lb.door_h(h - EW, ix0 + 1, ix1 - 1, 4, "front", rng, EW)
    else:
        if ih < RMIN_D + 2:
            raise LayoutError("zu flach")
        c0, c1 = _bay(lb, rng, ix0, ix1, iy0, iy1, fw, descs, door_range)
        flur = lb.add_room("Flur", "flur", [(c0, iy0, c1, iy1)])
        lb.door_h(h - EW, c0, c1, 4, "front", rng, EW)
    lb.doors.sort(key=lambda d: d[4] != "front")        # Haustuer = doors[0] (Vertrag des Generators)
    return descs, flur


def residential(rng, w, h, tpl, start, remains, door_range=None):
    lb = LB(w, h)
    lb.template = tpl
    descs, flur = corridor_rooms(lb, rng, "house", door_range)
    apply_assignment(lb, assign_rooms(descs, "house", rng, start))
    byt = {}
    for rid, r in enumerate(lb.rooms):
        byt.setdefault(r["type"], []).append(rid)
    bed = (byt.get("schlafzimmer") or byt.get("wohnzimmer") or [flur])[0]
    others = (byt.get("wohnzimmer", []) + byt.get("kueche", [])) or [flur]
    return g.finish_house(lb, rng, start, remains, bed, others)


def public(rng, w, h, tpl="public", door_range=None):
    lb = LB(w, h)
    lb.template = tpl
    descs, flur = corridor_rooms(lb, rng, "public", door_range)
    apply_assignment(lb, assign_rooms(descs, "public", rng))
    lb.reserve_doors()
    for d in descs:
        place_free(lb, d["rid"], "office_desk", rng, T(0.5))
        place_wall(lb, d["rid"], "office_cabinet", rng)
    add_windows(lb, rng, 0.45)
    g.free_loose(lb, rng)
    lb._bedroom = None
    return lb


# --------------------------------------------------------------------------- weitere Typen

def _door_span(xa, xb, width, door_range):
    """Start-x-Bereich [xa, xb-width] der Tuer, auf ``door_range`` (OSM-Eingang) eingeengt."""
    if door_range:
        lo, hi = max(xa, door_range[0]), min(xb, door_range[1])
        if hi - lo >= width:
            return lo, hi
    return xa, xb


def hall(rng, w, h, name="Halle", rtype="halle", tpl="hall", furn=None, door_range=None):
    """Ein Raum, Tuer unten (Rueckfall und Basis fuer Garage/Kirche)."""
    lb = LB(w, h)
    lb.template = tpl
    if w - 2 * EW < 4 + 2 or h - 2 * EW < 6:
        raise LayoutError("zu klein")
    lb.add_room(name, rtype, [(EW, EW, w - EW, h - EW)])
    dw = min(T(DIMS_DOOR), w - 2 * EW - 2)
    xa, xb = _door_span(EW + 1, w - EW - 1, dw, door_range)
    lb.door_h(h - EW, xa, xb, dw, "front", rng, EW)
    lb.reserve_doors()
    if furn:
        furn(lb, rng)
    add_windows(lb, rng, 0.3)
    lb._bedroom = None
    return lb


DIMS_DOOR = 1.0


def garage(rng, w, h):
    iw, ih = w - 2 * EW, h - 2 * EW
    if iw < 6 or ih < 8:
        raise LayoutError("zu klein")
    lb = LB(w, h)
    lb.template = "garage"
    lb.add_room("Garage", "garage", [(EW, EW, w - EW, h - EW)])
    n = max(1, min(4, int(round(iw / T(3.2)))))
    cell = iw // n
    gate = max(4, min(T(2.5), cell - 3, cell - 2))
    for k in range(n):
        x0 = EW + k * cell
        lb.door_h(h - EW, x0 + 1, x0 + cell - 1, gate, "gate", rng, EW)
    lb.reserve_doors()
    cw, ch = T(OBJ["car"][0]), T(OBJ["car"][1])
    for k in range(n):
        x0 = EW + k * cell
        if cell >= cw + 4 and ih >= ch + 4 and rng.random() < 0.7:
            x = x0 + (cell - cw) // 2
            y = EW + 2
            if g._fits(lb, 0, x, y, cw, ch):
                g._add_obj(lb, "car", x, y, cw, ch, "car", rng)
    add_windows(lb, rng, 0.2)
    lb._bedroom = None
    return lb


def shed(rng, w, h, name="Schuppen", door_range=None):
    """Rueckfall fuer alles Kleine (Schuppen, Huetten, kleine Garagen): ein offener Raum mit einer
    Tuer unten, ohne Moebel. Minimum: 1 m x 1 m Innenflaeche."""
    iw, ih = w - 2 * EW, h - 2 * EW
    if iw < 4 or ih < 4:
        raise LayoutError("zu klein")
    lb = LB(w, h)
    lb.template = "garage"
    lb.add_room(name, "garage", [(EW, EW, w - EW, h - EW)])
    dw = max(2, min(T(1.0), iw - 2))
    xa, xb = _door_span(EW + 1, w - EW - 1, dw, door_range)
    lb.door_h(h - EW, xa, xb, dw, "front", rng, EW)
    lb.reserve_doors()
    if iw >= T(2.5) and ih >= T(2.5):
        try:
            add_windows(lb, rng, 0.2)
        except (ValueError, IndexError):
            pass
    lb._bedroom = None
    return lb


def shop_fallback(rng, w, h, stype):
    from ..data import SHOP

    def furn(lb, r):
        tag = SHOP[stype][0]
        place_wall(lb, 0, "counter", r)
        for _ in range(3):
            place_wall(lb, 0, "shelf", r, tag)
        g.free_loose(lb, r)
    return hall(rng, w, h, "Verkaufsraum", "verkaufsraum", stype, furn)


EXTRA_NAMES = {"chemist": "Drogerie", "pharmacy": "Apotheke", "bakery": "Backshop",
               "pastry": "Backshop", "hairdresser": "Friseur", "florist": "Blumenladen",
               "kiosk": "Kiosk", "newsagent": "Zeitschriften", "tobacco": "Tabakwaren",
               "convenience": "Kiosk", "beverages": "Getraenkemarkt", "alcohol": "Getraenkemarkt",
               "electronics": "Elektro", "mobile_phone": "Handyshop", "butcher": "Metzgerei",
               "greengrocer": "Obst und Gemuese"}


def extra_areas(poi_tags_list, main_type, limit=2):
    """Weitere Laeden im selben Gebaeude (z. B. Drogerie, Friseur) -> [(Name, Laden-Typ)], je Name
    hoechstens ein Bereich, stabil sortiert (deterministisch)."""
    from . import classify
    out, seen = [], set()
    for t in poi_tags_list or ():
        st, _u = classify.poi_type(t)
        if st is None or st not in g.SHOP or st == main_type:
            continue
        key = t.get("shop") or t.get("amenity") or st
        name = EXTRA_NAMES.get(key, "Laden")
        if (name, st) in seen:
            continue
        seen.add((name, st))
        out.append((name, st))
    return sorted(out)[:limit]


def _shop_furnish(lb, rng, rid, stype):
    tag = g.SHOP[stype][0]
    place_wall(lb, rid, "counter", rng)
    for _ in range(3):
        place_wall(lb, rid, "shelf", rng, tag)
    place_free(lb, rid, "shelf", rng, T(0.75), tag)


def _stock_furnish(lb, rng):
    """Anbau eines Grossmarkts: Lagerhalle mit Kisten und Regalen (Katalog-Tag ``*_stock``)."""
    for _ in range(rng.randint(2, 4)):
        place_free(lb, 0, "storage_crate", rng, T(0.75))
    for _ in range(3):
        place_wall(lb, 0, "storage_rack", rng, g.SHOP["supermarket"][1])


def supermarket_big(rng, w, h, extras=None, door_range=None):
    """Grosser Supermarkt (#105). Rueckseite: Lager, ggf. weitere Laeden des Gebaeudes als eigene
    Bereiche, Personalraum. Mitte: Verkaufsraum mit Kuehlregalen an der Rueckwand, Regalgaengen
    (Trockensortiment) und Kuehltruhen/Tiefkuehlung an den Waenden. Vorn: Kassenzone vor der
    Eingangstuer. Unten rechts: Anlieferung mit Ladetor (zweites Portal). Behaelter tragen die
    Katalog-Tags (supermarket_shelf, cooler, cash_register, *_stock)."""
    iw, ih = w - 2 * EW, h - 2 * EW
    if iw < T(16.0) or ih < T(12.0):
        raise LayoutError("zu klein fuer Grossmarkt")
    lb = LB(w, h)
    lb.template = "supermarket"
    x0, x1, y0, y1 = EW, w - EW, EW, h - EW
    bd = max(T(5.0), min(T(7.0), ih // 4))          # Tiefe des Rueckstreifens
    wy = y0 + bd
    lb.hwall(wy, x0, x1)
    # ---- Rueckstreifen: Lager | Zusatzlaeden | Personalraum
    sw = T(6.0)
    sx = x1 - sw - IW
    lb.vwall(sx, y0, wy)
    extras = list(extras or [])
    ew = T(9.0)
    while extras and (sx - x0) - len(extras) * (ew + IW) < T(6.0):
        extras.pop()
    ex_rooms = []
    xc = sx
    for (name, st) in reversed(extras):
        xs = xc - ew
        lb.vwall(xs - IW, y0, wy)
        ex_rooms.append((name, st, xs, xc))
        xc = xs - IW
    lager_x1 = xc
    r_lager = lb.add_room("Lager", "lager", [(x0, y0, lager_x1, wy)])
    exr = [(lb.add_room(name, "verkaufsraum", [(xs, y0, xe, wy)]), st, xs, xe)
           for (name, st, xs, xe) in ex_rooms]
    r_staff = lb.add_room("Personalraum", "buero", [(sx + IW, y0, x1, wy)])
    # ---- Anlieferung unten rechts (nur bei genug Breite)
    dock = iw >= T(26.0) and ih >= T(16.0)
    dkw, dkd = T(8.0), T(5.0)
    xd = yd = 0
    if dock:
        xd, yd = x1 - dkw, y1 - dkd
        lb.hwall(yd - IW, xd - IW, x1)
        lb.vwall(xd - IW, yd - IW, y1)
        sales_rects = [(x0, wy + IW, x1, yd - IW), (x0, yd - IW, xd - IW, y1)]
    else:
        sales_rects = [(x0, wy + IW, x1, y1)]
    r_sales = lb.add_room("Verkaufsraum", "verkaufsraum", sales_rects)
    r_dock = lb.add_room("Anlieferung", "lager", [(xd, yd, x1, y1)]) if dock else None
    # ---- Tueren: Haupteingang unten (Glastuer), Ladetor, innen
    fw = T(2.5)
    lim = (xd - IW if dock else x1) - 1
    fa, fb = _door_span(x0 + T(2.0), lim - T(1.0), fw, door_range)
    lb.door_h(y1, fa, fb, fw, "front", rng, EW)
    if dock:
        lb.door_h(y1, xd + 1, x1 - 1, T(2.5), "gate", rng, EW)
        lb.door_v(xd - IW, yd + 1, y1 - 1, 4, "interior", rng)
    lb.door_h(wy, x0 + 1, lager_x1 - 1, T(2.0), "interior", rng)         # Lager <-> Verkaufsraum
    for (rid, _st, xs, xe) in exr:
        lb.door_h(wy, xs + 1, xe - 1, 4, "interior", rng)
    lb.door_v(sx, y0 + 1, wy - 1, 4, "interior", rng)                    # Lager <-> Personalraum
    lb.reserve_doors(T(1.25))
    shelf_tag, stock_tag = g.SHOP["supermarket"]
    # ---- Kuehlregale an der Rueckwand des Verkaufsraums (Luecke alle drei Einheiten)
    cw_, ch_ = T(OBJ["cooler"][0]), T(OBJ["cooler"][1])
    x, k = x0 + T(1.0), 0
    while x + cw_ <= x1 - T(1.0):
        if g._fits(lb, r_sales, x, wy + IW, cw_, ch_):
            g._add_obj(lb, "cooler", x, wy + IW, cw_, ch_, "cooler", rng)
        k += 1
        x += cw_ + (T(1.5) if k % 3 == 0 else 0)
    # ---- Regalgaenge (Trockensortiment, Getraenke, Konserven, Drogerie ...)
    g.place_grid(lb, r_sales, "shelf", rng, shelf_tag, T(2.5), T(1.6), 3, T(2.0), T(8.0))
    # ---- Kassenzone vor dem Eingang
    kw, kh = T(OBJ["counter"][0]), T(OBJ["counter"][1])
    ky = y1 - T(5.5)
    kx = x0 + T(1.0)
    nk = 0
    while kx + kw <= (xd - IW if dock else x1) - T(1.0) and nk < 6:
        if g._fits(lb, r_sales, kx, ky, kw, kh):
            g._add_obj(lb, "counter", kx, ky, kw, kh, "cash_register", rng)
            nk += 1
        kx += kw + T(3.0)
    if nk == 0:
        place_wall(lb, r_sales, "counter", rng)
    for _ in range(3):
        place_wall(lb, r_sales, "cooler", rng)                           # Tiefkuehltruhen
    for _ in range(2):
        place_wall(lb, r_sales, "shelf", rng, shelf_tag)
    # ---- Zusatzlaeden, Lager, Anlieferung, Personalraum
    for (rid, st, _xs, _xe) in exr:
        _shop_furnish(lb, rng, rid, st)
    for _ in range(rng.randint(3, 5)):
        place_free(lb, r_lager, "storage_crate", rng, T(0.75))
    for _ in range(4):
        place_wall(lb, r_lager, "storage_rack", rng, stock_tag)
    place_free(lb, r_lager, "high_rack", rng, T(1.0), "pallet_rack")
    if r_dock is not None:
        for _ in range(2):
            place_free(lb, r_dock, "storage_crate", rng, T(0.5))
    place_free(lb, r_staff, "office_desk", rng, T(0.5))
    place_wall(lb, r_staff, "office_cabinet", rng)
    place_wall(lb, r_staff, "fridge", rng)
    add_windows(lb, rng, 0.4)
    g.free_loose(lb, rng)
    lb._bedroom = None
    return lb


def shop(rng, w, h, stype, extras=None, door_range=None):
    if stype == "supermarket" and w >= T(18.0) and h >= T(14.0):      # Grossmarkt (#105)
        try:
            return _valid(supermarket_big, rng, w, h, extras, door_range)
        except (ValueError, RuntimeError, IndexError):
            pass
    if w >= T(7.5) and h >= T(7.0):
        try:
            return _valid(g.build_shop, rng, w, h, stype)
        except (ValueError, RuntimeError, IndexError):
            pass
    return shop_fallback(rng, w, h, stype)


def industrial(rng, w, h, itype):
    if w >= T(10.0) and h >= T(9.0):
        try:
            return _valid(g.build_industrial, rng, w, h, itype)
        except (ValueError, RuntimeError, IndexError):
            pass
    return hall(rng, w, h, "Halle", "halle", itype)


def build_rect(rng, btype, tpl, w, h, start=False, remains=0, door_range=None, extras=None):
    """Innenraum fuer ein Rechteck (w, h in Kacheln). LayoutError, wenn nichts passt."""
    if btype == "house":
        return _valid(residential, rng, w, h, tpl, start, remains, door_range)
    if btype == "shed":
        return _valid(shed, rng, w, h, "Schuppen", door_range)
    if btype == "garage":
        try:
            return _valid(garage, rng, w, h)
        except (LayoutError, ValueError):
            return _valid(shed, rng, w, h, "Garage")
    if btype == "public":
        return _valid(public, rng, w, h, "public", door_range)
    if btype in g.SHOP:
        return shop(rng, w, h, btype, extras, door_range)
    if btype in g.IND:
        return industrial(rng, w, h, btype)
    return _valid(hall, rng, w, h, "Halle", "halle", "hall", None, door_range)


def valid_relaxed(lb):
    """Gelockerte Pruefung (grosse Raeume): jeder Raum hat einen erreichbaren Anker und jedes
    Objekt mit Inhalt ist von einem erreichbaren Anker aus beruehrbar; Resttaschen sind erlaubt."""
    clear = g.local_clear(lb)
    x, y, dw, dh, _k = lb.doors[0]
    starts = nav.anchors_touching(clear, lb.w, lb.h, (x, y, dw, dh))
    if not starts:
        return False
    seen = nav.reach(clear, lb.w, lb.h, starts)
    have = set()
    for i in range(lb.w * lb.h):
        if seen[i]:
            r = g.anchor_in_room(lb, i)
            if r >= 0:
                have.add(r)
    if len(have) != len(lb.rooms):
        return False
    for o in lb.objs:
        if o.get("loot_tag") and not any(seen[ay * lb.w + ax] for (ax, ay) in
                                         nav.anchors_touching(clear, lb.w, lb.h,
                                                              (o["x"] - 1, o["y"] - 1,
                                                               o["w"] + 2, o["h"] + 2))):
            return False
    return True


def _valid(builder, rng, *args):
    """Strikt (alle Raum-Anker erreichbar) mit bis zu 40 Versuchen, danach gelockert."""
    for _ in range(40):
        lb = builder(rng, *args)
        if lb_valid(lb):
            return lb
    for _ in range(80):
        lb = builder(rng, *args)
        if valid_relaxed(lb):
            return lb
    raise LayoutError("Layout nicht erzeugbar")


# --------------------------------------------------------------------------- L/T/U

def exposed_below(rects, i):
    """Anzahl Spalten der Unterkante von Rechteck i, unter denen kein anderes Rechteck liegt."""
    x, y, rw, rh = rects[i]
    yy = y + rh
    n = 0
    for xx in range(x, x + rw):
        if not any(o[0] <= xx < o[0] + o[2] and o[1] <= yy < o[1] + o[3]
                   for j, o in enumerate(rects) if j != i):
            n += 1
    return n


def pick_main(rects):
    """Teilrechteck mit der Haustuer: gross und mit freier Unterkante."""
    best = None
    for i, r in enumerate(rects):
        ex = exposed_below(rects, i)
        key = (ex >= 8, r[2] * r[3] if ex >= 8 else ex, -i)
        if best is None or key > best[0]:
            best = (key, i)
    return best[1]


def _borders(a, b):
    """Gemeinsame Kante zweier Rechtecke: ('v', x_links, y0, y1) oder ('h', y_oben, x0, x1)."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    if ax + aw == bx or bx + bw == ax:
        y0, y1 = max(ay, by), min(ay + ah, by + bh)
        if y1 - y0 > 0:
            return ("v", min(ax + aw, bx + bw) if ax + aw == bx else bx + bw, y0, y1,
                    a if ax + aw == bx else b, b if ax + aw == bx else a)
    if ay + ah == by or by + bh == ay:
        x0, x1 = max(ax, bx), min(ax + aw, bx + bw)
        if x1 - x0 > 0:
            return ("h", ay + ah if ay + ah == by else by + bh, x0, x1,
                    a if ay + ah == by else b, b if ay + ah == by else a)
    return None


def compose(rects, subs, main_i, W, H):
    """Teil-Grundrisse an ihre Rechtecke setzen und mit Innentueren verbinden. None bei Misserfolg."""
    lb = LB(W, H)
    lb.struct = bytearray(W * H)
    lb.template = subs[main_i].template
    lb.windows = 0
    order = [main_i] + [i for i in range(len(rects)) if i != main_i]
    for i in order:
        sub, (ox, oy, rw, rh) = subs[i], rects[i]
        rid0 = len(lb.rooms)
        doors = list(sub.doors)
        if i != main_i:                       # Annex: keine eigene Aussentuer
            fx, fy, fw_, fh_, _k = doors[0]
            for yy in range(fy, fy + fh_):
                for xx in range(fx, fx + fw_):
                    sub.struct[yy * sub.w + xx] = S_WALL
            doors = doors[1:]
        for y in range(rh):
            a = (oy + y) * W + ox
            lb.struct[a:a + rw] = sub.struct[y * rw:(y + 1) * rw]
            lb.occ[a:a + rw] = sub.occ[y * rw:(y + 1) * rw]
            lb.blk[a:a + rw] = sub.blk[y * rw:(y + 1) * rw]
            lb.resv[a:a + rw] = sub.resv[y * rw:(y + 1) * rw]
            for x in range(rw):
                r = sub.room[y * rw + x]
                lb.room[a + x] = -1 if r < 0 else r + rid0
        for k, r in enumerate(sub.rooms):
            lb.rooms.append({"name": r["name"], "type": r["type"],
                             "rects": [(x0 + ox, y0 + oy, x1 + ox, y1 + oy)
                                       for (x0, y0, x1, y1) in r["rects"]]})
            lb.furn_key[rid0 + k] = sub.furn_key.get(k, r["type"])
        for (x, y, dw, dh, kind) in doors:
            lb.doors.append((x + ox, y + oy, dw, dh, kind))
        for o in sub.objs:
            o2 = dict(o)
            o2["x"] += ox
            o2["y"] += oy
            lb.objs.append(o2)
        for (x, y, items) in sub.loose:
            lb.loose.append((x + ox, y + oy, items))
        lb.windows += sub.windows
        if i == main_i:
            lb._bedroom = getattr(sub, "_bedroom", None)
    # Fenster zur Nachbar-Flaeche entfernen
    inside = [(x, y, x + rw, y + rh) for (x, y, rw, rh) in rects]

    def in_other(px, py, own):
        for j, (x0, y0, x1, y1) in enumerate(inside):
            if j != own and x0 <= px < x1 and y0 <= py < y1:
                return True
        return False
    own_of = {}
    for j, (x0, y0, x1, y1) in enumerate(inside):
        for yy in range(y0, y1):
            for xx in range(x0, x1):
                own_of[(xx, yy)] = j
    for y in range(H):
        for x in range(W):
            if lb.struct[y * W + x] == S_WIN:
                own = own_of.get((x, y), -1)
                if any(in_other(x + dx, y + dy, own) for dx, dy in
                       ((3, 0), (-3, 0), (0, 3), (0, -3))):
                    lb.struct[y * W + x] = S_WALL
    # Verbindungen (Spannbaum ab main)
    conn = {main_i}
    while len(conn) < len(rects):
        made = False
        for j in range(len(rects)):
            if j in conn:
                continue
            for i in sorted(conn):
                if _connect(lb, rects[i], rects[j], W):
                    conn.add(j)
                    made = True
                    break
            if made:
                break
        if not made:
            return None
    return lb


def _flur_score(lb, x, y):
    r = lb.room[y * lb.w + x]
    return 2 if (r >= 0 and lb.rooms[r]["type"] == "flur") else 0


DW = 5      # Breite der Verbindungstuer (> Wandstaerke 4: Richtung bleibt eindeutig)


def _connect(lb, a, b, W):
    br = _borders(a, b)
    if br is None:
        return False
    kind, c, lo, hi, first, second = br
    th = 2 * EW
    best = None
    if kind == "v":
        xl, xr = c - EW - 1, c + EW          # Innenkacheln links/rechts der doppelten Wand
        for y0 in range(lo + EW + 1, hi - EW - 1 - DW + 1):
            ok = all(lb.room[(y0 + k) * W + xl] >= 0 and lb.room[(y0 + k) * W + xr] >= 0 and
                     not lb.blk[(y0 + k) * W + xl] and not lb.blk[(y0 + k) * W + xr]
                     for k in range(DW))
            if ok:
                sc = _flur_score(lb, xl, y0) + _flur_score(lb, xr, y0)
                if best is None or sc > best[0]:
                    best = (sc, y0)
        if best:
            lb._door(c - EW, best[1], th, DW, "interior")
            return True
    else:
        yt, yb = c - EW - 1, c + EW
        for x0 in range(lo + EW + 1, hi - EW - 1 - DW + 1):
            ok = all(lb.room[yt * W + x0 + k] >= 0 and lb.room[yb * W + x0 + k] >= 0 and
                     not lb.blk[yt * W + x0 + k] and not lb.blk[yb * W + x0 + k]
                     for k in range(DW))
            if ok:
                sc = _flur_score(lb, x0, yt) + _flur_score(lb, x0, yb)
                if best is None or sc > best[0]:
                    best = (sc, x0)
        if best:
            lb._door(best[1], c - EW, DW, th, "interior")
            return True
    return False


def front_door_exposed(lb, rects):
    """Liegt die Haustuer ueber einer freien Aussenkante (kein anderes Rechteck davor)?"""
    x, y, dw, dh, _k = lb.doors[0]
    yy = y + dh
    return not any(o[0] <= xx < o[0] + o[2] and o[1] <= yy < o[1] + o[3]
                   for xx in range(x, x + dw) for o in rects)


def exposed_range(rects, i):
    """Laengster zusammenhaengender Bereich (lokale x) der Unterkante von Rechteck i ohne Nachbar davor."""
    x, y, rw, rh = rects[i]
    yy = y + rh
    best, cur = None, None
    for xx in range(x, x + rw + 1):
        free = xx < x + rw and not any(o[0] <= xx < o[0] + o[2] and o[1] <= yy < o[1] + o[3]
                                       for j, o in enumerate(rects) if j != i)
        if free and cur is None:
            cur = xx
        if not free and cur is not None:
            if best is None or xx - cur > best[1] - best[0]:
                best = (cur, xx)
            cur = None
    return None if best is None else (best[0] - x, best[1] - x)


def build_composite(rng, btype, tpl, rects, W, H, start=False, remains=0, extras=None,
                    attempts=40):
    """Mehrere Rechtecke (L/T/U). Haustuer im ``pick_main``-Teil. LayoutError bei Misserfolg."""
    main = pick_main(rects)
    for attempt in range(attempts):
        subs = []
        for i, (x, y, rw, rh) in enumerate(rects):
            try:
                sub = build_rect(rng, btype, tpl, rw, rh, start and i == main,
                                 remains if i == main else 0,
                                 exposed_range(rects, i) if i == main else None,
                                 extras if i == main else None)
            except LayoutError:
                if i == main:
                    raise
                sub = _valid(hall, rng, rw, rh)         # zu kleiner Anbau: einfacher Raum
            if i != main and btype == "supermarket":
                sub = _valid(hall, rng, rw, rh, "Lager", "lager", "supermarket", _stock_furnish)
            subs.append(sub)
        lb = compose(rects, subs, main, W, H)
        if lb is None or not front_door_exposed(lb, [r for j, r in enumerate(rects) if j != main]):
            continue
        if lb_valid(lb) or (attempt >= attempts // 2 and valid_relaxed(lb)):
            return lb
    raise LayoutError("L-Form nicht erzeugbar")
