"""Tests fuer klickbare Objekte + Interaktionsvorschlaege (#73): Stub-Backend, OHNE LLM/Netz.

Pruefen: Optionen kommen aus Aktions-JSONs/Primitiven/Inventar, nicht verfuegbare tragen einen Grund,
der Trockenlauf aendert den Zustand nie, "Mehr Ideen" zeigt nur Sim-Kern-bestaetigte Plaene, und jede
Ausfuehrung laeuft als normaler Zug (Zeit gebucht, Bilanz gruen)."""
import pickle

import pytest
from fastapi.testclient import TestClient

from proto.housesim import server as S

SEED = 42
ANSWERS = {"haustiere": "hund", "familienstand": "verheiratet"}


@pytest.fixture
def client(tmp_path):
    c = TestClient(S.create_app(SEED, "stub", "template", tmp_path))
    r = c.post("/api/new", json={"answers": ANSWERS})
    assert r.status_code == 200, r.text
    return c


def sess(c):
    return c.app.state.holder["session"]


def give(c, item, n=1):
    """Test-Hilfe: Gegenstand ueber den Sim-Kern-Pfad (Stack + Ledger-Quelle) ins Inventar."""
    sim = sess(c).sim
    sim._add_inv(sim._stack(item, n))
    sim.ledger["source"][("test", item)] += n


def opts(c, kind, rid, with_item=None):
    r = c.post("/api/interact/options", json={"ref": {"kind": kind, "id": rid},
                                              "with_item": with_item})
    assert r.status_code == 200, r.text
    return r.json()


def by_id(res):
    return {o["option_id"]: o for o in res["options"]}


def find(res, text):
    hit = [o for o in res["options"] if text in o["label"]]
    assert hit, f"keine Option mit {text!r}: {[o['label'] for o in res['options']]}"
    return hit[0]


def do(c, option_id):
    r = c.post("/api/interact/do", json={"option_id": option_id})
    assert r.status_code == 200, r.text
    d = r.json()
    sess(c).sim.audit()                           # Bilanz-Pruefung nach jeder Interaktion
    return d


def fridge(c):
    s = sess(c)
    return next(cid for cid, ct in s.sim.world.containers.items() if ct.otype == "fridge")


def discover_corpse(c):
    s = sess(c)
    s.sim.discover([s.sim.pos])
    cs = s._corpses()
    assert cs
    return cs[0]["id"]


def freeze(c):
    snap = sess(c).sim.snapshot()          # je Schluessel (ganze Pickle haengt an geteilten Referenzen)
    empty = pickle.dumps({})
    return {k: pickle.dumps(v) for k, v in snap.items() if pickle.dumps(v) != empty}


# ------------------------------------------------------------------ Ziele
def test_objects_listing(client):
    objs = client.get("/api/objects").json()["objects"]
    kinds = {o["ref"]["kind"] for o in objs}
    assert {"container", "door", "tap"} <= kinds
    s = sess(client)
    for o in objs:
        assert o["name"] and "ref" in o and "here" in o
        if o["ref"]["kind"] in ("container", "door", "tap"):
            x, y, w, h = o["rect"]
            assert w >= 1 and h >= 1 and o["tile"] == [x, y]
    ids = {o["ref"]["id"] for o in objs}
    assert fridge(client) in ids and "door:cellar|r47" in ids
    cellar = next(o for o in objs if o["ref"]["id"] == "door:cellar|r47")
    assert cellar["state"] == "verschlossen"
    # Leichen erst nach Entdeckung
    assert not [o for o in objs if o["ref"]["kind"] == "corpse"]
    cid = discover_corpse(client)
    objs = client.get("/api/objects").json()["objects"]
    assert cid in {o["ref"]["id"] for o in objs}
    assert s.sim.pets["pet:1"]["met"] is False
    assert not [o for o in objs if o["ref"]["kind"] == "pet"]       # Tier noch nicht gesehen


def test_no_session_and_bad_refs(tmp_path):
    c = TestClient(S.create_app(SEED, "stub", "template", tmp_path))
    assert c.get("/api/objects").status_code == 404
    assert c.post("/api/interact/options", json={"ref": {"kind": "container", "id": "o1"}}
                  ).status_code == 404
    c.post("/api/new", json={"answers": ANSWERS})
    bad = [("container", "nope"), ("door", "door:x|y"), ("corpse", "corpse:1"), ("pet", "pet:1"),
           ("tap", "r47"), ("item", "crowbar"), ("zauberei", "x")]
    for kind, rid in bad:
        r = c.post("/api/interact/options", json={"ref": {"kind": kind, "id": rid}})
        assert r.status_code in (400, 404), (kind, r.text)
        assert "error" in r.json()
    assert c.post("/api/interact/options", json={"ref": {"kind": "container"}}).status_code == 400
    assert c.post("/api/interact/do", json={"option_id": "quark"}).status_code == 404
    assert c.post("/api/interact/do", json={"option_id": "container/o317/take.gold.1"}
                  ).status_code in (404, 409)


# ------------------------------------------------------------------ Behaelter
def test_fridge_open_then_take(client):
    s = sess(client)
    fid = fridge(client)
    r = opts(client, "container", fid)
    o = find(r, "durchsuchen")
    assert o["available"] and o["minutes"] > 0 and o["reason"] is None
    assert r["prefix"].endswith(": ")
    t0 = s.sim.t
    d = do(client, o["option_id"])
    assert d["ok"] and s.sim.t > t0 and fid in s.sim.contents          # Zeit gebucht, geoeffnet
    assert s.sim.pos == s.sim.world.containers[fid].node               # lief erst hin
    st = d["state"]
    assert st["player"]["node"] == s.sim.pos
    r = opts(client, "container", fid)
    takes = [o for o in r["options"] if o["group"] == "Inhalt"]
    if not takes:
        pytest.skip("Kühlschrank mit diesem Seed leer")
    first = takes[0]
    assert first["available"] and "nehmen" in first["label"]
    n0 = len(st["inventory"])
    d = do(client, first["option_id"])
    inv = d["state"]["inventory"]
    assert len(inv) == n0 + 1 or sum(i["qty"] for i in inv) > 0
    row = inv[0]
    assert {"id", "item", "qty", "unit_kg", "mass_kg"} <= set(row)
    assert row["mass_kg"] == pytest.approx(row["unit_kg"] * row["qty"], abs=0.01)
    # stale option (Inhalt hat sich geaendert): kein Absturz, 409 oder ok=false
    stale = client.post("/api/interact/do", json={"option_id": first["option_id"]})
    assert stale.status_code in (200, 409)


def test_interact_in_same_node_leaves_figure_beside_object(client):
    """Regression: Die Figur lief nach einer Aktion weg, weil die Server-Kachel (Ankunftsmeldung des
    Clients kommt erst nach dem Zug) veraltet war und der Client sie nach der Antwort anlief."""
    import math
    s = sess(client)
    fid = fridge(client)
    o = find(opts(client, "container", fid), "durchsuchen")
    do(client, o["option_id"])                        # Figur geht in den Knoten des Objekts
    tgt = IA_info(s, fid)
    assert tgt["node"] == s.node and tgt["tile"]
    s.tile = (tgt["tile"][0] + 15, tgt["tile"][1] + 15)   # veraltete Kachel (Client lief schon hin)
    r = opts(client, "container", fid)
    o = next(x for x in r["options"] if x["available"])   # irgendeine Aktion am selben Objekt
    d = do(client, o["option_id"])
    tl = d["state"]["player"]["tile"]
    assert math.hypot(tl[0] - tgt["tile"][0], tl[1] - tgt["tile"][1]) <= 3.0


def IA_info(s, cid):
    from proto.housesim import interact as IA
    return IA.info(s, ("container", cid))


def test_container_take_too_heavy_is_unavailable(client):
    s = sess(client)
    fid = fridge(client)
    do(client, find(opts(client, "container", fid), "durchsuchen")["option_id"])
    if not s.sim.contents[fid]:
        pytest.skip("leer")
    s.sim.profile.body["tragkraft_kg"] = 0.0            # Test: keine Traglast
    for stack in list(s.sim.inv):
        pass
    r = opts(client, "container", fid)
    takes = [o for o in r["options"] if o["group"] == "Inhalt"]
    assert takes and not any(o["available"] for o in takes)
    assert "zu schwer" in takes[0]["reason"]


# ------------------------------------------------------------------ Tueren
def test_cellar_door_crowbar(client):
    s = sess(client)
    res = opts(client, "door", "door:cellar|r47")
    tool = find(res, "mit Werkzeug aufbrechen")
    assert not tool["available"] and "Brecheisen" in tool["reason"]
    assert tool["needs"] and tool["uses"] == []
    bare = find(res, "ohne Werkzeug")
    assert bare["available"] and "Verletzung" in bare["label"]
    assert find(res, "aufschließen")["available"]          # Schluessel bekannt (Haus)
    assert [o["available"] for o in res["options"]] == sorted(
        [o["available"] for o in res["options"]], reverse=True)       # verfuegbar zuerst
    before = freeze(client)
    opts(client, "door", "door:cellar|r47")
    assert freeze(client) == before                       # Trockenlauf aendert nichts
    give(client, "crowbar")
    res = opts(client, "door", "door:cellar|r47")
    forced = find(res, "Brecheisen/Brechstange aufbrechen")
    assert forced["available"] and [u["item"] for u in forced["uses"]] == ["crowbar"]
    # Benutzen-mit: nur Optionen, die das Brecheisen nutzen
    only = opts(client, "door", "door:cellar|r47", with_item="crowbar")
    assert only["options"] and all(
        any(u["item"] == "crowbar" for u in o["uses"]) for o in only["options"])
    t0 = s.sim.t
    d = do(client, forced["option_id"])
    assert d["ok"] and s.sim.locks["cellar"] != "locked" and s.sim.t > t0
    assert not any("aufbrechen" in o["label"] for o in opts(client, "door", "door:cellar|r47")["options"])


def test_unavailable_do_changes_nothing(client):
    s = sess(client)
    res = opts(client, "door", "door:cellar|r47")
    tool = find(res, "mit Werkzeug aufbrechen")
    t0, snap = s.sim.t, freeze(client)
    d = do(client, tool["option_id"])
    assert d["ok"] is False and d["reason"] and "geht gerade nicht" in d["narration"]
    assert s.sim.t == t0 and freeze(client) == snap


# ------------------------------------------------------------------ Leiche
def test_corpse_cover_carry_bury(client):
    s = sess(client)
    cid = discover_corpse(client)
    res = opts(client, "corpse", cid)
    cover = find(res, "zudecken")
    assert not cover["available"] and cover["needs"] and "Gegenstand" in cover["reason"]
    assert find(res, "tragen")["available"] or find(res, "tragen")["reason"]
    bury = find(res, "begraben")
    assert not bury["available"] and "Schaufel" in " ".join(bury["needs"])
    assert find(res, "in den Garten") and find(res, "in den Nebenraum")
    give(client, "blanket")
    res = opts(client, "corpse", cid)
    cover = find(res, "zudecken")
    assert cover["available"] and [u["item"] for u in cover["uses"]] == ["blanket"]
    assert "Decke" in cover["label"]
    only = opts(client, "corpse", cid, with_item="blanket")
    assert [o["label"] for o in only["options"]] == [cover["label"]]
    assert opts(client, "corpse", cid, with_item="crowbar" if False else "blanket")["note"] is None
    d = do(client, cover["option_id"])
    assert d["ok"] and s.sim.obj_get(cid) == "zugedeckt" and s.sim.count("blanket") == 0
    assert [c for c in d["state"]["corpses"] if c["id"] == cid][0]["covered"]
    # zugedeckt: Option verschwindet
    assert not [o for o in opts(client, "corpse", cid)["options"] if "zudecken" in o["label"]]
    give(client, "shovel")
    bury = find(opts(client, "corpse", cid), "begraben")
    assert not bury["available"] and bury["reason"]        # drinnen: nur draussen moeglich
    assert [u["item"] for u in bury["uses"]] == ["shovel"]


def test_corpse_with_unfitting_item_has_note(client):
    cid = discover_corpse(client)
    give(client, "hammer")
    only = opts(client, "corpse", cid, with_item="hammer")
    assert only["options"] == [] and "Hammer" in only["note"]
    r = client.post("/api/interact/options", json={"ref": {"kind": "corpse", "id": cid},
                                                    "with_item": "gold"})
    assert r.status_code == 400


# ------------------------------------------------------------------ Tier
def test_dog_feed_stroke(client):
    s = sess(client)
    s.sim.pets["pet:1"]["met"] = True
    s.sim.pets["pet:1"]["food"] = 0.3
    objs = client.get("/api/objects").json()["objects"]
    assert "pet:1" in {o["ref"]["id"] for o in objs}
    res = opts(client, "pet", "pet:1")
    feed = find(res, "füttern")
    assert not feed["available"] and "Tierfutter" in " ".join(feed["needs"])
    assert find(res, "streicheln")["available"]
    assert not [o for o in res["options"] if "befreien" in o["label"]]    # nicht eingesperrt
    give(client, "pet_food", 2)
    feed = find(opts(client, "pet", "pet:1"), "füttern")
    assert feed["available"] and feed["uses"][0]["item"] == "pet_food"
    f0 = s.sim.pets["pet:1"]["food"]
    d = do(client, feed["option_id"])
    assert d["ok"] and s.sim.pets["pet:1"]["food"] > f0 and s.sim.count("pet_food") < 2
    assert s.sim.pos == s.sim.pets["pet:1"]["node"]            # Figur ging zum Tier
    d = do(client, find(opts(client, "pet", "pet:1"), "streicheln")["option_id"])
    assert d["ok"]


def test_locked_dog_can_be_freed(client):
    s = sess(client)
    p = s.sim.pets["pet:1"]
    p["met"], p["status"] = True, "eingesperrt"
    res = opts(client, "pet", "pet:1")
    free = find(res, "befreien")
    assert free["available"]
    do(client, free["option_id"])
    assert s.sim.pets["pet:1"]["status"] == "folgt"
    assert not [o for o in opts(client, "pet", "pet:1")["options"] if "befreien" in o["label"]]


# ------------------------------------------------------------------ Hahn + Gegenstaende
def test_tap_and_item_options(client):
    s = sess(client)
    taps = [o for o in client.get("/api/objects").json()["objects"] if o["ref"]["kind"] == "tap"]
    tid = taps[0]["ref"]["id"]
    res = opts(client, "tap", tid)
    fill = find(res, "abfüllen")
    assert not fill["available"] and "leere Flasche" in " ".join(fill["needs"])
    assert find(res, "trinken")["available"] == s.sim.tap_ok()
    give(client, "empty_bottle", 2)
    fill = find(opts(client, "tap", tid), "abfüllen")
    assert fill["available"] and fill["uses"][0]["item"] == "empty_bottle"
    only = opts(client, "tap", tid, with_item="empty_bottle")
    assert only["options"] and all(o["uses"] for o in only["options"])
    d = do(client, fill["option_id"])
    assert d["ok"] and s.sim.count("tap_water_bottle") == 1
    item_opts = opts(client, "item", "tap_water_bottle")
    assert find(item_opts, "trinken") and find(item_opts, "ablegen")
    d = do(client, find(item_opts, "ablegen")["option_id"])
    assert d["ok"] and s.sim.count("tap_water_bottle") == 0


# ------------------------------------------------------------------ Ideen
class FakePlanner:
    """Liefert absichtlich gemischte Ideen: nur die ausfuehrbare, zum Objekt passende darf bleiben."""
    name = "fake"

    def __init__(self, fid):
        self.fid = fid
        self.calls = 0

    def plan(self, text, excerpt):                       # Freitext nie gebraucht
        return {"steps": [], "gaps": []}, {}

    def ideas(self, ctx):
        self.calls += 1
        f = self.fid

        def st(prim, **kw):
            base = dict(prim=prim, target=None, item=None, filter=None, qty=None, tool=None,
                        minutes=None, action_id=None, action_args=None, message=None)
            base.update(kw)
            return base
        node = ctx["ref"]["node"]
        return {"ideas": [
            {"label": "Erst hingehen, dann durchsuchen", "steps": [st("move", target=node),
                                                                    st("open", target=f)]},
            {"label": "Zaubern", "steps": [st("zaubern", target=f)]},
            {"label": "Tür aufbrechen ohne Brecheisen",
             "steps": [st("force", target="cellar", tool="crowbar")]},
            {"label": "Gewehr nehmen", "steps": [st("take", item="rifle", qty=1)]},
            {"label": "Gewehr aus dem Schrank holen",
             "steps": [st("open", target=f), st("take", item="rifle", qty=1)]},
            {"label": "Festlegen", "steps": [st("declare", item="crowbar", qty=1, target=f)]},
            {"label": "Etwas ganz anderes", "steps": [st("wait", minutes=30)]},
            {"label": "Neue Aktion", "steps": [st("action", action_id="gibts_nicht")]},
            {"label": "", "steps": []},
            "kaputt",
        ]}, {"cost_usd": 0.0}


def test_more_ideas_only_dry_run_confirmed(client):
    s = sess(client)
    fid = fridge(client)
    s.game.planner = FakePlanner(fid)
    before = freeze(client)
    r = client.post("/api/interact/ideas", json={"ref": {"kind": "container", "id": fid}})
    assert r.status_code == 200, r.text
    res = r.json()
    assert freeze(client) == before                       # nichts davon hat etwas gebucht
    labels = [o["label"] for o in res["options"]]
    assert labels == ["Erst hingehen, dann durchsuchen"]
    assert res["proposed"] == 10 and res["dropped"] == 9
    o = res["options"][0]
    assert o["idea"] and o["available"] and o["group"] == "Idee" and o["minutes"] > 0
    # Ausfuehrung ueber den normalen Sim-Kern-Pfad
    t0 = s.sim.t
    d = do(client, o["option_id"])
    assert d["ok"] and fid in s.sim.contents and s.sim.t > t0
    # Idee ist verbraucht: neue Anfrage -> Cache neu; alte ID wird nicht blind ausgefuehrt
    r2 = client.post("/api/interact/ideas", json={"ref": {"kind": "container", "id": fid}})
    assert r2.status_code == 200
    assert r2.json()["options"] == []         # schon durchsucht: die Idee bewirkt nichts mehr
    log = s.game.log_path.read_text(encoding="utf-8")        # Verwerfungsgruende stehen im Log
    assert '"kind": "ideas"' in log and "Trockenlauf scheitert" in log
    assert "nichts zu tun" in log and "ungültige Schritte" in log


def test_ideas_stale_id_and_no_llm_support(client):
    s = sess(client)
    fid = fridge(client)
    s.game.planner = object()                            # kein ideas() -> keine Ideen, kein Absturz
    res = client.post("/api/interact/ideas", json={"ref": {"kind": "container", "id": fid}}).json()
    assert res["options"] == [] and res["note"]
    r = client.post("/api/interact/do", json={"option_id": f"container/{fid}/idea.1"})
    assert r.status_code == 409


def test_ideas_planner_exception_is_harmless(client):
    class Boom:
        name = "boom"

        def ideas(self, ctx):
            raise RuntimeError("Netz weg")
    sess(client).game.planner = Boom()
    r = client.post("/api/interact/ideas", json={"ref": {"kind": "door", "id": "door:cellar|r47"}})
    assert r.status_code == 200 and r.json()["options"] == []


def test_stub_planner_ideas_validated(client):
    """Der echte Stub liefert eine Idee; sie erscheint nur, wenn sie ausfuehrbar und neu ist."""
    fid = fridge(client)
    res = client.post("/api/interact/ideas", json={"ref": {"kind": "container", "id": fid}}).json()
    assert [o["idea"] for o in res["options"]] == [True]
    d = do(client, res["options"][0]["option_id"])
    assert d["ok"]


# ------------------------------------------------------------------ Zustand / Bilanz
def test_state_inventory_fields_and_ledger_after_many_interactions(client):
    s = sess(client)
    give(client, "crowbar")
    give(client, "bread")
    st = client.get("/api/state").json()
    inv = {i["id"]: i for i in st["inventory"]}
    assert inv["bread"]["state"] in ("frisch", "noch gut", "angegangen")
    assert inv["bread"]["edible"] and inv["crowbar"]["state"] is None
    assert inv["crowbar"]["mass_kg"] == pytest.approx(2.0)
    assert all(i["item"] and i["qty"] >= 1 for i in st["inventory"])
    # mehrere Zuege hintereinander: Bilanz bleibt grün, Zeit steigt monoton
    t = s.sim.t
    for kind, rid in (("container", fridge(client)), ("door", "door:cellar|r47")):
        for o in opts(client, kind, rid)["options"]:
            if o["available"] and "aufbrechen" not in o["label"] and "verbarrikadieren" not in o["label"]:
                do(client, o["option_id"])
                assert s.sim.t >= t
                t = s.sim.t
    s.sim.audit()
    assert s.sim.alive
