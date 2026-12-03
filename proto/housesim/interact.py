"""Klickbare Objekte und Interaktionsvorschlaege (#73): Optionen kommen aus dem SIM-KERN.

Eisernes Prinzip: Dieses Modul schreibt keinen Zustand. Es

  * LEIST die Welt (Behaelter, Tueren, Leichen, Tiere, Hahn) als klickbare Ziele (``targets``),
  * leitet je Ziel Optionen aus den Aktions-JSONs (``actions/``), den Grundbausteinen und dem
    Inventar ab (``options``) - nicht verfuegbare Optionen bleiben mit Grund und fehlendem
    Gegenstand sichtbar,
  * prueft jede Option im TROCKENLAUF: Snapshot -> ``execute.run_plan`` -> Restore (``check``).
    Verfuegbarkeit, Dauer und Grund stammen damit aus derselben Logik wie die echte Ausfuehrung,
  * laesst das LLM nur ZUSAETZLICHE Ideen vorschlagen (``ideas``); sie werden wie Freitext-Plaene
    geparst (``intent.parse_plan``) und nur angezeigt, wenn der Trockenlauf sie bestaetigt,
  * fuehrt aus - immer ueber ``play.Game.interact`` (derselbe Weg wie ein Zug: Zeit, Ledger,
    Entdeckungen, Erzaehler).

Option-IDs sind ``<kind>/<id>/<slug>`` und deterministisch: ``resolve`` baut die Kandidaten fuer
das Ziel neu auf. Nur LLM-Ideen (``idea.N``) leben im Sitzungs-Cache.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

from . import actions as ACT
from . import bodies as BODIES
from . import buildings as BL
from . import dead as DEAD
from . import drive as DRIVE
from . import windows as WIN
from . import execute as EX
from . import catalog as CAT
from . import items as IT
from . import pets as PETS
from . import pv as PV
from . import charge as CH
from . import construct as CS
from . import water as WATERQ
from .intent import Plan, Step, parse_plan, state_excerpt
from .names import de, de_text, scrub
from .sim import Sim
from .world import LOCKS

KINDS = ("container", "door", "corpse", "pet", "tap", "item", "stairs", "elevator", "water", "window",
         "structure", "bed")
CLASS_OF = {"corpse": "corpse", "pet": "pet", "door": "door", "tap": "hahn",
            "water": "wasserstelle", "window": "window"}
MAX_IDEAS, MAX_IDEA_STEPS = 5, 6
ENUM_LABEL = {"garten": "in den Garten", "nebenan": "in den Nebenraum",
              "draussen": "nach draußen"}
STATE_DE = {"unberuehrt": "unberührt"}
AFFORDANCE_DE = {"cover": "Decke, Jacke oder Laken", "force": "Werkzeug",
                 "dig": "Schaufel oder Spaten", "contain_liquid": "leere Flasche oder Gefäß"}
# Dinge, die eine Aktion verbessern, ohne Pflicht zu sein (steht in der Aktionsbeschreibung)
EXTRA_USES = {"carry_corpse": ("work_gloves", "face_mask")}
GROUP_ORDER = {"Aktion": 0, "Inhalt": 1, "Idee": 2}


class InteractError(Exception):
    """Ungueltiges/unbekanntes Ziel bzw. veraltete Option (HTTP 404/409 im Server)."""
    def __init__(self, msg, status=404):
        super().__init__(msg)
        self.status = status


@dataclass
class Cand:
    """Eine Option vor der Pruefung."""
    id: str
    label: str
    steps: list
    group: str = "Aktion"
    uses: list = field(default_factory=list)       # Inventar-Gegenstands-IDs, die benutzt werden
    needs: list = field(default_factory=list)      # Namen fehlender Gegenstaende (Anzeige)
    static: tuple | None = None                    # (verfuegbar, Grund, Minuten) ohne Trockenlauf
    minutes: float = 0.0                           # Schaetzung fuer static
    idea: bool = False
    ref: tuple = ("", "")


# ------------------------------------------------------------------ Ziele
def _node_name(sim, nid):
    return de_text(sim.world.nodes[nid].name)


def _door_sides(door_id):
    a, b = door_id[5:].split("|")
    return a, b


def _door_lock(sim, door_id):
    a, b = _door_sides(door_id)
    e = sim.world.edges.get((a, b))
    return e["lock"] if e else None


def _door_name(sim, door_id):
    a, b = _door_sides(door_id)
    lk = _door_lock(sim, door_id)
    if lk:
        return de_text(LOCKS[lk]["name"])
    if "outside" in (a, b):
        return "Haustür"
    return f"Tür ({_node_name(sim, a)} – {_node_name(sim, b)})"


def _door_stand(sim, door_id):
    """Seite der Tuer, von der aus gehandelt wird: die eigene, sonst die naeher gelegene."""
    a, b = _door_sides(door_id)
    if sim.pos in (a, b):
        return sim.pos
    bd = sim.world.bdoors.get(tuple(sorted((a, b))))
    if bd:                                   # Tuer eines fremden Gebaeudes (#92): kein Routenvergleich
        return bd["node"]
    ra, rb = sim.world.route(sim.pos, a), sim.world.route(sim.pos, b)
    return a if (ra and (not rb or ra[0] <= rb[0])) else b


def _window_name(sim, wid):
    win = sim.world.windows[wid]
    return "Fenster (" + de_text(sim.world.nodes[win["inner"]].name) + ")"


def _window_stand(sim, wid):
    """Seite des Fensters, von der aus gehandelt wird: die eigene Seite, sonst innen, wenn die Figur
    im selben Gebaeude ist, sonst aussen."""
    win = sim.world.windows[wid]
    if sim.pos in (win["inner"], win["outer"]):
        return sim.pos
    w = sim.world
    inside = (win["bld"] is not None and w.nodes[sim.pos].bld == win["bld"]) or              (win["bld"] is None and sim.pos in w.home_rooms)
    return win["inner"] if inside else win["outer"]


def door_view(sim, did):
    """Darstellungszustand einer Tuer fuer die API (#95): ``state`` open|closed|locked|broken|
    barricaded, ``passable``, ``front`` (Haustuer eines Gebaeudes), ``lock`` (Schloss-ID oder None)."""
    a, b = _door_sides(did)
    lk = _door_lock(sim, did)
    ob = sim.obj_get(did)
    ls = sim.locks.get(lk) if lk else None
    if ob == "verbarrikadiert":
        st = "barricaded"
    elif ls == "locked" or ob == "verschlossen":
        st = "locked"
    elif ls == "broken" or ob == "kaputt":
        st = "broken"
    elif ob == "offen":
        st = "open"
    else:
        st = "closed"
    nodes = sim.world.nodes
    return dict(state=st, passable=st in ("open", "closed", "broken"), lock=lk,
                front=any(nodes[n].kind in ("outside", "outdoor") for n in (a, b) if n in nodes))


def _home_door_ids(sim):
    w = sim.world
    ids = [Sim.door_id(*k) for k in sorted(w.door_rects)]
    for (a, b), e in sorted(w.edges.items()):
        if a < b and e["lock"] == "cellar":
            ids.append(Sim.door_id(a, b))
    return sorted(set(ids))


def _tap_nodes(sim):
    w = sim.world
    return [n for n in w.home_rooms if w.nodes[n].tap]


def _container_rect(sim, c):
    geo = sim.world.cont_geo.get(c.id)
    if geo:
        return list(geo["rect"])
    if not c.xy:
        return None
    x, y = int(c.xy[0]), int(c.xy[1])
    for o in sim.world.home_objs:
        if o["node"] == c.node and (o["x"], o["y"]) == (x, y):
            return [o["x"], o["y"], o["w"], o["h"]]
    return [x, y, 1, 1]


BED_NAMES = {"bed_double": "Doppelbett", "bed_single": "Bett", "bed_kid": "Kinderbett"}


def bed_ids(sim):
    """Klickbare Betten des Starthauses: ``bed:<Index in home_objs>``."""
    return [f"bed:{i}" for i, o in enumerate(sim.world.home_objs) if str(o["type"]).startswith("bed")]


def _bed_obj(sim, rid):
    try:
        i = int(str(rid).split(":", 1)[1])
        o = sim.world.home_objs[i]
    except (IndexError, ValueError):
        return None
    return o if str(o["type"]).startswith("bed") else None


def _bed_name(o):
    return BED_NAMES.get(o["type"], "Bett")


def _bed_cands(sess, rid):
    sim = sess.sim
    o = _bed_obj(sim, rid)
    walk = _walk_min(sim, o["node"])
    cand = Cand(f"bed/{rid}/sleep", "Schlafen", _pre(sim, o["node"]) + [Step("sleep")], "Aktion",
                ref=("bed", rid), minutes=walk + 60.0)
    return [cand]


def _tap_rect(sim, nid):
    w = sim.world
    for o in w.home_objs:
        if o["node"] == nid and o["type"] == "sink":
            return [o["x"], o["y"], o["w"], o["h"]]
    for cid in w.nodes[nid].containers:        # Kueche: Spuele bei der Arbeitsplatte
        c = w.containers[cid]
        if c.otype == "kitchen_counter":
            r = _container_rect(sim, c)
            return [r[0], r[1], r[2], min(r[3], 2)]
    return None


def info(sess, ref):
    """Ziel-Beschreibung ``{kind,id,name,node,rect,tile,frame,level}`` oder InteractError. ``frame``:
    Raster von rect/tile (None = Welt, sonst Frame-ID des gedrehten Grundstuecks, #76); ``level``:
    Ebene im Gebaeude (#83; 0 = Erdgeschoss/draussen)."""
    d = _info(sess, ref)
    nid = d.get("node")
    nd = sess.sim.world.nodes.get(nid)
    d.setdefault("frame", nd.frame if nd else None)
    d.setdefault("cell", nd.cell if nd else None)
    d.setdefault("level", nd.level if nd else 0)
    return d


# ------------------------------------------------------------------ Treppen und Aufzuege (#83)
def shaft_ref(sim, rid):
    """``"s0@1"`` -> (Schacht-Dict, Ebene) oder InteractError."""
    sid, _, lv = str(rid).partition("@")
    sh = next((s for s in sim.world.shafts if s["id"] == sid), None)
    if sh is None or not lv.lstrip("-").isdigit() or lv not in sh["rooms"]:
        raise InteractError("unbekannte Treppe/unbekannter Aufzug")
    return sh, int(lv)


def shaft_node(sim, sh, lv):
    """Knoten, in dem der Schacht auf Ebene ``lv`` muendet (Keller = "cellar")."""
    if lv < 0:
        return "cellar"
    rid = sh["rooms"][str(lv)]
    return f"r{rid}" if f"r{rid}" in sim.world.nodes else None


def level_name(lv):
    return "Keller" if lv < 0 else ("Erdgeschoss" if lv == 0 else f"{lv}. Obergeschoss")


def _shaft_info(sess, kind, rid):
    sim = sess.sim
    sh, lv = shaft_ref(sim, rid)
    if sh["kind"] != kind:
        raise InteractError("unbekannte Treppe/unbekannter Aufzug")
    x, y, w_, h_ = sh["rect"]
    nm = "Treppe" if kind == "stairs" else "Aufzug"
    return dict(kind=kind, id=rid, name=nm, node=shaft_node(sim, sh, lv), rect=[x, y, w_, h_],
                tile=[x, y], level=lv)


def _shaft_cands(sess, kind, rid):
    sim, w = sess.sim, sess.sim.world
    sh, lv = shaft_ref(sim, rid)
    here = shaft_node(sim, sh, lv)
    out = []
    for k in sorted(int(k) for k in sh["rooms"]):
        if k == lv:
            continue
        dest = shaft_node(sim, sh, k)
        if kind == "stairs":
            e = w.edges.get((here, dest)) if here and dest else None
            if e is None or e.get("vertical") != "stairs":
                continue
            lab = ("Treppe hinauf: " if k > lv else "Treppe hinab: ") + level_name(k)
            m = _walk_min(sim, here) + sim.edge_cost(here, dest)[0]
            steps = _pre(sim, here) + [Step("move", target=dest)]
        else:                                      # Aufzug: Flur -> Kabine -> Kabine -> Flur
            c1, c2 = f"lift_{sh['id']}_{lv}", f"lift_{sh['id']}_{k}"
            if k < 0 or c1 not in w.nodes or c2 not in w.nodes or dest not in w.nodes:
                continue
            lab = "Aufzug nach: " + level_name(k)
            m = _walk_min(sim, here) + w.edges[(here, c1)]["minutes"] + sim.edge_cost(c1, c2)[0] \
                + w.edges[(c2, dest)]["minutes"]
            steps = _pre(sim, here) + [Step("move", target=c1), Step("move", target=c2),
                                       Step("move", target=dest)]
        c = Cand(f"{kind}/{rid}/go.{k}", lab, steps, "Aktion", ref=(kind, rid), minutes=m)
        if kind == "elevator" and not sim.power_ok():
            c.static = (False, "Der Aufzug steht – ohne Strom fährt er nicht", m)
        else:
            bl = _blocking_lock(sim, dest)
            if bl:
                c.static = (False, _lock_reason(sim, bl), m)
                if not _tool_for(sim, bl):
                    c.needs = [de(_tool_hint(bl))]
        out.append(c)
    return out


def _info(sess, ref):
    sim, w = sess.sim, sess.sim.world
    kind, rid = ref
    if kind == "container":
        c = w.containers.get(rid)
        geo = w.cont_geo.get(rid)
        if c is None or not (c.node in w.home_rooms or c.node == sim.pos or c.node in ("cellar",)
                             or geo):
            raise InteractError("unbekannter Behälter")
        rect = _container_rect(sim, c)
        extra = dict(frame=geo["frame"], level=geo["level"]) if geo else {}
        return dict(kind=kind, id=rid, name=de_text(c.name), node=c.node, rect=rect,
                    tile=[rect[0], rect[1]] if rect else None, **extra)
    if kind == "bed":                                   # Bett des Starthauses (#108)
        o = _bed_obj(sim, rid)
        if o is None:
            raise InteractError("unbekanntes Bett")
        return dict(kind=kind, id=rid, name=_bed_name(o), node=o["node"],
                    rect=[o["x"], o["y"], o["w"], o["h"]], tile=[o["x"], o["y"]],
                    level=o.get("level", 0))
    if kind == "door":
        if not (isinstance(rid, str) and rid.startswith("door:") and "|" in rid):
            raise InteractError("unbekannte Tür")
        a, b = _door_sides(rid)
        e = w.edges.get((a, b))
        bd = w.bdoors.get(tuple(sorted((a, b))))
        if e is None or (e["outside"] and not bd) or not (bd or rid in _home_door_ids(sim)):
            raise InteractError("unbekannte Tür")
        if bd:                                        # Tuer eines fremden Gebaeudes (#92)
            rn = w.nodes[bd["node"]]
            return dict(kind=kind, id=rid, name=_door_name(sim, rid), node=_door_stand(sim, rid),
                        rect=bd["rect"], tile=[bd["rect"][0], bd["rect"][1]],
                        frame=bd.get("frame", rn.frame), level=bd["level"])
        rect = w.door_rects.get(tuple(sorted((a, b))))
        if rect is None:                              # Kellertuer: Markierung im Flur (Darstellung)
            flur = a if a in w.home_rooms else b
            t = sess.layout.object_tile(rid, flur)
            rect = [t[0], t[1], 1, 1]
        return dict(kind=kind, id=rid, name=_door_name(sim, rid), node=_door_stand(sim, rid),
                    rect=rect, tile=[rect[0], rect[1]])
    if kind == "window":
        wid = str(rid)[7:] if str(rid).startswith("window:") else None
        win = w.windows.get(wid)
        if win is None:
            raise InteractError("unbekanntes Fenster")
        return dict(kind=kind, id=rid, name=_window_name(sim, wid), node=_window_stand(sim, wid),
                    rect=list(win["rect"]), tile=[win["rect"][0], win["rect"][1]],
                    frame=win["frame"], level=win["level"], cell=win["cell"])
    if kind == "corpse":
        row = next((c for c in sess._corpses() if c["id"] == rid), None)
        if row is None:
            raise InteractError("unbekannte Leiche")
        m = sim.corpse_member(rid)
        nm = f"Leiche: {m.name}" if m and m.name else "Unbekannte Leiche"
        return dict(kind=kind, id=rid, name=nm, node=sim.objects[rid]["node"],
                    rect=[row["tile"][0], row["tile"][1], 3, 1], tile=row["tile"])
    if kind == "pet":
        row = next((p for p in sess._pets() if p["id"] == rid and p.get("tile")), None)
        if row is None:
            raise InteractError("unbekanntes Tier")
        p = sim.pets[rid]
        label = {"hund": "Hund", "katze": "Katze", "kleintier": "Kleintier"}.get(p["species"], "Tier")
        nm = f"{p['name']} ({label})" if p["name"] else label
        return dict(kind=kind, id=rid, name=nm, node=PETS.node_of(sim, p),
                    rect=[row["tile"][0], row["tile"][1], 1, 1], tile=row["tile"])
    if kind == "tap":
        if rid not in _tap_nodes(sim):
            raise InteractError("unbekannter Wasserhahn")
        rect = _tap_rect(sim, rid)
        return dict(kind=kind, id=rid, name="Wasserhahn", node=rid, rect=rect,
                    tile=[rect[0], rect[1]] if rect else None)
    if kind == "water":
        s = w.water_sources.get(str(rid)[6:]) if str(rid).startswith("water:") else None
        if s is None:
            raise InteractError("unbekannte Wasserstelle")
        x, y = s["tile"]
        return dict(kind=kind, id=rid, name=de_text(w.nodes[s["node"]].name), node=s["node"],
                    rect=[x, y, 1, 1], tile=[x, y])
    if kind == "pv":
        s = PV.system_at(sim)
        if s is None or rid != f"pv:{s['key']}":
            raise InteractError("keine Solaranlage hier")
        return dict(kind=kind, id=rid, name="Solaranlage", node=sim.pos, rect=None, tile=None)
    if kind == "charger":                               # Wallbox / Ladesaeule (#104)
        c = CH.find(sim, rid)
        if c is None:
            raise InteractError("kein Ladepunkt hier")
        cn = f"cell_{c['cell']}"
        return dict(kind=kind, id=rid, name="Ladesäule" if c["kind"] == "public" else "Wallbox",
                    node=cn if cn in w.nodes else sim.pos, rect=[c["tile"][0], c["tile"][1], 1, 1],
                    tile=list(c["tile"]), cell=c["cell"])
    if kind == "structure":                             # Bauwerk (#99)
        cell, st = CS.get(sim, str(rid))
        if st is None:
            raise InteractError("kein Bauwerk hier")
        cn = f"cell_{cell}"
        return dict(kind=kind, id=rid, name=CS.view_struct(st)["name"],
                    node=cn if cn in w.nodes else sim.pos,
                    rect=[st["x"], st["y"], st["w"], st["h"]],
                    tile=[st["x"] + st["w"] // 2, st["y"] + st["h"] // 2], cell=cell)
    if kind == "item":
        if sim.count(rid) < 1:
            raise InteractError("Gegenstand nicht im Inventar")
        return dict(kind=kind, id=rid, name=de(rid), node=None, rect=None, tile=None)
    if kind in ("stairs", "elevator"):
        return _shaft_info(sess, kind, rid)
    raise InteractError("unbekannte Art von Ziel", 400)


def targets(sess):
    """Alle klickbaren Ziele (Starthaus + Objekte am aktuellen Ort)."""
    sim, w = sess.sim, sess.sim.world
    out = []
    seen = set()

    def add(kind, rid):
        if (kind, rid) in seen:
            return
        seen.add((kind, rid))
        try:
            d = info(sess, (kind, rid))
        except InteractError:
            return
        d["ref"] = {"kind": kind, "id": rid}
        d["node_name"] = _node_name(sim, d["node"]) if d.get("node") else None
        d["here"] = d.get("node") == sim.pos
        if kind == "container":
            d["state"] = "durchsucht" if rid in sim.contents else "ungeöffnet"
            veh = DRIVE.target_view(sim, rid)           # Fahrzeug zum Fahren (#97)
            if veh:
                d["vehicle"] = veh
        elif kind == "door":
            lk = _door_lock(sim, rid)
            d["state"] = ("verschlossen" if lk and sim.locks.get(lk) == "locked"
                          else sim.door_state(*_door_sides(rid)))
            d["door"] = door_view(sim, rid)
        elif kind == "window":
            d["state"] = WIN.get(sim, rid[7:])
            d["window"] = dict(state=WIN.display_state(sim, rid[7:]),
                               passable=WIN.passable(sim, rid[7:]),
                               latched=w.windows[rid[7:]]["latched"])
        elif kind == "corpse":
            d["state"] = STATE_DE.get(sim.obj_get(rid), sim.obj_get(rid))
        elif kind == "pet":
            d["state"] = PETS.state_word(sim, rid)
        elif kind == "elevator":
            d["state"] = "fährt" if sim.power_ok() else "steht (kein Strom)"
        elif kind == "pv":
            st = PV.status(sim, PV.system_at(sim))
            d["pv"] = st
            d["state"] = f"{st['w'] / 1000.0:.1f} kW" + (f", Akku {st['battery_pct']} %" if st["battery_pct"] is not None else "")                 + (", Inselbetrieb möglich" if st["island"] else "")
        elif kind == "charger":
            c = CH.find(sim, rid)
            pw = CH.supply(sim, c)
            d["charger"] = CH.view(c) | {"power": pw}
            d["state"] = f"{c['kw']:.0f} kW, " + {"grid": "Netz", "island": "Solarstrom/Speicher"}.get(pw, "kein Strom")
        elif kind == "structure":
            _c, st = CS.get(sim, rid)
            v = CS.view_struct(st)
            d["structure"] = v
            d["state"] = ("offen" if v["open"] else "geschlossen") if st["type"] == "gate" else                 (f"{v['fill_l']:.0f} / {v['capacity_l']:.0f} l" if "fill_l" in v else "")
        elif kind == "water":
            s = w.water_sources[rid[6:]]
            ok, _why = WATERQ.available(sim, s)
            d["state"] = (WATERQ.quality_word(sim, s) if ok else "versiegt") \
                if s["node"] == sim.pos else ("läuft" if ok else "versiegt")
        d.pop("kind"), d.pop("id")
        out.append(d)

    for cid, c in sorted(w.containers.items()):
        if c.node in w.home_rooms or c.node == sim.pos or (c.node == "cellar" and c.xy):
            if c.xy or c.node == sim.pos:
                add("container", cid)
    for sh in w.shafts:                       # Treppe/Aufzug: ein Ziel je Ebene (#83)
        for lv in sorted(int(k) for k in sh["rooms"]):
            if shaft_node(sim, sh, lv) in w.nodes:
                add(sh["kind"], f"{sh['id']}@{lv}")
    for bid in bed_ids(sim):
        add("bed", bid)
    for did in _home_door_ids(sim):
        add("door", did)
    seen_corpses = set()
    for row in sess._corpses():
        add("corpse", row["id"])
        seen_corpses.add(row["id"])
    if w.dead_bags and seen_corpses:                  # Taschen/Geldbeutel sichtbarer Toter (#94)
        for node in sorted(DEAD.visible_nodes(sess)):
            for cid in w.nodes[node].containers:
                if w.dead_bags.get(cid) in seen_corpses:
                    add("container", cid)
    for row in sess._pets():
        if row.get("tile"):
            add("pet", row["id"])
    for nid in _tap_nodes(sim):
        if _tap_rect(sim, nid):
            add("tap", nid)
    for key in sorted(getattr(w, "water_sources", {})):         # Wasserstellen (#85)
        add("water", f"water:{key}")
    ps = PV.system_at(sim)                                      # Solaranlage des Hauses (#84)
    if ps is not None:
        add("pv", f"pv:{ps['key']}")
    ccell = getattr(sess, "cell", None)                         # Ladepunkte in der Naehe (#104)
    if w.cells is not None and ccell and w.cells.is_materialized(ccell):
        from .drive_api import player_m
        at = player_m(sess)
        for c, _dist in CH.near(sim, at, radius=CH.TARGET_M, cell=ccell):
            add("charger", c["id"])
    if w.cells is not None and ccell and w.cells.is_materialized(ccell):    # Bauwerke der Zelle (#99)
        for _ck, st in CS._structs(sim, None, ccell):
            add("structure", st["id"])
    keys, loose = BL.near_buildings(sess)                       # fremde Gebaeude in Sichtweite (#92)
    inside = w.nodes[sim.pos].bld
    for key in keys:                       # von aussen sieht man nur das Erdgeschoss (Etagen erst drinnen)
        bd = w.bld.get(key) or w.coarse_bld[key]
        for cid in bd["containers"]:
            if key == inside or w.cont_geo[cid]["level"] == 0:
                add("container", cid)
        for a, b in bd["doors"]:
            if key == inside or w.bdoors[(a, b)]["level"] == 0:
                add("door", Sim.door_id(a, b))
    for wid, win in sorted(w.windows.items()):                  # Fenster (#95): Starthaus + Gebaeude in Sichtweite
        if win["bld"] is None or win["bld"] in keys:
            add("window", WIN.oid(wid))
    for cid in loose:
        add("container", cid)
    return out


# ------------------------------------------------------------------ Kandidaten
def _ref_text(kind, rid):
    return f"{kind}/{rid}"


def _uses(items):
    return [{"item": i, "name": de(i)} for i in items]


def _blocking_lock(sim, dest):
    """Erstes verschlossenes Schloss auf dem Weg zu ``dest`` (das die Figur nicht selbst aufschliesst)."""
    if dest == sim.pos:
        return None
    r = sim.world.route(sim.pos, dest)
    if not r:
        return None
    for a, b in zip(r[2], r[2][1:]):
        lk = sim.world.edges[(a, b)]["lock"]
        if lk and sim.locks.get(lk) == "locked" \
                and not (sim.can_unlock(lk) or (lk == "cellar" and sim.world.key_container)):
            return lk
    return None


def _lock_door_id(w, lk):
    """Tuer-ID der Kante, die das Schloss ``lk`` sperrt (None, wenn keine)."""
    for (a, b), e in sorted(w.edges.items()):
        if a < b and e["lock"] == lk:
            return Sim.door_id(a, b)
    return None


def _tool_for(sim, lk):
    c = [(IT.info(s["item"])["force"], s["item"]) for s in sim.inv
         if IT.info(s["item"]).get("force", 0) >= LOCKS[lk]["difficulty"]]
    return min(c)[1] if c else None


def _tool_hint(lk):
    return "crowbar" if LOCKS[lk]["difficulty"] <= 3.0 else "bolt_cutter"


def pry_need(lk):
    """Noetige Staerke der Faehigkeit ``pry`` fuer das Schloss (force = 3 x pry, #74)."""
    return LOCKS[lk]["difficulty"] / CAT.PRY_PER_FORCE


def _lock_reason(sim, lk):
    tool = _tool_for(sim, lk)
    name = de_text(LOCKS[lk]["name"])
    if tool:
        return f"{name} ist verschlossen – mit {de(tool)} lässt sie sich aufbrechen"
    return (f"{name} ist verschlossen – {de(_tool_hint(lk))} würde helfen "
            f"(Hebelwerkzeug ab Stärke {pry_need(lk):.1f})")


def _pre(sim, node):
    return [Step("move", target=node)] if node and node != sim.pos else []


def _walk_min(sim, node):
    if not node or node == sim.pos:
        return 0.0
    r = sim.world.route(sim.pos, node)
    return float(r[0]) if r else 0.0


def _relevant(sim, aid, kind, rid):
    if kind == "pet":
        p = sim.pets.get(rid)
        if p is None or not PETS.alive(p):
            return False
        if aid == "free_pet":
            return p["species"] != "kleintier" and p["status"] == "eingesperrt"
        if aid == "take_pet":
            return p["species"] == "kleintier" and p["status"] != "folgt"
    if kind == "corpse" and aid == "cover_corpse":
        return sim.obj_get(rid) != "zugedeckt"
    if kind == "door":
        st = sim.obj_get(rid)
        if aid == "barricade_door":
            return st != "verbarrikadiert"
        if aid == "clear_barricade":
            return st == "verbarrikadiert"
        if aid in ("open_door", "close_door"):
            v = door_view(sim, rid)
            if aid == "open_door":
                return v["state"] == "closed"
            return v["state"] == "open"
    if kind == "window":
        st = WIN.get(sim, rid[7:])
        rules = {"window_open": st == "zu", "window_close": st == "offen",
                 "window_smash": st in ("zu", "offen"), "window_climb": st in ("offen", "kaputt"),
                 "window_barricade": st != "verbarrikadiert",
                 "window_unbarricade": st == "verbarrikadiert"}
        return rules.get(aid, True)
    return True


def _action_matches(d, klasse):
    objs = [p for p in d.get("params", {}).values() if p["typ"] == "object"]
    if any(p["typ"] == "message" for p in d.get("params", {}).values()):
        return False
    if klasse == "hahn":
        return not objs and any(c.get("art") == "objekt_im_raum" and c.get("klasse") == "hahn"
                                for c in d.get("bedingungen", []))
    return len(objs) == 1 and objs[0]["klasse"] == klasse


def _expand_args(sim, d, obj_name, rid):
    """Alle Parameter-Belegungen einer Aktion: Objekt fest, Gegenstaende nach Eigenschaft (je ein
    Kandidat), Aufzaehlungen je Wert. Rueckgabe Liste (args, suffix, uses, needs)."""
    decl = d.get("params", {})
    combos = [({}, [], [], [])]
    for name, p in sorted(decl.items()):
        nxt = []
        if p["typ"] == "object":
            nxt = [(dict(a, **{name: rid}), s, u, n) for a, s, u, n in combos]
        elif p["typ"] == "item" and p.get("affordance"):
            aff = p["affordance"]
            have = sorted({s["item"] for s in sim.inv if IT.info(s["item"]).get(aff)})
            if not have:
                nxt = [(a, s, u, n + [AFFORDANCE_DE.get(aff, aff)]) for a, s, u, n in combos]
            for it in have[:3]:
                nxt += [(dict(a, **{name: it}), s + [f"mit {de(it)}"], u + [it], n)
                        for a, s, u, n in combos]
        elif p["typ"] == "enum" and name not in ("was",):
            vals = p["werte"][:4]
            if d["id"] == "carry_corpse" and name == "ziel":      # nur Ziele, die es hier gibt (#109)
                vals = [v for v in vals if BODIES.carry_destination_exists(sim, v)]
            for v in vals:
                nxt += [(dict(a, **{name: v}), s + [ENUM_LABEL.get(v, v)], u, n)
                        for a, s, u, n in combos]
        else:
            nxt = combos          # int/num: Standardwert, Rest erledigt _bind
        combos = nxt
    return combos


def _action_cands(sess, kind, rid, node, name):
    sim = sess.sim
    reg = sess.game.registry
    klasse = CLASS_OF[kind]
    out = []
    for d in reg.visible():
        if not _action_matches(d, klasse) or not _relevant(sim, d["id"], kind, rid):
            continue
        for args, suffix, uses, needs in _expand_args(sim, d, name, rid):
            uses = list(uses)
            needs = list(needs)
            for c in d.get("bedingungen", []):        # Pflichtgegenstaende: benutzt bzw. fehlend
                if c.get("art") == "hat_item" and not str(c["item"]).startswith("$"):
                    if sim.count(c["item"]) >= c.get("menge", 1):
                        uses.append(c["item"])
                    else:
                        needs.append(de(c["item"]))
                elif c.get("art") == "hat_affordance" and not any(
                        p.get("affordance") == c["affordance"] for p in d.get("params", {}).values()):
                    aff, mn = c["affordance"], float(c.get("min", 0.01))
                    have = sorted(((-float(IT.info(s["item"]).get(aff) or 0), s["item"])
                                   for s in sim.inv
                                   if float(IT.info(s["item"]).get(aff) or 0) >= mn))
                    if have:                      # Faehigkeit statt festem Gegenstand (#74)
                        uses.append(have[0][1])
                    else:
                        needs.append(AFFORDANCE_DE.get(aff, aff))
            for it in EXTRA_USES.get(d["id"], ()):
                if sim.count(it) and it not in uses:
                    uses.append(it)
            if d["id"] == "feed_pet":
                p = sim.pets[rid]
                it = PETS._item_for(sim, p)
                if it:
                    uses.append(it)
                else:
                    needs.append("Tierfutter" + ("" if p["species"] == "kleintier" else " oder Konserven"))
            label = d["name"] + (" – " + ", ".join(suffix) if suffix else "")
            slug = "act." + d["id"] + "".join(f".{k}={v}" for k, v in sorted(args.items())
                                              if k not in [n for n, p in d["params"].items()
                                                           if p["typ"] == "object"])
            steps = _pre(sim, node) + [Step("action", action=d["id"], args=dict(args),
                                            definition=copy.deepcopy(d))]
            c = Cand(f"{_ref_text(kind, rid)}/{slug}", label, steps, "Aktion",
                     [u for u in uses if sim.count(u)], needs, ref=(kind, rid))
            if any(n in AFFORDANCE_DE.values() for n in needs):
                c.static = (False, "Dafür fehlt ein passender Gegenstand: "
                            + ", ".join(needs), ACT.estimate_minutes(d))
            out.append(c)
    return out


def _container_cands(sess, cid):
    sim, w = sess.sim, sess.sim.world
    c = w.containers[cid]
    node = c.node
    out = []
    cname = de_text(c.name)
    walk = _walk_min(sim, node)
    lk = _blocking_lock(sim, node)
    if cid not in sim.contents:
        m = float(IT.OPEN_MIN.get(c.otype, IT.DEFAULT_OPEN_MIN))
        cand = Cand(f"container/{cid}/open", f"{cname} durchsuchen", [Step("open", target=cid)],
                    "Aktion", ref=("container", cid), minutes=m + walk)
        if DRIVE.vehicle_locked(sim, cid):            # verschlossen: erst aufbrechen (#109)
            cand.static = (False, "Das Fahrzeug ist verschlossen – aufbrechen oder Schlüssel suchen",
                           m + walk)
            return [cand] + _vehicle_break_in_cands(sess, cid)
        if lk:
            cand.static = (False, _lock_reason(sim, lk), m + walk)
            tool = _tool_hint(lk)
            cand.needs = [de(tool)] if not _tool_for(sim, lk) else []
        out.append(cand)
        if lk:                      # Weg zum Behaelter versperrt: Zugang gleich hier anbieten (#95)
            did = _lock_door_id(w, lk)
            if did:
                out += [c for c in _door_cands(sess, did) if "/unlock" in c.id or "/force." in c.id]
        return out
    stacks = {}
    for s in sim.contents[cid]:
        st = stacks.setdefault(s["item"], {"qty": 0, "q": 0.0})
        cp = dict(s)
        sim._decay_stack(cp)                            # nur eine Kopie: Anzeige veraendert nichts
        st["q"] = max(st["q"], cp["q"])
        st["qty"] += s["qty"]
    all_c = _take_all_cand(sess, cid, stacks, walk)
    if all_c is not None:
        out.append(all_c)
    for it, st in sorted(stacks.items(), key=lambda kv: de(kv[0])):
        word = ""
        if IT.info(it).get("hl"):
            word = " (frisch)" if st["q"] > 0.7 else (" (noch gut)" if st["q"] > 0.4 else " (angegangen)")
        for qty, slug, lab in ((1, "1", f"{de(it)}{word} nehmen"),
                               (st["qty"], "all", f"alle {st['qty']}× {de(it)}{word} nehmen")):
            if slug == "all" and st["qty"] < 2:
                continue
            inf = IT.info(it)
            flat = w.nodes[sim.pos].cart_ok
            newcap = sim.capacity() + (inf.get("cap", 0.0) * qty if (flat or not inf.get("cart")) else 0.0)
            cm = IT.carry_mass(it)
            heavy = bool(cm and sim.load() + cm * qty > newcap + 1e-9)
            cand = Cand(f"container/{cid}/take.{it}.{slug}", lab,
                        _pre(sim, node) + [Step("take", item=it, qty=qty)], "Inhalt",
                        ref=("container", cid), minutes=0.3 + 0.05 * qty + walk)
            cand.static = (not heavy,
                           None if not heavy else
                           f"zu schwer: Traglast {sim.load():.1f}/{newcap:.1f} kg",
                           cand.minutes)
            out.append(cand)
    return out


def take_all_plan(sim, stacks):
    """(Schritte, Rest) fuer "Alles nehmen" (#108): je Stapel so viel, wie die Traglast erlaubt
    (Taschen/Rucksaecke zuerst, sie vergroessern die Traglast). Rest = Anzahl liegenbleibender Stuecke."""
    flat = sim.world.nodes[sim.pos].cart_ok
    cap, load = sim.capacity(), sim.load()
    steps, left = [], 0
    order = sorted(stacks.items(), key=lambda kv: (-IT.info(kv[0]).get("cap", 0.0), de(kv[0])))
    for it, st in order:
        inf = IT.info(it)
        cm = IT.carry_mass(it)
        gain = inf.get("cap", 0.0) if (flat or not inf.get("cart")) else 0.0
        n = st["qty"]
        while n > 0 and cm and load + cm * n > cap + gain * n + 1e-9:
            n -= 1
        if n > 0:
            steps.append(Step("take", item=it, qty=n))
            load += cm * n
            cap += gain * n
        left += st["qty"] - n
    return steps, left


def _take_all_cand(sess, cid, stacks, walk):
    """Erste Option eines durchsuchten Behaelters: alles nehmen, was die Traglast erlaubt."""
    if not stacks:
        return None
    sim = sess.sim
    node = sim.world.containers[cid].node
    steps, left = take_all_plan(sim, stacks)
    label = "Alles nehmen" if not left else f"Alles nehmen, was passt ({left} Stück bleiben liegen)"
    total = sum(st.qty for st in steps)
    cand = Cand(f"container/{cid}/takeall", label, _pre(sim, node) + steps, "Inhalt",
                ref=("container", cid), minutes=0.3 * len(steps) + 0.05 * total + walk)
    cand.static = (bool(steps), None if steps else "zu schwer: nichts passt mehr in die Traglast",
                   cand.minutes)
    return cand


def _corpse_bags(sess, oid):
    """Noch ungeoeffnete Taschen/Geldbeutel der Leiche ``oid`` (am selben Ort wie die Leiche)."""
    sim, w = sess.sim, sess.sim.world
    o = sim.objects.get(oid)
    if o is None:
        return []
    return sorted(cid for cid, boid in w.dead_bags.items()
                  if boid == oid and cid in w.containers and w.containers[cid].node == o["node"]
                  and cid not in sim.contents)


def _search_bags_cand(sess, oid):
    """Option "Taschen durchsuchen" (#109): oeffnet Geldbeutel/Tasche der Leiche (vorhandene
    Behaelter-Logik, Ansteckungsrisiko inklusive); danach sind sie normale Behaelter zum Ausnehmen."""
    sim, w = sess.sim, sess.sim.world
    bags = _corpse_bags(sess, oid)
    if not bags:
        return None
    node = w.containers[bags[0]].node
    minutes = sum(float(IT.OPEN_MIN.get(w.containers[b].otype, IT.DEFAULT_OPEN_MIN)) for b in bags)
    steps = _pre(sim, node) + [Step("open", target=b) for b in bags]
    return Cand(f"corpse/{oid}/search_bags", "Taschen durchsuchen", steps, "Aktion",
                uses=[u for u in ("work_gloves", "face_mask") if sim.count(u)], ref=("corpse", oid),
                minutes=minutes + _walk_min(sim, node))


def _vehicle_break_in_cands(sess, cid):
    """Aufbrech-Optionen eines verschlossenen Fahrzeugs (#109): mit Werkzeug oder blossen Haenden."""
    sim = sess.sim
    node = sess.sim.world.containers[cid].node
    walk = _walk_min(sim, node)
    out = []
    tool = next((n for n in ("crowbar", "axe", "hammer", "wrench", "screwdriver")
                 if sim.count(n) and IT.info(n).get("force", 0) >= DRIVE.FORCE_MIN_FORCE), None)
    name = de_text(sess.sim.world.container_name(cid))
    bt, bb = DRIVE.BREAKIN_TOOL, DRIVE.BREAKIN_BARE
    if tool:
        out.append(Cand(f"container/{cid}/force.{tool}",
                        f"{name} mit {de(tool)} aufbrechen (Lärm {bt['noise']:g})",
                        _pre(sim, node) + [Step("force", target="veh:" + cid, tool=tool)], "Aktion",
                        uses=[tool], ref=("container", cid), minutes=bt["minutes"] + walk))
    else:
        c = Cand(f"container/{cid}/force.tool", f"{name} mit Werkzeug aufbrechen",
                 _pre(sim, node) + [Step("force", target="veh:" + cid, tool="crowbar")], "Aktion",
                 needs=[de("crowbar")], ref=("container", cid), minutes=bt["minutes"] + walk)
        c.static = (False, f"Dafür fehlt ein Werkzeug – {de('crowbar')} oder Hammer würden helfen",
                    c.minutes)
        out.append(c)
    out.append(Cand(f"container/{cid}/force.bare",
                    f"Scheibe von {name} einschlagen (laut, {bb['injury']:.0%} Verletzungsrisiko)",
                    _pre(sim, node) + [Step("force", target="veh:" + cid, tool=None)], "Aktion",
                    ref=("container", cid), minutes=bb["minutes"] + walk))
    return out


def _door_cands(sess, did):
    sim, w = sess.sim, sess.sim.world
    a, b = _door_sides(did)
    lk = _door_lock(sim, did)
    locked = bool(lk and sim.locks.get(lk) == "locked")
    out = []
    for dest in (a, b):
        if dest == sim.pos:
            continue
        label = "durch die Tür nach " + _node_name(sim, dest)
        cand = Cand(f"door/{did}/go.{dest}", label, [Step("move", target=dest)], "Aktion",
                    ref=("door", did), minutes=_walk_min(sim, dest))
        bl = _blocking_lock(sim, dest)
        if bl:
            cand.static = (False, _lock_reason(sim, bl), cand.minutes)
            if not _tool_for(sim, bl):
                cand.needs = [de(_tool_hint(bl))]
        out.append(cand)
    if locked:
        L = LOCKS[lk]
        name = de_text(L["name"])
        keys = sorted({s["item"] for s in sim.inv + sim.personal
                       if lk in (s.get("keys") or IT.info(s["item"]).get("keys") or ())
                       or IT.info(s["item"]).get("key") == lk})
        unl = Cand(f"door/{did}/unlock", f"{name} aufschließen", [Step("open", target="lock:" + lk)],
                   "Aktion", uses=keys, ref=("door", did), minutes=0.5 + _walk_min(sim, _door_stand(sim, did)))
        if not (sim.can_unlock(lk) or (lk == "cellar" and sim.world.key_container)):
            unl.static = (False, "Dafür fehlt der Schlüssel", unl.minutes)
            unl.needs = ["Schlüssel"]
        out.append(unl)
        tool = _tool_for(sim, lk)
        fm = float(L["min_tool"]) + _walk_min(sim, _door_stand(sim, did))
        if tool:
            out.append(Cand(f"door/{did}/force.{tool}",
                            f"{name} mit {de(tool)} aufbrechen (Lärm {L['noise_tool']:g})",
                            [Step("force", target=lk, tool=tool)], "Aktion", uses=[tool],
                            ref=("door", did), minutes=fm))
        else:
            hint = _tool_hint(lk)
            c = Cand(f"door/{did}/force.tool", f"{name} mit Werkzeug aufbrechen",
                     [Step("force", target=lk, tool=hint)], "Aktion", needs=[de(hint)],
                     ref=("door", did), minutes=fm)
            c.static = (False, f"Dafür fehlt ein Werkzeug – {de(hint)} würde helfen "
                               f"(Hebelwerkzeug ab Stärke {pry_need(lk):.1f})", fm)
            out.append(c)
        if L["bare"]:
            out.append(Cand(f"door/{did}/force.bare",
                            f"{name} ohne Werkzeug aufbrechen (laut, {L['injury_bare']:.0%} Verletzungsrisiko)",
                            [Step("force", target=lk, tool=None)], "Aktion", ref=("door", did),
                            minutes=float(L["min_bare"]) + _walk_min(sim, _door_stand(sim, did))))
    out += _action_cands(sess, "door", did, _door_stand(sim, did), _door_name(sim, did))
    return out


def _water_cands(sess, rid, t):
    """Aus der Quelle trinken: Flasche fuellen, dann trinken (Stufe nach aktueller Qualitaet)."""
    sim = sess.sim
    s = sim.world.water_sources[rid[6:]]
    d = sess.game.registry.get("draw_water")
    if d is None:
        return []
    item = WATERQ.item_for_risk(WATERQ.risk(sim, s))
    steps = _pre(sim, t["node"]) + [
        Step("action", action="draw_water", args={"quelle": rid, "anzahl": 1},
             definition=copy.deepcopy(d)),
        Step("consume", item=item, qty=1)]
    c = Cand(f"water/{rid}/drink", "Aus der Wasserstelle trinken", steps, "Aktion",
             ref=("water", rid), minutes=2.0 + _walk_min(sim, t["node"]))
    if sim.count("empty_bottle") < 1 and not sim.vessels():
        c.needs = [AFFORDANCE_DE["contain_liquid"]]
        c.static = (False, "Dafür fehlt ein Gefäß: " + AFFORDANCE_DE["contain_liquid"], c.minutes)
    return [c]


def _treat_cands(sess, it):
    sim = sess.sim
    d = sess.game.registry.get("treat_water")
    if d is None or it not in WATERQ.WATER_ITEMS:
        return []
    out = []
    for method, label, uses in (("boil", "Wasser abkochen", []),
                                ("filter", "Wasser filtern", [WATERQ.FILTER_ITEM]),
                                ("purify", "Wasser entkeimen", [WATERQ.TABLET_ITEM])):
        steps = [Step("action", action="treat_water", args={"verfahren": method, "anzahl": 1},
                      definition=copy.deepcopy(d))]
        c = Cand(f"item/{it}/treat.{method}", label, steps, "Aktion",
                 uses=[u for u in uses if sim.count(u)], ref=("item", it),
                 minutes=WATERQ.TREAT_MINUTES[method] + 0.5)
        why = WATERQ.treat_check(sim, method)
        if why:
            c.static = (False, why[:1].upper() + why[1:], c.minutes)
            c.needs = [de(u) for u in uses] or ["Wärmequelle"]
        out.append(c)
    return out


def _item_cands(sess, it):
    sim = sess.sim
    inf = IT.info(it)
    out = []
    out += _treat_cands(sess, it)
    if inf.get("kcal") or inf.get("water") or inf.get("heal"):
        verb = "trinken" if inf.get("water", 0) >= 0.3 else (
            "anwenden" if inf.get("heal") and not inf.get("kcal") else "essen")
        out.append(Cand(f"item/{it}/consume", f"{de(it)} {verb}", [Step("consume", item=it, qty=1)],
                        "Aktion", uses=[it], ref=("item", it), minutes=6.0))
    if inf.get("wearable") and not IT.personal(it):
        out.append(Cand(f"item/{it}/wear", f"{de(it)} anziehen", [Step("wear", item=it)], "Aktion",
                        uses=[it], ref=("item", it), minutes=1.0))
    if not IT.personal(it):
        out.append(Cand(f"item/{it}/drop", f"{de(it)} ablegen", [Step("drop", item=it, qty=1)],
                        "Aktion", uses=[it], ref=("item", it), minutes=0.12))
    return out


def candidates(sess, ref):
    """Kandidaten (ungeprueft) fuer ein Ziel."""
    kind, rid = ref
    t = info(sess, ref)
    sim = sess.sim
    if kind == "container":
        return _container_cands(sess, rid)
    if kind == "door":
        return _door_cands(sess, rid)
    if kind == "item":
        return _item_cands(sess, rid)
    if kind == "bed":
        return _bed_cands(sess, rid)
    if kind in ("pv", "charger", "structure"):
        return []                                   # Umbau ueber POST /api/pv/install, Laden ueber /api/drive/charge
    if kind in ("stairs", "elevator"):
        return _shaft_cands(sess, kind, rid)
    cands = _action_cands(sess, kind, rid, t["node"], t["name"])
    if kind == "corpse":
        c = _search_bags_cand(sess, rid)
        if c:
            cands.insert(0, c)
    if kind == "water":
        cands += _water_cands(sess, rid, t)
    if kind == "tap":
        c = Cand(f"tap/{rid}/drink", "Wasser aus dem Hahn trinken",
                 _pre(sim, rid) + [Step("consume", item="tap_water", qty=1)], "Aktion",
                 ref=ref, minutes=1.0 + _walk_min(sim, rid))
        cands.insert(0, c)
    return cands


# ------------------------------------------------------------------ Trockenlauf
def _friendly(sim, reason):
    r = scrub(str(reason or "geht gerade nicht"), sim.world)
    r = r.replace("Parameter ", "")
    return r[:1].upper() + r[1:]


def check(sess, cand):
    """(verfuegbar, Grund, Minuten) - fuer Anzeige UND vor der Ausfuehrung. Aendert nichts: Snapshot
    -> run_plan -> Restore, auch bei Ausnahmen."""
    if cand.static is not None:
        ok, why, m = cand.static
        return ok, (None if ok else why), round(m, 1)
    sim = sess.sim
    snap = sim.snapshot()
    t0 = sim.t
    try:
        out = EX.run_plan(sim, Plan(text=cand.label, steps=copy.deepcopy(cand.steps)))
        minutes = sim.t - t0
        alive = sim.alive
        status = out.status
        why = None
        if out.rejections:
            why = out.rejections[0].get("reason")
        else:
            bad = next((c for c in out.calls if not c.ok), None)
            why = bad.reason if bad else None
        if not alive:
            return False, "viel zu gefährlich: das würdest du nicht überleben", round(minutes, 1)
        if status == "executed" and not out.rejections:
            return True, None, round(minutes, 1)
        return False, _friendly(sim, why), round(max(minutes, cand.minutes), 1)
    finally:
        sim.restore(snap)


def _opt(cand, ok, why, minutes):
    return {"option_id": cand.id, "label": cand.label, "group": cand.group,
            "minutes": minutes, "available": bool(ok), "reason": None if ok else why,
            "uses": _uses(cand.uses), "needs": list(cand.needs), "idea": cand.idea}


def _sorted(opts):
    return sorted(opts, key=lambda o: (not o["available"], not o["option_id"].endswith("/takeall"),
                                       GROUP_ORDER.get(o["group"], 9),
                                       o["minutes"], o["label"]))


def options(sess, ref, with_item=None):
    """Optionen eines Ziels (Antwort von ``POST /api/interact/options``)."""
    sim = sess.sim
    t = info(sess, ref)
    if with_item is not None and sim.count(with_item) < 1:
        raise InteractError("Gegenstand nicht im Inventar", 400)
    cands = candidates(sess, ref)
    opts = []
    for c in cands:
        ok, why, m = check(sess, c)
        # Zustandswidersprueche ("ist bereits ...") sind keine Lernhilfe: ausblenden
        if not ok and why and ("bereits" in why or "nicht eingesperrt" in why):
            continue
        opts.append(_opt(c, ok, why, m))
    note = None
    if with_item is not None:
        opts = [o for o in opts if any(u["item"] == with_item for u in o["uses"])]
        if not opts:
            note = f"Mit {de(with_item)} fällt dir hier nichts Naheliegendes ein."
    prefix = f"{t['name']}: " if with_item is None else f"{t['name']} + {de(with_item)}: "
    return {"ref": {"kind": ref[0], "id": ref[1]}, "name": t["name"],
            "with_item": ({"item": with_item, "name": de(with_item)} if with_item else None),
            "options": _sorted(opts), "prefix": prefix, "note": note}


# ------------------------------------------------------------------ Ideen (LLM schlaegt vor)
def _step_tokens(st):
    toks = {st.target, st.item, st.tool}
    for v in (st.args or {}).values():
        toks.add(v)
    return {str(t) for t in toks if t}


def ideas(sess, ref, with_item=None):
    """Kreative Ideen: das LLM schlaegt Plaene vor, der Sim-Kern prueft jede im Trockenlauf; nur
    Ausfuehrbare werden angezeigt (mit idea=true). Nichts davon schreibt Zustand."""
    sim, game = sess.sim, sess.game
    t = info(sess, ref)
    planner = game.planner
    std = candidates(sess, ref)
    ex = state_excerpt(sim, registry=game.registry)
    ctx = {"excerpt": ex, "ref": {"kind": ref[0], "id": ref[1], "name": t["name"],
                                  "node": t["node"]},
           "with_item": with_item, "known": [c.label for c in std],
           "inventory": [{"item": i, "de": de(i), "qty": n} for i, n in sim.inv_counts().items()]}
    raw, meta = (None, {})
    if hasattr(planner, "ideas"):
        try:
            raw, meta = planner.ideas(ctx)
        except Exception as e:                     # Netz/LLM-Fehler: keine Ideen, kein Absturz
            raw, meta = None, {"error": f"{type(e).__name__}: {e}"[:160]}
    meta = meta or {}
    game.cost += meta.get("cost_usd", 0.0) or 0.0
    lst = raw.get("ideas") if isinstance(raw, dict) else None
    lst = lst if isinstance(lst, list) else []
    stdsig = {tuple(_sig(c.steps)) for c in std}
    keep, dropped = [], []
    key = _ref_text(*ref)
    sess.idea_cache = {k: v for k, v in sess.idea_cache.items() if not k.startswith(key)}
    n = 0
    toks = {ref[1], t.get("node") or "", "lock:" + (_door_lock(sim, ref[1]) or "-")
            if ref[0] == "door" else ""}
    if ref[0] == "container":
        toks.add(ref[1])
    for idea in lst[:MAX_IDEAS * 2]:
        if len(keep) >= MAX_IDEAS:
            break
        label = str(idea.get("label") or "").strip()[:90] if isinstance(idea, dict) else ""
        if not label or not isinstance(idea.get("steps"), list):
            dropped.append(("(ohne Beschriftung/Schritte)", "unvollständig"))
            continue
        plan = parse_plan({"steps": idea["steps"]}, ex, label, game.registry)
        why = None
        if plan.invalid:
            why = "ungültige Schritte: " + plan.invalid[0]["why"]
        elif not plan.steps or len(plan.steps) > MAX_IDEA_STEPS:
            why = "keine/zu viele Schritte"
        elif any(s.prim == "declare" or s.new for s in plan.steps):
            why = "darf keine Gegenstände festlegen oder neue Aktionen erfinden"
        elif not any(_step_tokens(s) & (toks | ({with_item} if with_item else set()))
                     or (ref[0] == "item" and ref[1] in _step_tokens(s))
                     or (ref[1] in {str(v) for s in plan.steps for v in (s.args or {}).values()})
                     for s in plan.steps):
            why = "hat mit dem Objekt nichts zu tun"
        sig = tuple(_sig(plan.steps))
        if why is None and (sig in stdsig or sig in {tuple(_sig(c.steps)) for c in keep}):
            why = "gibt es schon als Option"
        cand = None
        if why is None:
            n += 1
            used = sorted({v for s in plan.steps for v in (_step_tokens(s)) if sim.count(v)})
            cand = Cand(f"{key}/idea.{n}", label, plan.steps, "Idee",
                        used, [], idea=True, ref=ref)
            ok, rsn, m = check(sess, cand)
            if not ok:
                why, cand = f"Trockenlauf scheitert: {rsn}", None
            elif m <= 0:
                why, cand = "bewirkt nichts (kostet keine Zeit)", None
            else:
                cand.minutes = m
        if cand is None:
            dropped.append((label, why))
        else:
            keep.append(cand)
    out = []
    for c in keep:
        sess.idea_cache[c.id] = c
        out.append(_opt(c, True, None, c.minutes))
    game._log({"kind": "ideas", "ref": list(ref), "with_item": with_item, "proposed": len(lst),
               "kept": [c.label for c in keep], "dropped": dropped,
               "cost_usd": round(meta.get("cost_usd", 0.0) or 0.0, 5),
               "llm_error": meta.get("error")})
    return {"ref": {"kind": ref[0], "id": ref[1]}, "options": _sorted(out),
            "proposed": len(lst), "dropped": len(dropped),
            "note": None if out else "Dazu fällt mir nichts Ausführbares ein."}


def _sig(steps):
    return [(s.prim, s.target, s.item, s.qty, s.tool, s.action,
             tuple(sorted((s.args or {}).items()))) for s in steps]


# ------------------------------------------------------------------ Ausfuehren
def resolve(sess, option_id):
    """Option-ID -> Kandidat (Ideen aus dem Cache, sonst deterministisch neu aufgebaut)."""
    if option_id in sess.idea_cache:
        return sess.idea_cache[option_id]
    parts = str(option_id).split("/", 2)
    if len(parts) != 3 or parts[0] not in KINDS:
        raise InteractError("unbekannte Option", 404)
    if ".idea." in option_id or parts[2].startswith("idea."):
        raise InteractError("diese Idee ist veraltet – bitte „Mehr Ideen…“ erneut öffnen", 409)
    ref = (parts[0], parts[1])
    try:
        cands = candidates(sess, ref)
    except KeyError:
        raise InteractError("unbekanntes Ziel", 404)
    for c in cands:
        if c.id == option_id:
            return c
    raise InteractError("die Option gibt es nicht mehr – bitte Menü neu öffnen", 409)
