"""Hex-Welt (#92): alle Gebaeude angelegter Zellen sind Sim-Orte (Raeume, Behaelter, Tueren mit
Zustand). Synthetische Welt (fiktiver Ursprung), kein Netz."""
import math
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from proto.housesim import buildings as BL
from proto.housesim import interact as IA
from proto.housesim import server as SRV
from proto.housesim import sim as simmod
from proto.housesim import world as hw
from proto.worldgen.hexworld import cells as hc
from proto.worldgen.hexworld.store import OverviewDB

from test_water_sources import FakeSess, LAT0, LON0, SEED, synthetic


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("bld92")
    els = synthetic()
    db = OverviewDB.build(d / "ov.sqlite", els, LAT0, LON0, 2000)
    cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
    cw.ensure_ring(cw.start_cell(), 1)
    simmod.set_cell_world(cw)
    try:
        yield {"cw": cw, "world": hw.build(SEED, cells=cw)}
    finally:
        simmod.set_cell_world(None)


def mk(env):
    s = simmod.Sim(SEED, env["world"])
    s.inv.clear()
    return s


def foreign(env, locked):
    """Ein fremdes Gebaeude mit Behaeltern und passendem Haustuerzustand."""
    w = env["world"]
    for key, b in sorted(w.bld.items()):
        ok = (w.locks_init.get(b["lock"]) == "locked") == locked
        if ok and b["containers"]:
            return b
    pytest.skip("kein passendes Gebaeude in der synthetischen Welt")


def test_every_building_becomes_nodes(env):
    w, cw = env["world"], env["cw"]
    total = sum(len(cw.export(c)["buildings"]) for c in cw.materialized())
    assert len(w.bld) + len(w.placed) == total
    assert len(w.bld) > 10
    for b in w.bld.values():
        assert all(n in w.nodes for n in b["nodes"]) and b["entrance"] in w.nodes
        assert w.route(b["entrance"], b["entry"]) is not None
        assert all(w.nodes[n].bld == (b["cell"], b["id"]) for n in b["nodes"])
    locked = sum(1 for b in w.bld.values() if w.locks_init.get(b["lock"]) == "locked")
    assert 0 < locked < len(w.bld)               # fremde Haeuser ueberwiegend, nicht alle verschlossen


def test_deterministic_and_idempotent(env):
    w = env["world"]
    again = hw.build(SEED, cells=env["cw"])
    assert sorted(again.nodes) == sorted(w.nodes)
    assert sorted(again.containers) == sorted(w.containers)
    assert again.locks_init == w.locks_init
    n, c = len(w.nodes), len(w.containers)
    w.sync_cells()
    assert (len(w.nodes), len(w.containers)) == (n, c)
    a, b = mk(env), simmod.Sim(SEED, again)
    cid = sorted(w.bld.values(), key=lambda x: x["nodes"])[0]["containers"][0]
    assert a._generate(cid) == b._generate(cid)


def test_locked_front_door_blocks_then_breaks(env):
    b = foreign(env, locked=True)
    s = mk(env)
    s.pos = b["entrance"]
    r = s.move(b["entry"])
    assert not r.ok and "verschlossen" in r.reason
    assert s.locks.get(b["lock"]) == "locked"
    assert s._at_lock(b["lock"])
    s.locks[b["lock"]] = "broken"
    assert s.move(b["entry"]).ok and s.pos == b["entry"]


def test_force_breaks_door_with_time_and_noise(env):
    b = foreign(env, locked=True)
    s = mk(env)
    s.pos = b["entrance"]
    t0 = s.t
    r = s.force(b["lock"], None)
    assert r.ok and s.locks.get(b["lock"]) == "broken" and s.t > t0
    s.audit()


def test_loot_in_foreign_house_books_and_balances(env):
    b = foreign(env, locked=False)
    w, s = env["world"], mk(env)
    s.pos = b["entrance"]
    assert s.move(b["entry"]).ok
    cid = b["containers"][0]
    for hop in w.route(s.pos, w.containers[cid].node)[2][1:]:
        assert s.move(hop).ok, hop
    assert s.open(cid).ok and cid in s.contents
    for st in list(s.contents[cid]):
        s.take(st["item"], st["qty"], cid)
    s.audit()
    assert s.ledger["source"]


def test_targets_near_player_only(env):
    b = foreign(env, locked=True)
    w, s = env["world"], mk(env)
    s.pos = b["entrance"]
    sess = FakeSess(s)
    sess.cell, sess.frame, sess.level = b["cell"], None, 0
    sess.tile = w.nodes[b["entrance"]].pos
    tg = IA.targets(sess)
    ids = {(t["ref"]["kind"], t["ref"]["id"]) for t in tg}
    door = next(d for d in b["doors"] if b["entrance"] in d)
    did = s.door_id(*door)
    assert ("door", did) in ids
    assert any(k == "container" and i in b["containers"] for k, i in ids)
    row = next(t for t in tg if t["ref"]["id"] == did)
    assert row["state"] == "verschlossen" and row["cell"] == b["cell"]
    assert row["frame"] == w.nodes[b["entry"]].frame
    far = [o for o in w.bld.values() if math.hypot(o["center"][0] - b["center"][0],
                                                   o["center"][1] - b["center"][1]) > 600]
    for o in far:
        assert not any(i in o["containers"] for _k, i in ids)
    assert len(tg) < 400                    # nur die Umgebung (inkl. Fenster, #95), nicht die ganze Welt
    opts = IA.candidates(sess, ("door", did))
    assert any("force" in c.id or "unlock" in c.id for c in opts)


def test_node_at_tile_finds_foreign_room(env):
    w = env["world"]
    b = foreign(env, locked=False)
    n = w.nodes[b["entry"]]
    rx, ry, rw, rh = n.rects[0]
    assert w.node_at_tile(rx + rw // 2, ry + rh // 2, frame=n.frame, level=n.level, cell=n.cell) \
        == b["entry"]


def test_lockmap_picks_up_new_locks(env):
    w, s = env["world"], mk(env)
    w.locks_init["zz:test"] = "locked"
    try:
        assert s.locks.get("zz:test") == "locked" and "zz:test" in s.locks
    finally:
        del w.locks_init["zz:test"]


def test_cell_buildings_fast(env):
    cw, w = env["cw"], env["world"]
    cell = max(cw.materialized(), key=lambda c: len(cw.export(c)["buildings"]))
    ex = cw.export(cell)
    tmp = hw.World(SEED)
    tmp.cells, tmp.home_cell, tmp.placed = cw, w.home_cell, w.placed
    t = time.time()
    BL.add_cell_buildings(tmp, cell, ex, w.cell_grids[cell])
    assert time.time() - t < 1.0
    assert len(tmp.bld) == len(ex["buildings"]) - sum(1 for k in w.placed if k[0] == cell)


def test_json_declares_utf8():
    app = FastAPI(default_response_class=SRV.Utf8JSON)

    @app.get("/x")
    def x():
        return {"state": "ungeöffnet"}
    r = TestClient(app).get("/x")
    assert "charset=utf-8" in r.headers["content-type"]
    assert r.content.decode("utf-8") == '{"state":"ungeöffnet"}'


def test_home_tiles_not_stolen_by_foreign_room_with_same_frame(env):
    """Regression: Raeume fremder Gebaeude anderer Zellen mit gleicher Frame-ID (z. B. 0) duerfen
    Kacheln des Starthauses/Vorplatzes nicht an sich ziehen (sonst kommt man nicht mehr ins Haus)."""
    w = hw.build(SEED, cells=env["cw"])
    hf, hc_ = w.home_frame, w.home_cell
    if hf is None:
        pytest.skip("Starthaus ohne Frame")
    other = next((c for c in env["cw"].materialized() if c != hc_ and not w.cell_rooms.get(c)),
                 None) or next(c for c in env["cw"].materialized() if c != hc_)
    x, y = w.nodes["outside"].pos
    fake = hw.Node("fake:r1", "Fremdraum", "room", pos=(x, y))
    fake.rects, fake.frame, fake.cell, fake.level = [(x - 3, y - 3, 6, 6)], hf, other, 0
    fake.zone, fake.bld = "bld~x", (other, 999)
    w.add_node(fake)
    w.cell_rooms.setdefault(other, []).append(fake.id)
    assert w.node_at_tile(x, y, frame=hf, cell=hc_) == "outside"
    assert w.node_at_tile(x, y, frame=hf, cell=other) == fake.id     # in der eigenen Zelle gilt er
    for nid in w.home_rooms:
        n = w.nodes[nid]
        if n.level == 0:
            rx, ry, rw, rh = n.rects[0]
            assert w.node_at_tile(rx, ry, frame=hf, cell=hc_) != fake.id
