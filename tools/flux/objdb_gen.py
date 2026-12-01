"""Objekt-DB -> Draufsicht-Sprite-Rohbild mit FLUX.2 [klein] 4B (NF4, lokal).

Wiederverwendbarer Helfer fuer Phase 1 (Prompt-Tuning) und Phase 2 (Massenlauf, #77).
Modell einmal laden (`load_pipe`), dann `generate(pipe, obj, variant, ...)` je Objekt.

Varianten:
  A  Text-zu-Bild, Stilanker (Original-STYLE aus build_prompts.py)
  A2 Text-zu-Bild, verschaerfter Hintergrund-/Schatten-Text
  B  wie A2 + Grok-Sprites als Stil-Referenz (Multi-Referenz)
  D  Text-zu-Bild, ueberarbeiteter Stil (leichte Patina, Kreis-Hinweis, kein Hintergrundton im Objekt), Magenta
  E  wie D, aber Chroma-Gruen als Hintergrund (artpipe keyt automatisch)
  C  automatische Skizze (Rechteck/Rund in DB-Proportionen, Materialfarbe) + Edit

CLI (Phase 1):  python tools/flux/objdb_gen.py --variants A A2 B C [--ids a b] [--seed 7]
Ausgabe: tools/flux/out/objdb/<variante>/<id>.png + timings.json
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
os.environ.setdefault("HF_HOME", str(HERE / "hf_cache"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")

from PIL import Image, ImageDraw  # noqa: E402

DB = REPO / "tools/objdb/runs/full/objects.json"
REF_DIR = REPO / "art/raw/round4"
DEFAULT_REFS = ["kitchen_cabinet", "workbench"]
MAGENTA = (255, 0, 255)
LONG_SIDE = 768  # 1024 im Quadrat spillt in RAM (54 s statt 11 s)
MAX_RATIO = 3.5

# Testsatz Phase 1: id -> Form der Skizze (rect|round)
TESTSET = {
    "wardrobe": "rect", "dining_table": "rect", "single_bed": "rect",
    "refrigerator": "rect", "washing_machine": "rect", "electric_cooker": "rect",
    "residential_pv_battery": "rect", "electric_car_wallbox": "rect",
    "rooftop_photovoltaic_system": "rect", "diesel_generator": "rect",
    "compact_car": "rect", "lawn_mower": "rect", "rain_barrel": "round",
    "metal_lathe": "rect", "piano": "rect", "office_chair": "round",
    "lpg_cylinder_large": "round", "gaszentralheizungskessel": "rect",
    "football_goal": "rect", "aquarium": "rect",
}

STYLE_A = (
    "exact top-down view like from the ceiling (orthographic, no perspective, no visible fronts/sides), "
    "drawn clean illustration style with clear dark outlines, flat colours with subtle shading, no pixel art, "
    "no photorealism, muted palette (grey, brown, beige, olive) with single accent colours, even light from above, "
    "NO cast shadow, background completely flat pure magenta #FF00FF, object contains no magenta/pink, "
    "single object centred with margin, no text. Abandoned mood after a pandemic, nothing bloody."
)
STYLE_A2 = (
    "exact top-down view straight down from the ceiling, flat orthographic plan view, only the top surface is visible "
    "(no front, no side, no perspective, no 3D). Hand-drawn clean illustration with crisp dark outlines, flat colours "
    "with subtle shading, no pixel art, no photorealism, muted palette (grey, brown, beige, olive), worn and dusty "
    "abandoned look. The whole canvas around the object is ONE perfectly uniform flat solid magenta #FF00FF fill, "
    "like a green-screen: no floor, no ground, no gradient, no vignette, no shadow, no reflection, no glow, no outline "
    "halo around the object. The object itself contains no magenta or pink. Exactly one object, centred, with an "
    "empty magenta margin on all sides, nothing cropped, no text, no labels."
)
STYLE_D = (
    "exact top-down view straight down from the ceiling, flat orthographic plan view, only the top surface is visible "
    "(no front, no side, no perspective, no 3D, no legs or wheels seen from the side). Clean hand-drawn game illustration "
    "with crisp dark outlines, flat colours with subtle shading, no pixel art, no photorealism, muted natural colours "
    "(grey, brown, beige, olive), lightly weathered but NOT stained or dirty. The whole canvas around the object is ONE "
    "perfectly uniform flat solid {bg} fill like a chroma-key screen: no floor, no ground, no gradient, no vignette, no "
    "shadow, no reflection, no glow, no halo. The object must not contain any {bgword} colour, not even small accents. "
    "Exactly one object, centred, filling about 80 percent of the canvas, empty background margin on all sides, nothing "
    "cropped, no text, no labels, no extra props."
)
ROUND_HINTS = ("barrel", "cylinder", "drum", "tonne", "butt", "keg", "pot")
EDIT_C = (
    "Redraw this rough sketch as a finished game sprite. Keep the exact outline, position and proportions of the shape. "
    "{style}"
)
REF_TXT = "Match the drawing style, line weight and colour treatment of the reference images, but draw the new object described. "

MATERIAL_RGB = {
    "wood": (150, 105, 65), "steel": (140, 145, 150), "plastic": (190, 190, 185), "glass": (150, 185, 195),
    "aluminium": (175, 178, 182), "copper": (170, 110, 70), "textile": (160, 150, 120), "ceramic": (225, 222, 212),
    "rubber": (60, 60, 60), "stone": (130, 125, 120), "lithium_cells": (80, 90, 100), "electronics": (70, 90, 80),
    "silicon": (40, 55, 95), "lead_acid": (70, 70, 80), "leather": (110, 75, 50), "liquid": (90, 130, 170),
}
PARENT_HINT = {
    "furniture_storage": "a storage furniture", "furniture_table": "a table", "bed": "a bed",
    "kitchen_appliance": "a kitchen appliance", "household_appliance": "a household appliance",
    "energy_storage": "an energy storage unit", "charger": "an EV charging device",
    "energy_source": "an energy generation installation", "vehicle": "a passenger car",
    "garden_tool": "a garden machine", "garden_supply": "a garden item", "power_tool": "a workshop machine",
    "musical_instrument": "a musical instrument", "furniture_seating": "a chair", "fuel_container": "a gas cylinder",
    "heating_device": "a heating appliance", "pet_supply": "a pet item", "sports_gear": "a sports equipment",
}


def load_db() -> dict:
    return {o["id"]: o for o in json.loads(DB.read_text(encoding="utf-8"))["objects"]}


def canvas_size(obj: dict, long_side: int = LONG_SIDE) -> tuple[int, int]:
    """Bildformat aus Draufsicht w x d plus ~12 % Rand je Seite; Vielfache von 16."""
    w, d = obj["size_m"]["w"], obj["size_m"]["d"]
    m = 0.25 * max(w, d)
    cw, ch = w + m, d + m
    if cw / ch > MAX_RATIO:
        ch = cw / MAX_RATIO
    if ch / cw > MAX_RATIO:
        cw = ch / MAX_RATIO
    s = long_side / max(cw, ch)
    return max(256, round(cw * s / 16) * 16), max(256, round(ch * s / 16) * 16)


def describe(obj: dict) -> str:
    name = obj["id"].replace("_", " ")
    mats = ", ".join(m["material"].replace("_", " ") for m in obj["materials"][:3])
    w, d = obj["size_m"]["w"], obj["size_m"]["d"]
    kind = PARENT_HINT.get(obj["parent"], obj["parent"].replace("_", " "))
    ratio = max(w, d) / min(w, d)
    shape = "nearly square" if ratio < 1.15 else f"a rectangle about {ratio:.1f} times as long as wide"
    orient = "long side vertical" if d > w * 1.15 else ("long side horizontal" if w > d * 1.15 else "")
    return (f"{name} ({obj['name_de']}), {kind}, made of {mats}; real size {w:g} m x {d:g} m seen from above, "
            f"footprint is {shape}{', ' + orient if orient else ''}; front side at the bottom edge of the image")


def is_round(obj: dict) -> bool:
    w, d = obj["size_m"]["w"], obj["size_m"]["d"]
    return abs(w - d) < 0.02 and any(k in obj["id"] for k in ROUND_HINTS)


def prompt_for(obj: dict, variant: str) -> str:
    base = f"Game sprite of {describe(obj)}. "
    if variant == "A":
        return base + STYLE_A
    if variant == "A2":
        return base + STYLE_A2
    if variant in ("D", "E"):
        rnd = (" The footprint is a perfect circle seen from above (round lid or top)."
               if is_round(obj) else "")
        bg, word = (("pure magenta #FF00FF", "magenta or pink") if variant == "D"
                    else ("pure chroma green #00FF00", "green"))
        return base + rnd + " " + STYLE_D.format(bg=bg, bgword=word)
    if variant == "B":
        return REF_TXT + base + STYLE_A2
    if variant == "C":
        return EDIT_C.format(style=f"It is {describe(obj)}. " + STYLE_A2)
    raise ValueError(variant)


def make_sketch(obj: dict, size: tuple[int, int], shape: str = "rect") -> Image.Image:
    """Einfache Skizze: Magenta-Hintergrund, Objektflaeche in DB-Proportionen, Hauptmaterialfarbe."""
    cw, ch = size
    w, d = obj["size_m"]["w"], obj["size_m"]["d"]
    s = min(cw * 0.78 / w, ch * 0.78 / d)
    ow, oh = w * s, d * s
    box = ((cw - ow) / 2, (ch - oh) / 2, (cw + ow) / 2, (ch + oh) / 2)
    mats = obj["materials"]
    col = MATERIAL_RGB.get(mats[0]["material"], (150, 150, 150))
    im = Image.new("RGB", size, MAGENTA)
    dr = ImageDraw.Draw(im)
    dark = tuple(int(c * 0.45) for c in col)
    if shape == "round":
        dr.ellipse(box, fill=col, outline=dark, width=6)
    else:
        dr.rectangle(box, fill=col, outline=dark, width=6)
        if len(mats) > 1:  # Nebenmaterial als Streifen an der Frontseite (unten)
            c2 = MATERIAL_RGB.get(mats[1]["material"], col)
            dr.rectangle((box[0] + 6, box[3] - oh * 0.12, box[2] - 6, box[3] - 6), fill=c2)
    return im


def clean_border(img: Image.Image, px: int = 3) -> Image.Image:
    """FLUX setzt oft einzelne Fremdpixel in die Bildecke (z. B. (0,0)); artpipe trimmt dann nicht auf das
    Objekt. Rahmen mit der Hintergrund-Medianfarbe uebermalen, bevor das Bild an artpipe geht."""
    im = img.convert("RGB")
    w, h = im.size
    pts = [im.getpixel((x, y)) for x in range(0, w, 7) for y in (px + 4, h - px - 5)] +           [im.getpixel((x, y)) for y in range(0, h, 7) for x in (px + 4, w - px - 5)]
    med = tuple(sorted(p[c] for p in pts)[len(pts) // 2] for c in range(3))
    dr = ImageDraw.Draw(im)
    for i in range(px):
        dr.rectangle((i, i, w - 1 - i, h - 1 - i), outline=med)
    return im


def load_pipe():
    import torch
    from diffusers import BitsAndBytesConfig as DBnB, Flux2KleinPipeline, Flux2Transformer2DModel
    from transformers import BitsAndBytesConfig as TBnB, Qwen3ForCausalLM
    repo = "black-forest-labs/FLUX.2-klein-4B"
    q = dict(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16)
    tr = Flux2Transformer2DModel.from_pretrained(repo, subfolder="transformer", torch_dtype=torch.bfloat16,
                                                 quantization_config=DBnB(**q))
    te = Qwen3ForCausalLM.from_pretrained(repo, subfolder="text_encoder", torch_dtype=torch.bfloat16,
                                          quantization_config=TBnB(**q))
    pipe = Flux2KleinPipeline.from_pretrained(repo, transformer=tr, text_encoder=te, torch_dtype=torch.bfloat16)
    pipe.to("cuda")
    return pipe


def load_refs(names=None, long_side=384) -> list[Image.Image]:
    out = []
    for n in names or DEFAULT_REFS:
        im = Image.open(REF_DIR / f"{n}.jpg").convert("RGB")
        s = long_side / max(im.size)
        out.append(im.resize((round(im.width * s / 16) * 16, round(im.height * s / 16) * 16)))
    return out


def generate(pipe, obj: dict, variant: str, seed: int = 7, shape: str = "rect", refs=None,
             steps: int = 4, long_side: int = LONG_SIDE) -> tuple[Image.Image, float]:
    import torch
    cw, ch = canvas_size(obj, long_side)
    kw = {}
    if variant == "B":
        kw["image"] = refs or load_refs()
    elif variant == "C":
        kw["image"] = make_sketch(obj, (cw, ch), shape)
    t = time.time()
    img = pipe(prompt=prompt_for(obj, variant), height=ch, width=cw, guidance_scale=1.0,
               num_inference_steps=steps, generator=torch.Generator("cuda").manual_seed(seed), **kw).images[0]
    dt = time.time() - t
    torch.cuda.empty_cache()  # wechselnde Bildformate fragmentieren sonst den VRAM -> Spill, 100x langsamer
    return img, dt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--variants", nargs="+", default=["A", "A2", "B", "C"])
    ap.add_argument("--ids", nargs="*")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", type=Path, default=HERE / "out/objdb")
    a = ap.parse_args()
    db = load_db()
    ids = a.ids or list(TESTSET)
    pipe = load_pipe()
    refs = load_refs()
    tpath = a.out / "timings.json"
    a.out.mkdir(parents=True, exist_ok=True)
    timings = json.loads(tpath.read_text()) if tpath.exists() else {}
    for v in a.variants:
        (a.out / v).mkdir(parents=True, exist_ok=True)
        for i in ids:
            f = a.out / v / f"{i}.png"
            if f.exists():
                continue
            img, dt = generate(pipe, db[i], v, a.seed, TESTSET.get(i, "rect"), refs)
            img.save(f)
            timings[f"{v}/{i}"] = round(dt, 1)
            tpath.write_text(json.dumps(timings, indent=1))
            print(v, i, img.size, f"{dt:.1f}s", flush=True)


if __name__ == "__main__":
    main()
