"""Erzeugt tools/objdb/schema.json (strict JSON Schema fuer Codex --output-schema) aus den Listen unten.

Aufruf: python -I tools/objdb/build_schema.py
Die Listen sind der Kanon: Elterntypen, Materialien, Orte, Treibstoffe und Zustandsvariablen kommen
von hier, nicht vom LLM. Neue Werte werden hier ergaenzt, nicht im Modell-Output erfunden.
"""
import json
from pathlib import Path

# Elterntyp -> Kategorie (max. 3 Ebenen: Kategorie > Elterntyp > Objekt)
PARENTS = {
    "kitchen_appliance": "kueche", "cookware": "kueche", "kitchen_utensil": "kueche", "tableware": "kueche",
    "food_canned": "lebensmittel", "food_dry": "lebensmittel", "food_fresh": "lebensmittel",
    "food_frozen": "lebensmittel", "beverage": "lebensmittel", "baby_food": "lebensmittel",
    "cleaning_agent": "haushalt", "cleaning_tool": "haushalt", "household_textile": "haushalt",
    "household_appliance": "haushalt", "storage_container": "haushalt",
    "hygiene_product": "hygiene", "medicine": "medizin", "medical_supply": "medizin",
    "hand_tool": "werkzeug", "power_tool": "werkzeug", "measuring_tool": "werkzeug", "tool_accessory": "werkzeug",
    "fastener": "bau", "building_material": "bau", "plumbing_part": "bau", "electrical_part": "bau",
    "garden_tool": "garten", "garden_supply": "garten", "plant_seed": "garten",
    "energy_source": "energie", "energy_storage": "energie", "energy_converter": "energie",
    "charger": "energie", "cable": "energie", "battery_cell": "energie", "heating_device": "energie",
    "fuel": "energie", "fuel_container": "energie",
    "lighting": "elektronik", "communication_device": "elektronik", "computer_device": "elektronik",
    "entertainment_device": "elektronik", "electronic_component": "elektronik",
    "vehicle": "fahrzeug", "vehicle_part": "fahrzeug", "bicycle_part": "fahrzeug",
    "furniture_seating": "moebel", "furniture_storage": "moebel", "furniture_table": "moebel", "bed": "moebel",
    "clothing": "kleidung", "footwear": "kleidung", "protective_gear": "kleidung",
    "office_supply": "buero", "document_media": "buero",
    "camping_gear": "camping", "water_supply": "camping", "safety_equipment": "camping",
    "sports_gear": "freizeit", "toy": "freizeit", "musical_instrument": "freizeit", "pet_supply": "freizeit",
    "misc": "sonstiges",
}
# Bedeutung je Elterntyp (geht in den Prompt, damit das Modell richtig zuordnet)
PARENT_DESC = {
    "kitchen_appliance": "elektrisches Kuechengeraet", "cookware": "Topf, Pfanne, Backform",
    "kitchen_utensil": "nicht-elektrisches Kuechenwerkzeug", "tableware": "Geschirr, Besteck, Glaeser",
    "food_canned": "Konserven", "food_dry": "trockene Vorraete (Nudeln, Mehl, Reis)",
    "food_fresh": "frische, schnell verderbliche Lebensmittel", "food_frozen": "Tiefkuehlware",
    "beverage": "Getraenke", "baby_food": "Babynahrung",
    "cleaning_agent": "Putz- und Waschmittel", "cleaning_tool": "Besen, Eimer, Lappen",
    "household_textile": "Handtuch, Decke, Bettwaesche", "household_appliance": "elektrisches Haushaltsgeraet ausserhalb der Kueche",
    "storage_container": "Kiste, Dose, Kanister fuer Wasser/Vorraete", "hygiene_product": "Koerperpflege",
    "medicine": "Arzneimittel", "medical_supply": "Verbandsmaterial, medizinische Hilfsmittel",
    "hand_tool": "Werkzeug ohne Motor", "power_tool": "Elektrowerkzeug", "measuring_tool": "Messgeraet",
    "tool_accessory": "Bit, Saegeblatt, Trennscheibe", "fastener": "Schraube, Nagel, Duebel, Kabelbinder",
    "building_material": "Holz, Platten, Zement, Folie", "plumbing_part": "Rohr, Schlauch, Ventil",
    "electrical_part": "Installationsmaterial: Schalter, Steckdose, Sicherung, Leitung im Haus",
    "garden_tool": "Spaten, Rechen, Rasenmaeher", "garden_supply": "Duenger, Erde, Giesskanne",
    "plant_seed": "Saatgut, Pflanzen", "energy_source": "erzeugt Strom (Solarmodul, Generator)",
    "energy_storage": "speichert Strom (Heimspeicher, Powerbank)",
    "energy_converter": "wandelt Strom um (Wechselrichter, Netzteil, Spannungswandler)",
    "charger": "laedt Akkus oder Fahrzeuge (Ladegeraet, Wallbox)", "cable": "Kabel, Verlaengerung, Adapter",
    "battery_cell": "Batterie/Akku als Einzelteil (AA, Starterbatterie)", "heating_device": "Ofen, Heizer, Kocher",
    "fuel": "Brennstoff selbst (Benzin, Holz, Gas)", "fuel_container": "leerer Kanister, Gasflasche als Behaelter",
    "lighting": "Lampe, Taschenlampe, Kerze", "communication_device": "Telefon, Funkgeraet, Radio",
    "computer_device": "Computer, Router, Tablet", "entertainment_device": "TV, Konsole, Lautsprecher",
    "electronic_component": "Bauteil, Platine, Sensor", "vehicle": "Fahrzeug (Auto, Fahrrad, Anhaenger)",
    "vehicle_part": "Autoteil", "bicycle_part": "Fahrradteil", "furniture_seating": "Stuhl, Sofa",
    "furniture_storage": "Schrank, Regal, Kommode", "furniture_table": "Tisch", "bed": "Bett, Matratze",
    "clothing": "Kleidung", "footwear": "Schuhe", "protective_gear": "Schutzkleidung, Handschuhe, Maske",
    "office_supply": "Buerobedarf", "document_media": "Buch, Karte, Anleitung",
    "camping_gear": "Zelt, Schlafsack, Rucksack", "water_supply": "Wasser sammeln, filtern, lagern",
    "safety_equipment": "Feuerloescher, Rauchmelder", "sports_gear": "Sportgeraet", "toy": "Spielzeug",
    "musical_instrument": "Instrument", "pet_supply": "Tierbedarf", "misc": "nur wenn nichts passt",
}
assert set(PARENT_DESC) == set(PARENTS)
# Kanonische Faehigkeiten (Affordances). Aktionen fordern diese Verben, nicht bestimmte Objekte.
VERBS = [
    # Werkzeug / Bearbeitung
    "cut", "saw", "drill", "screw", "hammer", "pry", "grind", "weld", "solder", "glue", "sew", "tie",
    "fasten", "seal", "lift", "climb", "dig", "chop", "repair", "sharpen", "paint", "open",
    # Messen / Erkennen
    "measure_length", "measure_electric", "measure_temperature", "detect_hazard", "navigate",
    # Garten / Landwirtschaft
    "rake", "mow", "grow_plants", "water_plants", "fertilize", "fish",
    # Wasser
    "contain_liquid", "pump_liquid", "filter_water", "purify_water", "boil_water",
    # Kueche / Essen
    "heat", "cook", "bake", "cool", "freeze", "preserve_food", "mill", "eat", "drink", "feed_baby", "feed_pet",
    # Medizin / Hygiene
    "heal_wound", "relieve_pain", "treat_illness", "disinfect", "clean", "wash_body", "wash_laundry", "iron",
    # Schutz / Koerper
    "wear", "protect_body", "warm_body", "insulate", "cover", "shelter", "shade", "sleep_on", "sit_on",
    # Lagern / Transport
    "store_items", "carry_items", "transport", "tow", "lock", "float",
    # Energie
    "generate_power", "store_energy", "convert_power", "charge_device", "supply_power", "conduct_power",
    "ignite", "focus_light", "burn_fuel", "extinguish_fire",
    # Licht / Information
    "illuminate", "signal", "communicate", "receive_radio", "transmit_radio", "compute", "store_data",
    "inform", "write", "entertain", "play", "exercise",
]
assert len(VERBS) == len(set(VERBS))

# Zielmengen je Elterntyp fuer den grossen Lauf (Gewichtung: Ueberlebenswichtiges und Haeufiges mehr)
TARGETS = {
    "kitchen_appliance": 250, "cookware": 150, "kitchen_utensil": 300, "tableware": 150, "food_canned": 300,
    "food_dry": 450, "food_fresh": 400, "food_frozen": 200, "beverage": 300, "baby_food": 60,
    "cleaning_agent": 200, "cleaning_tool": 150, "household_textile": 200, "household_appliance": 150,
    "storage_container": 200, "hygiene_product": 350, "medicine": 400, "medical_supply": 250,
    "hand_tool": 450, "power_tool": 200, "measuring_tool": 120, "tool_accessory": 300, "fastener": 300,
    "building_material": 350, "plumbing_part": 250, "electrical_part": 300, "garden_tool": 150,
    "garden_supply": 150, "plant_seed": 200, "energy_source": 60, "energy_storage": 80, "energy_converter": 80,
    "charger": 60, "cable": 150, "battery_cell": 80, "heating_device": 100, "fuel": 60, "fuel_container": 40,
    "lighting": 150, "communication_device": 80, "computer_device": 150, "entertainment_device": 120,
    "electronic_component": 300, "vehicle": 80, "vehicle_part": 350, "bicycle_part": 120,
    "furniture_seating": 100, "furniture_storage": 120, "furniture_table": 60, "bed": 50, "clothing": 400,
    "footwear": 100, "protective_gear": 120, "office_supply": 250, "document_media": 200, "camping_gear": 200,
    "water_supply": 80, "safety_equipment": 80, "sports_gear": 200, "toy": 250, "musical_instrument": 60,
    "pet_supply": 120, "misc": 150,
}
assert set(TARGETS) == set(PARENTS)

MATERIALS = ["steel", "aluminium", "copper", "plastic", "glass", "wood", "ceramic", "paper", "textile", "rubber",
             "lithium_cells", "lead_acid", "silicon", "electronics", "food", "liquid", "stone", "leather"]
LOCATIONS = ["home_kitchen", "home_living", "home_bedroom", "home_kids_room", "home_bathroom", "home_office",
             "home_cellar", "home_garage", "home_garden", "home_roof", "supermarket", "bakery", "pharmacy",
             "gas_station", "electronics_shop", "kiosk", "hardware", "flower_shop", "electronics_factory",
             "metal_works", "car_repair", "warehouse", "office", "school", "farm", "clinic",
             # #86: Fundorte fuer OSM-Laeden/Einrichtungen, die sich im Inventar deutlich vom
             # naechstgelegenen Ort unterscheiden (Fleisch/Kuehlware, Getraenkekisten, Fahrrad-
             # teile, Gastronomie-Vorraete, Arzneien/Verbandszeug in Praxen). Nur ``found_in``-
             # Nachlauf noetig, nicht ausgefuehrt.
             "butcher", "beverage_store", "bicycle_shop", "restaurant", "doctors_office"]
FUELS = ["gasoline", "diesel", "propane_butane", "kerosene", "ethanol", "wood", "charcoal", "pellets",
         "heating_oil", "natural_gas"]
STATE = ["charge", "fuel_level", "fill_level", "wear", "freshness", "on_off", "temperature", "open_closed",
         "assembled"]
PER = ["use", "hour", "day"]


def nullable(obj):
    return {"anyOf": [{"type": "null"}, obj]}


def strict(props, desc=None):
    o = {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}
    if desc:
        o["description"] = desc
    return o


NUM, STR, BOOL = {"type": "number"}, {"type": "string"}, {"type": "boolean"}

item = strict({
    "id": {"type": "string", "description": "snake_case, englisch, eindeutig, generisch (keine Marke)"},
    "name_de": STR,
    "parent": {"type": "string", "enum": list(PARENTS)},
    "size_m": strict({"w": NUM, "d": NUM, "h": NUM}),
    "mass_kg": NUM,
    "placement": {"type": "string", "enum": ["container", "placed", "fixed"],
                  "description": "container = klein, liegt in Behaeltern (kein Rasterplatz); placed = steht frei auf "
                                 "dem 0,25-m-Raster; fixed = fest installiert (Wand, Dach, Leitung)"},
    "stackable": {"type": "boolean", "description": "fungibel als Mengenstapel (Schrauben, Konserven)"},
    "materials": {"type": "array", "items": strict({
        "material": {"type": "string", "enum": MATERIALS},
        "share": {"type": "number", "description": "Massenanteil 0..1, Summe ~1"}})},
    "electrical": nullable(strict({
        "role": {"type": "string", "enum": ["consumer", "source", "storage", "converter", "charger"]},
        "power_w": {"type": "number", "description": "Nenn-Leistungsaufnahme bzw. -abgabe"},
        "battery_wh": {"type": "number", "description": "0 wenn kein Akku/keine Batterie"},
        "voltage_v": NUM,
        "mains": {"type": "boolean", "description": "braucht/nutzt 230-V-Netz"}})),
    "fuel": nullable(strict({
        "role": {"type": "string", "enum": ["burns", "is_fuel"],
                 "description": "burns = verbraucht Brennstoff (Aggregat, Kocher, Ofen); is_fuel = ist selbst Brennstoff"},
        "fuel_type": {"type": "string", "enum": FUELS},
        "capacity": {"type": "number", "description": "Tank-/Fuellmenge in unit (bei is_fuel: enthaltene Menge)"},
        "unit": {"type": "string", "enum": ["l", "kg"]},
        "consumption_per_h": {"type": "number", "description": "Verbrauch in unit pro Stunde bei Nennlast; 0 bei is_fuel"}},
        "Nur bei Brennstoff-Verbrauchern oder Brennstoffen, sonst null")),
    "container": nullable(strict({"volume_l": NUM, "watertight": BOOL})),
    "food": nullable(strict({"kcal": NUM, "water_l": NUM, "shelf_life_days": NUM, "needs_cooking": BOOL})),
    "consumes": {"type": "array", "description": "Verbrauchsmaterial/Verschleissteile, die das Objekt zum Betrieb braucht",
                 "items": strict({
                     "item": {"type": "string", "description": "snake_case-ID des Verbrauchsmaterials (generisch)"},
                     "amount": {"type": "number", "description": "Menge des Verbrauchsmaterials (Stueck oder Anteil)"},
                     "per": {"type": "string", "enum": PER}})},
    "state": {"type": "array", "description": "Zustandsvariablen, die das Objekt im Spiel braucht",
              "items": {"type": "string", "enum": STATE}},
    "affordances": {"type": "array", "description": "Was das Objekt kann, Staerke 0..1",
                    "items": strict({"verb": {"type": "string", "enum": VERBS}, "strength": NUM})},
    "found_in": {"type": "array", "description": "Wo man es findet",
                 "items": strict({
                     "location": {"type": "string", "enum": LOCATIONS},
                     "count_per_location": {"type": "number",
                                            "description": "durchschnittliche STUECKZAHL an EINEM solchen Ort (Mittel ueber "
                                                           "alle Orte dieses Typs, auch Bruchteile: 0,1 = jeder zehnte hat eins)"}})},
    "lifetime_years": NUM,
    "notes_de": {"type": "string", "description": "max. 1 Satz, Besonderheit fuer das Ueberleben"},
})

schema = strict({"objects": {"type": "array", "items": item}})

if __name__ == "__main__":
    out = Path(__file__).with_name("schema.json")
    out.write_text(json.dumps(schema, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(VERBS)} Verben, Ziel {sum(TARGETS.values())} Objekte, {len(PARENTS)} Elterntypen, {len(MATERIALS)} Materialien, {len(LOCATIONS)} Orte -> {out}")
