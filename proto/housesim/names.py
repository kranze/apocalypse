"""Deutsche Bezeichnungen und Anzeige-Helfer (aus intent.py/play.py herausgeloest, damit
effects/sources sie ohne Importzyklus nutzen koennen)."""
from __future__ import annotations

DE_ITEM = {
    "canned_food": "Konserven/Dosen", "pasta": "Nudeln", "rice": "Reis", "flour": "Mehl",
    "cooking_oil": "Speiseoel", "coffee": "Kaffee", "milk": "Milch", "butter": "Butter",
    "cheese": "Kaese", "eggs": "Eier", "yoghurt": "Joghurt", "sausage": "Wurst",
    "bread": "Brot", "rolls": "Broetchen", "cake": "Kuchen", "chocolate": "Schokolade",
    "snacks": "Snacks", "bottled_water": "Wasserflasche (voll)",
    "tap_water_bottle": "Flasche mit Leitungswasser", "empty_bottle": "leere Flasche",
    "bandages": "Verband/Bandagen", "painkillers": "Schmerztabletten",
    "antibiotics": "Antibiotika", "disinfectant": "Desinfektionsmittel", "hammer": "Hammer",
    "screwdriver": "Schraubenzieher", "wrench": "Schraubenschluessel", "shovel": "Schaufel",
    "axe": "Axt", "crowbar": "Brecheisen/Brechstange", "bolt_cutter": "Bolzenschneider",
    "backpack": "Rucksack", "camping_stove": "Campingkocher", "gas_cartridge": "Gaskartusche",
    "rope": "Seil", "fuel_canister": "Benzinkanister", "flashlight": "Taschenlampe",
    "batteries": "Batterien", "candle": "Kerze", "house_key": "Hausschluessel",
    "cellar_key": "Kellerschluessel", "jacket": "Jacke", "trousers": "Hose",
    "sweater": "Pullover", "boots": "Stiefel", "shoes": "Schuhe", "umbrella": "Regenschirm",
    "book": "Buch", "dvd": "DVD", "board_game": "Brettspiel", "remote_control": "Fernbedienung",
    "soap": "Seife", "toothpaste": "Zahnpasta", "coins": "Muenzen", "banknotes": "Geldscheine",
    "cardboard": "Pappe", "newspaper": "Zeitung", "paper": "Papier",
    "tap_water": "Leitungswasser (nur am Hahn)",
    "phone": "Handy", "key_ring": "Schluesselbund", "wallet": "Geldbeutel",
    "clothes": "Kleidung (getragen)",
}
DE_OTYPE = {
    "fridge": "Kuehlschrank", "kitchen_cabinet": "Kuechenschrank", "kitchen_counter":
    "Arbeitsplatte/Kuechenzeile", "wardrobe": "Kleiderschrank", "nightstand": "Nachttisch",
    "bathroom_cabinet": "Badschrank", "living_room_shelf": "Wohnzimmerregal",
    "tv_stand": "Fernsehschrank", "hallway_cabinet": "Flurschrank",
    "cellar_shelf": "Kellerregal", "cellar_crate": "Kiste", "tool_box": "Werkzeugkasten",
    "garage_shelf": "Garagenregal", "workbench": "Werkbank", "tool_chest": "Werkzeugtruhe",
}




_UMLAUT = [("Schluessel", "Schlüssel"), ("schluessel", "schlüssel"), ("Kaese", "Käse"),
           ("Broetchen", "Brötchen"), ("Speiseoel", "Speiseöl"), ("Muenzen", "Münzen"),
           ("Kuehlschrank", "Kühlschrank"), ("Kueche", "Küche"), ("Kuechen", "Küchen"),
           ("Kuechen", "Küchen"), ("Tuer", "Tür"), ("tuer", "tür"), ("Gepaeck", "Gepäck"),
           ("Behaelter", "Behälter"), ("Baeder", "Bäder"), ("Waesche", "Wäsche"),
           ("Pluenderung", "Plünderung"), ("muede", "müde"), ("Muede", "Müde"),
           ("Strasse", "Straße"), ("fuellen", "füllen"), ("oeffnen", "öffnen"),
           ("Schraubenschluessel", "Schraubenschlüssel"), ("Brecheisen", "Brecheisen"),
           ("Rolltor", "Rolltor"), ("Gegenstaende", "Gegenstände")]


def de_text(s):
    for a, b in _UMLAUT:
        s = s.replace(a, b)
    return s



def stage(v, words):
    for lim, w in words:
        if v > lim:
            return w
    return words[-1][1]


HUNGER = [(0.7, "satt"), (0.5, "leicht hungrig"), (0.3, "hungrig"), (0.15, "sehr hungrig"),
          (-1, "ausgehungert")]
THIRST = [(0.7, "kein Durst"), (0.5, "leicht durstig"), (0.3, "durstig"), (0.15, "sehr durstig"),
          (-1, "am Verdursten")]
SLEEPY = [(0.7, "wach"), (0.5, "leicht müde"), (0.3, "müde"), (0.15, "erschöpft"),
          (-1, "am Ende")]




def de(item):
    return de_text(DE_ITEM.get(item, item))
