"""Schreibt die Round-4-Eintraege in tools/artpipe/assets.json (Pipeline-Manifest).

Aufruf: python -I art/prompts/build_assets_json.py
Texturen: tile_m = Kachelgroesse in Metern. Sprites: Masse aus proto/worldgen/data.py bzw. Designwahl.
Bei starker Seitenverhaeltnis-Abweichung des Rohbilds wird keep_aspect gesetzt (Ausnahmeliste unten).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from build_prompts import SPR, TEXTURES  # noqa: E402

TARGET = Path(__file__).resolve().parents[2] / "tools/artpipe/assets.json"
# vorhandene Assets aus Runde 2/3 (wiederverwendete Rohbilder: Mass wie im Generator)
REUSE = {
    "bed_double": (1.6, 2.0), "sofa": (2.0, 0.9), "fridge": (0.6, 0.6),
    "wardrobe": (1.5, 0.6), "car_orange": (1.8, 4.2),
    # Runde 5: Leichen und Haustiere (make_state_refs.py, Kopf oben)
    "corpse_covered": (0.6, 1.8), "corpse_fresh": (0.6, 1.8), "corpse_decayed": (0.6, 1.8),
    "corpse_skeleton": (0.6, 1.8),
    # Runde 7: Etagen (#83)
    "stairs": (1.0, 2.0), "elevator": (1.5, 1.5), "boiler": (0.7, 0.7), "washer": (0.6, 0.6), "mailboxes": (1.0, 0.3),
    # Runde 8: Wasserquellen (#85, Grok, batch15_wasser.md)
    "well_hand": (1.5, 1.5), "drinking_fountain": (1.0, 1.0), "hydrant": (0.5, 0.5), "fountain_deco": (4.0, 4.0),
    # Runde 9: Fahrzeuge (#93, Grok, batch16_fahrzeuge.md; Front oben)
    "car_electric": (1.85, 4.6), "van": (2.0, 5.5), "truck": (2.5, 9.5), "tractor": (2.4, 4.5),
    "farm_trailer": (2.4, 6.0), "excavator": (2.6, 6.5), "wheel_loader": (2.6, 7.0), "motorcycle": (0.8, 2.1), "bicycle": (0.6, 1.8),
    # Runde 6: Kinderzimmer (#82)
    "bed_kid": (0.8, 1.6), "kids_wardrobe": (1.0, 0.5), "kids_desk": (1.0, 0.55), "desk_chair": (0.4, 0.4),
    "toy_chest": (0.7, 0.4), "kids_shelf": (0.8, 0.3), "rug": (1.2, 0.9), "pet_dog": (0.35, 0.9), "pet_cat": (0.25, 0.6), "pet_cage": (0.8, 0.45),
}
FIGURES = ["figur_spieler", "figur_spieler_geh", "figur_gefaehrte", "figur_gefaehrte_geh", "figur_ueberlebender"]
KEEP_ASPECT_FILE = Path(__file__).with_name("keep_aspect.json")  # Liste von Namen, per Hand nach Pipeline-Bericht


def main():
    keep = set(json.loads(KEEP_ASPECT_FILE.read_text())) if KEEP_ASPECT_FILE.exists() else set()
    m = {}
    for n in TEXTURES:
        m[n] = {"kind": "texture", "tile_m": 1.0 if n.startswith("wand_") else 2.5 if n == "boden_parkplatz" else 2.0}
    for n, (_, _, w, h) in SPR.items():
        m[n] = {"kind": "sprite", "width_m": w, "height_m": h}
    for n, (w, h) in REUSE.items():
        m[n] = {"kind": "sprite", "width_m": w, "height_m": h}
    for n in FIGURES:
        m[n] = {"kind": "sprite", "width_m": 0.5, "height_m": 0.5, "keep_aspect": True}
    for n in keep:
        if n in m and m[n]["kind"] == "sprite":
            m[n]["keep_aspect"] = True
    TARGET.write_text(json.dumps(m, indent=1) + "\n", encoding="utf-8")
    print(len(m), "entries ->", TARGET)


if __name__ == "__main__":
    main()
