"""Prozedurale Assets (Pillow), die Grok schlecht liefert: Wand-/Zaun-Autotiles, Tueren, Fenster, Pfosten.

Aufruf: python -I art/prompts/make_procedural.py   (nach der Pipeline; schreibt nach art/sprites/)
Alle Bilder werden 4x ueberabgetastet gezeichnet und mit LANCZOS auf 128 px/m herunterskaliert.
Autotile-Sheets: 4x4 Zellen a 32 px (= 0,25 m), Index = N*1 + E*2 + S*4 + W*8 (Nachbarzelle gleicher
Struktur vorhanden), Zeilen von links nach rechts, von oben nach unten (Index 0 = oben links).
"""
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageStat

REPO = Path(__file__).resolve().parents[2]
RAW = REPO / "art/raw/round4"
OUT = REPO / "art/sprites"
PPM = 128
SS = 4  # Ueberabtastung
CELL = 32
DARK = (38, 32, 30, 255)


def tex_cell(name: str, boost: float = 1.0) -> Image.Image:
    """Ganze (kachelbare) Textur auf eine 32-px-Zelle herunterrechnen (Periode = 1 Zelle, nahtlos)."""
    im = Image.open(RAW / f"{name}.jpg").convert("RGB")
    im = im.resize((CELL, CELL), Image.LANCZOS)
    if boost != 1.0:
        mean = ImageStat.Stat(im).mean
        im = Image.eval(im, lambda v: v)  # Kopie
        px = im.load()
        for y in range(CELL):
            for x in range(CELL):
                px[x, y] = tuple(max(0, min(255, int(mean[c] + (px[x, y][c] - mean[c]) * boost))) for c in range(3))
    return im.convert("RGBA")


def wall_sheet(tex: str, edge: int, boost: float, cap: tuple) -> Image.Image:
    """16 Zellen, Kontur nur an Seiten ohne Nachbar-Wandzelle; abgerundete Aussenecken."""
    base = tex_cell(tex, boost).resize((CELL * SS, CELL * SS), Image.NEAREST)
    sheet = Image.new("RGBA", (4 * CELL, 4 * CELL), (0, 0, 0, 0))
    S = CELL * SS
    t = edge * SS
    for idx in range(16):
        n, e, s, w = (idx & 1) > 0, (idx & 2) > 0, (idx & 4) > 0, (idx & 8) > 0
        c = base.copy()
        d = ImageDraw.Draw(c)
        hi = t // 2 + 2 * SS
        # helle Innenkante (Deckkappe) an offenen Seiten, dann dunkle Kontur
        if not n: d.rectangle((0, t, S, t + SS * 2), fill=cap)
        if not s: d.rectangle((0, S - t - SS * 2, S, S - t), fill=cap)
        if not w: d.rectangle((t, 0, t + SS * 2, S), fill=cap)
        if not e: d.rectangle((S - t - SS * 2, 0, S - t, S), fill=cap)
        if not n: d.rectangle((0, 0, S, t - 1), fill=DARK)
        if not s: d.rectangle((0, S - t, S, S), fill=DARK)
        if not w: d.rectangle((0, 0, t - 1, S), fill=DARK)
        if not e: d.rectangle((S - t, 0, S, S), fill=DARK)
        # Aussenecken (zwei offene Nachbarseiten): abgerundet ausschneiden
        r = t * 2
        mask = Image.new("L", (S, S), 255)
        md = ImageDraw.Draw(mask)
        for open_a, open_b, box, corner in (
            (not n, not w, (0, 0), "tl"), (not n, not e, (S - r, 0), "tr"),
            (not s, not w, (0, S - r), "bl"), (not s, not e, (S - r, S - r), "br")):
            if open_a and open_b:
                md.rectangle((box[0], box[1], box[0] + r, box[1] + r), fill=0)
                ox, oy = (0, 0) if corner == "tl" else (-r, 0) if corner == "tr" else (0, -r) if corner == "bl" else (-r, -r)
                md.pieslice((box[0] + ox, box[1] + oy, box[0] + ox + 2 * r, box[1] + oy + 2 * r),
                            {"tl": 180, "tr": 270, "bl": 90, "br": 0}[corner],
                            {"tl": 270, "tr": 360, "bl": 180, "br": 90}[corner], fill=255)
        c.putalpha(mask)
        c = c.resize((CELL, CELL), Image.LANCZOS)
        sheet.paste(c, ((idx % 4) * CELL, (idx // 4) * CELL))
    return sheet


def fence_sheet() -> Image.Image:
    """Zaun: Latten-/Riegel-Draufsicht, Arme zu verbundenen Nachbarn, Mittelpfosten."""
    S = CELL * SS
    sheet = Image.new("RGBA", (4 * CELL, 4 * CELL), (0, 0, 0, 0))
    wood, wood_d = (150, 118, 80, 255), (96, 72, 48, 255)
    for idx in range(16):
        n, e, s, w = (idx & 1) > 0, (idx & 2) > 0, (idx & 4) > 0, (idx & 8) > 0
        c = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(c)
        m, rw = S // 2, 5 * SS
        arms = []
        if n: arms.append((m - rw, 0, m + rw, m))
        if s: arms.append((m - rw, m, m + rw, S))
        if w: arms.append((0, m - rw, m, m + rw))
        if e: arms.append((m, m - rw, S, m + rw))
        for a in arms:
            d.rectangle(a, fill=wood, outline=DARK, width=SS)
        pr = 8 * SS
        d.rectangle((m - pr, m - pr, m + pr, m + pr), fill=wood_d, outline=DARK, width=SS)
        d.rectangle((m - pr + 3 * SS, m - pr + 3 * SS, m + pr - 3 * SS, m + pr - 3 * SS), fill=wood)
        sheet.paste(c.resize((CELL, CELL), Image.LANCZOS), ((idx % 4) * CELL, (idx // 4) * CELL))
    return sheet


def ss_canvas(w_px, h_px):
    return Image.new("RGBA", (w_px * SS, h_px * SS), (0, 0, 0, 0))


def down(im, w_px, h_px):
    return im.resize((w_px, h_px), Image.LANCZOS)


def door_leaf(w=128, h=32, damaged=False):
    """Geschlossene Tuer (Draufsicht: Blatt als Streifen mit Zarge, Fuellung, Klinke, Baendern)."""
    c = ss_canvas(w, h)
    d = ImageDraw.Draw(c)
    W, H = w * SS, h * SS
    frame, leaf, leaf_d = (88, 64, 44, 255), (152, 112, 72, 255), (122, 88, 56, 255)
    d.rectangle((0, 0, W - 1, H - 1), fill=frame, outline=DARK, width=SS)
    d.rectangle((6 * SS, 5 * SS, W - 6 * SS, H - 5 * SS), fill=leaf, outline=DARK, width=SS)
    for x0 in (16 * SS, 70 * SS):
        d.rectangle((x0, 9 * SS, x0 + 40 * SS, H - 9 * SS), fill=leaf_d, outline=(100, 72, 46, 255), width=SS)
    d.ellipse((W - 22 * SS, H // 2 - 3 * SS, W - 16 * SS, H // 2 + 3 * SS), fill=(190, 170, 90, 255), outline=DARK, width=SS)
    for x0 in (14 * SS, W - 14 * SS):
        d.rectangle((x0 - 2 * SS, 3 * SS, x0 + 2 * SS, 7 * SS), fill=(70, 70, 74, 255))
    return c


def door_open():
    """Blatt um 90 Grad ums linke Ende (Scharnier) aufgeschwenkt: 32 x 128 px, Scharnier oben."""
    leaf = door_leaf(128, 32).rotate(-90, expand=True, resample=Image.BICUBIC)  # Scharnier (links) -> oben
    return down(leaf, 32, 128)


def door_broken():
    """Aufgebrochen: Blatt in zwei schiefe Teile gesplittert, dunkle Luecke, Splitter."""
    base = door_leaf(128, 32)
    W, H = base.size
    out = ss_canvas(128, 32)
    d = ImageDraw.Draw(out)
    cut = [(78 * SS, 0), (86 * SS, 9 * SS), (74 * SS, 16 * SS), (84 * SS, 24 * SS), (76 * SS, H)]
    left = base.copy()
    ml = Image.new("L", base.size, 0)
    ImageDraw.Draw(ml).polygon([(0, 0)] + cut + [(0, H)], fill=255)
    out.paste(left, (0, 0), ml)
    right = base.rotate(7, resample=Image.BICUBIC, center=(W, H // 2), expand=False)
    mr = Image.new("L", base.size, 0)
    ImageDraw.Draw(mr).polygon([(x + 12 * SS, y) for x, y in cut] + [(W, H), (W, 0)], fill=255)
    out.paste(right, (6 * SS, 2 * SS), mr)
    d.line([(x, y) for x, y in cut], fill=DARK, width=SS * 2)
    for p in ((92, 8), (100, 24), (88, 26)):
        d.polygon([(p[0] * SS, p[1] * SS), ((p[0] + 7) * SS, (p[1] + 2) * SS), ((p[0] + 2) * SS, (p[1] + 5) * SS)],
                  fill=(152, 112, 72, 255), outline=DARK)
    return down(out, 128, 32)


def window(w=128, h=32):
    c = ss_canvas(w, h)
    d = ImageDraw.Draw(c)
    W, H = w * SS, h * SS
    d.rectangle((0, 0, W - 1, H - 1), fill=(226, 224, 216, 255), outline=DARK, width=SS)
    d.rectangle((5 * SS, 7 * SS, W - 5 * SS, H - 7 * SS), fill=(150, 182, 192, 255), outline=DARK, width=SS)
    d.rectangle((W // 2 - 2 * SS, 7 * SS, W // 2 + 2 * SS, H - 7 * SS), fill=(226, 224, 216, 255), outline=DARK, width=SS)
    for x0 in (14, 80):
        d.line([(x0 * SS, (H // SS - 8) * SS), ((x0 + 14) * SS, 8 * SS)], fill=(205, 228, 232, 255), width=SS * 2)
    return down(c, w, h)


def glass_door(w=128, h=32):
    c = ss_canvas(w, h)
    d = ImageDraw.Draw(c)
    W, H = w * SS, h * SS
    d.rectangle((0, 0, W - 1, H - 1), fill=(120, 124, 128, 255), outline=DARK, width=SS)
    for x0, x1 in ((6, 61), (67, 122)):
        d.rectangle((x0 * SS, 6 * SS, x1 * SS, H - 6 * SS), fill=(160, 196, 204, 255), outline=DARK, width=SS)
        d.line([((x0 + 8) * SS, (h - 8) * SS), ((x0 + 22) * SS, 8 * SS)], fill=(212, 234, 238, 255), width=SS * 2)
    d.rectangle((W // 2 - 14 * SS, H // 2 - 2 * SS, W // 2 - 4 * SS, H // 2 + 2 * SS), fill=(70, 72, 76, 255))
    d.rectangle((W // 2 + 4 * SS, H // 2 - 2 * SS, W // 2 + 14 * SS, H // 2 + 2 * SS), fill=(70, 72, 76, 255))
    return down(c, w, h)


def sectional_door(w_m, name):
    """Garagentor / Hoftor (Draufsicht): Segmente mit Laufschiene."""
    w, h = round(w_m * PPM), 32
    c = ss_canvas(w, h)
    d = ImageDraw.Draw(c)
    W, H = w * SS, h * SS
    if name == "door_garage":
        d.rectangle((0, 0, W - 1, H - 1), fill=(176, 176, 170, 255), outline=DARK, width=SS)
        for i in range(1, 6):
            x = i * W // 6
            d.line([(x, 3 * SS), (x, H - 3 * SS)], fill=(120, 120, 116, 255), width=SS)
        d.rectangle((4 * SS, 4 * SS, W - 4 * SS, 8 * SS), fill=(110, 110, 112, 255))
    else:  # door_gate: Metalltor mit Streben
        d.rectangle((0, 0, W - 1, H - 1), outline=DARK, width=SS * 2, fill=(70, 78, 70, 255))
        d.rectangle((4 * SS, 10 * SS, W - 4 * SS, H - 10 * SS), fill=(96, 104, 94, 255), outline=DARK, width=SS)
        for i in range(1, 16):
            x = i * W // 16
            d.line([(x, 4 * SS), (x, H - 4 * SS)], fill=DARK, width=SS)
    return down(c, w, h)


def post():
    c = ss_canvas(32, 32)
    d = ImageDraw.Draw(c)
    d.ellipse((6 * SS, 6 * SS, 26 * SS, 26 * SS), fill=(120, 120, 118, 255), outline=DARK, width=SS * 2)
    d.ellipse((11 * SS, 11 * SS, 21 * SS, 21 * SS), fill=(160, 160, 156, 255), outline=(80, 80, 80, 255), width=SS)
    return down(c, 32, 32)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    info = {}

    def save(im, name, kind, w_m, h_m, anchor, **extra):
        im.save(OUT / f"{name}.png")
        info[name] = {"file": f"{name}.png", "kind": kind, "width_m": w_m, "height_m": h_m, "anchor": anchor, **extra}

    save(wall_sheet("wand_putz", 3, 3.0, (236, 232, 222, 255)), "wall_int", "autotile", 1.0, 1.0, "topleft",
         tile_m=0.25, cols=4, rows=4, mask="N1+E2+S4+W8")
    save(wall_sheet("wand_klinker", 4, 1.6, (176, 112, 88, 255)), "wall_ext", "autotile", 1.0, 1.0, "topleft",
         tile_m=0.25, cols=4, rows=4, mask="N1+E2+S4+W8")
    save(fence_sheet(), "fence", "autotile", 1.0, 1.0, "topleft", tile_m=0.25, cols=4, rows=4, mask="N1+E2+S4+W8")
    save(door_leaf_final(), "door_closed", "sprite", 1.0, 0.25, "center")
    save(door_open(), "door_open", "sprite", 0.25, 1.0, "topleft", note="Scharnier oben; Blatt 90 Grad aufgeschwenkt")
    save(door_broken(), "door_broken", "sprite", 1.0, 0.25, "center")
    save(window(), "window", "sprite", 1.0, 0.25, "center")
    save(glass_door(), "door_glass", "sprite", 1.0, 0.25, "center")
    save(sectional_door(2.5, "door_garage"), "door_garage", "sprite", 2.5, 0.25, "center")
    save(sectional_door(3.0, "door_gate"), "door_gate", "sprite", 3.0, 0.25, "center")
    save(post(), "post", "sprite", 0.25, 0.25, "center")
    (OUT / "_procedural.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    print(len(info), "procedural assets")


def door_leaf_final():
    return down(door_leaf(128, 32), 128, 32)


if __name__ == "__main__":
    main()
