"""Wasserquellen im Sim-Kern (#85): Qualitaet, Verfuegbarkeit, Entnahme, Aufbereitung, Krankheit.

Die Quellen kommen aus dem Welt-Export (``water_sources[]``, OSM) und stehen als Knoten im
Weltgraph (``World.water_sources``: id -> dict(type, props, node, ...), ``World.water_infra``:
Zaehler Wasserturm/Pumpwerk). Nur dieser Code aendert den Zustand; Texte (``smell``) sind reine
Sim-Fakten, der Erzaehler erfindet keine Qualitaet.

Qualitaet = mikrobielle Last 0..1 (``risk``), zeitabhaengig und aus Tags/Leichen abgeleitet,
nie gespeichert. Gezapftes Wasser wird in Stufen als Gegenstand gefuehrt (``water_good`` ...
``water_purified``); jede Stufe hat ein Krankheitsrisiko je Flasche (``ITEM_RISK``), gewuerfelt
mit dem geseedeten Strom des Krankheitsmodells (#69, ``bodies.infect``). Bilanz: Entnahme =
Quelle ("water_src:<typ>"), Aufbereitung = Umwandlung ("treated")."""
from __future__ import annotations

from collections import Counter

from . import bodies as BODIES
from . import items as IT

# ------------------------------------------------------------------ Konstanten
TOWER_BUFFER_DAYS = 1.5          # Hochbehaelter haelt den Netzdruck noch so lange nach dem Ausfall
HYDRANT_MIN_PRESSURE = 0.25      # Hydrant braucht mehr Druck als ein Hahn
GOOD_BELOW, MURKY_BELOW = 0.12, 0.6
FOUNTAIN_BASE, FOUNTAIN_RISE_PER_DAY = 0.30, 0.15   # Umlaufwasser kippt, wenn die Pumpe steht
PUMP_NEEDS_POWER = ("powered",)

# mikrobielle Last je Quelle (Grundwert); Leichen in der Naehe setzen auf 1.0
BASE_RISK = {"spring": 0.05, "well": 0.08, "drinking_water": 0.02, "hydrant": 0.10,
             "fountain": FOUNTAIN_BASE, "stream": 0.35, "river": 0.30, "pond": 0.45, "lake": 0.30}
SEALED = ("drinking_water", "hydrant")      # Leitungswasser: Leichen verunreinigen es nicht
MINUTES_PER_BOTTLE = {"well": 1.5, "spring": 0.8, "drinking_water": 0.6, "fountain": 0.8,
                      "hydrant": 1.5, "stream": 0.8, "river": 0.8, "pond": 0.8, "lake": 0.8}
NAMES = {"well": "Brunnen", "spring": "Quelle", "drinking_water": "Trinkwasserstelle",
         "fountain": "Zierbrunnen", "hydrant": "Hydrant", "stream": "Bach", "river": "Fluss",
         "pond": "Teich", "lake": "See"}

# Gezapftes Wasser: Gegenstand -> Krankheitsrisiko je Flasche (Rest: Aufbereitung senkt es)
ITEM_RISK = {"water_good": 0.02, "water_murky": 0.40, "water_foul": 0.90,
             "water_filtered": 0.12, "water_boiled": 0.0, "water_purified": 0.01}
WATER_ITEMS = tuple(ITEM_RISK)
TREAT_MINUTES = {"boil": 12.0, "filter": 6.0, "purify": 3.0}   # je Ansatz
FILTER_OUT = "water_filtered"
FILTER_ITEM, TABLET_ITEM = "water_filter", "purification_tablets"
HYDRANT_TOOLS = ("hydrant_key", "standpipe")
HYDRANT_FORCE = 2.5          # ersatzweise Brecheisen/Axt (Faehigkeit pry/open mit Werkzeug)


# ------------------------------------------------------------------ Zugriff
def sources(sim):
    return getattr(sim.world, "water_sources", None) or {}


def get(sim, sid):
    return sources(sim).get(sid)


def here(sim):
    """Quellen-IDs am aktuellen Knoten (nur zapfbare), sortiert."""
    return sorted(sid for sid, s in sources(sim).items()
                  if s["node"] == sim.pos and s["type"] in BASE_RISK)


def name(s):
    return NAMES.get(s["type"], "Wasserstelle")


def infra(sim):
    return getattr(sim.world, "water_infra", None) or {}


# ------------------------------------------------------------------ Netzdruck / Verfuegbarkeit
def network_pressure(sim, t=None):
    """Gemeinsamer Netzdruck des Orts. Ohne Anlage: die feste Verfalls-Timeline. Mit Wasserturm
    haelt der Hochbehaelter den Druck ``TOWER_BUFFER_DAYS`` laenger; nur mit Pumpwerk haengt der
    Druck zusaetzlich am Strom."""
    t = sim.t if t is None else t
    inf = infra(sim)
    if inf.get("water_tower"):
        from .sim import DAY
        return sim.water_pressure(t - TOWER_BUFFER_DAYS * DAY)
    p = sim.water_pressure(t)
    if inf.get("pumping_station"):
        return min(p, sim.power(t))
    return p


def _tap_min():
    from .sim import WATER_TAP_MIN
    return WATER_TAP_MIN


def available(sim, s):
    """(ok, Grund) - Verfuegbarkeit der Quelle jetzt."""
    ty = s["type"]
    pr = s.get("props", {})
    if ty not in BASE_RISK:
        return False, "daraus laesst sich kein Wasser holen"
    if ty == "well" and pr.get("pump") in PUMP_NEEDS_POWER and not sim.power_ok():
        return False, "die elektrische Pumpe steht – ohne Strom kommt kein Wasser"
    if ty == "drinking_water" and network_pressure(sim) <= _tap_min():
        return False, "aus der Trinkwasserstelle kommt nichts mehr – kein Netzdruck"
    if ty == "hydrant":
        if network_pressure(sim) <= HYDRANT_MIN_PRESSURE:
            return False, "im Hydranten ist kein Druck mehr – er ist trocken"
        if hydrant_tool(sim) is None:
            return False, "der Hydrant braucht ein Standrohr oder einen Hydrantenschluessel"
    return True, None


def hydrant_tool(sim):
    for it in HYDRANT_TOOLS:
        if sim.count(it) > 0:
            return it
    c = [(IT.info(s["item"]).get("force", 0), s["item"]) for s in sim.inv
         if IT.info(s["item"]).get("force", 0) >= HYDRANT_FORCE]
    return max(c)[1] if c else None


# ------------------------------------------------------------------ Qualitaet
def corpse_near(sim, s):
    """Leiche (Stufe >= 3) im/neben dem Quellknoten - Haken aus #69 (``bodies.water_contaminated``)."""
    if s["type"] in SEALED or (s["type"] == "well" and s.get("props", {}).get("pump") != "none"):
        return False
    return BODIES.water_contaminated(sim, s["node"])


def risk(sim, s):
    """Mikrobielle Last 0..1 der Quelle jetzt (hoeher = schlechter)."""
    r = BASE_RISK.get(s["type"], 0.5)
    if s["type"] == "fountain":
        off = sim.power_off_day
        if sim.day() > off:             # Umwaelzpumpe steht: Becken kippt
            r = min(0.95, r + FOUNTAIN_RISE_PER_DAY * (sim.day() - off))
    if s.get("props", {}).get("drinkable") is False:
        r += 0.3
    if corpse_near(sim, s):
        r = 1.0
    return min(1.0, r)


def item_for_risk(r):
    return "water_good" if r < GOOD_BELOW else ("water_murky" if r < MURKY_BELOW else "water_foul")


def smell(sim, s):
    """Sim-Fakt fuer die Erzaehlung (Geruch/Aussehen), nie mehr als der Zustand hergibt."""
    r = risk(sim, s)
    if corpse_near(sim, s):
        return "Ein süßlicher Verwesungsgeruch liegt über dem Wasser."
    if s["type"] == "fountain" and r >= GOOD_BELOW:
        return "Das Wasser im Becken steht, ist grünlich und riecht abgestanden."
    if r < GOOD_BELOW:
        return "Das Wasser ist klar und riecht frisch."
    if r < MURKY_BELOW:
        return "Das Wasser ist trüb und riecht modrig."
    return "Das Wasser ist trüb und stinkt faulig."


def quality_word(sim, s):
    r = risk(sim, s)
    return "sauber" if r < GOOD_BELOW else ("trüb" if r < MURKY_BELOW else "faulig")


# ------------------------------------------------------------------ Entnahme
def draw(sim, sid, qty):
    """Flaschen an einer Quelle fuellen (Grundbaustein-aehnlich: Gefaess noetig, Zeit, Bilanz)."""
    args = (sid, qty)
    s = get(sim, sid)
    if not sim.alive:
        return sim._fail("draw_water", args, "tot")
    if s is None or s["node"] != sim.pos:
        return sim._fail("draw_water", args, "hier ist diese Wasserstelle nicht")
    ok, why = available(sim, s)
    if not ok:
        return sim._fail("draw_water", args, why)
    use, need = [], qty
    for it, n in sim.vessels():
        k = min(n, need)
        if k > 0:
            use.append((it, k))
            need -= k
    if need > 0:
        return sim._fail("draw_water", args, "dafuer fehlen leere Flaschen")
    r = risk(sim, s)
    item = item_for_risk(r)
    inf = IT.info(item)
    freed = sum(IT.info(it)["mass"] * k for it, k in use)
    if sim.load() - freed + inf["mass"] * qty > sim.capacity() + 1e-9:
        return sim._fail("draw_water", args, "zu schwer")
    minutes = MINUTES_PER_BOTTLE[s["type"]] * qty
    sim._advance(minutes, "work")
    if not sim.alive:
        return sim._ok("draw_water", args, minutes, died=True)
    for it, k in use:
        sim._take_from(sim.inv, it, k)
        sim.ledger["sink"][("converted", it)] += k
    sim._add_inv(sim._stack(item, qty))
    sim.ledger["source"][(f"water_src:{s['type']}", item)] += qty
    sim.stats["water_drawn"] += qty
    sim.stats[f"water_drawn:{item}"] += qty
    return sim._ok("draw_water", args, minutes, item=item, source=name(s), smell=smell(sim, s),
                   qty=qty)


# ------------------------------------------------------------------ Aufbereitung
def _water_stacks(sim, only=None):
    """Wasser im Gepaeck als (Gegenstand, Anzahl), schlechtestes zuerst."""
    c = Counter()
    for s in sim.inv:
        if s["item"] in ITEM_RISK:
            c[s["item"]] += s["qty"]
    order = sorted(c, key=lambda i: -ITEM_RISK[i])
    return [(i, c[i]) for i in order if only is None or i in only]


def heat_source(sim):
    return sim._can_cook()


def treat_check(sim, method):
    """Grund, warum ``method`` jetzt nicht geht, sonst None (ohne Zustandsaenderung)."""
    if method == "boil":
        if heat_source(sim) is None:
            return "zum Abkochen fehlt eine Wärmequelle (Herd mit Strom oder Campingkocher mit Gas)"
    elif method == "filter":
        if sim.count(FILTER_ITEM) < 1:
            return "zum Filtern fehlt ein Wasserfilter"
    elif method == "purify":
        if sim.count(TABLET_ITEM) < 1:
            return "zum Entkeimen fehlen Entkeimungstabletten"
    else:
        return "unbekanntes Verfahren"
    return None


def treat(sim, method, qty):
    """Wasserflaschen aufbereiten (schlechteste zuerst): kochen -> ``water_boiled``, filtern ->
    ``water_filtered`` (nur trueb/faulig), entkeimen -> ``water_purified`` (verbraucht je Flasche
    eine Tablette). Kocher mit Gas verbraucht eine Kartusche je Ansatz."""
    args = (method, qty)
    if not sim.alive:
        return sim._fail("treat_water", args, "tot")
    why = treat_check(sim, method)
    if why:
        return sim._fail("treat_water", args, why)
    target = {"boil": "water_boiled", "filter": FILTER_OUT, "purify": "water_purified"}[method]
    skip = {"boil": ("water_boiled", "water_purified"),
            "filter": ("water_good", "water_boiled", "water_purified", "water_filtered"),
            "purify": ("water_boiled", "water_purified")}[method]
    pick, need = [], qty
    for it, n in _water_stacks(sim):
        if it in skip:
            continue
        k = min(n, need)
        if k > 0:
            pick.append((it, k))
            need -= k
    if not pick:
        return sim._fail("treat_water", args, "es gibt kein Wasser, das sich so aufbereiten liesse")
    total = sum(k for _, k in pick)
    if method == "purify" and sim.count(TABLET_ITEM) < total:
        return sim._fail("treat_water", args, "dafuer reichen die Entkeimungstabletten nicht")
    minutes = TREAT_MINUTES[method] + 0.5 * total
    gas = heat_source(sim) if method == "boil" else None
    sim._advance(minutes, "work")
    if not sim.alive:
        return sim._ok("treat_water", args, minutes, died=True)
    for it, k in pick:
        sim._take_from(sim.inv, it, k)
        sim.ledger["sink"][("treated", it)] += k
        sim._add_inv(sim._stack(target, k))
        sim.ledger["source"][("treated", target)] += k
    if method == "purify":
        sim._take_from(sim.inv, TABLET_ITEM, total)
        sim.ledger["sink"][("consumed", TABLET_ITEM)] += total
    if gas == "camping":
        sim._take_from(sim.inv, "gas_cartridge", 1)
        sim.ledger["sink"][("consumed", "gas_cartridge")] += 1
    sim.stats[f"water_treated:{method}"] += total
    return sim._ok("treat_water", args, minutes, method=method, qty=total, item=target)


# ------------------------------------------------------------------ Trinken -> Krankheit (#69)
def on_drink(sim, item, qty):
    """Krankheitsrisiko beim Trinken von Quellwasser (je Flasche gewuerfelt, geseedet)."""
    p = ITEM_RISK.get(item)
    if not p:
        return False
    hit = False
    for _ in range(int(qty)):
        if BODIES._rng(sim).random() < p and BODIES.infect(sim):
            sim.stats["water_infections"] += 1
            hit = True
    return hit
