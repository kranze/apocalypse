"""Macht eine Grok-Textur nahtlos (Half-Shift-Blend), wenn die Pipeline sichtbare Naht meldet.

Aufruf: python -I art/prompts/make_seamless.py <name>
Original wird nach art/raw/round4/orig/<name>_grok.jpg verschoben, die nahtlose Fassung ersetzt <name>.jpg.
"""
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageChops

raw = Path(__file__).resolve().parents[2] / "art/raw/round4"
name = sys.argv[1]
src = raw / f"{name}.jpg"
(raw / "orig").mkdir(exist_ok=True)
if not (raw / "orig" / f"{name}_grok.jpg").exists():
    shutil.copy(src, raw / "orig" / f"{name}_grok.jpg")
im = Image.open(raw / "orig" / f"{name}_grok.jpg").convert("RGB")
w, h = im.size
shift = ImageChops.offset(im, w // 2, h // 2)


def ramp(n):
    out = []
    for i in range(n):
        t = 1 - abs(2 * i / (n - 1) - 1)          # 0 am Rand, 1 in der Mitte
        t = min(1.0, t * 2.2)                      # Mitte bleibt weitgehend Original
        out.append(int(255 * t * t * (3 - 2 * t)))  # smoothstep
    return out


mx = Image.new("L", (w, h))
mx.putdata([a * b // 255 for b in ramp(h) for a in ramp(w)])
Image.composite(im, shift, mx).save(src, quality=93)
print("seamless", name)
