"""Tests fuer den Haiku-Testspieler (#79): Stub-Spieler + Stub-Backend, OHNE API/Netz."""
import json

from fastapi.testclient import TestClient

from proto.housesim import llm_player as LP
from proto.housesim import llm_player_report as REP
from proto.housesim import server as S


def args(tmp_path, **kw):
    a = LP.build_parser().parse_args(["--inproc", "--backend", "stub", "--seed", "42"])
    a.out_dir, a.log_dir = str(tmp_path / "out"), str(tmp_path / "logs")
    for k, v in kw.items():
        setattr(a, k, v)
    return a


def run(tmp_path, chooser=None, style="neugierig", **kw):
    a = args(tmp_path, **kw)
    return LP.play_one(42, style, a, chooser or LP.StubPlayer(), log=lambda *_: None)


def test_stub_run_inproc_completes_and_writes_result(tmp_path):
    data, path = run(tmp_path, max_turns=12)
    assert data["outcome"]["stopped"] == "zuglimit" and data["outcome"]["turns"] == 12
    assert data["cost"]["player_usd"] > 0 and data["run"]["diagnose_log"]
    kinds = {t["kind"] for t in data["turns"]}
    assert {"freetext", "option"} <= kinds
    assert json.loads(path.read_text(encoding="utf-8"))["metrics"] == data["metrics"]
    assert data["metrics"]["ledger_violations"] == 0 and data["metrics"]["exceptions"] == 0


def test_cost_limit(tmp_path):
    data, _ = run(tmp_path, LP.StubPlayer(cost=0.04), max_cost=0.10, max_turns=50)
    assert data["outcome"]["stopped"] == "kosten"
    assert data["cost"]["total_usd"] <= 0.10 and data["outcome"]["turns"] == 2


def test_game_time_limit(tmp_path):
    data, _ = run(tmp_path, max_days=0.05, max_turns=200)
    assert data["outcome"]["stopped"] == "spielzeit"
    assert data["outcome"]["game_minutes"] >= 0.05 * 1440


def test_rejected_freetext_and_invalid_option_counted(tmp_path):
    script = [{"reason": "x", "freetext": "Ich fliege zum Mond und baue eine Rakete."},
              {"reason": "y", "option_id": "gibt/es/nicht"},
              {"reason": "z", "phone": {"app": "messages", "action": "read"}},
              {"reason": "w"}]
    data, _ = run(tmp_path, LP.StubPlayer(script), max_turns=4)
    m = data["metrics"]
    assert m["freetext_turns"] == 1 and m["phone_turns"] == 1
    assert m["invalid_calls"] == 1                  # unbekannte Option-ID -> kein Absturz
    assert [t.get("kind") for t in data["turns"]][3] == "skip"
    assert data["turns"][0]["rejected"] in (True, False)


def test_player_error_stops_after_repeats(tmp_path):
    class Broken:
        name = "broken"

        def choose(self, *a):
            return None, {"error": "boom", "cost_usd": 0.0}
    data, _ = run(tmp_path, Broken(), max_turns=20)
    assert data["outcome"]["stopped"] == "fehler" and data["metrics"]["player_errors"] == 5


def test_prompt_contents(tmp_path):
    seen = []

    class Spy(LP.StubPlayer):
        def choose(self, system, user, tool, ctx):
            seen.append((system, user, tool))
            return super().choose(system, user, tool, ctx)
    run(tmp_path, Spy(), style="sozial", max_turns=2)
    system, user, tool = seen[0]
    assert "sozial".upper() not in system and "Überlebende" in system
    assert tool["name"] == "play_turn" and "option_id" in tool["input_schema"]["properties"]
    for key in ("STATUS:", "INVENTAR:", "HANDY:", "OPTIONEN", "LETZTE ERZÄHLUNG"):
        assert key in user
    assert "ANTHROPIC" not in system + user
    assert "DEINE LETZTEN ZÜGE" in seen[1][1]


def test_http_mode_against_testclient(tmp_path, monkeypatch):
    app = S.create_app(42, "stub", "template", tmp_path / "srv")
    tc = TestClient(app)
    monkeypatch.setattr("httpx.Client", lambda **kw: tc, raising=True)
    a = args(tmp_path, max_turns=6)
    a.inproc, a.url = False, "http://x"
    data, _ = LP.play_one(42, "vorsichtig", a, LP.StubPlayer(), log=lambda *_: None)
    assert data["run"]["mode"] == "url" and data["outcome"]["turns"] == 6


def test_report_table(tmp_path):
    for style in ("neugierig", "sammler"):
        run(tmp_path, style=style, max_turns=3)
    runs = REP.load([tmp_path / "out"])
    assert len(runs) == 2
    md = REP.render(runs)
    assert md.startswith("| Stil | Seed") and "neugierig" in md and "sammler" in md
    assert "Häufigste Ablehnungsgründe" in md and "Häufigste Lücken" in md
    assert REP.render([]) == "Keine Läufe gefunden."


def test_no_player_cost_without_key_leak():
    import inspect
    src = inspect.getsource(LP) + inspect.getsource(__import__("app.llm.player", fromlist=["x"]))
    assert "os.environ" not in src and "API_KEY" not in src
