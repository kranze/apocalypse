"""Review-Liste fuer vorlaeufige Aktionen (#60).

Jede vom LLM vorgeschlagene, vom Sim-Kern validierte und im Spiel vorlaeufig gueltige Definition
landet in ``proto/housesim/review/pending.jsonl`` (gitignored): Vorschlag, ausloesende Eingabe,
Ergebnis. Ein Mensch prueft und legt Werte fest:

    python -m proto.housesim.review list [--all]        (Aktionsvorschlaege und Luecken getrennt)
    python -m proto.housesim.review gap-issue <id>      (Markdown-Entwurf, KEIN gh issue create)
    python -m proto.housesim.review show <id>
    python -m proto.housesim.review accept <id> [--as <neue_id>]   -> actions/<id>.json (Kanon)
    python -m proto.housesim.review reject <id>
    python -m proto.housesim.review edit <id>                      -> Editor, danach Revalidierung

Die Liste wird nie vom Spiel gelesen: sie beeinflusst keine laufende Sitzung. Erst die Aufnahme in
den Kanon (Datei in ``actions/``) wirkt - in der NAECHSTEN Sitzung.

Luecken (#61): Wuensche, fuer die es weder Aktion noch Wirkung gibt, landen als Eintrag
``kind: gap`` in derselben Datei (Wunsch, Begruendung, ausloesende Eingabe, Spielstand-Kontext,
Einordnung ``missing`` = item|source|effect|state|unclear - vom LLM vorgeschlagen, nur Hinweis).
Gleicher Wunsch -> ``uses`` wird hochgezaehlt, kein Duplikat. Eintraege ohne ``kind`` sind
Aktionsvorschlaege (aeltere Dateien).
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from . import actions as ACT

REVIEW_DIR = Path(__file__).with_name("review")


def _next_id(entries):
    """Naechste freie ID (max+1, nicht len+1: Eintraege koennen manuell entfernt worden sein)."""
    nums = [int(e["id"][1:]) for e in entries if re.fullmatch(r"r\d+", str(e.get("id", "")))]
    return f"r{max(nums, default=0) + 1:04d}"


class ReviewList:
    def __init__(self, directory=None, canon_dir=None):
        if directory is None and os.environ.get("PYTEST_CURRENT_TEST"):
            # Tests duerfen NIE in die echte Review-Liste schreiben (#62): ohne expliziten Pfad
            # landet alles in einem Wegwerfverzeichnis.
            import tempfile
            directory = tempfile.mkdtemp(prefix="housesim_review_")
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
            # Luecken-Eintraege (kind=gap) haben keinen Fingerprint.
            if e.get("status") == "pending" and e.get("fingerprint") == fp:
                e["uses"] = e.get("uses", 1) + 1
                e["triggers"] = (e.get("triggers", []) + [trigger[:200]])[-5:]
                self._save(entries)
                return e
        e = {"id": _next_id(entries), "ts": datetime.now().isoformat(timespec="seconds"),
             "status": "pending", "fingerprint": fp, "seed": seed, "session": session,
             "turn": turn, "trigger": trigger[:300], "triggers": [trigger[:200]], "uses": 1,
             "definition": copy.deepcopy(definition), "result": result}
        entries.append(e)
        self._save(entries)
        return e

    def add_gap(self, gap, trigger, context=None, seed=None, session=None, turn=None):
        """Luecke aufnehmen (oder zaehlen, wenn derselbe Wunsch schon offen ist)."""
        entries = self.load()
        key = _gap_key(gap["wish"])
        for e in entries:
            if e.get("kind") == "gap" and e["status"] == "pending" and e["gap_key"] == key:
                e["uses"] = e.get("uses", 1) + 1
                e["triggers"] = (e.get("triggers", []) + [trigger[:200]])[-5:]
                self._save(entries)
                return e
        e = {"id": _next_id(entries), "kind": "gap",
             "ts": datetime.now().isoformat(timespec="seconds"), "status": "pending",
             "gap_key": key, "seed": seed, "session": session, "turn": turn,
             "wish": gap["wish"][:200], "why": str(gap.get("why") or "")[:200],
             "missing": gap.get("missing") if gap.get("missing") in GAP_KINDS else "unclear",
             "trigger": trigger[:300], "triggers": [trigger[:200]], "uses": 1,
             "context": dict(context or {})}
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
        if e.get("kind") == "gap":
            raise ValueError(f"{rid} ist eine Luecke, kein Aktionsentwurf (gap-issue / reject)")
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
        if e.get("kind") == "gap":
            return False, ["Luecken lassen sich nicht bearbeiten"]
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


GAP_KINDS = ("item", "source", "effect", "state", "unclear")
GAP_KIND_DE = {"item": "Gegenstand/Typ", "source": "Datenquelle", "effect": "Wirkungsart",
               "state": "Objektzustand", "unclear": "unklar"}


def _gap_key(wish):
    return re.sub(r"[^a-z0-9äöüß ]", "", wish.lower()).strip()


def gap_issue_draft(e):
    """Markdown-Entwurf fuer ein GitHub-Issue. Gibt nur TEXT zurueck - legt nichts an."""
    ctx = e.get("context", {})
    miss = e.get("missing", "unclear")
    lines = [f"# v2-Proto: Luecke - {e['wish']}", "",
             "## Anlass",
             f"Wunsch des Spielers: \u201e{e['wish']}\u201c. Der Planer fand weder eine Aktion noch "
             f"eine passende Wirkung/Datenquelle (gemeldet {e.get('uses', 1)}x).", "",
             f"Begruendung des Planers: {e.get('why') or '-'}", "",
             "## Einordnung (Hinweis des LLM, ungeprueft)",
             f"Es fehlt vermutlich: **{miss}** ({GAP_KIND_DE.get(miss, miss)}).", "",
             "## Ausloesende Eingabe(n)"]
    lines += [f"- \u201e{t}\u201c" for t in e.get("triggers", [e["trigger"]])]
    lines += ["", "## Spielstand-Kontext (erste Meldung)"]
    lines += [f"- {k}: {v}" for k, v in sorted(ctx.items())] or ["- (keiner)"]
    lines += ["", f"Seed {e.get('seed')}, Sitzung {e.get('session')}, Zug {e.get('turn')}, "
              f"Review-Eintrag {e['id']}.", "",
              "## Akzeptanzkriterien",
              "- [ ] Entscheidung: neue Datenquelle / Wirkung / Gegenstand / Zustand oder bewusst nicht umsetzen",
              "- [ ] Eisernes Prinzip: Ergebnisse nur aus Daten und Sim-Kern, das LLM erfindet nichts",
              "- [ ] Tests ohne Netz (Fake-LLM), Gesamtsuite gruen", "",
              "Label: `v2-proto`"]
    return "\n".join(lines)


def _default_editor(path):
    ed = os.environ.get("VISUAL") or os.environ.get("EDITOR") or \
        ("notepad" if os.name == "nt" else "vi")
    subprocess.run(f'{ed} "{path}"', shell=True, check=False)


# ------------------------------------------------------------------ CLI
def _brief_gap(e):
    return (f"{e['id']}  [{e['status']:8s}]  Lücke ({GAP_KIND_DE.get(e.get('missing'), '?')}): "
            f"{e['wish'][:60]}  (x{e.get('uses', 1)}, seed {e.get('seed')}) "
            f"<- \"{e['trigger'][:50]}\"")


def _brief(e):
    if e.get("kind") == "gap":
        return _brief_gap(e)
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
    sub.add_parser("gap-issue").add_argument("id")
    ac = sub.add_parser("accept")
    ac.add_argument("id")
    ac.add_argument("--as", dest="new_id", default=None)
    a = ap.parse_args(argv)
    rv = review or ReviewList()
    try:
        if a.cmd == "list":
            es = [e for e in rv.load() if a.all or e["status"] == "pending"]
            acts = [e for e in es if e.get("kind") != "gap"]
            gaps = [e for e in es if e.get("kind") == "gap"]
            if not es:
                out("keine offenen Eintraege")
                return 0
            out("Aktionsvorschläge:")
            for e in acts:
                out("  " + _brief(e))
            if not acts:
                out("  (keine)")
            out("Lücken:")
            for e in gaps:
                out("  " + _brief(e))
            if not gaps:
                out("  (keine)")
        elif a.cmd == "show":
            e = rv.get(a.id)
            out(_brief(e))
            out("ausloesend: " + " | ".join(e.get("triggers", [e["trigger"]])))
            if e.get("kind") == "gap":
                out("Begründung: " + e.get("why", ""))
                out("Kontext: " + json.dumps(e.get("context", {}), ensure_ascii=False))
            else:
                out("Ergebnis: " + json.dumps(e["result"], ensure_ascii=False))
                out(json.dumps(e["definition"], ensure_ascii=False, indent=2))
        elif a.cmd == "gap-issue":
            e = rv.get(a.id)
            if e.get("kind") != "gap":
                raise ValueError(f"{a.id} ist keine Lücke")
            out(gap_issue_draft(e))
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
