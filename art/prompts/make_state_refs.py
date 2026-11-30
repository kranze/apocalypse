"""Referenzskizzen fuer Leichen (4 Darstellungen) und Haustiere (Draufsicht, Kopf oben).

Zurueckhaltend nach Welt-Bibel: keine Details, keine Verletzungen. Aufruf:
python -I art/prompts/make_state_refs.py  -> art/prompts/refs/ref_corpse_*.png, ref_pet_*.png
"""
from pathlib import Path
from PIL import Image, ImageDraw

OUT = Path(__file__).parent / "refs"
OUT.mkdir(exist_ok=True)
BG = (238, 0, 240)
OL = (30, 28, 30)


def canvas(w, h):
    im = Image.new("RGB", (w, h), BG)
    return im, ImageDraw.Draw(im)


def lying(d, cx, top, cloth, skin, hair, pale=False):
    """Mensch auf dem Ruecken, Kopf oben; 1,8 m = 1000 px."""
    k = 1000 / 1.8
    m = lambda v: round(v * k)  # noqa: E731
    # Beine
    for s in (-1, 1):
        d.rounded_rectangle((cx + s * m(0.03) - (m(0.14) if s < 0 else 0), top + m(0.95),
                             cx + s * m(0.03) + (m(0.14) if s > 0 else 0), top + m(1.75)), 30,
                            fill=(70, 75, 95), outline=OL, width=6)
    # Arme
    for s in (-1, 1):
        x0 = cx + s * m(0.24)
        d.rounded_rectangle((min(x0, x0 + s * m(0.1)), top + m(0.28), max(x0, x0 + s * m(0.1)), top + m(0.95)), 26,
                            fill=cloth, outline=OL, width=6)
        d.ellipse((min(x0, x0 + s * m(0.1)), top + m(0.9), max(x0, x0 + s * m(0.1)), top + m(1.02)),
                  fill=skin, outline=OL, width=5)
    # Rumpf
    d.rounded_rectangle((cx - m(0.23), top + m(0.25), cx + m(0.23), top + m(1.0)), 60, fill=cloth, outline=OL, width=7)
    # Kopf (Haare oben, Gesicht nur als ruhige helle Flaeche ohne Details)
    d.ellipse((cx - m(0.1), top + m(0.02), cx + m(0.1), top + m(0.26)), fill=skin, outline=OL, width=6)
    d.pieslice((cx - m(0.1), top + m(0.02), cx + m(0.1), top + m(0.26)), 180, 360, fill=hair)


def corpse(name, mode):
    im, d = canvas(832, 1248)
    cx, top = 416, 124
    if mode == "covered":
        d.rounded_rectangle((cx - 175, top + 10, cx + 175, top + 990), 120, fill=(150, 140, 120), outline=OL, width=8)
        for y in range(top + 120, top + 950, 150):
            d.arc((cx - 160, y - 40, cx + 160, y + 60), 200, 340, fill=(120, 110, 95), width=6)
    elif mode == "fresh":
        lying(d, cx, top, (90, 110, 130), (225, 205, 190), (90, 70, 50))
    elif mode == "decayed":
        d.ellipse((cx - 260, top + 120, cx + 260, top + 1000), fill=(95, 85, 70))  # dunkler Fleck darunter
        lying(d, cx, top, (85, 85, 80), (150, 140, 110), (70, 60, 50))
    else:  # skeleton
        lying(d, cx, top, (110, 105, 95), (215, 205, 180), (215, 205, 180))
    im.save(OUT / f"ref_{name}.png")


def dog():
    im, d = canvas(832, 1248)
    cx = 416
    c, dark = (165, 120, 70), (120, 85, 50)
    d.ellipse((cx - 150, 380, cx + 150, 900), fill=c, outline=OL, width=8)          # Rumpf
    d.ellipse((cx - 95, 200, cx + 95, 400), fill=c, outline=OL, width=8)            # Kopf
    d.ellipse((cx - 30, 150, cx + 30, 230), fill=dark, outline=OL, width=6)         # Schnauze
    for s in (-1, 1):
        d.ellipse((cx + s * 95 - 40, 230, cx + s * 95 + 40, 330), fill=dark, outline=OL, width=6)  # Ohren
        d.ellipse((cx + s * 150 - 35, 450, cx + s * 150 + 35, 560), fill=c, outline=OL, width=6)   # Vorderbeine
        d.ellipse((cx + s * 140 - 35, 760, cx + s * 140 + 35, 870), fill=c, outline=OL, width=6)   # Hinterbeine
    d.rounded_rectangle((cx - 18, 880, cx + 18, 1080), 18, fill=c, outline=OL, width=6)  # Schwanz
    im.save(OUT / "ref_pet_dog.png")


def cat():
    im, d = canvas(832, 1248)
    cx = 416
    c, dark = (120, 120, 125), (80, 80, 85)
    d.ellipse((cx - 120, 420, cx + 120, 860), fill=c, outline=OL, width=8)
    d.ellipse((cx - 85, 260, cx + 85, 440), fill=c, outline=OL, width=8)
    for s in (-1, 1):
        d.polygon([(cx + s * 30, 285), (cx + s * 85, 250), (cx + s * 80, 330)], fill=dark, outline=OL)
    d.arc((cx - 160, 760, cx + 60, 1040), 300, 100, fill=OL, width=40)
    d.arc((cx - 160, 760, cx + 60, 1040), 300, 100, fill=c, width=26)
    for y in (500, 580, 660):
        d.line((cx - 60, y, cx + 60, y), fill=dark, width=10)
    im.save(OUT / "ref_pet_cat.png")


def cage():
    im, d = canvas(1248, 832)
    d.rounded_rectangle((200, 180, 1048, 652), 20, fill=(215, 200, 160), outline=OL, width=8)  # Streu
    for x in range(200, 1050, 40):
        d.line((x, 180, x, 652), fill=(150, 150, 150), width=5)                           # Gitter
    d.ellipse((540, 360, 700, 480), fill=(200, 150, 90), outline=OL, width=6)             # Hamster
    d.rectangle((260, 230, 380, 330), fill=(120, 80, 50), outline=OL, width=6)             # Haeuschen
    d.ellipse((850, 520, 930, 600), fill=(90, 140, 200), outline=OL, width=5)              # Wassernapf
    d.rounded_rectangle((200, 180, 1048, 652), 20, outline=OL, width=10)
    im.save(OUT / "ref_pet_cage.png")


for nm, md in (("corpse_covered", "covered"), ("corpse_fresh", "fresh"), ("corpse_decayed", "decayed"),
               ("corpse_skeleton", "skeleton")):
    corpse(nm, md)
dog()
cat()
cage()
