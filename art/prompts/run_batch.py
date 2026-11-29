"""Fuehrt einen Grok-Batch isoliert aus und kopiert die Ergebnisse nach art/raw/round4/.

Aufruf: python -I art/prompts/run_batch.py <batch> [image_gen|image_edit]
Sicheres Muster: nur das genannte Tool, kein --yolo, keine Websuche, keine Subagenten.
Fuer image_edit liegen die Referenz-PNGs unter art/prompts/refs/ und werden in den Arbeitsordner kopiert.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path

repo = Path(__file__).resolve().parents[2]
batch = sys.argv[1]
tool = sys.argv[2] if len(sys.argv) > 2 else "image_gen"
work = Path(tempfile.gettempdir()) / f"grok_r4_{batch}"
if work.exists():
    shutil.rmtree(work)
work.mkdir(parents=True)
if tool == "image_edit":
    # nur EINE Referenz pro Lauf (sonst vermischt image_edit alle Skizzen im Arbeitsordner)
    shutil.copy(repo / "art/prompts/refs" / f"ref_{batch.split('batch8_')[1]}.png", work)
grok = Path(os.environ["USERPROFILE"]) / ".grok/bin/grok.exe"
subprocess.run([str(grok), "--prompt-file", str(repo / f"art/prompts/{batch}.md"), "--cwd", str(work),
                "--tools", tool, "--allow", tool, "--no-memory", "--disable-web-search",
                "--no-subagents", "--max-turns", "40"], check=False)
enc = urllib.parse.quote(str(work), safe="")
sess = Path(os.environ["USERPROFILE"]) / ".grok/sessions" / enc
last = max((d for d in sess.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime)
dest = repo / "art/raw/round4"
dest.mkdir(parents=True, exist_ok=True)
# image_edit nennt das Ergebnis 1.jpg; bei einer einzelnen Referenz ist der Name = Referenzname ohne "ref_".
files = sorted((last / "images").glob("*.*"))
for f in files:
    target = batch.split("batch8_")[1] + f.suffix if tool == "image_edit" else f.name
    shutil.copy(f, dest / target)
    print("copied", f.name, "->", target)
