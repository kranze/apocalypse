"""Verwesung, Geruch und Gesundheitsrisiken (#69) - Teil des Sim-Kerns.

Zustand je Leiche in ``sim.bodies[oid]`` (gilt fuer JEDE Leiche, ``klasse == "corpse"`` in
``sim.objects``, woher sie auch kommt; fehlt der Eintrag, legt ihn ``ensure_state`` lazy an).
Das LLM schlaegt hoechstens Aktionen vor; alles Folgende schreibt nur dieser Code.

Verwesung = aufsummierte Temperatur-Tage (ADD, Basis 0 Grad C), nicht starre Zeiten. Unter 0 Grad
Stillstand. Draussen schneller als innen (``OUTDOOR_K``: mehr Insekten). Die Schwellen sind auf
20 Grad Innentemperatur kalibriert (Tabelle ``STAGES``).

Wirkungen (alle im Sim-Kern, nie direkt Gesundheitsschaden durch Naehe):
  Geruch  -> schlechtere Erholung beim Schlafen, weniger Appetit, schlechtere Stimmung, Uebelkeit
  Fliegen -> offene Lebensmittel im selben Raum verderben schneller (``decay_factor``)
  Anfassen/Tragen ab Stufe 5 -> Infektionsrisiko (Darmkeime), mit Handschuhen/Maske viel seltener
  Trauer  -> Einbruch der Stimmung bei der Entdeckung, klingt langsam ab; Begraben hilft
"""
from __future__ import annotations

import math
import random

from app.sim import constants as C

from . import catalog as CAT
from . import climate as CLIM
from . import dead as DEAD
from . import items as IT

DAY = float(C.MINUTES_PER_DAY)

# ------------------------------------------------------------------ Stufen
# (Nummer, Name, ADD-Schwelle des Beginns); bei 20 Grad innen: ADD / 20 = Tage
STAGES = (
    (1, "frisch", 0.0),                    # 0-3 h
    (2, "Leichenstarre", 2.5),             # 3-36 h
    (3, "beginnende Verwesung", 30.0),     # 1,5-3 d
    (4, "Aufblaehung", 60.0),              # 3-7 d
    (5, "Aufbrechen", 140.0),              # 1-2 Wochen
    (6, "aktive Verwesung", 280.0),        # 2-3 Wochen
    (7, "fortgeschrittene Verwesung", 420.0),   # 3-6 Wochen
    (8, "Austrocknung", 840.0),            # 1-3 Monate
    (9, "teilweise skelettiert", 1800.0),  # 3-12 Monate
    (10, "Skelett", 7300.0),               # ab ~1 Jahr
)
ADD_START = tuple(s[2] for s in STAGES)
OUTDOOR_K = 1.5                    # draussen schneller (Insekten)
GAME_STEP_MIN = 30.0               # Schrittweite fuer die Vorgeschichte (vor Spielbeginn)

# Geruchsstaerke 0..1 je Stufe (ab Stufe 3); Maximum bei aktiver Verwesung
SMELL_BY_STAGE = {3: 0.25, 4: 0.4, 5: 0.7, 6: 1.0, 7: 0.7, 8: 0.3, 9: 0.1}
FROZEN_SMELL_K = 0.3               # Frost daempft den Geruch
DOOR_LEAK = {"offen": 0.5}         # Anteil, der in den Nachbarraum zieht (Standard: zu = 0,15)
DOOR_LEAK_CLOSED = 0.15
WINDOW_OPEN_K = 0.4                # offenes Fenster (Lueften) im Raum
FLIES_FROM_STAGE = 3
FLIES_DECAY_K = 2.0                # offene Lebensmittel verderben doppelt so schnell

# Wirkungen des Geruchs
SMELL_SLEEP_K = 0.5                # Schlaferholung sinkt um bis zu 50 % bei Geruch 1
SMELL_MOOD_PER_H = 0.03            # Stimmungsverlust/h bei Geruch 1
NAUSEA_GAIN_PER_H = 0.5
NAUSEA_THRESHOLD = 0.4
NAUSEA_HALF_MIN = 60.0
APPETITE_SMELL_K = 0.5
APPETITE_NAUSEA_K = 0.3
APPETITE_MIN = 0.3

# Trauer
GRIEF_FIRST_MOOD, GRIEF_MORE_MOOD = -0.35, -0.15
GRIEF_MOOD_PER_H = 0.015
GRIEF_HALF_MIN = 36 * 60.0
BURY_MOOD, BURY_GRIEF_K = 0.15, 0.5
STRANGER_MOOD, STRANGER_GRIEF = -0.04, 0.05    # fremde Tote (#94): bedrueckend, aber keine Familie

# Infektion (Darmkeime)
CONTACT_RISK = {5: 0.35, 6: 0.5, 7: 0.45, 8: 0.2, 9: 0.08}    # je Stufe, ungeschuetzt
GLOVES_K, MASK_K = 0.3, 0.5
BURY_CONTACT_K = 0.5               # Beisetzen: zweiter, schwaecherer Kontakt
INCUBATION_H = (6.0, 24.0)
ILLNESS_DAYS = (2.0, 4.0)
ILLNESS_THIRST_PER_DAY = 0.25      # Durchfall -> Durst
ILLNESS_SLEEP_PER_DAY = 0.15       # Schwaeche
WATER_CONTAMINATION_P = 0.6        # unabgekochtes Wasser aus verunreinigter Quelle

# Tragen / Begraben
BODY_KG = (50.0, 80.0)
BODY_KG_BY_STAGE = {8: 0.5, 9: 0.25, 10: 0.1}      # Austrocknung/Skelett: leichter
BODY_CARRY_FACTOR = 5.0            # Last-Kapazitaet (Traglast frei) -> tragbare Koerpermasse
CARRY_MIN_PER_EDGE_K = 3.0         # langsam: Wegzeit x3
CARRY_BASE_MIN = 4.0
CARRY_TIRED, CARRY_THIRSTY = 0.05, 0.02            # je 70 kg
BURY_BASE_MIN = 180.0
BURY_MIN_RANGE = (120.0, 240.0)
BURY_TIRED, BURY_THIRSTY, BURY_HUNGRY = 0.12, 0.08, 0.05
GARDEN = "home_garden"


# ------------------------------------------------------------------ Hooks / Zugriff
def strength(sim):
    """HOOK Charakterprofil (#68): Kraft 0.3..1.5 (1.0 = Durchschnitt). Das Profil setzt spaeter
    ``sim.strength``; bis dahin gilt 1.0. Wirkt auf Tragen (Grenze) und Begraben (Dauer)."""
    return max(0.3, min(1.5, float(getattr(sim, "strength", 1.0))))


def _bodies(sim):
    return sim.__dict__.setdefault("bodies", {})


def _rng(sim):
    r = sim.__dict__.get("rng_infect")
    if r is None:
        r = sim.__dict__["rng_infect"] = random.Random(f"{sim.seed}|infect")
    return r


def _node_indoor(sim, node):
    n = sim.world.nodes.get(node)
    return bool(n and n.kind == "room")


def _node_level(sim, node):
    n = sim.world.nodes.get(node)
    return n.level if n else 0


def stage_of(add):
    st = 1
    for num, _name, start in STAGES:
        if add >= start:
            st = num
    return st


def stage_name(stage):
    return STAGES[stage - 1][1]


def rate_mult(indoor):
    return 1.0 if indoor else OUTDOOR_K


def days_to_stage(stage, temp_c, indoor=True):
    """Tage bis zum Beginn von ``stage`` bei konstanter Temperatur (inf bei <= 0 Grad)."""
    if temp_c <= 0:
        return math.inf
    return ADD_START[stage - 1] / (temp_c * rate_mult(indoor))


# ------------------------------------------------------------------ Zustand je Leiche
def init_corpse_state(sim, oid, died_at=None, indoor=None):
    """Legt den Verwesungszustand einer Leiche an. ``died_at`` = Spielminute des Todes (negativ =
    vor Spielbeginn; Standard: ~5-6 h vor dem Aufwachen, die Familie starb in der Nacht),
    ``indoor`` = in einem Raum des Hauses (Standard: aus dem Knoten). Die Vorgeschichte bis jetzt
    wird mit dem Temperaturmodell nachgerechnet. Von der Personenerzeugung (#68) pro Leiche
    aufrufbar; fehlt der Aufruf, legt ``ensure_state`` den Eintrag lazy an."""
    obj = sim.objects[oid]
    r = random.Random(f"{sim.seed}|{oid}|body")
    if died_at is None:
        died_at = -r.uniform(300.0, 360.0)
    kg = r.uniform(*BODY_KG)
    if indoor is None:
        indoor = _node_indoor(sim, obj["node"])
    lvl = _node_level(sim, obj["node"])
    add, t = 0.0, float(died_at)
    while t < sim.t - 1e-9:
        dt = min(GAME_STEP_MIN, sim.t - t)
        temp = CLIM.temp_at(sim, t + dt / 2.0, indoor, lvl)
        add += max(0.0, temp) * rate_mult(indoor) * dt / DAY
        t += dt
    _bodies(sim)[oid] = {"died_at": float(died_at), "add": add, "stage": stage_of(add),
                         "indoor": bool(indoor), "kg": round(kg, 1), "buried": False,
                         "temp": CLIM.temp_at(sim, sim.t, indoor, lvl), "told": 0,
                         "level": lvl}
    return _bodies(sim)[oid]


def ensure_state(sim):
    """Jede Leiche in ``sim.objects`` bekommt (lazy) einen Zustand, egal woher sie kommt."""
    DEAD.ensure_near(sim)                      # Tote der Hex-Welt am Ort der Figur (#94)
    b = _bodies(sim)
    for oid, o in sorted(sim.objects.items()):
        if o.get("klasse") == "corpse" and oid not in b:
            init_corpse_state(sim, oid)
    return b


def live_bodies(sim):
    """(oid, zustand) aller nicht begrabenen Leichen, sortiert."""
    b = ensure_state(sim)
    return [(oid, b[oid]) for oid in sorted(sim.objects)
            if sim.objects[oid].get("klasse") == "corpse" and not b[oid]["buried"]]


def body_stage(sim, oid):
    return ensure_state(sim)[oid]["stage"]


# ------------------------------------------------------------------ Tick (Phase 1: Physik/Welt)
def tick_world(sim, dt):
    """Verwesung fortschreiben (Temperatur-Tage). Aufruf aus ``Sim._tick`` nach dem Zeitvorschub."""
    t_mid = sim.t - dt / 2.0
    for oid, b in live_bodies(sim):
        b["indoor"] = _node_indoor(sim, sim.objects[oid]["node"])
        b["level"] = _node_level(sim, sim.objects[oid]["node"])
        temp = CLIM.temp_at(sim, t_mid, b["indoor"], b["level"])
        b["temp"] = temp
        b["add"] += max(0.0, temp) * rate_mult(b["indoor"]) * dt / DAY
        b["stage"] = stage_of(b["add"])


# ------------------------------------------------------------------ Geruch / Fliegen
def _window_open(sim, node):
    from . import windows as WIN
    return sim.obj_state.get(f"window:{node}", {}).get("zustand") == "offen" or WIN.any_open(sim, node)


def room_smell(sim, node):
    """Geruchsstaerke 0..1 in einem Knoten: Anzahl und Stufe der Leichen, Tuer offen/zu,
    Fenster offen (Lueften). Kein Gesundheitsschaden, nur Folgen fuer Schlaf/Appetit/Stimmung."""
    w = sim.world
    rest = 1.0
    for oid, b in live_bodies(sim):
        s = SMELL_BY_STAGE.get(b["stage"], 0.0)
        if s <= 0:
            continue
        if b.get("temp", 10.0) <= 0:
            s *= FROZEN_SMELL_K
        cnode = sim.objects[oid]["node"]
        if not b["indoor"]:
            c = s * 0.5 if node == cnode else 0.0      # draussen verfliegt der Geruch
        else:
            if _window_open(sim, cnode):
                s *= WINDOW_OPEN_K
            if node == cnode:
                c = s
            elif (cnode, node) in w.edges and not w.edges[(cnode, node)]["outside"]:
                c = s * DOOR_LEAK.get(sim.door_state(cnode, node), DOOR_LEAK_CLOSED)
            else:
                c = 0.0
        if c > 0:
            rest *= 1.0 - min(1.0, c)
    out = 1.0 - rest
    if out > 0 and _window_open(sim, node):
        out *= WINDOW_OPEN_K
    return min(1.0, out)


def flies_in(sim, node):
    """Fliegen im Raum: ab Stufe 3 bis zum Austrocknen (Stufe 8)."""
    return any(sim.objects[oid]["node"] == node and FLIES_FROM_STAGE <= b["stage"] <= 8
               for oid, b in live_bodies(sim))


def decay_factor(sim, node):
    """Verderb-Beschleunigung fuer offene Lebensmittel im Raum (Fliegen). HOOK fuer die
    Verfallsrechnung; 1.0 ohne Fliegen."""
    return FLIES_DECAY_K if flies_in(sim, node) else 1.0


# ------------------------------------------------------------------ Tick (Phase 3: Biologie)
def tick_bio(sim, dt, act):
    """Folgen von Geruch, Trauer und Krankheit. Aufruf aus ``Sim._tick`` im Biologie-Block."""
    f = dt / DAY
    st = sim.__dict__
    smell = room_smell(sim, sim.pos)
    if smell > 0:
        if act == "sleep":                   # schlechtere Erholung
            sim.sleep_need -= C.SLEEP_RECOVERY_PER_DAY * f * SMELL_SLEEP_K * smell
        sim.mood -= SMELL_MOOD_PER_H * smell * dt / 60.0
        if smell >= NAUSEA_THRESHOLD:
            st["nausea"] = min(1.0, st.get("nausea", 0.0) + NAUSEA_GAIN_PER_H * smell * dt / 60.0)
    st["nausea"] = st.get("nausea", 0.0) * 0.5 ** (dt / NAUSEA_HALF_MIN)
    g = st.get("grief", 0.0)
    if g > 1e-6:
        sim.mood -= GRIEF_MOOD_PER_H * g * dt / 60.0
        st["grief"] = g * 0.5 ** (dt / GRIEF_HALF_MIN)
    ill = st.get("illness")
    if ill and sim.t >= ill["onset"]:
        sim.thirst -= ILLNESS_THIRST_PER_DAY * ill["sev"] * f
        sim.sleep_need -= ILLNESS_SLEEP_PER_DAY * ill["sev"] * f
        rate = 1.0 + (1.0 if act == "sleep" else 0.5 if act in ("rest", "wait", "phone") else 0.0)
        rate += 0.5 if sim.thirst > 0.5 else 0.0
        if sim.thirst < 0.15:
            rate = 0.2                      # ausgetrocknet erholt man sich kaum
        ill["remaining"] -= f * rate
        if ill["remaining"] <= 0:
            st["illness"] = None
            sim.stats["illness_over"] += 1
    sim.mood = max(-1.0, min(1.0, sim.mood))
    sim.thirst = min(1.0, max(0.0, sim.thirst))
    sim.sleep_need = min(1.0, max(0.0, sim.sleep_need))


def appetite_factor(sim):
    """Anteil der Nahrung, der bei Geruch/Uebelkeit wirklich ankommt (1.0 = normal)."""
    smell = room_smell(sim, sim.pos)
    nausea = sim.__dict__.get("nausea", 0.0)
    return max(APPETITE_MIN, 1.0 - APPETITE_SMELL_K * smell - APPETITE_NAUSEA_K * nausea)


def on_consume(sim, item):
    """Medikamente verkuerzen die Krankheit (Antibiotika halbieren die Restdauer)."""
    ill = sim.__dict__.get("illness")
    if ill and item == "antibiotics":
        ill["remaining"] *= 0.5


def is_ill(sim):
    ill = sim.__dict__.get("illness")
    return bool(ill and sim.t >= ill["onset"])


# ------------------------------------------------------------------ Trauer
def on_discover(sim, oid):
    """Erste Entdeckung eines Familienmitglieds: Stimmungseinbruch, der langsam abklingt."""
    st = sim.__dict__
    if sim.objects.get(oid, {}).get("wid"):          # Fremde Tote (#94): bedrueckend, keine Trauer
        sim.mood = max(-1.0, sim.mood + STRANGER_MOOD)
        st["grief"] = min(1.0, st.get("grief", 0.0) + STRANGER_GRIEF)
        return
    first = not st.get("grief_seen")
    st["grief_seen"] = True
    sim.mood = max(-1.0, sim.mood + (GRIEF_FIRST_MOOD if first else GRIEF_MORE_MOOD))
    st["grief"] = min(1.0, st.get("grief", 0.0) + (0.6 if first else 0.25))


# ------------------------------------------------------------------ Infektion
def has_protection(sim):
    """(Handschuhe, Maske) im Gepaeck oder am Koerper."""
    def have(item):
        return any(s["item"] == item for s in sim.inv + sim.personal)
    return have("work_gloves"), have("face_mask")


def contact_risk(stage, gloves=False, mask=False):
    r = CONTACT_RISK.get(stage, 0.0)
    if gloves:
        r *= GLOVES_K
    if mask:
        r *= MASK_K
    return r


def infect(sim, onset_h=None):
    """Krankheit beginnt (Inkubation, dann Durchfall/Schwaeche ueber Tage); laeuft schon eine, nichts."""
    st = sim.__dict__
    if st.get("illness"):
        return False
    r = _rng(sim)
    st["illness"] = {"onset": sim.t + 60.0 * (onset_h if onset_h is not None
                                                else r.uniform(*INCUBATION_H)),
                     "remaining": r.uniform(*ILLNESS_DAYS), "sev": r.uniform(0.5, 1.0)}
    sim.stats["infections"] += 1
    return True


def handle_contact(sim, oid, scale=1.0):
    """Anfassen/Tragen: wuerfelt (geseedet) das Infektionsrisiko. Rueckgabe dict(risk, infected,
    protected). Wuerfelt nur, wenn das Risiko > 0 ist (stabiler Zufallsstrom)."""
    gloves, mask = has_protection(sim)
    risk = contact_risk(body_stage(sim, oid), gloves, mask) * scale
    infected = False
    if risk > 0 and _rng(sim).random() < risk:
        infected = infect(sim)
    return dict(risk=risk, infected=infected, protected=gloves or mask)


# ------------------------------------------------------------------ Wasser
def water_contaminated(sim, node):
    """Liegt eine Leiche (ab Stufe 3) im oder neben dem Knoten einer Wasserquelle? Quellen sind
    Knoten mit ``water_source`` (Regentonne, Brunnen, Bach); das Leitungsnetz zaehlt nicht.
    HOOK: bisher hat die Welt keine solchen Knoten."""
    if not getattr(sim.world.nodes.get(node), "water_source", False):
        return False
    near = {node} | set(sim.world.adj.get(node, ()))
    return any(sim.objects[oid]["node"] in near and b["stage"] >= 3 for oid, b in live_bodies(sim))


def drink_source(sim, node, boiled=False):
    """Trinken aus einer Wasserquelle: verunreinigt + nicht abgekocht -> Durchfallrisiko."""
    if boiled or not water_contaminated(sim, node):
        return dict(risk=0.0, infected=False)
    inf = _rng(sim).random() < WATER_CONTAMINATION_P and infect(sim)
    return dict(risk=WATER_CONTAMINATION_P, infected=bool(inf))


# ------------------------------------------------------------------ Tragen / Begraben
def body_mass(sim, oid):
    b = ensure_state(sim)[oid]
    return b["kg"] * BODY_KG_BY_STAGE.get(b["stage"], 1.0)


def carry_limit_kg(sim):
    """Tragbare Koerpermasse: freie Traglast (vorhandene Last/Kapazitaet-Mechanik) x Faktor x
    Kraft. HOOK: ``strength`` kommt spaeter aus dem Charakterprofil."""
    return max(0.0, sim.capacity() - sim.load()) * BODY_CARRY_FACTOR * strength(sim)


def carry_destination_exists(sim, to):
    """Gibt es das Tragziel ``to`` von hier aus ueberhaupt (Gebaeude/Garten/Nachbarraum)? Verschlossene
    Tueren zaehlen nicht dagegen: dann bleibt die Option sichtbar und nennt den Grund (#109)."""
    w = sim.world
    here = w.nodes[sim.pos]
    if to == "draussen":
        bd = w.bld.get(here.bld) if here.bld else None
        return bool(bd and w.route(sim.pos, bd["entrance"]))
    if to == "garten":
        return GARDEN in w.nodes and bool(w.route(sim.pos, GARDEN))
    return any((n in w.home_rooms or (here.bld and w.nodes[n].bld == here.bld))
               and not w.edges[(sim.pos, n)]["outside"] for n in sorted(w.adj[sim.pos]))


def carry_target(sim, to):
    """Ziel-Knoten + Weg + Minuten fuer 'garten' (Garten hinterm Haus) oder 'nebenan'
    (Nachbarraum im Haus). Rueckgabe (knoten, pfad, minuten) oder (None, None, grund)."""
    w = sim.world
    here = w.nodes[sim.pos]
    if to == "draussen":                       # fremdes Gebaeude (#94): vor die Haustuer
        bd = w.bld.get(here.bld) if here.bld else None
        r = w.route(sim.pos, bd["entrance"], locked_ok=False, locks=sim.locks) if bd else None
        if r is None:
            return None, None, "hier gibt es keinen Weg nach draußen, den du gehen könntest"
        path = r[2]
    elif to == "garten":
        r = w.route(sim.pos, GARDEN, locked_ok=False, locks=sim.locks) if GARDEN in w.nodes \
            else None
        if r is None:
            return None, None, "der Garten ist nicht erreichbar (verschlossen?)"
        path = r[2]
    else:
        cands = [n for n in sorted(w.adj[sim.pos])
                 if (n in w.home_rooms or (here.bld and w.nodes[n].bld == here.bld))
                 and not w.edges[(sim.pos, n)]["outside"]
                 and not w.edges[(sim.pos, n)]["lock"]]
        if not cands:
            return None, None, "es gibt keinen Nachbarraum, in den du ihn bringen koenntest"
        path = [sim.pos, cands[0]]
    minutes = CARRY_BASE_MIN
    for a, b in zip(path, path[1:]):
        e = w.edges[(a, b)]
        if not e["outside"] and sim.door_state(a, b) in ("verbarrikadiert", "verschlossen", "kaputt") \
                and sim.door_state(a, b) != "kaputt":
            return None, None, "eine Tür auf dem Weg ist verbarrikadiert oder abgeschlossen"
        minutes += e["minutes"] * CARRY_MIN_PER_EDGE_K
    return path[-1], path, minutes


def carry(sim, oid, to):
    """Leiche in den Nachbarraum ('nebenan') oder in den Garten tragen. Die Figur geht mit. Langsam,
    erschoepfend; ab Stufe 5 Infektionsrisiko (Handschuhe/Maske senken es)."""
    args = (oid, to)
    if not sim.alive:
        return sim._fail("carry", args, "tot")
    if to not in ("garten", "nebenan", "draussen"):
        return sim._fail("carry", args, "Ziel muss garten, nebenan oder draussen sein")
    if oid not in sim.objects_here("corpse"):
        return sim._fail("carry", args, f"{oid} ist hier nicht")
    ensure_state(sim)
    kg, lim = body_mass(sim, oid), carry_limit_kg(sim)
    if kg > lim + 1e-9:
        return sim._fail("carry", args, f"zu schwer: du schaffst etwa {lim:.0f} kg, er wiegt "
                                        f"etwa {kg:.0f} kg (Rucksack ablegen hilft)")
    target, path, minutes = carry_target(sim, to)
    if target is None:
        return sim._fail("carry", args, minutes)
    sim._advance(minutes, "work")
    if not sim.alive:
        return sim._ok("carry", args, minutes, died=True)
    contact = handle_contact(sim, oid)
    sim.objects[oid]["node"] = target
    sim.objects[oid].pop("cont", None)           # nicht mehr im Fahrzeug (#94)
    sim.pos = target
    sim.visited.add(target)
    ensure_state(sim)[oid]["indoor"] = _node_indoor(sim, target)
    ensure_state(sim)[oid]["level"] = _node_level(sim, target)
    k = kg / 70.0
    sim.sleep_need = max(0.0, sim.sleep_need - CARRY_TIRED * k)
    sim.thirst = max(0.0, sim.thirst - CARRY_THIRSTY * k)
    sim.stats["bodies_carried"] += 1
    return sim._ok("carry", args, minutes, target=target, stage=body_stage(sim, oid), **contact)


def best_dig(sim):
    """Staerke des besten Grabwerkzeugs im Gepaeck (Faehigkeit ``dig``, #74); 0 = keins."""
    return max([float(IT.info(s["item"]).get("dig") or 0.0) for s in sim.inv] or [0.0])


def bury_minutes(sim):
    d = best_dig(sim)
    f = max(0.7, min(1.5, CAT.DIG_REF / d)) if d > 0 else 1.0     # Spaten schneller als Kelle
    return max(BURY_MIN_RANGE[0], min(BURY_MIN_RANGE[1], BURY_BASE_MIN * f / strength(sim)))


def bury(sim, oid):
    """Im Garten begraben: Schaufel noetig, 2-4 h je nach Kraft, Erschoepfung. Die Leiche
    verlaesst das Haus (Objekt wird entfernt), Trauer lindert sich."""
    args = (oid,)
    if not sim.alive:
        return sim._fail("bury", args, "tot")
    if oid not in sim.objects_here("corpse"):
        return sim._fail("bury", args, f"{oid} ist hier nicht")
    if sim.pos != GARDEN and not DEAD.outdoors(sim, sim.pos):
        return sim._fail("bury", args, "begraben kannst du nur im Garten oder draußen "
                                       "(erst hinaustragen)")
    if best_dig(sim) < CAT.DIG_MIN:
        return sim._fail("bury", args, "dafuer brauchst du eine Schaufel (oder ein anderes "
                                       "Grabwerkzeug)")
    ensure_state(sim)
    minutes = bury_minutes(sim)
    sim._advance(minutes, "work")
    if not sim.alive:
        return sim._ok("bury", args, minutes, died=True)
    contact = handle_contact(sim, oid, BURY_CONTACT_K)
    sim.sleep_need = max(0.0, sim.sleep_need - BURY_TIRED)
    sim.thirst = max(0.0, sim.thirst - BURY_THIRSTY)
    sim.hunger = max(0.0, sim.hunger - BURY_HUNGRY)
    b = ensure_state(sim)[oid]
    b["buried"] = True
    del sim.objects[oid]
    sim.obj_state.pop(oid, None)
    st = sim.__dict__
    st["grief"] = st.get("grief", 0.0) * BURY_GRIEF_K
    sim.mood = max(-1.0, min(1.0, sim.mood + BURY_MOOD))
    sim.stats["bodies_buried"] += 1
    return sim._ok("bury", args, minutes, **contact)


# ------------------------------------------------------------------ Bilanz
def audit(sim):
    from .sim import LedgerError
    for oid, b in _bodies(sim).items():
        if b["add"] < -1e-9 or not 1 <= b["stage"] <= 10 or b["stage"] != stage_of(b["add"]):
            raise LedgerError(f"Leichenzustand ungueltig: {oid}")
    for oid, o in sim.objects.items():
        if o.get("klasse") == "corpse" and _bodies(sim).get(oid, {}).get("buried"):
            raise LedgerError(f"begrabene Leiche {oid} liegt noch im Haus")
    st = sim.__dict__
    for k in ("nausea", "grief"):
        if not (-1e-9 <= st.get(k, 0.0) <= 1 + 1e-9):
            raise LedgerError(f"{k} ausserhalb 0..1")


# ------------------------------------------------------------------ Erzaehlung (Fakten, zurueckhaltend)
STAGE_FACT = {
    1: "Er liegt da, als würde er schlafen.",
    2: "Er ist steif und kalt.",
    3: "Ein süßlicher Geruch hängt in der Luft, vereinzelt summen Fliegen.",
    4: "Der Geruch ist deutlich, und es sind viele Fliegen im Raum.",
    5: "Der Geruch ist kaum noch auszuhalten.",
    6: "Der Geruch ist überall, du bekommst kaum Luft.",
    7: "Der Geruch lässt langsam nach, bleibt aber bedrückend.",
    8: "Es ist still, der Geruch ist fast verflogen.",
    9: "Nur wenig erinnert noch an einen Menschen.",
    10: "Es ist nur noch Knochen und Stoff geblieben.",
}


def smell_word(level):
    if level < 0.1:
        return ""
    if level < 0.3:
        return "ein leichter, süßlicher Geruch"
    if level < 0.6:
        return "ein unangenehmer Geruch"
    return "ein kaum auszuhaltender Geruch"


def _stage_fact(sim, stage_no, group):
    """Erzaehlsatz zu einer Stufe; Stufe 1-2 mit passendem Pronomen (Einzahl nach Geschlecht des
    Familienmitglieds, Mehrzahl bei mehreren Leichen im Raum, sonst neutral). Draussen ohne "Raum"."""
    if stage_no > 2:
        txt = STAGE_FACT[stage_no]
        if DEAD.outdoors(sim, sim.pos):
            txt = txt.replace("viele Fliegen im Raum", "viele Fliegen in der Luft")
        return txt
    if len(group) > 1:
        return {1: "Sie liegen da, als würden sie schlafen.", 2: "Sie sind steif und kalt."}[stage_no]
    m = sim.corpse_member(group[0]) if group else None
    sex = m.sex if m else ""
    if sex == "weiblich":
        return {1: "Sie liegt da, als würde sie schlafen.", 2: "Sie ist steif und kalt."}[stage_no]
    if sex == "maennlich":
        return STAGE_FACT[stage_no]
    return {1: "Es sieht aus, als würde dort jemand schlafen.",
            2: "Der Körper ist steif und kalt."}[stage_no]


def mark_told(sim, oid):
    """Stufe 1-2 gilt als erzaehlt, wenn die Entdeckungs-Erzaehlung sie schon vorweggenommen hat."""
    b = ensure_state(sim)[oid]
    if b["stage"] <= 2:
        b["told"] = b["stage"]


def state_facts(sim):
    """Neue Fakten fuer den Erzaehler: Stufe einer entdeckten Leiche im aktuellen Raum (nur wenn
    sich die Stufe seit dem letzten Mal geaendert hat; ein Satz je Stufe und Raum, nicht je Leiche)
    und Geruch aus Nachbarraeumen."""
    facts = []
    seen = sim.discovered.get("corpses", [])
    here = False
    changed = {}                                   # Stufe -> [oid]
    for oid, b in live_bodies(sim):
        if sim.objects[oid]["node"] == sim.pos and oid in seen:
            here = True
            if b.get("told") != b["stage"]:
                b["told"] = b["stage"]
                changed.setdefault(b["stage"], []).append(oid)
    for st_no in sorted(changed):
        facts.append(_stage_fact(sim, st_no, changed[st_no]))
    if not here:
        w = smell_word(room_smell(sim, sim.pos))
        band = 0 if not w else 1 + int(room_smell(sim, sim.pos) >= 0.3) + int(
            room_smell(sim, sim.pos) >= 0.6)
        if band and sim.__dict__.get("smell_told") != band:
            facts.append(f"{'In der Luft' if DEAD.outdoors(sim, sim.pos) else 'Im Raum'} liegt {w}.")
        sim.__dict__["smell_told"] = band
    if sim.__dict__.get("nausea", 0.0) > 0.5 and not sim.__dict__.get("nausea_told"):
        facts.append("Dir ist übel.")
        sim.__dict__["nausea_told"] = True
    elif sim.__dict__.get("nausea", 0.0) < 0.2:
        sim.__dict__["nausea_told"] = False
    return facts


def knowledge_line(sim):
    """Eine Zeile fuer die Chronik (Wissen der Figur): Stufe der entdeckten Leichen."""
    seen = sim.discovered.get("corpses", [])
    live = [(oid, b) for oid, b in live_bodies(sim) if oid in seen]
    if not live:
        return ""
    parts = [f"Stufe {b['stage']} ({stage_name(b['stage'])})" for _oid, b in live]
    return "Leichen im Haus: " + ", ".join(parts) + "."
