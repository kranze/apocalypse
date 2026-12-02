"""Spielstand (#91): speichern, in neuer Server-Instanz laden, identisch weiterspielen.
Synthetische Welt (fiktiver Ursprung), Stub-Backend, kein Netz, deterministisch."""
import json
import os
import pickle
import time

import pytest
from fastapi.testclient import TestClient

from proto.housesim import dead as DEAD
from proto.housesim import profile as PROF
from proto.housesim import savegame as SG
from proto.housesim import server as SRV
from proto.housesim import sim as simmod
from proto.housesim import world as hw
from proto.worldgen.hexworld import cells as hc
from proto.worldgen.hexworld.store import OverviewDB

from test_water_sources import LAT0, LON0, SEED, synthetic

FAMILY = {"familienstand": "verheiratet", "kinder": 0, "haustiere": "hund"}
TEXTS = ["Ich schaue in den Kühlschrank", "Ich trinke Wasser", "Ich gehe ins Bad"]


def sess_of(client):
    return client.app.state.holder["session"]


# ------------------------------------------------------------------ Einzel-Ausschnitt (Datei)
def test_roundtrip_file_store_and_identical_continuation(tmp_path):
    store = SG.FileStore(tmp_path / "saves")
    c1 = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "log", store))
    assert c1.get("/api/state").status_code == 404           # kein Stand: neues Spiel
    assert c1.post("/api/new", json={"answers": FAMILY}).status_code == 200
    for t in TEXTS[:2]:
        assert c1.post("/api/act", json={"text": t}).status_code == 200
    s1 = sess_of(c1)
    h1 = SG.state_hash(s1)
    assert store.slots() == ["auto"]

    c2 = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "log2", store))
    s2 = sess_of(c2)
    assert s2 is not None and s2 is not s1
    assert SG.state_hash(s2) == h1                           # identischer Zustand
    assert c2.get("/api/state").json() == c1.get("/api/state").json()
    s2.sim.audit()                                           # Bilanz/Ledger nach dem Laden gruen
    assert s2.sim.ledger == s1.sim.ledger

    # identische Eingaben -> identischer Verlauf (inkl. Zufallsgeneratoren)
    r1 = c1.post("/api/act", json={"text": TEXTS[2]}).json()
    r2 = c2.post("/api/act", json={"text": TEXTS[2]}).json()
    assert r1 == r2
    assert SG.state_hash(s1) == SG.state_hash(s2)
    # und Speichern ist idempotent: dritte Instanz startet vom neuen Stand
    c3 = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "log3", store))
    assert SG.state_hash(sess_of(c3)) == SG.state_hash(s1)


def test_new_game_replaces_save(tmp_path):
    store = SG.FileStore(tmp_path)
    c = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "log", store))
    c.post("/api/new", json={"answers": FAMILY})
    c.post("/api/act", json={"text": TEXTS[0]})
    t_old = sess_of(c).sim.t
    c.post("/api/new", json={"answers": FAMILY})
    c2 = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "log2", store))
    assert sess_of(c2).sim.t < t_old or t_old == 0
    assert sess_of(c2).sim.t == sess_of(c).sim.t


def test_save_is_fast(tmp_path):
    store = SG.FileStore(tmp_path)
    c = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "log", store))
    c.post("/api/new", json={"answers": FAMILY})
    for t in TEXTS:
        c.post("/api/act", json={"text": t})
    s = sess_of(c)
    t0 = time.perf_counter()
    for _ in range(5):
        SG.save(s, store)
    assert (time.perf_counter() - t0) / 5 < 0.1


def test_crash_during_file_save_keeps_last_state(tmp_path, monkeypatch):
    store = SG.FileStore(tmp_path)
    c = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "log", store))
    c.post("/api/new", json={"answers": FAMILY})
    c.post("/api/act", json={"text": TEXTS[0]})
    good = SG.state_hash(sess_of(c))

    def boom(*_a, **_k):
        raise OSError("Absturz beim Speichern")
    monkeypatch.setattr(os, "replace", boom)
    r = c.post("/api/act", json={"text": TEXTS[1]})
    assert r.status_code == 200                              # Zug wird nicht abgebrochen
    assert c.app.state.holder["save_error"]
    monkeypatch.undo()
    assert not list(tmp_path.glob("*.tmp"))                  # keine Reste
    c2 = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "log2", store))
    assert SG.state_hash(sess_of(c2)) == good                # letzter vollstaendiger Stand


def test_old_version_and_corrupt_are_rejected_cleanly(tmp_path):
    store = SG.FileStore(tmp_path)
    c = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "log", store))
    c.post("/api/new", json={"answers": FAMILY})
    p = tmp_path / "haus_auto.sav"
    raw = p.read_bytes()
    head_raw, _, blob = raw.partition(b"\n")
    head = json.loads(head_raw)
    for bad in (dict(head, version=0), dict(head, version=99), dict(head, magic="x"),
                dict(head, seed=SEED + 1)):
        p.write_bytes(json.dumps(bad).encode() + b"\n" + blob)
        c2 = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "l2", store))
        assert sess_of(c2) is None and c2.get("/api/state").status_code == 404
    for bad_blob in (b"", b"muell", blob[:40]):
        p.write_bytes(head_raw + b"\n" + bad_blob)
        c2 = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "l2", store))
        assert sess_of(c2) is None
    p.write_bytes(b"gar kein kopf")
    assert sess_of(TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "l2", store))) is None
    # danach laesst sich normal ein neues Spiel starten und speichern
    assert c2.post("/api/new", json={"answers": FAMILY}).status_code == 200
    assert sess_of(TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "l3", store)))


def test_unpickler_refuses_foreign_classes(tmp_path):
    class Evil:
        def __reduce__(self):
            return (os.system, ("echo pwned",))
    blob = SG.zlib.compress(pickle.dumps({"format": SG.FORMAT_VERSION, "state": Evil()}))
    head = {"magic": SG.MAGIC, "version": SG.FORMAT_VERSION, "seed": SEED}
    with pytest.raises(SG.SaveError):
        SG.loads(head, blob, None, SEED)


def test_state_hash_detects_changes(tmp_path):
    c = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "log"))
    c.post("/api/new", json={"answers": FAMILY})
    s = sess_of(c)
    h = SG.state_hash(s)
    assert SG.state_hash(s) == h
    s.sim.rng_act.random()
    assert SG.state_hash(s) != h


# ------------------------------------------------------------------ Hex-Welt (SQLite)
def _open_cells(d):
    els = synthetic()
    db = OverviewDB.build(d / "ov.sqlite", els, LAT0, LON0, 2000) if not (d / "ov.sqlite").exists() \
        else OverviewDB(d / "ov.sqlite")
    cw = hc.CellWorld(hc.ListSource(els), db, hc.CellStore(d / "w.sqlite"), SEED, LAT0, LON0)
    cw.start_cell()
    simmod.set_cell_world(cw)
    return cw


@pytest.fixture
def cells_dir(tmp_path):
    cw = _open_cells(tmp_path)
    cw.ensure_ring(cw.start_cell(), 1)
    cw.store.close()
    yield tmp_path
    simmod.set_cell_world(None)


def test_cells_roundtrip_with_corpses_pets_and_decay(cells_dir):
    cw = _open_cells(cells_dir)
    store = SG.store_for(hw.build(SEED, cells=cw))
    assert isinstance(store, SG.SqliteStore)
    s1 = SRV.Session(SEED, PROF.random_profile(SEED), "stub", "template", cells_dir / "log")
    w = s1.sim.world
    # in ein Gebiet mit Toten/Tieren setzen (Sim-Kern-Spawn), dort ein paar Zuege machen
    nodes = [n for n in w.dead_at if w.nodes[n].kind in ("room", "outdoor", "outside")]
    assert nodes, "synthetische Welt ohne Tote"
    s1.sim.pos = nodes[0]
    DEAD.ensure_near(s1.sim)
    s1.sim.discovered["corpses"].extend(list(s1.sim.objects)[:1])
    assert any(o["klasse"] == "corpse" for o in s1.sim.objects.values())
    s1.act("Ich trinke Wasser")
    SG.save(s1, store)
    h1 = SG.state_hash(s1)
    dead_done, discovered = set(s1.sim.dead_done), dict(s1.sim.discovered)
    s1.act("Ich trinke Wasser")                    # Verlauf der Originalsitzung (Referenz)
    s1.sim._advance(600.0, "wait")
    DEAD.ensure_near(s1.sim)
    h_cont = SG.state_hash(s1)
    cw.store.close()
    simmod.set_cell_world(None)

    # "neuer Prozess": neue Zellwelt auf derselben Datei
    cw2 = _open_cells(cells_dir)
    store2 = SG.store_for(hw.build(SEED, cells=cw2))
    app = SRV.create_app(SEED, "stub", "template", cells_dir / "log2", store2)
    s2 = app.state.holder["session"]
    assert s2 is not None
    assert SG.state_hash(s2) == h1
    assert s2.sim.dead_done == dead_done and s2.sim.discovered == discovered
    s2.sim.audit()
    assert TestClient(app).get("/api/state").status_code == 200
    # gleiche Eingaben -> gleicher Verlauf, auch Verwesung der Leichen
    s2.act("Ich trinke Wasser")
    s2.sim._advance(600.0, "wait")
    DEAD.ensure_near(s2.sim)
    assert SG.state_hash(s2) == h_cont
    cw2.store.close()


def test_cells_crash_during_save_keeps_last_state(cells_dir, monkeypatch):
    cw = _open_cells(cells_dir)
    store = SG.store_for(hw.build(SEED, cells=cw))
    s = SRV.Session(SEED, PROF.random_profile(SEED), "stub", "template", cells_dir / "log")
    SG.save(s, store)
    good_head, good_blob = store.load()
    s.act("Ich trinke Wasser")

    class Con:
        """Verbindung, die mitten in der Transaktion ausfaellt."""
        def __init__(self, real):
            self.real = real

        def execute(self, sql, *a):
            r = self.real.execute(sql, *a)
            if sql.startswith("INSERT"):
                raise sqlite_error()
            return r

        def __getattr__(self, k):
            return getattr(self.real, k)

    import sqlite3

    def sqlite_error():
        return sqlite3.OperationalError("disk I/O error")
    real = store.con
    store.con = Con(real)
    with pytest.raises(sqlite3.OperationalError):
        SG.save(s, store)
    store.con = real
    head, blob = store.load()
    assert (head, blob) == (good_head, good_blob)
    cw.store.close()


def test_load_prunes_orphaned_contents_and_floors(tmp_path):
    """#106: Inhalte verschwundener Behaelter/Knoten: kein KeyError, Senke gebucht, Bilanz gruen."""
    store = SG.FileStore(tmp_path / "saves")
    c1 = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "log", store))
    c1.post("/api/new", json={"answers": FAMILY})
    sim = sess_of(c1).sim
    sim.contents["gone_container"] = [sim._stack("canned_food", 3)]
    sim.floors["gone_node"] = [sim._stack("canned_food", 2)]
    sim.ledger["source"][("test", "canned_food")] += 5
    dict.__setitem__(sim.locks, "gonecell:bld0", "locked")      # Schloss eines verschwundenen Gebaeudes
    SG.save(sess_of(c1), store)

    c2 = TestClient(SRV.create_app(SEED, "stub", "template", tmp_path / "log2", store))
    sim2 = sess_of(c2).sim
    assert "gone_container" not in sim2.contents and "gone_node" not in sim2.floors
    assert sim2.ledger["sink"][("world_regen", "canned_food")] == 5
    assert "gonecell:bld0" not in dict.keys(sim2.locks)
    sim2.audit()
    assert c2.post("/api/act", json={"text": "Ich trinke Wasser"}).status_code == 200
    sim2.audit()
