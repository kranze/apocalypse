"""Baut die Grok-Prompt-Dateien fuer Runde 4 (art/prompts/batch*.md).

Aufruf:  python -I art/prompts/build_prompts.py
Die Asset-Definitionen stehen hier (eine Quelle); Masse in Metern entsprechen
proto/worldgen/data.py (OBJ). Dateiname des Rohbilds = Asset-Name.
"""
from pathlib import Path

OUT = Path(__file__).parent

STYLE = (
    "STYLE (copy verbatim into EVERY image prompt): exact top-down view like from the ceiling "
    "(orthographic, no perspective, no visible fronts/sides), drawn clean illustration style with "
    "clear dark outlines, flat colours with subtle shading, no pixel art, no photorealism, muted "
    "palette (grey, brown, beige, olive) with single accent colours, even light from above, NO cast "
    "shadow, background completely flat pure magenta #FF00FF, object contains no magenta/pink, "
    "single object centred with margin, no text. Abandoned mood after a pandemic, nothing bloody."
)
STYLE_TEX = (
    "STYLE (copy verbatim into EVERY image prompt): exact top-down view like from the ceiling "
    "(orthographic, no perspective), drawn clean illustration style, flat colours with subtle "
    "shading, no pixel art, no photorealism, muted palette (grey, brown, beige, olive), even light "
    "from above, NO shadows, no lighting gradient. SEAMLESS TILING TEXTURE: fill the whole square "
    "image edge to edge, no background, no border, no frame, no vignette, pattern continues "
    "identically across opposite edges so it tiles without visible seams, no single prominent "
    "feature that would repeat obviously, no text, no magenta/pink."
)

TEXTURES = {
    "boden_holz": "wooden plank floor, warm mid-brown boards about 15 cm wide laid straight, subtle grain, a few worn boards",
    "boden_fliesen": "ceramic floor tiles 30x30 cm in beige-grey with thin dark grout lines, slightly dusty, a few tiles with hairline cracks",
    "boden_teppich": "short-pile carpet in muted olive-grey with fine woven texture, slightly worn",
    "boden_beton": "bare concrete floor of a garage or workshop, grey, fine speckles and a few hairline cracks and faint stains",
    "boden_asphalt": "road asphalt, dark grey with fine aggregate grain, a few small cracks, NO road markings",
    "boden_gehweg": "pavement made of grey concrete slabs 50x50 cm with thin joints, slightly weathered",
    "boden_gras": "short lawn grass, muted green with subtle variation, tiny clover and a few dry blades",
    "boden_park": "park meadow, slightly longer grass in olive green, with dry yellowish patches, subtle variation",
    "boden_erde": "dark brown garden soil with small clods and some tiny pebbles, a bed ready for planting",
    "boden_kies": "light grey-beige gravel path surface with small pebbles of different sizes",
    "boden_parkplatz": "dark grey asphalt car park surface with ONE white painted parking-bay line running vertically exactly through the middle of the square from top edge to bottom edge, line about 10 cm wide, slightly faded",
    "boden_pflaster": "driveway paving of rectangular concrete block pavers in a herringbone pattern, warm grey with beige and brown variation",
    "dach_ziegel": "roof tiles seen from above: rows of overlapping terracotta clay roof tiles, rust-brown to orange-brown with slight colour variation, a few moss spots",
    "dach_flach": "flat roof covering seen from above: dark grey bitumen roofing sheet with parallel welded seams every 1 m, a few lighter patches and small stains",
    "wand_putz": "interior wall top surface seen from above as a continuous flat band: off-white to light beige plaster, very subtle grain, low contrast, uniform",
    "wand_klinker": "exterior wall top surface seen from above: red-brown brick masonry top with beige mortar joints in a running bond, muted, low contrast",
}

# name: (Beschreibung, Format, w_m, h_m)
SPR = {
    "bed_single": ("single bed 0.9 m wide, 2.0 m long, seen from above: wooden frame, one pillow at the top end, a crumpled blanket in rust red", "portrait", 0.9, 2.0),
    "nightstand": ("small bedside table 0.4 x 0.4 m, top surface only: wooden top with an alarm clock and a small lamp base", "square", 0.4, 0.4),
    "tv_stand": ("low TV cabinet 1.2 m wide, 0.4 m deep, top surface only: wooden top with a flat dark TV seen from above as a thin dark bar with a stand, a remote and a plant pot", "landscape", 1.2, 0.4),
    "living_room_shelf": ("bookshelf 1.0 m wide, 0.4 m deep seen from above: top surface of wooden shelf with a row of book tops visible, a candle and a small board game box", "landscape", 1.0, 0.4),
    "coffee_table": ("coffee table 1.0 x 0.6 m seen from above: dark wooden top with a mug, an open magazine and a candle", "landscape", 1.0, 0.6),
    "hallway_cabinet": ("hallway shoe cabinet 1.0 m wide, 0.4 m deep, top surface only: wooden top with a key bowl and an umbrella lying on it", "landscape", 1.0, 0.4),
    "kitchen_table": ("rectangular kitchen table 1.2 x 0.8 m seen from above, NO chairs: light wooden top with a plate, a cup and a checked cloth runner in petrol blue", "landscape", 1.2, 0.8),
    "kitchen_cabinet": ("kitchen base cabinet 1.2 m wide, 0.6 m deep, worktop only seen from above: beige worktop with a cutting board and a bread knife and a bowl", "landscape", 1.2, 0.6),
    "kitchen_counter": ("kitchen counter unit 2.4 m long, 0.6 m deep, worktop only seen from above: a sink, a cooker hob with four plates, a mug, a bowl and a pot in petrol", "landscape", 2.4, 0.6),
    "toilet": ("toilet 0.4 m wide, 0.7 m long seen from above: white ceramic bowl with lid down, cistern at the top end", "portrait", 0.4, 0.7),
    "sink": ("bathroom washbasin 0.6 x 0.5 m seen from above: white ceramic basin with a tap and a soap bar, on a small vanity top", "landscape", 0.6, 0.5),
    "shower": ("shower tray 0.9 x 0.9 m seen from above: square white shower tray with a drain, a glass screen as a thin outline at one side, a shower head dot in one corner", "square", 0.9, 0.9),
    "bathroom_cabinet": ("small bathroom cabinet 0.6 m wide, 0.3 m deep seen from above: white top surface with a toothbrush cup and a towel", "landscape", 0.6, 0.3),
    "shelf": ("supermarket shelf unit 4.0 m long, 1.0 m deep seen from above: grey metal shelf with rows of tins, bottles and packages visible from above in colour accents (mustard, rust, petrol), partly empty", "landscape", 4.0, 1.0),
    "counter": ("shop checkout counter 2.4 m long, 0.8 m deep seen from above: grey counter top with a cash register, a card reader and a small conveyor belt strip", "landscape", 2.4, 0.8),
    "cooler": ("refrigerated shop display cooler 2.0 m long, 0.8 m deep seen from above: open top cabinet with white interior, shelves with dairy packs and sausages, a petrol blue trim", "landscape", 2.0, 0.8),
    "oven": ("bakery deck oven 2.0 m wide, 0.9 m deep seen from above: stainless steel top with control knobs along one edge, a stack of baking trays and a few loaves of bread", "landscape", 2.0, 0.9),
    "storage_crate": ("wooden storage crate 0.8 x 0.8 m seen from above: open-topped slatted crate with cardboard boxes and a roll of packing tape inside", "square", 0.8, 0.8),
    "storage_rack": ("light storage rack 2.0 m long, 0.5 m deep seen from above: metal shelf frame with cardboard boxes and water bottle crates", "landscape", 2.0, 0.5),
    "workbench": ("workshop workbench 2.0 m long, 0.8 m deep seen from above: worn wooden top, a vice at one end, scattered screwdriver, pliers, hammer and bolts", "landscape", 2.0, 0.8),
    "metal_rack": ("metal stock rack 3.0 m long, 0.6 m deep seen from above: steel frame holding steel bars, pipes and sheet metal in grey tones with rust accents", "landscape", 3.0, 0.6),
    "high_rack": ("warehouse pallet rack 3.0 m long, 1.1 m deep seen from above: orange steel uprights and beams, pallets with shrink-wrapped cardboard goods on top", "landscape", 3.0, 1.1),
    "lathe": ("industrial metal lathe 2.4 m long, 1.0 m deep seen from above: green-grey machine body, chuck at one end, bed with carriage, a few metal shavings", "landscape", 2.4, 1.0),
    "tool_chest": ("rolling tool chest 1.0 x 0.6 m seen from above: red metal top with a rubber mat, a set of wrenches and an oil can", "landscape", 1.0, 0.6),
    "car_lift": ("two-post vehicle lift bay 4.0 m long, 2.5 m wide seen from above: two steel columns, two raised arms with rubber pads, a dark floor plate, an oil stain, a hose reel", "landscape", 4.0, 2.5),
    "tire_rack": ("tyre rack 3.0 m long, 0.6 m deep seen from above: metal rack with stacks of black car tyres and a few steel rims", "landscape", 3.0, 0.6),
    "assembly_line": ("factory assembly line conveyor 6.0 m long, 1.0 m wide seen from above: grey conveyor belt with metal side rails, a few circuit-board shaped parts and small yellow machine bases at intervals", "landscape", 6.0, 1.0),
    "parts_bin_rack": ("electronics parts rack 3.0 m long, 1.1 m deep seen from above: grey shelving with rows of small blue and yellow plastic parts bins full of components", "landscape", 3.0, 1.1),
    "office_desk": ("office desk 1.6 x 0.8 m seen from above: light wood top, a flat old monitor, keyboard, papers and a pen holder", "landscape", 1.6, 0.8),
    "office_cabinet": ("office filing cabinet 0.8 m wide, 0.4 m deep seen from above: grey metal top with a stack of folders and a small plant", "landscape", 0.8, 0.4),
    "fuel_pump": ("petrol station fuel pump island with one pump 0.6 m wide, 1.2 m long seen from above: concrete base with a red and grey pump unit on top, a hose coiled at the side", "portrait", 0.6, 1.2),
    "shed": ("garden shed 2.0 x 2.5 m roof seen from above: grey-green corrugated roof panels with a ridge line along the middle, a bit of moss", "portrait", 2.0, 2.5),
    "bench": ("park bench 1.8 x 0.5 m seen from above: wooden slat seat made of tightly packed slats with NO gaps between them (one closed wooden surface) and a backrest strip along one long edge, dark green metal frame ends", "landscape", 1.8, 0.5),
    "remains": ("abstract remains of a person: a small dark grey wool blanket bundle roughly 0.5 m across, nothing graphic, no blood, no body parts", "square", 0.5, 0.5),
    "tree_a": ("deciduous tree crown seen from above, 3.0 m across: round dense canopy in layered olive and mid green leaf clusters with clear dark outline, trunk not visible", "square", 3.0, 3.0),
    "tree_b": ("conifer tree seen from above, 2.5 m across: star-shaped dark green spruce with layered radial branches and dark outline", "square", 2.5, 2.5),
    "tree_c": ("autumn deciduous tree crown seen from above, 3.5 m across: irregular wide canopy in ochre, rust and olive leaf clusters with clear dark outline", "square", 3.5, 3.5),
    "hedge": ("short hedge piece seen from above, 0.5 x 0.5 m: dense square-trimmed leafy bush in dark olive green with clear dark outline", "square", 0.5, 0.5),
    "trash_bin": ("wheelie rubbish bin 0.6 x 0.6 m seen from above: round-cornered dark green plastic lid with a handle, slightly dusty", "square", 0.6, 0.6),
    "car_rot": ("compact car 1.8 m wide, 4.2 m long seen exactly from above, nose pointing to the top of the image, brick red paint, dusty, all doors closed, windscreen and rear window dark blue-grey", "portrait", 1.8, 4.2),
    "car_blau": ("compact car 1.8 m wide, 4.2 m long seen exactly from above, nose pointing to the top of the image, petrol blue paint, dusty, all doors closed, windscreen and rear window dark grey", "portrait", 1.8, 4.2),
    "car_grau": ("estate car 1.8 m wide, 4.2 m long seen exactly from above, nose pointing to the top of the image, silver-grey paint, dusty, roof rails, all doors closed, windows dark", "portrait", 1.8, 4.2),
    "car_weiss": ("family car 1.8 m wide, 4.2 m long seen exactly from above, nose pointing to the top of the image, off-white paint with dirt streaks, all doors closed, windows dark", "portrait", 1.8, 4.2),
}

LAYOUT = {"portrait": "portrait format (taller than wide)", "landscape": "landscape format (wider than tall)", "square": "square format"}

BATCHES = {
    "batch1_boeden_a": ("tex", list(TEXTURES)[:8]),
    "batch2_boeden_b": ("tex", list(TEXTURES)[8:]),
    "batch3_wohnen": ("spr", ["bed_single", "nightstand", "tv_stand", "living_room_shelf", "coffee_table", "hallway_cabinet", "kitchen_table", "kitchen_cabinet", "kitchen_counter"]),
    "batch4_bad_laden": ("spr", ["toilet", "sink", "shower", "bathroom_cabinet", "shelf", "counter", "cooler", "oven"]),
    "batch5_industrie_a": ("spr", ["storage_crate", "storage_rack", "workbench", "metal_rack", "high_rack", "lathe", "tool_chest", "car_lift"]),
    "batch6_industrie_b": ("spr", ["tire_rack", "assembly_line", "parts_bin_rack", "office_desk", "office_cabinet", "fuel_pump", "shed", "bench", "remains"]),
    "batch9_retry": ("tex", ["dach_ziegel"]),
    "batch10_retry_bench": ("spr", ["bench"]),
    "batch7_draussen": ("spr", ["tree_a", "tree_b", "tree_c", "hedge", "trash_bin", "car_rot", "car_blau", "car_grau", "car_weiss"]),
}

HEAD = ("Generate game art for a 2D top-down survival game with the tool image_gen. Use no other tool. "
        "Create ONE image per entry below, call image_gen once per entry (all calls may run in parallel), "
        "and name each result file exactly as given (<name>.jpg). Put the STYLE text below verbatim into every image prompt, "
        "then the entry description. Finally report the file names.\n\n")


def main():
    for bname, (kind, names) in BATCHES.items():
        lines = [HEAD, (STYLE_TEX if kind == "tex" else STYLE), "\n\nENTRIES:\n"]
        for i, n in enumerate(names, 1):
            if kind == "tex":
                lines.append(f"{i}. {n}: square image, {TEXTURES[n]}.\n")
            else:
                d, lay, w, h = SPR[n]
                lines.append(f"{i}. {n}: {LAYOUT[lay]}. Real size {w} x {h} m. {d}. Only this one object; fill most of the frame while keeping a margin.\n")
        (OUT / f"{bname}.md").write_text("".join(lines), encoding="utf-8")
        print(bname, len(names))


if __name__ == "__main__":
    main()
