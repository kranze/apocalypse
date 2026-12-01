"""Uebersichtsbild einer exportierten Welt (PNG, nur Pillow; Entwicklungswerkzeug, #81).

    python -m proto.worldgen.osmworld.overview <start_area.json> <out.png> [scale]

Zeichnet Boden/Struktur des Weltrasters und jeden Frame gedreht (Kachel fuer Kachel), dazu
Objekte und Portale (rot = Welt-Anker, blau = Frame-Anker)."""
from __future__ import annotations

import base64
import json
import math
import sys

GROUND = {"grass": (122, 164, 92), "park_grass": (98, 168, 98), "asphalt": (72, 72, 78),
          "sidewalk": (176, 174, 168), "path": (205, 190, 150), "driveway": (150, 148, 146),
          "lot": (132, 132, 138), "floor": (214, 196, 160), "canopy": (190, 190, 200),
          "buffer": (110, 150, 85), "carport": (170, 160, 150), "roof": (164, 87, 63)}
STRUCT = {"wall": (38, 38, 42), "door": (230, 140, 40), "window": (110, 200, 235),
          "fence": (140, 100, 60), "hedge": (50, 110, 50), "tree": (30, 100, 40),
          "post": (90, 90, 90)}


def _dec(s):
    return base64.b64decode(s)


def render(data, path, scale=3):
    from PIL import Image, ImageDraw
    n = data["width"]
    lg, ls = data["legend"]["ground"], data["legend"]["struct"]
    gcol = [GROUND.get(nm, (255, 0, 255)) for nm in lg]
    scol = [None if nm in ("", "frame") else STRUCT.get(nm, (255, 0, 255)) for nm in ls]
    g, s = _dec(data["ground"]), _dec(data["struct"])
    img = Image.new("RGB", (n * scale, n * scale))
    px = img.load()
    for y in range(n):
        for x in range(n):
            c = scol[s[y * n + x]] if s[y * n + x] else None
            if lg[g[y * n + x]] == "roof":               # massives Gebaeude: Dach statt schwarz
                c = None
            c = c or gcol[g[y * n + x]]
            for dy in range(scale):
                for dx in range(scale):
                    px[x * scale + dx, y * scale + dy] = c
    d = ImageDraw.Draw(img)
    objs = {}
    for o in data["objects"]:
        objs.setdefault(o.get("frame"), []).append(o)
    for o in objs.get(None, []):
        d.rectangle([o["x"] * scale, o["y"] * scale, (o["x"] + o["w"]) * scale,
                     (o["y"] + o["h"]) * scale], fill=(180, 130, 90))
    for fr in data.get("frames", []):
        w, h = fr["width"], fr["height"]
        c, sn = math.cos(math.radians(fr["angle"])), math.sin(math.radians(fr["angle"]))
        ox, oy = fr["origin"]
        fg, fs = _dec(fr["ground"]), _dec(fr["struct"])

        def tw(lx, ly):
            return ((ox + c * lx - sn * ly) * scale, (oy + sn * lx + c * ly) * scale)
        for ly in range(h):
            for lx in range(w):
                i = ly * w + lx
                col = scol[fs[i]] if fs[i] else None
                col = col or gcol[fg[i]]
                d.polygon([tw(lx, ly), tw(lx + 1, ly), tw(lx + 1, ly + 1), tw(lx, ly + 1)], fill=col)
        for o in objs.get(fr["id"], []):
            d.polygon([tw(o["x"], o["y"]), tw(o["x"] + o["w"], o["y"]),
                       tw(o["x"] + o["w"], o["y"] + o["h"]), tw(o["x"], o["y"] + o["h"])],
                      fill=(170, 125, 95) if o["type"] != "car" else (90, 110, 160))
        for p in fr["portals"]:
            a = tw(p["local"][0] + 1, p["local"][1] + 1)
            d.ellipse([a[0] - 2, a[1] - 2, a[0] + 2, a[1] + 2], fill=(40, 60, 255))
            wx, wy = (p["world"][0] + 1) * scale, (p["world"][1] + 1) * scale
            d.ellipse([wx - 2, wy - 2, wx + 2, wy + 2], fill=(255, 30, 30))
            d.line([a, (wx, wy)], fill=(255, 255, 0), width=1)
    ps = data.get("player_start")
    if ps:
        fid = data.get("player_start_frame")
        if fid is None:
            x, y = ps
        else:
            fr = data["frames"][fid]
            c, sn = math.cos(math.radians(fr["angle"])), math.sin(math.radians(fr["angle"]))
            x = fr["origin"][0] + c * (ps[0] + 1) - sn * (ps[1] + 1)
            y = fr["origin"][1] + sn * (ps[0] + 1) + c * (ps[1] + 1)
        r = 5
        d.ellipse([x * scale - r, y * scale - r, x * scale + r, y * scale + r],
                  outline=(255, 0, 255), width=2)
    img.save(path)
    return path


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        wd = json.load(f)
    print(render(wd, sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 3))
