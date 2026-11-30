"""Pilot fuer die Objekt-Datenbank: Liste erzeugen, in Durchgaengen befuellen, zusammenfuehren.

Aufruf: python -I tools/objdb/pilot.py [--n 300] [--batch 30] [--par 5] [--model gpt-6-luna] [--list-only]
Ablauf:
  1. Codex erzeugt eine Objektliste (name_de + parent), Dubletten werden entfernt.
  2. Codex befuellt die Liste in Durchgaengen nach schema.json (parallel).
  3. Ergebnisse -> runs/pilot_<n>.json, Pruefung mit validate.py.
Das LLM schlaegt nur Daten vor; diese Datei ist ein Werkzeug fuer den Kanon, kein Spielpfad.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from build_schema import PARENT_DESC  # noqa: E402

CODEX = next(Path(os.environ["LOCALAPPDATA"], "OpenAI/Codex/bin").glob("*/codex.exe"))
WORK = Path(tempfile.gettempdir()) / "objdb_codex"
RUNS = HERE / "runs"

LIST_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"], "properties": {
    "items": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                         "required": ["name_de", "parent"],
                                         "properties": {"name_de": {"type": "string"},
                                                        "parent": {"type": "string", "enum": list(PARENT_DESC)}}}}}}


def parents_text():
    return "\n".join(f"- {k}: {v}" for k, v in PARENT_DESC.items())


def codex(model, prompt, schema, out, tag):
    WORK.mkdir(exist_ok=True)
    sp = WORK / f"schema_{tag}.json"
    sp.write_text(json.dumps(schema), encoding="utf-8")
    t = time.time()
    r = subprocess.run([str(CODEX), "exec", "-m", model, "-s", "read-only", "--skip-git-repo-check", "--ephemeral",
                        "-C", str(WORK), "--output-schema", str(sp), "-o", str(out), "-"],
                       input=prompt, text=True, encoding="utf-8", capture_output=True)
    ok = r.returncode == 0 and out.exists()
    print(f"  [{tag}] {'ok' if ok else 'FEHLER'} {time.time() - t:.0f}s", flush=True)
    if not ok:
        (WORK / f"err_{tag}.txt").write_text(r.stdout[-4000:] + r.stderr[-4000:], encoding="utf-8")
    return ok


def make_list(model, n):
    prompt = f"""Erstelle eine Liste von {n} verschiedenen generischen Alltagsobjekten, die man in einer deutschen
Kleinstadt der Gegenwart findet: in Wohnungen (Küche, Bad, Keller, Garage, Garten, Kinderzimmer, Büro), Läden
(Supermarkt, Apotheke, Baumarkt, Tankstelle, Elektrohandel) und Betrieben (Werkstatt, Lager, Bauernhof).
Keine Marken, keine Modellvarianten, keine Dubletten. Verteile die Objekte sinnvoll über die Elterntypen
(Häufiges und Überlebenswichtiges öfter: Werkzeug, Energie, Lebensmittel, Medizin, Camping, Küche; Exotisches selten).
Gib zu jedem Objekt den deutschen Namen und den passenden Elterntyp an. Nur JSON, keine Befehle ausführen.

Elterntypen:
{parents_text()}
"""
    out = RUNS / f"pilot_list_{n}.json"
    if not codex(model, prompt, LIST_SCHEMA, out, "list"):
        sys.exit("Listenerzeugung fehlgeschlagen")
    items = json.loads(out.read_text(encoding="utf-8"))["items"]
    seen, uniq = set(), []
    for it in items:
        k = it["name_de"].strip().lower()
        if k not in seen:
            seen.add(k)
            uniq.append(it)
    out.write_text(json.dumps({"items": uniq}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Liste: {len(items)} erzeugt, {len(uniq)} eindeutig")
    return uniq


def fill_prompt(batch):
    head = (HERE / "prompt_test.md").read_text(encoding="utf-8").split("\nObjekte:")[0]
    objs = "\n".join(f"- {it['name_de']} (Elterntyp-Vorschlag: {it['parent']})" for it in batch)
    return f"{head}\n\nElterntypen (Bedeutung):\n{parents_text()}\n\nObjekte:\n{objs}\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--batch", type=int, default=30)
    ap.add_argument("--par", type=int, default=5)
    ap.add_argument("--model", default="gpt-6-luna")
    ap.add_argument("--list-only", action="store_true")
    a = ap.parse_args()
    RUNS.mkdir(exist_ok=True)
    schema = json.loads((HERE / "schema.json").read_text(encoding="utf-8"))
    lp = RUNS / f"pilot_list_{a.n}.json"
    items = json.loads(lp.read_text(encoding="utf-8"))["items"] if lp.exists() else make_list(a.model, a.n)
    if a.list_only:
        return
    batches = [items[i:i + a.batch] for i in range(0, len(items), a.batch)]
    outs = [RUNS / f"pilot_{a.n}_b{i:02d}.json" for i in range(len(batches))]
    t = time.time()
    with ThreadPoolExecutor(a.par) as ex:
        list(ex.map(lambda i: outs[i].exists() or codex(a.model, fill_prompt(batches[i]), schema, outs[i], f"b{i:02d}"),
                    range(len(batches))))
    allobj, ids = [], set()
    for o in outs:
        if o.exists():
            for ob in json.loads(o.read_text(encoding="utf-8"))["objects"]:
                if ob["id"] in ids:
                    ob["id"] += "_2"
                ids.add(ob["id"])
                allobj.append(ob)
    dst = RUNS / f"pilot_{a.n}.json"
    dst.write_text(json.dumps({"objects": allobj}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(allobj)} Objekte aus {len(batches)} Durchgaengen in {time.time() - t:.0f}s -> {dst}")


if __name__ == "__main__":
    main()
