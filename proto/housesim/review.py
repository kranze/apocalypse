"""Review-Liste fuer vorlaeufige Aktionen (#60).

Jede vom LLM vorgeschlagene, vom Sim-Kern validierte und im Spiel vorlaeufig gueltige Definition
landet in ``proto/housesim/review/pending.jsonl`` (gitignored): Vorschlag, ausloesende Eingabe,
Ergebnis. Ein Mensch prueft und legt Werte fest:

    python -m proto.housesim.review list [--all]
    python -m proto.housesim.review show <id>
    python -m proto.housesim.review accept <id> [--as <neue_id>]   -> actions/<id>.json (Kanon)
    python -m proto.housesim.review reject <id>
    python -m proto.housesim.review edit <id>                      -> Editor, danach Revalidierung

Die Liste wird nie vom Spiel gelesen: sie beeinflusst keine laufende Sitzung. Erst die Aufnahme in
den Kanon (Datei in ``actions/``) wirkt - in der NAECHSTEN Sitzung.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from . import actions as ACT

REVIEW_DIR = Path(__file__).with_name("review")


class ReviewList:
    def __init__(self, directory=None, canon_dir=None):
        self.dir = Path(directory or REVIEW_DIR)
        self.path = self.dir / "pending.jsonl"
        self.canon_dir = Path(canon_dir or ACT.CANON_DIR)

    # -- Speicher
    def load(self):
        if not self.path.exists():
            return []
        return [json.loads(ln) for ln in self.path.read_text(encoding="utf-8").splitlines()
                if ln.strip()]

    def _save(self, entries):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries),
                       encoding="utf-8")
        tmp.replace(self.path)

    def get(self, rid):
        for e in self.load():
            if e["id"] == rid:
                return e
        raise KeyError(f"Eintrag {rid} nicht gefunden")

    # -- Schreiben aus dem Spiel
    def add(self, definition, trigger, result, seed=None, session=None, turn=None):
        entries = self.load()
        fp = ACT.fingerprint(definition)
        for e in entries:
            if e["status"] == "pending" and e["fingerprint"] == fp:
                e["uses"] = e.get("uses", 1) + 1
                e["triggers"] = (e.get("triggers", []) + [trigger[:200]])[-5:]
                self._save(entries)
                return e
        e = {"id": f"r{len(entries) + 1:04d}", "ts": datetime.now().isoformat(timespec="seconds"),
             "status": "pending", "fingerprint": fp, "seed": seed, "session": session,
             "turn": turn, "trigger": trigger[:300], "triggers": [trigger[:200]], "uses": 1,
             "definition": copy.deepcopy(definition), "result": result}
        entries.append(e)
        self._save(entries)
        return e

    # -- Entscheidungen
    def _update(self, rid, **kw):
        entries = self.load()
        for e in entries:
            if e["id"] == rid:
                e.update(kw)
                self._save(entries)
                return e
        raise KeyError(f"Eintrag {rid} nicht gefunden")

    def accept(self, rid, new_id=None):
        e = self.get(rid)
        if e["status"] != "pending":
            raise ValueError(f"{rid} ist bereits {e['status']}")
        d = copy.deepcopy(e["definition"])
        if new_id:
            d["id"] = new_id
        d["herkunft"] = "canon"
        why = ACT.validate_definition(d)
        if why:
            raise ValueError("Definition ungueltig: " + "; ".join(why))
        target = self.canon_dir / f"{d['id']}.json"
        if target.exists():
            raise ValueError(f"{target.name} existiert schon im Kanon (--as <neue_id> nutzen)")
        self.canon_dir.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self._update(rid, status="accepted", canon_file=target.name)
        return target

    def reject(self, rid, reason=""):
        e = self.get(rid)
        if e["status"] != "pending":
            raise ValueError(f"{rid} ist bereits {e['status']}")
        return self._update(rid, status="rejected", reject_reason=reason)

    def edit(self, rid, editor=None):
        """Definition in einer temporaeren JSON-Datei bearbeiten; gespeichert wird nur eine
        erneut validierte Fassung. Rueckgabe (ok, Gruende)."""
        e = self.get(rid)
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / f"edit_{rid}.json"
        tmp.write_text(json.dumps(e["definition"], ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        try:
            (editor or _default_editor)(tmp)
            try:
                d = json.loads(tmp.read_text(encoding="utf-8"))
            except ValueError as ex:
                return False, [f"kein gueltiges JSON: {ex}"]
            d["herkunft"] = "provisional"
            why = ACT.validate_definition(d)
            if why:
                return False, why
            self._update(rid, definition=d, fingerprint=ACT.fingerprint(d), edited=True)
            return True, []
        finally:
            tmp.unlink(missing_ok=True)


def _default_editor(path):
    ed = os.environ.get("VISUAL") or os.environ.get("EDITOR") or \
        ("notepad" if os.name == "nt" else "vi")
    subprocess.run(f'{ed} "{path}"', shell=True, check=False)


# ------------------------------------------------------------------ CLI
def _brief(e):
    d = e["definition"]
    return (f"{e['id']}  [{e['status']:8s}]  {d['id']:28s} {d['name']}  "
            f"(x{e.get('uses', 1)}, seed {e.get('seed')}) <- \"{e['trigger'][:50]}\"")


def main(argv=None, out=print, editor=None, review=None):
    ap = argparse.ArgumentParser(prog="python -m proto.housesim.review",
                                 description="Review vorlaeufiger Aktionen (#60)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list")
    ls.add_argument("--all", action="store_true", help="auch angenommene/abgelehnte")
    for c in ("show", "reject", "edit"):
        sub.add_parser(c).add_argument("id")
    ac = sub.add_parser("accept")
    ac.add_argument("id")
    ac.add_argument("--as", dest="new_id", default=None)
    a = ap.parse_args(argv)
    rv = review or ReviewList()
    try:
        if a.cmd == "list":
            es = [e for e in rv.load() if a.all or e["status"] == "pending"]
            for e in es:
                out(_brief(e))
            if not es:
                out("keine offenen Eintraege")
        elif a.cmd == "show":
            e = rv.get(a.id)
            out(_brief(e))
            out("ausloesend: " + " | ".join(e.get("triggers", [e["trigger"]])))
            out("Ergebnis: " + json.dumps(e["result"], ensure_ascii=False))
            out(json.dumps(e["definition"], ensure_ascii=False, indent=2))
        elif a.cmd == "accept":
            out(f"uebernommen -> {rv.accept(a.id, a.new_id)}")
        elif a.cmd == "reject":
            rv.reject(a.id)
            out(f"{a.id} verworfen")
        elif a.cmd == "edit":
            okk, why = rv.edit(a.id, editor)
            out("gespeichert" if okk else "NICHT gespeichert: " + "; ".join(why))
            return 0 if okk else 1
    except (KeyError, ValueError) as ex:
        out(f"Fehler: {ex}")
        return 1
    return 0


if __name__ == "__main__":
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(encoding="utf-8")
        except Exception:
            pass
    sys.exit(main())
