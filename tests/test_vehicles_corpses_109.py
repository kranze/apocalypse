"""Fahrzeuge & Leichen (#109): Aufbrechen, verschlossen = nicht durchsuchbar, Fahr-Panel-Zustand,
Pkw-Beute, Taschen durchsuchen, Schluessel beim Fahrer, Texte, Leichen-Kachel neben dem Fahrzeug.
Synthetische Welt (fiktiver Ursprung), kein Netz, deterministisch."""
import pytest

from proto.housesim import actions as ACT
from proto.housesim import bodies as B
from proto.housesim import dead as DEAD
from proto.housesim import drive as DR
from proto.housesim import interact as IA
from proto.housesim import items as IT
from proto.housesim import names as NM
from proto.housesim.world import Container

from test_drive import env, pick, template  # noqa: F401  (Fixtures der Fahr-Tests)


class Sess:
    def __init__(self, sim):
        self.sim = sim
        self.game = type("G", (), {"registry": ACT.ActionRegistry()})()
        self.layout = type("L", (), {"object_tile": staticmethod(lambda rid, node: (1, 1))})()

    def _corpses(self):
        return []

    def _pets(self):
        return []


def at_vehicle(env, locked=True):
    sim = env.sim
    vid = pick(env, locked=locked, min_level=0.0)
    sim.pos = sim.world.containers[vid].node
    return sim, vid


def give_inv(sim, item, qty=1):
    sim.inv.append(sim._stack(item, qty))
    sim.ledger["source"][("start", item)] += qty


# ------------------------------------------------------------------ 1/2: Aufbrechen, nicht durchsuchbar
def test_locked_vehicle_cannot_be_searched_until_broken_open(env):
    sim, vid = at_vehicle(env)
    r = sim.open(vid)
    assert not r.ok and "verschlossen" in r.reason and vid not in sim.contents
    cands = IA.candidates(Sess(sim), ("container", vid))
    ids = {c.id for c in cands}
    assert f"container/{vid}/force.bare" in ids and f"container/{vid}/force.tool" in ids
    search = next(c for c in cands if c.id == f"container/{vid}/open")
    assert search.static[0] is False


def test_break_in_with_tool_is_loud_and_opens(env):
    sim, vid = at_vehicle(env)
    give_inv(sim, "crowbar")
    opts = {o["option_id"]: o for o in IA.options(Sess(sim), ("container", vid))["options"]}
    assert opts[f"container/{vid}/force.crowbar"]["available"]
    noise0, t0 = sim.noise_total, sim.t
    r = sim.force("veh:" + vid, "crowbar")
    assert r.ok and not r.info["injured"] and sim.noise_total > noise0 and sim.t > t0
    assert not DR._ov(sim, vid)["locked"]
    assert sim.open(vid).ok                                   # jetzt durchsuchbar
    sim.audit()
    DR.audit(sim)


def test_break_in_bare_hands_is_loud_and_may_injure(env):
    sim, vid = at_vehicle(env)
    hp0 = sim.hp
    r = sim.force("veh:" + vid, None)
    assert r.ok and sim.noise_total >= DR.BREAKIN_BARE["noise"]
    assert sim.hp in (hp0, hp0 - 0.2)
    assert not sim.force("veh:" + vid, None).ok                # schon offen


def test_break_in_requires_presence_and_real_tool(env):
    sim, vid = at_vehicle(env)
    give_inv(sim, "candle")
    assert not sim.force("veh:" + vid, "candle").ok
    sim.pos = next(n for n in sim.world.nodes if n != sim.pos)
    assert not sim.force("veh:" + vid, None).ok


def test_key_unlocks_without_breaking(env):
    sim, vid = at_vehicle(env)
    st = sim._stack(DR.KEY_ITEM, 1)
    st["vehicle"] = vid
    sim.inv.append(st)
    sim.ledger["source"][("vehicle_key", DR.KEY_ITEM)] += 1
    assert not DR.vehicle_locked(sim, vid)
    assert sim.open(vid).ok


# ------------------------------------------------------------------ 3: Panel-Zustand
def test_status_for_clicked_vehicle_has_type_level_lock_and_key(env):
    sim, vid = at_vehicle(env)
    s = DR.status(sim, None, vid)
    v = s["vehicle"]
    assert s["available"] and v["id"] == vid and not s["in_vehicle"]
    assert v["locked"] is True and "key_in" in v and v["unit"] in ("l", "kwh")
    assert v["type"] and "capacity" in v and "level" in v and "key" in v["start"]


# ------------------------------------------------------------------ 4: Beute
def make_cars(sim, tag, n):
    ids = []
    for i in range(n):
        cid = f"zz:o{9000 + i}{tag}"
        sim.world.add_container(Container(cid, sim.pos, tag, tag, tag))
        ids.append(cid)
    return ids


def test_car_cabin_loot_is_realistic_and_varies(env):
    sim, _vid = at_vehicle(env, locked=False)
    sets, seen = set(), set()
    for cid in make_cars(sim, "car", 40):
        items = tuple(sorted((s["item"], s["qty"]) for s in sim._generate(cid)))
        sets.add(items)
        seen |= {i for i, _q in items}
        assert len(items) <= 6
    assert len(sets) > 20                                      # nicht fast identisch
    assert {"first_aid_kit", "warning_triangle", "safety_vest", "sunglasses", "parking_disc"} <= seen
    assert not ({"car_battery_charger", "vehicle_inspection_report"} & seen)
    assert "charging_cable" not in seen                        # Verbrenner: kein Typ-2-Kabel


def test_electric_car_usually_carries_type2_cable(env):
    sim, _vid = at_vehicle(env, locked=False)
    ids = make_cars(sim, "car_electric", 60)
    with_cable = sum(any(s["item"] == "charging_cable" for s in sim._generate(c)) for c in ids)
    assert with_cable >= 40                                    # ~85 %
    assert IT.is_item("charging_cable") and NM.de("charging_cable") == "Ladekabel (Typ 2)"


def test_cabin_is_deterministic_per_vehicle(env):
    sim, _vid = at_vehicle(env, locked=False)
    cid = make_cars(sim, "car", 1)[0]
    a = [(s["item"], s["qty"]) for s in sim._generate(cid)]
    b = [(s["item"], s["qty"]) for s in sim._generate(cid)]
    assert a == b


# ------------------------------------------------------------------ 5/6/8: Leichen
def spawn_driver(sim, monkeypatch, vid):
    monkeypatch.setattr(DEAD, "P_DRIVER_KEY", 1.0)
    w = sim.world
    sid = "corpse:wtest-0v"
    DEAD._place_vehicle(w, vid.partition(":o")[0], vid, sid, -3000.0, set())
    DEAD.spawn_corpse(sim, w.dead_specs[sid])
    return sid


def test_vehicle_corpse_has_wallet_and_the_car_key(env, monkeypatch):
    sim, vid = at_vehicle(env)
    sid = spawn_driver(sim, monkeypatch, vid)
    bags = sorted(c for c, b in sim.world.dead_bags.items() if b == sid)
    assert bags and bags[0].endswith("~wallet")                 # Fahrer hat immer den Geldbeutel
    assert vid in DR.D(sim)["pending"][bags[0]] and DR.D(sim)["keys"][vid] == bags[0]
    before = sim.ledger["source"][("vehicle_key", DR.KEY_ITEM)]
    assert sim.open(bags[0]).ok
    assert any(s["item"] == DR.KEY_ITEM and s.get("vehicle") == vid for s in sim.contents[bags[0]])
    assert sim.ledger["source"][("vehicle_key", DR.KEY_ITEM)] == before + 1
    sim.audit()
    DR.audit(sim)


def test_search_pockets_option_opens_bags_only_if_there(env, monkeypatch):
    sim, vid = at_vehicle(env)
    sid = spawn_driver(sim, monkeypatch, vid)
    sess = Sess(sim)
    c = IA._search_bags_cand(sess, sid)
    assert c and c.label == "Taschen durchsuchen"
    assert all(st.prim in ("move", "open") for st in c.steps)
    ok, why, _m = IA.check(sess, c)
    assert ok, why
    assert not [b for b in sim.world.dead_bags if b in sim.contents]       # Trockenlauf aendert nichts
    for st in c.steps:                                         # echt ausfuehren (Sim-Kern)
        if st.prim == "open":
            assert sim.open(st.target).ok
    assert IA._search_bags_cand(sess, sid) is None             # alles durchsucht


def test_corpse_lies_beside_the_vehicle_not_on_its_center():
    rect = (40, 20, 18, 8)
    tx, ty = DEAD.beside_vehicle(rect)
    assert tx < rect[0]                                         # links neben dem Fahrzeug
    assert not (rect[0] <= tx < rect[0] + rect[2] and rect[1] <= ty < rect[1] + rect[3])


# ------------------------------------------------------------------ 7: Texte
def test_state_label_is_unberuehrt_with_umlaut():
    assert IA.STATE_DE["unberuehrt"] == "unberührt"


def test_no_carry_targets_on_a_parking_lot(env):
    sim = env.sim
    lot = [n for n, nd in sorted(sim.world.nodes.items()) if DEAD.outdoors(sim, n) and nd.bld is None]
    if not lot:
        pytest.skip("kein freies Gelaende in der Testwelt")
    sim.pos = lot[0]
    for to in ("garten", "nebenan", "draussen"):
        assert not B.carry_destination_exists(sim, to)
    d = next(x for x in ACT.ActionRegistry().visible() if x["id"] == "carry_corpse")
    assert IA._expand_args(sim, d, "Leiche", "corpse:x") == []


def test_garden_offered_at_home(env):
    sim = env.sim
    if B.GARDEN not in sim.world.nodes:
        pytest.skip("kein Garten")
    sim.pos = sim.world.home_rooms[0]
    assert B.carry_destination_exists(sim, "garten")


def test_smell_text_outdoors_has_no_room(env):
    sim, _vid = at_vehicle(env)
    assert DEAD.outdoors(sim, sim.pos)
    txt = B._stage_fact(sim, 4, ["corpse:x"])
    assert "Raum" not in txt and "in der Luft" in txt
