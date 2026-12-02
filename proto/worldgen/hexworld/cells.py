"""Hex-Welt 2 (#88): Hexfelder (H3 Stufe 10) bei Bedarf anlegen und speichern.

Koordinatenmodell ("Zelle + lokaler Versatz" im gemeinsamen metrischen System)
  * Gemeinsames System: lokale Projektion um den Start (``lat0``/``lon0``), x nach Osten, y nach
    Sueden, Meter; globale Kachel = Meter / ``TILE_M`` (0,25 m).
  * Jede angelegte Zelle ist ein **normaler Export** im bestehenden Format (800 x 800 Kacheln,
    ``frames``/``portals``/``levels``/Raeume wie bisher, alles in lokalen Kacheln der Zelle). Die
    lokale Kachel (0, 0) liegt auf der globalen Kachel ``cell.origin_tile`` (ganzzahlig, aus der
    Zellmitte auf das Raster gerastet): ``global = lokal + origin_tile``. Dadurch laufen
    Rahmen/Portale/Nav-Code unveraendert je Zelle; Zellgrenzen sind nur ein Versatz.
  * Besitz: Eine Zelle besitzt die Kacheln ihres Sechsecks plus einen Hof um ihre eigenen
    Gebaeude, abzueglich der Grundrisse fremder Gebaeude. Alles andere ist ``void`` (Boden
    ``void``, Struktur ``void``: nicht begehbar, nicht gezeichnet). Strassen/Boden werden aus
    denselben globalen Daten gemalt und laufen darum nahtlos ueber die Grenze; Baeume sind
    positionsgebunden deterministisch.
  * Ein Gebaeude gehoert der Zelle seines Mittelpunkts und wird dort immer ganz erzeugt;
    beruehrte Nachbarzellen sparen den Grundriss aus.
  * Deterministisch aus Welt-Seed + Zell-ID (+ Quelldaten); einmal angelegt wird nie neu erzeugt
    (``CellStore``)."""
from __future__ import annotations

import gzip
import json
import math
import sqlite3
import threading
import time
from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..data import TILE_M
from ..osmworld import build as obuild
from ..osmworld import classify, geo, poiassign
from . import h3util
from . import store as hstore

CELL_VERSION = 1
SIZE = obuild.SIZE
C0 = obuild.C0
BOX_M = 110.0              # halbe Kantenlaenge des Abfragekastens um die Zellmitte
BUFFER_M = 10.0            # Hof um eigene Gebaeude, den die Zelle noch besitzt
WANT_TAGS = {"supermarket": ("supermarket", "department_store", "mall"),
             "pharmacy": ("pharmacy", "chemist")}
BIG_M = 90.0               # so weit darf ein eigenes Gebaeude ueber den Kasten hinausragen
PREFETCH_M = 45.0          # naeher als das an einer Nachbarzelle: Nachbar im Hintergrund anlegen


# ---------------------------------------------------------------- gemeinsames System
class GlobalFrame:
    """Lokale Projektion um den Start; Zellgeometrie und Kachel-Versaetze."""

    def __init__(self, lat0, lon0):
        self.lat0, self.lon0 = lat0, lon0

    def to_m(self, lat, lon):
        return geo.project(lat, lon, self.lat0, self.lon0)

    def to_ll(self, x, y):
        lat = self.lat0 - math.degrees(y / geo.R_EARTH)
        lon = self.lon0 + math.degrees(x / (geo.R_EARTH * math.cos(math.radians(self.lat0))))
        return lat, lon

    def cell_of_m(self, x, y, res=h3util.RES_DETAIL):
        return h3util.cell_at(*self.to_ll(x, y), res)

    def hex_m(self, cell):
        return h3util.cell_polygon_m(cell, self.lat0, self.lon0)

    def center_m(self, cell):
        return self.to_m(*h3util.cell_center(cell))

    def origin(self, cell, centre=None):
        """``origin_m`` (auf das Kachelraster gerasteter Rastermittelpunkt, globale Meter) und
        ``origin_tile`` (globale Kachel der lokalen Kachel (0, 0)). ``centre`` (globale Meter)
        verschiebt das Raster, damit ein grosses eigenes Gebaeude ganz hineinpasst; Standard =
        Zellmitte."""
        cx, cy = centre or self.center_m(cell)
        tx, ty = int(round(cx / TILE_M)), int(round(cy / TILE_M))
        return (tx * TILE_M, ty * TILE_M), (tx - C0, ty - C0)

    @staticmethod
    def tile_to_m(origin_tile, tile):
        """Globale Meter der Mitte einer lokalen Kachel (``origin_tile`` der Zelle)."""
        return (tile[0] + origin_tile[0] + 0.5) * TILE_M, (tile[1] + origin_tile[1] + 0.5) * TILE_M


def dist_to_hex(poly, x, y):
    """Abstand eines Punkts zum Sechseck (0 innerhalb)."""
    return 0.0 if geo.point_in_poly(x, y, poly) else geo.dist_point_poly(x, y, poly)


# ---------------------------------------------------------------- Quellen (Roh-Elemente)
def _el_bbox(e):
    pts = []
    if e["type"] == "node":
        pts = [(e["lat"], e["lon"])] if "lat" in e else []
    elif e["type"] == "way":
        pts = [(p["lat"], p["lon"]) for p in e.get("geometry") or [] if "lat" in p]
    else:
        for m in e.get("members", []):
            pts += [(p["lat"], p["lon"]) for p in m.get("geometry") or [] if "lat" in p]
    if not pts:
        return None
    la = [p[0] for p in pts]
    lo = [p[1] for p in pts]
    return min(la), min(lo), max(la), max(lo)


_TYPE_ORDER = {"node": 0, "way": 1, "relation": 2}


def _sorted(els):
    return sorted(els, key=lambda e: (_TYPE_ORDER.get(e["type"], 9), e["id"]))


class ElementIndex:
    """Gitterindex ueber Overpass-artige Elemente; ``query(bbox)`` liefert die Elemente, deren
    Umschlag den Kasten (sued, west, nord, ost) schneidet."""

    def __init__(self, elements, bucket_deg=0.002):
        self.b = bucket_deg
        self.grid = {}
        for e in elements:
            bb = _el_bbox(e)
            if bb is None:
                continue
            for gy in range(int(math.floor(bb[0] / self.b)), int(math.floor(bb[2] / self.b)) + 1):
                for gx in range(int(math.floor(bb[1] / self.b)),
                                int(math.floor(bb[3] / self.b)) + 1):
                    self.grid.setdefault((gy, gx), []).append((bb, e))

    def query(self, box):
        s, w, n, o = box
        seen, out = set(), []
        for gy in range(int(math.floor(s / self.b)), int(math.floor(n / self.b)) + 1):
            for gx in range(int(math.floor(w / self.b)), int(math.floor(o / self.b)) + 1):
                for bb, e in self.grid.get((gy, gx), ()):
                    k = (e["type"], e["id"])
                    if k in seen or bb[2] < s or bb[0] > n or bb[3] < w or bb[1] > o:
                        continue
                    seen.add(k)
                    out.append(e)
        return _sorted(out)


class ListSource:
    """Quelle aus einer fertigen Element-Liste (Tests, Detail-Auszug); ``area`` = (sued, west,
    nord, ost), das die Liste abdeckt (None = ueberall)."""

    def __init__(self, elements, area=None):
        self.index = ElementIndex(elements)
        self.area = area

    def covers(self, box):
        a = self.area
        return a is None or (box[0] >= a[0] and box[1] >= a[1] and box[2] <= a[2] and box[3] <= a[3])

    def raw_for_box(self, box):
        return {"elements": self.index.query(box)}


class ExtractSource(ListSource):
    """Detail-Elemente aus lokalen PBF-Auszuegen fuer EINEN Umkreis (einmal gelesen, gecacht).
    Ein PBF-Durchlauf dauert Minuten; Zellen ausserhalb des Umkreises fallen auf die
    Uebersichtsdaten zurueck (``CompositeSource``)."""

    def __init__(self, files, lat, lon, radius_m, cache_dir=None, log=None):
        from . import extract as hx
        box = hx.bbox_around(lat, lon, radius_m)
        els, self.stats = hx.load_elements(files, box, "detail", cache_dir, log=log)
        super().__init__(els, (box[0] + 0.0004, box[1] + 0.0004, box[2] - 0.0004, box[3] - 0.0004))


class OverviewSource:
    """Notquelle aus der Uebersichts-DB: Gebaeude, Strassen, Flaechen und POI-Knoten (ohne
    Baeume, Zaeune, Eingangsdetails ausserhalb der POI-Liste)."""

    def __init__(self, db):
        self.db = db
        self.lock = threading.RLock()          # ``CellWorld`` ersetzt sie durch die DB-Sperre

    def covers(self, box):
        return True

    def raw_for_box(self, box):
        with self.lock:
            return self._raw_for_box(box)

    def _raw_for_box(self, box):
        db = self.db
        s, w, n, o = box
        la, lo = (s + n) / 2.0, (w + o) / 2.0
        c0 = h3util.cell_at(la, lo)
        k = max(2, int(math.ceil((n - s) * 111320.0 / 2 / (h3util.cell_edge_m() * 1.7))) + 1)
        cells = h3util.disk(c0, k)
        els, seen = [], set()

        def add(e):
            if (e["type"], e["id"]) not in seen:
                seen.add((e["type"], e["id"]))
                els.append(e)

        def geom(pts):
            return [{"lat": a, "lon": b} for a, b in pts]

        for c in cells:
            for b in db.buildings_in_cell(c):
                typ = "relation" if b["bid"][0] == "r" else "way"
                tags = dict(b["tags"])
                if typ == "relation":
                    add({"type": "relation", "id": int(b["bid"][1:]), "tags": tags,
                         "members": [{"type": "way", "role": "outer", "geometry": geom(b["geom"])}]})
                else:
                    add({"type": "way", "id": int(b["bid"][1:]), "tags": tags,
                         "geometry": geom(b["geom"])})
                for p in db.pois_of_building(b["bid"]):
                    if p["pid"][0] == "n":
                        add({"type": "node", "id": int(p["pid"][1:]), "lat": p["lat"],
                             "lon": p["lon"], "tags": p["tags"]})
            for r in db.roads_in_cell(c):
                add({"type": "way", "id": int(r["rid"][1:]), "tags": r["tags"],
                     "geometry": geom(r["geom"])})
            for a in db.areas_in_cell(c):
                add({"type": "way", "id": int(a["aid"][1:]), "tags": a["tags"],
                     "geometry": geom(a["geom"])})
            for p in db.pois_in_cell(c):
                if p["pid"][0] != "n":
                    continue
                add({"type": "node", "id": int(p["pid"][1:]), "lat": p["lat"], "lon": p["lon"],
                     "tags": p["tags"]})
        return {"elements": _sorted([e for e in els if _intersects(e, box)])}


def _intersects(e, box):
    bb = _el_bbox(e)
    return bb is not None and not (bb[2] < box[0] or bb[0] > box[2] or bb[3] < box[1] or bb[1] > box[3])


class CompositeSource:
    """Erste Quelle, die den Kasten abdeckt (Detail vor Uebersicht)."""

    def __init__(self, *sources):
        self.sources = sources

    def covers(self, box):
        return any(s.covers(box) for s in self.sources)

    def raw_for_box(self, box):
        for s in self.sources:
            if s.covers(box):
                return s.raw_for_box(box)
        raise ValueError("keine Quelle deckt den Kasten ab")


# ---------------------------------------------------------------- Besitz aus Roh-Elementen
def _building_ring(e):
    """Aussenring (lat/lon, offen) eines Gebaeude-Elements wie im Uebersichts-Bestand (store.py)
    oder None."""
    t = e.get("tags") or {}
    if "building" not in t:
        return None
    if e["type"] == "way":
        geom = e.get("geometry") or []
        if t["building"] == "no" or len(geom) < 4 or not hstore._closed(geom):
            return None
        return hstore._ring(geom)[:-1]
    if e["type"] == "relation":
        rings = [hstore._ring(m["geometry"]) for m in e.get("members", [])
                 if m.get("type") == "way" and m.get("geometry")
                 and m.get("role") in ("outer", "") and hstore._closed(m["geometry"])]
        if not rings:
            return None
        ring = max(rings, key=lambda r: geo.poly_area(
            [geo.project(a, b, r[0][0], r[0][1]) for a, b in r]))
        return ring[:-1]
    return None


_PURPOSE_KEYS = ("shop", "amenity", "craft", "office")
_PURPOSE_BUILDINGS = {"retail", "supermarket", "commercial", "kiosk", "shop", "mall", "industrial",
                      "warehouse", "factory", "hospital", "school", "clinic", "public", "civic",
                      "government", "university", "college", "hangar", "workshop", "depot"}


def _purpose_tags(t):
    """Grobe Vorab-Erkennung eines Zweck-Gebaeudes (Laden, Betrieb, Schule ...) aus den OSM-Tags."""
    return t.get("building") in _PURPOSE_BUILDINGS or any(k in t for k in _PURPOSE_KEYS)


def building_owner(e, lat0):
    """Besitzer-Zelle (Stufe 10) des Gebaeude-Elements ``e`` (Mittelpunkt-Regel) oder None."""
    ring = _building_ring(e)
    if ring is None or len(ring) < 3:
        return None
    return hstore._cells(*hstore._centroid_ll(ring, lat0))[0]


# ---------------------------------------------------------------- Speicher
class CellStore:
    """Persistenter Spielzustand der Hex-Welt (SQLite): angelegte Zellen samt Detail und
    spaeteren Aenderungen. ``cells``: Export je Zelle (gzip-JSON, nie ueberschrieben);
    ``cell_state``: veraenderlicher Zustand je Zelle und Schluessel (JSON); ``meta``."""

    def __init__(self, path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(self.path, check_same_thread=False)
        self.lock = threading.RLock()
        with self.lock:
            self.con.executescript("""
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS cells(cell TEXT PRIMARY KEY, version INTEGER, gen_s REAL,
    summary TEXT, data BLOB);
CREATE TABLE IF NOT EXISTS cell_state(cell TEXT, k TEXT, v TEXT, PRIMARY KEY(cell, k));""")
            self.con.commit()

    def close(self):
        with self.lock:
            self.con.close()

    def meta(self, k, default=None):
        with self.lock:
            r = self.con.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_meta(self, k, v):
        with self.lock:
            self.con.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (k, json.dumps(v)))
            self.con.commit()

    def has(self, cell):
        with self.lock:
            return self.con.execute("SELECT 1 FROM cells WHERE cell=?", (cell,)).fetchone() is not None

    def get(self, cell):
        with self.lock:
            r = self.con.execute("SELECT data FROM cells WHERE cell=?", (cell,)).fetchone()
        return json.loads(gzip.decompress(r[0]).decode("utf-8")) if r else None

    def put(self, cell, export, gen_s):
        """Einmal anlegen; eine vorhandene Zelle wird NIE ersetzt (False dann)."""
        blob = gzip.compress(json.dumps(export, separators=(",", ":")).encode("utf-8"), 3)
        summ = json.dumps(cell_summary(export), separators=(",", ":"))
        with self.lock:
            cur = self.con.execute("INSERT OR IGNORE INTO cells VALUES(?,?,?,?,?)",
                                   (cell, CELL_VERSION, gen_s, summ, blob))
            self.con.commit()
            return cur.rowcount == 1

    def cells(self):
        with self.lock:
            return [r[0] for r in self.con.execute("SELECT cell FROM cells ORDER BY cell")]

    def summary(self, cell):
        with self.lock:
            r = self.con.execute("SELECT summary, gen_s FROM cells WHERE cell=?", (cell,)).fetchone()
        if not r:
            return None
        d = json.loads(r[0])
        d["gen_s"] = r[1]
        return d

    def state(self, cell, k, default=None):
        with self.lock:
            r = self.con.execute("SELECT v FROM cell_state WHERE cell=? AND k=?", (cell, k)).fetchone()
        return json.loads(r[0]) if r else default

    def set_state(self, cell, k, v):
        with self.lock:
            self.con.execute("INSERT OR REPLACE INTO cell_state VALUES(?,?,?)",
                             (cell, k, json.dumps(v, separators=(",", ":"))))
            self.con.commit()


def cell_summary(data):
    """Kleine Beschreibung eines Zell-Exports (ohne Raster) fuer Listen/API."""
    c = data["cell"]
    return {"id": c["id"], "origin_tile": c["origin_tile"], "center_m": c["center_m"],
            "start": bool(c.get("start")), "frames": len(data.get("frames", [])),
            "buildings": [{"id": b["id"], "type": b["type"], "osm": b.get("osm")}
                          for b in data["buildings"]],
            "version": c["version"]}


# ---------------------------------------------------------------- Weltmodell
class CellWorld:
    """Menge angelegter Zellen + Uebersicht fuer alles andere.

    ``source``: Roh-Elemente-Quelle (``raw_for_box``), ``db``: ``OverviewDB`` (beruehrte Zellen,
    grobe Orte), ``store``: ``CellStore``. Thread-sicher: Anlegen laeuft unter einem Sperrobjekt je
    Welt; ``prefetch`` legt im Hintergrund an."""

    def __init__(self, source, db, store, seed, lat0=None, lon0=None, log=None):
        self.source, self.db, self.store, self.seed = source, db, store, int(seed)
        if lat0 is None:
            lat0, lon0 = db.meta()["origin"]
        self.frame = GlobalFrame(lat0, lon0)
        self.log = log or (lambda *_a: None)
        self._gen_lock = threading.RLock()
        self._db_lock = threading.RLock()      # die Uebersichts-DB teilt eine Verbindung
        for s in getattr(source, "sources", [source]):
            if isinstance(s, OverviewSource):
                s.lock = self._db_lock
        self._cache = OrderedDict()            # Zelle -> Export (kleiner LRU, schont die DB)
        self._pool = None
        self._pending = set()
        self._pf_lock = threading.Lock()
        self.errors = {}                       # Zelle -> Fehlertext (Hintergrund-Anlegen)
        self.timings = []                      # (Zelle, Sekunden, neu angelegt)

    # ---- Start
    def start_cell(self):
        """Zelle des Starthauses; wird beim ersten Aufruf bestimmt und gespeichert."""
        c = self.store.meta("start_cell")
        if c:
            return c
        with self._gen_lock:
            c = self.store.meta("start_cell")
            if c:
                return c
            for cand in self._start_candidates():
                try:
                    self._generate(cand, start=True)
                except obuild.OsmWorldError as e:
                    self.log(f"Startzelle abgelehnt: {e}")
                    continue
                self.store.set_meta("start_cell", cand)
                return cand
        raise obuild.OsmWorldError("keine Zelle mit geeignetem Startgebaeude gefunden")

    def _start_candidates(self):
        c0 = self.frame.cell_of_m(0.0, 0.0)
        out = []
        with self._db_lock:
            near = self.db.buildings_in_cell(c0)
        for b in near:
            poly = [self.frame.to_m(a, b2) for a, b2 in b["geom"]]
            if geo.point_in_poly(0.0, 0.0, poly):
                out.append(b["cell"])
        out.append(c0)
        for k in range(1, 4):
            out += h3util.ring(c0, k)
        seen, res = set(), []
        for c in out:
            if c not in seen:
                seen.add(c)
                res.append(c)
        return res

    # ---- Anlegen
    def export(self, cell):
        """Export der Zelle: gespeichert oder (einmalig) angelegt."""
        if cell in self._cache:
            self._cache.move_to_end(cell)
            return self._cache[cell]
        d = self.store.get(cell)
        if d is None:
            if self.store.meta("start_cell") is None:
                self.start_cell()
                d = self.store.get(cell)
            if d is None:
                with self._gen_lock:
                    d = self.store.get(cell) or self._generate(cell)
        self._cache[cell] = d
        while len(self._cache) > 12:
            self._cache.popitem(last=False)
        return d

    def is_materialized(self, cell):
        return self.store.has(cell)

    def materialized(self):
        return self.store.cells()

    def materialize(self, cells):
        """Legt die Zellen an (vorhandene bleiben unberuehrt). Rueckgabe: neu angelegte Zellen."""
        new = []
        for c in sorted(set(cells)):
            if not self.store.has(c):
                self.export(c)
                new.append(c)
        return new

    def materialize_building(self, bid):
        """Gebaeude/POI anlegen: alle vom Gebaeude beruehrten Zellen."""
        with self._db_lock:
            cells = self.db.building_cells(bid)
        if not cells:
            raise KeyError(f"unbekanntes Gebaeude {bid}")
        return self.materialize(cells)

    def materialize_place(self, place_id):
        """Ort anlegen: Gebaeude-ID (``w123``/``r123``) oder POI-ID (``n123``)."""
        return self.materialize_poi(place_id) if place_id[:1] == "n" else             self.materialize_building(place_id)

    def materialize_poi(self, pid):
        with self._db_lock:
            rows = self.db.con.execute("SELECT cell, bid FROM pois WHERE pid=?", (pid,)).fetchall()
        if not rows:
            raise KeyError(f"unbekannter POI {pid}")
        cell, bid = rows[0]["cell"], rows[0]["bid"]
        return self.materialize_building(bid) if bid else self.materialize([cell])

    def ensure_ring(self, cell, k=1):
        return self.materialize(h3util.disk(cell, k))

    def _box(self, cx, cy, half=BOX_M):
        s, w = self.frame.to_ll(cx - half, cy + half)
        n, o = self.frame.to_ll(cx + half, cy - half)
        return min(s, n), min(w, o), max(s, n), max(w, o)

    def _generate(self, cell, start=False):
        t0 = time.perf_counter()
        hexm = self.frame.hex_m(cell)
        raw = self.source.raw_for_box(self._box(*self.frame.center_m(cell), BOX_M + BIG_M))
        lat0 = self.frame.lat0
        owners, xs, ys = {}, [x for x, _ in hexm], [y for _, y in hexm]
        pxs, pys = [], []                           # Punkte eigener Zweck-Gebaeude (#105)
        for e in raw["elements"]:
            if e["type"] != "node":
                o = building_owner(e, lat0)
                if o is not None:
                    owners[(e["type"], e["id"])] = o
                    if o == cell:                   # eigene Gebaeude muessen ganz ins Raster passen
                        purpose = _purpose_tags(e.get("tags") or {})
                        for la, lo in _building_ring(e):
                            x, y = self.frame.to_m(la, lo)
                            xs.append(x)
                            ys.append(y)
                            if purpose:
                                pxs.append(x)
                                pys.append(y)
        # Rastermitte: Mitte von Sechseck + eigenen Gebaeuden (+ Hof); passt es nicht, Zellmitte
        cx, cy = self.frame.center_m(cell)
        lim = SIZE * TILE_M - 2 * (BUFFER_M + 2.0)
        mx = (min(xs) + max(xs)) / 2.0 if max(xs) - min(xs) <= lim else cx
        my = (min(ys) + max(ys)) / 2.0 if max(ys) - min(ys) <= lim else cy
        if pxs and (max(xs) - min(xs) > lim or max(ys) - min(ys) > lim):
            # alles zusammen passt nicht: Zweck-Gebaeude haben Vorrang (Raster um Sechseck + sie)
            qx, qy = xs[:len(hexm)] + pxs, ys[:len(hexm)] + pys
            if max(qx) - min(qx) <= lim and max(qy) - min(qy) <= lim:
                mx, my = (min(qx) + max(qx)) / 2.0, (min(qy) + max(qy)) / 2.0
            else:
                mx = (min(pxs) + max(pxs)) / 2.0 if max(pxs) - min(pxs) <= lim else mx
                my = (min(pys) + max(pys)) / 2.0 if max(pys) - min(pys) <= lim else my
        (ox, oy), otile = self.frame.origin(cell, (mx, my))
        win = self._box(ox, oy, BOX_M)               # nur das Raster-Fenster geht an den Generator
        raw = {"elements": [e for e in raw["elements"] if _intersects(e, win)]}
        data = obuild.generate_osm_from_raw(
            raw, self.frame.lat0, self.frame.lon0, SIZE * TILE_M, f"{self.seed}|{cell}", None,
            None, None,
            cell={"origin_m": (ox, oy), "hex": hexm, "start": start, "buffer_m": BUFFER_M,
                  "owned": lambda b: owners.get((b["kind"], b["id"])) == cell})
        data["seed"] = self.seed
        data["cell"] = {"id": cell, "res": h3util.RES_DETAIL, "version": CELL_VERSION,
                        "origin_tile": list(otile), "origin_m": [ox, oy],
                        "center_m": [round(v, 2) for v in self.frame.center_m(cell)],
                        "hex_m": [[round(x, 2), round(y, 2)] for x, y in hexm],
                        "start": bool(start)}
        gen_s = time.perf_counter() - t0
        self.store.put(cell, data, round(gen_s, 3))
        self.timings.append((cell, gen_s, True))
        return self.store.get(cell) or data

    # ---- Koordinaten (Server/Sim)
    def global_tile(self, cell, tile):
        otx, oty = self.export(cell)["cell"]["origin_tile"]
        return tile[0] + otx, tile[1] + oty

    def cell_at_tile(self, cell, tile):
        """Zelle (Stufe 10), in deren Sechseck die Kachel (im Raster von ``cell``) liegt."""
        return self.frame.cell_of_m(*self.frame.tile_to_m(self.export(cell)["cell"]["origin_tile"],
                                                          tile))

    def local_tile(self, cell, gtile):
        otx, oty = self.export(cell)["cell"]["origin_tile"]
        return gtile[0] - otx, gtile[1] - oty

    # ---- Vorausladen
    def near_edge_cells(self, cell, tile, margin_m=PREFETCH_M):
        """Nachbarzellen, die weniger als ``margin_m`` von der Spielfigur entfernt sind."""
        x, y = self.frame.tile_to_m(self.export(cell)["cell"]["origin_tile"], tile)
        out = []
        for n in h3util.neighbors(cell):
            if dist_to_hex(self.frame.hex_m(n), x, y) <= margin_m:
                out.append(n)
        return out

    def prefetch(self, cells):
        """Zellen im Hintergrund anlegen (ohne Warten, nicht doppelt). Rueckgabe: angestossene."""
        todo = []
        with self._pf_lock:
            for c in cells:
                if c not in self._pending and not self.store.has(c):
                    self._pending.add(c)
                    todo.append(c)
            if todo and self._pool is None:
                self._pool = ThreadPoolExecutor(1, thread_name_prefix="hexprefetch")
        for c in todo:
            self._pool.submit(self._prefetch_one, c)
        return todo

    def _prefetch_one(self, c):
        try:
            self.export(c)
        except Exception as e:  # noqa: BLE001 (Hintergrund: Fehler merken, nie die Sim stoeren)
            self.errors[c] = f"{type(e).__name__}: {e}"
        finally:
            with self._pf_lock:
                self._pending.discard(c)

    def on_player_moved(self, cell, tile):
        """Naehert sich die Figur dem Zellrand: Nachbarn vorausladen. Rueckgabe: angestossene."""
        return self.prefetch(self.near_edge_cells(cell, tile))

    def pending(self):
        with self._pf_lock:
            return sorted(self._pending)

    def wait_prefetch(self, timeout=60.0):
        t0 = time.time()
        while self.pending() and time.time() - t0 < timeout:
            time.sleep(0.01)
        return not self.pending()

    def close(self):
        if self._pool:
            self._pool.shutdown(wait=True)
        self.store.close()

    # ---- grobe Orte (nicht angelegt)
    def place_type(self, row, pois=()):
        """Gebaeudetyp (Vokabular des Generators) eines Uebersichts-Gebaeudes."""
        a = max(1.0, row["area_m2"])
        s = math.sqrt(a)
        return classify.classify(dict(row["tags"]), a, s, s, [p["tags"] for p in pois], None,
                                 Counter())["type"]

    def find_places(self, want, near_cell=None, limit=5, max_k=40):
        """Naechste Orte eines Typs (``supermarket``, ``pharmacy``, ``house`` ...) aus den
        Uebersichtsdaten, nach Luftlinie ab ``near_cell`` (Standard Startzelle). Je Eintrag: Gebaeude-ID,
        Typ, Zelle, Entfernung (m), ob schon angelegt."""
        with self._db_lock:
            return self._find_places(want, near_cell, limit, max_k)

    def _poi_places(self, want, near, limit):
        """Orte eines Laden-Typs ueber die POI-Tabelle (eine SQL-Abfrage): Gebaeude-POIs und
        Einzelknoten (dann gilt der POI selbst als Ort)."""
        cx, cy = self.frame.center_m(near)
        out, seen = [], set()
        like = " OR ".join(["tags LIKE ?"] * len(WANT_TAGS[want]))
        rows = self.db.con.execute(
            f"SELECT * FROM pois WHERE kind IN ('shop','amenity') AND ({like})",
            [f'%"{t}"%' for t in WANT_TAGS[want]]).fetchall()
        for r in rows:
            tags = json.loads(r["tags"])
            if not (tags.get("shop") in WANT_TAGS[want] or tags.get("amenity") in WANT_TAGS[want]):
                continue
            bid = r["bid"]
            if not bid and r["pid"][0] == "n":      # alte DB ohne Zuordnung: gleiche Regel (#86)
                cands = []
                for b in self.db.buildings_in_cell(r["cell"]):
                    poly = [geo.project(a, c2, r["lat"], r["lon"]) for a, c2 in b["geom"]]
                    cands.append((b["bid"], poly, b["tags"].get("building", "yes"), b["area_m2"]))
                bid = poiassign.pick((0.0, 0.0), cands)
            key = bid or r["pid"]
            if key in seen:
                continue
            seen.add(key)
            x, y = self.frame.to_m(r["lat"], r["lon"])
            out.append({"id": key, "type": want, "cell": r["cell"],
                        "dist_m": round(math.hypot(x - cx, y - cy), 1),
                        "xy_m": [round(x, 1), round(y, 1)],
                        "materialized": self.store.has(r["cell"])})
        out.sort(key=lambda o: (o["dist_m"], o["id"]))
        return out[:limit]

    def _find_places(self, want, near_cell, limit, max_k):
        near = near_cell or self.start_cell()
        if want in WANT_TAGS:
            return self._poi_places(want, near, limit)
        cx, cy = self.frame.center_m(near)
        out, seen = [], set()
        for k in range(0, max_k + 1):
            ring = h3util.ring(near, k) if k else [near]
            for c in ring:
                pois = self.db.pois_in_cell(c)
                by_b = {}
                for p in pois:
                    if p["bid"]:
                        by_b.setdefault(p["bid"], []).append(p)
                for b in self.db.buildings_in_cell(c, owned_only=True):
                    if b["bid"] in seen:
                        continue
                    if self.place_type(b, by_b.get(b["bid"], ())) == want:
                        seen.add(b["bid"])
                        x, y = self.frame.to_m(b["lat"], b["lon"])
                        d = math.hypot(x - cx, y - cy)
                        out.append({"id": b["bid"], "type": want, "cell": b["cell"],
                                    "dist_m": round(d, 1), "xy_m": [round(x, 1), round(y, 1)],
                                    "materialized": self.store.has(b["cell"])})
            if len(out) >= limit and k * h3util.cell_edge_m() * 1.5 > max(o["dist_m"] for o in out):
                break
        out.sort(key=lambda o: (o["dist_m"], o["id"]))
        return out[:limit]
