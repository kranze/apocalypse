"""Tests fuer Kinderzimmer in Wohnhaeusern (#82): Generator, Raumtyp-Entscheidung, Profil-
Platzierung der Kinder, Objekt-DB-Fundort ``home_kids_room``. Kein LLM, kein Netz."""
from __future__ import annotations

import random
from collections import defaultdict

import pytest

from proto.housesim import catalog as CAT
from proto.housesim import items as IT
from proto.housesim.profile import build_profile
from proto.housesim.sim import Sim, get_world
from proto.worldgen import generate
from proto.worldgen import kids as K

KID_TAGS = ("kids_wardrobe", "kids_desk", "toy_chest", "kids_shelf")
FREQ_SEEDS = range(1, 31)


# ------------------------------------------------------------------ Entscheidung (auch OSM)

def test_pick_kids_rooms_is_deterministic_and_bounded():
    cands = [{"id": i, "area_m2": 9.0} for i in range(5)]
    a = K.pick_kids_rooms(random.Random(1), cands, p=1.0)
    assert a == K.pick_kids_rooms(random.Random(1), cands, p=1.0)
    assert len(a) == K.KIDS_MAX and a == [0, 1]
    assert K.pick_kids_rooms(random.Random(1), cands, p=0.0) == []


def test_pick_kids_rooms_respects_area_limits():
    cands = [{"id": "tiny", "area_m2": 3.0}, {"id": "ok", "area_m2": 9.0},
             {"id": "huge", "area_m2": 40.0}]
    assert K.pick_kids_rooms(random.Random(3), cands, p=1.0) == ["ok"]


def test_room_def_types():
    name, rtype, furn = K.room_def(True, random.Random(1))
    assert (name, rtype) == ("Kinderzimmer", "kinderzimmer") and furn in ("kinderzimmer", "jugendzimmer")
    assert K.room_def(False, random.Random(1)) == ("Schlafzimmer 2", "schlafzimmer", "schlafzimmer2")


# ------------------------------------------------------------------ Generator

def test_houses_have_kids_room_in_at_least_70_percent_of_seeds():
    total = with_kids = 0
    for seed in FREQ_SEEDS:
        d = generate(seed)
        rooms = defaultdict(list)
        for r in d["rooms"]:
            rooms[r["building"]].append(r)
        for b in d["buildings"]:
            if b["type"] != "house":
                continue
            rs = rooms[b["id"]]
            assert len(rs) >= 3
            total += 1
            kids = [r for r in rs if r["type"] == "kinderzimmer"]
            assert len(kids) <= K.KIDS_MAX
            assert all(r["name"] == "Kinderzimmer" for r in kids)
            with_kids += bool(kids)
    assert total > 50
    assert with_kids / total >= 0.70, (with_kids, total)


def test_kids_room_furniture_and_loot_tags():
    seen = set()
    for seed in range(1, 8):
        d = generate(seed)
        kid_rooms = {r["id"] for r in d["rooms"] if r["type"] == "kinderzimmer"}
        for o in d["objects"]:
            if o["room"] in kid_rooms:
                seen.add(o["type"])
                if o["type"] in KID_TAGS:
                    assert o["loot_tag"] == o["type"] and o["contents"]
    assert {"kids_wardrobe", "kids_desk", "toy_chest", "kids_shelf"} <= seen
    assert seen & {"bed_kid", "bed_single"}


# ------------------------------------------------------------------ Profil-Platzierung

def _seed_with_kids_room():
    for seed in range(1, 40):
        w = get_world(seed)
        k = [i for i in w.home_rooms if w.nodes[i].rtype == "kinderzimmer"]
        if k:
            return seed, w, k
    pytest.skip("kein Seed mit Kinderzimmer im Starthaus")


def _family(seed, n):
    return build_profile(seed, {"age": 40, "familienstand": "verheiratet", "kinder": n,
                                "kind_groups": ["schulkind"] * n, "haustiere": "keine"})


def test_profile_children_lie_in_kids_rooms():
    seed, w, krooms = _seed_with_kids_room()
    p = _family(seed, 2)
    assert len([m for m in p.household if m.relation == "kind"]) == 2
    s = Sim(seed, w, profile=p)
    for oid, o in s.objects.items():
        if o["klasse"] != "corpse" or "member" not in o:
            continue
        m = p.household[o["member"]]
        rt = w.nodes[o["node"]].rtype
        if m.relation == "kind":
            assert rt == "kinderzimmer" and o["node"] in krooms
        else:
            assert rt.startswith("schlaf") and rt != "kinderzimmer"
    assert s.pos not in krooms             # Spielerstart im Elternschlafzimmer


def test_siblings_share_when_only_one_kids_room_and_fallback_without():
    seed, w, krooms = _seed_with_kids_room()
    s = Sim(seed, w, profile=_family(seed, 2))
    kid_nodes = [o["node"] for o in s.objects.values()
                 if o["klasse"] == "corpse" and "member" in o
                 and s.profile.household[o["member"]].relation == "kind"]
    assert len(kid_nodes) == 2
    if len(krooms) == 1:
        assert kid_nodes[0] == kid_nodes[1]
    # Rueckfall: Welt ohne Kinderzimmer-Raeume -> wie bisher (2. Schlafzimmer/Wohnzimmer)
    for i in krooms:
        w.nodes[i].rtype = "schlafzimmer2"
    try:
        s2 = Sim(seed, w, profile=_family(seed, 2))
        for o in s2.objects.values():
            if o["klasse"] == "corpse" and "member" in o and \
                    s2.profile.household[o["member"]].relation == "kind":
                assert w.nodes[o["node"]].rtype != "kinderzimmer"
    finally:
        for i in krooms:
            w.nodes[i].rtype = "kinderzimmer"


# ------------------------------------------------------------------ Objekt-DB-Fundort

def test_kids_room_containers_hold_db_items_from_home_kids_room():
    cat = CAT.get()
    loc_items = {r["id"] for r, _c in cat.drawable("home_kids_room")}
    assert loc_items
    db_items, n_conts = set(), 0
    for seed in range(1, 15):
        w = get_world(seed)
        s = Sim(seed, w, legacy_only=False)
        for cid, c in w.containers.items():
            if c.tag in KID_TAGS and w.nodes[c.node].zone == "home":
                n_conts += 1
                assert CAT.slot_of(c.tag, "home")[0] == "home_kids_room"
                for st in s._generate(cid):
                    if st["item"] not in IT.ITEMS:          # nur DB-Gegenstaende
                        db_items.add(st["item"])
    assert n_conts >= 4
    assert db_items and db_items <= loc_items
    assert {cat.recs[i]["parent"] for i in db_items} & {"toy", "clothing"}


def test_kids_room_db_items_respect_balance_caps():
    cat = CAT.get()
    caps = CAT.RESOURCE_CAPS_HOME_DEFAULT
    for seed in range(1, 10):
        w = get_world(seed)
        s = Sim(seed, w, legacy_only=False)
        kcal = 0.0
        for cid, c in w.containers.items():
            if c.tag in KID_TAGS and w.nodes[c.node].zone == "home":
                for st in s._generate(cid):
                    g = cat.recs[st["item"]]["game"] if st["item"] in cat.recs else {}
                    kcal += g.get("kcal", 0.0) * st.get("qty", 1) if st["item"] not in IT.ITEMS else 0.0
        assert kcal <= caps["kcal"] + 1e-6
