"""Nachbearbeitung: eingeschlossene Magenta-Reste (Luecken zwischen Latten/Streben), die der
Rand-Flood-Fill der Pipeline nicht entfernt, werden transparent gesetzt (weiche Rampe + Despill).

Aufruf (nach der Pipeline): python -I art/prompts/postfix_enclosed.py bench car_lift ...
"""
import sys
from pathlib import Path

from PIL import Image

SP = Path(__file__).resolve().parents[2] / "art/sprites"
for name in sys.argv[1:]:
    im = Image.open(SP / f"{name}.png").convert("RGBA")
    px = im.load()
    n = 0
    for y in range(im.height):
        for x in range(im.width):
            r, g, b, a = px[x, y]
            m = min(r, b) - g
            if a and m > 45 and r > 110 and b > 60 and g < 90:
                n += 1
                k = max(0.0, min(1.0, (m - 45) / 70.0))
                px[x, y] = (r, g, b, int(a * (1 - k)))
            elif a and m > 12 and r > 100 and b > 90:   # Randsaum: Magentaanteil abziehen
                ex = m
                px[x, y] = (max(0, r - ex), g, max(0, b - ex), a)
    # Randring um transparente Luecken: Mischpixel (Magenta x Objekt) entsaettigen
    from PIL import ImageFilter
    hole = im.getchannel("A").point(lambda v: 255 if v < 64 else 0).filter(ImageFilter.MaxFilter(3))
    hp = hole.load()
    for y in range(im.height):
        for x in range(im.width):
            r, g, b, a = px[x, y]
            if a and hp[x, y] and (r - g) > 12 and (b - g) > -4:
                avg = (r + g + b) // 3
                px[x, y] = ((r + 2 * avg) // 3, (g + 2 * avg) // 3, (b + 2 * avg) // 3, a)
    # uebrig gebliebene dunkelrosa/rote Fugenreste (Magenta x dunkle Kontur) -> dunkles Braun
    for y in range(im.height):
        for x in range(im.width):
            r, g, b, a = px[x, y]
            if a and r - g > 40 and b - g > 5 and g < 110:
                px[x, y] = (62, 48, 40, a)
    # voll transparente Pixel: neutrale Objektfarbe statt Magenta (kein Ausbluten bei Mipmaps/Skalierung)
    from PIL import ImageStat
    vis = im.getchannel("A").point(lambda v: 255 if v > 200 else 0)
    mean = tuple(int(c) for c in ImageStat.Stat(im.convert("RGB"), mask=vis).mean[:3])
    for y in range(im.height):
        for x in range(im.width):
            if px[x, y][3] == 0:
                px[x, y] = mean + (0,)
    im.save(SP / f"{name}.png")
    print(name, "magenta px made transparent:", n)
