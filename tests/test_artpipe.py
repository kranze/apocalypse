"""Tests fuer tools/artpipe (synthetische Bilder, keine externen Dateien)."""
from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.artpipe import pipeline as ap  # noqa: E402

MAGENTA = (255, 0, 255)
GREEN = (40, 120, 60)


def sprite_on(bg, size=(100, 80), box=(30, 20, 70, 60), color=GREEN):
    im = Image.new("RGB", size, bg)
    ImageDraw.Draw(im).rectangle(box, fill=color)
    return im


def jpeg_roundtrip(im, q=90):
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=q)
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def test_magenta_key_removes_background_keeps_object():
    im = jpeg_roundtrip(sprite_on(MAGENTA))
    out = ap.chroma_key(im, "magenta")
    assert out.getpixel((2, 2))[3] == 0
    assert out.getpixel((97, 77))[3] == 0
    r, g, b, a = out.getpixel((50, 40))
    assert a == 255
    assert all(abs(c - e) <= 6 for c, e in zip((r, g, b), GREEN))


def test_interior_key_like_pixels_not_connected_are_kept():
    im = sprite_on(MAGENTA)
    ImageDraw.Draw(im).rectangle((45, 35, 55, 45), fill=MAGENTA)  # eingeschlossen
    out = ap.chroma_key(im, "magenta")
    assert out.getpixel((2, 2))[3] == 0
    assert out.getpixel((50, 40))[3] == 255
    assert out.getpixel((50, 40))[:3] == MAGENTA


def test_despill_reduces_fringe():
    im = sprite_on(MAGENTA, color=(30, 30, 30)).filter(ImageFilter.GaussianBlur(1.5))
    rgb = im.convert("RGB")
    alpha = ap.build_alpha(rgb, "magenta")
    raw = rgb.convert("RGBA")
    raw.putalpha(alpha)
    before = ap.fringe_score(ap.trim(raw), "magenta")
    after = ap.fringe_score(ap.trim(ap.chroma_key(rgb, "magenta")), "magenta")
    assert before > 0.2
    assert after < before / 4
    assert after < 0.05


def test_scaling_hits_target_pixels():
    im = sprite_on(MAGENTA, size=(200, 160), box=(40, 30, 160, 130))
    rep, out = ap.process_image(im, "x", {"kind": "sprite", "width_m": 0.5, "height_m": 0.25})
    assert out.size == (64, 32) and out.mode == "RGBA"
    assert rep["size_px"] == [64, 32]
    # keep_aspect: passt in die Box, Abweichung wird gemeldet
    rep2, out2 = ap.process_image(im, "x", {"kind": "sprite", "width_m": 1.0, "height_m": 1.0,
                                            "keep_aspect": True})
    assert out2.size == (128, round(100 * 128 / 120))
    assert rep2["aspect_dev_pct"] == pytest.approx(20.0, abs=0.5)
    assert any("aspect" in w for w in rep2["warnings"])


def _tex(fn, n=128):
    im = Image.new("RGB", (n, n))
    px = im.load()
    for y in range(n):
        for x in range(n):
            px[x, y] = fn(x, y)
    return im


def test_texture_seam_score():
    n = 128
    tileable = _tex(lambda x, y: (int(128 + 100 * math.sin(2 * math.pi * 2 * x / n)),
                                  int(128 + 100 * math.cos(2 * math.pi * 3 * y / n)), 90), n)
    gradient = _tex(lambda x, y: (x * 2, y * 2, 90), n)
    assert ap.seam_score(tileable) < 0.02
    assert ap.seam_score(gradient) > 0.3


def test_texture_process_square_and_warning():
    wide = _tex(lambda x, y: (x * 2, y * 2, 90), 128).resize((200, 128))
    rep, out = ap.process_image(wide, "boden", {"kind": "texture", "tile_m": 2.0})
    assert out.size == (256, 256)
    assert any("seam" in w for w in rep["warnings"])


def test_white_mode():
    im = sprite_on((255, 255, 255), color=(180, 40, 40))
    out = ap.chroma_key(jpeg_roundtrip(im), "white")
    assert out.getpixel((3, 3))[3] == 0
    r, g, b, a = out.getpixel((50, 40))
    assert a == 255 and abs(r - 180) <= 6


def test_report_warns_when_touching_border():
    im = sprite_on(MAGENTA, box=(0, 20, 60, 60))
    rep, _ = ap.process_image(im, "x", {"kind": "sprite", "width_m": 0.5, "height_m": 0.3})
    assert rep["touches_border"] is True
    assert any("border" in w for w in rep["warnings"])
    ok, _ = ap.process_image(sprite_on(MAGENTA), "x",
                             {"kind": "sprite", "width_m": 0.4, "height_m": 0.4, "keep_aspect": True})
    assert not any("border" in w for w in ok["warnings"])


def test_unknown_file_and_run_end_to_end(tmp_path):
    src, out = tmp_path / "src", tmp_path / "out"
    src.mkdir()
    sprite_on(MAGENTA, size=(200, 100), box=(20, 20, 180, 80)).save(src / "mystery.jpg")
    sprite_on(MAGENTA, size=(100, 100), box=(20, 20, 80, 80)).save(src / "sofa.png")
    _tex(lambda x, y: (x * 2, y * 2, 0)).save(src / "boden_holz.png")
    reps = {r["name"]: r for r in ap.run(src, out, ap.DEFAULT_MANIFEST, "magenta")}
    assert reps["mystery"]["size_px"][0] == 128  # laengere Seite = 1 m
    assert any("manifest" in w for w in reps["mystery"]["warnings"])
    assert reps["sofa"]["size_px"] == [256, 115]
    assert reps["boden_holz"]["size_px"] == [256, 256]
    assert (out / "mystery.png").exists()
    assert (out / "previews" / "contact_sheet.png").exists()
    assert len(json.loads((out / "report.json").read_text(encoding="utf-8"))) == 3


def test_auto_key_detects_off_magenta_noisy_background():
    import random
    rnd = random.Random(1)
    bg = (224, 8, 140)
    im = sprite_on(bg)
    px = im.load()
    for y in range(im.size[1]):
        for x in range(im.size[0]):
            if px[x, y] == bg:
                px[x, y] = tuple(max(0, min(255, c + rnd.randint(-12, 12))) for c in bg)
    color, noise = ap.border_key(im)
    assert all(abs(c - e) <= 3 for c, e in zip(color, bg))
    assert 6 <= noise <= 24
    out = ap.chroma_key(im, "auto")
    assert out.getpixel((2, 2))[3] == 0
    assert out.getpixel((50, 40))[3] == 255
    rep, _ = ap.process_image(im, "x", {"kind": "sprite", "width_m": 0.3, "height_m": 0.3}, "auto")
    assert rep["key_color"].startswith("#")
