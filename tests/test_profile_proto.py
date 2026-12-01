"""Tests fuer Charaktererstellung/Profil (#68) - OHNE Netz (Stub/Fake-Narrator)."""
import json

import pytest

from proto.housesim import play as P
from proto.housesim import profile as PR
from proto.housesim import survivors as S
from proto.housesim.intent import RulePlanner
from proto.housesim.sim import Sim, get_world

SEED = 42


def _sim(answers, seed=SEED):
    p = PR.build_profile(seed, answers)
    return p, Sim(seed, get_world(seed), p)


def test_random_profile_is_deterministic_and_valid():
    a, b = PR.random_profile(SEED), PR.random_profile(SEED)
    assert a.to_dict() == b.to_dict()
    assert PR.random_profile(7).to_dict() != a.to_dict()
    assert PR.Profile.from_dict(json.loads(json.dumps(a.to_dict()))).to_dict() == a.to_dict()


def test_married_two_kids_gives_three_corpses_in_plausible_rooms():
    p, s = _sim({"familienstand": "verheiratet", "kinder": 2, "age_range": 2,
                 "kind_groups": ["schulkind", "jugendlich"]})
    assert [m.relation for m in p.household] == ["partner", "kind", "kind"]
    corpses = {o: d for o, d in s.objects.items() if d["klasse"] == "corpse"}
    assert sorted(corpses) == ["corpse:1", "corpse:2", "corpse:3"]
    w = s.world
    assert w.nodes[corpses["corpse:1"]["node"]].rtype == "schlafzimmer"
    for o in ("corpse:2", "corpse:3"):
        assert w.nodes[corpses[o]["node"]].rtype in ("kinderzimmer", "schlafzimmer", "wohnzimmer")
    assert s.corpse_member("corpse:1").name == p.household[0].name


def test_single_without_kids_has_no_corpses():
    p, s = _sim({"familienstand": "ledig", "kinder": 0})
    assert not p.household and not s.objects


def test_no_profile_keeps_legacy_corpses():
    s = Sim(SEED, get_world(SEED))
    assert s.profile is None and 1 <= len(s.objects) <= 2 and s.wohnort == "kleinstadt"


def test_implausible_kids_are_corrected():
    p = PR.build_profile(SEED, {"age_range": 0, "age": 18, "familienstand": "ledig", "kinder": 3,
                                "kind_groups": ["jugendlich"] * 3})
    assert not [m for m in p.household if m.relation == "kind"]      # 18-jaehrige: keine Kinder
    p = PR.build_profile(SEED, {"age": 26, "kinder": 3, "kind_groups": ["jugendlich"] * 3})
    assert all(m.age <= 26 - PR.MIN_PARENT_AGE for m in p.household if m.relation == "kind")
    bad = PR.build_profile(SEED, {"age": 40, "kinder": 1})
    bad.household[-1:] = [PR.Member("X", 39, "kind", "jugendlich", "kinderzimmer")] \
        if bad.household else [PR.Member("X", 39, "kind")]
    with pytest.raises(PR.ProfileError):
        bad.validate()


def test_job_start_items_via_ledger_and_audit():
    p, s = _sim({"beruf": "kfz", "ausbildung": "lehre", "age": 35})
    assert p.skills["mechanik"] > 0.5 and p.skills["medizin"] == 0
    assert s.profile_pending
    for cid in list(s.profile_pending):
        s.world.containers[cid]         # Behaelter existiert im eigenen Haus
        s.contents[cid] = s._generate(cid)
    assert s.ledger["source"][("profile", "wrench")] == 1
    s.audit()
    pn, sn = _sim({"beruf": "pflege", "ausbildung": "lehre", "age": 35})
    assert any(i == "first_aid_kit" for v in sn.profile_pending.values() for i, _ in v)


def test_body_values_depend_on_age():
    young, old = PR.body_for("maennlich", 22), PR.body_for("maennlich", 72)
    assert young["tragkraft_kg"] > old["tragkraft_kg"] and young["erholung"] > old["erholung"]
    s = Sim(SEED, get_world(SEED), PR.build_profile(SEED, {"age": 72}))
    assert s.capacity() < Sim(SEED, get_world(SEED), PR.build_profile(SEED, {"age": 22})).capacity()


def test_wohnort_changes_survivor_density():
    def near(wo):
        return sum(1 for sd in range(60) for x in S.roster(sd, wo)
                   if not x["intl"] and x["km"] <= 25)
    assert near("dorf") < near("kleinstadt") < near("grossstadt")
    assert S.roster(SEED) == S.roster(SEED, "kleinstadt")
    assert S.channel_name("regional", "grossstadt") == "Stadtforum"
    assert S.channel_name("regional") == "Regionalforum"


def test_snapshot_restore_and_replay_keep_profile(tmp_path):
    p, s = _sim({"familienstand": "verheiratet", "kinder": 1, "age": 40})
    snap = s.snapshot()
    s.restore(snap)
    assert s.profile.to_dict() == p.to_dict() and len(s.objects) == 2


def test_dialog_random_and_choices():
    out = []
    p = PR.dialog(lambda prompt="": "0" if False else "", out.append, SEED) \
        if False else None
    answers = iter(["", "", "", "", "", "", "", "", "", "", "j"])   # alles Zufall + Passt
    p = PR.dialog(lambda prompt="": next(answers, "j"), out.append, SEED)
    assert p.to_dict() == PR.random_profile(SEED).to_dict()
    assert any("Zusammenfassung" in x for x in out)
    # feste Auswahl: weiblich, Name, 41-60, Dorf, verheiratet, 1 Kind, Schulkind, Hund, Lehre, Beruf 1
    seq = iter(["1", "Anna", "3", "1", "3", "2", "2", "2", "2", "1", "j"])
    p = PR.dialog(lambda prompt="": next(seq), out.append, SEED)
    assert p.sex == "weiblich" and p.name == "Anna" and p.wohnort == "dorf"
    assert p.familienstand == "verheiratet" and len(p.household) == 2
    assert [x.species for x in p.pets] == ["hund"] and p.household[1].group == "schulkind"


def _game(tmp_path, profile, narrator=None):
    out = []
    g = P.Game(SEED, RulePlanner(), narrator, inp=lambda p="": "/ende", out=out.append,
               log_dir=tmp_path, confirm=False, profile=profile)
    return g, out


def test_main_profile_random_skips_dialog(tmp_path):
    out = []
    P.main(["--seed", "42", "--profile", "random", "--log-dir", str(tmp_path)],
           inp=lambda p="": "/ende", out=out.append)
    assert not any("Charaktererstellung" in x for x in out)
    start = json.loads(next((tmp_path).glob("*.jsonl")).read_text(encoding="utf-8").splitlines()[0])
    assert start["profile"]["name"] == PR.random_profile(SEED).name


def test_narrator_facts_hide_family_names_until_discovered(tmp_path):
    p = PR.build_profile(SEED, {"familienstand": "verheiratet", "kinder": 1, "age": 40})
    g, _ = _game(tmp_path, p)
    names = [m.name for m in p.household]
    block = g.chron.knowledge_block(g.sim)
    assert p.name in block and not any(n in block for n in names)
    ex_before = json.dumps(g.chron.knowledge_block(g.sim))
    g.sim.discover({g.sim.objects["corpse:1"]["node"]})
    after = g.chron.knowledge_block(g.sim)
    assert names[0] in after and names[1] not in ex_before


def test_discovery_fact_names_member(tmp_path):
    p = PR.build_profile(SEED, {"familienstand": "verheiratet", "kinder": 0, "age": 40})
    g, _ = _game(tmp_path, p)
    class Out:        # minimal: eine physische Aktion
        calls = []
    from proto.housesim.execute import Call
    node = g.sim.objects["corpse:1"]["node"]
    c = Call("move", (node,), True, "", 1.0, 0)
    Out.calls = [c]
    facts, _ = P.discover(g.sim, Out, node)
    assert p.household[0].name in " ".join(facts)
