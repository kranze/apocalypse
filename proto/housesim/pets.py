"""Haustiere (#70) - Teil des Sim-Kerns.

Das Virus befaellt nur Menschen: Tiere leben, sind aber in den Haeusern eingesperrt. Das ist
realistischer Zeitdruck in der ersten Woche und der emotionale Kern, ohne Gewalt.

Zustand je Tier in ``sim.pets[pid]`` (``pet:N``). Das LLM schlaegt hoechstens Aktionen vor
(``feed_pet`` ...); alles Folgende schreibt nur dieser Code ueber Sim-Kernfunktionen.

Eigene Tiere (``profile.pets``) leben beim Aufwachen im Haus: der Hund wartet vor dem Schlafzimmer
und folgt, sobald man ihm begegnet; die Katze versteckt sich in einem Wohnraum und bleibt im Haus;
das Kleintier sitzt im Kaefig im Wohnzimmer (tragbar). Hunger/Durst laufen.

Nachbartiere (je Haus per Seed, grob DE: 20 % Hund, 25 % Katze, 5 % Kleintier) sind eingesperrt.
Ueberleben ohne Hilfe (deterministisch pro Seed und Tier):
  - Durst: ohne Wasserzugang 3-5 Tage (Kleintier im Kaefig 4-8). Mit Wasserquelle im Haus (Napf,
    Toilette) entfaellt der Durst, dann bestimmt das Futter: etwa 1-3 Wochen.
  - Hunger: normal verbraucht ein Tier ``BURN_PER_DAY`` Saettigung; unter ``FLOOR`` beginnt
    langsames Hungern (``starve_days``), bei 0 stirbt es.
Hunde bellen: draussen/in Nachbargrundstuecken hoerbar, mit der Zeit schwaecher, mit Tod oder
Rettung vorbei. Katzen sind leise, sichtbar am Fenster.

Wirkungen: Fuettern/Traenken buchen im Ledger als Senke ``("pet", item)`` (kein Erzeugen).
Stimmung: ein Tier bei sich hebt sie (Gegenpol zur Einsamkeit, ueber ``sim.mood`` wie bei
``bodies.py``); Retten und Streicheln geben einen Schub; stirbt ein Tier, von dem man wusste,
sinkt sie.
"""
from __future__ import annotations

import math
import random

from . import items as IT

DAY = 1440.0
SPECIES = ("hund", "katze", "kleintier")
HOUSES = ("n1", "n2")
SPECIES_DE = {"hund": "Hund", "katze": "Katze", "kleintier": "Kleintier"}

# Nachbarhaeuser: Wahrscheinlichkeit je Haus
P_NEIGHBOUR = {"hund": 0.20, "katze": 0.25, "kleintier": 0.05}
WATER_SOURCE_P = {"hund": 0.75, "katze": 0.85, "kleintier": 0.0}   # Napf/Toilette im Haus

# Ueberlebenszeiten (Tage)
THIRST_DAYS = {"hund": (3.0, 5.0), "katze": (3.0, 5.0), "kleintier": (4.0, 8.0)}
STARVE_DAYS = {"hund": (5.0, 19.0), "katze": (5.0, 19.0), "kleintier": (1.0, 3.0)}
BURN_PER_DAY = {"hund": 0.35, "katze": 0.25, "kleintier": 0.10}    # normaler Verbrauch (Saettigung)
FLOOR = 0.3                                                         # darunter: Hungern
PORTION_SAT = {"hund": 0.35, "katze": 0.25, "kleintier": 0.30}     # je Portion Tierfutter
FOOD_ITEMS = {"hund": ("pet_food", "canned_food"), "katze": ("pet_food", "canned_food"),
              "kleintier": ("pet_food",)}
PET_FOOD_START = {"hund": 6, "katze": 5, "kleintier": 3}           # Portionen im Haus (eigene Tiere)

# Zeiten (Minuten)
FEED_MIN, WATER_MIN, FREE_MIN, TAKE_MIN, STROKE_MIN = 4.0, 3.0, 4.0, 5.0, 6.0
CAGE_KG = 1.5                      # Kleintier im Kaefig: freie Traglast noetig
STROKE_COOLDOWN = 120.0

# Stimmung
COMPANY_MOOD_PER_H = 0.025         # je gesundem Tier bei dir (Gleichgewicht ~ +0,29 bei einem)
COMPANY_CAP = 2.0
RESCUE_MOOD = 0.12
STROKE_MOOD = 0.06
LOSS_KNOWN_MOOD = -0.20            # Tier gestorben, von dem man wusste
LOSS_OWN_MOOD = -0.30              # eigenes Tier gestorben
FIND_DEAD_MOOD = -0.10             # tot aufgefunden (vorher unbekannt)

# Bellen
BARK_ZONES = ("home", "n1", "n2", "")
BARK_BANDS = ((0.6, 3), (0.25, 2), (1e-6, 1))     # (ab Lautstaerke, Band)


# ------------------------------------------------------------------ Erzeugung
def _state_defaults(sim):
    return sim.__dict__.setdefault("pet_events", [])


def _hide_rooms(sim):
    w = sim.world
    return sorted(i for i in w.home_rooms if w.nodes[i].rtype in ("wohnzimmer", "kueche"))


def _own_node(sim, species, r):
    w = sim.world
    bed = sim.pos
    if species == "hund":
        near = [n for n in sorted(w.adj[bed]) if n in w.home_rooms
                and not w.edges[(bed, n)]["outside"]]
        flur = [n for n in near if w.nodes[n].rtype == "flur"]
        return (flur or near or [bed])[0]
    if species == "katze":
        rooms = [n for n in _hide_rooms(sim) if n != bed] or sorted(w.home_rooms)
        return rooms[r.randrange(len(rooms))]
    wohn = [n for n in sorted(w.home_rooms) if w.nodes[n].rtype == "wohnzimmer"]
    return (wohn or [bed])[0]


def _make(sim, pid, species, name, house, node, own):
    r = random.Random(f"{sim.seed}|{pid}|pet")
    p = {"id": pid, "species": species, "name": name, "own": own, "house": house, "node": node,
         "status": "daheim" if own else "eingesperrt",
         "thirst_days": round(r.uniform(*THIRST_DAYS[species]), 2),
         "starve_days": round(r.uniform(*STARVE_DAYS[species]), 2),
         "water_access": (not own) and r.random() < WATER_SOURCE_P[species],
         "food": round(r.uniform(0.85, 1.0), 3) if not own else 0.9,
         "thirst": round(r.uniform(0.85, 1.0), 3) if not own else 0.85,
         "died_at": None, "known": own, "met": False, "rescued": False, "stroked_t": -1e9,
         "bark_band": 0, "need_band": 0, "window_told": False, "found_dead": False,
         "mourned": False}
    if p["water_access"]:
        p["thirst"] = 1.0
    return p


def create(sim):
    """Tiere anlegen: eigene aus dem Profil, Nachbartiere je Haus per Seed. Eigene Tiere bekommen
    einen Futtervorrat im Haus (Ledger-Quelle 'profile', wie die Berufs-Gegenstaende)."""
    pets = {}
    k = 0
    if sim.profile is not None:
        r = random.Random(f"{sim.seed}|pets|own")
        for pt in sim.profile.pets:
            k += 1
            pid = f"pet:{k}"
            pets[pid] = _make(sim, pid, pt.species, pt.name, "home",
                              _own_node(sim, pt.species, r), True)
    from .profile import PET_NAMES
    for house in HOUSES:
        r = random.Random(f"{sim.seed}|pets|{house}")
        for sp in SPECIES:
            if r.random() < P_NEIGHBOUR[sp]:
                k += 1
                pid = f"pet:{k}"
                name = PET_NAMES[sp][r.randrange(len(PET_NAMES[sp]))] if sp in PET_NAMES \
                    else SPECIES_DE[sp]
                pets[pid] = _make(sim, pid, sp, name, house, house, False)
    return pets


def stock_food(sim):
    """Tierfutter als Gegenstand in Kueche/Keller des eigenen Hauses (Eigene Tiere) und in
    Nachbarhaeusern mit Tieren: legt nur Vormerkungen an, die beim ersten Durchsuchen ueber den
    regulaeren Generierungspfad zu Gegenstaenden werden (Ledger-Quelle 'profile')."""
    w = sim.world
    own = sum(PET_FOOD_START[p["species"]] for p in sim.pets.values() if p["own"])
    if own:
        cid = next((c.id for ot in ("kitchen_cabinet", "kitchen_counter", "cellar_shelf")
                    for c in sorted(w.containers.values(), key=lambda c: c.id)
                    if c.otype == ot and (c.node in w.home_rooms or c.node in ("cellar", "garage"))),
                   None)
        if cid:
            sim.profile_pending.setdefault(cid, []).append(("pet_food", own))
    for house in HOUSES:
        n = sum(PET_FOOD_START[p["species"]] for p in sim.pets.values()
                if p["house"] == house and not p["own"])
        if not n:
            continue
        cands = sorted((c for c in w.containers.values() if c.node == house), key=lambda c: c.id)
        cid = next((c.id for c in cands if "kitchen" in c.otype), cands[0].id if cands else None)
        if cid:
            sim.profile_pending.setdefault(cid, []).append(("pet_food", n))


# ------------------------------------------------------------------ Zugriff
def alive(p):
    return p["status"] != "tot"


def node_of(sim, p):
    return sim.pos if p["status"] == "folgt" else p["node"]


def here(sim):
    """IDs lebender Tiere am aktuellen Knoten, sortiert (nur wenn die Figur sie bemerken kann:
    eine versteckte Katze ist da, sobald man im Raum ist)."""
    return sorted(pid for pid, p in sim.pets.items()
                  if alive(p) and node_of(sim, p) == sim.pos)


def state_word(sim, pid):
    p = sim.pets.get(pid)
    if p is None:
        return "unbekannt"
    return {"eingesperrt": "eingesperrt", "daheim": "daheim", "folgt": "folgt dir",
            "frei": "frei", "tot": "tot"}[p["status"]]


def company(sim):
    """Tiere, die gerade 'bei dir' sind: folgend, im selben Raum, oder (eigene) im Haus, solange
    die Figur im Haus ist. Muessen schon begegnet sein."""
    home = sim.pos in sim.world.home_rooms
    out = []
    for _pid, p in sorted(sim.pets.items()):
        if not alive(p) or not p["met"]:
            continue
        if p["status"] == "folgt" or p["node"] == sim.pos or \
                (p["house"] == "home" and home and p["node"] in sim.world.home_rooms):
            out.append(p)
    return out


def wellbeing(p):
    """0..1: wie gut es dem Tier geht (schlechtester Beduerfniswert)."""
    return max(0.0, min(1.0, min(p["food"], p["thirst"]) / 0.5))


def bark_level(p):
    """Lautstaerke 0..1: bellt nur ein eingesperrter, lebender Hund; schwaecher mit dem Zustand."""
    if p["species"] != "hund" or p["status"] != "eingesperrt" or not alive(p):
        return 0.0
    return max(0.0, min(1.0, min(p["food"], p["thirst"]) / 0.6))


def _band(level):
    for lo, b in BARK_BANDS:
        if level >= lo:
            return b
    return 0


def _zone(sim):
    n = sim.world.nodes[sim.pos]
    return n.zone if n.kind != "room" else None


def can_hear(sim, p):
    """Hoerbar auf der Strasse und in Nachbargrundstuecken (Zone home/n1/n2), im Haus nur bei
    offenem Fenster; nicht, wenn man im selben Raum ist (dann sieht man das Tier)."""
    if node_of(sim, p) == sim.pos:
        return False
    z = _zone(sim)
    if z is None:
        from . import windows as WIN
        return sim.obj_state.get(f"window:{sim.pos}", {}).get("zustand") == "offen"             or WIN.any_open(sim, sim.pos)
    return z in BARK_ZONES


def house_name(sim, house):
    """Ort im DATIV (alle Verwendungen stehen nach aus/von/in): "dem Haus", Nachbarhaeuser ohne Artikel."""
    return {"n1": "Nachbarhaus 1", "n2": "Nachbarhaus 2"}.get(house, "dem Haus")


# ------------------------------------------------------------------ Tick
def _die(sim, p):
    p["status"] = "tot"
    p["died_at"] = sim.t
    p["bark_band"] = 0
    if p["own"]:
        sim.mood = max(-1.0, sim.mood + LOSS_OWN_MOOD)
        p["mourned"] = p["found_dead"] = True
        _event(sim, f"{p['name']} hat es nicht geschafft.")
    elif p["known"]:
        sim.mood = max(-1.0, sim.mood + LOSS_KNOWN_MOOD)
        p["mourned"] = True
    sim.stats["pets_died"] += 1


def _event(sim, text):
    ev = _state_defaults(sim)
    ev.append(text)
    del ev[:-20]


def _step(p, f):
    """Beduerfnisse um den Tagesanteil ``f`` fortschreiben; True, wenn das Tier dabei verhungert
    oder verdurstet (Werte dann auf 0 geklemmt)."""
    if not p["water_access"]:
        p["thirst"] -= f / p["thirst_days"]
    burn = BURN_PER_DAY[p["species"]] if p["food"] > FLOOR else FLOOR / p["starve_days"]
    p["food"] -= burn * f
    p["food"] = min(1.0, p["food"])
    p["thirst"] = min(1.0, p["thirst"])
    if p["food"] <= 0.0 or p["thirst"] <= 0.0:
        p["food"], p["thirst"] = max(0.0, p["food"]), max(0.0, p["thirst"])
        return True
    return False


def age(sim, p, t0, step=180.0):
    """Tier der Hex-Welt (#94): seit ``t0`` (Tod der Halter, Spielminuten, negativ) eingesperrt;
    Hunger/Durst bis jetzt nachrechnen. Verhungert/verdurstet es dabei, ist es tot (mit
    Sterbezeit), sonst lebt es hungrig und verwildert. Keine Stimmungsfolgen (unbekannt)."""
    t = float(t0)
    while t < sim.t - 1e-9:
        dt = min(step, sim.t - t)
        if _step(p, dt / DAY):
            p["status"] = "tot"
            p["died_at"] = t + dt
            return
        t += dt


def tick(sim, dt):
    """Beduerfnisse fortschreiben, Sterben, Stimmung (Phase 3, Biologie). Aufruf aus Sim._tick."""
    f = dt / DAY
    for _pid, p in sorted(sim.pets.items()):
        if not alive(p):
            continue
        if _step(p, f):
            _die(sim, p)
    sync(sim)
    if not sim.alive:
        return
    comp = company(sim)
    if comp:
        w = min(COMPANY_CAP, sum(wellbeing(p) for p in comp))
        sim.mood = max(-1.0, min(1.0, sim.mood + COMPANY_MOOD_PER_H * w * dt / 60.0))


def sync(sim):
    """Begegnungen und Funde (idempotent, nur Zustand/Stimmung/Ereignisse): eigenes Tier im selben
    Raum -> begegnet (Hund folgt ab jetzt); totes Tier im Raum -> aufgefunden."""
    for _pid, p in sorted(sim.pets.items()):
        at = node_of(sim, p) == sim.pos
        if alive(p):
            if at and not p["met"]:
                p["met"] = True
                p["known"] = True
                if p["own"]:
                    if p["species"] == "hund":
                        p["status"] = "folgt"
                    _event(sim, _meet_text(p))
        elif at and not p["found_dead"]:
            p["found_dead"] = True
            if not p["mourned"]:
                sim.mood = max(-1.0, sim.mood + FIND_DEAD_MOOD)
                p["mourned"] = True
            _event(sim, "Du kommst zu spät. Das Tier hat es nicht geschafft.")


def _meet_text(p):
    n = p["name"]
    if p["species"] == "hund":
        return (f"{n} kommt dir entgegen, winselt leise und weicht dir nicht mehr von der Seite."
                + (" Der Napf ist leer." if min(p["food"], p["thirst"]) < 0.9 else ""))
    if p["species"] == "katze":
        return f"{n} lugt unter einem Möbelstück hervor und beobachtet dich."
    return f"{n} raschelt in seinem Käfig."


# ------------------------------------------------------------------ Aktionen (Kern)
def _need(sim, pid, prim, args):
    p = sim.pets.get(pid)
    if p is None or not alive(p):
        return None, sim._fail(prim, args, f"{pid} gibt es nicht (mehr)")
    if pid not in here(sim):
        return None, sim._fail(prim, args, f"{p['name']} ist nicht hier")
    return p, None


def _item_for(sim, p):
    for it in FOOD_ITEMS[p["species"]]:
        if sim.count(it) >= 1:
            return it
    return None


def feed(sim, pid, portions=1):
    args = (pid, portions)
    if not sim.alive:
        return sim._fail("feed_pet", args, "tot")
    p, bad = _need(sim, pid, "feed_pet", args)
    if bad:
        return bad
    if p["food"] >= 0.97:
        return sim._fail("feed_pet", args, f"{p['name']} ist satt")
    item = _item_for(sim, p)
    if item is None:
        return sim._fail("feed_pet", args, "dafür brauchst du Tierfutter"
                         + (" (oder Konserven)" if p["species"] != "kleintier" else ""))
    n = max(1, min(int(portions), sim.count(item),
                   math.ceil((1.0 - p["food"]) / PORTION_SAT[p["species"]] - 1e-9)))
    sim._advance(FEED_MIN, "work")
    if not sim.alive:
        return sim._ok("feed_pet", args, FEED_MIN, died=True)
    sim._take_from(sim.inv, item, n, eat_order=True)
    sim.ledger["sink"][("pet", item)] += n
    p["food"] = min(1.0, p["food"] + n * PORTION_SAT[p["species"]])
    p["need_band"] = 0
    if p["food"] >= 0.5:
        p["feral"] = False                  # satt und zutraulich (#94)
    sim.stats["pets_fed"] += n
    return sim._ok("feed_pet", args, FEED_MIN, pet=pid, portions=n, item=item, name=p["name"])


def _water_item(sim):
    for s in sorted(sim.inv, key=lambda s: (-s["q"], s["item"])):
        inf = IT.info(s["item"])
        if inf.get("water", 0) > 0 and not inf.get("kcal") and inf.get("by"):
            return s["item"]
    return None


def water(sim, pid):
    args = (pid,)
    if not sim.alive:
        return sim._fail("water_pet", args, "tot")
    p, bad = _need(sim, pid, "water_pet", args)
    if bad:
        return bad
    if p["thirst"] >= 0.97:
        return sim._fail("water_pet", args, f"{p['name']} trinkt nicht mehr")
    tap = sim.world.nodes[sim.pos].tap and sim.tap_ok()
    item = None if tap else _water_item(sim)
    if not tap and item is None:
        return sim._fail("water_pet", args, "dafür brauchst du Wasser (Hahn oder Flasche)")
    sim._advance(WATER_MIN, "work")
    if not sim.alive:
        return sim._ok("water_pet", args, WATER_MIN, died=True)
    if tap:
        sim.ledger["source"][("tap", "tap_water")] += 1
        sim.ledger["sink"][("pet", "tap_water")] += 1
    else:
        sim._take_from(sim.inv, item, 1, eat_order=True)
        sim.ledger["sink"][("pet", item)] += 1
        by = IT.info(item)["by"]
        sim._add_inv(sim._stack(by, 1))
        sim.ledger["source"][("byproduct", by)] += 1
    p["thirst"] = 1.0
    p["need_band"] = 0
    sim.stats["pets_watered"] += 1
    return sim._ok("water_pet", args, WATER_MIN, pet=pid, name=p["name"],
                   source="tap" if tap else item)


def _rescued(sim, p):
    p["rescued"] = p["known"] = p["met"] = True
    p["bark_band"] = 0
    sim.mood = max(-1.0, min(1.0, sim.mood + RESCUE_MOOD))
    sim.stats["pets_rescued"] += 1


def free(sim, pid):
    """Eingesperrtes Tier befreien: Hund folgt, Katze bleibt frei im eigenen Haus. Kleintiere im
    Kaefig lassen sich nur mitnehmen (take_pet)."""
    args = (pid,)
    if not sim.alive:
        return sim._fail("free_pet", args, "tot")
    p, bad = _need(sim, pid, "free_pet", args)
    if bad:
        return bad
    if p["species"] == "kleintier":
        return sim._fail("free_pet", args, "das Tier sitzt im Käfig - nimm den Käfig mit")
    if p["status"] != "eingesperrt":
        return sim._fail("free_pet", args, f"{p['name']} ist nicht eingesperrt")
    sim._advance(FREE_MIN, "work")
    if not sim.alive:
        return sim._ok("free_pet", args, FREE_MIN, died=True)
    p["status"] = "folgt" if p["species"] == "hund" else "frei"
    if p["species"] == "hund":
        p["water_access"] = False           # draussen/unterwegs: Wasser kommt von dir
    _rescued(sim, p)
    return sim._ok("free_pet", args, FREE_MIN, pet=pid, name=p["name"], species=p["species"])


def take(sim, pid):
    """Kleintier im Kaefig mitnehmen (braucht freie Traglast)."""
    args = (pid,)
    if not sim.alive:
        return sim._fail("take_pet", args, "tot")
    p, bad = _need(sim, pid, "take_pet", args)
    if bad:
        return bad
    if p["species"] != "kleintier":
        return sim._fail("take_pet", args, "tragen lässt sich nur ein Kleintier im Käfig")
    if p["status"] == "folgt":
        return sim._fail("take_pet", args, f"{p['name']} ist schon bei dir")
    if sim.capacity() - sim.load() < CAGE_KG - 1e-9:
        return sim._fail("take_pet", args, f"zu schwer: der Käfig wiegt etwa {CAGE_KG} kg")
    sim._advance(TAKE_MIN, "work")
    if not sim.alive:
        return sim._ok("take_pet", args, TAKE_MIN, died=True)
    p["status"] = "folgt"
    p["water_access"] = False
    if not p["own"]:
        _rescued(sim, p)
    else:
        p["met"] = True
    return sim._ok("take_pet", args, TAKE_MIN, pet=pid, name=p["name"])


def stroke(sim, pid):
    args = (pid,)
    if not sim.alive:
        return sim._fail("stroke_pet", args, "tot")
    p, bad = _need(sim, pid, "stroke_pet", args)
    if bad:
        return bad
    if p.get("feral"):
        return sim._fail("stroke_pet", args, f"{p['name']} faucht und weicht zurück: halb verhungert "
                                             "und misstrauisch (erst füttern)")
    if sim.t - p["stroked_t"] < STROKE_COOLDOWN:
        return sim._fail("stroke_pet", args, f"{p['name']} hatte gerade erst deine Zuwendung")
    sim._advance(STROKE_MIN, "rest")
    if not sim.alive:
        return sim._ok("stroke_pet", args, STROKE_MIN, died=True)
    p["stroked_t"] = sim.t
    p["met"] = True
    sim.mood = max(-1.0, min(1.0, sim.mood + STROKE_MOOD * (0.5 + 0.5 * wellbeing(p))))
    sim.stats["pets_stroked"] += 1
    return sim._ok("stroke_pet", args, STROKE_MIN, pet=pid, name=p["name"],
                   species=p["species"])


# ------------------------------------------------------------------ Bilanz
def audit(sim):
    from .sim import LedgerError
    for pid, p in sim.pets.items():
        if not (-1e-9 <= p["food"] <= 1 + 1e-9 and -1e-9 <= p["thirst"] <= 1 + 1e-9):
            raise LedgerError(f"Tierwert ausserhalb 0..1: {pid}")
        if p["status"] not in ("eingesperrt", "daheim", "folgt", "frei", "tot"):
            raise LedgerError(f"Tierstatus ungueltig: {pid}")
        if alive(p) and (p["food"] <= 0 or p["thirst"] <= 0):
            raise LedgerError(f"Tier {pid} lebt mit Beduerfniswert 0")


# ------------------------------------------------------------------ Erzaehlung (Fakten)
def _need_words(p):
    out = []
    if p["food"] < 0.5:
        out.append("Hunger")
    if p["thirst"] < 0.5:
        out.append("Durst")
    return out


def _need_level(p):
    m = min(p["food"], p["thirst"])
    return 2 if m < 0.25 else 1 if m < 0.5 else 0


def state_facts(sim):
    """Neue Fakten fuer den Erzaehler (nur bei Aenderung): Ereignisse (Begegnung, Fund),
    Bellen (Hinweis in den Umgebungs-Fakten), Katze am Fenster, Beduerfnisse naher Tiere."""
    sync(sim)
    ev = _state_defaults(sim)
    facts = list(ev)
    del ev[:]
    for pid, p in sorted(sim.pets.items()):
        if p["species"] == "hund" and p["status"] == "eingesperrt" and not p["own"]:
            hear = can_hear(sim, p) and alive(p)
            band = _band(bark_level(p)) if hear else p["bark_band"]
            if alive(p) and hear and band != p["bark_band"]:
                p["known"] = True
                where = house_name(sim, p["house"])
                facts.append({3: f"Aus {where} ist anhaltendes Hundegebell zu hören.",
                              2: f"Das Bellen aus {where} klingt heiser und schwächer.",
                              1: f"Aus {where} kommt nur noch ein müdes, vereinzeltes Bellen."}[band])
                p["bark_band"] = band
        if p["species"] == "katze" and p["status"] == "eingesperrt" and alive(p) \
                and not p["window_told"] and node_of(sim, p) != sim.pos:
            z = _zone(sim)
            if z == p["house"]:
                p["window_told"] = p["known"] = True
                facts.append(f"Im Fenster von {house_name(sim, p['house'])} sitzt eine Katze "
                             "und schaut heraus.")
        near = alive(p) and (p["status"] == "folgt" or (p["met"] and node_of(sim, p) == sim.pos))
        if near:
            lvl = _need_level(p)
            if lvl > p["need_band"]:
                p["need_band"] = lvl
                words = _need_words(p)
                if words:
                    facts.append(f"{p['name']} " + (
                        "winselt leise" if p["species"] == "hund" else "wirkt unruhig")
                        + f"; es hat {' und '.join(words)}.")
    # Verstummtes Bellen (Tod) nur erwaehnen, wenn man es kannte und gerade in Hoerweite ist
    for pid, p in sorted(sim.pets.items()):
        if p["species"] == "hund" and not p["own"] and not alive(p) and p["known"] \
                and p.get("silence_told") is None and can_hear(sim, p):
            p["silence_told"] = True
            facts.append(f"Aus {house_name(sim, p['house'])} ist es still geworden. "
                         "Das Bellen ist verstummt.")
    return facts


def knowledge_line(sim):
    """Eine Zeile fuer die Chronik (Wissen der Figur): bekannte Tiere und ihr Stand."""
    parts = []
    for _pid, p in sorted(sim.pets.items()):
        if not p["known"]:
            continue
        if p["own"] or p["rescued"] or p["met"]:
            st = {"eingesperrt": "eingesperrt", "daheim": "im Haus", "folgt": "folgt dir",
                  "frei": "frei im Haus", "tot": "tot"}[p["status"]]
            parts.append(f"{p['name']} ({SPECIES_DE[p['species']]}, {st})")
        else:
            what = {"hund": "Hund bellt", "katze": "Katze am Fenster",
                    "kleintier": "Kleintier"}[p["species"]]
            parts.append(f"{what} in {house_name(sim, p['house'])}"
                         + (" (verstummt)" if not alive(p) else ""))
    return ("Tiere: " + ", ".join(parts) + ".") if parts else ""


def excerpt(sim):
    """Kompakte Sicht fuer den Planer: nur Tiere, die die Figur kennt/hier sind."""
    out = []
    for pid, p in sorted(sim.pets.items()):
        if pid in here(sim) or (p["known"] and p["own"]):
            out.append({"id": pid, "species": p["species"], "name": p["name"],
                        "state": state_word(sim, pid), "here": pid in here(sim),
                        "hunger": p["food"] < 0.5, "thirst": p["thirst"] < 0.5})
    return out
