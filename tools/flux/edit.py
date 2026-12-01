"""Skizze -> Spielgrafik mit FLUX.2 [klein] 4B (lokal), gleiche Eingaben wie die Grok-Runden.

Aufruf: tools/flux/.venv/Scripts/python.exe tools/flux/edit.py <name> [<name> ...] [--steps 4] [--seed 0] [--no-offload]
<name> = Asset-Name mit art/prompts/refs/ref_<name>.png und art/prompts/batch*_<name>.md (Prompt).
Ergebnis: tools/flux/out/<name>.png, Messwerte in tools/flux/out/report.json.
"""
import argparse
import glob
import json
import os
import re
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
os.environ.setdefault("HF_HOME", str(HERE / "hf_cache"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")

import torch  # noqa: E402
from diffusers import Flux2KleinPipeline  # noqa: E402
from PIL import Image  # noqa: E402


def prompt_for(name):
    files = sorted(glob.glob(str(REPO / "art/prompts" / f"batch*_{name}.md")))
    if not files:
        raise SystemExit(f"kein Prompt fuer {name}")
    t = Path(files[-1]).read_text(encoding="utf-8")
    instr = re.search(r'Instruction for image_edit[^"]*"(.+?)"', t, re.S)
    desc = [p for p in t.split("\n\n") if p.startswith("The sketch shows")]
    return " ".join(desc + ([instr.group(1)] if instr else [])).replace("\n", " ")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="+")
    ap.add_argument("--steps", type=int, default=4)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--no-offload", action="store_true")
    ap.add_argument("--nf4", action="store_true", help="4-Bit-Quantisierung, alles im VRAM")
    ap.add_argument("--tag", default="", help="Suffix fuer Ausgabedateien")
    a = ap.parse_args()
    out = HERE / "out"
    out.mkdir(exist_ok=True)
    t0 = time.time()
    repo = "black-forest-labs/FLUX.2-klein-4B"
    if a.nf4:
        # 4-Bit (NF4) fuer Bildmodell und Text-Encoder: passt zusammen in 8 GB VRAM, kein Offload
        from diffusers import BitsAndBytesConfig as DBnB
        from diffusers import Flux2Transformer2DModel
        from transformers import Qwen3ForCausalLM
        from transformers import BitsAndBytesConfig as TBnB
        q = dict(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16)
        tr = Flux2Transformer2DModel.from_pretrained(repo, subfolder="transformer", torch_dtype=torch.bfloat16,
                                                     quantization_config=DBnB(**q))
        te = Qwen3ForCausalLM.from_pretrained(repo, subfolder="text_encoder", torch_dtype=torch.bfloat16,
                                       quantization_config=TBnB(**q))
        pipe = Flux2KleinPipeline.from_pretrained(repo, transformer=tr, text_encoder=te, torch_dtype=torch.bfloat16)
        pipe.to("cuda")
    else:
        pipe = Flux2KleinPipeline.from_pretrained(repo, torch_dtype=torch.bfloat16)
        if a.no_offload:
            pipe.to("cuda")
        else:
            pipe.enable_model_cpu_offload()
    load_s = time.time() - t0
    rep_path = out / "report.json"
    rep = json.loads(rep_path.read_text()) if rep_path.exists() else {}
    for name in a.names:
        ref = Image.open(REPO / "art/prompts/refs" / f"ref_{name}.png").convert("RGB")
        w, h = (ref.width // 16) * 16, (ref.height // 16) * 16
        ref = ref.resize((w, h))
        torch.cuda.reset_peak_memory_stats()
        t = time.time()
        img = pipe(image=ref, prompt=prompt_for(name), height=h, width=w, guidance_scale=1.0,
                   num_inference_steps=a.steps, generator=torch.Generator("cuda").manual_seed(a.seed)).images[0]
        dt = time.time() - t
        img.save(out / f"{name}{a.tag}.png")
        rep[name + a.tag] = dict(nf4=a.nf4, seconds=round(dt, 1), vram_peak_gb=round(torch.cuda.max_memory_allocated() / 1e9, 2),
                         steps=a.steps, size=[w, h], offload=not a.no_offload, load_seconds=round(load_s, 1))
        print(name, rep[name + a.tag], flush=True)
    rep_path.write_text(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
