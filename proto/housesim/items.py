"""Gegenstands-Katalog und Loot-Tabellen des Haus-Bot-Tests (#57).

Massen in kg, Energie in kcal, Wasser in Litern. ``hl`` = Halbwertszeit der Qualitaet in
Tagen bei Raumtemperatur (None = haltbar). In einem laufenden Kuehlschrank verlaengert sich
die Halbwertszeit um COLD_FACTOR (= v1 SPOILAGE_WARM_FACTOR, app/sim/constants.py).
"""
from __future__ import annotations

import os

COLD_FACTOR = 2.5      # v1: SPOILAGE_WARM_FACTOR (Verderb ohne Kuehlung = Faktor 2,5 schneller)
KCAL_PER_HUNGER = 2000.0 / 0.33   # v1: 0,33 Saettigung/Tag bei ~2000 kcal/Tag
THIRST_PER_LITER = 0.55 / 2.45    # v1: THIRST_LOSS_PER_DAY 0,55 bei 35 ml/kg*70 kg = 2,45 l/Tag

# name -> Eigenschaften
ITEMS = {
    # Nahrung
    "canned_food": dict(mass=0.4, kcal=500),
    "pasta": dict(mass=0.5, kcal=1750, cook=True),
    "rice": dict(mass=1.0, kcal=3600, cook=True),
    "flour": dict(mass=1.0, kcal=3400, cook=True),
    "cooking_oil": dict(mass=0.9, kcal=7000, cook=True),
    "coffee": dict(mass=0.25),
    "milk": dict(mass=1.0, kcal=650, water=0.85, hl=2.0),
    "butter": dict(mass=0.25, kcal=1800, hl=12.0),
    "cheese": dict(mass=0.3, kcal=1200, hl=10.0),
    "eggs": dict(mass=0.5, kcal=450, hl=12.0),
    "yoghurt": dict(mass=0.5, kcal=350, water=0.3, hl=3.0),
    "sausage": dict(mass=0.4, kcal=1200, hl=5.0),
    "bread": dict(mass=0.5, kcal=1200, hl=2.5),
    "rolls": dict(mass=0.08, kcal=200, hl=1.5),
    "cake": dict(mass=0.5, kcal=1800, hl=3.0),
    "chocolate": dict(mass=0.1, kcal=550),
    "snacks": dict(mass=0.2, kcal=1000),
    # Wasser
    "bottled_water": dict(mass=1.5, water=1.5, by="empty_bottle"),
    "tap_water_bottle": dict(mass=1.0, water=1.0, by="empty_bottle"),
    "empty_bottle": dict(mass=0.05, contain_liquid=1.0, vessel_l=1.0),
    # Wasser aus Quellen (#85): Stufe = Qualitaet (Risiko: water.ITEM_RISK); Flasche kommt zurueck
    "water_good": dict(mass=1.0, water=1.0, by="empty_bottle"),
    "water_murky": dict(mass=1.0, water=1.0, by="empty_bottle"),
    "water_foul": dict(mass=1.0, water=1.0, by="empty_bottle"),
    "water_filtered": dict(mass=1.0, water=1.0, by="empty_bottle"),
    "water_boiled": dict(mass=1.0, water=1.0, by="empty_bottle"),
    "water_purified": dict(mass=1.0, water=1.0, by="empty_bottle"),
    "water_filter": dict(mass=0.3), "purification_tablets": dict(mass=0.02),
    "hydrant_key": dict(mass=1.2), "standpipe": dict(mass=3.0),
    # Solaranlage nachruesten (#84): inselfaehiger Wechselrichter, Umschalter (Notstrom)
    "solar_inverter": dict(mass=12.0), "transfer_switch": dict(mass=2.5),
    # Medizin
    "bandages": dict(mass=0.05, heal=0.2),
    "painkillers": dict(mass=0.05, heal=0.05),
    "antibiotics": dict(mass=0.05, heal=0.3),
    "disinfectant": dict(mass=0.3, heal=0.1),
    # Werkzeug (force = Kraft gegen Schloss-Schwierigkeit)
    "hammer": dict(mass=1.0, force=1.5),
    "screwdriver": dict(mass=0.2, force=1.0),
    "wrench": dict(mass=0.8, force=1.2),
    "shovel": dict(mass=2.0, force=1.2, dig=0.7),
    "axe": dict(mass=2.0, force=2.5),
    "crowbar": dict(mass=2.0, force=3.0),
    "bolt_cutter": dict(mass=2.5, force=4.0),
    # Ausruestung
    "backpack": dict(mass=1.0, cap=10.0),
    "camping_stove": dict(mass=1.0, stove=True),
    "gas_cartridge": dict(mass=0.4, gas=True),
    "rope": dict(mass=0.5),
    "fuel_canister": dict(mass=5.0),
    "flashlight": dict(mass=0.3),
    "batteries": dict(mass=0.1),
    "candle": dict(mass=0.1),
    "pliers": dict(mass=0.4, force=0.8),
    "work_gloves": dict(mass=0.2, wearable=True),
    "pet_food": dict(mass=0.4),                     # Tierfutter-Portion (#70), nur fuer Tiere
    "face_mask": dict(mass=0.02),                  # Atemschutz (#69), senkt das Infektionsrisiko
    "first_aid_kit": dict(mass=0.5, heal=0.3),
    "lighter": dict(mass=0.02),
    "blanket": dict(mass=1.2, cover=True),
    "bed_sheet": dict(mass=0.5, cover=True),
    "shopping_cart": dict(mass=8.0, cap=25.0, cart=True),
    # Fahrzeug-Innenraum (#109)
    "warning_triangle": dict(mass=0.8), "safety_vest": dict(mass=0.2), "sunglasses": dict(mass=0.05),
    "parking_disc": dict(mass=0.03), "phone_cable": dict(mass=0.1),
    "charging_cable": dict(mass=2.5, cable="type2"),
    "house_key": dict(mass=0.02, key="garage"),
    "cellar_key": dict(mass=0.02, key="cellar"),
    # Krimskrams (Ballast)
    "jacket": dict(mass=0.9, cover=True), "trousers": dict(mass=0.6),
    "sweater": dict(mass=0.5, cover=True),
    "boots": dict(mass=1.3), "shoes": dict(mass=0.8), "umbrella": dict(mass=0.5),
    "book": dict(mass=0.4), "dvd": dict(mass=0.1), "board_game": dict(mass=0.8),
    "remote_control": dict(mass=0.1), "soap": dict(mass=0.1), "toothpaste": dict(mass=0.1),
    "coins": dict(mass=0.02), "banknotes": dict(mass=0.01), "cardboard": dict(mass=0.3),
    "newspaper": dict(mass=0.2), "paper": dict(mass=0.1),
    # Persoenliches (#60): am Koerper, zaehlt nicht zur Traglast (Taschen/getragen)
    "phone": dict(mass=0.2, device="phone", pocket=True),
    "key_ring": dict(mass=0.05, keys=("garage", "car"), pocket=True),
    "wallet": dict(mass=0.1, pocket=True),
    "clothes": dict(mass=1.2, worn=True),
}
DEFAULT_ITEM = dict(mass=0.3)

# --- Objekt-Datenbank (#74): Konfigurations-Schalter "nur alt" (Bots/Regression, deterministisch):
# True = Behaelter enthalten nur die festen Loot-Tabellen unten (wie vor #74). Ueberschreibbar je
# Sim (``Sim(..., legacy_only=...)``) oder per Umgebung HOUSESIM_LEGACY_ONLY=1.
LEGACY_ONLY = os.environ.get("HOUSESIM_LEGACY_ONLY", "") not in ("", "0", "false", "False")
_DB_INFO = {}            # Cache: DB-Id -> abgeleitete Spielwerte


def _db_info(name):
    d = _DB_INFO.get(name)
    if d is None:
        from . import catalog as CAT
        try:
            d = CAT.game_info(name) or False
        except (OSError, ValueError, KeyError):      # DB fehlt/defekt: nur Altkatalog
            d = False
        _DB_INFO[name] = d
    return d


def is_item(name):
    """Bekannter Gegenstand: Altkatalog oder Objekt-DB (gueltig geladen)."""
    return isinstance(name, str) and (name in ITEMS or bool(_db_info(name)))


def verbs(name):
    """Faehigkeiten (Verb -> Staerke 0..1) aus der Objekt-DB (Altgegenstaende: zugeordneter
    DB-Eintrag)."""
    from . import catalog as CAT
    return CAT.verbs_of(name)


def verb_strength(name, verb):
    return verbs(name).get(verb, 0.0)


def personal(name):
    """Persoenlicher Gegenstand (Handy, Schluesselbund, Geldbeutel, getragene Kleidung)."""
    d = ITEMS.get(name, {})
    return bool(d.get("pocket") or d.get("worn"))


def carry_mass(name):
    """Masse, die zur Traglast zaehlt (Taschen-/getragene Dinge: 0)."""
    return 0.0 if personal(name) else info(name)["mass"]


def info(name):
    d = ITEMS.get(name)
    if d is None:
        db = _db_info(name)          # Objekt-DB (#74): abgeleitete Spielwerte, sonst Standard
        d = db if db else DEFAULT_ITEM
    d = dict(d)
    d.setdefault("mass", 0.3)
    return d


# loot_tag -> [(item, min, max, wahrscheinlichkeit)]
LOOT = {
    "kitchen_cabinet": [("canned_food", 1, 2, .45), ("pasta", 1, 1, .25), ("rice", 1, 1, .12),
                        ("flour", 1, 1, .08), ("cooking_oil", 1, 1, .04), ("coffee", 1, 2, .4),
                        ("bottled_water", 1, 2, .3), ("empty_bottle", 1, 3, .3),
                        ("snacks", 1, 1, .1), ("hammer", 1, 1, .08),
                        ("screwdriver", 1, 1, .15), ("lighter", 1, 1, .35), ("candle", 1, 2, .25), ("work_gloves", 1, 1, .1)],
    "fridge": [("milk", 1, 1, .6), ("butter", 1, 1, .25), ("cheese", 1, 1, .45),
               ("eggs", 1, 1, .4), ("yoghurt", 1, 2, .3), ("sausage", 1, 1, .2)],
    "wardrobe": [("jacket", 1, 2, .6), ("trousers", 1, 3, .7), ("sweater", 1, 3, .6),
                 ("boots", 1, 1, .4), ("backpack", 1, 1, .35), ("blanket", 1, 2, .5), ("bed_sheet", 1, 3, .6), ("work_gloves", 1, 1, .2)],
    "nightstand": [("flashlight", 1, 1, .5), ("book", 1, 2, .5), ("batteries", 1, 4, .4),
                   ("painkillers", 1, 1, .15), ("lighter", 1, 1, .2), ("candle", 1, 1, .2)],
    "bathroom_cabinet": [("bandages", 1, 3, .6), ("painkillers", 1, 2, .5), ("soap", 1, 3, .6),
                         ("toothpaste", 1, 2, .5), ("disinfectant", 1, 1, .2), ("first_aid_kit", 1, 1, .35),
                         ("face_mask", 1, 3, .3)],
    "living_room_shelf": [("book", 2, 8, .9), ("candle", 1, 3, .5), ("board_game", 1, 1, .4), ("lighter", 1, 1, .2), ("first_aid_kit", 1, 1, .1)],
    "tv_stand": [("remote_control", 1, 1, .9), ("dvd", 1, 6, .7), ("batteries", 1, 2, .5)],
    "hallway_cabinet": [("shoes", 1, 3, .8), ("umbrella", 1, 1, .5), ("house_key", 1, 1, .5),
                        ("backpack", 1, 1, .2), ("flashlight", 1, 1, .3), ("batteries", 1, 3, .3), ("work_gloves", 1, 1, .25), ("first_aid_kit", 1, 1, .15)],
    # synthetische Bereiche des Starthauses (Worldgen hat keinen Keller/keine Garage)
    "cellar_shelf": [("canned_food", 2, 5, .5), ("pasta", 1, 2, .25), ("rice", 1, 1, .2),
                     ("bottled_water", 2, 6, .5), ("camping_stove", 1, 1, .15),
                     ("gas_cartridge", 1, 3, .25), ("blanket", 1, 1, .2), ("candle", 1, 3, .3), ("first_aid_kit", 1, 1, .15)],
    "cellar_crate": [("bottled_water", 2, 5, .5), ("empty_bottle", 1, 4, .4), ("rope", 1, 1, .4),
                     ("fuel_canister", 1, 1, .3), ("hammer", 1, 1, .3), ("shovel", 1, 1, .25),
                     ("backpack", 1, 1, .15), ("work_gloves", 1, 1, .4), ("flashlight", 1, 1, .3), ("batteries", 1, 3, .3), ("blanket", 1, 1, .2)],
    "tool_box": [("hammer", 1, 1, .5), ("screwdriver", 1, 1, .6), ("crowbar", 1, 1, .25),
                 ("wrench", 1, 1, .5), ("axe", 1, 1, .1), ("pliers", 1, 1, .55), ("work_gloves", 1, 1, .35), ("batteries", 1, 2, .2)],
    "garage_shelf": [("fuel_canister", 1, 1, .5), ("rope", 1, 1, .4), ("canned_food", 1, 3, .3),
                     ("bottled_water", 1, 4, .4), ("backpack", 1, 1, .2), ("work_gloves", 1, 1, .3), ("blanket", 1, 1, .15), ("flashlight", 1, 1, .25)],
    "workbench": [("hammer", 1, 1, .5), ("screwdriver", 1, 1, .7), ("crowbar", 1, 1, .35),
                  ("bolt_cutter", 1, 1, .1), ("pliers", 1, 1, .5), ("work_gloves", 1, 1, .45)],
    "tool_chest": [("wrench", 1, 2, .6), ("crowbar", 1, 1, .4), ("hammer", 1, 1, .5),
                   ("bolt_cutter", 1, 1, .15), ("axe", 1, 1, .1), ("pliers", 1, 1, .5), ("work_gloves", 1, 1, .35)],
    # Laeden
    "supermarket_shelf": [("canned_food", 3, 12, .5), ("bottled_water", 3, 12, .5),
                          ("pasta", 2, 8, .4), ("rice", 2, 6, .35), ("flour", 1, 4, .25),
                          ("snacks", 2, 8, .3), ("chocolate", 1, 6, .3), ("batteries", 1, 8, .2),
                          ("cooking_oil", 1, 3, .15), ("coffee", 1, 4, .3)],
    "cooler": [("milk", 1, 6, .6), ("yoghurt", 1, 8, .6), ("sausage", 1, 4, .5)],
    "cash_register": [("coins", 5, 80, .8), ("banknotes", 0, 20, .5)],
    "bakery_oven": [("bread", 1, 4, .5), ("rolls", 1, 10, .5)],
    "bakery_shelf": [("bread", 1, 6, .6), ("rolls", 2, 15, .6), ("cake", 1, 3, .4)],
    "pharmacy_shelf": [("painkillers", 1, 10, .7), ("bandages", 2, 12, .7),
                       ("antibiotics", 1, 4, .35), ("disinfectant", 1, 5, .5)],
    "cart_park": [("shopping_cart", 1, 1, 1.0)],
    "storage_crate": [("cardboard", 1, 5, .8), ("bottled_water", 1, 6, .3)],
    "storage_rack": [("cardboard", 1, 5, .8), ("bottled_water", 1, 6, .4)],
}
for _k in ("kiosk_shelf", "gas_station_shelf"):
    LOOT[_k] = [("snacks", 1, 6, .6), ("chocolate", 1, 8, .6), ("bottled_water", 1, 6, .5),
                ("newspaper", 1, 6, .5)]
# Fahrzeuge (#93): Tabellen stammen aus dem Generator (gleiche Gegenstaende wie der Export)
from ..worldgen.osmworld import vehicles as _VEH
for _t, _tab in _VEH.LOOT.items():
    LOOT[_t] = [(i, lo, hi, .35) for (i, lo, hi) in _tab]
# Pkw (#109): Innenraum (Handschuhfach/Ablage) und Kofferraum je Fahrzeug unterschiedlich (die
# Auswuerfelung ist je Behaelter-ID deterministisch); E-Autos haben meist ein Typ-2-Ladekabel.
_CABIN = [("first_aid_kit", 1, 1, .4), ("warning_triangle", 1, 1, .45), ("safety_vest", 1, 2, .4),
          ("bottled_water", 1, 1, .3), ("snacks", 1, 1, .25), ("sunglasses", 1, 1, .3),
          ("umbrella", 1, 1, .25), ("parking_disc", 1, 1, .3), ("blanket", 1, 1, .15),
          ("phone_cable", 1, 1, .3), ("flashlight", 1, 1, .1), ("lighter", 1, 1, .08)]
_TRUNK = [("canned_food", 1, 2, .08), ("pasta", 1, 1, .06), ("bread", 1, 1, .05),
          ("chocolate", 1, 2, .06), ("bottled_water", 1, 3, .1),               # Einkauf
          ("screwdriver", 1, 1, .08), ("wrench", 1, 1, .08), ("pliers", 1, 1, .05),
          ("work_gloves", 1, 1, .08), ("rope", 1, 1, .05)]                      # Werkzeug
LOOT["car"] = _CABIN + _TRUNK + [("fuel_canister", 1, 1, .06)]
LOOT["car_electric"] = [("charging_cable", 1, 1, .85)] + _CABIN + _TRUNK
# Taschen und Geldbeutel der Toten (#94, dead.py); mehr als Kleinkram gibt es nicht
LOOT["corpse_wallet"] = [("coins", 1, 20, .7), ("banknotes", 1, 5, .5)]
LOOT["corpse_bag"] = [("lighter", 1, 1, .25), ("snacks", 1, 1, .2), ("painkillers", 1, 1, .2),
                      ("bandages", 1, 1, .1), ("face_mask", 1, 1, .1), ("batteries", 1, 2, .1),
                      ("flashlight", 1, 1, .05), ("bottled_water", 1, 1, .15)]
DEFAULT_LOOT = [("cardboard", 1, 3, .5)]

# Baumarkt/Elektrohandel (#84): Solar-Nachruestteile (vorher ohne Tabelle = Standardpappe)
LOOT["hardware_shelf"] = [("cardboard", 1, 3, .5), ("transfer_switch", 1, 1, .12),
                          ("solar_inverter", 1, 1, .05)]
LOOT["electronics_shelf"] = [("transfer_switch", 1, 1, .10), ("solar_inverter", 1, 1, .12)]

# Suchzeit (Minuten) je Objekttyp
OPEN_MIN = {"fridge": 2, "nightstand": 2, "wardrobe": 6, "kitchen_counter": 5,
            "kitchen_cabinet": 5, "bathroom_cabinet": 3, "tv_stand": 3, "living_room_shelf": 4,
            "hallway_cabinet": 3, "shelf": 8, "cooler": 4, "counter": 3, "oven": 3,
            "storage_crate": 5, "storage_rack": 6, "cellar_shelf": 6, "cellar_crate": 5,
            "tool_box": 4, "garage_shelf": 6, "workbench": 5, "tool_chest": 5, "cart_park": 1,
            "car": 3, "car_electric": 3, "van": 4, "truck": 5, "tractor": 5, "farm_trailer": 3,
            "excavator": 5, "wheel_loader": 5, "motorcycle": 2, "bicycle": 1,
            "wallet": 1, "bag": 2}
DEFAULT_OPEN_MIN = 4


# --- Spielerwissen (#63): was im EIGENEN Haus plausibel festgelegt werden darf.
# cls = Gegenstandsklasse, max = hoechste Menge je Festlegung (der Sim-Kern klemmt zusaetzlich
# mit Budget, siehe sim.DECLARE_*). Keine Lebensmittel, keine Waffen.
DECLARABLE = {
    "hammer": dict(cls="tool", max=1), "screwdriver": dict(cls="tool", max=2),
    "pliers": dict(cls="tool", max=1), "wrench": dict(cls="tool", max=1),
    "crowbar": dict(cls="tool", max=1), "shovel": dict(cls="tool", max=1),
    "work_gloves": dict(cls="gear", max=2), "flashlight": dict(cls="gear", max=1),
    "batteries": dict(cls="gear", max=4), "candle": dict(cls="gear", max=4),
    "lighter": dict(cls="gear", max=1), "rope": dict(cls="gear", max=1),
    "backpack": dict(cls="gear", max=1), "fuel_canister": dict(cls="gear", max=1),
    "blanket": dict(cls="bedding", max=2), "bed_sheet": dict(cls="bedding", max=2),
    "jacket": dict(cls="clothes", max=1), "sweater": dict(cls="clothes", max=2),
    "boots": dict(cls="clothes", max=1), "shoes": dict(cls="clothes", max=1),
    "first_aid_kit": dict(cls="medical", max=1), "bandages": dict(cls="medical", max=3),
}
# Behaelter-Tag -> erlaubte Klassen (Behaelterklasse/Raumtyp)
CONTAINER_CLASSES = {
    "tool_box": ("tool", "gear"), "workbench": ("tool", "gear"), "tool_chest": ("tool", "gear"),
    "garage_shelf": ("tool", "gear", "bedding"),
    "cellar_crate": ("tool", "gear", "bedding"), "cellar_shelf": ("gear", "bedding", "medical"),
    "wardrobe": ("clothes", "bedding", "gear"), "nightstand": ("gear", "medical"),
    "hallway_cabinet": ("gear", "clothes", "tool"), "kitchen_cabinet": ("gear",),
    "bathroom_cabinet": ("medical",), "living_room_shelf": ("gear", "bedding"),
    "tv_stand": ("gear",),
}
for _k in ("jacket", "sweater", "boots", "shoes", "trousers", "work_gloves"):
    ITEMS[_k]["wearable"] = True
