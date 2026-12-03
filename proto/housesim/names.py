"""Deutsche Bezeichnungen und Anzeige-Helfer (aus intent.py/play.py herausgeloest, damit
effects/sources sie ohne Importzyklus nutzen koennen)."""
from __future__ import annotations

DE_ITEM = {
    "pet_food": "Tierfutter", "canned_food": "Konserven/Dosen", "pasta": "Nudeln", "rice": "Reis", "flour": "Mehl",
    "cooking_oil": "Speiseoel", "coffee": "Kaffee", "milk": "Milch", "butter": "Butter",
    "cheese": "Kaese", "eggs": "Eier", "yoghurt": "Joghurt", "sausage": "Wurst",
    "bread": "Brot", "rolls": "Broetchen", "cake": "Kuchen", "chocolate": "Schokolade",
    "snacks": "Snacks", "bottled_water": "Wasserflasche (voll)",
    "tap_water_bottle": "Flasche mit Leitungswasser", "empty_bottle": "leere Flasche",
    "water_good": "Flasche mit klarem Quellwasser", "water_murky": "Flasche mit trübem Wasser",
    "water_foul": "Flasche mit fauligem Wasser", "water_filtered": "Flasche mit gefiltertem Wasser",
    "water_boiled": "Flasche mit abgekochtem Wasser",
    "water_purified": "Flasche mit entkeimtem Wasser", "water_filter": "Wasserfilter",
    "purification_tablets": "Entkeimungstabletten", "hydrant_key": "Hydrantenschlüssel",
    "standpipe": "Standrohr", "solar_inverter": "Inselfähiger Solar-Wechselrichter",
    "transfer_switch": "Notstrom-Umschalter",
    "bandages": "Verband/Bandagen", "painkillers": "Schmerztabletten",
    "antibiotics": "Antibiotika", "disinfectant": "Desinfektionsmittel", "hammer": "Hammer",
    "screwdriver": "Schraubenzieher", "wrench": "Schraubenschluessel", "shovel": "Schaufel",
    "axe": "Axt", "crowbar": "Brecheisen/Brechstange", "bolt_cutter": "Bolzenschneider",
    "backpack": "Rucksack", "camping_stove": "Campingkocher", "gas_cartridge": "Gaskartusche",
    "rope": "Seil", "fuel_canister": "Kanister (Benzin)", "flashlight": "Taschenlampe",
    "batteries": "Batterien", "candle": "Kerze", "house_key": "Hausschluessel",
    "cellar_key": "Kellerschluessel", "jacket": "Jacke", "trousers": "Hose",
    "sweater": "Pullover", "boots": "Stiefel", "shoes": "Schuhe", "umbrella": "Regenschirm",
    "book": "Buch", "dvd": "DVD", "board_game": "Brettspiel", "remote_control": "Fernbedienung",
    "soap": "Seife", "toothpaste": "Zahnpasta", "coins": "Muenzen", "banknotes": "Geldscheine",
    "cardboard": "Pappe", "newspaper": "Zeitung", "paper": "Papier",
    "tap_water": "Leitungswasser (nur am Hahn)",
    "phone": "Handy", "key_ring": "Schluesselbund", "wallet": "Geldbeutel",
    "clothes": "Kleidung (getragen)",
    "pliers": "Zange", "work_gloves": "Arbeitshandschuhe", "face_mask": "Atemschutzmaske", "first_aid_kit": "Erste-Hilfe-Set",
    "lighter": "Feuerzeug", "blanket": "Decke", "bed_sheet": "Bettlaken",
    "shopping_cart": "Einkaufswagen",
    "warning_triangle": "Warndreieck", "safety_vest": "Warnweste", "sunglasses": "Sonnenbrille",
    "parking_disc": "Parkscheibe", "phone_cable": "Handy-Ladekabel",
    "charging_cable": "Ladekabel (Typ 2)", "car_key": "Autoschluessel",
}
DE_OTYPE = {
    "fridge": "Kuehlschrank", "kitchen_cabinet": "Kuechenschrank", "kitchen_counter":
    "Arbeitsplatte/Kuechenzeile", "wardrobe": "Kleiderschrank", "nightstand": "Nachttisch",
    "bathroom_cabinet": "Badschrank", "living_room_shelf": "Wohnzimmerregal",
    "tv_stand": "Fernsehschrank", "hallway_cabinet": "Flurschrank",
    "cellar_shelf": "Kellerregal", "cellar_crate": "Kiste", "tool_box": "Werkzeugkasten",
    "garage_shelf": "Garagenregal", "workbench": "Werkbank", "tool_chest": "Werkzeugtruhe",
    "cart_park": "Einkaufswagen-Stellplatz", "supermarket_shelf": "Warenregal",
    "cooler": "Kühltheke", "cash_register": "Kasse", "pharmacy_shelf": "Medikamentenregal",
    "storage_crate": "Lagerkiste", "storage_rack": "Lagerregal", "kiosk_shelf": "Regal",
    "bakery_shelf": "Backwarenregal", "bakery_oven": "Backofen",
    "gas_station_shelf": "Regal", "car": "Auto", "car_electric": "E-Auto", "van": "Transporter",
    "truck": "Lkw", "tractor": "Traktor", "farm_trailer": "Anhänger", "excavator": "Bagger",
    "wheel_loader": "Radlader", "motorcycle": "Motorrad", "bicycle": "Fahrrad", "counter": "Theke", "high_rack": "Hochregal",
    "metal_rack": "Metallregal", "office_cabinet": "Büroschrank", "office_desk": "Schreibtisch",
    "oven": "Backofen", "parts_bin_rack": "Sortimentsregal", "shed": "Schuppen",
    "shelf": "Regal", "tire_rack": "Reifenregal",
    "kids_wardrobe": "Kinderkleiderschrank", "kids_desk": "Kinderschreibtisch",
    "toy_chest": "Spielzeugkiste", "kids_shelf": "Kinderregal",
}
# Regale/Theken anhand des Loot-Tags genauer benennen (sonst gilt DE_OTYPE)
DE_TAG = {"supermarket_shelf": "Warenregal", "pharmacy_shelf": "Medikamentenregal",
          "bakery_shelf": "Backwarenregal", "kiosk_shelf": "Kioskregal",
          "gas_station_shelf": "Tankstellenregal", "electronics_shelf": "Elektronikregal",
          "flower_shop_shelf": "Blumenregal", "hardware_shelf": "Werkzeugregal",
          "cash_register": "Kasse", "bakery_oven": "Backofen"}


def container_label(otype, tag=""):
    """Anzeigename eines Behaelters (Typ, bei Regalen/Theken genauer nach Loot-Tag)."""
    return de_text(DE_TAG.get(tag) or DE_OTYPE.get(otype, otype.replace("_", " ")))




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




def _db_name(item):
    """Anzeigename aus der Objekt-DB (#74) oder None."""
    if not isinstance(item, str) or "_" not in item and len(item) < 3:
        return None
    try:
        from . import catalog as CAT
        return CAT.name_de(item)
    except (OSError, ValueError, KeyError):
        return None


def de(item):
    n = DE_ITEM.get(item)
    if n is None:
        n = _db_name(item) or item
    return de_text(n)


# ------------------------------------------------------------------ Keine internen IDs im Text (#63)
import re as _re   # noqa: E402

_ID_RE = _re.compile(r"\b(?:o\d+|r\d+|cel\d+|gar\d+|cart_[a-z]+|lock:[a-z0-9_]+|corpse:\d+|"
                     r"door:[\w|]+|window:[\w]+)\b")


def scrub(text, world=None):
    """Letzte Verteidigungslinie: ersetzt interne IDs (Katalog-, Behaelter-, Knoten-, Schloss-IDs)
    in spielersichtbaren Texten durch Anzeigenamen. Unbekannte ID-artige Tokens (``o323``,
    ``r91``, ``snake_case``-Katalogwoerter) werden durch neutrale Woerter ersetzt, nie angezeigt."""
    if not text:
        return text
    from .world import LOCKS   # lazy (Importzyklus)

    def repl(m):
        tok = m.group(0)
        if tok.startswith("lock:"):
            tok = tok[5:]
        if tok in DE_ITEM or _db_name(tok):
            return de(tok)
        if tok in DE_OTYPE:
            return de_text(DE_OTYPE[tok])
        if tok in LOCKS:
            return de_text(LOCKS[tok]["name"])
        if world is not None:
            if tok in world.containers:
                return de_text(world.container_name(tok))
            if tok in world.nodes:
                return de_text(world.nodes[tok].name)
        return "das"
    out = _re.sub(r"\b[a-z]+(?:_[a-z0-9]+)+\b|" + _ID_RE.pattern, repl, text)
    return out
