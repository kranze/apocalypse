"""Typ-Zuordnung der OSM-Gebaeude (#81).

Ergebnis je Gebaeude: ``{"type", "template", "name", "reason"}`` mit ``type`` aus dem Vokabular des
Generators (``house``, ``garage``, Laeden, Betriebe) plus ``public`` (oeffentlich) und den
Nicht-Rahmen-Typen ``carport`` (offen) und ``solid`` (massiv, ohne Innenraum). Reihenfolge:
Tags -> POI im Gebaeude -> Flaeche + Landnutzung (Rueckfall). Unbekannte Tag-Werte werden
gezaehlt (``unknown``), nie geraten und verschwiegen."""
from __future__ import annotations

from collections import Counter

from ..data import NAMES

# building=* -> Grundtyp
GARAGE_TAGS = {"garage", "garages"}
OPEN_TAGS = {"carport", "roof", "canopy", "stable_open"}
# Nicht betretbar (Behaelter/Bauwerke ohne Innenraum): bleiben massiv, werden als Dach gezeichnet
SOLID_TAGS = {"silo", "tank", "storage_tank", "digester", "bridge"}
# Kleine Nebengebaeude: bekommen einen einzigen offenen Raum (Schuppen, #84)
SHED_TAGS = {"shed", "hut", "cabin", "greenhouse", "service", "farm_auxiliary", "container",
             "transformer_tower", "bunker", "ruins", "toilets", "gatehouse", "construction",
             "static_caravan", "kiosk_hut"}
HOUSE_TAGS = {"house", "detached", "semidetached_house", "terrace", "residential", "apartments",
              "bungalow", "dormitory", "villa", "farm", "duplex", "townhouse"}
APARTMENT_TAGS = {"apartments", "dormitory"}
TERRACE_TAGS = {"terrace", "semidetached_house", "duplex", "townhouse"}
PUBLIC_TAGS = {"school", "kindergarten", "church", "chapel", "cathedral", "mosque", "synagogue",
               "temple", "hospital", "civic", "public", "government", "university", "college",
               "fire_station", "train_station", "transportation", "hotel", "office",
               "sports_hall", "sports_centre", "grandstand", "stadium", "museum", "theatre",
               "riding_hall", "community_centre", "clinic", "religious", "parking"}
INDUSTRIAL_TAGS = {"industrial", "warehouse", "factory", "manufacture", "hangar", "workshop",
                   "depot", "storage"}
SHOP_BUILDING_TAGS = {"retail", "supermarket", "commercial", "kiosk", "shop", "mall"}

# shop=* / amenity=* -> Laden-Typ des Generators
SHOP_TYPES = {
    "supermarket": "supermarket", "department_store": "supermarket", "mall": "supermarket",
    "convenience": "kiosk", "kiosk": "kiosk", "newsagent": "kiosk", "tobacco": "kiosk",
    "chemist": "pharmacy", "pharmacy": "pharmacy", "bakery": "bakery", "pastry": "bakery",
    "florist": "flower_shop", "garden_centre": "flower_shop",
    "electronics": "electronics_shop", "computer": "electronics_shop",
    "mobile_phone": "electronics_shop", "appliance": "electronics_shop",
    "doityourself": "hardware", "hardware": "hardware", "trade": "hardware",
    "fuel": "gas_station", "car_repair": "car_repair", "car": "car_repair",
    "car_parts": "car_repair", "tyres": "car_repair", "motorcycle": "car_repair",
    "butcher": "bakery", "greengrocer": "bakery", "beverages": "kiosk", "alcohol": "kiosk",
    "bicycle": "hardware", "hairdresser": "kiosk",
}
# craft=* -> Betrieb (vorhandene Hallen-Builder; Werkzeug/Werkbank je Typ)
CRAFT_TYPES = {
    "carpenter": "metal_works", "joiner": "metal_works", "cabinet_maker": "metal_works",
    "electrician": "metal_works", "locksmith": "metal_works", "metal_construction": "metal_works",
    "blacksmith": "metal_works", "welder": "metal_works", "plumber": "metal_works",
    "hvac": "metal_works", "roofer": "metal_works", "tinsmith": "metal_works",
    "car_repair": "car_repair", "electronics_repair": "electronics_shop",
}
OFFICE_TYPE = "public"      # office=*: Buerohalle (Objekt-DB: ``office``)
# Spiel-Typ -> Fundort der Objekt-DB (``found_in.location``); neue Orte: tools/objdb/build_schema.py
LOCATION_OF_TYPE = {
    "supermarket": "supermarket", "bakery": "bakery", "pharmacy": "pharmacy",
    "gas_station": "gas_station", "electronics_shop": "electronics_shop", "kiosk": "kiosk",
    "hardware": "hardware", "flower_shop": "flower_shop", "metal_works": "metal_works",
    "car_repair": "car_repair", "warehouse": "warehouse",
    "electronics_factory": "electronics_factory", "public": "office",
}
# Feinere Fundorte je OSM-Wert (ueberschreiben ``LOCATION_OF_TYPE``)
LOCATION_OF_OSM = {
    ("shop", "butcher"): "butcher", ("shop", "beverages"): "beverage_store",
    ("shop", "alcohol"): "beverage_store", ("shop", "bicycle"): "bicycle_shop",
    ("amenity", "restaurant"): "restaurant", ("amenity", "cafe"): "restaurant",
    ("amenity", "fast_food"): "restaurant", ("amenity", "bar"): "restaurant",
    ("amenity", "doctors"): "doctors_office", ("amenity", "dentist"): "doctors_office",
    ("amenity", "veterinary"): "doctors_office",
    ("amenity", "clinic"): "clinic", ("amenity", "hospital"): "clinic",
    ("amenity", "school"): "school", ("amenity", "kindergarten"): "school",
}
KNOWN_OTHER_SHOPS = {"clothes", "shoes", "hairdresser", "kitchen", "baby_goods", "beauty",
                     "bicycle", "books", "furniture", "gift", "jewelry", "optician", "toys",
                     "variety_store", "second_hand", "sports", "stationery", "pet", "butcher",
                     "greengrocer", "alcohol", "beverages", "interior_decoration", "carpet",
                     "fabric", "frame", "hearing_aids", "massage", "tattoo", "travel_agency",
                     "ticket", "laundry", "dry_cleaning", "copyshop", "photo", "art", "music"}
OTHER_AMENITY_SHOP = {"pharmacy": "pharmacy", "fuel": "gas_station", "bank": "kiosk",
                      "restaurant": "kiosk", "cafe": "bakery", "fast_food": "kiosk",
                      "post_office": "kiosk", "music_school": "public", "school": "public",
                      "kindergarten": "public", "place_of_worship": "public",
                      "doctors": "public", "dentist": "public", "hospital": "public",
                      "community_centre": "public", "townhall": "public", "clinic": "public",
                      "veterinary": "public", "library": "public", "fire_station": "public",
                      "police": "public", "bar": "kiosk", "pub": "kiosk"}

NAMES_OSM = dict(NAMES)
NAMES_OSM.update({
    "house": "Wohnhaus", "public": "Oeffentliches Gebaeude", "shop": "Laden",
    "mfh": "Mehrfamilienhaus", "terrace": "Reihenhaus",
})
MIN_HOUSE_AREA = 28.0
MIN_HOUSE_SIDE = 5.0
MIN_GARAGE_AREA = 8.0
MIN_GARAGE_SIDE = 2.4
MIN_SHOP_AREA = 20.0
MIN_SHOP_SIDE = 4.0
MIN_HALL_AREA = 30.0
MIN_HALL_SIDE = 4.5
MIN_SHED_AREA = 3.0          # darunter bleibt es massiv (Dach)
MIN_SHED_SIDE = 1.7


def house_template(tags, area, short_side, levels):
    b = tags.get("building", "")
    if b in APARTMENT_TAGS or (levels or 0) >= 3 or area > 260:
        return "mfh"
    if b in TERRACE_TAGS or (short_side <= 8.0 and area < 130):
        return "dhh"
    return "efh_large" if area >= 130 else "efh_small"


def parse_levels(tags):
    for k in ("building:levels", "levels"):
        v = tags.get(k)
        if v:
            try:
                return max(1, int(float(str(v).split(";")[0].replace(",", "."))))
            except ValueError:
                return None
    return None


def parse_height(tags):
    """OSM ``height`` (Meter, auch ``12 m`` / ``12,5``) -> float oder None; nur plausible Werte (1..300 m)."""
    v = tags.get("height")
    if not v:
        return None
    try:
        h = float(str(v).split(";")[0].replace(",", ".").replace("m", "").strip())
    except ValueError:
        return None
    return h if 1.0 <= h <= 300.0 else None


def poi_type(tags):
    """Typ eines POI (shop/amenity) oder None; zweiter Wert: unbekannter Tag-Wert."""
    s = tags.get("shop")
    if s:
        if s in SHOP_TYPES:
            return SHOP_TYPES[s], None
        return "kiosk", (None if s in KNOWN_OTHER_SHOPS else f"shop={s}")
    a = tags.get("amenity")
    if a in OTHER_AMENITY_SHOP:
        return OTHER_AMENITY_SHOP[a], None
    c = tags.get("craft")
    if c:
        return CRAFT_TYPES.get(c, "metal_works"), None
    if tags.get("office"):
        return OFFICE_TYPE, None
    return None, None


def poi_location(tags):
    """Fundort der Objekt-DB (``found_in.location``) fuer einen POI oder None."""
    for k in ("shop", "amenity"):
        if (k, tags.get(k)) in LOCATION_OF_OSM:
            return LOCATION_OF_OSM[(k, tags[k])]
    t, _ = poi_type(tags)
    return LOCATION_OF_TYPE.get(t)


def classify(tags, area, short_side, long_side, poi_tags, landuse, stats):
    """Typ eines Gebaeudes. ``poi_tags``: Liste der POI-Tag-Dicts im/am Gebaeude, ``landuse``:
    Landnutzung am Schwerpunkt (oder None). ``stats``: Counter, wird mit Gruenden gefuellt."""
    b = tags.get("building", "yes")
    levels = parse_levels(tags)
    height_m = parse_height(tags)

    unk = []
    units = []

    def out(t, tpl=None, reason=""):
        r = {"type": t, "template": tpl or t, "name": NAMES_OSM.get(tpl or t, t),
             "reason": reason, "levels": levels, "unknown": unk,
             "units": sorted(set(units))}
        if height_m is not None:
            r["height_m"] = height_m          # nur mit OSM-Tag; der Client schaetzt sonst 3 m je Etage (#96)
        return r

    def small(reason):
        """Zu klein/untypisch fuer den Typ: Schuppen (ein Raum), erst darunter massiv."""
        if area >= MIN_SHED_AREA and short_side >= MIN_SHED_SIDE:
            r = out("garage", "garage", reason)
            r["name"] = "Schuppen"
            r["shed"] = True
            return r
        return out("solid", reason="winzig")

    if b in OPEN_TAGS:
        return out("carport", reason=f"tag:{b}")
    if b in SOLID_TAGS:
        return out("solid", reason=f"tag:{b}")
    if b in SHED_TAGS:
        return small(f"tag:{b}")
    if area < 6.0:
        return small("winzig")
    # POI im Gebaeude (Laden/oeffentlich) vor der Flaechenregel
    best = None
    for pt in poi_tags:
        t, unk_ = poi_type(pt)
        if unk_:
            unk.append(unk_)
        if t and (best is None or t == "supermarket"):
            best = t
        if t:
            units.append(t)
    if any(k in tags for k in ("shop", "craft", "office")) \
            or tags.get("amenity") in OTHER_AMENITY_SHOP:
        t, unk_ = poi_type(tags)
        if unk_:
            unk.append(unk_)
        best = t or best
    if best == "public":
        if area >= MIN_HALL_AREA and short_side >= MIN_HALL_SIDE:
            return out("public", reason="poi")
        best = None
    if best:
        if area >= MIN_SHOP_AREA and short_side >= MIN_SHOP_SIDE:
            return out(best, reason="poi")
        return small("poi_zu_klein")
    if b in GARAGE_TAGS:
        if area >= MIN_GARAGE_AREA and short_side >= MIN_GARAGE_SIDE:
            return out("garage", reason=f"tag:{b}")
        return small("garage_zu_klein")
    if b in PUBLIC_TAGS:
        if area >= MIN_HALL_AREA and short_side >= MIN_HALL_SIDE:
            return out("public", reason=f"tag:{b}")
        return small("public_zu_klein")
    if b in INDUSTRIAL_TAGS or landuse == "industrial" and b not in HOUSE_TAGS:
        if area >= MIN_HALL_AREA and short_side >= MIN_HALL_SIDE:
            return out("warehouse" if area >= 120 else "metal_works", reason="industrial")
        return small("industrial_zu_klein")
    if b in SHOP_BUILDING_TAGS:
        if area >= MIN_SHOP_AREA and short_side >= MIN_SHOP_SIDE:
            t = "supermarket" if b in ("supermarket", "mall") else "kiosk"   # #86: nie nach Flaeche
            return out(t, reason=f"tag:{b}")
        return small("shop_zu_klein")
    if b in HOUSE_TAGS:
        if area >= MIN_HOUSE_AREA and short_side >= MIN_HOUSE_SIDE:
            return out("house", house_template(tags, area, short_side, levels), reason=f"tag:{b}")
        if area >= MIN_GARAGE_AREA and short_side >= MIN_GARAGE_SIDE:
            return out("garage", reason=f"haus_zu_klein:{b}")
        return small("haus_zu_klein")
    # building=yes oder unbekannt: Flaeche + Landnutzung
    if b != "yes":
        unk.append(f"building={b}")
    if landuse in ("retail", "commercial") and area >= 80:
        return out("kiosk", reason="flaeche+landuse")
    if area < 16:
        return small("flaeche<16")
    if area < MIN_HOUSE_AREA + 12 or short_side < MIN_HOUSE_SIDE:
        if area >= MIN_GARAGE_AREA and short_side >= MIN_GARAGE_SIDE:
            return out("garage", reason="flaeche_klein")
        return small("flaeche_klein")
    if area > 400 and landuse != "residential":
        return out("warehouse", reason="flaeche_gross")
    return out("house", house_template(tags, area, short_side, levels), reason="flaeche")


def new_stats():
    return Counter()
