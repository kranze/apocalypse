"""Tests fuer den Haus-Bot-Prototyp (#57): Determinismus, Grundbausteine, Lazy-Inhalte,
Erhaltungspruefung, alle Strategien laufen. Reine Python-Tests, kein DB-Zugriff."""
import pytest

from proto.housesim import STRATEGIES, run
from proto.housesim import items as IT
from proto.housesim.runner import dominance
from proto.housesim.sim import DAY, LedgerError, Sim, get_world

SEED = 3


@pytest.fixture
def sim():
    return Sim(SEED, get_world(SEED))


def flur(s):
    w = s.world
    return next(i for i in w.home_rooms if w.nodes[i].rtype == "flur")


def put(s, item, qty=1, q=1.0, where="inv"):
    """Testhilfe: legt einen Gegenstand samt Ledger-Quelle in den Zustand (kein Spielpfad)."""
    st = s._stack(item, qty, q)
    if where == "inv":
        s.inv.append(st)
    else:
        s.floors.setdefault(s.pos, []).append(st)
    s.ledger["source"][("lazy", item)] += qty
    s.audit()


def first_container(s, tag):
    return next(c.id for c in s.world.containers.values()
                if c.tag == tag and c.node in s.world.home_rooms)


# ---------------------------------------------------------------- Welt
def test_world_has_locked_area_and_is_connected(sim):
    w = sim.world
    assert sim.locks.get("cellar") == "locked"
    assert any(e["lock"] == "cellar" for e in w.edges.values())
    seen, todo = {"outside"}, ["outside"]
    while todo:
        n = todo.pop()
        for nb in w.adj[n]:
            lk = w.edges[(n, nb)]["lock"]
            if nb not in seen and not lk:
                seen.add(nb)
                todo.append(nb)
    assert set(w.home_rooms) <= seen
    for node in ("n1", "n2", "super", "pharm"):
        r = w.route("outside", node)          # #63: Aussengraph statt Hub-Kanten
        assert node in w.nodes and r and r[0] > 0 and r[1] > 0
    assert "pharm_door" in sim.locks and sim.locks["pharm_door"] == "locked"


def test_house_food_roughly_two_to_three_days():
    ks = []
    for seed in (1, 2, 3, 4):
        s = Sim(seed, get_world(seed))
        k = 0
        for c in s.world.containers.values():
            if c.node in s.world.home_rooms:
                k += sum(x["qty"] * IT.info(x["item"]).get("kcal", 0) for x in s._generate(c.id))
        ks.append(k)
    mean_days = sum(ks) / len(ks) / 2000.0
    assert 1.5 <= mean_days <= 4.5


def test_infrastructure_windows_per_seed():
    a, b = Sim(1, get_world(1)), Sim(2, get_world(2))
    assert 1.0 <= a.power_off_day <= 3.0 and 2.4 <= a.water_off_day <= 3.0
    assert (a.power_off_day, a.water_off_day) != (b.power_off_day, b.water_off_day)
    assert a.power(0) == 1.0 and a.power(a.power_off_day * DAY) == 0.0
    assert a.water_pressure(0) == 1.0 and a.water_pressure(3.1 * DAY) == 0.0


# ---------------------------------------------------------------- move
def test_move_success_costs_time(sim):
    t0 = sim.t
    r = sim.move(flur(sim))
    assert r.ok and r.minutes > 0 and sim.pos == flur(sim)
    assert sim.t == pytest.approx(t0 + r.minutes)


def test_move_rejects_unreachable_and_locked(sim):
    r = sim.move("super")
    assert not r.ok and "nicht direkt" in r.reason
    sim.move(flur(sim))
    r = sim.move("cellar")
    assert not r.ok and "verschlossen" in r.reason
    assert sim.pos == flur(sim)


def test_load_slows_walking(sim):
    base = sim.move(flur(sim)).minutes
    sim.move(sim.world.home_rooms[0])
    put(sim, "fuel_canister", 2)
    assert sim.move(flur(sim)).minutes > base


# ---------------------------------------------------------------- open / lazy
def test_open_success_rejection_and_time(sim):
    sim.move(flur(sim))
    cid = first_container(sim, "hallway_cabinet")
    r = sim.open(cid)
    assert r.ok and r.minutes == IT.OPEN_MIN["hallway_cabinet"]
    assert cid in sim.contents
    assert not sim.open(cid).ok          # bereits geoeffnet
    other = first_container(sim, "kitchen_cabinet")
    r2 = sim.open(other)
    assert not r2.ok and "nicht hier" in r2.reason


def test_lazy_contents_same_items_different_decay():
    found = False
    for seed in (1, 2, 3, 4, 5, 6):
        a, b = Sim(seed, get_world(seed)), Sim(seed, get_world(seed))
        fr = [c.id for c in a.world.containers.values()
              if c.fridge and c.node in a.world.home_rooms][0]
        for s in (a, b):
            s.pos = s.world.containers[fr].node
        b.t = 2 * DAY           # 2 Tage spaeter oeffnen (Zeit springt, Beduerfnisse frisch)
        a.open(fr)
        b.open(fr)
        ca = [(s["item"], s["qty"]) for s in a.contents[fr]]
        cb = [(s["item"], s["qty"]) for s in b.contents[fr]]
        assert ca == cb or all(x in ca for x in cb)   # gleiche Ware (Verdorbenes faellt weg)
        for sa in a.contents[fr]:
            sb = next((x for x in b.contents[fr] if x["item"] == sa["item"]), None)
            if sb is not None and IT.info(sa["item"]).get("hl"):
                assert sb["q"] < sa["q"]
                found = True
    assert found


def test_fridge_spoils_faster_after_power_failure():
    s = Sim(1, get_world(1))
    hl = IT.info("milk")["hl"]
    # vor dem Ausfall: gekuehlt langsamer als Raumware
    cold = s._stack("milk", 1, 1.0, 0.0, True)
    warm = s._stack("milk", 1, 1.0, 0.0, False)
    s.cold_end_min = 5 * DAY     # Teil 1: Strom noch lange an
    s.t = 1440
    s._decay_stack(cold)
    s._decay_stack(warm)
    assert cold["q"] > warm["q"]
    assert cold["q"] == pytest.approx(0.5 ** (1.0 / (hl * IT.COLD_FACTOR)), rel=1e-3)
    s.cold_end_min = 1440.0
    # nach dem Ausfall: Kuehlschrankware verdirbt wie Raumware (also schneller als zuvor)
    c2 = s._stack("milk", 1, 1.0, 1440.0, True)
    w2 = s._stack("milk", 1, 1.0, 1440.0, False)
    s.t = 2880.0
    s._decay_stack(c2)
    s._decay_stack(w2)
    assert c2["q"] == pytest.approx(w2["q"])
    assert c2["q"] == pytest.approx(0.5 ** (1.0 / hl), rel=1e-3) and c2["q"] < cold["q"]


def test_contents_deterministic_by_seed_and_container():
    a, b = Sim(SEED, get_world(SEED)), Sim(SEED, get_world(SEED))
    for cid in sorted(a.world.containers)[:10]:
        assert [(x["item"], x["qty"]) for x in a._generate(cid)] == \
               [(x["item"], x["qty"]) for x in b._generate(cid)]


# ---------------------------------------------------------------- take / drop
def test_take_success_rejections_and_weight(sim):
    sim.move(flur(sim))
    cid = first_container(sim, "hallway_cabinet")
    r = sim.take("shoes", 1)
    assert not r.ok and "nicht" in r.reason        # noch nicht geoeffnet
    sim.open(cid)
    have = {s["item"]: s["qty"] for s in sim.contents[cid]}
    item = next(iter(have))
    t0 = sim.t
    r = sim.take(item, 1)
    assert r.ok and r.minutes > 0 and sim.t > t0
    assert sim.count(item) == 1
    assert not sim.take(item, 99).ok               # nur n vorhanden
    assert not sim.take(item, 0).ok


def test_take_rejects_too_heavy(sim):
    put(sim, "fuel_canister", 3, where="floor")     # 15 kg
    put(sim, "fuel_canister", 1, where="floor")
    assert sim.take("fuel_canister", 3).ok          # 15 kg = Limit
    r = sim.take("fuel_canister", 1)
    assert not r.ok and "zu schwer" in r.reason
    assert sim.load() <= sim.capacity()


def test_backpack_raises_capacity(sim):
    put(sim, "backpack", 1, where="floor")
    base = sim.capacity()
    assert sim.take("backpack", 1).ok
    assert sim.capacity() == base + 10.0


def test_drop_success_and_rejection(sim):
    put(sim, "canned_food", 2)
    assert not sim.drop("canned_food", 3).ok
    r = sim.drop("canned_food", 2)
    assert r.ok and r.minutes > 0
    assert sim.count("canned_food") == 0
    assert sum(s["qty"] for s in sim.floors[sim.pos]) == 2
    assert sim.take("canned_food", 2).ok


# ---------------------------------------------------------------- force
def test_force_bare_and_tool(sim):
    sim.move(flur(sim))
    assert not sim.force("cellar", "crowbar").ok            # Werkzeug nicht dabei
    assert not sim.force("garage" if "garage" in sim.world.nodes else "super_door").ok  # nicht hier
    r = sim.force("cellar")
    assert r.ok and r.minutes == 15 and r.info["noise"] > 0
    assert sim.locks["cellar"] == "broken" and sim.noise > 0 and sim.noise_total > 0
    assert sim.move("cellar").ok
    assert not sim.force("cellar").ok                       # nicht mehr verschlossen


def test_force_with_tool_is_faster_and_quieter():
    a, b = Sim(SEED, get_world(SEED)), Sim(SEED, get_world(SEED))
    for s in (a, b):
        s.move(flur(s))
    put(b, "hammer", 1)
    ra, rb = a.force("cellar"), b.force("cellar", "hammer")
    assert rb.ok and rb.minutes < ra.minutes and rb.info["noise"] < ra.info["noise"]
    assert not rb.info["injured"]


def test_force_needs_tool_for_pharmacy_and_weak_tool_fails(sim):
    sim.pos = "pharm_front"                 # die Tuer liegt am Eingangsbereich (#63)
    r = sim.force("pharm_door")
    assert not r.ok and "ohne Werkzeug" in r.reason
    put(sim, "hammer", 1)
    r = sim.force("pharm_door", "hammer")
    assert not r.ok and "zu schwach" in r.reason
    put(sim, "crowbar", 1)
    assert sim.force("pharm_door", "crowbar").ok
    assert sim.move("pharm").ok


def test_open_lock_with_key(sim):
    sim.move(flur(sim))
    assert not sim.open("lock:cellar").ok
    put(sim, "cellar_key", 1)
    r = sim.open("lock:cellar")
    assert r.ok and sim.locks["cellar"] == "open"
    assert sim.move("cellar").ok


def test_noise_never_hurts_and_is_counted_as_signal():
    """#62: Friedliche Welt - Laerm lockt nichts an und schadet nie, er wird nur gezaehlt."""
    for seed in range(1, 6):
        s = Sim(seed, get_world(seed))
        s.noise = 300.0
        s.wait(600)
        assert s.hp == 1.0 and not hasattr(s, "_encounter")
        assert "encounters" not in s.stats


# ---------------------------------------------------------------- consume / wait / sleep
def test_consume_food_water_and_rejections(sim):
    sim.hunger = 0.4
    sim.thirst = 0.4
    put(sim, "canned_food", 2)
    put(sim, "bottled_water", 1)
    t0 = sim.t
    r = sim.consume("canned_food", 1)
    assert r.ok and r.minutes > 0 and sim.hunger > 0.4 and sim.t > t0
    r = sim.consume("bottled_water", 1)
    assert r.ok and sim.thirst > 0.4 and sim.count("empty_bottle") == 1
    assert not sim.consume("canned_food", 5).ok
    assert not sim.consume("book", 1).ok
    sim.hunger = 1.0
    r = sim.consume("canned_food", 1)
    assert not r.ok and "Bedarf" in r.reason


def test_cooking_needs_power_or_stove(sim):
    sim.hunger = 0.3
    put(sim, "pasta", 2)
    kitchen = next(i for i in sim.world.home_rooms if sim.world.nodes[i].rtype == "kueche")
    sim.pos = kitchen
    assert sim.consume("pasta", 1).ok               # Strom an, Kueche
    sim.t = (sim.power_off_day + 0.1) * DAY
    sim.hunger = 0.3
    r = sim.consume("pasta", 1)
    assert not r.ok and "Herd" in r.reason
    put(sim, "camping_stove", 1)
    put(sim, "gas_cartridge", 1)
    assert sim.consume("pasta", 1).ok
    assert sim.count("gas_cartridge") == 0


def test_spoiled_food_makes_sick(sim):
    sim.hunger = 0.3
    put(sim, "milk", 1, q=0.2)
    hp0 = sim.hp
    assert sim.consume("milk", 1).ok
    assert sim.hp < hp0


def test_tap_water_and_bottles(sim):
    kitchen = next(i for i in sim.world.home_rooms if sim.world.nodes[i].rtype == "kueche")
    sim.pos = kitchen
    sim.thirst = 0.3
    assert sim.consume("tap_water", 1).ok and sim.thirst > 0.3
    assert not sim.take("tap_water", 1).ok          # keine leere Flasche
    put(sim, "empty_bottle", 2)
    r = sim.take("tap_water", 2)
    assert r.ok and r.minutes > 0 and sim.count("tap_water_bottle") == 2
    assert sim.count("empty_bottle") == 0
    sim.t = (sim.water_off_day + 0.1) * DAY
    put(sim, "empty_bottle", 1)
    r = sim.take("tap_water", 1)
    assert not r.ok and "ausgefallen" in r.reason
    assert not sim.consume("tap_water", 1).ok


def test_wait_and_sleep(sim):
    assert sim.wait(30).ok and sim.t == pytest.approx(30)
    assert not sim.wait(0).ok
    assert not sim.wait(5000).ok
    sim.sleep_need = 1.0
    assert not sim.sleep().ok                       # nicht muede
    sim.sleep_need = 0.2
    t0 = sim.t
    r = sim.sleep()
    assert r.ok and sim.sleep_need >= 0.94 and sim.t - t0 == pytest.approx(r.minutes)


def test_death_by_thirst_ends_actions():
    s = Sim(3, get_world(3))
    for _ in range(40):
        if not s.alive:
            break
        s.wait(1440)
    assert not s.alive and s.cause in ("thirst", "hunger", "exhaustion")
    assert not s.wait(10).ok and not s.move(s.world.home_rooms[0]).ok


# ---------------------------------------------------------------- Erhaltung
def test_audit_passes_after_every_action_and_catches_leaks(sim):
    sim.move(flur(sim))
    for cid in sim.world.nodes[sim.pos].containers:
        assert sim.open(cid).ok
        sim.audit()
    sim.wait(5 * 1440)             # verdirbt Frischware -> Senke 'spoiled', Bilanz bleibt
    sim.audit()
    sim.inv.append(sim._stack("canned_food", 3))   # Gegenstand aus dem Nichts
    with pytest.raises(LedgerError):
        sim.audit()


def test_spoilage_is_booked_as_sink():
    s = Sim(1, get_world(1))
    s.pos = next(c.node for c in s.world.containers.values() if c.fridge
                 and c.node in s.world.home_rooms)
    for cid in s.world.nodes[s.pos].containers:
        s.open(cid)
    s.inv.append(s._stack("milk", 2, 1.0, 0.0, False))
    s.ledger["source"][("lazy", "milk")] += 2
    s.alive = True
    s.hunger = s.thirst = s.sleep_need = 1.0
    s.t = 9 * DAY               # direkt springen (kein Bedarfs-Verlauf)
    s.wait(1)
    s.alive = True
    s._sweep()
    assert s.ledger["sink"][("spoiled", "milk")] >= 2
    s.audit()


# ---------------------------------------------------------------- options
def test_options_list_primitives_with_predictions(sim):
    opts = sim.options()
    prims = {o["prim"] for o in opts}
    assert {"move", "open", "wait"} <= prims
    for o in opts:
        assert o["minutes"] > 0 and o["note"]
    mv = next(o for o in opts if o["prim"] == "move")
    t0 = sim.t
    r = sim.move(*mv["args"])
    assert r.minutes == pytest.approx(mv["minutes"], abs=0.01) and sim.t > t0
    sim.move(flur(sim))
    op = next(o for o in sim.options() if o["prim"] == "open")
    assert sim.open(*op["args"]).minutes == op["minutes"]
    assert any(o["prim"] == "force" for o in sim.options())      # Keller aufbrechen moeglich


# ---------------------------------------------------------------- Strategien / Determinismus
def test_at_least_five_strategies():
    assert len(STRATEGIES) >= 5
    for name in ("open_all_then_wait", "kitchen_and_cellar_then_shop",
                 "force_garage_for_tools", "cautious_no_force", "early_supermarket_run"):
        assert name in STRATEGIES


@pytest.mark.parametrize("strategy", sorted(STRATEGIES))
def test_every_strategy_runs_and_conserves(strategy):
    for seed in (1, 2):
        r = run(strategy, seed)
        assert 0 < r["days"] <= 7.0
        assert r["alive"] or r["cause"] in ("thirst", "hunger", "injury", "sickness",
                                            "exhaustion")


def test_determinism_same_seed_same_result():
    for strategy in ("planner_balanced", "force_garage_for_tools"):
        a, b = run(strategy, 2), run(strategy, 2)
        assert a == b


def test_different_strategies_give_different_outcomes():
    res = {s: run(s, 1)["score"] for s in STRATEGIES}
    assert len(set(res.values())) > 1


def test_dominance_function():
    def mk(scores):
        return [{"seed": i, "score": sc} for i, sc in enumerate(scores)]
    res = {"a": mk([(7, 1, 1), (7, 1, 1)]), "b": mk([(5, 0, 1), (7, 1, 1)])}
    wins, doms, sole = dominance(res)
    assert doms == ["a"] and wins["a"] == 2 and sole == 1
    res = {"a": mk([(7, 1, 1), (4, 0, 1)]), "b": mk([(5, 0, 1), (7, 1, 1)])}
    _w, doms, sole = dominance(res)
    assert doms == [] and sole == 2
