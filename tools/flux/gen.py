"""Freies Prompten mit FLUX.2 [klein] 4B (lokal, 4 Bit).

Beispiele (aus dem Repo-Ordner):
  tools\\flux\\.venv\\Scripts\\python.exe tools\\flux\\gen.py "a rusty bicycle seen exactly from above, drawn game art, flat magenta background"
  tools\\flux\\.venv\\Scripts\\python.exe tools\\flux\\gen.py "paint this sketch as finished game art" --ref skizze.png
  tools\\flux\\.venv\\Scripts\\python.exe tools\\flux\\gen.py "..." --w 768 --h 1024 --seed 7 --n 4 --style

Ohne Prompt-Argument fragt das Skript interaktiv nach Prompts (Modell bleibt geladen, leere Eingabe beendet).
Ergebnisse: tools/flux/out/gen_<zeit>_<seed>.png. Mehrere --ref sind erlaubt (Bild + Stilvorlage).
--style haengt den Stilanker des Projekts an (Draufsicht, gezeichnet, flacher Magenta-Hintergrund).
"""
import argparse
import os
import re
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
os.environ.setdefault("HF_HOME", str(HERE / "hf_cache"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")

import torch  # noqa: E402
from diffusers import BitsAndBytesConfig as DBnB  # noqa: E402
from diffusers import Flux2KleinPipeline, Flux2Transformer2DModel  # noqa: E402
from PIL import Image  # noqa: E402
from transformers import BitsAndBytesConfig as TBnB  # noqa: E402
from transformers import Qwen3ForCausalLM  # noqa: E402

REPO_ID = "black-forest-labs/FLUX.2-klein-4B"


def style_anchor():
    """STYLE-Konstante aus art/prompts/build_prompts.py (ohne den Hinweis an Grok am Anfang)."""
    t = (REPO / "art/prompts/build_prompts.py").read_text(encoding="utf-8")
    m = re.search(r"STYLE = \((.*?)\)\n", t, re.S)
    if not m:
        return ("exact top-down view from the ceiling, drawn clean illustration style with clear dark outlines, "
                "flat colours with subtle shading, muted palette, no cast shadow, flat pure magenta #FF00FF background")
    s = "".join(re.findall(r'"(.*?)"', m.group(1)))
    return re.sub(r"^STYLE \([^)]*\):\s*", "", s)


def load():
    q = dict(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16)
    tr = Flux2Transformer2DModel.from_pretrained(REPO_ID, subfolder="transformer", torch_dtype=torch.bfloat16,
                                                 quantization_config=DBnB(**q))
    te = Qwen3ForCausalLM.from_pretrained(REPO_ID, subfolder="text_encoder", torch_dtype=torch.bfloat16,
                                          quantization_config=TBnB(**q))
    pipe = Flux2KleinPipeline.from_pretrained(REPO_ID, transformer=tr, text_encoder=te, torch_dtype=torch.bfloat16)
    return pipe.to("cuda")


def run(pipe, prompt, a):
    refs = [Image.open(r).convert("RGB") for r in a.ref]
    kw = {}
    if refs:
        kw["image"] = refs if len(refs) > 1 else refs[0]
    if a.style:
        prompt = f"{prompt}. {style_anchor()}"
    out = HERE / "out"
    out.mkdir(exist_ok=True)
    for k in range(a.n):
        seed = a.seed + k
        t = time.time()
        img = pipe(prompt=prompt, height=a.h // 16 * 16, width=a.w // 16 * 16, guidance_scale=1.0,
                   num_inference_steps=a.steps, generator=torch.Generator("cuda").manual_seed(seed), **kw).images[0]
        f = out / f"gen_{time.strftime('%H%M%S')}_{seed}.png"
        img.save(f)
        print(f"-> {f}  ({time.time() - t:.0f} s)", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("prompt", nargs="?")
    ap.add_argument("--ref", action="append", default=[], help="Referenzbild (mehrfach moeglich)")
    ap.add_argument("--w", type=int, default=1024)
    ap.add_argument("--h", type=int, default=1024)
    ap.add_argument("--steps", type=int, default=4)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--n", type=int, default=1, help="Anzahl Varianten (Seed hochzaehlend)")
    ap.add_argument("--style", action="store_true", help="Stilanker des Projekts anhaengen")
    a = ap.parse_args()
    print("Lade Modell (4 Bit) ...", flush=True)
    pipe = load()
    if a.prompt:
        run(pipe, a.prompt, a)
        return
    while True:
        try:
            p = input("Prompt> ").strip()
        except EOFError:
            break
        if not p:
            break
        run(pipe, p, a)


if __name__ == "__main__":
    main()
