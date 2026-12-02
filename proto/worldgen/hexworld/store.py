"""Uebersichts-Datenbestand (#87): kompakte SQLite-Datei, abfragbar nach H3-Zelle.

Alle Geometrie in lat/lon (auf 6 Nachkommastellen, ~0,1 m). Zellen sind Hex-Strings; je Tabelle
stehen die Zelle der Stufe 10 (``cell``) und ihre Eltern der Stufe 9 (``c9``) und 8 (``c8``) als
Spalten, damit Abfragen auf allen drei Stufen Indizes nutzen.

Tabellen
  meta(k, v)                       Ursprung, Radius, Kachelstufe, Zaehler (JSON-Werte)
  buildings(bid, cell, c9, c8, lat, lon, area_m2, btype, tags, geom)
        bid = 'w<osm-id>' | 'r<osm-id>'; cell = Zelle des Mittelpunkts (Besitzer-Regel)
  building_cells(bid, cell, c9, c8)  alle beruehrten Zellen (inkl. Besitzerzelle)
  pois(pid, kind, cell, c9, c8, lat, lon, tags, bid)
        kind: entrance | power | water | shop | craft | amenity | office | man_made
        pid = 'n|w|r<osm-id>'; tags = rohe OSM-Tags (JSON); bid = Gebaeude, falls der POI ein ist
  roads(rid, hw, lat, lon, cell, c9, c8, length_m, tags, geom)    rid = 'w<osm-id>'
  road_cells(rid, cell, c9, c8)      beruehrte Zellen
  areas(aid, cat, kind, closed, lat, lon, cell, c9, c8, tags, geom)
        cat: landuse | water | waterway | natural | leisure
  graph_nodes(nid, lat, lon, cell) / graph_edges(eid, a, b, length_m, hw, car, foot, oneway,
        rid, geom)                   Strassengraph, siehe ``roads``"""
from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

import h3

from ..osmworld import classify, geo, poiassign
from . import h3util, roads

SCHEMA = """
CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE buildings(bid TEXT PRIMARY KEY, cell TEXT, c9 TEXT, c8 TEXT, lat REAL, lon REAL,
    area_m2 REAL, btype TEXT, tags TEXT, geom TEXT);
CREATE TABLE building_cells(bid TEXT, cell TEXT, c9 TEXT, c8 TEXT);
CREATE TABLE pois(pid TEXT PRIMARY KEY, kind TEXT, cell TEXT, c9 TEXT, c8 TEXT, lat REAL,
    lon REAL, tags TEXT, bid TEXT);
CREATE TABLE roads(rid TEXT PRIMARY KEY, hw TEXT, lat REAL, lon REAL, cell TEXT, c9 TEXT,
    c8 TEXT, length_m REAL, tags TEXT, geom TEXT);
CREATE TABLE road_cells(rid TEXT, cell TEXT, c9 TEXT, c8 TEXT);
CREATE TABLE areas(aid TEXT PRIMARY KEY, cat TEXT, kind TEXT, closed INTEGER, lat REAL, lon REAL,
    cell TEXT, c9 TEXT, c8 TEXT, tags TEXT, geom TEXT);
CREATE TABLE graph_nodes(nid INTEGER PRIMARY KEY, lat REAL, lon REAL, cell TEXT);
CREATE TABLE graph_edges(eid INTEGER PRIMARY KEY, a INTEGER, b INTEGER, length_m REAL, hw TEXT,
    car INTEGER, foot INTEGER, oneway INTEGER, rid TEXT, geom TEXT);
"""
INDEXES = """
CREATE INDEX i_b10 ON buildings(cell); CREATE INDEX i_b9 ON buildings(c9);
CREATE INDEX i_b8 ON buildings(c8);
CREATE INDEX i_bc10 ON building_cells(cell); CREATE INDEX i_bc9 ON building_cells(c9);
CREATE INDEX i_bc8 ON building_cells(c8);
CREATE INDEX i_p10 ON pois(cell); CREATE INDEX i_p9 ON pois(c9); CREATE INDEX i_p8 ON pois(c8);
CREATE INDEX i_pk ON pois(kind);
CREATE INDEX i_rc10 ON road_cells(cell); CREATE INDEX i_rc9 ON road_cells(c9);
CREATE INDEX i_rc8 ON road_cells(c8);
CREATE INDEX i_a10 ON areas(cell); CREATE INDEX i_a9 ON areas(c9); CREATE INDEX i_a8 ON areas(c8);
CREATE INDEX i_gn ON graph_nodes(cell);
CREATE INDEX i_ge_a ON graph_edges(a); CREATE INDEX i_ge_b ON graph_edges(b);
"""
_COL = {10: "cell", 9: "c9", 8: "c8"}
POI_KEYS = ("shop", "amenity", "craft", "power", "entrance", "office", "man_made")
AREA_CATS = (("waterway", "waterway"), ("water", "water"), ("landuse", "landuse"),
             ("natural", "natural"), ("leisure", "leisure"))


def _cells(lat, lon):
    c = h3.latlng_to_cell(lat, lon, 10)
    return c, h3.cell_to_parent(c, 9), h3.cell_to_parent(c, 8)


def _enc(pts):
    return json.dumps([[round(a, 6), round(b, 6)] for a, b in pts], separators=(",", ":"))


def _dec(s):
    return [tuple(p) for p in json.loads(s)]


def _tags(t):
    return json.dumps(t, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _poi_kind(t):
    if "entrance" in t:
        return "entrance"
    if "power" in t or t.get("generator:source") == "solar":
        return "power"
    if (t.get("man_made") or "").startswith("water") or t.get("natural") == "spring" \
            or t.get("amenity") in ("drinking_water", "water_point", "fountain")             or t.get("emergency") == "fire_hydrant" \
            or t.get("man_made") in ("pumping_station", "wastewater_plant"):
        return "water"
    for k in ("shop", "craft", "amenity", "office", "man_made"):
        if k in t:
            return k
    return None


def _ring(geom):
    return [(p["lat"], p["lon"]) for p in geom if "lat" in p]


def _closed(geom):
    return len(geom) >= 4 and geom[0].get("lat") == geom[-1].get("lat") \
        and geom[0].get("lon") == geom[-1].get("lon")


def _centroid_ll(ring, lat0):
    """Flaechenschwerpunkt eines lat/lon-Rings (lokal-metrische Naeherung)."""
    pts = [geo.project(la, lo, ring[0][0], ring[0][1]) for la, lo in ring]
    if pts[0] == pts[-1]:
        pts = pts[:-1]
    cx, cy = geo.centroid(pts)
    la = ring[0][0] - math.degrees(cy / geo.R_EARTH)
    lo = ring[0][1] + math.degrees(cx / (geo.R_EARTH * math.cos(math.radians(ring[0][0]))))
    return la, lo


def _mean(pts):
    return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)


class OverviewDB:
    """Lesen/Schreiben der Uebersichts-DB."""

    def __init__(self, path):
        self.path = str(path)
        # Server (Thread-Pool) und Hintergrund-Anlegen teilen die Verbindung; Aufrufer sperren selbst
        # (``hexworld.cells.CellWorld``), reines Lesen.
        self.con = sqlite3.connect(self.path, check_same_thread=False)
        self.con.row_factory = sqlite3.Row

    def close(self):
        self.con.close()

    # ---- Schreiben -------------------------------------------------------------------------
    @classmethod
    def build(cls, path, elements, lat0, lon0, radius_m, extra_meta=None):
        """Neue DB aus Overpass-Elementen (Liste); ueberschreibt eine vorhandene Datei."""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            p.unlink()
        db = cls(p)
        con = db.con
        con.executescript(SCHEMA)
        counts = db._ingest(elements, lat0, lon0, radius_m)
        con.executescript(INDEXES)
        meta = {"origin": [lat0, lon0], "radius_m": radius_m, "h3": h3.__version__,
                "counts": counts, "schema": 1}
        meta.update(extra_meta or {})
        con.executemany("INSERT INTO meta VALUES(?,?)",
                        [(k, json.dumps(v)) for k, v in meta.items()])
        con.commit()
        con.execute("VACUUM")
        return db

    def _ingest(self, elements, lat0, lon0, radius_m):
        con = self.con

        def inside(lat, lon):
            return h3util.distance_m(lat0, lon0, lat, lon) <= radius_m

        nb = npoi = nroad = narea = 0
        brows, bcells, prows, rrows, rcells, arows = [], [], [], [], [], []
        graph_ways = []
        for e in elements:
            t = e.get("tags") or {}
            typ = e["type"]
            eid = f"{typ[0]}{e['id']}"
            if typ == "node":
                if "lat" not in e:
                    continue
                kind = _poi_kind(t)
                if kind and inside(e["lat"], e["lon"]):
                    c = _cells(e["lat"], e["lon"])
                    prows.append((eid, kind, *c, e["lat"], e["lon"], _tags(t), None))
                continue
            ring = None
            geom = e.get("geometry") or []
            if typ == "way":
                if len(geom) < 2:
                    continue
                pts = _ring(geom)
                if "building" in t and t["building"] != "no":
                    ring = pts[:-1] if _closed(geom) else None
                    if ring is None:
                        continue
                elif "highway" in t:
                    if all(not inside(*pts[i]) for i in range(0, len(pts))):
                        continue
                    mid = pts[len(pts) // 2]
                    ln = sum(h3util.distance_m(a[0], a[1], b[0], b[1]) for a, b in zip(pts, pts[1:]))
                    rrows.append((eid, t["highway"], mid[0], mid[1], *_cells(*mid), round(ln, 1),
                                  _tags(t), _enc(pts)))
                    rcells.extend((eid, *(c, h3.cell_to_parent(c, 9), h3.cell_to_parent(c, 8)))
                                  for c in h3util.path_cells(pts, 10))
                    graph_ways.append((eid, t["highway"], t, pts))
                    continue
                else:
                    cat = next(((c, k) for c, k in AREA_CATS if c in t or (
                        c == "water" and t.get("natural") == "water")), None)
                    if _closed(geom) and (t.get("generator:source") == "solar"
                                          or t.get("plant:source") == "solar"):
                        cen = _centroid_ll(pts[:-1], lat0)        # Solarflaeche: Umriss fuer Modulreihen (#84)
                        if inside(*cen):
                            arows.append((eid, "power", "solar", 1, *cen, *_cells(*cen),
                                          _tags(t), _enc(pts)))
                    if _poi_kind(t) and _closed(geom):
                        cen = _centroid_ll(pts[:-1], lat0)
                        if inside(*cen):
                            prows.append((eid, _poi_kind(t), *_cells(*cen), *cen, _tags(t), None))
                    elif cat:
                        closed = _closed(geom)
                        cen = _centroid_ll(pts[:-1], lat0) if closed else _mean(pts)
                        if inside(*cen):
                            kind = t.get(cat[1]) or t.get("natural") or "yes"
                            if t.get("natural") == "water":
                                cat = ("water", "water")
                                kind = t.get("water", "water")
                            arows.append((eid, cat[0], kind, int(closed), *cen, *_cells(*cen),
                                          _tags(t), _enc(pts)))
                    continue
            elif typ == "relation" and "building" in t:
                rings = [_ring(m["geometry"]) for m in e.get("members", [])
                         if m.get("type") == "way" and m.get("geometry")
                         and m.get("role") in ("outer", "") and _closed(m["geometry"])]
                if not rings:
                    continue
                ring = max(rings, key=lambda r: geo.poly_area(
                    [geo.project(a, b, r[0][0], r[0][1]) for a, b in r]))
                ring = ring[:-1]
            else:
                continue
            if ring is None or len(ring) < 3:
                continue
            cen = _centroid_ll(ring, lat0)
            if not inside(*cen):
                continue
            own = _cells(*cen)
            area = geo.poly_area([geo.project(a, b, cen[0], cen[1]) for a, b in ring])
            brows.append((eid, *own, cen[0], cen[1], round(area, 1), t.get("building", "yes"),
                          _tags(t), _enc(ring + [ring[0]])))
            touched = h3util.polygon_cells(ring, 10) | {own[0]}
            bcells.extend((eid, c, h3.cell_to_parent(c, 9), h3.cell_to_parent(c, 8))
                          for c in sorted(touched))
            if _poi_kind(t):
                prows.append((eid, _poi_kind(t), *own, cen[0], cen[1], _tags(t), eid))
        nb, npoi, nroad, narea = len(brows), len(prows), len(rrows), len(arows)
        # Gebaeude-POIs koennen mit gleichnamigen Knoten-IDs nie kollidieren (Praefix w/r/n)
        con.executemany("INSERT OR REPLACE INTO buildings VALUES(?,?,?,?,?,?,?,?,?,?)", brows)
        con.executemany("INSERT INTO building_cells VALUES(?,?,?,?)", bcells)
        con.executemany("INSERT OR REPLACE INTO pois VALUES(?,?,?,?,?,?,?,?,?)", prows)
        self.assign_node_pois()
        con.executemany("INSERT OR REPLACE INTO roads VALUES(?,?,?,?,?,?,?,?,?,?)", rrows)
        con.executemany("INSERT INTO road_cells VALUES(?,?,?,?)", rcells)
        con.executemany("INSERT OR REPLACE INTO areas VALUES(?,?,?,?,?,?,?,?,?,?,?)", arows)
        nodes, edges = roads.build_graph(graph_ways)
        con.executemany("INSERT INTO graph_nodes VALUES(?,?,?,?)",
                        [(n, la, lo, h3.latlng_to_cell(la, lo, 10)) for n, (la, lo) in nodes.items()])
        con.executemany("INSERT INTO graph_edges VALUES(?,?,?,?,?,?,?,?,?,?)",
                        [(e["eid"], e["a"], e["b"], e["length_m"], e["hw"], e["car"], e["foot"],
                          e["oneway"], e["rid"], _enc(e["geom"])) for e in edges])
        return {"buildings": nb, "pois": npoi, "roads": nroad, "areas": narea,
                "graph_nodes": len(nodes), "graph_edges": len(edges)}

    def assign_node_pois(self, dry_run=False):
        """Knoten-POIs (shop/craft/amenity/office) ihrem Gebaeude zuordnen (#86): Punkt im Polygon,
        sonst naechstes passendes Gebaeude <= ``poiassign.RADIUS_M``. Setzt ``pois.bid`` (nur fuer
        Knoten ohne ``bid``; Gebaeude-POIs bleiben). Gibt Zaehler zurueck. Auch fuer bestehende
        DBs nutzbar (Migration), idempotent."""
        con = self.con
        nodes = [r for r in con.execute(
            "SELECT pid, lat, lon, tags FROM pois WHERE bid IS NULL AND substr(pid,1,1)='n' "
            "AND kind IN ('shop','craft','amenity','office')")]
        nodes = [(r["pid"], r["lat"], r["lon"], json.loads(r["tags"])) for r in nodes]
        nodes = [n for n in nodes if classify.poi_type(n[3])[0] is not None]
        if not nodes:
            return {"nodes": 0, "assigned": 0}
        step = 0.0006                                # Gitter ~65 m > Suchradius
        grid = {}
        for r in con.execute("SELECT bid, lat, lon, area_m2, btype, geom FROM buildings"):
            ring = _dec(r["geom"])
            las = [p[0] for p in ring]
            los = [p[1] for p in ring]
            rad = 0.00045                            # ~50 m Puffer um die Huelle
            for gy in range(int((min(las) - rad) // step), int((max(las) + rad) // step) + 1):
                for gx in range(int((min(los) - rad) // step), int((max(los) + rad) // step) + 1):
                    grid.setdefault((gy, gx), []).append((r["bid"], ring, r["btype"], r["area_m2"]))
        ups = []
        for pid, la, lo, _t in nodes:
            cands = []
            for bid, ring, bt, area in grid.get((int(la // step), int(lo // step)), ()):
                poly = [geo.project(a, b, la, lo) for a, b in ring]
                cands.append((bid, poly, bt, area))
            bid = poiassign.pick((0.0, 0.0), cands)
            if bid is not None:
                ups.append((bid, pid))
        if not dry_run:
            con.executemany("UPDATE pois SET bid=? WHERE pid=?", ups)
            con.commit()
        return {"nodes": len(nodes), "assigned": len(ups)}

    # ---- Lesen -----------------------------------------------------------------------------
    @staticmethod
    def _col(cell):
        res = h3.get_resolution(cell)
        if res not in _COL:
            raise ValueError(f"Zellstufe {res} nicht unterstuetzt (10, 9, 8)")
        return _COL[res]

    def meta(self):
        return {r["k"]: json.loads(r["v"]) for r in self.con.execute("SELECT k, v FROM meta")}

    def _b(self, r):
        d = dict(r)
        d["tags"] = json.loads(d["tags"])
        d["geom"] = _dec(d["geom"])
        return d

    def buildings_in_cell(self, cell, owned_only=False):
        """Gebaeude, die die Zelle beruehren (owned_only: nur die, deren Mittelpunkt darin liegt)."""
        col = self._col(cell)
        if owned_only:
            q = f"SELECT * FROM buildings WHERE {col}=? ORDER BY bid"
        else:
            q = (f"SELECT * FROM buildings WHERE bid IN (SELECT bid FROM building_cells "
                 f"WHERE {col}=?) ORDER BY bid")
        return [self._b(r) for r in self.con.execute(q, (cell,))]

    def building(self, bid):
        r = self.con.execute("SELECT * FROM buildings WHERE bid=?", (bid,)).fetchone()
        return self._b(r) if r else None

    def building_cells(self, bid, res=10):
        """Alle von einem Gebaeude beruehrten Zellen (Stufe res), sortiert."""
        col = _COL[res]
        return [r[0] for r in self.con.execute(
            f"SELECT DISTINCT {col} FROM building_cells WHERE bid=? ORDER BY 1", (bid,))]

    def pois_in_cell(self, cell, kind=None):
        col = self._col(cell)
        q, a = f"SELECT * FROM pois WHERE {col}=?", [cell]
        if kind:
            q, a = q + " AND kind=?", a + [kind]
        out = []
        for r in self.con.execute(q + " ORDER BY pid", a):
            d = dict(r)
            d["tags"] = json.loads(d["tags"])
            out.append(d)
        return out

    def pois_of_building(self, bid):
        """Knoten-POIs, die einem Gebaeude zugeordnet sind (#86)."""
        out = []
        for r in self.con.execute("SELECT * FROM pois WHERE bid=? AND pid!=? ORDER BY pid",
                                  (bid, bid)):
            d = dict(r)
            d["tags"] = json.loads(d["tags"])
            out.append(d)
        return out

    def roads_in_cell(self, cell):
        col = self._col(cell)
        out = []
        for r in self.con.execute(
                f"SELECT * FROM roads WHERE rid IN (SELECT rid FROM road_cells WHERE {col}=?) "
                f"ORDER BY rid", (cell,)):
            d = dict(r)
            d["tags"] = json.loads(d["tags"])
            d["geom"] = _dec(d["geom"])
            out.append(d)
        return out

    def areas_in_cell(self, cell, cat=None):
        col = self._col(cell)
        q, a = f"SELECT * FROM areas WHERE {col}=?", [cell]
        if cat:
            q, a = q + " AND cat=?", a + [cat]
        out = []
        for r in self.con.execute(q + " ORDER BY aid", a):
            d = dict(r)
            d["tags"] = json.loads(d["tags"])
            d["geom"] = _dec(d["geom"])
            out.append(d)
        return out

    def cell_summary(self, cell):
        """Zaehler fuer eine Zelle (Stufe 10/9/8): Gebaeude (beruehrt/besitzt), POIs nach Art, Wege."""
        col = self._col(cell)
        c = self.con
        kinds = {r[0]: r[1] for r in c.execute(
            f"SELECT kind, COUNT(*) FROM pois WHERE {col}=? GROUP BY kind", (cell,))}
        return {
            "buildings_touching": c.execute(
                f"SELECT COUNT(DISTINCT bid) FROM building_cells WHERE {col}=?", (cell,)).fetchone()[0],
            "buildings_owned": c.execute(
                f"SELECT COUNT(*) FROM buildings WHERE {col}=?", (cell,)).fetchone()[0],
            "pois": kinds,
            "roads": c.execute(
                f"SELECT COUNT(DISTINCT rid) FROM road_cells WHERE {col}=?", (cell,)).fetchone()[0],
        }

    def occupied_cells(self, res=10):
        """Zellen der Stufe res mit mindestens einem Gebaeude/POI/Weg."""
        col = _COL[res]
        s = set()
        for tbl in ("building_cells", "pois", "road_cells"):
            s.update(r[0] for r in self.con.execute(f"SELECT DISTINCT {col} FROM {tbl}"))
        return sorted(s)

    def graph(self):
        """Strassengraph als ``roads.RoadGraph``."""
        nodes = {r["nid"]: (r["lat"], r["lon"]) for r in self.con.execute("SELECT * FROM graph_nodes")}
        edges = []
        for r in self.con.execute("SELECT * FROM graph_edges ORDER BY eid"):
            d = dict(r)
            d["geom"] = _dec(d["geom"])
            edges.append(d)
        return roads.RoadGraph(nodes, edges)
