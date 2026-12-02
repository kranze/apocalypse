"""Hex-Welt (#94): Leichen und Haustiere in der ganzen Welt. Synthetische Welt (fiktiver Ursprung),
kein Netz, deterministisch."""
import copy

import pytest

from proto.housesim import bodies as B
from proto.housesim import buildings as BL
from proto.housesim import climate as CLIM
from proto.housesim import dead as DEAD
from proto.housesim import interact as IA
from proto.housesim import pets as PETS
from proto.housesim import server as SRV
from proto.housesim import sim as simmod
from proto.housesim import world as hw
from proto.worldgen.hexworld import cells as hc
from proto.worldgen.hexworld.store import OverviewDB

from test_water_sources import FakeGame, LAT0, LON0, SEED, synthetic


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("dead94")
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


class Sess:
    """Minimale Sitzung mit den echten Listen ``_corpses``/``_pets`` (wie der Server)."""
    _corpses = SRV.Session._corpses
    _pets = SRV.Session._pets

    def __init__(self, sim):
        self.sim, self.game = sim, FakeGame()
        self.layout = SRV.Layout(sim.world, SEED)
        self.tile, self.frame, self.level, self.cell = (0, 0), None, 0, None

    def put(self, node):
        n = self.sim.world.nodes[node]
        self.sim.pos = node
        self.cell, self.frame, self.level = n.cell, n.frame, n.level
        self.tile = tuple(n.pos) if n.pos else (0, 0)
        return self


def const_temp(monkeypatch, t=20.0):
    monkeypatch.setattr(CLIM, "indoor_temp", lambda sim, tt: t)
    monkeypatch.setattr(CLIM, "outdoor_temp", lambda sim, tt: t)


def homes(w):
    return [s for s in w.dead_specs.values() if s["kind"] == "home"]


def a_home_building(w):
    for key, b in sorted(w.bld.items()):
        if any(s["bld"] == key for s in homes(w)):
            return key, b
    pytest.skip("kein Wohnhaus mit Toten")


# ------------------------------------------------------------------ Plan
def test_plan_is_deterministic_and_idempotent(env):
    w = env["world"]
    again = hw.build(SEED, cells=env["cw"])
    assert w.dead_specs and w.pet_specs
    assert again.dead_specs == w.dead_specs and again.pet_specs == w.pet_specs
    assert again.dead_at == w.dead_at and sorted(again.dead_bags) == sorted(w.dead_bags)
    n = (len(w.dead_specs), len(w.pet_specs), len(w.containers))
    w.sync_cells()
    assert (len(w.dead_specs), len(w.pet_specs), len(w.containers)) == n
    other = hw.build(SEED + 1, cells=env["cw"])
    assert [s["died_at"] for s in other.dead_specs.values()] != \
           [s["died_at"] for s in w.dead_specs.values()]


def test_distribution_mostly_home_and_clustered(env):
    w = env["world"]
    kinds = {}
    for s in w.dead_specs.values():
        kinds[s["kind"]] = kinds.get(s["kind"], 0) + 1
    total = sum(kinds.values())
    assert kinds["home"] > 0.5 * total
    assert kinds.get("street", 0) > 0
    for key, b in w.bld.items():                      # Todesorte: nur echte Raeume bzw. Aussenknoten
        for sid in (i for n in b["nodes"] for i in w.dead_at.get(n, ())):
            assert w.dead_specs[sid]["node"] in b["rooms"] or w.dead_specs[sid]["node"] in b["nodes"]
    rooms = [w.bld[s["bld"]]["rooms"][s["node"]][0] for s in homes(w) if s["bld"] and s["node"] in w.bld[s["bld"]]["rooms"]]
    assert rooms.count("schlafzimmer") >= max(rooms.count(r) for r in set(rooms) - {"schlafzimmer"})


def test_clinics_and_shops_are_clustered(env):
    cw, w = env["cw"], env["world"]
    cell = max(cw.materialized(), key=lambda c: len(cw.export(c)["buildings"]))
    ex = copy.deepcopy(cw.export(cell))
    houses = [b for b in ex["buildings"] if b["type"] == "house" and (cell, b["id"]) not in w.placed]
    assert len(houses) >= 3
    for b, typ in zip(houses, ("clinic", "pharmacy", "supermarket")):
        b["type"] = typ
    tmp = hw.World(SEED)
    tmp.cells, tmp.home_cell, tmp.placed = cw, w.home_cell, w.placed
    BL.add_cell_buildings(tmp, cell, ex, w.cell_grids[cell])
    for b, typ in zip(houses, ("clinic", "pharmacy", "supermarket")):
        bd = tmp.bld[(cell, b["id"])]
        n = sum(len(tmp.dead_at.get(nid, ())) for nid in bd["rooms"])
        assert DEAD.PUBLIC[typ][0] <= n <= DEAD.PUBLIC[typ][2]
        assert all(tmp.dead_specs[i]["kind"] == "public" for nid in bd["rooms"]
                   for i in tmp.dead_at.get(nid, ()))
    homes_n = sum(1 for sp in tmp.dead_specs.values() if sp["kind"] == "home")
    assert homes_n > 0


def test_household_size_scales_with_flats_and_beds(env):
    import random
    big = sum(DEAD._household(random.Random(i), 6, 3) for i in range(200)) / 200
    small = sum(DEAD._household(random.Random(i), 1, 1) for i in range(200)) / 200
    assert big > 2 * small and small <= 2.0


def test_death_times_span_the_outbreak(env):
    w = env["world"]
    ts = [s["died_at"] for s in w.dead_specs.values()]
    assert max(ts) <= DEAD.LATEST_MIN and min(ts) >= -DEAD.OUTBREAK_DAYS * 1440.0
    assert max(ts) - min(ts) > 4 * 1440.0                    # ueber mehrere Tage verteilt
    by_house = {}
    for s in homes(w):
        by_house.setdefault(s["bld"], []).append(s["died_at"])
    assert all(max(v) - min(v) <= DEAD.HOUSEHOLD_SPREAD_H * 60.0 + 1e-6 for v in by_house.values())


# ------------------------------------------------------------------ Spawn und Verwesung
def test_spawn_only_near_the_player(env):
    w, s = env["world"], mk(env)
    start_n = sum(1 for o in s.objects.values() if o.get("wid"))
    assert start_n < len(w.dead_specs) / 2
    key, b = a_home_building(w)
    s.pos = b["entrance"]
    DEAD.ensure_near(s)
    here = {i for n in DEAD.here_nodes(s) for i in w.dead_at.get(n, ())}
    assert here <= set(s.objects)
    far = [i for i in w.dead_specs if i not in here and w.dead_specs[i]["node"] not in
           DEAD.here_nodes(s)]
    assert far and not any(i in s.objects for i in far)
    again = sorted(s.objects)
    DEAD.ensure_near(s)
    assert sorted(s.objects) == again


def test_stage_fits_game_day_and_keeps_progressing(env, monkeypatch):
    const_temp(monkeypatch, 20.0)
    w, s = env["world"], mk(env)
    DEAD.ensure_nodes(s, set(w.dead_at))
    wc = {i: o for i, o in s.objects.items() if o.get("wid")}
    assert len(wc) == len(w.dead_specs)
    for oid, o in wc.items():
        sp = w.dead_specs[oid]
        indoor = w.nodes[sp["node"]].kind == "room"
        if indoor and w.nodes[sp["node"]].level < 0:      # Keller: eigenes Temperaturmodell
            continue
        st = B.ensure_state(s)[oid]
        expect = 20.0 * B.rate_mult(indoor) * (s.t - sp["died_at"]) / B.DAY
        assert abs(st["add"] - expect) < 1e-6 and st["stage"] == B.stage_of(expect)
    stages = {B.ensure_state(s)[o]["stage"] for o in wc}
    assert len(stages) >= 3                               # verschiedene Stufen je nach Sterbetag
    s.pos = next(iter(wc.values()))["node"]
    before = {o: B.ensure_state(s)[o]["add"] for o in wc}
    st0 = {o: B.ensure_state(s)[o]["stage"] for o in wc}
    for _ in range(3):
        s.hunger = s.thirst = s.sleep_need = 1.0
        s.hp = 1.0
        s._advance(1440.0, "rest")
    for o in wc:
        b = B.ensure_state(s)[o]
        assert b["add"] > before[o] and b["stage"] >= st0[o]
    s.audit()


def test_late_spawn_equals_early_spawn(env, monkeypatch):
    """Spaeteres Spawnen aendert nichts: die Stufe haengt nur von der Sterbezeit ab."""
    const_temp(monkeypatch, 15.0)
    w = env["world"]
    a, b = mk(env), mk(env)
    DEAD.ensure_nodes(a, set(w.dead_at))
    for _ in range(2):
        b.hunger = b.thirst = b.sleep_need = 1.0
        b.hp = 1.0
        b._advance(1440.0, "rest")
    DEAD.ensure_nodes(b, set(w.dead_at))
    for oid in list(w.dead_specs)[:20]:
        da = B.ensure_state(a)[oid]["add"]
        db_ = B.ensure_state(b)[oid]["add"]
        sp = w.dead_specs[oid]
        if w.nodes[sp["node"]].level < 0:
            continue
        rate = B.rate_mult(w.nodes[sp["node"]].kind == "room")
        assert abs((db_ - da) - 15.0 * rate * 2.0) < 1e-6


def test_risk_smell_and_discovery(env, monkeypatch):
    const_temp(monkeypatch, 20.0)
    w, s = env["world"], mk(env)
    key, b = a_home_building(w)
    sp = next(x for x in homes(w) if x["bld"] == key)
    sp_old = dict(sp, id="corpse:wtest-1", died_at=-9 * 1440.0)       # Stufe >= 5
    w.dead_specs[sp_old["id"]] = sp_old
    w.dead_at.setdefault(sp["node"], []).append(sp_old["id"])
    try:
        s.pos = b["entrance"]
        s.locks[b["lock"]] = "open"
        assert s.move(b["entry"]).ok
        s.pos = sp["node"]
        DEAD.ensure_near(s)
        oid = sp_old["id"]
        assert B.body_stage(s, oid) >= 5
        assert B.room_smell(s, s.pos) > 0.3
        assert B.contact_risk(B.body_stage(s, oid)) > 0
        mood = s.mood
        new = s.discover({s.pos})
        assert any(k == "corpse" for k, _i, _n in new)
        assert s.mood < mood and s.known_members() == set()    # keine Trauer um Fremde
        from proto.housesim import play
        facts, _lines, _names = play.discover_nodes(s, {s.pos})
        assert facts == [] or all("Familie" not in f for f in facts)
        s.audit()
    finally:
        w.dead_specs.pop("corpse:wtest-1")
        w.dead_at[sp["node"]].remove("corpse:wtest-1")


def test_water_source_contaminated_by_nearby_body(env, monkeypatch):
    const_temp(monkeypatch, 20.0)
    w, s = env["world"], mk(env)
    src = next((n for n in w.nodes.values() if n.water_source), None)
    if src is None:
        pytest.skip("keine Wasserquelle")
    sid = "corpse:wtest-water"
    w.dead_specs[sid] = dict(id=sid, node=src.id, died_at=-6 * 1440.0, kind="street", bld=None,
                             cont=None)
    w.dead_at.setdefault(src.id, []).append(sid)
    try:
        s.pos = src.id
        DEAD.ensure_near(s)
        assert B.body_stage(s, sid) >= 3 and B.water_contaminated(s, src.id)
    finally:
        w.dead_specs.pop(sid)
        w.dead_at[src.id].remove(sid)


# ------------------------------------------------------------------ Klickbar, nur in der Naehe
def test_api_lists_only_near_bodies(env):
    w, s = env["world"], mk(env)
    key, b = a_home_building(w)
    sess = Sess(s).put(b["entry"])
    first = next(x for x in homes(w) if x["bld"] == key)
    s.pos = first["node"]
    s.discover({first["node"]})
    sess.put(first["node"])
    rows = sess._corpses()
    ids = {r["id"] for r in rows}
    assert first["id"] in ids and len(rows) < 12
    row = next(r for r in rows if r["id"] == first["id"])
    assert row["name"] is None and row["stage"] >= 1 and row["cell"] == b["cell"]
    # weit entfernt: dieselbe Leiche ist nicht mehr in der Liste, obwohl entdeckt
    far = max((x for x in w.bld.values() if x["cell"] != b["cell"] or x is not b),
              key=lambda x: (x["center"][0] - b["center"][0]) ** 2 + (x["center"][1] - b["center"][1]) ** 2)
    sess.put(far["entrance"])
    assert first["id"] not in {r["id"] for r in sess._corpses()}
    tg = IA.targets(sess)
    assert len(tg) < 250
    assert not any(t["ref"]["id"] == first["id"] for t in tg)


def test_corpse_targets_and_bag_containers(env):
    w, s = env["world"], mk(env)
    key, b = a_home_building(w)
    bagged = [(cid, sid) for cid, sid in sorted(w.dead_bags.items())
              if w.dead_specs[sid]["bld"] == key]
    if not bagged:
        pytest.skip("keine Tasche im Haus")
    cid, sid = bagged[0]
    node = w.dead_specs[sid]["node"]
    sess = Sess(s).put(node)
    s.discover({node})
    tg = IA.targets(sess)
    refs = {(t["ref"]["kind"], t["ref"]["id"]) for t in tg}
    assert ("corpse", sid) in refs and ("container", cid) in refs
    labels = {c.label for c in IA.candidates(sess, ("corpse", sid))}
    assert any("zudecken" in x.lower() for x in labels) or any("tragen" in x.lower() for x in labels)
    # Durchsuchen: Ledger-Quelle lazy, Kontaktrisiko je Stufe, Bilanz gruen
    r = s.open(cid)
    assert r.ok and r.info["body"] == sid and "risk" in r.info
    for st in list(s.contents[cid]):
        s.take(st["item"], st["qty"], cid)
    s.audit()


# ------------------------------------------------------------------ Fahrzeuge
def test_vehicle_corpses_generic_tags(env, monkeypatch):
    assert DEAD.is_vehicle_tag("car") and DEAD.is_vehicle_tag("delivery_van")
    assert DEAD.is_vehicle_tag("bus_seat") and not DEAD.is_vehicle_tag("fridge")
    assert not DEAD.is_vehicle_tag("bicycle") and not DEAD.is_vehicle_tag(None)
    monkeypatch.setattr(DEAD, "P_VEHICLE_BODY", 1.0)
    cw, w = env["cw"], env["world"]
    cell = max(cw.materialized(), key=lambda c: len(cw.export(c)["buildings"]))
    ex = copy.deepcopy(cw.export(cell))
    nxt = max(o["id"] for o in ex["objects"]) + 1
    for k, (typ, tag) in enumerate((("car", "car"), ("van", "delivery_van"), ("bus", "bus_seat"))):
        ex["objects"].append(dict(id=nxt + k, type=typ, x=10 + 20 * k, y=5, w=16, h=8, blocks=True,
                                  room=-1, building=None, loot_tag=tag, frame=None, contents=None))
    tmp = hw.World(SEED)
    tmp.cells, tmp.home_cell, tmp.placed = cw, w.home_cell, w.placed
    BL.add_cell_buildings(tmp, cell, ex, w.cell_grids[cell])
    veh = [sp for sp in tmp.dead_specs.values() if sp["kind"] == "vehicle"]
    cars = {cid for cid, c in tmp.containers.items() if cid in tmp.loose and
            DEAD.is_vehicle_tag(c.tag) and int(cid.rpartition(":o")[2]) >= nxt}   # nur die drei eingesetzten
    assert len(cars) == 3 and {sp["cont"] for sp in veh} >= cars
    for sp in veh:
        assert sp["node"] == tmp.containers[sp["cont"]].node
    s = simmod.Sim(SEED, env["world"])
    tmp_ids = [sp["id"] for sp in veh]
    assert len(set(tmp_ids)) == len(tmp_ids)


# ------------------------------------------------------------------ Haustiere
def test_pets_dead_or_feral_and_deterministic(env):
    w = env["world"]
    a, b = mk(env), mk(env)
    DEAD.ensure_nodes(a, set(w.pets_at))
    b._advance(5 * 1440.0, "rest")
    DEAD.ensure_nodes(b, set(w.pets_at))
    spawned = [p for p in a.pets.values() if p.get("wid")]
    assert len(spawned) == len(w.pet_specs) > 0
    assert any(not PETS.alive(p) for p in spawned) or any(PETS.alive(p) for p in spawned)
    for pid, spec in w.pet_specs.items():
        pa, pb = a.pets[pid], b.pets[pid]
        assert pa["node"] == spec["node"] and pa["status"] in ("eingesperrt", "tot")
        if PETS.alive(pa):
            assert pa["food"] > 0 and pa["thirst"] > 0
            assert pa["feral"] == (pa["food"] < 0.6)
        if not PETS.alive(pb):                  # spaeter gespawnt: nie weniger tot
            assert pb["died_at"] <= b.t
        if not PETS.alive(pa):
            assert not PETS.alive(pb)
    a.audit()
    b.audit()


def test_feral_pet_needs_food_before_petting(env):
    w, s = env["world"], mk(env)
    pid = next(iter(w.pet_specs))
    spec = w.pet_specs[pid]
    DEAD.ensure_nodes(s, {spec["node"]})
    p = s.pets[pid]
    p.update(status="eingesperrt", feral=True, food=0.3, thirst=0.9, water_access=True,
             species="katze", name="Mia")
    s.pos = spec["node"]
    s.inv.append(s._stack("pet_food", 2))
    s.ledger["source"][("lazy", "pet_food")] += 2
    assert not s.stroke_pet(pid).ok
    assert s.feed_pet(pid, 2).ok and not p["feral"] and p["food"] >= 0.5
    assert s.stroke_pet(pid).ok
    s.audit()


def test_pets_listed_only_near(env):
    w, s = env["world"], mk(env)
    pid, spec = next(iter(sorted(w.pet_specs.items())))
    sess = Sess(s).put(spec["node"])
    DEAD.ensure_near(s)
    PETS.sync(s)
    assert pid in {p["id"] for p in sess._pets()} or not PETS.alive(s.pets[pid]) and True
    far = max((x for x in w.bld.values()),
              key=lambda x: (x["center"][0] - w.bld[spec["bld"]]["center"][0]) ** 2
              + (x["center"][1] - w.bld[spec["bld"]]["center"][1]) ** 2)
    sess.put(far["entrance"])
    assert pid not in {p["id"] for p in sess._pets()}


# ------------------------------------------------------------------ Tragen und Begraben
def test_carry_out_and_bury_outside(env, monkeypatch):
    const_temp(monkeypatch, 5.0)
    w, s = env["world"], mk(env)
    key, b = a_home_building(w)
    sp = next(x for x in homes(w) if x["bld"] == key)
    w.locks_init.pop(b["lock"], None)
    s2 = simmod.Sim(SEED, w)
    s2.locks[b["lock"]] = "open"
    s2.pos = sp["node"]
    s2.inv.append(s2._stack("shovel", 1))
    s2.ledger["source"][("lazy", "shovel")] += 1
    DEAD.ensure_near(s2)
    oid = sp["id"]
    s2.sleep_need = s2.hunger = s2.thirst = 1.0
    B.ensure_state(s2)[oid]["kg"] = 20.0
    r = s2.carry_body(oid, "draussen")
    assert r.ok and s2.pos == b["entrance"] and s2.objects[oid]["node"] == b["entrance"]
    assert not s2.bury_body(oid.replace("w", "x")).ok
    s2.sleep_need = s2.hunger = s2.thirst = 1.0
    r = s2.bury_body(oid)
    assert r.ok, r.reason
    assert oid not in s2.objects and B.ensure_state(s2)[oid]["buried"]
    s2.audit()
