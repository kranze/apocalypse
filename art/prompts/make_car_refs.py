"""Zeichnet Referenzskizzen fuer die Autos (Draufsicht, Front oben) in echten Proportionen.

Runde 1 lieferte zu schlanke Karosserien, die auf 4,5 m gestreckt wie Limousinen wirkten.
Hier: Kompaktwagen 4,2 m lang, 1,8 m breit inkl. Spiegel (Karosserie 1,74 m).
Aufruf: python -I art/prompts/make_car_refs.py  -> art/prompts/refs/ref_car_*.png
"""
from pathlib import Path
from PIL import Image, ImageDraw

OUT = Path(__file__).parent / "refs"
OUT.mkdir(exist_ok=True)
W, H = 832, 1248
PX = 247.0  # px pro Meter -> 4,2 m = 1037 px
BG = (238, 0, 240)
OL = (30, 28, 30)
GLASS = (55, 62, 72)


def m(v):
    return round(v * PX)


def car(name, paint, roof_end, rear_glass_end, rails=False):
    """Abschnitte in Metern ab Front: Haube bis 0,95, Frontscheibe bis 1,65, Dach bis roof_end,
    Heckscheibe bis rear_glass_end, Rest bis 4,2 = Heck/Kofferraum."""
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    cx = W // 2
    top = (H - m(4.2)) // 2
    y = lambda v: top + m(v)  # noqa: E731
    half = m(1.74) / 2
    # Spiegel (gesamt 1,8 m)
    for s in (-1, 1):
        x0, x1 = cx + s * (half - m(0.03)), cx + s * (half + m(0.03))
        d.rounded_rectangle((min(x0, x1), y(1.55), max(x0, x1), y(1.72)), 8, fill=paint, outline=OL, width=5)
    # Karosserie
    d.rounded_rectangle((cx - half, y(0.0), cx + half, y(4.2)), m(0.38), fill=paint, outline=OL, width=7)
    # Scheinwerfer / Rueckleuchten
    for s in (-1, 1):
        d.rounded_rectangle((min(cx + s * (half - m(0.08)), cx + s * (half - m(0.42))), y(0.05),
                             max(cx + s * (half - m(0.08)), cx + s * (half - m(0.42))), y(0.2)), 8,
                            fill=(225, 225, 210), outline=OL, width=4)
        d.rounded_rectangle((min(cx + s * (half - m(0.08)), cx + s * (half - m(0.38))), y(4.03),
                             max(cx + s * (half - m(0.08)), cx + s * (half - m(0.38))), y(4.15)), 6,
                            fill=(150, 30, 30), outline=OL, width=4)
    # Fahrgastzelle (schmaler als Karosserie)
    ch = m(1.42) / 2
    # Frontscheibe als Trapez
    d.polygon([(cx - ch + m(0.1), y(0.95)), (cx + ch - m(0.1), y(0.95)), (cx + ch, y(1.65)), (cx - ch, y(1.65))],
              fill=GLASS, outline=OL, width=5)
    # Dach
    d.rectangle((cx - ch, y(1.65), cx + ch, y(roof_end)), fill=paint, outline=OL, width=5)
    # Seitenscheiben
    for s in (-1, 1):
        xa, xb = cx + s * ch, cx + s * (ch + m(0.11))
        d.rectangle((min(xa, xb), y(1.7), max(xa, xb), y(roof_end - 0.05)), fill=GLASS, outline=OL, width=4)
    # Heckscheibe
    d.polygon([(cx - ch, y(roof_end)), (cx + ch, y(roof_end)), (cx + ch - m(0.12), y(rear_glass_end)),
               (cx - ch + m(0.12), y(rear_glass_end))], fill=GLASS, outline=OL, width=5)
    if rails:
        for s in (-1, 1):
            xr = cx + s * (ch - m(0.1))
            d.line((xr, y(1.75), xr, y(roof_end - 0.1)), fill=(60, 60, 60), width=10)
    # Haubenfalze
    for s in (-1, 1):
        d.line((cx + s * m(0.45), y(0.25), cx + s * m(0.55), y(0.9)), fill=OL, width=3)
    im.save(OUT / f"ref_{name}.png")


car("car_rot", (165, 55, 45), 3.3, 3.85)                # Kompakt-Schraegheck
car("car_blau", (40, 90, 120), 3.3, 3.85)               # Kompakt-Schraegheck
car("car_grau", (165, 168, 168), 3.6, 3.95, rails=True)  # Kombi
car("car_weiss", (225, 220, 205), 2.95, 3.45)           # Stufenheck
car("car_orange", (205, 105, 40), 3.3, 3.85)            # Kompakt-Schraegheck (Garage Starthaus)
