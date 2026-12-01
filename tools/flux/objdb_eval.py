"""Phase-1-Auswertung: Rohbilder -> artpipe -> QA-Zahlen + Kontaktboegen.

Aufruf: python -I tools/flux/objdb_eval.py [--variants A A2 B C]
Eingabe tools/flux/out/objdb/<variante>/<id>.png, Ausgabe art/tests/flux_objdb/.
"""
import argparse
import json
import statistics as st
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE))

from PIL import Image, ImageDraw  # noqa: E402

import objdb_gen as g  # noqa: E402
from tools.artpipe import pipeline  # noqa: E402

OUT = REPO / "art/tests/flux_objdb"
CELL = 230
BG = (110, 112, 116)


def run_variant(v, db, raw_root, work):
    src = work / f"src_{v}"
    src.mkdir(parents=True, exist_ok=True)
    for f in (raw_root / v).glob("*.png"):
        g.clean_border(Image.open(f)).save(src / f.name)
    manifest = {i: {"kind": "sprite", "width_m": db[i]["size_m"]["w"], "height_m": db[i]["size_m"]["d"],
                    "keep_aspect": True} for i in g.TESTSET}
    mp = work / f"manifest_{v}.json"
    mp.write_text(json.dumps(manifest), encoding="utf-8")
    out = work / v
    reps = pipeline.run(src, out, mp, "auto")
    return {r["name"]: r for r in reps}, out


def sheet(items, title, cols=5):
    rows = (len(items) + cols - 1) // cols
    W, H = cols * (CELL + 8) + 8, rows * (CELL + 30) + 40
    im = Image.new("RGB", (W, H), (70, 70, 70))
    d = ImageDraw.Draw(im)
    d.text((8, 8), title, fill=(255, 255, 255))
    for n, (label, spr) in enumerate(items):
        x, y = 8 + (n % cols) * (CELL + 8), 32 + (n // cols) * (CELL + 30)
        d.rectangle((x, y, x + CELL, y + CELL), fill=BG)
        if spr is not None:
            s = min((CELL - 8) / spr.width, (CELL - 8) / spr.height)
            t = spr.resize((max(1, round(spr.width * s)), max(1, round(spr.height * s))), Image.LANCZOS)
            im.paste(t, (x + (CELL - t.width) // 2, y + (CELL - t.height) // 2), t)
        d.text((x, y + CELL + 4), label, fill=(255, 255, 255))
    return im


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--variants", nargs="+", default=["A", "A2", "B", "C"])
    ap.add_argument("--raw", type=Path, default=HERE / "out/objdb")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    work = HERE / "out/objdb_pipe"
    work.mkdir(parents=True, exist_ok=True)
    db = g.load_db()
    timings = json.loads((a.raw / "timings.json").read_text())
    summary, sprites = {}, {}
    for v in a.variants:
        reps, out = run_variant(v, db, a.raw, work)
        items = []
        for i in g.TESTSET:
            r = reps.get(i)
            p = out / f"{i}.png"
            spr = Image.open(p).convert("RGBA") if p.exists() else None
            sprites[(v, i)] = spr
            lab = f"{i[:22]}"
            if r:
                lab += f" a{r['aspect_dev_pct']}% f{r['fringe_score']}" + (" B" if r["touches_border"] else "")
            items.append((lab, spr))
        sheet(items, f"Variante {v}  (a=Aspekt-Abw., f=Fringe, B=beruehrt Rand)").save(OUT / f"sheet_{v}.png")
        rs = list(reps.values())
        ts = [t for k, t in timings.items() if k.startswith(v + "/")]
        summary[v] = dict(
            n=len(rs),
            sec_per_img=round(st.median(ts), 1), sec_max=round(max(ts), 1),
            aspect_dev_median=round(st.median(r["aspect_dev_pct"] for r in rs), 1),
            aspect_dev_gt15=sum(r["aspect_dev_pct"] > 15 for r in rs),
            fringe_mean=round(st.mean(r["fringe_score"] for r in rs), 4),
            fringe_warn=sum(r["fringe_score"] > pipeline.FRINGE_WARN for r in rs),
            touches_border=sum(bool(r["touches_border"]) for r in rs),
            transparent_median=round(st.median(r["transparent_share"] for r in rs), 3),
            key_noise_median=round(st.median(r["key_noise"] for r in rs), 1),
            key_not_magenta=sum(not pipeline._is_magenta(tuple(int(r["key_color"][k:k + 2], 16) for k in (1, 3, 5)))
                                for r in rs),
        )
        summary[v]["per_object"] = {r["name"]: dict(aspect=r["aspect_dev_pct"], fringe=r["fringe_score"],
                                                    transp=r["transparent_share"], border=r["touches_border"],
                                                    key=r["key_color"]) for r in rs}
    # Vergleichsbogen: Zeilen = Objekte, Spalten = Varianten
    cw = 200
    vs = a.variants
    W, H = 150 + len(vs) * (cw + 6), 28 + len(g.TESTSET) * (cw + 6)
    cmp_ = Image.new("RGB", (W, H), (70, 70, 70))
    d = ImageDraw.Draw(cmp_)
    for c, v in enumerate(vs):
        d.text((150 + c * (cw + 6) + 4, 8), v, fill=(255, 255, 255))
    for r_, i in enumerate(g.TESTSET):
        y = 28 + r_ * (cw + 6)
        d.text((4, y + cw // 2), i[:24], fill=(255, 255, 255))
        for c, v in enumerate(vs):
            x = 150 + c * (cw + 6)
            d.rectangle((x, y, x + cw, y + cw), fill=BG)
            s_ = sprites[(v, i)]
            if s_:
                k = min((cw - 8) / s_.width, (cw - 8) / s_.height)
                t = s_.resize((max(1, round(s_.width * k)), max(1, round(s_.height * k))), Image.LANCZOS)
                cmp_.paste(t, (x + (cw - t.width) // 2, y + (cw - t.height) // 2), t)
    cmp_.save(OUT / "compare_all.png")
    (OUT / "qa_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    for v, s in summary.items():
        print(v, {k: x for k, x in s.items() if k != "per_object"})


if __name__ == "__main__":
    main()
