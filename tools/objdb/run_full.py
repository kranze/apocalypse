"""Grosser Lauf fuer die Objekt-Datenbank (bis zu 10.000 Objekte), fortsetzbar.

Aufruf: python -I tools/objdb/run_full.py [--total 10000] [--par 8] [--batch 30] [--model gpt-6-luna]
                                          [--only-lists] [--limit-parents N]
Phase 1: Objektliste je Elterntyp (Zielmenge aus build_schema.TARGETS, skaliert auf --total),
         in Abschnitten von max. 100 Namen; bereits erzeugte Namen des Elterntyps werden mitgegeben.
Phase 2: Befuellen in Durchgaengen (je Elterntyp gruppiert) nach schema.json.
Phase 3: Zusammenfuehren nach runs/full/objects.json (globale Dubletten nach Name und ID entfernt).
Jeder Teilschritt schreibt eine eigene Datei; ein Neustart ueberspringt Vorhandenes.
"""
import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from build_schema import PARENT_DESC, TARGETS, VERBS  # noqa: E402
from pilot import LIST_SCHEMA, codex  # noqa: E402

OUT = HERE / "runs" / "full"
CHUNK = 100


def norm(name):
    return re.sub(r"[^a-z0-9äöüß]+", " ", name.lower()).strip()


def list_prompt(parent, n, have):
    known = "; ".join(have[-300:]) if have else "(noch keine)"
    return f"""Erstelle {n} verschiedene generische Alltagsobjekte des Elterntyps „{parent}“ ({PARENT_DESC[parent]}),
wie man sie in einer deutschen Kleinstadt der Gegenwart findet (Wohnungen, Läden, Werkstätten, Betriebe, Bauernhöfe).
Keine Marken, keine bloßen Größen- oder Farbvarianten; echte Unterschiede in Funktion, Material oder Inhalt.
Häufiges und Überlebenswichtiges zuerst. Alle Objekte bekommen den Elterntyp „{parent}“.
Diese gibt es schon, NICHT wiederholen: {known}
Nur JSON, keine Befehle ausführen."""


def gen_lists(a, targets):
    def one(parent):
        n_target = targets[parent]
        items, k = [], 0
        while len(items) < n_target and k < 8:
            f = OUT / "lists" / f"{parent}_{k:02d}.json"
            n = min(CHUNK, n_target - len(items))
            if not f.exists():
                codex(a.model, list_prompt(parent, n, [i["name_de"] for i in items]), LIST_SCHEMA, f, f"L-{parent}-{k}")
            if f.exists():
                seen = {norm(i["name_de"]) for i in items}
                for it in json.loads(f.read_text(encoding="utf-8"))["items"]:
                    if norm(it["name_de"]) not in seen:
                        seen.add(norm(it["name_de"]))
                        items.append({"name_de": it["name_de"], "parent": parent})
            k += 1
        return parent, items[:n_target]

    (OUT / "lists").mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(a.par) as ex:
        res = dict(ex.map(one, list(targets)))
    seen, allitems = set(), []
    for p in targets:
        for it in res[p]:
            if norm(it["name_de"]) not in seen:
                seen.add(norm(it["name_de"]))
                allitems.append(it)
    (OUT / "list.json").write_text(json.dumps({"items": allitems}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Liste: {len(allitems)} Objekte", flush=True)
    return allitems


def fill_prompt(batch):
    head = (HERE / "prompt_test.md").read_text(encoding="utf-8").split("\nObjekte:")[0]
    parents = sorted({it["parent"] for it in batch})
    pd = "\n".join(f"- {p}: {PARENT_DESC[p]}" for p in parents)
    objs = "\n".join(f"- {it['name_de']}" for it in batch)
    return (f"{head}\n\nElterntyp (fest vorgegeben, so übernehmen):\n{pd}\n\nVerbliste für affordances: "
            f"{', '.join(VERBS)}\n\nObjekte (Elterntyp {', '.join(parents)}):\n{objs}\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--total", type=int, default=10000)
    ap.add_argument("--par", type=int, default=8)
    ap.add_argument("--batch", type=int, default=30)
    ap.add_argument("--model", default="gpt-6-luna")
    ap.add_argument("--only-lists", action="store_true")
    ap.add_argument("--limit-parents", type=int, default=0, help="nur die ersten N Elterntypen (Kurztest)")
    a = ap.parse_args()
    scale = a.total / sum(TARGETS.values())
    targets = {p: max(5, round(n * scale)) for p, n in TARGETS.items()}
    if a.limit_parents:
        targets = dict(list(targets.items())[:a.limit_parents])
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    items = gen_lists(a, targets)
    print(f"Phase 1 fertig nach {time.time() - t0:.0f}s", flush=True)
    if a.only_lists:
        return
    schema = json.loads((HERE / "schema.json").read_text(encoding="utf-8"))
    batches = []
    for p in targets:
        grp = [it for it in items if it["parent"] == p]
        batches += [(p, i // a.batch, grp[i:i + a.batch]) for i in range(0, len(grp), a.batch)]
    (OUT / "batches").mkdir(exist_ok=True)

    def run(b):
        p, i, grp = b
        f = OUT / "batches" / f"{p}_{i:02d}.json"
        return f.exists() or codex(a.model, fill_prompt(grp), schema, f, f"F-{p}-{i}")

    with ThreadPoolExecutor(a.par) as ex:
        ok = list(ex.map(run, batches))
    print(f"Phase 2: {sum(ok)}/{len(batches)} Durchgaenge ok nach {time.time() - t0:.0f}s", flush=True)
    objs, ids, names = [], set(), set()
    for f in sorted((OUT / "batches").glob("*.json")):
        p = f.stem.rsplit("_", 1)[0]
        for o in json.loads(f.read_text(encoding="utf-8"))["objects"]:
            if norm(o["name_de"]) in names:
                continue
            names.add(norm(o["name_de"]))
            o["parent"] = p if p in PARENT_DESC else o["parent"]
            base, n = o["id"], 2
            while o["id"] in ids:
                o["id"] = f"{base}_{n}"
                n += 1
            ids.add(o["id"])
            objs.append(o)
    (OUT / "objects.json").write_text(json.dumps({"objects": objs}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Fertig: {len(objs)} Objekte -> {OUT / 'objects.json'} ({time.time() - t0:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
