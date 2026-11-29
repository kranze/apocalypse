"""Zeichnet die Referenzskizzen fuer die Figuren (Draufsicht, Blick nach oben, KEINE Nasenspitze).

Blickrichtung zeigt sich ueber Ohren (leicht hinter der Kopfmitte) und Haaransatz (hellere Stirnpartie
oben am Kopf). Aufruf: python -I art/prompts/make_refs.py  -> art/prompts/refs/*.png
"""
from pathlib import Path
from PIL import Image, ImageDraw

OUT = Path(__file__).parent / "refs"
OUT.mkdir(exist_ok=True)
S = 1024
BG = (238, 0, 240)
SKIN = (222, 178, 140)


def figure(name, jacket, hair, hair_front, pack, walking, extra=None):
    im = Image.new("RGB", (S, S), BG)
    d = ImageDraw.Draw(im)
    cx, cy = S // 2, S // 2 + 20
    outline = (30, 25, 25)
    # Rucksack (hinter den Schultern = unten)
    if pack:
        d.rounded_rectangle((cx - 120, cy + 10, cx + 120, cy + 190), 36, fill=pack, outline=outline, width=6)
    # Arme (an den Seiten, leicht nach vorn gebeugt)
    fwd_l, fwd_r = (-30, -40) if walking else (-10, -10)
    # linker Arm (Bild links) vorn beim Gehen, rechter hinten
    la = (cx - 205, cy - 50 + fwd_l, cx - 140, cy + 100 + fwd_l)
    ra = (cx + 140, cy - 50 - fwd_l * 0 + (35 if walking else fwd_r), cx + 205, cy + 100 + (35 if walking else fwd_r))
    for a in (la, ra):
        d.rounded_rectangle(a, 32, fill=jacket, outline=outline, width=6)
    # Haende
    d.ellipse((la[0] + 2, la[1] - 30, la[2] - 2, la[1] + 30), fill=SKIN, outline=outline, width=5)
    d.ellipse((ra[0] + 2, ra[1] - 30, ra[2] - 2, ra[1] + 30), fill=SKIN, outline=outline, width=5)
    # Schultern/Oberkoerper
    d.ellipse((cx - 190, cy - 85, cx + 190, cy + 130), fill=jacket, outline=outline, width=6)
    # Ohren (leicht hinter der Kopfmitte)
    d.ellipse((cx - 98, cy - 52, cx - 64, cy - 8), fill=SKIN, outline=outline, width=4)
    d.ellipse((cx + 64, cy - 52, cx + 98, cy - 8), fill=SKIN, outline=outline, width=4)
    # Kopf mit Haaren
    d.ellipse((cx - 82, cy - 100, cx + 82, cy + 62), fill=hair, outline=outline, width=6)
    # Haaransatz vorn: hellere Stirnpartie als Bogen oben
    d.pieslice((cx - 70, cy - 92, cx + 70, cy + 10), 200, 340, fill=hair_front, outline=None)
    if extra == "ponytail":
        d.ellipse((cx - 28, cy + 50, cx + 28, cy + 140), fill=hair, outline=outline, width=5)
    if extra == "beanie":
        d.ellipse((cx - 84, cy - 102, cx + 84, cy + 64), fill=(200, 150, 40), outline=outline, width=6)
        d.arc((cx - 60, cy - 80, cx + 60, cy + 40), 0, 360, fill=(150, 105, 25), width=5)
    im.save(OUT / f"ref_{name}.png")


TEAL, RUST, GREYOLIVE = (30, 110, 125), (160, 70, 45), (110, 115, 90)
BROWNHAIR, BROWNF = (60, 40, 30), (95, 65, 48)
BLOND, BLONDF = (190, 150, 80), (215, 180, 110)
GREY, GREYF = (120, 120, 118), (150, 150, 146)
CANVAS = (125, 90, 55)
figure("figur_spieler", TEAL, BROWNHAIR, BROWNF, CANVAS, False)
figure("figur_spieler_geh", TEAL, BROWNHAIR, BROWNF, CANVAS, True)
figure("figur_gefaehrte", RUST, BLOND, BLONDF, (95, 100, 60), False, "ponytail")
figure("figur_gefaehrte_geh", RUST, BLOND, BLONDF, (95, 100, 60), True, "ponytail")
figure("figur_ueberlebender", GREYOLIVE, GREY, GREYF, None, False, "beanie")
print("ok")
