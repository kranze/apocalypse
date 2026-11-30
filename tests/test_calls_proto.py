"""Tests fuer Telefonieren als Datenquelle + Luecken in der Review-Liste (#61) - OHNE Netz."""
import copy
import json

import pytest

from proto.housesim import actions as ACT
from proto.housesim import effects as FX
from proto.housesim import intent as I
from proto.housesim import play as P
from proto.housesim import review as REV
from proto.housesim import sources as SRC
from proto.housesim.replay import replay
from proto.housesim.sim import DAY, Sim, get_world

SEED = 42
KINDS = {"kein_netz", "abbruch", "freizeichen", "mailbox",
         "netz_nicht_verfuegbar", "kein_anschluss"}


def mk(seed=SEED):
    s = Sim(seed, get_world(seed))
    if not s.phone_reachable():                  # Handy lag auf dem Nachttisch: nehmen
        s.inv.append(s._stack("phone", 1))
        s.ledger["source"][("lazy", "phone")] += 1
    return s


@pytest.fixture
def sim():
    return mk()


@pytest.fixture
def reg():
    return ACT.ActionRegistry()


def call(s, reg, target):
    return ACT.run_action(s, reg.get("call_number"), {"ziel": target})


def facts(res):
    return "\n".join(res.facts)


# =============================================================== Datenquelle
def test_data_file_is_restrained_and_never_answers():
    data = SRC._calls()
    assert set(data["kinds"]) == KINDS
    for cls, rules in data["ziele"].items():
        assert "wenn" not in rules[-1]                      # letzte Regel greift immer
        for r in rules:
            for o in r["ausgaenge"]:
                assert o["kind"] in KINDS and 1 <= o["minuten"] <= 5 and o["gewicht"] > 0
                assert "antwort" not in o["kind"]
    assert set(data["ziele"]) == {"emergency", "family", "work", "friend", "neighbour",
                                  "number", "unknown"}


def test_every_target_has_an_outcome_at_any_day_and_network(sim, reg):
    for target in SRC.call_targets():
        for day in (0.1, 0.9, 1.5, 3.2, 4.0, 4.9, 5.5, 8.0):
            s = mk()
            s.phone_seen |= set(SRC.number_ids())
            s.t = day * DAY
            d, why = SRC.fetch(s, "call", target)
            assert why is None and d["kind"] in KINDS and d["answered"] is False
            assert 1 <= d["minutes"] <= 5


def test_call_targets_are_fixed_classes():
    t = SRC.call_targets()
    assert "emergency" in t and "unknown" in t and "work" in t
    assert "family:Mama" in t and all(x.split(":")[0] in
                                      {"emergency", "family", "work", "friend", "neighbour",
                                       "number", "unknown"} for x in t)


def test_contacts_names_from_messages_plus_emergency(sim):
    cs = {c["target"]: c["name"] for c in SRC.contacts(sim)}
    assert cs["emergency"] == "Notruf" and cs["family:Mama"] == "Mama" and "unknown" in cs
    assert not any(k.startswith("number:") for k in cs)       # erst nach dem Lesen
    sim.phone_seen.add("sig_funk_1")
    assert "number:sig_funk_1" in {c["target"] for c in SRC.contacts(sim)}


def test_canon_call_number_valid_and_enum_matches_sources(reg):
    d = reg.get("call_number")
    assert ACT.validate_definition(d) == []
    assert tuple(d["params"]["ziel"]["werte"]) == SRC.call_targets()
    assert d["herkunft"] == "canon"


# =============================================================== Akzeptanz: Notruf
def test_emergency_day0_with_network_costs_time_and_battery(sim, reg):
    t0, b0 = sim.t, sim.devices["phone"]["battery"]
    res = call(sim, reg, "emergency")
    assert res.status == "executed"
    text = facts(res)
    assert "Du wählst den Notruf." in text
    assert "klingelt" in text and not any(w in text for w in ("Bandansage", "Warteschleife", "belegt"))
    assert 1 <= sim.t - t0 <= 5
    assert sim.devices["phone"]["battery"] < b0
    assert sim.calls[0][1] == "emergency"
    sim.audit()


def test_emergency_without_network_is_kein_netz(sim, reg):
    sim.t = 5.5 * DAY
    res = call(sim, reg, "emergency")
    assert "Kein Netz." in facts(res)
    assert res.status == "executed"


def test_emergency_degrades_with_the_timeline():
    kinds = {}
    for day in (0.3, 2.0, 4.0, 5.5):
        ks = set()
        for seed in range(1, 12):
            s = mk(seed)
            s.t = day * DAY
            d, _ = SRC.fetch(s, "call", "emergency")
            ks.add(d["kind"])
        kinds[day] = ks
    # Netz leer statt ueberlastet: es klingelt ins Leere, nie Besetzt-/Warteschleifen-Ansagen
    assert kinds[0.3] <= {"freizeichen", "abbruch"}
    assert kinds[2.0] <= {"freizeichen", "abbruch"}
    assert kinds[4.0] <= {"freizeichen", "abbruch", "netz_nicht_verfuegbar"}
    assert kinds[5.5] == {"kein_netz"}


# =============================================================== Familie / Freunde / Arbeit
@pytest.mark.parametrize("target", ["family:Mama", "family:Papa", "family:Schwester", "work",
                                    "friend", "neighbour"])
def test_personal_calls_never_get_a_living_answer(target):
    for seed in range(1, 7):
        for day in (0.2, 1.5, 3.5, 6.0):
            s = mk(seed)
            s.t = day * DAY
            d, _ = SRC.fetch(s, "call", target)
            assert d["answered"] is False
            assert d["kind"] in {"freizeichen", "mailbox", "kein_netz"}


def test_mama_gives_ringing_or_mailbox_text(sim, reg):
    res = call(sim, reg, "family:Mama")
    text = facts(res)
    assert "Du rufst Mama an." in text
    assert "Niemand nimmt ab" in text or "Mailbox" in text
    assert "{name}" not in text


def test_mailbox_announcement_is_data_text():
    seen = set()
    for seed in range(1, 12):
        s = mk(seed)
        d, _ = SRC.fetch(s, "call", "family:Mama")
        seen.add(d["text"])
    assert any("Mailbox von Mama" in t for t in seen)


def test_number_from_message_has_no_answer_and_hook_is_placeholder(sim, reg):
    sim.phone_seen.add("sig_funk_1")
    res = call(sim, reg, "number:sig_funk_1")
    assert res.status == "executed" and "Nachricht" in facts(res)
    assert SRC.lifesign_hook(sim, "number:sig_funk_1", {}) is None


def test_unread_number_rejected(sim, reg):
    res = call(sim, reg, "number:sig_funk_2")
    assert res.status == "rejected" and "kennst" in res.reason
    assert sim.calls == []


def test_unknown_target_has_no_invented_content(sim, reg):
    res = call(sim, reg, "unknown")
    text = facts(res)
    assert "Kein Anschluss" in text and res.status == "executed"


def test_invented_target_in_proposal_rejected():
    d = {"id": "oma_anrufen", "name": "Oma anrufen", "beschreibung": "x", "params": {},
         "bedingungen": [{"art": "hat_item", "item": "phone"}],
         "wirkungen": [{"effect": "info", "params": {"source": "call", "query": "family:Oma"}}]}
    assert ACT.validate_definition({**d, "herkunft": "provisional", "version": 1})
    d["wirkungen"][0]["params"]["query"] = "0151123456"
    assert ACT.validate_definition({**d, "herkunft": "provisional", "version": 1})
    del d["wirkungen"][0]["params"]["query"]
    assert ACT.validate_definition({**d, "herkunft": "provisional", "version": 1})


def test_call_needs_phone_and_battery(reg):
    s = mk()
    s.devices["phone"]["battery"] = 0.0
    assert call(s, reg, "emergency").status == "rejected"
    s2 = mk()
    s2.inv = [x for x in s2.inv if x["item"] != "phone"]
    s2.personal = [x for x in s2.personal if x["item"] != "phone"]
    assert not s2.phone_reachable()
    assert call(s2, reg, "emergency").status == "rejected"


def test_calls_are_deterministic_and_vary_by_attempt():
    def run(seed):
        s = mk(seed)
        out = []
        for _ in range(6):
            d, _ = SRC.fetch(s, "call", "family:Mama")
            out.append(d["outcome"])
        return out
    assert run(7) == run(7)
    assert len({tuple(run(sd)) for sd in range(1, 10)}) > 1


# =============================================================== Planer / Spiel (Fake-LLM)
class Fake:
    name = "fake"

    def __init__(self, steps=(), gaps=(), proposals=()):
        self.steps, self.gaps, self.proposals, self.seen = list(steps), list(gaps), \
            list(proposals), []

    def plan(self, text, ex):
        self.seen.append(ex)
        return ({"understanding": text[:40], "steps": list(self.steps), "gaps": list(self.gaps),
                 "ambiguous": None,
                 "proposals": [{"definition": copy.deepcopy(d), "args": {}}
                               for d in self.proposals]}, {})


def act_step(aid, **args):
    return {"prim": "action", "target": None, "item": None, "filter": None, "qty": None,
            "tool": None, "minutes": None, "action_id": aid,
            "action_args": [{"name": k, "value": v} for k, v in args.items()]}


def new_game(tmp_path, planner, hide=(), inputs=(), seed=SEED):
    it = iter(list(inputs))
    out = []

    def inp(p=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError

    g = P.Game(seed, planner, None, inp=inp, out=out.append, log_dir=tmp_path / "s",
               confirm=False, hide_actions=hide, review_dir=tmp_path / "rv")
    if not g.sim.phone_reachable():
        g.sim.inv.append(g.sim._stack("phone", 1))
        g.sim.ledger["source"][("lazy", "phone")] += 1
    return g, out


CALL_DEF = {"id": "notruf_waehlen", "name": "Notruf wählen", "beschreibung": "Notruf anrufen",
            "params": {}, "bedingungen": [{"art": "hat_item", "item": "phone"}],
            "kosten": [], "wirkungen": [{"effect": "info",
                                         "params": {"source": "call", "query": "emergency"}}]}


def test_game_emergency_with_canon_action(tmp_path):
    pl = Fake([act_step("call_number", ziel="emergency")])
    g, out = new_game(tmp_path, pl, inputs=["ich wähle den Notruf", "/ende"])
    b0, t0 = g.sim.devices["phone"]["battery"], g.sim.t
    g.run()
    txt = "\n".join(out)
    assert "Du wählst den Notruf." in txt
    assert g.sim.devices["phone"]["battery"] < b0 and g.sim.t > t0
    assert g.review.load() == []                                  # Kanon: keine Review
    g.sim.audit()


def test_game_emergency_without_network(tmp_path):
    pl = Fake([act_step("call_number", ziel="emergency")])
    g, out = new_game(tmp_path, pl, inputs=["ich wähle den Notruf", "/ende"])
    g.sim.t = 5.5 * DAY
    g.run()
    assert "Kein Netz." in "\n".join(out)


def test_game_emergency_with_hidden_canon_via_proposal(tmp_path):
    pl = Fake(proposals=[CALL_DEF])
    g, out = new_game(tmp_path, pl, hide=("call_number",),
                      inputs=["ich wähle den Notruf", "/ende"])
    assert "call_number" not in {d["id"] for d in g.registry.visible()}
    b0 = g.sim.devices["phone"]["battery"]
    g.run()
    txt = "\n".join(out)
    assert "(neu, vorläufig)" in txt and "Du wählst den Notruf." in txt
    assert g.sim.devices["phone"]["battery"] < b0
    e = g.review.load()[0]
    assert e.get("kind", "action") == "action"
    assert e["definition"]["herkunft"] == "provisional"


def test_game_mama_never_alive(tmp_path):
    pl = Fake([act_step("call_number", ziel="family:Mama")])
    g, out = new_game(tmp_path, pl, inputs=["ich rufe Mama an", "/ende"])
    g.run()
    txt = "\n".join(out)
    assert "Du rufst Mama an." in txt and ("Niemand nimmt ab" in txt or "Mailbox" in txt)


def test_game_unknown_number_maps_to_unknown(tmp_path):
    pl = Fake([act_step("call_number", ziel="unknown")])
    g, out = new_game(tmp_path, pl, inputs=["ruf 0151 1234567 an", "/ende"])
    g.run()
    assert "Kein Anschluss" in "\n".join(out)


def test_game_bad_target_arg_rejected_without_effect(tmp_path):
    pl = Fake([act_step("call_number", ziel="0151123456")])
    g, out = new_game(tmp_path, pl, inputs=["ruf an", "/ende"])
    t0 = g.sim.t
    g.run()
    assert g.sim.t == t0 and g.sim.calls == []


def test_stub_planner_understands_basic_calls(tmp_path):
    g, out = new_game(tmp_path, I.RulePlanner(), inputs=["ich wähle den Notruf",
                                                         "ich rufe Mama an", "/ende"])
    g.run()
    txt = "\n".join(out)
    assert "Du wählst den Notruf." in txt and "Du rufst Mama an." in txt
    assert [c[1] for c in g.sim.calls] == ["emergency", "family:Mama"]


def test_excerpt_has_contacts_and_prompt_teaches_calling(sim):
    ex = I.state_excerpt(sim)
    assert {"emergency", "family:Mama", "unknown"} <= {c["target"] for c in ex["contacts"]}
    assert "call_number" in {a["id"] for a in ex["actions"]}
    assert "TELEFONIEREN" in I.SYSTEM and "unknown" in I.SYSTEM
    assert "source" in FX.vocabulary_text() and "call" in FX.vocabulary_text()


def test_replay_of_a_call_session_is_identical(tmp_path):
    pl = Fake([act_step("call_number", ziel="emergency")])
    g, out = new_game(tmp_path, pl, inputs=["Notruf", "Notruf", "/ende"])
    g.run()
    r = replay(g.log_path)
    sim2 = r.sim if hasattr(r, "sim") else r
    assert [c[1:] for c in sim2.calls] == [c[1:] for c in g.sim.calls]


# =============================================================== Luecken in die Review-Liste
GAP = {"wish": "Funkgerät bauen", "why": "keine Wirkung zum Bauen", "missing": "effect"}


def test_parse_plan_normalizes_missing(sim):
    ex = I.state_excerpt(sim)
    p = I.parse_plan({"understanding": "x", "steps": [], "ambiguous": None, "gaps": [
        {"wish": "a", "why": "b", "missing": "bogus"}, {"wish": "c", "why": "d"},
        {"wish": "e", "why": "f", "missing": "source"}]}, ex)
    assert [g["missing"] for g in p.gaps] == ["unclear", "unclear", "source"]


def test_plan_tool_schema_has_missing_enum():
    props = I.PLAN_TOOL["input_schema"]["properties"]["gaps"]["items"]
    assert set(props["properties"]["missing"]["enum"]) == {"item", "source", "effect",
                                                           "state", "unclear"}
    assert "missing" in props["required"]


def test_gap_lands_in_review_list_with_context(tmp_path):
    g, out = new_game(tmp_path, Fake(gaps=[GAP]), inputs=["baue ein Funkgerät", "/ende"])
    g.run()
    es = g.review.load()
    assert len(es) == 1
    e = es[0]
    assert e["kind"] == "gap" and e["missing"] == "effect" and e["status"] == "pending"
    assert e["wish"] == "Funkgerät bauen" and e["trigger"] == "baue ein Funkgerät"
    assert e["why"] and e["seed"] == SEED and e["turn"] == 1
    ctx = e["context"]
    assert {"zeit", "ort", "akku", "netz_online", "hunger"} <= set(ctx)
    assert "Das kannst du hier noch nicht" in "\n".join(out)


def test_duplicate_gaps_are_counted_not_duplicated(tmp_path):
    g, out = new_game(tmp_path, Fake(gaps=[GAP]),
                      inputs=["baue ein Funkgerät", "Funkgerät bauen!", "/ende"])
    g.run()
    es = g.review.load()
    assert len(es) == 1 and es[0]["uses"] == 2
    assert len(es[0]["triggers"]) == 2
    rv = g.review
    rv.add_gap({"wish": "Funkgerät bauen.", "why": "x", "missing": "item"}, "z", {})
    assert len(rv.load()) == 1 and rv.load()[0]["uses"] == 3


def test_review_list_separates_actions_and_gaps(tmp_path):
    rv = REV.ReviewList(tmp_path / "rv", tmp_path / "canon")
    rv.add(dict(CALL_DEF, herkunft="provisional", version=1), "notruf", {"status": "executed"})
    rv.add_gap(GAP, "baue ein Funkgerät", {"zeit": "Tag 0, 08:00"}, seed=SEED)
    lines = []
    assert REV.main(["list"], out=lines.append, review=rv) == 0
    i_a, i_g = lines.index("Aktionsvorschläge:"), lines.index("Lücken:")
    assert i_a < i_g
    assert any("notruf_waehlen" in ln for ln in lines[i_a:i_g])
    gl = [ln for ln in lines[i_g:] if "Funkgerät" in ln]
    assert gl and "Wirkungsart" in gl[0] and "x1" in gl[0]


def test_gap_issue_prints_markdown_only(tmp_path, monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("kein Subprozess!"))
    rv = REV.ReviewList(tmp_path / "rv", tmp_path / "canon")
    e = rv.add_gap(GAP, "baue ein Funkgerät", {"zeit": "Tag 1, 09:00"}, seed=SEED,
                   session="s.jsonl", turn=3)
    lines = []
    assert REV.main(["gap-issue", e["id"]], out=lines.append, review=rv) == 0
    md = "\n".join(lines)
    assert md.startswith("# v2-Proto: Luecke - Funkgerät bauen")
    for part in ("## Anlass", "## Einordnung", "effect", "## Ausloesende Eingabe",
                 "zeit: Tag 1, 09:00", "## Akzeptanzkriterien"):
        assert part in md
    assert REV.main(["gap-issue", "r9999"], out=lines.append, review=rv) == 1


def test_gap_issue_refuses_actions_and_accept_refuses_gaps(tmp_path):
    rv = REV.ReviewList(tmp_path / "rv", tmp_path / "canon")
    a = rv.add(dict(CALL_DEF, herkunft="provisional", version=1), "n", {"status": "executed"})
    g = rv.add_gap(GAP, "t", {})
    out = []
    assert REV.main(["gap-issue", a["id"]], out=out.append, review=rv) == 1
    assert REV.main(["accept", g["id"]], out=out.append, review=rv) == 1
    assert REV.main(["reject", g["id"]], out=out.append, review=rv) == 0
    assert REV.main(["show", g["id"]], out=out.append, review=rv) == 0
    assert not (tmp_path / "canon").exists()


def test_review_module_never_calls_gh():
    src = open(REV.__file__, encoding="utf-8").read()
    assert "issue create" not in src.replace("KEIN gh issue create", "")


def test_game_never_reads_gap_entries(tmp_path):
    g, out = new_game(tmp_path, Fake(gaps=[GAP]), inputs=["x", "/ende"])
    g.run()
    json.loads((g.review.path).read_text(encoding="utf-8").splitlines()[0])
