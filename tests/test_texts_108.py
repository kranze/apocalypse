"""#108: Texte/Komfort - Dativ, keine internen IDs, keine Nummer 0, Alles nehmen, Bett, Profil."""
import pytest
from fastapi.testclient import TestClient

from proto.housesim import buildings as BL
from proto.housesim import chronicle as CH
from proto.housesim import interact as IA
from proto.housesim import items as IT
from proto.housesim import pets as PETS
from proto.housesim import profile as PR
from proto.housesim import server as S

SEED = 42


@pytest.fixture
def client(tmp_path):
    c = TestClient(S.create_app(SEED, "stub", "template", tmp_path))
    assert c.post("/api/new", json={"answers": {"familienstand": "verheiratet"}}).status_code == 200
    return c


def sess(c):
    return c.app.state.holder["session"]


# ---- 1 Grammatik
def test_house_name_is_dative():
    assert PETS.house_name(None, "home") == "dem Haus"
    assert PETS.house_name(None, "n1") == "Nachbarhaus 1"      # Eigenname: ohne Artikel


# ---- 2 keine interne ID im Protokoll
def test_action_label_is_german_not_id():
    assert CH.action_label("window_climb") == "Durchs Fenster steigen"
    assert CH.action_label("gibt_es_nicht") == "Handlung"
    assert CH.action_label(None) == "Handlung"


# ---- 3 Gebaeudenamen
def test_building_label_no_zero_and_one_based():
    ex = {"buildings": [{"id": 0, "type": "supermarket"}, {"id": 1, "type": "house"},
                        {"id": 2, "type": "house"}, {"id": 5, "type": "house"}]}
    assert BL.building_label(ex, ex["buildings"][0]) == "Supermarkt"
    assert [BL.building_label(ex, b) for b in ex["buildings"][1:]] == ["Haus 1", "Haus 2", "Haus 3"]


# ---- 4 Alles nehmen
def _open_home_container(c):
    sim = sess(c).sim
    for cid, cont in sorted(sim.world.containers.items()):
        if cont.node in sim.world.home_rooms and cont.xy:
            r = c.post("/api/interact/do", json={"option_id": f"container/{cid}/open"})
            if r.status_code == 200 and sim.contents.get(cid):
                return cid
    pytest.skip("kein befuellter Behaelter")


def test_take_all_first_option_and_label(client):
    cid = _open_home_container(client)
    r = client.post("/api/interact/options", json={"ref": {"kind": "container", "id": cid}}).json()
    assert r["options"][0]["label"].startswith("Alles nehmen")
    assert r["options"][0]["option_id"].endswith("/takeall")
    for o in r["options"]:
        assert "×)" not in o["label"]
        if o["label"].startswith("alle "):
            assert o["label"].split()[1].endswith("×")


def test_take_all_takes_and_audits(client):
    cid = _open_home_container(client)
    sim = sess(client).sim
    n_before = sum(s["qty"] for s in sim.contents[cid])
    d = client.post("/api/interact/do", json={"option_id": f"container/{cid}/takeall"})
    assert d.status_code == 200, d.text
    sim.audit()
    assert sum(s["qty"] for s in sim.contents[cid]) < n_before


def test_take_all_respects_carry_limit(client):
    sim = sess(client).sim
    heavy = max((k for k in IT.ITEMS if IT.carry_mass(k) > 0 and not IT.info(k).get("cap")),
                key=IT.carry_mass)
    steps, left = IA.take_all_plan(sim, {heavy: {"qty": 500, "q": 1.0}})
    took = sum(s.qty for s in steps)
    assert left > 0 and took + left == 500
    assert sim.load() + IT.carry_mass(heavy) * took <= sim.capacity() + 1e-6


# ---- 5 Bett
def test_bed_is_clickable_and_sleeps(client):
    s = sess(client)
    objs = client.get("/api/objects").json()["objects"]
    beds = [o for o in objs if o["ref"]["kind"] == "bed"]
    assert beds, "keine Betten als Ziele"
    res = client.post("/api/interact/options", json={"ref": beds[0]["ref"]}).json()
    opt = next(o for o in res["options"] if o["label"] == "Schlafen")
    s.sim.sleep_need = 0.2
    t0 = s.sim.t
    r = client.post("/api/interact/do", json={"option_id": opt["option_id"]})
    assert r.status_code == 200, r.text
    assert s.sim.t > t0
    s.sim.audit()


# ---- 6 Profil
def test_random_profiles_plausible():
    for seed in range(400):
        p = PR.random_profile(seed)
        assert p.age >= PR.MIN_AUSBILDUNG_AGE[p.ausbildung]
        assert not (p.beruf == "arbeitslos" and p.age >= 50)
        kids = [m for m in p.household if m.relation == "kind"]
        partner = [m for m in p.household if m.relation == "partner"]
        mother = p.age if p.sex == "weiblich" else (
            partner[0].age if partner and partner[0].sex == "weiblich" else None)
        for k in kids:
            if mother is not None:
                assert mother - k.age <= PR.MAX_MOTHER_AGE, (seed, mother, k.age)
