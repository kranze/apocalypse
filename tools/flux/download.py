"""Laedt FLUX.2 [klein] 4B (offizielles Repo) in tools/flux/hf_cache, fortsetzbar.

Aufruf: tools/flux/.venv/Scripts/python.exe tools/flux/download.py
Nur die Teile, die diffusers braucht (ohne die zusaetzliche Einzeldatei flux-2-klein-4b.safetensors).
"""
import os
from pathlib import Path

os.environ.setdefault("HF_HOME", str(Path(__file__).resolve().parent / "hf_cache"))
from huggingface_hub import snapshot_download  # noqa: E402

path = snapshot_download("black-forest-labs/FLUX.2-klein-4B", ignore_patterns=["flux-2-klein-4b.safetensors", "*.md"],
                         max_workers=2)
print("fertig:", path)
