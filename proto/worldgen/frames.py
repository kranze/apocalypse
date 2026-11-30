"""Gedrehte Grundstuecke ("Frames", #76).

Ein Frame ist ein eigenes, achsenparalleles Kachelraster (Boden, Struktur, Raeume, Objekte) fuer
ein Grundstueck, das als Ganzes um ``angle`` Grad gedreht in der Welt steht. Das globale
0,25-m-Raster bleibt aussen unveraendert; unter dem Frame blockiert eine Footprint-Maske
(Struktur-Code ``frame``). Frame und Welt sind nur ueber **Portale** verbunden: je Oeffnung im
Rand des Frames (Zaunluecke, Einfahrt) ein Paar ``{local: Anker im Frame, world: Anker draussen}``.

Die Portale werden hier einmal berechnet (feste Rundung) und exportiert; Python (Sim) und
TypeScript (Client) rechnen die Transformation fuer Wegfindung/Position nicht nach, sondern
springen zwischen den exportierten Ankern. Die Transformation Lokal <-> Welt (fuer Darstellung und
Trefferpruefung) ist trotzdem hier und im Client identisch definiert:

    welt = origin + R(angle) * lokal      (Kachel-Koordinaten, Gleitkomma, Ecken-Koordinaten)
    R(angle) = [[cos, -sin], [sin, cos]]  (y zeigt nach unten: positiver Winkel = im Uhrzeigersinn)

Alle Kachel-Koordinaten (Raeume, Objekte, Tueren, Gebaeude, Figur) eines Frames sind lokal.
"""
from __future__ import annotations

import base64
import math

from . import nav
from .data import STRUCT

FRAME_STRUCT = "frame"            # Struktur-Code der Footprint-Maske (nur im globalen Raster)
MARGIN = 6                        # Mindestabstand Haus -> Frame-Rand je Seite (1,5 m)
EDGE_TILES = 1                    # Abstand zum Strassenrand des Grundstuecks (Kacheln)
LAT = 6                           # so weit darf der Frame seitlich ueber das Grundstueck ragen
REAR = 6                          # ... und nach hinten
MAX_HOP = 8                       # Kacheln: groesster Abstand Frame-Anker -> Welt-Anker


def rot_cs(angle_deg):
    a = math.radians(angle_deg)
    return round(math.cos(a), 12), round(math.sin(a), 12)


def to_world(fr, lx, ly):
    """Lokale Ecken-Koordinate (Kacheln, float) -> Welt-Koordinate."""
    c, s = rot_cs(fr["angle"])
    ox, oy = fr["origin"]
    return ox + c * lx - s * ly, oy + s * lx + c * ly


def to_local(fr, wx, wy):
    c, s = rot_cs(fr["angle"])
    dx, dy = wx - fr["origin"][0], wy - fr["origin"][1]
    return c * dx + s * dy, -s * dx + c * dy


def struct_names():
    return list(STRUCT) + [FRAME_STRUCT]


# --------------------------------------------------------------------------- Planung

def _extent(w, h, angle):
    c, s = abs(math.cos(math.radians(angle))), abs(math.sin(math.radians(angle)))
    return w * c + h * s, w * s + h * c          # Ausdehnung in Welt-x, Welt-y


def _center_for(plot, ex, ey):
    """Mittelpunkt der gedrehten Bounding-Box: seitlich mittig im Grundstueck, die Strassenseite
    bleibt innerhalb des Grundstuecks, nach hinten darf sie ein Stueck ueberstehen."""
    x0, y0, w, h = plot["x"], plot["y"], plot["w"], plot["h"]
    f = plot["facing"]
    cx, cy = x0 + w / 2.0, y0 + h / 2.0
    if f == "S":
        cy = y0 + h - EDGE_TILES - ey / 2.0
    elif f == "N":
        cy = y0 + EDGE_TILES + ey / 2.0
    elif f == "E":
        cx = x0 + w - EDGE_TILES - ex / 2.0
    else:
        cx = x0 + EDGE_TILES + ex / 2.0
    return cx, cy


def _origin(center, vw, vh, angle):
    c, s = rot_cs(angle)
    hx, hy = vw / 2.0, vh / 2.0
    return [round(center[0] - (c * hx - s * hy), 4), round(center[1] - (s * hx + c * hy), 4)]


def mask_tiles(fr, size):
    """Globale Kacheln, deren Mittelpunkt im gedrehten Rechteck des Frames liegt."""
    cs = [to_world(fr, x, y) for x, y in ((0, 0), (fr["width"], 0), (fr["width"], fr["height"]),
                                          (0, fr["height"]))]
    x0, x1 = int(math.floor(min(p[0] for p in cs))), int(math.ceil(max(p[0] for p in cs)))
    y0, y1 = int(math.floor(min(p[1] for p in cs))), int(math.ceil(max(p[1] for p in cs)))
    out = []
    for y in range(max(0, y0), min(size, y1 + 1)):
        for x in range(max(0, x0), min(size, x1 + 1)):
            u, v = to_local(fr, x + 0.5, y + 0.5)
            if 0 <= u < fr["width"] and 0 <= v < fr["height"]:
                out.append((x, y))
    return out


def plan(plot, angle, ground=None, size=800, bad_ground=()):
    """Virtuelles (kleineres) Grundstueck fuer ``build_residential`` und die Lage des gedrehten
    Rahmens, oder None. Das gedrehte Rechteck darf seitlich (``LAT``) und nach hinten (``REAR``)
    ueber das Grundstueck hinausragen (Zaeune der Nachbarn werden dort von der Maske
    ueberdeckt), zur Strasse hin nicht; mit ``ground`` zusaetzlich: kein Strassen-/Gehwegboden
    unter dem Footprint. Rueckgabe ``(vp, origin)`` mit vp = Plot-Dict (x=y=0, Frame-Masse)."""
    from . import generator as g
    tpl = plot["tpl"]
    hw, hd = g.HOUSE_SIZE[tpl]
    gk = plot["garage"]
    base = hw + ((plot["gw"] + plot["gap"]) if gk != "none" else 0)
    lw0, ld0 = plot["lw"], plot["ld"]
    a_min = base + 2 * MARGIN
    d_min = plot["setback"] + hd + g.T(3.0)
    if a_min > lw0 or d_min > ld0:
        return None
    ns = plot["facing"] in "NS"

    def dims(a, d):
        return (a, d) if ns else (d, a)

    def room(a, d):
        ex, ey = _extent(*dims(a, d), angle)
        if ns:      # Tiefe = y, seitlich = x
            return ex <= plot["w"] + 2 * LAT and ey <= plot["h"] - EDGE_TILES + REAR
        return ey <= plot["h"] + 2 * LAT and ex <= plot["w"] - EDGE_TILES + REAR

    if not room(a_min, d_min):
        return None
    pick = None
    for step in range(20, -1, -1):
        t = step / 20.0
        a = int(a_min + t * (lw0 - a_min))
        d = int(d_min + t * (ld0 - d_min))
        if room(a, d):
            pick = (a, d)
            break
    a, d = pick
    slack0 = lw0 - base
    slack = a - base
    m1 = round(plot["m1"] * slack / slack0) if slack0 > 0 else MARGIN
    m1 = max(MARGIN, min(slack - MARGIN, m1))
    vw, vh = dims(a, d)
    vp = dict(plot)
    vp.update({"x": 0, "y": 0, "w": vw, "h": vh, "lw": a, "ld": d, "m1": m1})
    ex, ey = _extent(vw, vh, angle)
    origin = _origin(_center_for(plot, ex, ey), vw, vh, angle)
    if ground is not None:
        fr = {"angle": angle, "origin": origin, "width": vw, "height": vh}
        for (x, y) in mask_tiles(fr, size):
            if ground[y * size + x] in bad_ground:
                return None
    return vp, origin


# --------------------------------------------------------------------------- Bau

def build_start_frame(world, plot, rng, remains, angle):
    """Starthaus-Grundstueck in einem eigenen Raster bauen (derselbe Code wie ``build_residential``,
    auf einer leeren Hilfsebene), dann als Frame an der Stelle des echten Grundstuecks (Mitte)
    gedreht einhaengen. Gibt den Frame zurueck. Raeume/Objekte/Gebaeude/Streugut bekommen
    ``frame`` = Frame-ID und lokale Koordinaten."""
    from . import generator as g
    planned = plan(plot, angle)
    if planned is None:
        raise RuntimeError("Grundstueck zu klein fuer die Drehung")
    vp, origin = planned
    n_b, n_r, n_o, n_l = len(world.buildings), len(world.rooms), len(world.objects), len(world.loose)
    saved = (world.ground, world.struct)
    world.ground, world.struct = bytearray(g.SIZE * g.SIZE), bytearray(g.SIZE * g.SIZE)
    try:
        g.build_residential(world, vp, rng, True, remains)
        ground, struct = world.ground, world.struct
    finally:
        world.ground, world.struct = saved
    vw, vh = vp["w"], vp["h"]
    fid = len(world.frames)
    lg, ls = bytearray(vw * vh), bytearray(vw * vh)
    for y in range(vh):
        lg[y * vw:(y + 1) * vw] = ground[y * g.SIZE:y * g.SIZE + vw]
        ls[y * vw:(y + 1) * vw] = struct[y * g.SIZE:y * g.SIZE + vw]
    fr = {"id": fid, "kind": "plot", "plot": plot["id"], "angle": float(angle),
          "origin": origin, "width": vw, "height": vh, "ground": lg, "struct": ls,
          "portals": []}
    world.frames.append(fr)
    for lst, n in ((world.buildings, n_b), (world.rooms, n_r), (world.objects, n_o),
                   (world.loose, n_l)):
        for e in lst[n:]:
            e["frame"] = fid
    world.player_start_frame = fid
    return fr


# --------------------------------------------------------------------------- Maske + Portale

def apply_mask(world, fr, size, code):
    """Footprint-Maske: alle globalen Kacheln, deren Mittelpunkt im gedrehten Rechteck liegt,
    blockieren (Struktur ``frame``; ueberdeckt dort Zaeune/Hecken/Baeume der Nachbarn)."""
    tiles = mask_tiles(fr, size)
    for (x, y) in tiles:
        world.struct[y * size + x] = code
    return len(tiles)


def frame_objects(world_objects, fid):
    return [o for o in world_objects if o.get("frame") == fid]


def frame_clear(fr, objects):
    """Anker-Karte eines Frames (lokal). ``fr``: Dict mit width/height/struct (bytes)."""
    walk = nav.walk_from(fr["struct"], struct_names(), objects, fr["width"], fr["height"])
    return nav.clearance(walk, fr["width"], fr["height"])


def _components(cands):
    left = set(cands)
    out = []
    while left:
        seed = left.pop()
        comp, stack = [seed], [seed]
        while stack:
            x, y = stack.pop()
            for dx, dy in nav.NB8:
                q = (x + dx, y + dy)
                if q in left:
                    left.discard(q)
                    comp.append(q)
                    stack.append(q)
        out.append(sorted(comp))
    return sorted(out)


def compute_portals(world, fr, size, wclear, front_door, ground_codes):
    """Portale eines Frames: je zusammenhaengendem Randlauf begehbarer Anker ein Paar
    (Frame-Anker, Welt-Anker). Validiert per Erreichbarkeit; leere Liste = unbrauchbar."""
    w, h = fr["width"], fr["height"]
    clear = frame_clear(fr, frame_objects(world.objects, fr["id"]))
    cands = []
    for ay in range(h - 1):
        for ax in range(w - 1):
            if clear[ay * w + ax] and (ax == 0 or ay == 0 or ax == w - 2 or ay == h - 2):
                cands.append((ax, ay))
    fx, fy, fw, fh = front_door
    starts = nav.anchors_touching(clear, w, h, (fx, fy, fw, fh))
    seen_l = nav.reach(clear, w, h, starts)
    c, s = rot_cs(fr["angle"])
    portals = []
    for comp in _components(cands):
        comp = [p for p in comp if seen_l[p[1] * w + p[0]]]
        if not comp:
            continue
        mx = sum(p[0] for p in comp) / len(comp)
        my = sum(p[1] for p in comp) / len(comp)
        lx, ly = min(comp, key=lambda p: ((p[0] - mx) ** 2 + (p[1] - my) ** 2, p[1], p[0]))
        nx = (1 if lx == w - 2 else 0) - (1 if lx == 0 else 0)
        ny = (1 if ly == h - 2 else 0) - (1 if ly == 0 else 0)
        ln = math.hypot(nx, ny) or 1.0
        nx, ny = nx / ln, ny / ln
        wnx, wny = c * nx - s * ny, s * nx + c * ny
        px, py = to_world(fr, lx + 1, ly + 1)
        px, py = px - 1, py - 1
        found = None
        for k in range(0, MAX_HOP * 2 + 1):
            t = k * 0.5
            wx, wy = int(math.floor(px + t * wnx + 0.5)), int(math.floor(py + t * wny + 0.5))
            if 0 <= wx < size - 1 and 0 <= wy < size - 1 and wclear[wy * size + wx]:
                found = (wx, wy)
                break
        if found is None:
            continue
        # Welt-Anker muss das Strassennetz erreichen (Bounding-Box um den Anker)
        box = (max(0, found[0] - 150), max(0, found[1] - 150),
               min(size - 2, found[0] + 150), min(size - 2, found[1] + 150))
        seen_w = nav.reach(wclear, size, size, [found], box)
        road = False
        for yy in range(box[1], box[3] + 1, 2):
            row = yy * size
            for xx in range(box[0], box[2] + 1, 2):
                if seen_w[row + xx] and world.ground[row + xx] in ground_codes:
                    road = True
                    break
            if road:
                break
        if not road:
            continue
        portals.append({"id": len(portals), "frame": fr["id"], "local": [lx, ly],
                        "world": [found[0], found[1]]})
    return portals


def finalize(world, size, road_codes):
    """Nach dem Bau aller Grundstuecke: Footprint-Masken setzen, Portale berechnen und
    validieren. False = Welt verwerfen (neuer Versuch)."""
    names = struct_names()
    code = names.index(FRAME_STRUCT)
    for fr in world.frames:
        apply_mask(world, fr, size, code)
    walk = nav.walk_from(world.struct, names, [o for o in world.objects if o.get("frame") is None],
                         size, size)
    wclear = nav.clearance(walk, size, size)
    for fr in world.frames:
        b = next(b for b in world.buildings if b.get("frame") == fr["id"] and b["type"] == "house")
        fr["portals"] = compute_portals(world, fr, size, wclear, b["front_door"][:4], road_codes)
        if not fr["portals"]:
            return False
    return True


def export_frame(fr):
    return {"id": fr["id"], "kind": fr["kind"], "plot": fr["plot"], "angle": fr["angle"],
            "origin": fr["origin"], "width": fr["width"], "height": fr["height"],
            "ground": base64.b64encode(bytes(fr["ground"])).decode("ascii"),
            "struct": base64.b64encode(bytes(fr["struct"])).decode("ascii"),
            "portals": fr["portals"]}
