"""Tests fuer den spielbaren Text-Client (#59) - OHNE Netz (Stub-Planer, Fake-Narrator)."""
import json

import pytest

from proto.housesim import play as P
from proto.housesim.intent import RulePlanner
from proto.housesim.sim import DAY


def run_game(inputs, tmp_path, seed=42, narrator=None, confirm=False, planner=None):
    it = iter(inputs)
    out = []

    def inp(prompt=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError

    g = P.Game(seed, planner or RulePlanner(), narrator, inp=inp, out=out.append,
               log_dir=tmp_path, confirm=confirm)
    g.run()
    return g, "\n".join(out)


def records(g):
    return [json.loads(ln) for ln in g.log_path.read_text(encoding="utf-8").splitlines()]


def test_intro_status_and_meta(tmp_path):
    g, txt = run_game(["/hilfe", "/status", "/ideen", "/notiz hier gelangweilt", "/foo",
                       "/ende"], tmp_path)
    assert "Tag 0" in txt and "Schlafzimmer" in txt and "Hunger:" in txt
    assert "/notiz" in txt and "Gepäck: leer" in txt
    assert "nach Flur" in txt and "Notiz gespeichert" in txt
    assert "Unbekannter Befehl" in txt and "Spiel beendet" in txt
    assert g.ended == "ende" and g.notes == ["hier gelangweilt"]
    assert g.sim.t == 0            # Meta-Befehle kosten keine Spielzeit


def test_turn_and_gap(tmp_path):
    g, txt = run_game(["Ich schaue in den Nachttisch", "Ich will ein Gewehr bauen", "/ende"],
                      tmp_path)
    assert "Du durchsuchst Nachttisch" in txt
    assert "Das kannst du hier noch nicht – notiert." in txt
    assert g.gaps and g.sim.stats["opened"] == 1
    g.sim.audit()


def test_confirmation_for_long_action(tmp_path):
    g, txt = run_game(["warte", "n", "warte", "j", "/ende"], tmp_path, confirm=True)
    assert txt.count("folgenreich") == 2
    assert "Abgebrochen" in txt and "Du wartest 60 min" in txt
    assert g.sim.t == 60
    st = [r["status"] for r in records(g) if r["kind"] == "turn"]
    assert st == ["cancelled", "executed"]


def test_scripted_session_runs_to_end(tmp_path):
    g, txt = run_game(["warte"] * 400, tmp_path)
    assert g.ended in ("tod", "tag7")
    assert "Bilanz:" in txt and "Ende:" in txt
    assert g.sim.done
    g.sim.audit()
    recs = records(g)
    assert recs[0]["kind"] == "start" and recs[-1]["kind"] == "end"


def test_log_format_and_report(tmp_path):
    g, _ = run_game(["Ich schaue in den Nachttisch", "Ich will ein Gewehr bauen",
                     "/notiz langweilig", "Nimm das Gewehr", "warte", "/ende"], tmp_path)
    assert g.log_path.parent == tmp_path and g.log_path.name.endswith("_42.jsonl")
    recs = records(g)
    turns = [r for r in recs if r["kind"] == "turn"]
    for k in ("turn", "t", "input", "understanding", "plan", "gaps", "calls", "rejections",
              "status", "latency_s", "cost_usd", "minutes"):
        assert all(k in r for r in turns), k
    assert any(r["kind"] == "note" and r["text"] == "langweilig" for r in recs)
    rep = P.report(g.log_path)
    assert "Züge: 4" in rep and "Ablehnungsquote" in rep and "Lücken (1)" in rep
    assert "langweilig" in rep and "Kosten:" in rep and "Tag 0" in rep


def test_rejection_is_honest_and_state_untouched(tmp_path):
    g, txt = run_game(["Nimm das Gewehr", "/ende"], tmp_path)
    assert "Das geht nicht" in txt
    assert g.sim.inv == []
    g.sim.audit()


class FakeNarr:
    def __init__(self, text):
        self.text, self.calls = text, 0

    def write(self, facts):
        self.calls += 1
        return self.text, {"cost_usd": 0.0, "latency_s": 0.0}


def test_narration_guard_unit():
    facts = ["Du durchsuchst Nachttisch (2 min): 2x Buch, 1x Kellerschlüssel."]
    assert P.guard_narration("Im Nachttisch liegen zwei Bücher und ein Kellerschlüssel, "
                             "2 min vergehen.", facts)
    assert not P.guard_narration("Du findest Konserven im Nachttisch.", facts)
    assert not P.guard_narration("Du findest 7 Bücher.", facts)


def test_llm_narration_cannot_invent_items(tmp_path):
    bad = FakeNarr("Im Nachttisch liegen Konserven und eine Axt.")
    g, txt = run_game(["Ich schaue in den Nachttisch", "/ende"], tmp_path, narrator=bad)
    assert bad.calls == 1
    assert "Konserven" not in txt and "Axt" not in txt          # Vorlage gewinnt
    assert "Buch" in txt
    assert records(g)[1]["narration_llm"] is False
    good = FakeNarr("Der Nachttisch gibt zwei Bücher und einen Kellerschlüssel preis.")
    g, txt = run_game(["Ich schaue in den Nachttisch", "/ende"], tmp_path, narrator=good)
    assert "gibt zwei Bücher" in txt and records(g)[1]["narration_llm"] is True


def test_play_module_does_not_write_state():
    import inspect
    src = inspect.getsource(P)
    for bad in ("sim.inv.append", "sim.hunger =", "sim.thirst =", "sim.hp =", ".ledger[",
                "sim.contents[", "sim.floors", "sim.pos ="):
        assert bad not in src, bad


def test_main_report_cli(tmp_path, capsys):
    g, _ = run_game(["warte", "/ende"], tmp_path)
    assert P.main(["--report", str(g.log_path)]) == 0
    assert "Sitzung:" in capsys.readouterr().out
