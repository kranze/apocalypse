"""Fahrzeuge in der Hex-Welt (#93): Platzierung aus OSM-Kontext, nur im Zell-Modus.

Fahrzeuge sind freie Export-Objekte (``building`` -1, ohne Frame) im selben Format wie die
Garagen-Autos (``type``/``x``/``y``/``w``/``h``/``blocks``/``loot_tag``/``contents``), mit drei
Zusatzfeldern:

  ``angle``    Grad im Uhrzeigersinn, 0 = Front nach oben (Norden, -y); Drehpunkt = Mitte des Rechtecks
  ``size_m``   [Breite, Laenge] in Metern (Sprite-/Platzhaltergroesse, unabhaengig von der Drehung)
  ``vehicle``  Zustand: ``fuel``/``battery`` (0..1 oder None), ``tank_l``/``battery_kwh``, ``locked``,
               ``key_in``, ``doors_open``, ``scene``, ``charge_cable``

Das Rechteck ``x/y/w/h`` ist die umschliessende Achsenbox des gedrehten Fahrzeugs (Sim-Kern und
Klickraster kennen nur achsenparallele Rechtecke). Platzhalter gelten nur fuer die Darstellung.

Regeln (alles deterministisch aus Seed + Zelle, eigene Zufallsquellen - die Welt-RNG bleibt
unberuehrt): ganz im eigenen Sechseck; keine Kachel auf Gebaeude/Wand/Baum/Objekt; die Achsenbox
beruehrt nie den Mittelstreifen (1,6 m) einer Strasse; Tuer- und Eingangszonen bleiben frei;
Dichte je Zelle und je Quelle gedeckelt. Es entsteht nichts aus dem Nichts: Inhalte stammen aus
festen Tabellen mit Gegenstaenden, die der Sim-Kern kennt."""
from __future__ import annotations

import math
import random

from ..data import TILE_M
from . import geo

# Typ -> Breite m, Laenge m, blockiert, Loot-Tag, Antrieb (fuel | battery | None), Tank l / kWh
VEHICLES = {
    "car": dict(w=1.8, l=4.5, blocks=True, tag="car", drive="fuel", cap=50),
    "car_electric": dict(w=1.85, l=4.6, blocks=True, tag="car_electric", drive="battery", cap=60),
    "van": dict(w=2.0, l=5.5, blocks=True, tag="van", drive="fuel", cap=70),
    "truck": dict(w=2.5, l=9.5, blocks=True, tag="truck", drive="fuel", cap=300),
    "tractor": dict(w=2.4, l=4.5, blocks=True, tag="tractor", drive="fuel", cap=200),
    "farm_trailer": dict(w=2.4, l=6.0, blocks=True, tag="farm_trailer", drive=None, cap=0),
    "excavator": dict(w=2.6, l=6.5, blocks=True, tag="excavator", drive="fuel", cap=250),
    "wheel_loader": dict(w=2.6, l=7.0, blocks=True, tag="wheel_loader", drive="fuel", cap=200),
    "motorcycle": dict(w=0.8, l=2.1, blocks=True, tag="motorcycle", drive="fuel", cap=14),
    "bicycle": dict(w=0.6, l=1.8, blocks=False, tag="bicycle", drive=None, cap=0),
}
VEHICLE_TAGS = tuple(v["tag"] for v in VEHICLES.values())
# Anteil verschlossen, Schluessel steckt (nur bei offenen), Tank/Akku leer
LOCKED = {"car": .45, "car_electric": .45, "van": .5, "truck": .5, "tractor": .2, "farm_trailer": 0.0,
          "excavator": .3, "wheel_loader": .3, "motorcycle": .4, "bicycle": .3}
KEY_IN = .06
EMPTY = .3

# Inhalte (Gegenstaende des Sim-Kerns): Tag -> [(item, min, max)]; je Eintrag ~35 % Chance
LOOT = {
    "car": [("flashlight", 1, 1), ("blanket", 1, 1), ("fuel_canister", 1, 1),
            ("first_aid_kit", 1, 1), ("umbrella", 1, 1), ("bottled_water", 1, 2),
            ("work_gloves", 1, 1)],
    "car_electric": [("flashlight", 1, 1), ("first_aid_kit", 1, 1), ("blanket", 1, 1),
                     ("umbrella", 1, 1), ("bottled_water", 1, 1), ("batteries", 1, 2)],
    "van": [("wrench", 1, 1), ("crowbar", 1, 1), ("work_gloves", 1, 1), ("rope", 1, 1),
            ("cardboard", 1, 4), ("hammer", 1, 1), ("fuel_canister", 1, 1), ("pliers", 1, 1)],
    "truck": [("work_gloves", 1, 1), ("rope", 1, 2), ("fuel_canister", 1, 1),
              ("flashlight", 1, 1), ("snacks", 1, 2), ("bottled_water", 1, 2), ("blanket", 1, 1)],
    "tractor": [("wrench", 1, 1), ("fuel_canister", 1, 2), ("rope", 1, 2), ("work_gloves", 1, 1),
                ("shovel", 1, 1)],
    "farm_trailer": [("rope", 1, 2), ("shovel", 1, 1), ("cardboard", 1, 2)],
    "excavator": [("wrench", 1, 1), ("work_gloves", 1, 1), ("fuel_canister", 1, 1),
                  ("flashlight", 1, 1), ("hammer", 1, 1)],
    "wheel_loader": [("wrench", 1, 1), ("work_gloves", 1, 1), ("fuel_canister", 1, 1),
                     ("flashlight", 1, 1), ("crowbar", 1, 1)],
    "motorcycle": [("work_gloves", 1, 1), ("wrench", 1, 1), ("screwdriver", 1, 1)],
    "bicycle": [("bottled_water", 1, 1), ("backpack", 1, 1), ("lighter", 1, 1)],
}

KEEP_CLEAR_M = 1.6          # Mittelstreifen jeder Strasse, den kein Fahrzeug beruehrt
JUNCTION_SKIP_M = 7.5       # am Strassenrand nicht direkt an Einmuendungen parken
PORTAL_R_T = 10             # Kacheln Freihaltezone um Tuerportale (2,5 m)
ENTRANCE_R_T = 6            # ... und um Eingaenge (1,5 m)
CELL_CAP = 90               # Fahrzeuge je Zelle
STREET_CAP = 45
LOT_CAP = 40                # je Parkplatz
FARM_BUILDINGS = {"farm", "farm_auxiliary", "barn", "cowshed", "stable", "sty", "hayloft",
                  "slurry_tank", "greenhouse", "livestock"}
PARK_ON = {"parallel", "diagonal", "perpendicular", "marked", "yes", "on_street", "half_on_kerb",
           "street_side", "lay_by"}
STREET_P = {"residential": .35, "living_street": .3, "unclassified": .3, "tertiary": .12,
            "secondary": .04}
COMMERCIAL_LU = ("retail", "commercial")
SKIP_PARKING = {"underground", "multi-storey", "rooftop", "garage_boxes", "carports"}


def snap(a):
    """Winkel ganzzahlig in [0, 360); nahe Himmelsrichtungen rasten (exakte Achsenbox)."""
    a = int(round(a)) % 360
    for c in (0, 90, 180, 270, 360):
        if abs(a - c) <= 5:
            return c % 360
    return a


def heading(dx, dy):
    """Winkel der Richtung (dx, dy) (Meter, y nach Sueden) in Grad im Uhrzeigersinn ab Norden."""
    return math.degrees(math.atan2(dx, -dy)) % 360.0


def footprint(cx, cy, ang, w_m, l_m):
    """Rechteck (Kachelkoordinaten, ``cx``/``cy`` = Mitte) -> (x, y, w, h, innen, box):
    Achsenbox ``x/y/w/h``, Kacheln des gedrehten Fahrzeugs und alle Kacheln der Achsenbox."""
    a = math.radians(ang)
    sa, ca = math.sin(a), math.cos(a)
    hl, hw = l_m / 2.0 / TILE_M, w_m / 2.0 / TILE_M
    ex, ey = hl * abs(sa) + hw * abs(ca), hl * abs(ca) + hw * abs(sa)
    x0, y0 = int(round(cx - ex)), int(round(cy - ey))
    w, h = max(1, int(round(2 * ex))), max(1, int(round(2 * ey)))
    mx, my = x0 + w / 2.0, y0 + h / 2.0
    box = [(x, y) for y in range(y0, y0 + h) for x in range(x0, x0 + w)]
    inner = []
    for (x, y) in box:
        dx, dy = x + 0.5 - mx, y + 0.5 - my
        if abs(dx * sa - dy * ca) <= hl + 1e-9 and abs(dx * ca + dy * sa) <= hw + 1e-9:
            inner.append((x, y))
    return x0, y0, w, h, inner, box


class Placer:
    """Belegungsmasken und Platzierung. ``g`` = Welt (Raster + Objekte)."""

    def __init__(self, world, size, c0, hexmask, ground_codes, roads, portals, entrances, seed):
        self.world, self.n, self.c0 = world, size, c0
        self.hexmask = hexmask
        self.G = ground_codes                         # Name -> Code; ``solid`` = Menge von Codes
        self.solid_ground = ground_codes["_solid"]
        self.occ = bytearray(size * size)             # Achsenboxen vorhandener/neuer Objekte
        self.keep = bytearray(size * size)            # Strassen-Mittelstreifen
        self.res = bytearray(size * size)             # Portal-/Eingangszonen
        self.seed = seed
        self.count = 0
        self.made = []
        for o in world.objects:
            if o.get("frame") is None and o["building"] in (-1, None):
                self._mark(self.occ, [(x, y) for y in range(o["y"], o["y"] + o["h"])
                                      for x in range(o["x"], o["x"] + o["w"])])
        for r in roads:
            for (x, y) in geo.polyline_tiles(r["pts"], KEEP_CLEAR_M, TILE_M, c0, size):
                if 0 <= x < size and 0 <= y < size:
                    self.keep[y * size + x] = 1
        for (px, py) in portals:
            self._disc(px, py, PORTAL_R_T)
        for (ex, ey) in entrances:
            self._disc(*self.tile(ex, ey), ENTRANCE_R_T)

    # ---- Hilfen
    def tile(self, x_m, y_m):
        return self.c0 + x_m / TILE_M, self.c0 + y_m / TILE_M

    def _mark(self, arr, tiles):
        n = self.n
        for (x, y) in tiles:
            if 0 <= x < n and 0 <= y < n:
                arr[y * n + x] = 1

    def _disc(self, cx, cy, r):
        n = self.n
        for y in range(int(cy) - r, int(cy) + r + 1):
            for x in range(int(cx) - r, int(cx) + r + 1):
                if 0 <= x < n and 0 <= y < n and (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                    self.res[y * n + x] = 1

    def check(self, kind, cx_m, cy_m, ang, ground):
        """Platz fuer ``kind`` an (Meter) mit Winkel ``ang`` auf Boden aus ``ground`` (Namen) ->
        (rect, innen, box) oder None."""
        v = VEHICLES[kind]
        n = self.n
        cx, cy = self.tile(cx_m, cy_m)
        x0, y0, w, h, inner, box = footprint(cx, cy, ang, v["w"], v["l"])
        if x0 < 2 or y0 < 2 or x0 + w > n - 2 or y0 + h > n - 2:
            return None
        gr, st = self.world.ground, self.world.struct
        okg = {self.G[g_] for g_ in ground}
        for (x, y) in box:
            i = y * n + x
            if not self.hexmask[i] or self.occ[i] or self.keep[i] or st[i] \
                    or gr[i] in self.solid_ground:
                return None
        for (x, y) in inner:
            i = y * n + x
            if gr[i] not in okg or self.res[i]:
                return None
        return (x0, y0, w, h), inner, box

    def add(self, kind, cx_m, cy_m, ang, ground, scene, rng):
        """Platzieren, falls moeglich (Rueckgabe: Objekt-ID oder None)."""
        if self.count >= CELL_CAP:
            return None
        ang = snap(ang)
        hit = self.check(kind, cx_m, cy_m, ang, ground)
        if hit is None:
            return None
        (x0, y0, w, h), _inner, box = hit
        self._mark(self.occ, box)
        v = VEHICLES[kind]
        info = _state(kind, scene, rng)
        oid = self.world.add_object(kind, x0, y0, w, h, tag=v["tag"], contents=_contents(kind, rng),
                                    blocks=v["blocks"])
        o = self.world.objects[oid]
        o["angle"] = ang
        o["size_m"] = [v["w"], v["l"]]
        o["vehicle"] = info
        self.count += 1
        self.made.append((kind, scene))
        return oid


def _state(kind, scene, rng):
    v = VEHICLES[kind]
    fuel = battery = None
    if v["drive"]:
        level = 0.0 if rng.random() < EMPTY else round(rng.uniform(0.08, 0.75), 2)
        if v["drive"] == "fuel":
            fuel = level
        else:
            battery = level
    crash = scene in ("crash", "flight")
    locked = rng.random() < LOCKED[kind] * (0.4 if crash else 1.0)
    return {"fuel": fuel, "battery": battery,
            "tank_l": v["cap"] if v["drive"] == "fuel" else None,
            "battery_kwh": v["cap"] if v["drive"] == "battery" else None,
            "locked": locked,
            "key_in": (not locked) and v["drive"] is not None and rng.random() < KEY_IN,
            "doors_open": crash and rng.random() < 0.6,
            "scene": scene, "charge_cable": v["drive"] == "battery" and rng.random() < 0.5}


def _contents(kind, rng):
    out = []
    for item, lo, hi in LOOT[VEHICLES[kind]["tag"]]:
        if rng.random() < 0.35:
            out.append({"item": item, "count": rng.randint(lo, hi)})
    return out


def pick_type(rng, commercial=False, industrial=False):
    r = rng.random()
    van_hi = .05 + (.25 if commercial or industrial else .15)
    if r < .05:
        return "motorcycle"
    if r < van_hi:
        return "van"
    if r < van_hi + .15:
        return "car_electric"
    return "car"


# ---------------------------------------------------------------- Strassenrand
def _junctions(roads):
    """Knoten, an denen mindestens zwei Wege zusammentreffen (auf 0,5 m gerundet)."""
    use = {}
    for r in roads:
        for (x, y) in r["pts"]:
            use.setdefault((round(x * 2), round(y * 2)), set()).add(r["id"])
    return [(k[0] / 2.0, k[1] / 2.0) for k, ids in sorted(use.items()) if len(ids) >= 2]


def _sides(tags):
    """(Seiten, Modus, markiert): Seiten aus ``parking:lane*`` (links/rechts relativ zur Richtung);
    None, wenn keine Angabe."""
    got = {}
    for side in ("left", "right", "both"):
        v = tags.get(f"parking:lane:{side}") or tags.get(f"parking:{side}") \
            or (tags.get("parking:lane") if side == "both" else None)
        if v:
            got[side] = v
    if "both" in got:
        got.setdefault("left", got["both"])
        got.setdefault("right", got["both"])
    if not got:
        return None
    out = [(s, got[s]) for s in ("right", "left") if got.get(s) in PARK_ON]
    return out


def street_parking(pl, roads, seed, stats):
    rng = random.Random(f"{seed}|osm|vehicles|street")
    junc = _junctions(roads)
    placed = 0
    for r in sorted(roads, key=lambda r: r["id"]):
        t = r["tags"]
        hw = t.get("highway")
        sides = _sides(t)
        tagged = sides is not None
        p = STREET_P.get(hw, 0.0)
        if tagged:
            p = max(p, 0.5)
        elif p == 0.0:
            continue
        if sides is None:
            sides = [("right", "parallel"), ("left", "parallel")] if hw in (
                "residential", "living_street", "unclassified") else [("right", "parallel")]
        asph = r["width"]
        pts = r["pts"]
        for side, mode in sides:
            sign = 1.0 if side == "right" else -1.0
            pitch = {"parallel": 6.2, "diagonal": 3.4, "perpendicular": 3.0}.get(mode, 6.2)
            walked, nxt = 0.0, 3.0 + rng.random() * pitch
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                seg = math.hypot(x2 - x1, y2 - y1)
                if seg < 1e-6:
                    continue
                dx, dy = (x2 - x1) / seg, (y2 - y1) / seg
                while nxt <= walked + seg:
                    f = nxt - walked
                    nxt += pitch
                    px, py = x1 + dx * f, y1 + dy * f
                    if placed >= STREET_CAP or rng.random() >= p:
                        continue
                    if any(math.hypot(px - jx, py - jy) < JUNCTION_SKIP_M for jx, jy in junc):
                        continue
                    kind = pick_type(rng)
                    v = VEHICLES[kind]
                    nx, ny = -dy * sign, dx * sign          # rechte (bzw. linke) Seite der Richtung
                    if mode == "parallel" or kind == "motorcycle":
                        off = asph / 2.0 - v["w"] / 2.0 - 0.2
                        ang = heading(dx, dy) + (0.0 if sign > 0 else 180.0) + rng.uniform(-3, 3)
                    else:
                        off = asph / 2.0 - v["l"] / 2.0 - 0.1
                        ang = heading(nx, ny) + 180.0 + (rng.uniform(-8, 8) if mode == "perpendicular"
                                                         else (40 if sign > 0 else -40))
                    if off < 0.3:
                        continue
                    if pl.add(kind, px + nx * off, py + ny * off, ang, ("asphalt",), "street", rng):
                        placed += 1
                        stats[f"vehicles:{kind}"] += 1
                walked += seg
    return placed


# ---------------------------------------------------------------- Parkplaetze
def _in_poly_all(poly, pts):
    return all(geo.point_in_poly(x, y, poly) for x, y in pts)


def _lot_context(a, landuse_at, pois):
    cx, cy = geo.centroid(a["poly"])
    lu = landuse_at(cx, cy)
    shops = any(("shop" in p["tags"] or p["tags"].get("amenity") in ("fast_food", "restaurant", "cafe",
                                                                      "marketplace", "pharmacy"))
                and math.hypot(p["pt"][0] - cx, p["pt"][1] - cy) < 90.0 for p in pois)
    area = geo.poly_area(a["poly"])
    if lu in COMMERCIAL_LU or shops:
        return "commercial", .55 if area > 600 else .4
    if lu == "industrial":
        return "industrial", .3
    return "plain", .3


def parking_lots(pl, areas, landuse_at, pois, seed, stats):
    placed = 0
    for a in sorted(areas, key=lambda a: a["id"]):
        t = a["tags"]
        if t.get("amenity") != "parking" or t.get("parking") in SKIP_PARKING:
            continue
        poly = a["poly"]
        if len(poly) < 3 or geo.poly_area(poly) < 60:
            continue
        rng = random.Random(f"{seed}|osm|vehicles|lot|{a['id']}")
        ctx, p = _lot_context(a, landuse_at, pois)
        th = geo.min_area_angle(poly)
        c, s = math.cos(math.radians(th)), math.sin(math.radians(th))
        u0, u1, v0, v1 = geo.extents(poly, th)
        sw, sd = 2.5, 5.0
        # Reihenmuster: Stellreihe, Stellreihe (Ruecken an Ruecken), Fahrgasse
        v, rows = v0 + 0.3, []
        while v + sd <= v1:
            rows.append(v + sd / 2.0)
            nxt = v + sd
            if len(rows) % 2 == 0:
                nxt += 6.0
            v = nxt
        n_lot = 0
        for rv in rows:
            u = u0 + 0.4
            while u + sw <= u1 and n_lot < LOT_CAP and pl.count < CELL_CAP:
                uc = u + sw / 2.0
                u += sw
                wx, wy = c * uc - s * rv, s * uc + c * rv
                corners = [(c * (uc + du) - s * (rv + dv), s * (uc + du) + c * (rv + dv))
                           for du in (-sw / 2, sw / 2) for dv in (-sd / 2, sd / 2)]
                if not _in_poly_all(poly, corners) or rng.random() >= p:
                    continue
                kind = pick_type(rng, ctx == "commercial", ctx == "industrial")
                ang = heading(-s, c) + (180.0 if rng.random() < 0.5 else 0.0) + rng.uniform(-2, 2)
                if pl.add(kind, wx, wy, ang, ("lot",), "lot", rng):
                    n_lot += 1
                    placed += 1
                    stats[f"vehicles:{kind}"] += 1
    return placed


# ---------------------------------------------------------------- Gewerbe, Hof, Baustelle
def _sample_in(poly, rng, tries):
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    for _ in range(tries):
        x, y = rng.uniform(min(xs), max(xs)), rng.uniform(min(ys), max(ys))
        if geo.point_in_poly(x, y, poly):
            yield x, y


def _axis_angle(poly, rng):
    th = geo.min_area_angle(poly)
    return heading(math.cos(math.radians(th)), math.sin(math.radians(th))) \
        + rng.choice((0.0, 90.0, 180.0, 270.0))


def industry(pl, areas, seed, stats):
    placed = 0
    for a in sorted(areas, key=lambda a: a["id"]):
        lu = a["tags"].get("landuse")
        if lu not in ("industrial", "commercial", "retail"):
            continue
        poly = a["poly"]
        area = geo.poly_area(poly)
        if area < 400:
            continue
        rng = random.Random(f"{seed}|osm|vehicles|ind|{a['id']}")
        want = min(8 if lu == "industrial" else 5, 1 + int(area / 1500.0))
        got = 0
        for (x, y) in _sample_in(poly, rng, 60):
            if got >= want or pl.count >= CELL_CAP:
                break
            r = rng.random()
            if lu == "industrial":
                kind = "truck" if r < .4 else "van" if r < .8 else "car"
            else:
                kind = "van" if r < .45 else "car"
            if pl.add(kind, x, y, _axis_angle(poly, rng) + rng.uniform(-2, 2), ("lot",), "yard", rng):
                got += 1
                placed += 1
                stats[f"vehicles:{kind}"] += 1
    return placed


def _behind(pl, kind, x, y, ang, rng, ground, scene):
    """Anhaenger hinter einem Fahrzeug (gleiche Achse, Abstand Stossstange an Stossstange)."""
    a = math.radians(ang)
    gap = VEHICLES["tractor"]["l"] / 2.0 + VEHICLES["farm_trailer"]["l"] / 2.0 + 0.6
    return pl.add(kind, x - math.sin(a) * gap, y + math.cos(a) * gap, ang, ground, scene, rng)


FARM_GROUND = ("grass", "park_grass", "lot", "driveway", "path")


def farms(pl, areas, infos, seed, stats):
    placed = 0
    nt = 0
    spots = []
    for a in sorted(areas, key=lambda a: a["id"]):
        if a["tags"].get("landuse") == "farmyard":
            spots.append((f"a{a['id']}", a["poly"], None))
    for inf in sorted(infos, key=lambda i: i["osm_id"]):
        if inf["tags"].get("building") in FARM_BUILDINGS and inf.get("inside"):
            spots.append((f"b{inf['osm_id']}", None, inf))
    for key, poly, inf in spots:
        rng = random.Random(f"{seed}|osm|vehicles|farm|{key}")
        if poly is not None:
            cand = list(_sample_in(poly, rng, 50))
            want = 1 + (rng.random() < .5)
            base = _axis_angle(poly, rng)
        else:
            if rng.random() >= .5:
                continue
            cx, cy = inf["c"]
            rad = math.sqrt(inf["area"]) / 2.0 + 5.0
            cand = []
            for _ in range(24):
                t = rng.uniform(0, 2 * math.pi)
                cand.append((cx + math.cos(t) * rad, cy + math.sin(t) * rad))
            want = 1
            base = heading(math.cos(math.radians(geo.min_area_angle(inf["poly"]))),
                           math.sin(math.radians(geo.min_area_angle(inf["poly"]))))
        got = 0
        for (x, y) in cand:
            if got >= want or pl.count >= CELL_CAP:
                break
            ang = base + rng.choice((0.0, 90.0, 180.0, 270.0)) + rng.uniform(-3, 3)
            if nt < 4 and (rng.random() < .6 or got):
                if pl.add("tractor", x, y, ang, FARM_GROUND, "yard", rng):
                    got += 1
                    nt += 1
                    placed += 1
                    stats["vehicles:tractor"] += 1
                    if rng.random() < .6 and _behind(pl, "farm_trailer", x, y, snap(ang), rng,
                                                     FARM_GROUND, "yard"):
                        placed += 1
                        stats["vehicles:farm_trailer"] += 1
            elif pl.add("farm_trailer", x, y, ang, FARM_GROUND, "yard", rng):
                got += 1
                placed += 1
                stats["vehicles:farm_trailer"] += 1
    return placed


SITE_GROUND = ("lot", "grass", "park_grass", "path", "driveway")


def construction(pl, areas, seed, stats):
    placed = 0
    for a in sorted(areas, key=lambda a: a["id"]):
        if a["tags"].get("landuse") != "construction":
            continue
        poly = a["poly"]
        if geo.poly_area(poly) < 200:
            continue
        rng = random.Random(f"{seed}|osm|vehicles|site|{a['id']}")
        kinds = ["excavator"] + (["excavator"] if rng.random() < .4 else []) + ["wheel_loader"] \
            + (["truck"] if rng.random() < .4 else []) + (["van"] if rng.random() < .3 else [])
        for (x, y) in _sample_in(poly, rng, 80):
            if not kinds or pl.count >= CELL_CAP:
                break
            kind = kinds[0]
            if pl.add(kind, x, y, _axis_angle(poly, rng) + rng.uniform(-8, 8), SITE_GROUND, "site",
                      rng):
                kinds.pop(0)
                placed += 1
                stats[f"vehicles:{kind}"] += 1
    return placed


# ---------------------------------------------------------------- Fahrraeder
def bicycles(pl, pois, entrances, seed, stats, cap=8):
    rng = random.Random(f"{seed}|osm|vehicles|bike")
    pts = [(p["pt"], "poi") for p in sorted(pois, key=lambda p: p["id"])
           if "shop" in p["tags"] or p["tags"].get("amenity") in ("cafe", "school", "restaurant",
                                                                   "library", "kindergarten")]
    pts += [(e["pt"], "ent") for e in sorted(entrances, key=lambda e: e["id"])]
    placed = 0
    for (x, y), _k in pts:
        if placed >= cap or pl.count >= CELL_CAP:
            break
        if rng.random() >= .2:
            continue
        for _ in range(6):
            t, d = rng.uniform(0, 2 * math.pi), rng.uniform(2.0, 3.5)
            if pl.add("bicycle", x + math.cos(t) * d, y + math.sin(t) * d, rng.uniform(0, 360),
                      ("sidewalk", "path", "grass", "park_grass", "lot", "driveway"), "street", rng):
                placed += 1
                stats["vehicles:bicycle"] += 1
                break
    return placed


# ---------------------------------------------------------------- Unfall- und Fluchtszenen
CRASH_GROUND = ("asphalt", "sidewalk", "grass", "park_grass", "lot", "driveway")


def crashes(pl, roads, seed, stats, max_scenes=2):
    rng = random.Random(f"{seed}|osm|vehicles|crash")
    # Knoten mit >= 3 abgehenden Strassenarmen (Richtung jeweils ab dem Knoten)
    legs = {}
    for r in sorted(roads, key=lambda r: r["id"]):
        pts = r["pts"]
        for i, p in enumerate(pts):
            key = (round(p[0] * 2), round(p[1] * 2))
            for j in (i - 1, i + 1):
                if 0 <= j < len(pts):
                    q = pts[j]
                    d = math.hypot(q[0] - p[0], q[1] - p[1])
                    if d > 1e-6:
                        legs.setdefault(key, []).append(((q[0] - p[0]) / d, (q[1] - p[1]) / d,
                                                          r["width"]))
    cand = [(k, v) for k, v in sorted(legs.items()) if len(v) >= 3]
    rng.shuffle(cand)
    scenes = 0
    for key, arms in cand:
        if scenes >= max_scenes or pl.count >= CELL_CAP - 2:
            break
        if rng.random() >= .45:
            continue
        jx, jy = key[0] / 2.0, key[1] / 2.0
        kind_scene = "crash" if rng.random() < .6 else "flight"
        n_want = rng.randint(2, 3) if kind_scene == "crash" else 1
        got = 0
        for _ in range(n_want * 8):
            if got >= n_want:
                break
            dx, dy, wid = rng.choice(arms)
            dist = rng.uniform(5.0, 12.0)
            nx, ny = -dy, dx
            lat = rng.choice((-1, 1)) * rng.uniform(1.6, wid / 2.0)
            kind = rng.choice(("car", "car", "car_electric", "van", "car", "truck" if rng.random() < .15
                                else "car"))
            ang = heading(dx, dy) + rng.choice((-1, 1)) * rng.uniform(15, 80) \
                + rng.choice((0.0, 180.0))
            if pl.add(kind, jx + dx * dist + nx * lat, jy + dy * dist + ny * lat, ang, CRASH_GROUND,
                      kind_scene, rng):
                got += 1
                stats[f"vehicles:{kind}"] += 1
        scenes += bool(got)
        stats[f"vehicle_scene:{kind_scene}"] += bool(got)
    return scenes


def place_all(world, size, c0, hexmask, ground_codes, roads, areas, pois, entrances, infos,
              landuse_at, seed, stats):
    """Alle Fahrzeuge einer Zelle. ``roads``: Dicts ``{id, pts (m), tags, width}`` befahrbarer
    Strassen; ``areas``/``pois``/``entrances``: geparste Listen (lokale Meter); ``ground_codes``:
    Name -> Code plus ``_solid`` (Menge nicht befahrbarer Bodencodes: Dach, Innenraum, void ...)."""
    portals = []
    for fr in world.frames:
        for p in fr["portals"]:
            portals.append(tuple(p["world"]))
    pl = Placer(world, size, c0, hexmask, ground_codes, roads, portals,
                [e["pt"] for e in entrances], seed)
    # Reihenfolge: zuerst die seltenen Sonderorte, dann der Strassenrand fuellt auf
    construction(pl, areas, seed, stats)
    farms(pl, areas, infos, seed, stats)
    industry(pl, areas, seed, stats)
    parking_lots(pl, areas, landuse_at, pois, seed, stats)
    crashes(pl, roads, seed, stats)
    street_parking(pl, roads, seed, stats)
    bicycles(pl, pois, entrances, seed, stats)
    stats["vehicles"] = pl.count
    return pl.made
