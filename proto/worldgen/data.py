"""Statische Tabellen fuer den Welt-Generator (Objekte, Loot, Raumausstattung)."""
from __future__ import annotations

# Raster: eine Kachel = TILE_M Meter. Alle Masse unten sind in METERN.
TILE_M = 0.25
SIZE_M = 200.0

# Weitere Masse in Metern (einzige Stelle; Umrechnung ueber generator.T()).
DIM = {
    "wall_ext": 0.5, "wall_int": 0.25,
    "door_front": 1.0, "door_int": (0.75, 1.0), "door_gate": 3.0, "door_garage": 2.5,
    "window": (1.0, 1.5),
    "main_asphalt": 7.0, "main_walk": 2.0, "side_asphalt": 5.5, "side_walk": 1.5,
    "turn_radius": 8.0, "turn_walk": 1.5,
    "fence": 0.25, "hedge": 0.5, "tree": 0.5, "path": 1.0, "fence_gap": 1.25,
    "flur_min": 1.5, "start_margin": 40.0,
    "figure": 0.5,
}

# Boden- und Strukturcodes (Index = Byte im Kachel-Layer).
GROUND = ["grass", "park_grass", "asphalt", "sidewalk", "path", "driveway", "lot", "floor",
          "canopy", "buffer", "carport"]
# "void" (Stockwerke, #83): Kachel einer Ebene ausserhalb des Gebaeude-Grundrisses (nicht begehbar)
STRUCT = ["", "wall", "door", "window", "fence", "hedge", "tree", "post", "void"]

# Objekttyp -> (breite_m, tiefe_m, blockiert, Standard-loot_tag)
OBJ = {
    "bed_double": (1.6, 2.0, True, None),
    "bed_single": (0.9, 2.0, True, None),
    "wardrobe": (1.5, 0.6, True, "wardrobe"),
    "nightstand": (0.4, 0.4, True, "nightstand"),
    "fridge": (0.6, 0.6, True, "fridge"),
    "kitchen_counter": (2.4, 0.6, True, "kitchen_cabinet"),
    "kitchen_cabinet": (1.2, 0.6, True, "kitchen_cabinet"),
    "kitchen_table": (1.2, 0.8, True, None),
    "toilet": (0.4, 0.7, True, None),
    "sink": (0.6, 0.5, True, None),
    "shower": (0.9, 0.9, True, None),
    "bathroom_cabinet": (0.6, 0.3, True, "bathroom_cabinet"),
    "sofa": (2.0, 0.9, True, None),
    "tv_stand": (1.2, 0.4, True, "tv_stand"),
    "living_room_shelf": (1.0, 0.4, True, "living_room_shelf"),
    "coffee_table": (1.0, 0.6, True, None),
    "hallway_cabinet": (1.0, 0.4, True, "hallway_cabinet"),
    "shelf": (4.0, 1.0, True, "supermarket_shelf"),
    "counter": (2.4, 0.8, True, "cash_register"),
    "cooler": (2.0, 0.8, True, "cooler"),
    "oven": (2.0, 0.9, True, "bakery_oven"),
    "storage_crate": (0.8, 0.8, True, "storage_crate"),
    "storage_rack": (2.0, 0.5, True, "storage_rack"),
    "workbench": (2.0, 0.8, True, "workbench"),
    "metal_rack": (3.0, 0.6, True, "metal_rack"),
    "high_rack": (3.0, 1.1, True, "pallet_rack"),
    "lathe": (2.4, 1.0, True, None),
    "tool_chest": (1.0, 0.6, True, "tool_chest"),
    "car_lift": (4.0, 2.5, True, None),
    "tire_rack": (3.0, 0.6, True, "tire_rack"),
    "assembly_line": (6.0, 1.0, True, None),
    "parts_bin_rack": (3.0, 1.1, True, "electronics_parts_bin"),
    "office_desk": (1.6, 0.8, True, "office_desk"),
    "office_cabinet": (0.8, 0.4, True, "office_cabinet"),
    "fuel_pump": (0.6, 1.2, True, None),
    "shed": (2.0, 2.5, True, "garden_shed"),
    "bench": (1.8, 0.5, True, None),
    "car": (1.8, 4.5, True, "car"),
    "remains": (0.5, 0.5, False, None),
    # Kinderzimmer (#82)
    "bed_kid": (0.8, 1.6, True, None),
    "kids_wardrobe": (1.0, 0.5, True, "kids_wardrobe"),
    "kids_desk": (1.0, 0.55, True, "kids_desk"),
    "desk_chair": (0.4, 0.4, False, None),
    "toy_chest": (0.7, 0.4, True, "toy_chest"),
    "kids_shelf": (0.8, 0.3, True, "kids_shelf"),
    "rug": (1.2, 0.9, False, None),
    # Stockwerke (#83): Treppe/Aufzug sind begehbar (Portale zwischen Ebenen), Keller-Einrichtung
    "stairs": (1.0, 2.0, False, None),
    "elevator": (1.5, 1.5, False, None),
    "cellar_shelf": (1.2, 0.4, True, "cellar_shelf"),
    "cellar_crate": (0.7, 0.7, True, "cellar_crate"),
    "tool_box": (0.6, 0.4, True, "tool_box"),
    "boiler": (0.7, 0.7, True, None),
    "washer": (0.6, 0.6, True, None),
    "storage_cage": (1.0, 1.5, True, "cellar_crate"),
    "mailboxes": (1.0, 0.3, True, None),
}

# loot_tag -> [(item, min, max)]
LOOT = {
    "kitchen_cabinet": [("canned_food", 1, 6), ("pasta", 1, 3), ("rice", 1, 2),
                        ("flour", 1, 2), ("cooking_oil", 1, 1), ("coffee", 1, 2)],
    "fridge": [("milk", 1, 2), ("butter", 1, 1), ("cheese", 1, 2), ("eggs", 1, 1)],
    "wardrobe": [("jacket", 1, 2), ("trousers", 1, 3), ("sweater", 1, 3), ("boots", 1, 1)],
    "nightstand": [("flashlight", 1, 1), ("book", 1, 2), ("batteries", 1, 4)],
    "bathroom_cabinet": [("bandages", 1, 3), ("painkillers", 1, 2), ("soap", 1, 3),
                         ("toothpaste", 1, 2)],
    "living_room_shelf": [("book", 2, 8), ("candle", 1, 3), ("board_game", 1, 1)],
    "tv_stand": [("remote_control", 1, 1), ("dvd", 1, 6), ("batteries", 1, 2)],
    "hallway_cabinet": [("shoes", 1, 3), ("umbrella", 1, 1), ("house_key", 1, 1)],
    "garden_shed": [("shovel", 1, 1), ("rope", 1, 2), ("fuel_canister", 1, 1), ("seeds", 1, 5)],
    "storage_crate": [("cardboard", 1, 5), ("packing_tape", 1, 2), ("tools_misc", 1, 3)],
    "storage_rack": [("cardboard", 1, 5), ("packing_tape", 1, 2), ("bottled_water", 1, 6)],
    "cash_register": [("coins", 5, 80), ("banknotes", 0, 20)],
    "cooler": [("milk", 1, 6), ("yoghurt", 1, 8), ("sausage", 1, 4)],
    "bakery_oven": [("bread", 0, 4), ("rolls", 0, 10)],
    "supermarket_shelf": [("canned_food", 3, 20), ("bottled_water", 2, 12), ("pasta", 2, 10),
                          ("rice", 2, 8), ("flour", 1, 6), ("batteries", 1, 10)],
    "bakery_shelf": [("bread", 1, 6), ("rolls", 2, 15), ("cake", 0, 3)],
    "pharmacy_shelf": [("painkillers", 1, 10), ("bandages", 2, 12), ("antibiotics", 0, 4),
                       ("disinfectant", 1, 5)],
    "electronics_shelf": [("batteries", 2, 20), ("cable", 1, 8), ("led_lamp", 1, 6),
                          ("radio", 0, 2), ("power_bank", 0, 3)],
    "hardware_shelf": [("screws", 5, 60), ("nails", 5, 60), ("rope", 1, 4), ("tape", 1, 5)],
    "kiosk_shelf": [("newspaper", 1, 6), ("chocolate", 1, 10), ("lighter", 1, 5)],
    "flower_shop_shelf": [("seeds", 2, 10), ("vase", 1, 4), ("potting_soil", 1, 3)],
    "gas_station_shelf": [("motor_oil", 1, 6), ("snacks", 2, 12), ("bottled_water", 1, 8),
                          ("road_map", 1, 3)],
    "workbench": [("hammer", 0, 1), ("screwdriver", 1, 3), ("pliers", 0, 2), ("bolts", 5, 50)],
    "metal_rack": [("steel_bar", 1, 10), ("sheet_metal", 1, 6), ("pipe", 1, 8)],
    "pallet_rack": [("pallet_goods", 1, 4), ("cardboard", 1, 8), ("packing_tape", 1, 3)],
    "tool_chest": [("wrench", 1, 4), ("socket_set", 0, 1), ("jack", 0, 1), ("motor_oil", 0, 3)],
    "tire_rack": [("tire", 1, 4), ("rim", 0, 2), ("valve", 2, 12)],
    "electronics_parts_bin": [("transistor", 20, 200), ("resistor", 50, 500),
                              ("capacitor", 20, 200), ("led", 10, 100),
                              ("ic_chip", 5, 50), ("relay", 2, 20)],
    "electronics_bench": [("solder", 1, 3), ("multimeter", 0, 1), ("resistor", 10, 80)],
    "car": [("jack", 0, 1), ("road_map", 0, 1), ("fuel_canister", 0, 1), ("blanket", 0, 1)],
    "office_desk": [("paper", 5, 80), ("pen", 1, 6), ("stapler", 0, 1)],
    "kids_wardrobe": [("jacket", 1, 2), ("trousers", 1, 3), ("sweater", 1, 2), ("shoes", 1, 1)],
    "kids_desk": [("paper", 3, 30), ("book", 1, 3)],
    "toy_chest": [("board_game", 1, 1), ("book", 1, 2), ("batteries", 1, 2)],
    "kids_shelf": [("book", 2, 6), ("board_game", 0, 1)],
    "office_cabinet": [("folders", 2, 15), ("paper", 10, 200), ("keys", 0, 4)],
}
# Die ersten N Eintraege sind immer enthalten (Demonstration Kleinteile).
ALWAYS = {"electronics_parts_bin": 2}

LOOSE = ["pen", "coin", "key", "newspaper", "lighter", "button", "photo"]

NAMES = {
    "house": "Einfamilienhaus", "supermarket": "Supermarkt", "bakery": "Baeckerei",
    "pharmacy": "Apotheke", "gas_station": "Tankstelle", "electronics_shop": "Elektrohandel",
    "kiosk": "Kiosk", "hardware": "Baumarkt", "flower_shop": "Blumenladen",
    "garage": "Garage",
    "electronics_factory": "Elektronikbetrieb", "metal_works": "Metallbau",
    "car_repair": "KFZ-Werkstatt", "warehouse": "Lager",
}

# Laden-Typ -> (Regal-loot_tag, Lager-loot_tag)
SHOP = {
    "supermarket": ("supermarket_shelf", "supermarket_stock"),
    "bakery": ("bakery_shelf", "bakery_stock"),
    "pharmacy": ("pharmacy_shelf", "pharmacy_stock"),
    "electronics_shop": ("electronics_shelf", "electronics_stock"),
    "hardware": ("hardware_shelf", "hardware_stock"),
    "kiosk": ("kiosk_shelf", "kiosk_stock"),
    "flower_shop": ("flower_shop_shelf", "flower_shop_stock"),
    "gas_station": ("gas_station_shelf", "gas_station_stock"),
}

# Raumtyp -> [(objekt, modus)]; Modus: "wall" (an der Wand), "free" (freistehend)
ROOM_FURN = {
    "schlafzimmer": [("bed_double", "wall"), ("wardrobe", "wall"), ("nightstand", "wall")],
    "schlafzimmer2": [("bed_single", "wall"), ("wardrobe", "wall"), ("nightstand", "wall")],
    "kinderzimmer": [("bed_kid", "wall"), ("kids_wardrobe", "wall"), ("kids_desk", "wall"),
                     ("desk_chair", "wall"), ("toy_chest", "wall"), ("kids_shelf", "wall"),
                     ("rug", "free")],
    "jugendzimmer": [("bed_single", "wall"), ("kids_wardrobe", "wall"), ("kids_desk", "wall"),
                     ("desk_chair", "wall"), ("kids_shelf", "wall"), ("toy_chest", "wall"),
                     ("rug", "free")],
    "arbeitszimmer": [("office_desk", "wall"), ("office_cabinet", "wall"),
                      ("living_room_shelf", "wall")],
    "kueche": [("kitchen_counter", "wall"), ("fridge", "wall"), ("kitchen_cabinet", "wall"),
               ("kitchen_table", "free")],
    "bad": [("shower", "wall"), ("toilet", "wall"), ("sink", "wall"),
            ("bathroom_cabinet", "wall")],
    "wohnzimmer": [("sofa", "wall"), ("tv_stand", "wall"), ("living_room_shelf", "wall"),
                   ("coffee_table", "free")],
    "flur": [("hallway_cabinet", "wall")],
    # Stockwerke (#83)
    "kellerflur": [],
    "abstellraum": [("cellar_crate", "wall"), ("cellar_shelf", "wall")],
    "vorratskeller": [("cellar_shelf", "wall"), ("cellar_shelf", "wall"),
                      ("cellar_crate", "free")],
    "heizungsraum": [("boiler", "wall"), ("tool_box", "wall")],
    "waschkueche": [("washer", "wall"), ("sink", "wall"), ("cellar_crate", "wall")],
    "werkstatt": [("workbench", "wall"), ("tool_box", "wall"), ("cellar_crate", "wall")],
    "kellerabteil": [("storage_cage", "wall")],
    "treppenhaus": [],
    "lagerraum": [("storage_crate", "free"), ("storage_rack", "wall")],
    "bueroetage": [("office_desk", "free"), ("office_cabinet", "wall")],
    "dachboden": [("cellar_crate", "wall")],
}

# Betrieb -> [(objekt, anzahl)] fuer die Halle (warehouse: Racks nach Flaeche)
IND = {
    "metal_works": [("workbench", 4), ("metal_rack", 3), ("lathe", 2), ("tool_chest", 2)],
    "car_repair": [("car_lift", 2), ("tool_chest", 3), ("tire_rack", 2), ("workbench", 2)],
    "electronics_factory": [("assembly_line", 2), ("parts_bin_rack", 5), ("workbench", 3),
                            ("high_rack", 2)],
    "warehouse": [("high_rack", 0), ("storage_crate", 4)],
}
