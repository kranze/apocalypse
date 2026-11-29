"""Sprite-Pipeline: JPEG vom Bildgenerator -> freigestelltes PNG (RGBA) mit Metermass.

Schritte je Sprite: Key-Distanz -> Alpha (weiche Rampe, nur randverbundener
Hintergrund) -> Despill -> Trim -> (Rotation) -> Skalierung (LANCZOS) -> PNG.
Texturen: Quadrat-Crop, Skalierung auf tile_m, Nahtpruefung.
Nur Pillow, keine weiteren Abhaengigkeiten.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageStat

PPM = 128  # Pixel pro Meter (0,25 m Kachel = 32 px)
KEYS = {"magenta": (255, 0, 255), "white": (255, 255, 255)}
EXTS = {".jpg", ".jpeg", ".png", ".webp"}

KEY_LO = 36            # Distanz <= LO: voll transparent
KEY_HI = 96            # Distanz >= HI: voll deckend
ASPECT_WARN_PCT = 15.0
FRINGE_WARN = 0.08
SEAM_WARN = 0.04
DEFAULT_MANIFEST = Path(__file__).with_name("assets.json")


# ---------------------------------------------------------------- Keying

def key_distance(rgb: Image.Image, key: tuple[int, int, int]) -> Image.Image:
    """Chebyshev-Distanz jedes Pixels zur Keyfarbe (L-Bild, 0 = exakt Key)."""
    ds = [ImageChops.difference(b, Image.new("L", rgb.size, k))
          for b, k in zip(rgb.split(), key)]
    return ImageChops.lighter(ImageChops.lighter(ds[0], ds[1]), ds[2])


def border_key(rgb: Image.Image, band: int = 3) -> tuple[tuple[int, int, int], float]:
    """Keyfarbe = Median des aeusseren Bandes; Rauschen = 2x Median der Chebyshev-Distanz."""
    w, h = rgb.size
    b = max(1, min(band, w // 2, h // 2))
    strips = [rgb.crop((0, 0, w, b)), rgb.crop((0, h - b, w, h)),
              rgb.crop((0, b, b, h - b)), rgb.crop((w - b, b, w, h - b))]
    pix = [p for st in strips for p in st.get_flattened_data()]
    med = tuple(sorted(p[c] for p in pix)[len(pix) // 2] for c in range(3))
    dist = sorted(max(abs(p[0] - med[0]), abs(p[1] - med[1]), abs(p[2] - med[2])) for p in pix)
    return med, 2.0 * dist[len(dist) // 2]  # robust gegen Objekte am Rand


def resolve_key(rgb: Image.Image, key="auto", lo=None, hi=None):
    """Gibt (keyfarbe, lo, hi, rauschen) zurueck.

    key: "auto" (gemessen), "magenta"/"white" (Hinweis: gemessen, falls nah genug,
    sonst exakter Hinweis), oder ein RGB-Tupel. Schwellen relativ zum Rauschen.
    """
    if isinstance(key, tuple):
        color, noise = key, 0.0
    else:
        color, noise = border_key(rgb)
        if key in KEYS and max(abs(a - b) for a, b in zip(color, KEYS[key])) > 100:
            color, noise = KEYS[key], 0.0  # Rand passt nicht zum Hinweis -> Fallback
    if lo is None:
        lo = min(70, max(KEY_LO, round(2.5 * noise)))
    if hi is None:
        hi = lo + (KEY_HI - KEY_LO)
    return color, lo, hi, noise


def _is_magenta(color) -> bool:
    return min(color[0], color[2]) - color[1] > 80


def build_alpha(rgb: Image.Image, key="auto", lo=None, hi=None) -> Image.Image:
    """Alpha aus Key-Distanz. Nur randverbundene Keyflaechen werden transparent."""
    color, lo, hi, _ = resolve_key(rgb, key, lo, hi)
    d = key_distance(rgb, color)
    mask = d.point(lambda v: 255 if v < hi else 0)
    w, h = mask.size
    px = mask.load()
    seeds = ([(x, 0) for x in range(w)] + [(x, h - 1) for x in range(w)]
             + [(0, y) for y in range(h)] + [(w - 1, y) for y in range(h)])
    for xy in seeds:
        if px[xy] == 255:
            ImageDraw.floodfill(mask, xy, 128)
    connected = mask.point(lambda v: 255 if v == 128 else 0)
    span = max(1, hi - lo)
    ramp = d.point([max(0, min(255, round((i - lo) * 255 / span))) for i in range(256)])
    # randverbunden: Rampe, sonst deckend
    return ImageChops.lighter(ramp, ImageChops.invert(connected))


def _positions(mask: Image.Image):
    w = mask.size[0]
    for m in re.finditer(b"\xff", mask.tobytes()):
        i = m.start()
        yield i % w, i // w


def despill(rgb: Image.Image, alpha: Image.Image, key="magenta") -> Image.Image:
    """Randpixel (alpha < 255 und 2 px Umgebung) vom Key-Anteil befreien.

    1. Entmischen: C = (P - (1-a)K) / a   (fuer teiltransparente Pixel)
    2. Magenta: Ueberschuss von min(R,B) ueber G von R und B abziehen.
    Innenpixel bleiben unveraendert.
    """
    k = KEYS[key] if isinstance(key, str) else key
    magenta = _is_magenta(k)
    band = alpha.point(lambda v: 255 if v < 255 else 0).filter(ImageFilter.MaxFilter(5))
    out = rgb.copy()
    po, pa = out.load(), alpha.load()
    for x, y in _positions(band):
        a = pa[x, y] / 255.0
        r, g, b = po[x, y]
        if a < 1.0:
            s = max(a, 0.15)
            r = (r - (1 - a) * k[0]) / s
            g = (g - (1 - a) * k[1]) / s
            b = (b - (1 - a) * k[2]) / s
            r, g, b = (max(0.0, min(255.0, c)) for c in (r, g, b))
        if magenta:
            ex = min(r, b) - g
            if ex > 0:
                r -= ex
                b -= ex
        po[x, y] = (int(round(r)), int(round(g)), int(round(b)))
    return out


def chroma_key(img: Image.Image, key="auto", lo=None, hi=None) -> Image.Image:
    """Komplettes Freistellen: RGBA mit weichem Alpha und entspilltem Rand."""
    rgb = img.convert("RGB")
    color, lo, hi, _ = resolve_key(rgb, key, lo, hi)
    alpha = build_alpha(rgb, color, lo, hi)
    clean = despill(rgb, alpha, color)
    # voll transparente Pixel: mittlere Objektfarbe statt Key (kein Ausbluten)
    vis = alpha.point(lambda v: 255 if v > 200 else 0)
    if vis.getbbox():
        mean = tuple(int(c) for c in ImageStat.Stat(clean, mask=vis).mean[:3])
        clean.paste(Image.new("RGB", clean.size, mean),
                    mask=alpha.point(lambda v: 255 if v == 0 else 0))
    out = clean.convert("RGBA")
    out.putalpha(alpha)
    return out


def touches_border(alpha: Image.Image, thresh: int = 128) -> bool:
    w, h = alpha.size
    strips = [alpha.crop((0, 0, w, 1)), alpha.crop((0, h - 1, w, h)),
              alpha.crop((0, 0, 1, h)), alpha.crop((w - 1, 0, w, h))]
    return any(s.point(lambda v: 255 if v > thresh else 0).getbbox() for s in strips)


def trim(img: Image.Image) -> Image.Image:
    bbox = img.getchannel("A").point(lambda v: 255 if v > 16 else 0).getbbox()
    return img.crop(bbox) if bbox else img


# ---------------------------------------------------------------- Metriken

def fringe_score(img: Image.Image, key="magenta") -> float:
    """Anteil keyfarbener Pixel unter den randnahen, sichtbaren Pixeln."""
    a = img.getchannel("A")
    near = a.point(lambda v: 255 if v < 128 else 0).filter(ImageFilter.MaxFilter(5))
    vis = a.point(lambda v: 255 if v >= 32 else 0)
    edge = ImageChops.multiply(near, vis)
    px = img.load()
    k = KEYS[key] if isinstance(key, str) else key
    magenta = _is_magenta(k)
    total = hit = 0
    for x, y in _positions(edge):
        r, g, b = px[x, y][:3]
        total += 1
        if magenta:
            hit += (min(r, b) - g) > 40
        else:
            hit += max(abs(r - k[0]), abs(g - k[1]), abs(b - k[2])) < 20
    return hit / total if total else 0.0


def transparent_share(img: Image.Image) -> float:
    a = img.getchannel("A")
    zero = a.point(lambda v: 255 if v == 0 else 0)
    return ImageStat.Stat(zero).mean[0] / 255.0


def _mean_diff(a: Image.Image, b: Image.Image) -> float:
    return sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3


def seam_score(img: Image.Image) -> float:
    """Kantendifferenz gegenueberliegender Raender, abzueglich natuerlicher
    Nachbar-Pixel-Varianz (0 = nahtlos, ~1 = harte Naht)."""
    img = img.convert("RGB")
    w, h = img.size
    scores = []
    # (Rand A, Rand B, Nachbar von A, Nachbar von B)
    for ea, eb, na, nb in (
        ((0, 0, 1, h), (w - 1, 0, w, h), (1, 0, 2, h), (w - 2, 0, w - 1, h)),
        ((0, 0, w, 1), (0, h - 1, w, h), (0, 1, w, 2), (0, h - 2, w, h - 1)),
    ):
        edge = _mean_diff(img.crop(ea), img.crop(eb))
        adj = (_mean_diff(img.crop(ea), img.crop(na))
               + _mean_diff(img.crop(eb), img.crop(nb))) / 2
        scores.append(max(0.0, edge - adj) / 255.0)
    return sum(scores) / len(scores)


# ---------------------------------------------------------------- Verarbeitung

def fit_size(sw: int, sh: int, tw: int, th: int, keep_aspect: bool) -> tuple[int, int]:
    if keep_aspect:
        s = min(tw / sw, th / sh)
        return max(1, round(sw * s)), max(1, round(sh * s))
    return tw, th


def process_image(img: Image.Image, name: str, spec: dict | None, key="auto"):
    """Verarbeitet ein Quellbild. Gibt (report, ergebnisbild) zurueck."""
    known = spec is not None
    warnings: list[str] = []
    if not known:
        spec = {"kind": "sprite", "width_m": 1.0, "height_m": 1.0, "keep_aspect": True}
        warnings.append("not in manifest: processed as sprite, longer side 1 m")
    kind = spec.get("kind", "sprite")
    report: dict = {"name": name, "kind": kind}

    if kind == "texture":
        rgb = img.convert("RGB")
        w, h = rgb.size
        s = min(w, h)
        left, top = (w - s) // 2, (h - s) // 2
        rgb = rgb.crop((left, top, left + s, top + s))
        px = max(1, round(spec["tile_m"] * PPM))
        out = rgb.resize((px, px), Image.LANCZOS)
        sc = seam_score(out)
        report.update(size_px=[px, px], target_px=[px, px], aspect_dev_pct=0.0,
                      seam_score=round(sc, 4), fringe_score=None, transparent_share=0.0)
        if sc > SEAM_WARN:
            warnings.append(f"texture seam visible (score {sc:.3f} > {SEAM_WARN})")
        report["warnings"] = warnings
        return report, out

    rgb_src = img.convert("RGB")
    color, lo, hi, noise = resolve_key(rgb_src, key)
    keyed = chroma_key(rgb_src, color, lo, hi)
    report.update(key_color="#%02X%02X%02X" % color, key_noise=round(noise, 1), key_lo=lo, key_hi=hi)
    border = touches_border(keyed.getchannel("A"))
    if border:
        warnings.append("object touches image border (probably cropped by the generator)")
    obj = trim(keyed)
    rot = spec.get("rotate_deg")
    if rot:
        obj = trim(obj.rotate(rot, resample=Image.BICUBIC, expand=True))
    sw, sh = obj.size
    tw, th = round(spec["width_m"] * PPM), round(spec["height_m"] * PPM)
    nw, nh = fit_size(sw, sh, tw, th, bool(spec.get("keep_aspect")))
    out = obj.resize((nw, nh), Image.LANCZOS)
    dev = abs((sw / sh) / (tw / th) - 1) * 100 if known else None
    fr = fringe_score(out, color)
    report.update(size_px=[nw, nh], target_px=[tw, th],
                  aspect_dev_pct=None if dev is None else round(dev, 1),
                  fringe_score=round(fr, 4), transparent_share=round(transparent_share(out), 4),
                  touches_border=border)
    if dev is not None and dev > ASPECT_WARN_PCT:
        warnings.append(f"aspect deviation {dev:.1f}% > {ASPECT_WARN_PCT:.0f}%")
    if fr > FRINGE_WARN:
        warnings.append(f"fringe score {fr:.3f} > {FRINGE_WARN}")
    report["warnings"] = warnings
    return report, out


# ---------------------------------------------------------------- Vorschau

DARK, LIGHT = (38, 40, 46), (205, 200, 190)
PAD = 24
GAP = 10
LABEL_H = 20
SHEET_BG, SHEET_MAX_W = (70, 70, 70), 2000


def _checker(size, c1=(210, 210, 210), c2=(150, 150, 150), cell=16):
    im = Image.new("RGB", size, c1)
    d = ImageDraw.Draw(im)
    for y in range(0, size[1], cell):
        for x in range(0, size[0], cell):
            if (x // cell + y // cell) % 2:
                d.rectangle((x, y, x + cell - 1, y + cell - 1), fill=c2)
    return im


def shadow_mask(alpha: Image.Image, offset_m=0.06, blur_px=5, opacity=0.35) -> Image.Image:
    """Synthetischer Schlagschatten aus dem Alpha (rechts unten versetzt)."""
    off = round(offset_m * PPM)
    sh = Image.new("L", alpha.size, 0)
    sh.paste(alpha, (off, off))
    sh = sh.filter(ImageFilter.GaussianBlur(blur_px))
    return sh.point(lambda v: int(v * opacity))


def render_panel(sprite: Image.Image, floor) -> Image.Image:
    w, h = sprite.size[0] + 2 * PAD, sprite.size[1] + 2 * PAD
    bg = floor if isinstance(floor, Image.Image) else Image.new("RGB", (w, h), floor)
    bg = bg.convert("RGBA")
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    layer.paste(sprite, (PAD, PAD))
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 255))
    shadow.putalpha(shadow_mask(layer.getchannel("A")))
    return Image.alpha_composite(Image.alpha_composite(bg, shadow), layer).convert("RGB")


def render_tiled(tex: Image.Image) -> Image.Image:
    w, h = tex.size
    im = Image.new("RGB", (2 * w, 2 * h))
    for yy in (0, h):
        for xx in (0, w):
            im.paste(tex, (xx, yy))
    return im


def contact_sheet(items: list[tuple[dict, Image.Image]]) -> Image.Image:
    font = ImageFont.load_default(size=13)
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    cells = []
    for rep, img in items:
        if rep["kind"] == "texture":
            panels = [render_tiled(img)]
            label = f'{rep["name"]}  {img.size[0]}px  seam {rep["seam_score"]:.3f}  (2x2)'
        else:
            psize = (img.size[0] + 2 * PAD, img.size[1] + 2 * PAD)
            panels = [render_panel(img, DARK), render_panel(img, LIGHT),
                      render_panel(img, _checker(psize))]
            dev = rep["aspect_dev_pct"]
            label = (f'{rep["name"]}  {img.size[0]}x{img.size[1]}px  aspect '
                     + ("n/a" if dev is None else f"{dev:.1f}%"))
        pw = sum(p.size[0] for p in panels) + GAP * (len(panels) - 1)
        tw = int(probe.textlength(label, font=font))
        cells.append((panels, label, max(pw, tw), max(p.size[1] for p in panels) + LABEL_H))
    # Shelf-Packing
    placed, x, y, rowh, width = [], GAP, GAP, 0, GAP
    for c in cells:
        if x + c[2] + GAP > SHEET_MAX_W and x > GAP:
            x, y, rowh = GAP, y + rowh + GAP, 0
        placed.append((x, y, c))
        x += c[2] + GAP
        rowh = max(rowh, c[3])
        width = max(width, x)
    sheet = Image.new("RGB", (width, y + rowh + GAP), SHEET_BG)
    d = ImageDraw.Draw(sheet)
    for x, y, (panels, label, _, _) in placed:
        d.text((x, y), label, fill=(240, 240, 240), font=font)
        px = x
        for p in panels:
            sheet.paste(p, (px, y + LABEL_H))
            px += p.size[0] + GAP
    return sheet


# ---------------------------------------------------------------- Lauf / CLI

def run(src: Path, out: Path, manifest_path: Path = DEFAULT_MANIFEST,
        key="auto") -> list[dict]:
    src, out = Path(src), Path(out)
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    (out / "previews").mkdir(parents=True, exist_ok=True)
    reports, items = [], []
    for f in sorted(src.iterdir()):
        if f.suffix.lower() not in EXTS:
            continue
        with Image.open(f) as im:
            im.load()
            rep, res = process_image(im, f.stem, manifest.get(f.stem), key)
        rep["file"] = f.name
        res.save(out / f"{f.stem}.png")
        reports.append(rep)
        items.append((rep, res))
    if items:
        contact_sheet(items).save(out / "previews" / "contact_sheet.png")
    (out / "report.json").write_text(json.dumps(reports, indent=2), encoding="utf-8")
    return reports


def print_report(reports: list[dict]) -> None:
    for r in reports:
        extra = (f"seam={r['seam_score']}" if r["kind"] == "texture"
                 else f"key={r['key_color']}(noise {r['key_noise']}) aspect_dev={r['aspect_dev_pct']}% fringe={r['fringe_score']} "
                      f"transparent={r['transparent_share']}")
        print(f"{r['name']:<16} {r['kind']:<8} {r['size_px'][0]}x{r['size_px'][1]}px  {extra}")
        for w in r["warnings"]:
            print(f"    WARN: {w}")
    n = sum(len(r["warnings"]) for r in reports)
    print(f"{len(reports)} assets, {n} warnings")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tools.artpipe", description=__doc__)
    ap.add_argument("--src", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    ap.add_argument("--key", choices=["auto"] + sorted(KEYS), default="auto",
                    help="auto: measure from border; magenta/white: hint + fallback")
    a = ap.parse_args(argv)
    print_report(run(a.src, a.out, a.manifest, a.key))
    return 0
