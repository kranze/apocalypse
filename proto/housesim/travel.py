"""Reisen ueber das OSM-Strassennetz zwischen angelegten Bereichen (#89).

Teil 3 der Hex-Welt: ``plan`` rechnet Routen und Kosten je Verkehrsmittel (nur lesend, keine
Zeit); ``go`` fuehrt die Fahrt ueber den Sim-Kern aus: Zeit, Beduerfnisse (``_advance``),
Treibstoff, Unterwegs-Ereignisse, dann Ankunft (Zielzellen anlegen, Figur an den Eingang).
Der Client fragt nur; was es kostet und was unterwegs geschieht, entscheidet allein dieser Code
deterministisch aus dem Seed. Das LLM ist hier nicht beteiligt.

Modell
- Graph: ``OverviewDB.graph()`` (``roads.RoadGraph``). Fuss/Rad nutzen Kanten mit ``foot``-Flag, das
  Auto Kanten mit ``car``-Flag (Einbahnstrassen beachtet). Kosten = Zeit (A* ueber Laenge/Tempo).
- Tempo: Fuss 4,5 km/h (Last bremst wie in ``Sim.edge_cost``), Rad 14 km/h (Last wirkt halb),
  Auto je Strassenklasse (``CAR_KMH``) mal ``CAR_FACTOR`` (Wracks, Slalom).
- Blockierte Kanten: deterministisch je (Seed, Kante) ueber ``_u``; Auto sperren Wracks und Baeume
  viel haeufiger als Rad/Fuss (``BLOCK_LAMBDA_M``). Wer blockiert ist, ist auch fuer die
  genuegsameren Modi mit hoeherem ``u`` blockiert (Fuss-Sperren sind Teilmenge der Rad-Sperren).
  Die Route weicht aus; ``detour`` nennt Umweg und Sperrstellen auf der direkten Route.
- Treibstoff: Verbrauch je Stunde aus der Objekt-DB (``game.fuel.per_h``), Reisetempo 40 km/h ->
  Liter je km. Tank je Fahrzeug (``sim.vehicles``), Reservekanister (``fuel_canister``) fuellen
  vor der Abfahrt nach. Treibstoff steht NICHT im Ledger (kein Gegenstand), nur in
  ``sim.stats_f["fuel_burned_l"]``.
- Auto braucht: Fahrzeug in Reichweite (``CAR_NEAR_M``), Schluessel ("car" am Bund) und Sprit.
- Ereignisse: ``data/travel_events.json`` (gewaltfrei, Wirkungen nur ueber Sim-Kern-Funktionen).
"""
from __future__ import annotations

import heapq
import json
import math
import random
import zlib
from collections import defaultdict
from pathlib import Path

from app.sim import constants as C
from proto.worldgen.data import TILE_M
from proto.worldgen.hexworld import h3util

from . import catalog as CAT
from . import items as IT
from .names import de

HERE = Path(__file__).resolve().parent
EVENTS_PATH = HERE / "data" / "travel_events.json"

MODES = ("foot", "bicycle", "car")
ACT = {"foot": "walk", "bicycle": "bike", "car": "drive"}
FOOT_KMH = 4.5
BIKE_KMH = 14.0
CAR_FACTOR = 0.8
CAR_KMH = {"motorway": 110.0, "trunk": 90.0, "primary": 65.0, "secondary": 55.0, "tertiary": 50.0,
           "unclassified": 45.0, "residential": 35.0, "living_street": 15.0, "service": 20.0,
           "track": 20.0, "road": 30.0, "motorway_link": 50.0, "trunk_link": 50.0,
           "primary_link": 40.0, "secondary_link": 40.0, "tertiary_link": 40.0}
CAR_KMH_DEFAULT = 30.0
BIKE_LOAD_SHARE = 0.5          # Last bremst das Rad halb so stark wie Gehen
BIKE_THIRST_KM = 0.7           # Durst je Rad-km relativ zu Gehen
ACCESS_DETOUR = 1.25           # Luftlinie -> Weg zwischen Tuer und naechstem Strassenknoten
CAR_NEAR_M = 150.0             # Auto muss so nah am Spieler stehen
CAR_AVG_KMH = 40.0             # Verbrauch/h aus der Objekt-DB gilt bei diesem Reisetempo
CAR_RESERVE = 1.05             # Treibstoffpuffer gegenueber dem Rechenwert
CANISTER_L = 10.0
POUR_MIN_PER_CANISTER = 4.0
CAR_MODELS = ("small_hatchback", "compact_car", "hatchback", "mid_size_car", "station_wagon", "sedan")
HAS_CAR_P, HAS_BIKE_P = 0.75, 0.4
BIKE_ITEMS = ("bicycle", "city_bicycle")
WARN_BELOW = 0.25              # Hinweis, wenn ein Beduerfnis unter diesen Wert faellt
MAX_POLYLINE = 400

# mittlere freie Strecke bis zu einer Sperre (m); kleiner = haeufiger gesperrt
BLOCK_LAMBDA_M = {
    "car": {"motorway": 12000.0, "trunk": 15000.0, "primary": 25000.0, "secondary": 35000.0,
            "default": 50000.0},
    "bicycle": {"default": 120000.0},
    "foot": {"default": 250000.0},
}
BLOCK_KINDS = {
    "car": ("liegengebliebene Autos", "ein Unfall mit Wracks", "ein umgestuerzter Baum",
            "eine eingestuerzte Fahrbahn"),
    "bicycle": ("ein umgestuerzter Baum", "Truemmer", "eine Wagenburg aus Wracks"),
    "foot": ("ein umgestuerzter Baum", "Truemmer"),
}


class TravelError(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


# ------------------------------------------------------------------ Netz
class Net:
    """Strassengraph mit Hilfsstrukturen (Kanten je ID, Koordinaten, Raster zum Einrasten)."""

    CELL_M = 300.0

    def __init__(self, graph):
        self.g = graph
        self.by_eid = {e["eid"]: e for e in graph.edges}
        lats = [p[0] for p in graph.nodes.values()] or [0.0]
        lons = [p[1] for p in graph.nodes.values()] or [0.0]
        self.lat0, self.lon0 = sum(lats) / len(lats), sum(lons) / len(lons)
        self.ky = 111320.0
        self.kx = 111320.0 * math.cos(math.radians(self.lat0))
        self.xy = {n: self._xy(*p) for n, p in graph.nodes.items()}
        self._snap = {}
        self._buckets = {}

    def _xy(self, lat, lon):
        return ((lon - self.lon0) * self.kx, (lat - self.lat0) * self.ky)

    def _candidates(self, mode):
        """Knoten der groessten Komponente des Modus (kein Einrasten auf Inselstuecke)."""
        key = "car" if mode == "car" else "foot"
        if key not in self._snap:
            comps = self.g.components(key)
            nodes = comps[0] if comps else set()
            b = defaultdict(list)
            for n in sorted(nodes):
                x, y = self.xy[n]
                b[(int(x // self.CELL_M), int(y // self.CELL_M))].append(n)
            self._snap[key] = (nodes, b)
        return self._snap[key]

    def nearest(self, lat, lon, mode):
        """(Knoten, Abstand_m Luftlinie) des naechsten Knotens im Netz des Modus."""
        nodes, b = self._candidates(mode)
        if not nodes:
            return None, None
        x, y = self._xy(lat, lon)
        cx, cy = int(x // self.CELL_M), int(y // self.CELL_M)
        best, r = None, 0
        while True:
            for ix in range(cx - r, cx + r + 1):
                for iy in range(cy - r, cy + r + 1):
                    if max(abs(ix - cx), abs(iy - cy)) != r:
                        continue
                    for n in b.get((ix, iy), ()):
                        nx, ny = self.xy[n]
                        d = math.hypot(nx - x, ny - y)
                        if best is None or (d, n) < best:
                            best = (d, n)
            if best is not None and best[0] <= r * self.CELL_M:
                break
            r += 1
            if r > 4000:
                break
        if best is None:
            return None, None
        la, lo = self.g.nodes[best[1]]
        return best[1], h3util.distance_m(lat, lon, la, lo)


def use_graph(cw, graph):
    """Strassengraph der Zellwelt festlegen (Tests, vorgeladen)."""
    cw._travel_net = Net(graph)
    return cw._travel_net


def get_net(cw):
    net = getattr(cw, "_travel_net", None)
    if net is None:
        lock = getattr(cw, "_db_lock", None)
        if lock is not None:
            with lock:
                graph = cw.db.graph()
        else:
            graph = cw.db.graph()
        net = cw._travel_net = Net(graph)
    return net


# ------------------------------------------------------------------ Sperren
def _u(seed, eid):
    return zlib.crc32(f"{seed}|block|{eid}".encode()) / 4294967296.0


def block_p(mode, hw, length_m):
    lam = BLOCK_LAMBDA_M[mode]
    return 1.0 - math.exp(-length_m / lam.get(hw, lam["default"]))


def is_blocked(seed, edge, mode):
    """Kante fuer das Verkehrsmittel gesperrt? Deterministisch aus Seed und Kante."""
    return _u(seed, edge["eid"]) < block_p(mode, edge["hw"], edge["length_m"])


def block_kind(seed, edge, mode):
    kinds = BLOCK_KINDS[mode]
    return kinds[zlib.crc32(f"{seed}|bk|{edge['eid']}".encode()) % len(kinds)]


# ------------------------------------------------------------------ Routen
def _speed_m_min(mode, hw):
    if mode == "foot":
        return FOOT_KMH * 1000.0 / 60.0
    if mode == "bicycle":
        return BIKE_KMH * 1000.0 / 60.0
    return CAR_KMH.get(hw, CAR_KMH_DEFAULT) * CAR_FACTOR * 1000.0 / 60.0


def _vmax_m_min(mode):
    return {"foot": FOOT_KMH, "bicycle": BIKE_KMH, "car": 110.0 * CAR_FACTOR}[mode] * 1000.0 / 60.0


def route(net, a, b, mode, seed=None, extra_blocked=None, cap_kmh=None, factor=None):
    """Schnellste Route a -> b (A*). ``seed`` None: Sperren ignorieren, sonst umgehen. Rueckgabe
    dict(nodes, eids, length_m, minutes) oder None. ``minutes`` = unbeladen.
    Fahrzeug-Fahrten (#97): ``extra_blocked`` (Menge Kanten-IDs, z. B. Unfallszenen) sperrt immer,
    ``cap_kmh`` begrenzt das Strassentempo (Traktor), ``factor`` ersetzt ``CAR_FACTOR``."""
    adj = net.g.adjacency("car" if mode == "car" else "foot")
    if a == b:
        return {"nodes": [a], "eids": [], "length_m": 0.0, "minutes": 0.0}
    vmax = _vmax_m_min(mode)
    if mode == "car" and (cap_kmh or factor):
        vmax = min(110.0, cap_kmh or 110.0) * (factor or CAR_FACTOR) * 1000.0 / 60.0
    bx, by = net.xy[b]
    memo = {}
    best = {a: 0.0}
    prev = {}
    pq = [(0.0, 0.0, a)]
    while pq:
        _f, g, n = heapq.heappop(pq)
        if n == b:
            nodes, eids = [b], []
            while nodes[-1] != a:
                p, eid = prev[nodes[-1]]
                nodes.append(p)
                eids.append(eid)
            nodes.reverse()
            eids.reverse()
            length = sum(net.by_eid[e]["length_m"] for e in eids)
            return {"nodes": nodes, "eids": eids, "length_m": length, "minutes": g}
        if g > best.get(n, 1e18):
            continue
        for m, w, eid in adj.get(n, ()):
            e = net.by_eid[eid]
            if extra_blocked and eid in extra_blocked:
                continue
            if seed is not None:
                bl = memo.get(eid)
                if bl is None:
                    bl = memo[eid] = is_blocked(seed, e, mode)
                if bl:
                    continue
            sp = _speed_m_min(mode, e["hw"])
            if mode == "car" and (cap_kmh or factor):
                kmh = min(CAR_KMH.get(e["hw"], CAR_KMH_DEFAULT), cap_kmh or 1e9)
                sp = kmh * (factor or CAR_FACTOR) * 1000.0 / 60.0
            ng = g + w / sp
            if ng < best.get(m, 1e18):
                best[m] = ng
                prev[m] = (n, eid)
                mx, my = net.xy[m]
                heapq.heappush(pq, (ng + math.hypot(mx - bx, my - by) / vmax, ng, m))
    return None


def polyline(net, r):
    """Route als [[lat, lon], ...] (volle Genauigkeit der Kantengeometrie)."""
    pts = []
    for n, m, eid in zip(r["nodes"], r["nodes"][1:], r["eids"]):
        e = net.by_eid[eid]
        geom = e["geom"] if e["a"] == n else e["geom"][::-1]
        for p in geom:
            if not pts or pts[-1] != [p[0], p[1]]:
                pts.append([p[0], p[1]])
    if not pts and r["nodes"]:
        la, lo = net.g.nodes[r["nodes"][0]]
        pts = [[la, lo]]
    return pts


def thin(pts, limit=MAX_POLYLINE):
    """Gleichmaessig ausduennen (Anfang/Ende bleiben), fuer die Anzeige."""
    if len(pts) <= limit:
        return [[round(p[0], 6), round(p[1], 6)] for p in pts]
    step = (len(pts) - 1) / (limit - 1)
    keep = sorted({round(i * step) for i in range(limit)} | {len(pts) - 1})
    return [[round(pts[i][0], 6), round(pts[i][1], 6)] for i in keep]


def _point_at(net, r, frac):
    """Punkt (lat, lon) bei Anteil ``frac`` der Routenlaenge."""
    pts = polyline(net, r)
    if len(pts) < 2:
        return pts[0] if pts else None
    segs = [h3util.distance_m(p[0], p[1], q[0], q[1]) for p, q in zip(pts, pts[1:])]
    want = frac * sum(segs)
    acc = 0.0
    for p, q, s in zip(pts, pts[1:], segs):
        if acc + s >= want and s > 0:
            t = (want - acc) / s
            return [p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t]
        acc += s
    return pts[-1]


# ------------------------------------------------------------------ Position, Ziel
def _cw(sim):
    return getattr(sim.world, "cells", None)


def player_cell(sim):
    n = sim.world.nodes[sim.pos]
    return n.cell or sim.world.home_cell


def player_ll(sim):
    """(lat, lon) der Figur: Kachelposition des Aussenknotens, sonst Zellmitte."""
    cw, w = _cw(sim), sim.world
    n = w.nodes[sim.pos]
    cell = n.cell or w.home_cell
    if n.pos and n.frame is None and n.kind in ("outside", "outdoor") and cw.is_materialized(cell):
        gx, gy = cw.global_tile(cell, (n.pos[0], n.pos[1]))
        return cw.frame.to_ll((gx + 0.5) * TILE_M, (gy + 0.5) * TILE_M), cell
    return h3util.cell_center(cell), cell


def resolve_destination(cw, spec):
    """Ziel-Angabe ``{place | cell | lat+lon}`` -> dict(kind, id, cell, lat, lon, type, name, cells)."""
    spec = spec or {}
    if spec.get("place"):
        pid = str(spec["place"])
        lock = getattr(cw, "_db_lock", None)
        row = None
        if lock is not None:
            lock.acquire()
        try:
            if pid[:1] == "n":
                r = cw.db.con.execute("SELECT * FROM pois WHERE pid=?", (pid,)).fetchone()
                if r:
                    tags = json.loads(r["tags"]) if isinstance(r["tags"], str) else r["tags"]
                    row = {"lat": r["lat"], "lon": r["lon"], "cell": r["cell"], "tags": tags,
                           "type": tags.get("shop") or tags.get("amenity") or "poi"}
            else:
                b = cw.db.building(pid)
                if b:
                    pois = [p for p in cw.db.pois_in_cell(b["cell"]) if p["bid"] == pid]
                    try:
                        typ = cw.place_type(b, pois)
                    except Exception:  # noqa: BLE001
                        typ = "building"
                    row = {"lat": b["lat"], "lon": b["lon"], "cell": b["cell"], "tags": dict(b["tags"]),
                           "type": typ}
        finally:
            if lock is not None:
                lock.release()
        if row is None:
            raise TravelError(f"unbekannter Ort {pid}", 404)
        return {"kind": "place", "id": pid, "cell": row["cell"], "lat": row["lat"], "lon": row["lon"],
                "type": row["type"], "name": (row["tags"] or {}).get("name")}
    if spec.get("cell"):
        c = str(spec["cell"])
        try:
            lat, lon = h3util.cell_center(c)
        except Exception as e:  # noqa: BLE001
            raise TravelError(f"ungueltige Zelle {c}") from e
        return {"kind": "cell", "id": c, "cell": c, "lat": lat, "lon": lon, "type": "cell", "name": None}
    if spec.get("lat") is not None and spec.get("lon") is not None:
        lat, lon = float(spec["lat"]), float(spec["lon"])
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise TravelError("Koordinaten ausserhalb des gueltigen Bereichs")
        return {"kind": "point", "id": None, "cell": h3util.cell_at(lat, lon), "lat": lat, "lon": lon,
                "type": "point", "name": None}
    raise TravelError("Ziel angeben: place, cell oder lat+lon")


# ------------------------------------------------------------------ Fahrzeuge
def vehicles(sim):
    """``sim.vehicles``: id -> dict(kind, cell, [model, fuel_level]); beim ersten Zugriff
    deterministisch aus dem Seed angelegt (Haushaltsauto/-rad am Wohnort)."""
    v = getattr(sim, "vehicles", None)
    if v is None:
        v = sim.vehicles = {}
        home = sim.world.home_cell
        r = random.Random(f"{sim.seed}|vehicles")
        if r.random() < HAS_CAR_P:
            v["car1"] = {"kind": "car", "model": r.choice(CAR_MODELS), "cell": home,
                         "fuel_level": round(r.uniform(0.25, 0.7), 2)}
        if r.random() < HAS_BIKE_P:
            v["bike1"] = {"kind": "bicycle", "cell": home}
    return v


def fuel_info(model):
    """(Tankgroesse_l, Liter je km) aus der Objekt-DB (Rueckfall: Kompaktwagen)."""
    cap, per_h = 50.0, 4.0
    try:
        f = CAT.get().recs[model]["game"].get("fuel")
        if f:
            cap, per_h = float(f["capacity"]), float(f.get("per_h") or per_h)
    except Exception:  # noqa: BLE001
        pass
    return cap, per_h / CAR_AVG_KMH


def _canisters(sim):
    return [s for s in sim.inv if s["item"] == "fuel_canister"]


def canister_l(sim):
    return sum(CANISTER_L * s["qty"] * ((s.get("state") or {}).get("fill_level", 1.0))
               for s in _canisters(sim))


def has_car_key(sim):
    return sim.has_key_for("car") or bool(sim.count("car_key"))


def _dist_cells_m(cw, a, b):
    if a == b:
        return 0.0
    (ax, ay), (bx, by) = cw.frame.center_m(a), cw.frame.center_m(b)
    return math.hypot(ax - bx, ay - by)


def _near(sim, vcell, cell):
    return vcell is not None and _dist_cells_m(_cw(sim), vcell, cell) <= CAR_NEAR_M


def vehicle_view(sim):
    cw = _cw(sim)
    here = player_cell(sim)
    out = []
    for vid, v in sorted(vehicles(sim).items()):
        lat, lon = h3util.cell_center(v["cell"]) if v.get("cell") else (None, None)
        d = {"id": vid, "kind": v["kind"], "cell": v.get("cell"), "lat": lat, "lon": lon,
             "nearby": bool(v.get("cell")) and cw is not None and _near(sim, v["cell"], here)}
        if v["kind"] == "car":
            cap, lpk = fuel_info(v["model"])
            d.update(model=v["model"], fuel_level=round(v["fuel_level"], 3),
                     fuel_l=round(v["fuel_level"] * cap, 1), capacity_l=cap,
                     l_per_100km=round(lpk * 100, 1), has_key=has_car_key(sim))
        out.append(d)
    return out


def _find_vehicle(sim, kind):
    here = player_cell(sim)
    cands = [(vid, v) for vid, v in sorted(vehicles(sim).items())
             if v["kind"] == kind and _near(sim, v.get("cell"), here)]
    return cands[0] if cands else (None, None)


def _bike_in_pack(sim):
    return any(s["item"] in BIKE_ITEMS for s in sim.inv + sim.personal)


# ------------------------------------------------------------------ Plan
def _load_frac(sim, mode):
    mass = sim.load()
    if mode == "bicycle":
        mass -= sum(IT.info(s["item"])["mass"] * s["qty"] for s in sim.inv if s["item"] in BIKE_ITEMS)
    return min(1.0, max(0.0, mass) / max(1.0, sim.capacity()))


def _costs(sim, mode, route_min, route_km, access_m):
    """(Minuten, km-Aequivalent Durst) inkl. Last und Zu-/Abgang zu Fuss."""
    from . import sim as S
    frac = _load_frac(sim, mode)
    access_km = access_m / 1000.0
    access_min = access_km / FOOT_KMH * 60.0 * (1.0 + S.LOAD_SLOWDOWN * _load_frac(sim, "foot"))
    if mode == "foot":
        slow = 1.0 + S.LOAD_SLOWDOWN * frac
        return route_min * slow + access_min, route_km + access_km
    if mode == "bicycle":
        slow = 1.0 + S.LOAD_SLOWDOWN * BIKE_LOAD_SHARE * frac
        return route_min * slow + access_min, route_km * BIKE_THIRST_KM + access_km
    return route_min + access_min, access_km


def _needs_after(sim, minutes, km_eq):
    from . import sim as S
    f = minutes / float(C.MINUTES_PER_DAY)
    return {"hunger": max(0.0, sim.hunger - S.HUNGER_LOSS_PER_DAY * f),
            "thirst": max(0.0, sim.thirst - S.THIRST_LOSS_PER_DAY * f - S.THIRST_ACTIVITY_PER_KM * km_eq),
            "sleep": max(0.0, sim.sleep_need - S.SLEEP_LOSS_PER_DAY * f)}


def _prepare(sim, spec):
    cw = _cw(sim)
    if cw is None:
        raise TravelError("Reisen gibt es nur in der Hex-Welt (Server mit --cells)", 409)
    dest = resolve_destination(cw, spec)
    lo, origin_cell = player_ll(sim)
    net = get_net(cw)
    return cw, net, dest, {"lat": lo[0], "lon": lo[1], "cell": origin_cell}


def _mode_plan(sim, cw, net, origin, dest, mode):
    """Plan eines Modus (Dict) + internes ``_route`` fuer ``go``."""
    base = {"mode": mode, "available": False, "reason": None}
    veh = None
    if mode == "bicycle":
        vid, v = _find_vehicle(sim, "bicycle")
        if vid is None and not _bike_in_pack(sim):
            base["reason"] = "kein Fahrrad in der Naehe"
            return base
        veh = vid
    if mode == "car":
        vid, v = _find_vehicle(sim, "car")
        if vid is None:
            base["reason"] = "kein Auto in der Naehe"
            return base
        if not has_car_key(sim):
            base["reason"] = "kein Autoschluessel"
            return base
        veh = vid
    a, da = net.nearest(origin["lat"], origin["lon"], mode)
    b, db_ = net.nearest(dest["lat"], dest["lon"], mode)
    if a is None or b is None:
        base["reason"] = "kein Strassennetz fuer dieses Verkehrsmittel"
        return base
    seed = sim.seed
    free = route(net, a, b, mode)
    if free is None:
        base["reason"] = "kein Weg im Strassennetz"
        return base
    real = route(net, a, b, mode, seed)
    hits = [{"eid": e, "hw": net.by_eid[e]["hw"], "kind": block_kind(seed, net.by_eid[e], mode),
             "lat": round(_mid(net, e)[0], 6), "lon": round(_mid(net, e)[1], 6)}
            for e in free["eids"] if is_blocked(seed, net.by_eid[e], mode)]
    if real is None:
        base.update(reason="Der Weg ist versperrt, kein Umweg moeglich",
                    detour={"extra_m": None, "extra_min": None, "blocked": hits})
        return base
    access_m = ((da or 0.0) + (db_ or 0.0)) * ACCESS_DETOUR
    km = real["length_m"] / 1000.0
    minutes, km_eq = _costs(sim, mode, real["minutes"], km, access_m)
    after = _needs_after(sim, minutes, km_eq)
    costs = {"hunger": round(sim.hunger - after["hunger"], 4),
             "thirst": round(sim.thirst - after["thirst"], 4),
             "sleep": round(sim.sleep_need - after["sleep"], 4), "fuel_l": 0.0}
    out = dict(base, route={"nodes": len(real["nodes"]), "edges": len(real["eids"])},
               distance_m=round(real["length_m"] + access_m, 1), minutes=round(minutes, 1),
               costs=costs,
               after={k: round(v, 3) for k, v in after.items()},
               detour={"extra_m": round(real["length_m"] - free["length_m"], 1),
                       "extra_min": round(real["minutes"] - free["minutes"], 1), "blocked": hits},
               polyline=thin(polyline(net, real)), vehicle=veh, warnings=[],
               _route=real, _minutes=minutes, _km_eq=km_eq)
    out["available"] = True
    low = [k for k, v in after.items() if v < WARN_BELOW]
    if low:
        out["warnings"].append("Danach sehr niedrig: " + ", ".join(
            {"hunger": "Hunger", "thirst": "Durst", "sleep": "Schlaf"}[k] for k in low))
    if mode == "car":
        cap, lpk = fuel_info(sim.vehicles[veh]["model"])
        need = km * lpk * CAR_RESERVE
        tank = sim.vehicles[veh]["fuel_level"] * cap
        have = tank + canister_l(sim)
        costs["fuel_l"] = round(km * lpk, 2)
        out["fuel"] = {"need_l": round(need, 2), "tank_l": round(tank, 2),
                       "canister_l": round(canister_l(sim), 2), "capacity_l": cap}
        if need > have + 1e-9:
            out["available"] = False
            out["reason"] = (f"Treibstoff reicht nicht: braucht {need:.1f} l, "
                             f"vorhanden {have:.1f} l")
        elif need > cap + 1e-9:
            out["available"] = False
            out["reason"] = f"Eine Tankfuellung reicht nicht fuer die Strecke ({need:.1f} l > {cap:.0f} l)"
    if mode == "bicycle":
        out["vehicle_in_pack"] = veh is None
    return out


def _mid(net, eid):
    e = net.by_eid[eid]
    g = e["geom"]
    return g[len(g) // 2]


def _public(m):
    return {k: v for k, v in m.items() if not k.startswith("_")}


def plan(sim, spec, modes=None):
    """Plan je Verkehrsmittel (nur lesend). ``modes`` None = alle. Einzel-Ausschnitt: nicht verfuegbar."""
    if _cw(sim) is None:
        return {"available": False, "reason": "Reisen gibt es nur in der Hex-Welt (Server mit --cells)",
                "modes": {}}
    cw, net, dest, origin = _prepare(sim, spec)
    air = h3util.distance_m(origin["lat"], origin["lon"], dest["lat"], dest["lon"])
    res = {"available": True, "reason": None, "origin": origin,
           "destination": dict(dest, materialized=_dest_materialized(cw, dest)),
           "air_m": round(air, 1), "modes": {}, "recommended": None}
    for mode in (modes or MODES):
        res["modes"][mode] = _public(_mode_plan(sim, cw, net, origin, dest, mode))
    ok = [(m["minutes"], k) for k, m in res["modes"].items() if m["available"]]
    res["recommended"] = min(ok)[1] if ok else None
    if not ok:
        res["reason"] = "Kein Verkehrsmittel moeglich"
    return res


def _dest_materialized(cw, dest):
    if dest["kind"] == "place":
        try:
            with cw._db_lock:
                cells = (cw.db.building_cells(dest["id"]) if dest["id"][:1] != "n"
                         else [dest["cell"]])
        except Exception:  # noqa: BLE001
            cells = [dest["cell"]]
        return all(cw.is_materialized(c) for c in cells or [dest["cell"]])
    return cw.is_materialized(dest["cell"])


def status(sim):
    """Zustand fuer die Karte: Position, Fahrzeuge, letzte Fahrten."""
    cw = _cw(sim)
    if cw is None:
        return {"available": False, "reason": "Reisen gibt es nur in der Hex-Welt (Server mit --cells)"}
    (lat, lon), cell = player_ll(sim)
    return {"available": True, "reason": None, "position": {"cell": cell, "lat": lat, "lon": lon},
            "vehicles": vehicle_view(sim), "carried_fuel_l": round(canister_l(sim), 2),
            "has_car_key": has_car_key(sim), "bike_in_pack": _bike_in_pack(sim),
            "trips": list(getattr(sim, "trips", []))[-10:]}


# ------------------------------------------------------------------ Ereignisse
def load_events(path=None):
    with open(path or EVENTS_PATH, encoding="utf-8") as f:
        return json.load(f)


def schedule_events(seed, trip_no, key, mode, minutes, defs=None):
    """Deterministische Ereignisse einer Fahrt: Liste (Zeitpunkt_min, Def) aufsteigend."""
    defs = defs or load_events()
    r = random.Random(f"{seed}|trip|{trip_no}|{key}|{mode}")
    slices = max(1, int(math.ceil(minutes / 30.0)))
    sl_h = minutes / slices / 60.0
    out, used = [], set()
    for k in range(slices):
        for d in defs["events"]:
            if mode not in d["modes"]:
                continue
            p = 1.0 - math.exp(-d["rate_per_h"] * sl_h)
            hit = r.random() < p
            at = (k + r.random()) / slices * minutes
            if hit and not (d.get("once") and d["id"] in used):
                used.add(d["id"])
                out.append((at, d))
    out.sort(key=lambda x: (x[0], x[1]["id"]))
    return out[:defs.get("max_per_trip", 4)]


def _apply_event(sim, d, r, act, trip_no, k):
    """Wirkungen eines Ereignisses ueber Sim-Kern-Funktionen. Rueckgabe (Text, zusaetzliche Min)."""
    text, extra = d["text"], 0.0
    for ef in d["effects"]:
        kind = ef["kind"]
        if kind == "delay" and sim.alive:
            m = round(r.uniform(*ef["minutes"]), 1)
            sim._advance(m, act, 0.0)
            extra += m
        elif kind == "mood" and sim.alive:
            sim.add_mood(ef["delta"])
        elif kind == "drain" and sim.alive:
            sim.drain(ef["resource"], ef["amount"])
        elif kind == "stat":
            sim.stats[ef["key"]] += 1
        elif kind == "find" and sim.alive:
            items = ef["items"]
            it = r.choices([i[0] for i in items], weights=[i[2] for i in items])[0]
            qty = max(1, int([i for i in items if i[0] == it][0][1]))
            if sim.load() + IT.info(it)["mass"] * qty <= sim.capacity() + 1e-9:
                sim._add_inv(sim._stack(it, qty))
                sim.ledger["source"][("roadside", it)] += qty
                sim.stats["travel_finds"] += 1
                text += f" Du nimmst mit: {de(it)}."
            else:
                text += " Du kannst nichts mehr tragen und laesst es liegen."
    return text, extra


# ------------------------------------------------------------------ Fahrt
def _pour(sim, vehicle, cap, need_l):
    """Reservekanister in den Tank fuellen, bis ``need_l`` reicht. Rueckgabe Minuten."""
    minutes = 0.0
    for s in _canisters(sim):
        tank = vehicle["fuel_level"] * cap
        if tank >= need_l - 1e-9 or tank >= cap - 1e-9:
            break
        for _ in range(s["qty"]):
            fill = (s.get("state") or {}).get("fill_level", 1.0)
            if fill <= 0 or tank >= need_l - 1e-9:
                continue
            take = min(cap - tank, CANISTER_L * fill)
            if take <= 1e-9:
                break
            vehicle["fuel_level"] = min(1.0, (tank + take) / cap)
            s.setdefault("state", {})["fill_level"] = max(0.0, fill - take / CANISTER_L)
            tank = vehicle["fuel_level"] * cap
            minutes += POUR_MIN_PER_CANISTER
            if s["qty"] > 1:     # mehrere gleiche Kanister teilen sich den Zustand: nur der Stapel
                break
    return minutes


def _entrance_tile(sim, cw, cell, dest):
    """Kachel am Eingang des Ziels im Raster der Zielzelle (sonst Rasterfreie Mitte)."""
    w = sim.world
    gr = w.cell_grids.get(cell)
    ex = cw.export(cell)
    W = ex["width"]
    clear = gr.clear[None] if gr else None
    tx, ty = W // 2, W // 2
    if dest["kind"] == "place":
        b = next((b for b in ex["buildings"] if b.get("osm") == dest["id"]), None)
        if b is not None and b.get("front_door"):
            fx, fy, fw, fh = b["front_door"][:4]
            pt = (int(fx + fw // 2), int(fy + fh // 2))
            if b.get("frame") is not None and gr is not None:
                pt = gr.world_anchor(b["frame"], pt)
            tx, ty = pt
    elif dest["kind"] == "point":
        px, py = cw.frame.to_m(dest["lat"], dest["lon"])
        ox, oy = ex["cell"]["origin_tile"]
        tx, ty = int(px / TILE_M) - ox, int(py / TILE_M) - oy
    tx, ty = max(0, min(W - 1, tx)), max(0, min(W - 1, ty))
    if clear is not None:
        for r in range(0, 60):
            best = None
            for y in range(max(0, ty - r), min(W, ty + r + 1)):
                for x in range(max(0, tx - r), min(W, tx + r + 1)):
                    if max(abs(x - tx), abs(y - ty)) == r and clear[y * W + x]:
                        d = (x - tx) ** 2 + (y - ty) ** 2
                        if best is None or (d, y, x) < best:
                            best = (d, y, x)
            if best:
                return best[2], best[1]
    return tx, ty


def _arrive(sim, cw, dest):
    """Zielzellen anlegen, Weltgraph nachziehen, Figur an den Eingang setzen."""
    if dest["kind"] == "place":
        new = cw.materialize_place(dest["id"])
    else:
        new = cw.materialize([dest["cell"]])
    sim.world.sync_cells()
    cell = dest["cell"]
    if not cw.is_materialized(cell):
        cell = next(iter(cw.materialized()))
    tile = _entrance_tile(sim, cw, cell, dest)
    node = sim.world.node_at_tile(tile[0], tile[1], cell=cell)
    return new, cell, tile, node


def go(sim, spec, mode):
    """Fahrt ausfuehren (Sim-Kern). Rueckgabe dict(ok, reason, minutes, events, arrival, ...).
    ``events``: [{kind: "travel", text, at_min, lat, lon, id}]."""
    if mode not in MODES:
        raise TravelError(f"unbekanntes Verkehrsmittel {mode}")
    if not sim.alive:
        return {"ok": False, "reason": "tot", "minutes": 0.0, "events": []}
    cw, net, dest, origin = _prepare(sim, spec)
    mp = _mode_plan(sim, cw, net, origin, dest, mode)
    if not mp["available"]:
        return {"ok": False, "reason": mp["reason"] or "nicht moeglich", "minutes": 0.0, "events": [],
                "plan": _public(mp)}
    if h3util.distance_m(origin["lat"], origin["lon"], dest["lat"], dest["lon"]) < 60.0:
        return {"ok": False, "reason": "Das Ziel ist schon hier", "minutes": 0.0, "events": []}
    # Ziel anlegen (vor dem Buchen: scheitert es, bleibt alles unveraendert)
    try:
        new, arr_cell, tile, node = _arrive(sim, cw, dest)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"Ziel nicht anlegbar: {e}", "minutes": 0.0, "events": []}
    r = mp["_route"]
    act = ACT[mode]
    t0 = sim.t
    veh = sim.vehicles.get(mp["vehicle"]) if mp.get("vehicle") else None
    veh_car = veh if (veh is not None and veh["kind"] == "car") else None
    cap, lpk = fuel_info(veh["model"]) if (mode == "car" and veh_car) else (0.0, 0.0)
    burn_l = r["length_m"] / 1000.0 * lpk
    if mode == "car":
        pour = _pour(sim, veh, cap, burn_l * CAR_RESERVE)
        if pour:
            sim._advance(pour, "refuel", 0.0)
    trip_no = len(getattr(sim, "trips", []))
    base_min = mp["_minutes"]
    evs = schedule_events(sim.seed, trip_no, dest["id"] or dest["cell"], mode, base_min)
    er = random.Random(f"{sim.seed}|tripfx|{trip_no}|{mode}")
    km_eq, done, events, extra_total = mp["_km_eq"], 0.0, [], 0.0
    plan_min = base_min
    for at, d in evs + [(base_min, None)]:
        seg = max(0.0, min(at, base_min) - done)
        if seg > 1e-9 and sim.alive:
            sim._advance(seg, act, km_eq * seg / plan_min if plan_min else 0.0)
            if mode == "car" and veh_car:
                veh["fuel_level"] = max(0.0, veh["fuel_level"] - burn_l * seg / plan_min / cap)
                sim.stats_f["fuel_burned_l"] += burn_l * seg / plan_min
            done += seg
        if d is None or not sim.alive:
            continue
        pt = _point_at(net, r, min(1.0, done / plan_min if plan_min else 1.0))
        text, extra = _apply_event(sim, d, er, act, trip_no, len(events))
        extra_total += extra
        events.append({"kind": "travel", "id": d["id"], "text": text, "at_min": round(done, 1),
                       "lat": round(pt[0], 6) if pt else None, "lon": round(pt[1], 6) if pt else None})
    minutes = sim.t - t0
    died = not sim.alive
    rec = {"t": t0, "mode": mode, "to": dest["id"] or dest["cell"], "minutes": round(minutes, 1),
           "km": round(r["length_m"] / 1000.0, 2), "fuel_l": round(burn_l if mode == "car" else 0.0, 2),
           "events": [e["id"] for e in events], "arrived": not died}
    if not hasattr(sim, "trips"):
        sim.trips = []
    sim.trips.append(rec)
    sim.stats["trips"] += 1
    sim.stats_f["travel_km"] += r["length_m"] / 1000.0
    if died:
        sim._ok("travel", (mode, dest["id"] or dest["cell"]), minutes, died=True)
        return {"ok": True, "died": True, "arrived": False, "reason": None, "minutes": round(minutes, 1),
                "events": events, "arrival": None}
    sim.pos = node
    sim.visited.add(node)
    if veh and mp.get("vehicle"):
        veh["cell"] = arr_cell
    sim.stats["street_trips"] += 1
    sim._ok("travel", (mode, dest["id"] or dest["cell"]), minutes)
    return {"ok": True, "died": False, "arrived": True, "reason": None, "minutes": round(minutes, 1),
            "distance_m": mp["distance_m"], "mode": mode,
            "fuel_used_l": rec["fuel_l"], "fuel_left_l": round(veh["fuel_level"] * cap, 2) if mode == "car" else None,
            "detour": mp["detour"], "events": events, "extra_event_min": round(extra_total, 1),
            "arrival": {"cell": arr_cell, "tile": [int(tile[0]), int(tile[1])], "node": node,
                        "node_name": sim.world.nodes[node].name, "new_cells": new,
                        "destination": dest}}


def audit(sim):
    """Sicherheitsnetz: Tankfuellstand 0..1 (Treibstoff ist kein Ledger-Gegenstand)."""
    from .sim import LedgerError
    for vid, v in (getattr(sim, "vehicles", None) or {}).items():
        if "fuel_level" in v and not (-1e-9 <= v["fuel_level"] <= 1 + 1e-9):
            raise LedgerError(f"Tankfuellstand von {vid} ausserhalb 0..1")
