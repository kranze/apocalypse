"""Bewertet nur die Faehigkeiten (affordances) aller Objekte neu, nach der aktuellen Verbliste.

Aufruf: python -I tools/objdb/rerate.py [--par 4] [--batch 100] [--model gpt-6-luna] [--limit N] [--apply]
Ablauf: Durchgaenge mit (id, Name, Elterntyp, bisherige Faehigkeiten) -> Codex liefert neue Liste je id.
Ergebnisse je Durchgang in runs/rerate/ (fortsetzbar). --apply schreibt sie in runs/full/objects.json
(Sicherung objects_before_rerate.json). Andere Felder bleiben unveraendert.
"""
import argparse
import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from build_schema import VERBS  # noqa: E402
from pilot import codex  # noqa: E402

OBJ = HERE / "runs" / "full" / "objects.json"
OUT = HERE / "runs" / "rerate"
NEW = ["sharpen", "paint", "open", "mill", "iron", "fish", "focus_light"]

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"], "properties": {"items": {
    "type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["id", "affordances"],
                               "properties": {"id": {"type": "string"}, "affordances": {"type": "array", "items": {
                                   "type": "object", "additionalProperties": False, "required": ["verb", "strength"],
                                   "properties": {"verb": {"type": "string", "enum": VERBS},
                                                  "strength": {"type": "number"}}}}}}}}}


def prompt(batch):
    rows = "\n".join(f"- {o['id']} | {o['name_de']} | {o['parent']} | "
                     + ", ".join(f"{a['verb']} {a['strength']:g}" for a in o["affordances"]) for o in batch)
    return f"""Bewerte für jedes Objekt die Fähigkeiten (affordances) eines realistischen Überlebensspiels neu.
Verwende nur Verben aus dieser Liste: {', '.join(VERBS)}
Neu in der Liste sind: {', '.join(NEW)} (sharpen = schärfen, paint = streichen/malen, open = öffnen ohne Gewalt
wie Dosenöffner/Flaschenöffner, mill = Getreide/Kaffee/Lebensmittel mahlen oder zerkleinern, iron = bügeln/mangeln,
fish = Fische fangen, focus_light = Licht bündeln, z. B. Lupe/Brennglas als Feuerstarter).
Regeln:
- 1–6 Fähigkeiten je Objekt, Stärke 0..1 (1 = dafür gemacht, 0,3 = geht notfalls). Auch sinnvolle Notbehelfe.
- Behalte passende bisherige Fähigkeiten, korrigiere unpassende, ergänze fehlende – besonders die neuen Verben.
- repair nur, wenn das Objekt selbst ein Reparatur-Werkzeug oder -Material ist (Werkzeug, Klebeband, Flickzeug),
  NICHT bei Ersatzteilen, die nur eingebaut werden.
- purify_water nur für echtes Entkeimen (Tabletten, Chlor, UV, Abkochen-Geräte); filter_water für Filter.
- cook nur für Geräte/Utensilien zum Zubereiten und für Zutaten, die man kochen muss; fertige Lebensmittel: eat/drink.
Gib für JEDE id genau einen Eintrag zurück (id unverändert). Nur JSON, keine Befehle ausführen.

Objekte (id | Name | Elterntyp | bisherige Fähigkeiten):
{rows}
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--par", type=int, default=4)
    ap.add_argument("--batch", type=int, default=100)
    ap.add_argument("--model", default="gpt-6-luna")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    objs = json.loads(OBJ.read_text(encoding="utf-8"))["objects"]
    todo = objs[:a.limit] if a.limit else objs
    OUT.mkdir(parents=True, exist_ok=True)
    batches = [todo[i:i + a.batch] for i in range(0, len(todo), a.batch)]

    def run(i):
        f = OUT / f"r{i:03d}.json"
        return f.exists() or codex(a.model, prompt(batches[i]), SCHEMA, f, f"R-{i:03d}")

    with ThreadPoolExecutor(a.par) as ex:
        ok = list(ex.map(run, range(len(batches))))
    print(f"{sum(ok)}/{len(batches)} Durchgaenge ok", flush=True)
    new = {}
    for f in sorted(OUT.glob("r*.json")):
        for it in json.loads(f.read_text(encoding="utf-8"))["items"]:
            aff = [x for x in it["affordances"] if x["verb"] in VERBS and 0 <= x["strength"] <= 1][:6]
            if aff:
                new[it["id"]] = aff
    hit = sum(1 for o in todo if o["id"] in new)
    print(f"neue Bewertung fuer {hit}/{len(todo)} Objekte")
    if a.apply:
        shutil.copy(OBJ, OBJ.with_name("objects_before_rerate.json"))
        for o in objs:
            if o["id"] in new:
                o["affordances"] = new[o["id"]]
        OBJ.write_text(json.dumps({"objects": objs}, ensure_ascii=False, indent=1), encoding="utf-8")
        print("uebernommen ->", OBJ)


if __name__ == "__main__":
    main()
