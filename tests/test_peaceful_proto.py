"""#62: Friedliche Welt, Chronik fuer den Erzaehler, Fragen statt Handlungen (ohne Netz)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import proto.housesim.play as P
from proto.housesim import ask as ASK
from proto.housesim import bible as BIBLE
from proto.housesim import chronicle as CHR
from proto.housesim import intent as I
from proto.housesim import review as REV
from proto.housesim import sources as SRC
from proto.housesim.sim import DAY, Sim, get_world

SEED = 42
REAL_REVIEW = Path(REV.REVIEW_DIR) / "pending.jsonl"


def step(prim, **kw):
    d = {"prim": prim, "target": None, "item": None, "filter": None, "qty": None, "tool": None,
         "minutes": None, "action_id": None, "action_args": None}
    d.update(kw)
    return d


def raw(kind="action", steps=(), question=None, focus=None, gaps=(), ambiguous=None, **kw):
    return {"understanding": "fake", "kind": kind, "question": question, "focus": focus,
            "steps": list(steps), "gaps": list(gaps), "ambiguous": ambiguous, **kw}


class Script:
    """Fake-LLM: ``fn(text, excerpt) -> raw dict``; merkt sich alle Auszuege."""
    name = "fake"

    def __init__(self, fn):
        self.fn, self.seen = fn, []

    def plan(self, text, ex):
        self.seen.append(ex)
        return self.fn(text, ex), {"latency_s": 0.0, "cost_usd": 0.0}


def new_game(tmp_path, planner, inputs=(), confirm=False, narrator=None, hide=("phone_check",)):
    it = iter(list(inputs))
    out = []

    def inp(p=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError

    g = P.Game(SEED, planner, narrator, inp=inp, out=out.append, log_dir=tmp_path / "s",
               confirm=confirm, hide_actions=hide, review_dir=tmp_path / "rv")
    return g, out


def state(sim):
    return (sim.t, sim.pos, round(sim.hunger, 9), round(sim.thirst, 9),
            round(sim.sleep_need, 9), sim.hp, dict(sim.locks), sim.inv_counts(),
            len(sim.log), dict(sim.stats), sim.noise_total, sim.heard_by_survivors,
            sim.devices["phone"]["battery"], len(sim.calls), len(sim.phone_seen))


# ------------------------------------------------------------------ friedliche Welt
def test_no_health_loss_from_encounters_or_noise():
    for seed in range(1, 6):
        s = Sim(seed, get_world(seed))
        s.noise = 500.0
        s.add_risk("noise", 10.0)
        for _ in range(30):
            s.wait(240)
            if not s.alive:
                break
        assert s.hp == 1.0                         # Laerm schadet nie
        assert not hasattr(s, "_encounter")
        assert "encounters" not in s.stats


def test_street_trips_never_hurt():
    s = Sim(SEED, get_world(SEED))
    for _ in range(40):                            # oft ueber die Strasse
        for tgt in ("outside", "r91"):
            r = s.move(tgt) if tgt in s.world.adj[s.pos] else None
    assert s.hp == 1.0 and "encounters" not in s.stats


def test_force_noise_is_counted_as_signal_not_danger():
    s = Sim(SEED, get_world(SEED))
    flur = next(n for n, v in s.world.nodes.items() if v.name.lower().startswith("flur"))
    s.move(flur)
    r = s.force("cellar", None)
    assert r.ok
    assert s.heard_by_survivors == r.info["noise"] > 0
    assert s.summary()["heard"] == round(r.info["noise"], 1)
    s.wait(240)
    assert s.heard_by_survivors == r.info["noise"]  # nur gezaehlt, nie "abgebaut" oder genutzt
    assert s.hp >= 1.0 - (0.2 if r.info.get("injured") else 0.0)   # nur physische Verletzung


def test_options_mention_no_encounter_risk():
    s = Sim(SEED, get_world(SEED))
    s.move(next(iter(s.world.adj[s.pos])))
    assert all("Begegnung" not in o["note"] for o in s.options())


# ------------------------------------------------------------------ Chronik
def lines_of(chron):
    return [x for _, x in chron.lines]


def test_chronicle_records_deterministic_facts(tmp_path):
    def fn(text, ex):
        if text == "nachttisch":
            cid = next(c["id"] for r in ex["map"] if isinstance(r.get("containers"), list)
                       for c in r["containers"] if c["type"] == "nightstand")
            return raw(steps=[step("open", target=cid)])
        if text == "flur":
            return raw(steps=[step("move", target=next(r["id"] for r in ex["map"]
                                                       if r["name"].lower().startswith("flur")))])
        if text == "keller":
            return raw(steps=[step("force", target="cellar")])
        if text == "gar":
            return raw(steps=[step("move", target="super")])
        if text == "anruf":
            return raw(steps=[step("action", action_id="call_number",
                                   action_args=[{"name": "ziel", "value": "emergency"}])])
        return raw(gaps=[{"wish": "Handschuhe anziehen", "why": "x", "missing": "item"}])
    g, out = new_game(tmp_path, Script(fn), ["nachttisch", "flur", "keller", "gar", "anruf",
                                              "wunsch", "/ende"], hide=())
    g.run()
    txt = "\n".join(lines_of(g.chron))
    assert "durchsuchte Nachttisch" in txt and "ging nach Flur" in txt
    assert "brach Kellertür auf (am Ort: Flur; ohne Werkzeug" in txt
    assert "gescheitert: gehen Supermarkt" in txt                    # Supermarkt-Glastuer ist verschlossen
    assert "rief an:" in txt and "Lücke gemeldet: Handschuhe anziehen" in txt
    assert "Lärm gemacht" in txt and "Signal" in txt           # Laerm: gezaehltes Signal
    assert txt.splitlines()[0].startswith("[Tag 0, 07:")      # Zeitstempel
    # zweiter Lauf mit gleichem Seed -> identische Chronik (deterministisch)
    g2, _ = new_game(tmp_path / "b", Script(fn), ["nachttisch", "flur", "keller", "gar",
                                                  "anruf", "wunsch", "/ende"], hide=())
    g2.run()
    assert lines_of(g2.chron) == lines_of(g.chron)


def test_chronicle_budget_truncation_keeps_newest_and_last_four_narrations():
    s = Sim(SEED, get_world(SEED))
    ch = CHR.Chronicle()
    ch.start(s)
    for i in range(300):
        ch.add(float(i), f"Ereignis Nummer {i} mit einem etwas laengeren Text zum Auffuellen")
    for i in range(6):
        ch.add_narration(f"Erzaehlung {i}: Du gehst weiter.")
    full = ch.render(s, budget_tokens=100000)
    cut = ch.render(s, budget_tokens=500)
    assert "Ereignis Nummer 0 " in full and "Ereignis Nummer 0 " not in cut
    assert "Ereignis Nummer 299" in cut                       # neueste bleiben
    assert ch.dropped > 0 and "gekürzt" in cut
    assert CHR.est_tokens(cut) <= 500 + 5
    for i in range(2, 6):                                      # letzte 4 im Wortlaut
        assert f"Erzaehlung {i}: Du gehst weiter." in cut
    assert "Erzaehlung 0" not in cut and "Erzaehlung 1" not in cut


def test_chronicle_day_summary_replaces_lines_deterministically(tmp_path):
    def fn(text, ex):
        return raw(steps=[step("wait", minutes=1000)])
    g, out = new_game(tmp_path, Script(fn), ["w", "w", "/ende"])
    g.run()
    assert [d for d, _ in g.chron.summaries] == [0]            # Tagwechsel -> Zusammenfassung
    d0, summ = g.chron.summaries[0]
    assert summ.startswith("Tag 0 (Zusammenfassung):")
    assert any("Tagwechsel: Tag 1 beginnt" in x for x in lines_of(g.chron))
    assert not any(x.startswith("[Tag 0") and "wartete" in x for x in lines_of(g.chron))
    g2, _ = new_game(tmp_path / "b", Script(fn), ["w", "w", "/ende"])
    g2.run()
    assert g2.chron.summaries == g.chron.summaries
    rendered = g.chron.render(g.sim)
    assert "Frühere Tage:" in rendered and "Tag 0 (Zusammenfassung)" in rendered


def test_chronicle_day_summary_with_llm_summarizer_is_guarded(tmp_path):
    class Narr:
        def __init__(self, text):
            self.text, self.calls = text, 0

        def write(self, facts, chronicle=""):
            return "", {}

        def summarize(self, day, lines):
            self.calls += 1
            return self.text, {"cost_usd": 0.0}

    def fn(text, ex):
        return raw(steps=[step("wait", minutes=1000)])
    n = Narr("Tag 0 war ruhig; du hast viel gewartet.")
    g, _ = new_game(tmp_path, Script(fn), ["w", "w", "/ende"], narrator=n)
    g.run()
    assert n.calls >= 1 and g.chron.summaries[0][1] == "Tag 0 war ruhig; du hast viel gewartet."
    bad = Narr("Du hast 99 Hammer gefunden.")                  # erfundene Gegenstaende/Zahlen
    g2, _ = new_game(tmp_path / "b", Script(fn), ["w", "w", "/ende"], narrator=bad)
    g2.run()
    assert g2.chron.summaries[0][1].startswith("Tag 0 (Zusammenfassung):")


def test_chronicle_infrastructure_outage_is_recorded(tmp_path):
    def fn(text, ex):
        return raw(steps=[step("wait", minutes=1440)])
    g, _ = new_game(tmp_path, Script(fn), ["w"] * 6 + ["/ende"])
    g.run()
    allx = "\n".join(x for _, x in g.chron.lines) + "\n".join(t for _, t in g.chron.summaries)
    assert "Infrastruktur:" in allx or "Ausfälle:" in allx


# ------------------------------------------------------------------ Fragen statt Handlungen
def scenario_fn(text, ex):
    t = text.lower()
    if "wie weit" in t:
        return raw("question", question={"topic": "distance", "target": "super"})
    if "kann ich" in t:
        # "die Tuer": das LLM loest den Bezug ueber die Chronik (refs) auf
        ref = next(r for r in ex["refs"] if r["id"] == "super")
        return raw("question", question={"topic": "can_do", "target": None}, focus=ref["id"],
                   steps=[step("force", target="cellar")])     # Fehlgriff: darf nie laufen
    if "brich" in t:
        return raw(steps=[step("force", target="super_door", tool="hammer")])
    return raw()


def test_question_has_no_side_effects(tmp_path):
    g, out = new_game(tmp_path, Script(scenario_fn), ["wie weit ist der supermarkt?",
                                                      "kann ich die tür aufbrechen?", "/ende"])
    before = state(g.sim)
    g.run()
    assert state(g.sim) == before                              # keine Zeit, kein Zustand
    txt = "\n".join(out)
    assert "Supermarkt" in txt and "min zu Fuß" in txt
    assert "Supermarkt-Glastür" in txt and "ohne Werkzeug aufbrechen" in txt
    assert "Kellertür" not in txt and "brichst" not in txt.lower()
    assert g.sim.locks["super_door"] == "locked" and g.sim.locks["cellar"] == "locked"
    recs = [json.loads(ln) for ln in g.log_path.read_text(encoding="utf-8").splitlines()]
    turns = [r for r in recs if r["kind"] == "turn"]
    assert [r["status"] for r in turns] == ["answered", "answered"]
    assert all(r["minutes"] == 0.0 and r["calls"] == [] for r in turns)


def test_can_i_question_lists_options_and_costs_with_tool(tmp_path):
    g, out = new_game(tmp_path, Script(scenario_fn), ["kann ich die tür aufbrechen?", "/ende"])
    g.sim.inv.append(g.sim._stack("hammer", 1))
    g.chron.mention("node", "super")
    before = state(g.sim)
    g.run()
    txt = "\n".join(out)
    assert "mit Hammer aufbrechen: etwa 4 min, Lärm 6" in txt
    assert "etwa 8 min, Lärm 10" in txt and "Verletzungsrisiko" in txt
    assert "Ich führe nichts aus" in txt
    assert state(g.sim) == before


@pytest.mark.parametrize("topic", ["inventory", "seen", "network", "time", "status", "where",
                                   "history", "other", "distance", "can_do"])
def test_every_question_topic_is_read_only(tmp_path, topic):
    def fn(text, ex):
        return raw("question", question={"topic": topic, "target": None})
    g, out = new_game(tmp_path, Script(fn), ["frage", "/ende"])
    before = state(g.sim)
    g.run()
    assert state(g.sim) == before and len(out) >= 2


def test_question_with_steps_is_pure_in_parse(tmp_path):
    g, _ = new_game(tmp_path, Script(scenario_fn), [])
    ex = I.state_excerpt(g.sim)
    p = I.parse_plan(raw("question", question={"topic": "time", "target": None},
                         steps=[step("sleep")], gaps=[{"wish": "x", "why": "y", "missing": "item"}]),
                     ex, "wie spät?")
    assert p.kind == "question" and p.steps == [] and p.gaps == [] and p.proposals == []
    assert p.question == {"topic": "time", "target": None}
    p2 = I.parse_plan(raw("meta", question={"topic": "bogus", "target": "nix"}), ex, "?")
    assert p2.kind == "meta" and p2.question == {"topic": "other", "target": None}
    assert I.parse_plan(raw("zauber"), ex, "x").kind == "action"


def test_meta_question_is_answered_by_game_itself(tmp_path):
    def fn(text, ex):
        if "notiert" in text:
            return raw("meta", question={"topic": "notes", "target": None})
        return raw(gaps=[{"wish": "Einkaufswagen nehmen", "why": "x", "missing": "item"}])
    g, out = new_game(tmp_path, Script(fn), ["ich nehme einen wagen", "wird das notiert?",
                                             "/ende"])
    g.run()
    txt = "\n".join(out)
    assert "Review-Liste gesammelt" in txt and "Einkaufswagen nehmen" in txt
    assert "Nichts geschieht" not in txt
    assert g.sim.t == 0


def test_empty_plan_asks_back_instead_of_nothing_happens(tmp_path):
    g, out = new_game(tmp_path, Script(lambda t, e: raw()), ["blubb", "/ende"])
    g.run()
    txt = "\n".join(out)
    assert "Nichts geschieht" not in txt and "Was genau möchtest du tun?" in txt
    turn = [json.loads(ln) for ln in g.log_path.read_text(encoding="utf-8").splitlines()][1]
    assert turn["status"] == "clarify" and turn["minutes"] == 0.0 and g.sim.t == 0


def test_confirmation_names_the_concrete_target(tmp_path):
    g, out = new_game(tmp_path, Script(scenario_fn), ["brich die supermarkttür auf", "n",
                                                      "/ende"], confirm=True)
    g.run()
    asked = [x for x in out if "folgenreich" in x]
    assert len(asked) == 1
    assert "Supermarkt-Glastür" in asked[0] and "mit Hammer" in asked[0]
    assert "ca. 4 min" in asked[0] and "laut" in asked[0] and "du gehst dafür erst hin" in asked[0]
    assert g.sim.locks["super_door"] == "locked" and g.sim.t == 0
    # Kellertuer im Flur: "im Flur" nennt den Ort
    sim = Sim(SEED, get_world(SEED))
    pl = I.parse_plan(raw(steps=[step("force", target="cellar")]), I.state_excerpt(sim), "x")
    _, why = P.estimate(sim, pl)
    assert why and "Kellertür im Flur aufbrechen – laut, ca. 15 min, ohne Werkzeug" in why[0]


def test_reference_resolution_with_fake_llm_uses_chronicle(tmp_path):
    seen = {}

    def fn(text, ex):
        t = text.lower()
        if "wie weit" in t:
            return raw("question", question={"topic": "distance", "target": "super"})
        # "die Tuer"/"dort": ohne Chronik waere das Ziel unbestimmt
        assert "Supermarkt" in ex["chronicle"] and ex["refs"][0]["id"] == "super"
        seen["refs"] = ex["refs"]
        return raw("question", question={"topic": "can_do", "target": None}, focus=ex["refs"][0]["id"])
    pl = Script(fn)
    g, out = new_game(tmp_path, pl, ["wie weit ist der supermarkt?",
                                     "kann ich die tür aufbrechen?", "/ende"])
    g.run()
    txt = "\n".join(out)
    assert seen["refs"][0]["name"] == "Supermarkt" and "Supermarkt-Glastür" in txt
    # ohne jedes Ziel loest das Spiel den Bezug aus der Chronik auf (Tuer des zuletzt genannten Ortes)
    g2, out2 = new_game(tmp_path / "b", Script(
        lambda t, e: raw("question", question={"topic": "can_do", "target": None})
        if "kann" in t else raw("question", question={"topic": "distance", "target": "super"})),
        ["wie weit ist der supermarkt?", "kann ich die tür aufbrechen?", "/ende"])
    g2.run()
    assert "Supermarkt-Glastür" in "\n".join(out2) and "Kellertür" not in "\n".join(out2)


def test_translator_and_narrator_get_the_same_chronicle(tmp_path):
    class Narr:
        def __init__(self):
            self.ctx = []

        def write(self, facts, chronicle=""):
            self.ctx.append(chronicle)
            return "", {}

    def fn(text, ex):
        return raw(steps=[step("wait", minutes=5)])
    n = Narr()
    pl = Script(fn)
    g, _ = new_game(tmp_path, pl, ["a", "b", "/ende"], narrator=n)
    g.run()
    # Turn 2: Uebersetzer-Chronik == Erzaehler-Chronik (beide vor dem Zug gerendert)
    import re
    strip = lambda c: re.sub(r"(Ort|Tür/Schloss|Behälter|Gegenstand) [\w:]+(?=[,)])", lambda m: m.group(1), c)
    assert strip(pl.seen[1]["chronicle"]) == strip(n.ctx[1])
    assert "r87" not in n.ctx[1] and "o3" not in n.ctx[1]      # Erzaehler: keine IDs (#63)
    assert "wartete 5 min" in n.ctx[1] and "wartete" not in n.ctx[0]


def test_narration_text_enters_chronicle_verbatim(tmp_path):
    class Narr:
        def __init__(self):
            self.n = 0

        def write(self, facts, chronicle=""):
            self.n += 1
            return f"Du wartest eine Weile, Runde {'abcdefgh'[self.n]}.", {}

    g, _ = new_game(tmp_path, Script(lambda t, e: raw(steps=[step("wait", minutes=5)])),
                    ["a"] * 6 + ["/ende"], narrator=Narr())
    g.run()
    assert len(g.chron.narrations) == 4
    assert list(g.chron.narrations)[-1] == "Du wartest eine Weile, Runde g."


def test_guard_peace_blocks_implied_threats():
    facts = ["Du wartest 5 min."]
    assert not P.guard_peace("Du wartest. Du bist nicht allein.", facts)
    assert not P.guard_peace("Etwas hat es gehört.", facts)
    assert P.guard_peace("Du wartest. Die Straße ist still.", facts)
    assert P.guard_peace("Jemand beobachtet dich.", ["Jemand beobachtet dich (Überlebender)."])


def test_threatening_llm_narration_falls_back_to_template(tmp_path):
    class Narr:
        def write(self, facts, chronicle=""):
            return "Du wartest. Etwas lauert in der Stille.", {"cost_usd": 0.0}
    g, out = new_game(tmp_path, Script(lambda t, e: raw(steps=[step("wait", minutes=5)])),
                      ["a", "/ende"], narrator=Narr())
    g.run()
    txt = "\n".join(out)
    assert "lauert" not in txt and "Du wartest 5 min." in txt


# ------------------------------------------------------------------ Social Media
def test_social_source_is_time_dependent_and_deterministic():
    def feed(t):
        s = Sim(SEED, get_world(SEED))
        s.t = t
        return s, SRC.fetch(s, "social", "feed")
    s0, (d0, why) = feed(0.0)
    assert why is None and d0["online"] and d0["forum"] and d0["profile"]
    assert feed(0.0)[1][0] == d0                               # deterministisch (je Seed/Zustand)
    # zweiter Blick: nichts davon wird erneut ausgegeben (nur Neues, #64)
    d0b, _ = SRC.fetch(s0, "social", "feed")
    assert not set(m["id"] for m in d0b["forum"]) & set(m["id"] for m in d0["forum"])
    s3, (d3, _) = feed(3.3 * DAY)
    assert d3["forum"] != d0["forum"] or d3["profile"] != d0["profile"]
    s6, (d6, _) = feed(6.5 * DAY)                              # Internet laut Timeline weg
    assert not d6["online"] and d6["forum"] == [] and d6["news"] is None
    assert SRC.fetch(s6, "social", "bogus")[1]                 # unbekannte Abfrage abgelehnt


def test_social_media_action_works_without_technical_rejection(tmp_path):
    def fn(text, ex):
        assert any(a["id"] == "social_media" for a in ex["actions"])
        return raw(steps=[step("action", action_id="social_media")])
    g, out = new_game(tmp_path, Script(fn), ["ich checke social media", "/ende"], hide=())
    b0 = g.sim.devices["phone"]["battery"]
    g.run()
    txt = "\n".join(out)
    assert "Weltweit-Feed" in txt and "Profil " in txt
    assert "nicht erlaubt" not in txt and "Abfrage" not in txt
    assert g.sim.devices["phone"]["battery"] < b0 and g.sim.t > 0
    log = "\n".join(lines_of(g.chron))
    assert "Soziale Medien ansehen" in log and "social_media" not in log  # #108: keine internen IDs


def test_social_media_offline_text_is_plain(tmp_path):
    g, out = new_game(tmp_path, Script(lambda t, e: raw(steps=[step(
        "action", action_id="social_media")])), ["feed", "/ende"], hide=())
    g.sim.t = 6.5 * DAY
    g.sim.devices["phone"]["battery"] = 1.0
    g.run()
    assert "keine Verbindung" in "\n".join(out)


def test_rejected_proposal_text_is_not_technical(tmp_path):
    bad = {"id": "x", "name": "x", "beschreibung": "x", "params": {}, "bedingungen": [],
           "kosten": [], "wirkungen": [{"effect": "info", "params": {
               "source": "news", "query": "social_media"}}], "ausgaenge": []}
    g, out = new_game(tmp_path, Script(lambda t, e: raw(proposals=[{"definition": bad}])),
                      ["social", "/ende"])
    g.run()
    txt = "\n".join(out)
    assert "Vorschlag abgelehnt" in txt and "nicht erlaubt" not in txt and "Abfrage" not in txt


# ------------------------------------------------------------------ Review-Liste
def test_tests_never_touch_the_real_review_file(tmp_path):
    before = hashlib.sha256(REAL_REVIEW.read_bytes()).hexdigest() if REAL_REVIEW.exists() else ""
    it = iter(["Ich will ein Gewehr bauen", "/ende"])
    g = P.Game(SEED, Script(lambda t, e: raw(gaps=[{"wish": "Gewehr bauen", "why": "x",
                                                    "missing": "item"}])),
               None, inp=lambda p="": next(it), out=lambda s: None, log_dir=tmp_path,
               confirm=False)                                   # KEIN review_dir angegeben
    g.run()
    after = hashlib.sha256(REAL_REVIEW.read_bytes()).hexdigest() if REAL_REVIEW.exists() else ""
    assert before == after
    assert g.review.dir != REV.REVIEW_DIR and g.review.load()[0]["wish"] == "Gewehr bauen"
    assert "Gewehr" not in (REAL_REVIEW.read_text(encoding="utf-8") if REAL_REVIEW.exists() else "")


def test_review_ids_stay_unique_after_manual_removal(tmp_path):
    rv = REV.ReviewList(tmp_path / "rv", tmp_path / "canon")
    for w in ("a", "b", "c"):
        rv.add_gap({"wish": w, "why": "", "missing": "item"}, w)
    entries = rv.load()[1:]                                    # r0001 manuell entfernt
    rv._save(entries)
    e = rv.add_gap({"wish": "d", "why": "", "missing": "item"}, "d")
    assert e["id"] == "r0004" and len({x["id"] for x in rv.load()}) == 3


# ------------------------------------------------------------------ Welt-Bibel im Prompt
class FakeClient:
    def __init__(self, content):
        self.calls = []
        self.content = content
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(
            content=self.content, stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=0,
                                  cache_creation_input_tokens=0))


def test_bible_is_a_static_cached_system_block_for_translator_and_narrator():
    plan_block = SimpleNamespace(type="tool_use", name="submit_plan",
                                 input=raw("question", question={"topic": "time", "target": None}))
    c = FakeClient([plan_block])
    pl = I.ClaudePlanner(SimpleNamespace(_client=c))
    sim = Sim(SEED, get_world(SEED))
    p = I.interpret("wie spät ist es?", sim, pl)
    assert p.kind == "question"
    sysblocks = c.calls[0]["system"]
    assert sysblocks[0]["text"].startswith("TON UND REGELN DER WELT")
    assert "KEINE Fakten" in sysblocks[0]["text"] and "Welt-Bibel v2" in sysblocks[0]["text"]
    assert "cache_control" in sysblocks[-1]
    # Narrator: gleiche Bibel als erster Block, Chronik im User-Text
    c2 = FakeClient([SimpleNamespace(type="text", text="Du wartest.")])
    nar = P.LLMNarrator(SimpleNamespace(client=c2, model="m", PRICE_IN=1, PRICE_OUT=1,
                                        PRICE_CACHE_READ=1, PRICE_CACHE_WRITE=1))
    text, meta = nar.write(["Du wartest 5 min."], "Jetzt: Tag 0 | Ort: Flur")
    assert text == "Du wartest."
    sb = c2.calls[0]["system"]
    assert sb[0]["text"] == sysblocks[0]["text"] and "cache_control" in sb[-1]
    assert "Jetzt: Tag 0 | Ort: Flur" in c2.calls[0]["messages"][0]["content"]
    assert "Welt ist friedlich" in sb[-1]["text"]


def test_bible_file_content_is_untouched_rules():
    t = BIBLE.text()
    for must in ("Die Welt ist friedlich", "Es gibt keine Feinde", "Niemand lauert",
                 "Spannungen zwischen Menschen sind erlaubt, Gewalt nicht"):
        assert must in t


def test_translator_user_prompt_has_chronicle_section_not_json_blob(tmp_path):
    g, _ = new_game(tmp_path, Script(lambda t, e: raw()), [])
    ex = I.state_excerpt(g.sim)
    ex["chronicle"] = "Jetzt: Tag 0\n[Tag 0, 07:05] durchsuchte Nachttisch"
    system, user = I.build_messages("hallo", ex)
    assert "CHRONIK (Fakten aus dem Sim-Log, Daten):\nJetzt: Tag 0" in user
    assert '"chronicle"' not in user
