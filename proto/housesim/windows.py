"""Fenster der Hex-Welt als Sim-Objekte (#95).

Fenster stehen als ``window``-Kacheln im Struct-Raster des Exports. ``scan`` fasst sie je Gebaeude
(Erdgeschoss) zu Segmenten zusammen und ordnet jedem die Innenseite (Raumknoten) und die Aussenseite
(Eingangsknoten bzw. "outside") zu. Das Ergebnis ist reine, deterministische Weltdaten
(``World.windows``); der veraenderliche Zustand lebt im Sim-Kern (``sim.obj_state["window:<id>"]``):

    zu | offen | kaputt (eingeschlagen) | verbarrikadiert

Alle Zustandswechsel laufen ueber die Wirkung ``window`` (effects.py) und damit ueber die Funktionen
dieses Moduls: Zeit, Laerm, Verletzung durch Glas, Brettervorrat (Senke ``used``), Einsteigen
(Positionswechsel zwischen Innen- und Aussenknoten). Nichts davon erfindet Dinge.
"""
from __future__ import annotations

import base64
import random

from . import items as IT
from .names import de, de_text

STATES = ("zu", "offen", "kaputt", "verbarrikadiert")
OPS = ("look", "open", "close", "smash", "climb", "barricade", "clear")
MAX_SEGMENT = 6                 # laengere Fensterbaender werden in Segmente dieser Laenge zerlegt
P_AJAR = 0.1                    # Anteil der Fenster, die von Anfang an offen stehen
P_LATCHED = 0.8                 # von aussen nicht zu oeffnen (verriegelt)
BOARD_ITEMS = ("wood_plank", "interior_wood_board", "tongue_and_groove_board", "decking_board")
BOARDS_NEEDED = 2
TOOL_FORCE = 1.0                # Hammer o. a. zum Annageln/Entfernen
MIN = dict(look=1.0, open=0.5, close=0.5, smash=1.0, climb=3.0, barricade=15.0, clear=8.0)
NOISE = dict(smash_tool=3.0, smash_bare=4.0, barricade=1.5, clear=1.0)
INJ_SMASH_BARE = 0.35           # Faust gegen Glas
INJ_CLIMB_BROKEN = 0.2          # Scherben beim Durchsteigen
GLOVES_K = 0.4                  # Arbeitshandschuhe senken das Risiko


def oid(wid):
    return f"window:{wid}"


def _b64(s):
    return base64.b64decode(s)


def _runs(tiles):
    """4-zusammenhaengende Kachelgruppen (Menge von (x, y)) -> Liste von Mengen."""
    left, out = set(tiles), []
    while left:
        t = left.pop()
        grp, todo = {t}, [t]
        while todo:
            x, y = todo.pop()
            for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if n in left:
                    left.discard(n)
                    grp.add(n)
                    todo.append(n)
        out.append(grp)
    return out


def _segments(grp):
    """Gruppe -> Rechtecke [x, y, w, h] (lange Baender in Segmente von hoechstens MAX_SEGMENT)."""
    xs = [t[0] for t in grp]
    ys = [t[1] for t in grp]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    w, h = x1 - x0 + 1, y1 - y0 + 1
    out = []
    if w >= h:
        n = max(1, -(-w // MAX_SEGMENT))
        step = -(-w // n)
        for i in range(0, w, step):
            out.append([x0 + i, y0, min(step, w - i), h])
    else:
        n = max(1, -(-h // MAX_SEGMENT))
        step = -(-h // n)
        for i in range(0, h, step):
            out.append([x0, y0 + i, w, min(step, h - i)])
    return out


def window_rects(wd, b):
    """Fensterrechtecke der Ebene 0 eines Gebaeudes im Raster seines Frames (bzw. der Welt)."""
    leg = wd["legend"]["struct"]
    if "window" not in leg:
        return []
    code = leg.index("window")
    frame = b.get("frame")
    if frame is not None:
        fr = next((f for f in wd.get("frames", []) if f["id"] == frame), None)
        if fr is None:
            return []
        data, W, H = _b64(fr["struct"]), fr["width"], fr["height"]
    else:
        data, W, H = _b64(wd["struct"]), wd["width"], wd["height"]
    bx, by, bw, bh = b["rect"]
    tiles = set()
    for y in range(max(0, by - 1), min(H, by + bh + 1)):
        row = y * W
        for x in range(max(0, bx - 1), min(W, bx + bw + 1)):
            if data[row + x] == code:
                tiles.add((x, y))
    out = []
    for grp in sorted(_runs(tiles), key=lambda g: min(g)):
        out += _segments(grp)
    return out


def sides(rect, room_at):
    """Innenraum eines Fensterrechtecks: ``room_at(x, y)`` -> Raumkennung oder None. Genau eine
    der beiden Seiten muss ein Raum sein (sonst None, z. B. Innenfenster oder Fassade ohne Raum)."""
    x, y, w, h = rect
    if w >= h:
        pa, pb = (x + w // 2, y - 1), (x + w // 2, y + h)
    else:
        pa, pb = (x - 1, y + h // 2), (x + w, y + h // 2)
    ra, rb = room_at(*pa), room_at(*pb)
    if (ra is None) == (rb is None):
        return None
    return ra if ra is not None else rb


def register(w, cell, bid, wd, b, room_at, outer, bld=None):
    """Fenster eines Gebaeudes anlegen: ``room_at(x, y)`` -> Raumknoten-ID der Ebene 0 oder None,
    ``outer`` = Aussenknoten (Eingang) bzw. fuer Grobknoten der Zugangsknoten. Rueckgabe Anzahl."""
    n = 0
    for k, rect in enumerate(window_rects(wd, b)):
        inner = sides(rect, room_at)
        if inner is None or inner not in w.nodes:
            continue
        wid = f"{cell}_{bid}_{k}"
        rng = random.Random(f"{w.seed}|win|{wid}")
        w.windows[wid] = dict(
            id=wid, rect=list(rect), frame=b.get("frame"), level=0, cell=cell, inner=inner,
            outer=outer, bld=bld, latched=rng.random() < P_LATCHED,
            init="offen" if rng.random() < P_AJAR else "zu")
        n += 1
    return n


# ------------------------------------------------------------------ Zustand
def get(sim, wid):
    w = sim.world.windows.get(wid)
    if w is None:
        return None
    return sim.obj_state.get(oid(wid), {}).get("zustand", w["init"])


def _set(sim, wid, state):
    st = sim.obj_state.setdefault(oid(wid), {})
    st["zustand"] = state
    if state == "kaputt":
        st["glas"] = "kaputt"


def broken_glass(sim, wid):
    return sim.obj_state.get(oid(wid), {}).get("glas") == "kaputt"


def here(sim):
    """Fenster-IDs (``window:<id>``) beider Seiten des aktuellen Knotens, sortiert."""
    w = sim.world
    if not w.windows:
        return []
    return sorted(oid(k) for k, v in w.windows.items() if sim.pos in (v["inner"], v["outer"]))


def any_open(sim, node):
    """Steht ein Fenster dieses Raums offen oder ist eingeschlagen (Luftaustausch, Tiere)?"""
    for k, v in sim.world.windows.items():
        if v["inner"] == node and get(sim, k) in ("offen", "kaputt"):
            return True
    return False


def side(sim, wid):
    w = sim.world.windows[wid]
    return "in" if sim.pos == w["inner"] else ("out" if sim.pos == w["outer"] else None)


def display_state(sim, wid):
    """Darstellungszustand fuer die API: closed | open | broken | barricaded."""
    return {"zu": "closed", "offen": "open", "kaputt": "broken",
            "verbarrikadiert": "barricaded"}[get(sim, wid)]


def passable(sim, wid):
    return get(sim, wid) in ("offen", "kaputt")


def _boards(sim):
    for it in BOARD_ITEMS:
        if sim.count(it) >= BOARDS_NEEDED:
            return it
    return None


def _tool(sim):
    return any(IT.info(s["item"]).get("force", 0) >= TOOL_FORCE for s in sim.inv)


def _gloves(sim):
    return any(x["item"] == "work_gloves" and x.get("worn") for x in sim.personal)


def _smash_tool(sim):
    c = [(IT.info(s["item"]).get("force", 0), s["item"]) for s in sim.inv
         if IT.info(s["item"]).get("force", 0) >= TOOL_FORCE]
    return min(c)[1] if c else None


# ------------------------------------------------------------------ Pruefung (Zustand)
def check(sim, op, wid):
    """Grund, warum ``op`` jetzt nicht geht, sonst None. Aendert nichts."""
    if op not in OPS:
        return f"unbekannte Fensteraktion {op!r}"
    w = sim.world.windows.get(wid)
    if w is None:
        return f"{oid(wid)} ist kein Fenster"
    if oid(wid) not in here(sim):
        return f"{oid(wid)} ist hier nicht"
    st, sd = get(sim, wid), side(sim, wid)
    if op == "look":
        return None
    if op == "open":
        if st == "verbarrikadiert":
            return "das Fenster ist von innen vernagelt"
        if st != "zu":
            return "das Fenster ist schon offen" if st == "offen" else "die Scheibe ist schon kaputt"
        if sd == "out" and w["latched"]:
            return "das Fenster ist von innen verriegelt - von aussen geht es nur einzuschlagen"
        return None
    if op == "close":
        if st != "offen":
            return "das Fenster ist nicht offen"
        return None
    if op == "smash":
        if st in ("kaputt", "verbarrikadiert"):
            return "die Scheibe ist schon kaputt" if st == "kaputt" else "das Fenster ist vernagelt"
        return None
    if op == "climb":
        if st == "verbarrikadiert":
            return "das Fenster ist vernagelt"
        if st not in ("offen", "kaputt"):
            return "das Fenster ist zu (erst oeffnen oder einschlagen)"
        if any(IT.info(s["item"]).get("cart") for s in sim.inv):
            return "mit dem Einkaufswagen kommst du nicht durchs Fenster"
        if sim.load() > sim.capacity() * 0.8:
            return "mit dieser Last kommst du nicht durchs Fenster"
        return None
    if op == "barricade":
        if sd != "in":
            return "ein Fenster verbarrikadiert man von innen"
        if st == "verbarrikadiert":
            return "das Fenster ist schon vernagelt"
        if not _tool(sim):
            return "zum Vernageln fehlt ein Werkzeug (z. B. Hammer)"
        if _boards(sim) is None:
            return f"zum Vernageln fehlen Bretter (mindestens {BOARDS_NEEDED})"
        return None
    if op == "clear":
        if sd != "in":
            return "die Bretter loest man von innen"
        if st != "verbarrikadiert":
            return "das Fenster ist nicht vernagelt"
        if not _tool(sim):
            return "zum Loesen der Bretter fehlt ein Werkzeug"
        return None
    return None


# ------------------------------------------------------------------ Ausfuehrung
def _hurt(sim, p):
    if p and _gloves(sim):
        p *= GLOVES_K
    if p and sim.rng_force.random() < p:
        sim.hp -= 0.2
        sim.stats["injuries"] += 1
        if sim.hp <= 0:
            sim._die("injury")
        return True
    return False


def describe_inside(sim, wid):
    """Was man durchs Fenster im Raum dahinter sieht (nur Sim-Daten)."""
    w = sim.world.windows[wid]
    node = sim.world.nodes[w["inner"]]
    dead = [o for o, d in sim.objects.items() if d["klasse"] == "corpse" and d["node"] == node.id]
    from . import pets as PETS
    pets = [p for p in sim.pets.values() if PETS.alive(p) and PETS.node_of(sim, p) == node.id]
    bits = [f"Du siehst in {de_text(node.name)}."]
    if dead:
        bits.append("Auf dem Boden liegt " + ("jemand reglos." if len(dead) == 1
                                              else f"{len(dead)} Menschen reglos."))
    if pets:
        bits.append("Drinnen regt sich ein Tier.")
    if not dead and not pets:
        bits.append("Nichts bewegt sich.")
    return " ".join(bits), len(dead)


def apply(sim, op, wid):
    """Fuehrt ``op`` aus (nach ``check``). Rueckgabe sim.Result. Kein Zustand ausser ueber diese
    Funktionen: Zeit (_advance), Laerm, Verletzung, Brettervorrat, Position."""
    from . import dead as DEAD
    from .sim import Result
    args = (op, wid)
    why = check(sim, op, wid)
    if why:
        return sim._fail("window", args, why)
    w = sim.world.windows[wid]
    sd = side(sim, wid)
    minutes = MIN[op]
    info = dict(window=oid(wid), op=op)
    if op == "look":
        sim._advance(minutes, "rest")
        if not sim.alive:
            return sim._ok("window", args, minutes, died=True, **info)
        if sd == "in":
            from .sources import window_view
            info["text"] = window_view(sim, "view")["text"]
        else:
            if get(sim, wid) == "verbarrikadiert":
                info["text"] = "Die Bretter versperren die Sicht."
            else:
                info["text"], n = describe_inside(sim, wid)
                sim.discover({w["inner"]})
                info["dead"] = n
        return sim._ok("window", args, minutes, **info)
    if op in ("open", "close"):
        sim._advance(minutes, "work")
        if not sim.alive:
            return sim._ok("window", args, minutes, died=True, **info)
        _set(sim, wid, "offen" if op == "open" else "zu")
        return sim._ok("window", args, minutes, state=get(sim, wid), **info)
    if op == "smash":
        tool = _smash_tool(sim)
        sim._advance(minutes, "work")
        if not sim.alive:
            return sim._ok("window", args, minutes, died=True, **info)
        _set(sim, wid, "kaputt")
        sim._make_noise(NOISE["smash_tool" if tool else "smash_bare"])
        injured = _hurt(sim, 0.0 if tool else INJ_SMASH_BARE)
        sim.stats["windows_smashed"] += 1
        return sim._ok("window", args, minutes, state="kaputt", injured=injured, tool=tool, **info)
    if op == "climb":
        broken = get(sim, wid) == "kaputt"
        sim._advance(minutes, "work")
        if not sim.alive:
            return sim._ok("window", args, minutes, died=True, **info)
        injured = _hurt(sim, INJ_CLIMB_BROKEN if broken else 0.0)
        if not sim.alive:
            return sim._ok("window", args, minutes, died=True, injured=injured, **info)
        dest = w["outer"] if sd == "in" else w["inner"]
        sim.pos = dest
        sim.visited.add(dest)
        DEAD.ensure_near(sim)
        return sim._ok("window", args, minutes, to=dest, injured=injured, **info)
    if op == "barricade":
        item = _boards(sim)
        sim._advance(minutes, "work")
        if not sim.alive:
            return sim._ok("window", args, minutes, died=True, **info)
        sim._take_from(sim.inv, item, BOARDS_NEEDED)
        sim.ledger["sink"][("used", item)] += BOARDS_NEEDED
        sim._make_noise(NOISE["barricade"])
        _set(sim, wid, "verbarrikadiert")
        return sim._ok("window", args, minutes, state="verbarrikadiert", boards=item, **info)
    if op == "clear":
        sim._advance(minutes, "work")
        if not sim.alive:
            return sim._ok("window", args, minutes, died=True, **info)
        sim._make_noise(NOISE["clear"])
        _set(sim, wid, "kaputt" if broken_glass(sim, wid) else "zu")
        return sim._ok("window", args, minutes, state=get(sim, wid), **info)
    return Result(False, 0.0, "unbekannte Fensteraktion")


def text(res):
    """Erzaehlsaetze zu einem Ergebnis (effects.WindowE.describe)."""
    i = res.info
    if i.get("died"):
        return []
    op = i["op"]
    if op == "look":
        return [i["text"]]
    if op == "open":
        return ["Du öffnest das Fenster."]
    if op == "close":
        return ["Du schließt das Fenster."]
    if op == "smash":
        out = ["Die Scheibe zersplittert" + (" - " + de(i["tool"]) + " tut seinen Dienst." if i.get("tool")
                                             else ", du hast es mit der Faust getan.")]
        if i.get("injured"):
            out.append("Eine Scherbe schneidet dich.")
        return out
    if op == "climb":
        return ["Du kletterst durchs Fenster." + (" Eine Scherbe schneidet dich." if i.get("injured") else "")]
    if op == "barricade":
        return ["Du nagelst Bretter vor das Fenster."]
    if op == "clear":
        return ["Du reißt die Bretter vom Fenster."]
    return []
