"""Tests fuer die HTTP-API des Haus-Sims (#71) - FastAPI TestClient, Stub-Backend, OHNE LLM/Netz."""
import json

import pytest
from fastapi.testclient import TestClient

from proto.housesim import play as P
from proto.housesim import server as S
from proto.housesim.sim import get_world

SEED = 42
FAMILY = {"familienstand": "verheiratet", "kinder": 0, "haustiere": "hund"}


@pytest.fixture
def client(tmp_path):
    c = TestClient(S.create_app(SEED, "stub", "template", tmp_path))
    return c


def new(client, answers=None, **kw):
    r = client.post("/api/new", json={"answers": answers, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def sess(client):
    return client.app.state.holder["session"]


def center(w, node):
    rx, ry, rw, rh = w.nodes[node].rects[0]
    return [rx + rw // 2, ry + rh // 2]


def test_options_and_preview(client):
    qs = client.get("/api/profile/options").json()["questions"]
    keys = [q["key"] for q in qs]
    assert keys == ["sex", "name", "age_range", "wohnort", "familienstand", "kinder",
                    "haustiere", "ausbildung", "beruf"]
    sex = qs[0]
    assert sex["kind"] == "choice" and sex["allow_random"]
    assert {"value": "weiblich", "label": "weiblich"} in sex["choices"]
    kids = next(q for q in qs if q["key"] == "kinder")
    assert kids["kind"] == "children" and set(kids["group_choices"]) == {"0", "1", "2", "3"}
    assert next(q for q in qs if q["key"] == "name")["suggestion"]
    r = client.post("/api/profile/preview", json={"answers": {"sex": "maennlich", "age_range": 2,
                                                              "beruf": "arzt"}})
    assert r.status_code == 200
    d = r.json()
    assert d["sex"] == "maennlich" and 41 <= d["age"] <= 60 and d["beruf"] == "arzt"
    assert d["summary"] and d["beruf_label"]
    a = client.post("/api/profile/preview", json={"answers": {}}).json()
    b = client.post("/api/profile/preview", json={"answers": {}}).json()
    assert a == b                                   # Zufall deterministisch per Seed
    assert client.post("/api/profile/preview", json={"answers": "x"}).status_code == 400


def test_no_session_404_and_validation(client):
    for r in (client.get("/api/state"), client.post("/api/act", json={"text": "x"}),
              client.post("/api/move", json={"tile": [1, 1]})):
        assert r.status_code == 404 and "error" in r.json()
    assert client.post("/api/act", json={}).status_code == 400
    new(client)
    assert client.post("/api/act", json={"text": "  "}).status_code == 400
    assert client.post("/api/move", json={"tile": [1]}).status_code == 400
    assert client.post("/api/move", json={"tile": [-5, 10]}).status_code == 400
    assert client.post("/api/new", json={"seed": 7}).status_code == 409


def test_new_with_answers_and_random(client, tmp_path):
    d = new(client, {"name": "Lena Hofmann", "sex": "weiblich", "age_range": 1, "beruf": "pflege",
                     "familienstand": "ledig", "kinder": 0, "haustiere": "keine"})
    st = d["state"]
    assert d["narration"] and "/hilfe" not in d["narration"]
    assert st["profile"]["name"] == "Lena Hofmann" and st["profile"]["beruf"] == "Pflegekraft"
    assert st["seed"] == SEED and st["player"]["alive"] and st["player"]["node_name"]
    assert st["time"]["day"] == 0 and st["time"]["clock"] == "07:00"
    assert st["corpses"] == [] and st["pets"] == []
    assert len(st["player"]["tile"]) == 2
    for k in ("hunger", "thirst", "fatigue", "mood", "health"):
        assert {"label", "value"} <= set(st["status"][k])
    a = client.post("/api/new", json={"answers": None, "seed": SEED}).json()["state"]["profile"]
    b = client.post("/api/new", json={}).json()["state"]["profile"]
    assert a == b                                   # Zufallsprofil deterministisch per Seed
    assert client.get("/api/state").json()["profile"] == a
    logs = list(tmp_path.glob("*.jsonl"))           # Diagnose-Log wie bei play.py
    assert logs and json.loads(logs[0].read_text(encoding="utf-8").splitlines()[0])["kind"] == "start"


def test_act_free_text(client, tmp_path):
    new(client, FAMILY)
    r = client.post("/api/act", json={"text": "Ich schaue in den Kühlschrank"})
    assert r.status_code == 200
    d = r.json()
    assert "Kühlschrank" in d["narration"] and isinstance(d["events"], list)
    st = d["state"]
    assert st["time"]["minutes"] > 0 and st["player"]["node_name"] == "Küche"
    assert client.get("/api/state").json()["player"]["tile"] == st["player"]["tile"]
    assert any("Kühlschrank" in ln for ln in st["log_tail"])
    t0 = st["time"]["minutes"]                      # Frage: keine Zeit
    q = client.post("/api/act", json={"text": "Wo bin ich?"}).json()
    assert q["narration"] and q["state"]["time"]["minutes"] == t0
    recs = [json.loads(ln) for ln in next(tmp_path.glob("*.jsonl")).read_text(
        encoding="utf-8").splitlines()]
    assert [r["input"] for r in recs if r["kind"] == "turn"][0] == "Ich schaue in den Kühlschrank"


def test_move_into_neighbour_room_and_discovery(client):
    new(client, FAMILY)
    w = get_world(SEED)
    bed = w.home_rooms[0]
    kueche = next(n for n in w.home_rooms if w.nodes[n].rtype == "kueche")
    rx, ry, rw, rh = w.nodes[kueche].rects[0]
    assert w.node_at_tile(rx + 1, ry + 1) == kueche
    st0 = client.get("/api/state").json()
    assert st0["player"]["node"] == bed and st0["corpses"] == [] and st0["pets"] == []
    r = client.post("/api/move", json={"tile": [rx + 5, ry + 5]}).json()
    assert r["ok"] and r["narration"] and r["state"]["player"]["node"] == kueche
    assert r["state"]["player"]["tile"] == [rx + 5, ry + 5]
    assert r["state"]["time"]["minutes"] > 0
    corpses = r["state"]["corpses"]                 # Partner im Schlafzimmer entdeckt
    assert len(corpses) == 1 and corpses[0]["name"] and corpses[0]["visual"] == "fresh"
    assert any(e["kind"] == "discovery" for e in r["events"])
    assert w.node_at_tile(*corpses[0]["tile"]) == bed   # Darstellungs-Kachel liegt im Raum
    t = r["state"]["time"]["minutes"]               # gleicher Knoten: gratis, kein Text
    r2 = client.post("/api/move", json={"tile": [rx + 2, ry + 8]}).json()
    assert r2["ok"] and r2["narration"] is None and r2["state"]["time"]["minutes"] == t
    assert r2["state"]["player"]["tile"] == [rx + 2, ry + 8]
    blocked = next(o for o in w.home_objs if o["node"] == kueche and o["blocks"])
    r3 = client.post("/api/move", json={"tile": [blocked["x"], blocked["y"]]}).json()
    assert not r3["ok"] and r3["state"]["player"]["tile"] == [rx + 2, ry + 8]


def test_corpse_not_in_state_before_discovery(client):
    new(client, FAMILY)
    client.post("/api/act", json={"text": "Wo bin ich?"})   # Frage entdeckt nichts
    assert client.get("/api/state").json()["corpses"] == []
    client.post("/api/act", json={"text": "ich gehe in die Küche"})
    cs = client.get("/api/state").json()["corpses"]
    assert len(cs) == 1 and cs[0]["id"].startswith("corpse:")


def test_move_blocked_door(client):
    new(client, FAMILY)
    s = sess(client)
    w = s.sim.world
    bed = s.sim.pos
    nb = next(n for n in w.adj[bed] if n in w.home_rooms and not w.edges[(bed, n)]["outside"])
    s.sim.obj_state[s.sim.door_id(bed, nb)] = {"zustand": "verbarrikadiert"}
    before = client.get("/api/state").json()
    r = client.post("/api/move", json={"tile": center(w, nb)}).json()
    assert r["ok"] is False and r["narration"]
    assert r["state"]["player"]["node"] == bed
    assert r["state"]["time"]["minutes"] == before["time"]["minutes"]
    assert w.node_at_tile(*r["state"]["player"]["tile"]) == bed


def test_move_outside_and_pets(client):
    new(client, FAMILY)
    st = client.get("/api/state").json()
    assert st["pets"] == []                          # eigenes Tier: erst wenn gesehen
    sim = sess(client).sim
    w = sim.world
    dog = next(p for p in sim.pets.values() if p["own"])
    r = client.post("/api/move", json={"tile": center(w, dog["node"])}).json()
    assert r["ok"]
    own = [p for p in r["state"]["pets"] if p["own"]]
    assert len(own) == 1 and own[0]["species"] == "hund" and own[0]["name"]
    assert own[0]["following"] and own[0]["tile"] is not None
    assert any(e["kind"] == "pet" for e in r["events"])
    px, py = r["state"]["player"]["tile"]            # Hund neben dem Spieler, nicht darauf
    dx, dy = own[0]["tile"]
    assert (dx, dy) != (px, py) and max(abs(dx - px), abs(dy - py)) <= 2
    street = next(n for n in w.nodes.values() if n.kind == "outdoor" and n.zone == "home")
    r = client.post("/api/move", json={"tile": [int(street.pos[0]), int(street.pos[1])]}).json()
    assert r["ok"] and r["state"]["player"]["node"] == street.id
    assert r["state"]["pets"][0]["following"]


def test_corpse_tiles_stable_unique_free(client):
    new(client, {"familienstand": "verheiratet", "kinder": 2,
                 "kind_groups": ["schulkind", "schulkind"], "age_range": 2, "haustiere": "katze"})
    w = get_world(SEED)
    s = sess(client)
    for n in w.home_rooms:                           # alles ablaufen -> alles entdeckt
        client.post("/api/move", json={"tile": center(w, n)})
    s1 = client.get("/api/state").json()
    s2 = client.get("/api/state").json()
    assert s1["corpses"] == s2["corpses"] and len(s1["corpses"]) >= 3
    tiles = [tuple(c["tile"]) for c in s1["corpses"]]
    assert len(set(tiles)) == len(tiles)
    for c in s1["corpses"]:
        n = w.node_at_tile(*c["tile"])
        assert tuple(c["tile"]) not in s.layout._blocked(n)


def test_covered_corpse_and_visual(client):
    new(client, FAMILY)
    w = get_world(SEED)
    kueche = next(n for n in w.home_rooms if w.nodes[n].rtype == "kueche")
    client.post("/api/move", json={"tile": center(w, kueche)})
    sess(client).sim.obj_state["corpse:1"]["zustand"] = "zugedeckt"
    assert client.get("/api/state").json()["corpses"][0]["covered"] is True
    assert S.visual_of(2) == "fresh" and S.visual_of(5) == "decayed"
    assert S.visual_of(10) == "skeleton"


def test_cli_turn_output_unchanged(tmp_path):
    """Die CLI sammelt den Zugtext nur zusaetzlich ein: Ausgabe wie zuvor."""
    from proto.housesim.intent import RulePlanner
    out = []
    g = P.Game(42, RulePlanner(), None, inp=lambda p="": "", out=out.append, log_dir=tmp_path,
               confirm=False)
    res = g.submit("ich schaue in den Kühlschrank")
    assert out[-1].startswith("[Tag 0") and out[:-1] == res.lines
    assert "Kühlschrank" in res.narration and g._cap is None


# ================================================================ Integration Client <-> Server
def test_random_names_match_sex_and_members_have_sex():
    from proto.housesim import profile as PR
    vor, _ = PR._names()
    for seed in range(40):
        for sex in ("weiblich", "maennlich"):
            p = PR.build_profile(seed, {"sex": sex, "familienstand": "verheiratet", "kinder": 3,
                                        "age_range": 2})
            pool = vor["f"] if sex == "weiblich" else vor["m"]
            assert p.name.split()[0] in pool
            partner = next(m for m in p.household if m.relation == "partner")
            assert partner.sex == ("maennlich" if sex == "weiblich" else "weiblich")
            for m in p.household:
                assert m.name in vor["f" if m.sex == "weiblich" else "m"]
        d = PR.build_profile(seed, {"sex": "divers", "familienstand": "verheiratet", "age_range": 1})
        assert next(m for m in d.household if m.relation == "partner").sex in ("weiblich", "maennlich")
    for s in ("weiblich", "maennlich", "divers"):               # Vorschlaege je Geschlecht
        assert PR.suggest_name(SEED, s)


def test_random_marker_and_old_profile_json_loadable():
    from proto.housesim import profile as PR
    a = PR.build_profile(SEED, {"sex": "zufall", "kinder": "zufall", "kind_groups": ["zufall"]})
    assert a.sex in PR.SEXES
    d = PR.build_profile(SEED, {"familienstand": "verheiratet", "kinder": 2}).to_dict()
    for m in d["household"]:
        m.pop("sex")                                            # altes JSON ohne Geschlecht
    old = PR.Profile.from_dict(d)
    assert all(m.sex in ("weiblich", "maennlich", "") for m in old.household)
    assert old.household[0].sex == PR.infer_sex(old.household[0].name)
    m = PR.Member("Xyz", 5, "kind")                             # unbekannter Name: neutral
    assert m.sex == "" and m.role() == "dein Kind" and m.subj() == "Das Kind"
    assert PR.Member("Heike", 30, "partner", sex="weiblich").role() == "deine Partnerin"
    assert PR.Member("Jonas", 30, "partner", sex="maennlich").role() == "dein Partner"
    assert PR.Member("Ursula", 6, "kind", sex="weiblich").role() == "deine Tochter"
    assert PR.Member("Markus", 6, "kind", sex="maennlich").role() == "dein Sohn"


def test_preview_summary_rows_readable(client):
    d = client.post("/api/profile/preview", json={"answers": {
        "familienstand": "verheiratet", "kinder": 1, "haustiere": "hund"}}).json()
    rows = {r["label"]: r for r in d["summary_rows"]}
    assert set(rows) == {"Name", "Alter", "Wohnort", "Familie", "Haustiere", "Beruf"}
    fam = rows["Familie"]["text"]
    assert ("Partnerin" in fam or "Partner " in fam) and ("Tochter" in fam or "Sohn" in fam)
    assert "Hund" in rows["Haustiere"]["text"]
    assert all(r["keys"] for r in d["summary_rows"])
    assert "{" not in "".join(r["text"] for r in d["summary_rows"])


def _kids_game(client, **kw):
    answers = {"sex": "weiblich", "familienstand": "verheiratet", "kinder": 3, "age_range": 2,
               "kind_groups": ["schulkind"] * 3}
    new(client, answers)
    return sess(client)


def test_one_discovery_event_per_room_with_all_names(client):
    s = _kids_game(client)
    g, w = s.game, s.game.sim.world
    kids = [m for m in g.sim.profile.household if m.relation == "kind"]
    node = g.sim.objects["corpse:2"]["node"]
    assert all(g.sim.objects[f"corpse:{i + 2}"]["node"] == node for i in range(len(kids)))
    r = client.post("/api/move", json={"tile": center(w, node)}).json()
    disc = [e for e in r["events"] if e["kind"] == "discovery" and len(e["names"]) > 1]
    assert len(disc) == 1 and sorted(disc[0]["names"]) == sorted(k.name for k in kids)
    assert len([e for e in r["events"] if e["kind"] == "discovery"]) == 2   # Eltern-Raum + Kinder-Raum
    txt = r["narration"]
    assert txt.count("steif und kalt") == 0
    for k in kids:
        assert k.name in disc[0]["text"]
    assert "Keins der Kinder rührt sich" in disc[0]["text"]
    assert "Er ist steif" not in txt


def test_partner_discovered_on_first_action_in_room_not_on_leaving(client):
    new(client, {"sex": "weiblich", "familienstand": "verheiratet", "kinder": 0})
    s = sess(client)
    sim, w = s.game.sim, s.game.sim.world
    partner = sim.profile.household[0]
    assert partner.sex == "maennlich" and not sim.discovered["corpses"]
    intro_state = client.get("/api/state").json()
    assert intro_state["corpses"] == []                         # nicht im Intro/Start-State
    home = sim.pos
    target = next(n for n in w.home_rooms if n != home)
    r = client.post("/api/move", json={"tile": center(w, target)}).json()
    narr = r["narration"]
    assert "dein Partner " + partner.name in narr and "Er rührt sich nicht" in narr
    assert narr.index(partner.name) < narr.index("Du gehst")    # zuerst der Raum, in dem er war
    assert len([e for e in r["events"] if e["kind"] == "discovery"]) == 1
    assert [c["name"] for c in r["state"]["corpses"]] == [partner.name]


def test_discovery_narration_never_about_room_just_left(client):
    new(client, {"sex": "maennlich", "familienstand": "verheiratet", "kinder": 1, "age_range": 2})
    s = sess(client)
    sim, w = s.game.sim, s.game.sim.world
    kid_node = sim.objects["corpse:2"]["node"]
    assert kid_node != sim.pos
    # Erste Aktion im Schlafzimmer (nicht-Bewegung) entdeckt die Partnerin dort
    r = client.post("/api/act", json={"text": "Ich warte eine Minute"}).json()
    assert "deine Partnerin" in r["narration"]
    # Betreten des Kinderzimmers: Erzaehlung betrifft das betretene Zimmer
    r = client.post("/api/move", json={"tile": center(w, kid_node)}).json()
    room_name = w.nodes[kid_node].name
    disc = [e for e in r["events"] if e["kind"] == "discovery"]
    assert len(disc) == 1 and room_name.split()[0][:4] in disc[0]["text"]
    assert "deine Partnerin" not in disc[0]["text"]


def test_mood_scale_and_label_at_start(client):
    st = new(client, None)["state"]
    m = st["status"]["mood"]
    assert 0.0 <= m["value"] <= 1.0 and m["value"] == 0.5 and m["label"] == "ruhig"
    seen = []
    for mood in (1.0, 0.5, 0.0, -0.3, -0.6, -0.9, -1.0):
        seen.append((S.mood_value(mood), S._word(mood, S.MOOD)))
    vals = [v for v, _ in seen]
    assert vals == sorted(vals, reverse=True) and vals[0] == 1.0 and vals[-1] == 0.0
    labels = [lab for _, lab in seen]
    assert labels[0] == "gefasst" and labels[-1] == "verzweifelt"
    # nach der Entdeckung (Trauer) sinkt Wert UND Wort
    sess(client).sim.mood = -0.4
    m2 = client.get("/api/state").json()["status"]["mood"]
    assert m2["value"] < 0.5 and m2["label"] == "gedrückt"
