"""Schreibt art/sprites/manifest.json, mapping.json und contact_sheet.png (Runde 4, Vertrag aus Issue #65).

Aufruf (nach Pipeline-Lauf nach art/sprites und make_procedural.py):
    python -I art/prompts/build_manifest.py
Masse im Manifest = tatsaechliche PNG-Groesse / 128 px/m (bei keep_aspect weicht ein Mass vom Soll ab).
"""
import json
import sys
from pathlib import Path

from PIL import Image

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from tools.artpipe import pipeline as P  # noqa: E402

SP = REPO / "art/sprites"
PPM = P.PPM
spec = json.loads((REPO / "tools/artpipe/assets.json").read_text(encoding="utf-8"))
reports = {r["name"]: r for r in json.loads((SP / "report.json").read_text(encoding="utf-8"))}
proc = json.loads((SP / "_procedural.json").read_text(encoding="utf-8"))

manifest = {}
for name, rep in sorted(reports.items()):
    if name not in spec:
        continue
    w, h = rep["size_px"]
    if rep["kind"] == "texture":
        manifest[name] = {"file": f"{name}.png", "kind": "texture", "width_m": round(w / PPM, 3),
                          "height_m": round(h / PPM, 3), "tile_m": spec[name]["tile_m"], "anchor": "topleft"}
    else:
        manifest[name] = {"file": f"{name}.png", "kind": "sprite", "width_m": round(w / PPM, 3),
                          "height_m": round(h / PPM, 3), "anchor": "center"}
manifest.update(proc)
manifest = dict(sorted(manifest.items()))

mapping = {
    "ground": {
        "grass": "boden_gras", "park_grass": "boden_park", "asphalt": "boden_asphalt",
        "sidewalk": "boden_gehweg", "path": "boden_kies", "driveway": "boden_pflaster",
        "lot": "boden_parkplatz", "floor": "boden_holz", "canopy": "boden_beton",
        "buffer": "boden_gras", "carport": "boden_beton",
    },
    "struct": {
        "wall": "wall_int", "door": "door_closed", "window": "window", "fence": "fence",
        "hedge": "hedge", "tree": "tree_a", "post": "post",
    },
    "objects": {t: t for t in (
        "stairs elevator boiler washer mailboxes bed_double bed_single bed_kid kids_wardrobe kids_desk desk_chair toy_chest kids_shelf rug wardrobe nightstand fridge kitchen_counter kitchen_cabinet kitchen_table "
        "toilet sink shower bathroom_cabinet sofa tv_stand living_room_shelf coffee_table hallway_cabinet "
        "shelf counter cooler oven storage_crate storage_rack workbench metal_rack high_rack lathe "
        "tool_chest car_lift tire_rack assembly_line parts_bin_rack office_desk office_cabinet fuel_pump "
        "shed bench remains").split()} | {
        # Aliase ohne eigenes Sprite (#83 Keller): vorhandene Sprites wiederverwenden
        "cellar_shelf": "storage_rack", "cellar_crate": "storage_crate", "tool_box": "tool_chest",
        "storage_cage": "storage_rack"},
    # additive Hinweise fuer den Client (Pflichtteile oben bleiben vertragskonform)
    "extra": {
        "objects_variants": {"car": ["car_grau", "car_rot", "car_blau", "car_weiss", "car_orange"]},
        "struct_variants": {
            "wall": {"interior": "wall_int", "exterior": "wall_ext"},
            "door": {"closed": "door_closed", "open": "door_open", "broken": "door_broken",
                     "glass": "door_glass", "garage": "door_garage", "gate": "door_gate"},
            "tree": ["tree_a", "tree_b", "tree_c"],
        },
        "floor_variants": {"tile": "boden_fliesen", "carpet": "boden_teppich", "concrete": "boden_beton",
                           "soil": "boden_erde"},
        "roof": {"tile": "dach_ziegel", "flat": "dach_flach"},
        "figures": {"player": ["figur_spieler", "figur_spieler_geh"],
                    "companion": ["figur_gefaehrte", "figur_gefaehrte_geh"], "survivor": ["figur_ueberlebender"]},
        "props": ["trash_bin"],
        "state_sprites": {"corpse_covered": "corpse_covered", "corpse_fresh": "corpse_fresh",
                          "corpse_decayed": "corpse_decayed", "corpse_skeleton": "corpse_skeleton",
                          "pet_dog": "pet_dog", "pet_cat": "pet_cat", "pet_cage": "pet_cage"},
        "figure_facing": "alle Figuren schauen zum oberen Bildrand (Norden); Client rotiert",
        "car_facing": "Front oben (Norden); Generator-Autos 1,8 x 4,5 m hochkant",
    },
}
(SP / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
(SP / "mapping.json").write_text(json.dumps(mapping, indent=1), encoding="utf-8")

# Vollstaendigkeitspruefung: jedes referenzierte Asset existiert
refs = set(mapping["ground"].values()) | set(mapping["struct"].values()) | set(mapping["objects"].values())
for grp in mapping["extra"].values():
    pass
def walk(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from walk(x)
    elif isinstance(v, list):
        for x in v:
            yield from walk(x)
for k in ("objects_variants", "struct_variants", "floor_variants", "roof", "figures", "state_sprites"):
    refs |= set(walk(mapping["extra"][k]))
refs |= set(mapping["extra"]["props"])
missing = sorted(r for r in refs if r not in manifest or not (SP / manifest[r]["file"]).exists())
print("manifest", len(manifest), "mapping refs", len(refs), "missing", missing)

# Vorschaublatt aus den endgueltigen PNGs
items = []
for name, m in manifest.items():
    img = Image.open(SP / m["file"])
    img.load()
    if m["kind"] == "texture":
        rep = {"name": name, "kind": "texture", "seam_score": reports[name]["seam_score"]}
    else:
        rep = {"name": name, "kind": "sprite", "aspect_dev_pct": reports.get(name, {}).get("aspect_dev_pct")}
        if m["kind"] == "autotile":
            img = img.resize((img.width * 2, img.height * 2), Image.NEAREST)
    items.append((rep, img))
P.contact_sheet(items).save(SP / "contact_sheet.png")
print("contact sheet written")
