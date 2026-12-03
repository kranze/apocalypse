"""Objekt-Datenbank als Quelle der Gegenstaende des Sim-Kerns (#74).

Die DB (``tools/objdb/runs/full/objects.json``, ~9.700 Alltagsobjekte) ist KANON-DATEN, keine
Laufzeit-Erzeugung: Sie wird versioniert eingelesen, hier gegen die Grenzen von
``tools/objdb/validate.py`` und den Schema-Kanon (``build_schema.py``) geprueft und nur ueber
Sim-Kern-Funktionen genutzt (``Sim._generate`` zieht Behaelterinhalte, ``items.info`` liefert
Spielwerte). Fehlerhafte Eintraege werden beim Laden AUSGESCHLOSSEN und protokolliert
(``Catalog.excluded`` + logging), nie stillschweigend korrigiert. Das LLM sieht nie die ganze DB,
nur Kandidatenlisten (``candidates``).

Dieses Modul schreibt keinen Zustand; Ledger/Bilanz laufen im Sim-Kern (Quelle ``catalog``).

Schnell: ein kompakter Index liegt als Pickle in ``proto/housesim/.cache/`` (selbst-ignorierend),
gueltig solange Quelldatei (Groesse/mtime) und ``LOADER_VERSION`` gleich bleiben.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import pickle
import random
import re
from collections import Counter
from pathlib import Path

log = logging.getLogger("housesim.catalog")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEFAULT_PATH = ROOT / "tools" / "objdb" / "runs" / "full" / "objects.json"
TOOLS = ROOT / "tools" / "objdb"
CACHE_DIR = HERE / ".cache"
LOADER_VERSION = 4

# Eigene Ids, die die DB nicht belegen darf (virtuelle Sim-Gegenstaende)
RESERVED_IDS = ("tap_water",)
ID_RE = re.compile(r"^[a-z0-9_]{1,64}$")

# ------------------------------------------------------------------ Abbildung alt -> DB (#74)
# Die 71 handgepflegten Gegenstaende behalten ihre IDs UND ihre Spielwerte (items.ITEMS).
# Masse/Massstab/Materialien/Faehigkeiten (``verbs``) kommen aus dem zugeordneten DB-Eintrag.
# None = kein DB-Gegenstand passt (Schluessel, Geld, Zeitung ...): rein spielintern.
LEGACY_MAP = {
    "canned_food": "canned_green_beans", "pasta": "pasta", "rice": "rice", "flour": "wheat_flour",
    "cooking_oil": None, "coffee": "coffee", "milk": "milk", "butter": "butter",
    "cheese": "sliced_cheese", "eggs": "eggs", "yoghurt": "plain_yogurt",
    "sausage": "fresh_cooked_sausage", "bread": "rye_bread", "rolls": "bread_roll", "cake": None,
    "chocolate": None, "snacks": "crackers", "bottled_water": "mineral_water",
    "tap_water_bottle": "drinking_water", "empty_bottle": "water_bottle",
    "bandages": "gauze_roll_bandage", "painkillers": "ibuprofen_tablets", "antibiotics": None,
    "disinfectant": "skin_disinfectant", "hammer": "hammer", "screwdriver": "slotted_screwdriver",
    "wrench": "wrench", "shovel": "shovel", "axe": "axe", "crowbar": "crowbar",
    "bolt_cutter": "bolt_cutter", "backpack": "backpack", "camping_stove": "camping_stove",
    "gas_cartridge": "butane_gas", "rope": "rope", "fuel_canister": "gasoline_reserve_jerrycan",
    "flashlight": "flashlight", "batteries": "aa_alkaline_battery", "candle": "candle",
    "pliers": "combination_pliers", "work_gloves": "leather_work_gloves",
    "pet_food": "dog_dry_food", "face_mask": "surgical_face_mask", "first_aid_kit": "first_aid_kit",
    "lighter": "lighter", "blanket": "wool_blanket", "bed_sheet": "fitted_sheet",
    "shopping_cart": None, "house_key": "house_key", "cellar_key": None, "jacket": "jacket",
    "trousers": "trousers", "sweater": "sweater", "boots": "hiking_boots",
    "shoes": "everyday_shoes", "umbrella": "umbrella", "book": None, "dvd": None,
    "board_game": "board_game", "remote_control": None, "soap": "bar_soap",
    "toothpaste": "toothpaste", "coins": None, "banknotes": None, "cardboard": "cardboard_box",
    "newspaper": None, "paper": "printer_paper", "phone": "smartphone", "key_ring": "key_ring",
    "wallet": "wallet", "clothes": None,
    # Wasser aus Quellen (#85): reine Spielgegenstaende ohne DB-Entsprechung
    "water_good": None, "water_murky": None, "water_foul": None, "water_filtered": None,
    "water_boiled": None, "water_purified": None, "water_filter": None,
    "purification_tablets": None, "hydrant_key": None, "standpipe": None,
    "solar_inverter": None, "transfer_switch": None,
    # Fahrzeug-Innenraum (#109): ohne Katalog-Gegenstueck, Spielwerte aus items.py
    "charging_cable": None, "warning_triangle": None, "safety_vest": None, "sunglasses": None,
    "parking_disc": None, "phone_cable": None,
}
# DB-Eintraege, die ein Altgegenstand abdeckt, werden NICHT zusaetzlich gezogen (Grundstock)
LEGACY_COVERED = frozenset(v for v in LEGACY_MAP.values() if v)

# ------------------------------------------------------------------ abgeleitete Spielwerte
PORTABLE_MAX_KG = 30.0       # tragbar im Sinne der Faehigkeits-Aktionen
PRY_PER_FORCE = 3.0          # Schloss-Schwierigkeit (force) = 3 x pry  (Brecheisen pry 1,0 = 3,0)
PRY_PARENTS = ("hand_tool", "garden_tool", "power_tool", "tool_accessory", "kitchen_utensil",
               "camping_gear", "safety_equipment")
RIGID = ("steel", "aluminium", "wood", "stone", "ceramic")
DIG_MIN = 0.6
DIG_PARENTS = ("hand_tool", "garden_tool", "camping_gear")
COVER_MIN = 0.5
COVER_MIN_DIM_M = 0.5        # groesste Kante (zusammengelegt) mindestens so lang
COVER_MATERIALS = ("textile", "leather", "plastic")
COVER_PARENTS = ("household_textile", "clothing", "camping_gear", "protective_gear", "bed",
                 "safety_equipment", "garden_supply", "pet_supply")
VESSEL_PARENTS = ("storage_container", "water_supply", "camping_gear", "sports_gear", "tableware")
DIG_REF = 0.7                # Staerke der Referenz-Schaufel (DB 'shovel'); Grabezeit skaliert damit
DIG_MIN_KG = 0.7
VESSEL_MIN_L, VESSEL_MAX_L, VESSEL_MIN_STRENGTH = 0.9, 2.5, 0.6
CAP_PER_LITER = 0.3          # Rucksack: 30 l -> ~9-10 kg Zusatz-Traglast
CAP_MAX_KG = 30.0
HEAL_K = {"heal_wound": 0.25, "treat_illness": 0.3, "relieve_pain": 0.06, "disinfect": 0.1}
SHELF_LIFE_FOREVER_DAYS = 730.0
STATE_VARS = ("charge", "fuel_level", "fill_level")
COLD_PARENTS = ("food_fresh", "food_frozen", "baby_food")
COLD_SHELF_DAYS = 14.0

# Erwartungsmenge je Ort wird mit DENSITY skaliert (Spielbarkeit: ein Supermarkt hat laut DB
# ~48.000 Teile); Wohnorte bleiben 1,0 (Wasserkocher in ~80 % der Kuechen). Unter
# MIN_EXPECTED lohnt sich keine Ziehung (seltenste Dinge); QTY_CAP begrenzt einen Stapel.
DENSITY = {"supermarket": 0.02, "pharmacy": 0.03}
MIN_EXPECTED = 0.05
QTY_CAP = 200
FIT_PLACED_MAX_KG, FIT_PLACED_MAX_DIM_M = 15.0, 0.8


def _load_tool(name):
    """tools/objdb/<name>.py als Modul laden (ohne tools/ zu veraendern oder auf sys.path zu legen)."""
    spec = importlib.util.spec_from_file_location(f"_objdb_{name}", TOOLS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------ Validierung beim Laden
def check_entry(o, canon, validate):
    """Gibt eine Liste von Ausschlussgruenden zurueck (leer = gueltig). Regeln: validate.py-Fehler
    (Dichte, Energiedichte, Brenner ...) plus Kanon (Elterntyp/Verb/Ort/Material) und Sim-Regeln."""
    why = []
    try:
        oid = o["id"]
        if not isinstance(oid, str) or not ID_RE.match(oid):
            return ["ungueltige id"]
        if oid in RESERVED_IDS or oid.startswith("tap_water"):
            why.append("reservierte id (virtueller Leitungswasser-Gegenstand des Sim-Kerns)")
        if oid in LEGACY_MAP:
            pass                                   # gleiche id wie ein Altgegenstand ist erlaubt
        if o["parent"] not in canon.PARENTS:
            why.append(f"unbekannter Elterntyp {o['parent']!r}")
        for a in o["affordances"]:
            if a["verb"] not in canon.VERBS:
                why.append(f"unbekanntes Verb {a['verb']!r}")
        for f in o["found_in"]:
            if f["location"] not in canon.LOCATIONS:
                why.append(f"unbekannter Fundort {f['location']!r}")
        for m in o["materials"]:
            if m["material"] not in canon.MATERIALS:
                why.append(f"unbekanntes Material {m['material']!r}")
        err, _warn = validate.check(o)
        why.extend(err)
    except (KeyError, TypeError, ValueError) as e:
        why.append(f"unvollstaendiger Eintrag ({type(e).__name__}: {e})")
    return why


# ------------------------------------------------------------------ Ableitung der Spielwerte
def derive_game(o):
    """Spielwerte eines DB-Objekts (Schluessel wie ``items.ITEMS``; nur gesetzt, wenn sinnvoll)."""
    g = {"mass": float(o["mass_kg"])}
    verbs = {}
    for a in o["affordances"]:
        verbs[a["verb"]] = max(verbs.get(a["verb"], 0.0), float(a["strength"]))
    s = o["size_m"]
    dims = (s["w"], s["d"], s["h"])
    mass = o["mass_kg"]
    parent = o["parent"]
    mats = {}
    for m in o["materials"]:
        mats[m["material"]] = mats.get(m["material"], 0.0) + m["share"]
    portable = o["placement"] != "fixed" and mass <= PORTABLE_MAX_KG

    f = o.get("food")
    if f and (f["kcal"] > 0 or f["water_l"] > 0):
        if f["kcal"] > 0:
            g["kcal"] = float(f["kcal"])
        if f["water_l"] > 0:
            g["water"] = float(f["water_l"])
        sl = f["shelf_life_days"]
        if sl and sl < SHELF_LIFE_FOREVER_DAYS:
            g["hl"] = max(0.25, sl / 2.0)            # Qualitaet halbiert sich nach der halben Haltbarkeit
        if f["needs_cooking"]:
            g["cook"] = True
    elif parent in ("medicine", "medical_supply") and o["placement"] == "container" \
            and mass <= 2.0 and not o.get("electrical"):
        h = max((HEAL_K[v] * verbs.get(v, 0.0) for v in HEAL_K if verbs.get(v, 0.0) >= 0.3),
                default=0.0)
        if h > 0:
            g["heal"] = round(h, 3)

    pry = verbs.get("pry", 0.0)
    if pry > 0 and portable and 0.25 <= mass <= 25.0 and parent in PRY_PARENTS \
            and sum(mats.get(m, 0.0) for m in RIGID) >= 0.5:
        g["force"] = round(PRY_PER_FORCE * pry, 2)
    dig = verbs.get("dig", 0.0)
    if dig >= DIG_MIN and portable and DIG_MIN_KG <= mass <= 8.0 and parent in DIG_PARENTS:
        g["dig"] = dig
    cov = verbs.get("cover", 0.0)
    if cov >= COVER_MIN and portable and mass <= 6.0 and max(dims) >= COVER_MIN_DIM_M \
            and parent in COVER_PARENTS \
            and sum(mats.get(m, 0.0) for m in COVER_MATERIALS) >= 0.5:
        g["cover"] = cov
    c = o.get("container")
    if c:
        v = float(c["volume_l"])
        if verbs.get("contain_liquid", 0.0) >= VESSEL_MIN_STRENGTH and c["watertight"] \
                and VESSEL_MIN_L <= v <= VESSEL_MAX_L and mass <= 3.0 and not f \
                and parent in VESSEL_PARENTS \
                and o["placement"] == "container":
            g["contain_liquid"] = verbs["contain_liquid"]
            g["vessel_l"] = v
        if verbs.get("carry_items", 0.0) >= 0.6 and mass <= 5.0 and o["placement"] == "container" \
                and parent in ("camping_gear", "sports_gear", "storage_container") and v >= 10:
            g["cap"] = round(min(CAP_MAX_KG, CAP_PER_LITER * v), 1)
    if verbs.get("wear", 0.0) >= 0.5 and parent in ("clothing", "footwear", "protective_gear") \
            and mass <= 3.0:
        g["wearable"] = True
    e = o.get("electrical")
    if e and e["battery_wh"] > 0:
        g["battery_wh"] = float(e["battery_wh"])
    fu = o.get("fuel")
    if fu and fu["capacity"] > 0:
        g["fuel"] = dict(type=fu["fuel_type"], capacity=float(fu["capacity"]), unit=fu["unit"],
                         role=fu["role"], per_h=float(fu.get("consumption_per_h") or 0.0))
    st = [v for v in o["state"] if v in STATE_VARS]
    if (e and e["battery_wh"] > 0 and "charge" in st) or (fu and "fuel_level" in st) \
            or "fill_level" in st:
        g["state_vars"] = tuple(v for v in st
                                if (v == "charge" and e and e["battery_wh"] > 0)
                                or (v == "fuel_level" and fu) or v == "fill_level")
    return g, verbs


def _compact(o):
    g, verbs = derive_game(o)
    s = o["size_m"]
    return {
        "id": o["id"], "name": o["name_de"], "parent": o["parent"],
        "size": (s["w"], s["d"], s["h"]), "mass": float(o["mass_kg"]),
        "placement": o["placement"], "stackable": bool(o["stackable"]),
        "materials": tuple((m["material"], m["share"]) for m in o["materials"]),
        "verbs": verbs, "game": g,
        "found": tuple((f["location"], float(f["count_per_location"])) for f in o["found_in"]),
        "food_shelf_days": (o["food"] or {}).get("shelf_life_days") if o.get("food") else None,
        "lifetime_years": o.get("lifetime_years"),
    }


# ------------------------------------------------------------------ Katalog
class Catalog:
    """Geladener, indizierter Kanon. Nur lesend benutzen."""

    def __init__(self, recs, excluded, warn_count, source):
        self.recs = recs                                   # id -> kompakter Eintrag
        self.excluded = excluded                           # id -> [Gruende]
        self.warn_count = warn_count
        self.source = source
        canon = _load_tool("build_schema")
        self.categories = dict(canon.PARENTS)              # Elterntyp -> Kategorie
        self.by_parent = {}
        self.by_loc = {}
        self.by_verb = {}
        for i, r in sorted(recs.items()):
            self.by_parent.setdefault(r["parent"], []).append(i)
            for loc, cnt in r["found"]:
                self.by_loc.setdefault(loc, []).append((i, cnt))
            for v, st in r["verbs"].items():
                self.by_verb.setdefault(v, []).append((st, i))
        for lst in self.by_verb.values():
            lst.sort(key=lambda t: (-t[0], t[1]))
        self._drawable = {}

    def __len__(self):
        return len(self.recs)

    def __contains__(self, item):
        return item in self.recs

    def get(self, item):
        return self.recs.get(item)

    def name(self, item):
        r = self.recs.get(item)
        return r["name"] if r else None

    def with_verb(self, verb, min_strength=0.0, portable_only=False):
        """Gegenstaende mit Verb ab Mindeststaerke (absteigend)."""
        out = []
        for st, i in self.by_verb.get(verb, []):
            if st < min_strength:
                break
            if portable_only and not self.recs[i]["game"]:
                continue
            out.append((st, i))
        return out

    def drawable(self, loc):
        """Fuer die Ziehung an einem Ort zugelassene (rec, count) in fester Reihenfolge."""
        if loc not in self._drawable:
            out = []
            for i, cnt in self.by_loc.get(loc, []):
                r = self.recs[i]
                if i in LEGACY_COVERED or i in LEGACY_MAP:
                    continue                               # Grundstock deckt es ab
                if not fits_container(r):
                    continue
                out.append((r, cnt))
            self._drawable[loc] = out
        return self._drawable[loc]


def fits_container(r):
    if r["placement"] == "container":
        return True
    if r["placement"] == "placed":
        return r["mass"] <= FIT_PLACED_MAX_KG and max(r["size"]) <= FIT_PLACED_MAX_DIM_M
    return False


_CATALOG = None
_PATH = None


def source_path():
    return Path(os.environ.get("HOUSESIM_OBJDB") or _PATH or DEFAULT_PATH)


def set_path(path):
    """Pfad der Objekt-DB aendern (Tests/Konfiguration); setzt den geladenen Katalog zurueck."""
    global _PATH, _CATALOG
    _PATH = Path(path) if path else None
    _CATALOG = None


def reset():
    global _CATALOG
    _CATALOG = None


def get(path=None, use_cache=True):
    """Der (lazy geladene) Katalog."""
    global _CATALOG
    if path is not None or _CATALOG is None:
        cat = load(path, use_cache=use_cache)
        if path is not None:
            return cat
        _CATALOG = cat
    return _CATALOG


def load(path=None, use_cache=True):
    p = Path(path) if path else source_path()
    st = p.stat()
    key = (str(p.resolve()), st.st_size, st.st_mtime_ns, LOADER_VERSION)
    cache = CACHE_DIR / "catalog.pkl"
    if use_cache and cache.exists():
        try:
            with open(cache, "rb") as fh:
                d = pickle.load(fh)
            if d.get("key") == key:
                return Catalog(d["recs"], d["excluded"], d["warn"], str(p))
        except Exception as e:                      # defekter Cache: neu aufbauen
            log.warning("Katalog-Cache unbrauchbar (%s) - baue neu", e)
    canon = _load_tool("build_schema")
    validate = _load_tool("validate")
    data = json.loads(p.read_text(encoding="utf-8"))["objects"]
    recs, excluded, warn = {}, {}, 0
    for o in data:
        why = check_entry(o, canon, validate)
        oid = o.get("id", "?") if isinstance(o, dict) else "?"
        if oid in recs:
            why.append("doppelte id")
        if why:
            excluded[oid] = why
            continue
        warn += len(validate.check(o)[1])
        recs[oid] = _compact(o)
    for oid, why in sorted(excluded.items()):
        log.warning("Objekt-DB: %s ausgeschlossen: %s", oid, "; ".join(why))
    log.info("Objekt-DB: %d Objekte geladen, %d ausgeschlossen", len(recs), len(excluded))
    if use_cache:
        try:
            CACHE_DIR.mkdir(exist_ok=True)
            (CACHE_DIR / ".gitignore").write_text("*\n", encoding="utf-8")
            tmp = cache.with_suffix(f".{os.getpid()}.tmp")
            with open(tmp, "wb") as fh:
                pickle.dump({"key": key, "recs": recs, "excluded": excluded, "warn": warn}, fh,
                            protocol=pickle.HIGHEST_PROTOCOL)
            os.replace(tmp, cache)
        except OSError as e:                         # nur Beschleunigung, nie fatal
            log.warning("Katalog-Cache nicht schreibbar: %s", e)
    return Catalog(recs, excluded, warn, str(p))


def exclusion_summary(cat=None):
    cat = cat or get()
    c = Counter()
    for why in cat.excluded.values():
        c[re.sub(r"[\d.]+", "#", why[0])] += 1
    return dict(c)


# ------------------------------------------------------------------ Spielwerte (fuer items.info)
def game_info(item):
    """Spielwerte eines DB-Gegenstands (dict wie items.ITEMS) oder None."""
    r = get().recs.get(item)
    return dict(r["game"]) if r else None


def verbs_of(item):
    """Faehigkeiten eines Gegenstands: DB-Eintrag oder (Altgegenstand) zugeordneter DB-Eintrag."""
    cat = get()
    r = cat.recs.get(item) or cat.recs.get(LEGACY_MAP.get(item) or "")
    return dict(r["verbs"]) if r else {}


def name_de(item):
    r = get().recs.get(item)
    if r:
        return r["name"]
    m = LEGACY_MAP.get(item)
    return None


def candidates(items, limit=40):
    """Kandidatenliste fuer Uebersetzer/Planer: nur die uebergebenen Gegenstaende (Inventar +
    Sichtbares), mit Namen und Faehigkeiten - nie die ganze DB."""
    cat = get()
    out = []
    for it in sorted(set(items))[:limit]:
        r = cat.recs.get(it) or cat.recs.get(LEGACY_MAP.get(it) or "")
        if r:
            top = sorted(r["verbs"].items(), key=lambda kv: -kv[1])[:5]
            out.append({"item": it, "de": (cat.name(it) or r["name"]),
                        "verbs": {v: round(s, 2) for v, s in top}})
    return out


# ------------------------------------------------------------------ Behaelter -> Fundort
# (tag, zone) -> (Ort, Gewicht, erlaubte Elterntypen | None = Auffangbehaelter, kalt)
# kalt=True: nur kuehlbare Ware (food_fresh/frozen, kurze Haltbarkeit); kalt=False: nie kalte Ware.
_GARAGE_TOOLS = ("hand_tool", "measuring_tool", "tool_accessory", "fastener")
_ELEC_STUFF = ("entertainment_device", "computer_device", "communication_device", "cable",
               "charger", "electronic_component")
_CLOTHES = ("clothing", "footwear", "protective_gear", "camping_gear", "sports_gear")
# Fahrzeuge (#93): Handschuhfach/Kofferraum/Werkzeugkiste/Kabine auf vorhandene Fundorte der DB
# (``car_repair``, ``farm``) abgebildet; enge Elterntypen + niedrige Deckel (MAX_STACKS,
# MAX_PER_PARENT, RESOURCE_CAPS), damit ein Fahrzeug nie ein Lager ersetzt.
_VEH_GLOVE = ("document_media", "lighting", "charger", "cable", "medical_supply",
              "safety_equipment", "communication_device", "hand_tool")
_VEH_TOOLS = _GARAGE_TOOLS + ("vehicle_part", "lighting", "safety_equipment", "fuel_container",
                              "protective_gear")
_VEH_FARM = _GARAGE_TOOLS + ("garden_tool", "fuel_container", "protective_gear")
# Eigene kleine Fundstellen je Fahrzeug (#95): ``veh_cabin`` (Handschuhfach/Ablage) fuer alle,
# ``veh_tools`` (Werkzeugkiste) nur Transporter/Lkw, ``veh_farm`` nur Traktor/Anhaenger. Gezogen
# wird aus den DB-Fundorten ``DB_LOC``, aber je Fahrzeug einzeln und mit harten Kappen
# (``VEH_CAPS``): wenige Stapel, Mengen 1-3 - nie Werkstatt-Mengen.
SLOTS = {
    ("car", None): ("veh_cabin", 1.0, _VEH_GLOVE, False),
    ("car_electric", None): ("veh_cabin", 1.0, _VEH_GLOVE, False),
    ("van", None): ("veh_tools", 1.0, _VEH_TOOLS, False),
    ("truck", None): ("veh_tools", 1.0, _VEH_TOOLS, False),
    ("excavator", None): ("veh_cabin", 1.0, _VEH_GLOVE, False),
    ("wheel_loader", None): ("veh_cabin", 1.0, _VEH_GLOVE, False),
    ("motorcycle", None): ("veh_cabin", 0.5, ("hand_tool", "safety_equipment", "protective_gear"),
                           False),
    ("bicycle", None): ("veh_cabin", 0.3, ("bicycle_part", "safety_equipment"), False),
    ("tractor", None): ("veh_farm", 1.0, _VEH_FARM, False),
    ("farm_trailer", None): ("veh_farm", 0.5, ("garden_tool", "hand_tool", "fastener"), False),
    ("kitchen_cabinet", None): ("home_kitchen", 1.0, None, False),
    ("fridge", None): ("home_kitchen", 1.0, None, True),
    ("bathroom_cabinet", None): ("home_bathroom", 1.0, None, False),
    ("nightstand", None): ("home_bedroom", 1.0,
                           ("lighting", "document_media", "medicine", "communication_device",
                            "hygiene_product", "office_supply", "charger", "toy"), False),
    ("wardrobe", None): ("home_bedroom", 1.0,
                         _CLOTHES + ("household_textile", "bed", "pet_supply"), False),
    # Kinderzimmer (#82): spezifische Behaelter zuerst, die Spielzeugkiste faengt den Rest auf
    ("kids_wardrobe", None): ("home_kids_room", 1.0,
                              _CLOTHES + ("household_textile", "bed"), False),
    ("kids_desk", None): ("home_kids_room", 1.0,
                          ("office_supply", "document_media", "computer_device", "charger",
                           "communication_device", "lighting"), False),
    ("kids_shelf", None): ("home_kids_room", 1.0,
                           ("document_media", "musical_instrument", "entertainment_device",
                            "office_supply"), False),
    ("toy_chest", None): ("home_kids_room", 1.0, None, False),
    ("living_room_shelf", None): ("home_living", 1.0, None, False),
    ("tv_stand", None): ("home_living", 1.0, _ELEC_STUFF + ("document_media",), False),
    ("hallway_cabinet", None): ("home_living", 1.0,
                                _CLOTHES + ("cleaning_tool", "lighting"), False),
    ("cellar_shelf", None): ("home_cellar", 1.0, None, False),
    ("cellar_crate", None): ("home_cellar", 1.0, None, False),
    ("tool_box", None): ("home_garage", 1.0, _GARAGE_TOOLS, False),
    ("tool_chest", None): ("home_garage", 1.0, _GARAGE_TOOLS + ("power_tool", "electrical_part"), False),
    ("workbench", None): ("home_garage", 1.0,
                          _GARAGE_TOOLS + ("power_tool", "building_material", "plumbing_part",
                                           "electrical_part", "cleaning_agent"), False),
    ("garage_shelf", None): ("home_garage", 1.0, None, False),
    ("supermarket_shelf", "super"): ("supermarket", 1.0, None, False),
    ("supermarket_stock", "super"): ("supermarket", 0.5, None, False),
    ("cooler", "super"): ("supermarket", 1.0, None, True),
    ("storage_crate", "super"): ("supermarket", 0.5, None, False),
    ("storage_rack", "super"): ("supermarket", 0.5, None, False),
    ("pharmacy_shelf", "pharm"): ("pharmacy", 1.0, None, False),
    ("pharmacy_stock", "pharm"): ("pharmacy", 0.5, None, False),
    ("storage_crate", "pharm"): ("pharmacy", 0.5, None, False),
    ("storage_rack", "pharm"): ("pharmacy", 0.5, None, False),
}
# Fahrzeug-Fundstellen (#95): DB-Fundort, Dichte, Kappen (Stapel, Menge je Stapel, Elterntyp)
DB_LOC = {"veh_cabin": "car_repair", "veh_tools": "car_repair", "veh_farm": "farm"}
VEH_CAPS = {"veh_cabin": dict(stacks=4, qty=2, per_parent=2, density=0.1),
            "veh_tools": dict(stacks=6, qty=3, per_parent=3, density=0.1),
            "veh_farm": dict(stacks=6, qty=3, per_parent=3, density=0.1)}


VEH_TOTAL_STACKS = 6         # Fahrzeug insgesamt (feste Tabelle + DB): hoechstens so viele Stapel ...
VEH_MAX_QTY = 3              # ... mit hoechstens so vielen Stueck


def is_vehicle_tag(tag):
    return any(t == tag and s[0] in VEH_CAPS for (t, _z), s in SLOTS.items())


def zone_key(zone, cid, loc):
    """Katalog-Ort-Schluessel: Fahrzeuge sind je Stueck ein eigener Ort (nicht je Gebaeude)."""
    return f"{zone}#{cid}" if loc in VEH_CAPS else zone


# Orte, an denen nur bestimmte Elterntypen liegen (Apotheke ist kein Supermarkt)
LOCATION_PARENTS = {
    "pharmacy": ("medicine", "medical_supply", "hygiene_product", "baby_food", "cleaning_agent"),
}


def slot_of(tag, zone):
    """(Ort, Gewicht, erlaubte Elterntypen, kalt) fuer einen Behaelter oder None."""
    base = zone.split("~", 1)[0] if zone else zone      # Gebaeude der Hex-Welt (#92): "super~<Zelle>~<ID>"
    s = SLOTS.get((tag, zone)) or SLOTS.get((tag, base)) or SLOTS.get((tag, None))
    if s is None and tag.endswith("_stock"):
        s = SLOTS.get((tag[:-6] + "_shelf", zone)) or SLOTS.get((tag[:-6] + "_shelf", base))
    return s


def is_cold_type(r):
    return r["parent"] in COLD_PARENTS or (
        r["food_shelf_days"] is not None and r["food_shelf_days"] <= COLD_SHELF_DAYS
        and r["parent"] in ("food_fresh", "food_frozen", "beverage", "baby_food"))


def accepts(slot, r):
    """Darf der Behaelter (slot) das Objekt r aufnehmen? Auffangbehaelter nehmen alles, was kein
    spezifischer Behaelter am Ort will; hier nur die Einzelpruefung."""
    _loc, _w, parents, cold = slot
    c = is_cold_type(r)
    if cold != c:
        return False
    return parents is None or r["parent"] in parents


def instances(world):
    """(zone, ort) -> [(cid, slot)] fuer die ganze Welt; einmal je Welt berechnet."""
    cached = world.__dict__.get("_catalog_instances")
    if cached is not None:
        return cached
    out = {}
    for cid in sorted(world.containers):
        c = world.containers[cid]
        zone = world.nodes[c.node].zone
        s = slot_of(c.tag, zone)
        if s is None:
            continue
        out.setdefault((zone_key(zone, cid, s[0]), s[0]), []).append((cid, s))
    world.__dict__["_catalog_instances"] = out
    return out


# Spielrelevanz (Verb -> Gewicht): bestimmt, welche Dinge bei zu vielen Treffern im Raum bleiben
VERB_WEIGHT = {
    "boil_water": 1.0, "purify_water": 1.0, "filter_water": 1.0, "cook": 0.9, "ignite": 0.9,
    "heal_wound": 0.9, "treat_illness": 0.9, "relieve_pain": 0.8, "disinfect": 0.7,
    "heat": 0.8, "illuminate": 0.8, "communicate": 0.8, "transmit_radio": 0.8,
    "receive_radio": 0.8, "signal": 0.7, "generate_power": 0.8, "store_energy": 0.8,
    "charge_device": 0.7, "supply_power": 0.6, "cut": 0.6, "saw": 0.6, "chop": 0.6, "hammer": 0.6,
    "pry": 0.7, "dig": 0.7, "drill": 0.6, "repair": 0.6, "tie": 0.6, "fasten": 0.5, "seal": 0.5,
    "warm_body": 0.7, "insulate": 0.6, "shelter": 0.7, "cover": 0.6, "protect_body": 0.6,
    "carry_items": 0.6, "contain_liquid": 0.7, "navigate": 0.6, "detect_hazard": 0.6,
    "preserve_food": 0.6, "extinguish_fire": 0.5, "fish": 0.5, "eat": 0.8, "drink": 0.8,
    "wear": 0.4, "store_items": 0.3, "lift": 0.4, "climb": 0.4, "clean": 0.3, "wash_body": 0.4,
}
GAME_KEYS = ("kcal", "water", "heal", "force", "dig", "cover", "cap", "contain_liquid",
             "battery_wh", "fuel")
# Hoechstzahl verschiedener Stapel je Fundort-Instanz (Spielbarkeit): die DB ist dicht (eine
# Kueche = ~1000 Dinge); bleibt es darueber, behalten die spielrelevantesten (Hoechstzahl-Auswahl
# nach Relevanz, dann Zufall) ihren Platz. Praesenz-Wahrscheinlichkeiten bleiben die der DB.
MAX_STACKS = {"supermarket": 240, "pharmacy": 90, "car_repair": 30, "farm": 30}
MAX_STACKS_HOME = 150
# Hoechstzahl Stapel je Elterntyp und Ort: sonst verdraengen spielrelevante Typen (Getraenke mit
# Wasserwert) Alltaegliches wie Geschirr, Toepfe und Besteck.
MAX_PER_PARENT = {"supermarket": 40, "pharmacy": 30, "car_repair": 5, "farm": 5}
MAX_PER_PARENT_DEFAULT = 12
# Bilanz-Obergrenzen je Fundort-Instanz fuer Nahrung/Wasser/Heilwert aus der DB (Balance: die DB
# ist dicht - ungedeckelt laegen ~30 Tage Essen im Haus statt der Spielvorgabe 2-3 Tage; die
# festen Loot-Tabellen bleiben der Grundstock, die DB ergaenzt Vielfalt + ein Polster).
RESOURCE_CAPS = {
    "home_kitchen": {"kcal": 1400.0, "water": 3.0, "heal": 0.3},
    "home_cellar": {"kcal": 700.0, "water": 3.0, "heal": 0.3},
    "supermarket": {"kcal": 40000.0, "water": 30.0, "heal": 0.0},
    "pharmacy": {"kcal": 500.0, "water": 3.0, "heal": 2.0},
    "car_repair": {"kcal": 150.0, "water": 1.0, "heal": 0.3},
    "farm": {"kcal": 150.0, "water": 1.0, "heal": 0.3},
}
RESOURCE_CAPS_HOME_DEFAULT = {"kcal": 100.0, "water": 0.5, "heal": 0.3}
for _loc, _c in VEH_CAPS.items():
    DENSITY[_loc] = _c["density"]
    MAX_STACKS[_loc] = _c["stacks"]
    MAX_PER_PARENT[_loc] = _c["per_parent"]
    RESOURCE_CAPS[_loc] = {"kcal": 100.0, "water": 0.5, "heal": 0.3}
RESOURCE_CAPS_DEFAULT = {"kcal": 1000.0, "water": 5.0, "heal": 1.0}


def relevance(r):
    """Spielrelevanz 0..1 eines Objekts (Verben + abgeleitete Spielwerte)."""
    w = max([VERB_WEIGHT.get(v, 0.1) * st for v, st in r["verbs"].items()] or [0.05])
    if any(k in r["game"] for k in GAME_KEYS):
        w = max(w, 0.9)
    return min(1.0, w)


def _assign(cat, seed, zone, loc, conts, cache):
    """Verteilt den Erwartungswert der DB an EINEM Ort (z. B. die Kueche von Nachbarhaus 1) auf
    dessen Behaelter. Deterministisch aus Seed + Ort; je Objekt eine Ziehung (floor + Bruchteil)
    und ein Behaelter (gewichtet unter den passenden); danach Hoechstzahl je Ort."""
    key = (seed, zone, loc, id(cat))
    hit = cache.get(key)
    if hit is not None:
        return hit
    rng = random.Random(f"{seed}|{zone}|{loc}|catalog")
    dens = DENSITY.get(loc, 1.0)
    allow = LOCATION_PARENTS.get(loc)
    picks = []
    qty_cap = VEH_CAPS[loc]["qty"] if loc in VEH_CAPS else QTY_CAP
    for r, cnt in cat.drawable(DB_LOC.get(loc, loc)):
        e = cnt * dens
        if e < MIN_EXPECTED or (allow and r["parent"] not in allow):
            continue
        n = int(e) + (1 if rng.random() < e - int(e) else 0)
        u = rng.random()
        t = rng.random()                       # Tie-Break fuer die Hoechstzahl-Auswahl
        if n < 1:
            continue
        # spezifische Behaelter vor Auffangbehaeltern
        spec = [(cid, s) for cid, s in conts if s[2] is not None and accepts(s, r)]
        comp = spec or [(cid, s) for cid, s in conts if s[2] is None and accepts(s, r)]
        if not comp:
            continue
        tot = sum(s[1] for _, s in comp)
        acc, pick = 0.0, comp[-1][0]
        for cid, s in comp:
            acc += s[1] / tot
            if u < acc:
                pick = cid
                break
        # Haeufiges (Erwartungswert) vor Exotischem, Spielrelevanz als Gewicht
        picks.append((-min(e, 1.0), -(e * (0.5 + relevance(r))), t, r["id"], min(n, qty_cap), pick))
    cap = MAX_STACKS.get(loc, MAX_STACKS_HOME)
    picks.sort()
    budget = dict(RESOURCE_CAPS.get(loc) or (RESOURCE_CAPS_HOME_DEFAULT if loc.startswith("home_")
                                             else RESOURCE_CAPS_DEFAULT))
    out = {cid: [] for cid, _ in conts}
    kept = 0
    per_parent = {}
    pcap = MAX_PER_PARENT.get(loc, MAX_PER_PARENT_DEFAULT)
    for _p, _w, _t, rid, n, cid in picks:
        if kept >= cap:
            break
        par = cat.recs[rid]["parent"]
        if per_parent.get(par, 0) >= pcap:   # Vielfalt: kein Elterntyp verdraengt die anderen
            continue
        g = cat.recs[rid]["game"]
        for k in ("kcal", "water", "heal"):
            if g.get(k):
                n = min(n, int(budget[k] / g[k] + 1e-9))
        if n < 1:
            continue
        for k in ("kcal", "water", "heal"):
            if g.get(k):
                budget[k] -= n * g[k]
        kept += 1
        per_parent[par] = per_parent.get(par, 0) + 1
        out[cid].append((rid, n))
    for lst in out.values():
        lst.sort()
    if len(cache) > 256:
        cache.clear()
    cache[key] = out
    return out


def may_hold(world, cid, item, cat=None):
    """Koennte der Behaelter laut DB (Fundort + Behaelterklasse) diesen Gegenstand fuehren? Nur
    ein Hinweis (``where_hint``), verraet nicht, was wirklich drin ist."""
    cat = cat or get()
    r = cat.recs.get(item)
    if r is None or item in LEGACY_MAP or item in LEGACY_COVERED or not fits_container(r):
        return False
    c = world.containers[cid]
    s = slot_of(c.tag, world.nodes[c.node].zone)
    if s is None or not any(loc == DB_LOC.get(s[0], s[0]) for loc, cnt in r["found"]
                            if cnt * DENSITY.get(loc, 1.0) >= MIN_EXPECTED):
        return False
    allow = LOCATION_PARENTS.get(s[0])
    return accepts(s, r) and (not allow or r["parent"] in allow)


def initial_state(rec, rng):
    """Anfangszustand der Zustandsvariablen eines gezogenen Stuecks (Ladung/Fuellstand 0..1)."""
    sv = rec["game"].get("state_vars")
    if not sv:
        return None
    return {v: round(rng.uniform(0.2, 0.9), 2) for v in sv}


def contents_for(seed, world, cid, cat=None):
    """DB-Inhalt eines Behaelters: [(item, qty, state|None)] - deterministisch aus Seed + Welt.
    Aendert nichts; der Sim-Kern bucht (Quelle ``catalog``)."""
    cat = cat or get()
    c = world.containers[cid]
    zone = world.nodes[c.node].zone
    s = slot_of(c.tag, zone)
    if s is None:
        return []
    zk = zone_key(zone, cid, s[0])
    conts = instances(world)[(zk, s[0])]
    drawn = _assign(cat, seed, zk, s[0], conts, world.__dict__.setdefault("_catalog_drawn", {}))[cid]
    rng = random.Random(f"{seed}|{cid}|catalog-state")
    return [(i, n, initial_state(cat.recs[i], rng)) for i, n in drawn]
