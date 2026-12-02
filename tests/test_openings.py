"""Hex-Welt (#95): Moebel in Nachbarhaeusern (auch Grobknoten) klickbar und eindeutig zugeordnet,
Tuer- und Fensterzustaende wirken im Sim-Kern und stehen in der API, Fenster einsteigen,
Fahrzeug-Beute innerhalb der Kappen. Synthetisch (fiktiver Ursprung), kein Netz."""
import math

import pytest

from proto.housesim import actions as ACT
from proto.housesim import catalog as CAT
from proto.housesim import interact as IA
from proto.housesim import windows as WIN

from test_hex_buildings import env, mk  # noqa: F401  (Fixture + Hilfen)
from test_water_sources import FakeSess, give


def sess_at(env, s, node, cell=None):
    w = env["world"]
    sess = FakeSess(s)
    n = w.nodes[node]
    sess.cell, sess.frame, sess.level, sess.tile = cell or n.cell, None, 0, n.pos
    return sess


def act(sess, aid, oid):
    s = sess.sim
    d = sess.game.registry.get(aid)
    p = next(k for k, v in d["params"].items() if v["typ"] == "object")
    return ACT.run_action(s, d, {p: oid})


def free_window(env, state="zu"):
    """Ein Fenster eines fremden Gebaeudes mit passender Anfangslage (und Haustuer offen)."""
    w = env["world"]
    for wid, win in sorted(w.windows.items()):
        if win["bld"] is not None and win["init"] == state and not win["latched"]:
            return wid, win
    pytest.skip("kein passendes Fenster in der synthetischen Welt")


# ------------------------------------------------------------------ Punkt 1: Klick-Zuordnung
def test_special_buildings_are_real_with_clickable_furniture_and_door(env):
    """Nachbarhaus 1/2, Supermarkt, Apotheke (#105): in der Hex-Welt echte Gebaeude (#92) - der
    Eingangsraum traegt die Rolle als Knoten-ID, keine Grobknoten mehr."""
    w = env["world"]
    assert not w.coarse_bld
    sp = {b["zone"]: b for b in w.bld.values() if b["zone"] in ("n1", "n2", "super", "pharm")}
    assert set(sp) == {"n1", "n2", "super", "pharm"}
    for zone, b in sp.items():
        assert b["entry"] == zone and zone in w.nodes and w.nodes[zone].kind == "room"
        for cid in b["containers"]:
            assert len(w.cont_geo[cid]["rect"]) == 4
        k = next(k for k in b["doors"] if b["entrance"] in k)
        assert w.bdoors[k]["bld"] == (b["cell"], b["id"])
    b = dict(sp["super"])
    b["containers"] = [c for c in b["containers"] if w.containers[c].node == b["entry"]]
    b["doors"] = [next(k for k in b["doors"] if b["entrance"] in k)]
    s = mk(env)
    s.pos = b["entrance"]
    sess = sess_at(env, s, b["entrance"], b["cell"])
    tg = IA.targets(sess)
    ids = {(t["ref"]["kind"], t["ref"]["id"]): t for t in tg}
    did = s.door_id(*b["doors"][0])
    assert ("door", did) in ids
    from proto.housesim import dead as DEAD
    assert b["entrance"] in DEAD.visible_nodes(sess)         # Tote vor dem Grobknoten-Haus sichtbar
    for cid in b["containers"]:
        t = ids[("container", cid)]
        assert t["cell"] == b["cell"] and t["level"] == 0 and t["rect"] == w.cont_geo[cid]["rect"]
    # Optionen: gesperrter Weg -> Zugang (aufbrechen) wird gleich am Moebel angeboten
    if s.locks.get(b["lock"]) == "locked":
        opts = IA.candidates(sess, ("container", b["containers"][0]))
        assert any("/force" in c.id for c in opts)


def test_click_assignment_unique_per_cell_frame_level(env):
    """(Zelle, Frame, Ebene, Rechteck) trifft genau ein Behaelter; die Client-Regel (kleinstes
    Rechteck unter dem Zeiger, im Frame zurueckgerechnet) liefert fuer jede Behaelter-Mitte
    den Behaelter selbst."""
    w, cw = env["world"], env["cw"]
    s = mk(env)
    rows, byc = [], {}
    for key, b in sorted(list(w.bld.items()) + list(w.coarse_bld.items())):
        s.pos = b["entrance"]
        sess = sess_at(env, s, b["entrance"], b["cell"])
        for t in IA.targets(sess):
            if t["ref"]["kind"] == "container" and t["rect"] and t["ref"]["id"] not in byc                     and t["ref"]["id"] not in w.dead_bags:    # (Taschen liegen auf der Leiche selbst)
                byc[t["ref"]["id"]] = t
    rows = list(byc.values())
    assert len(rows) > 20
    keys = [(t["cell"], t["frame"], t["level"], tuple(t["rect"])) for t in rows]
    assert len(keys) == len(set(keys))                       # keine zwei Behaelter am selben Ort

    def to_world(cell, frame, x, y):
        if frame is None:
            return x, y
        f = next(f for f in cw.export(cell)["frames"] if f["id"] == frame)
        a = math.radians(f["angle"])
        return (f["origin"][0] + math.cos(a) * x - math.sin(a) * y,
                f["origin"][1] + math.sin(a) * x + math.cos(a) * y)

    def to_local(cell, frame, wx, wy):
        if frame is None:
            return wx, wy
        f = next(f for f in cw.export(cell)["frames"] if f["id"] == frame)
        a = math.radians(f["angle"])
        dx, dy = wx - f["origin"][0], wy - f["origin"][1]
        return math.cos(a) * dx + math.sin(a) * dy, -math.sin(a) * dx + math.cos(a) * dy

    def hit(cell, level, wx, wy):
        best, area = None, 1e18
        for o in rows:
            if o["cell"] != cell or o["level"] != level:
                continue
            x, y, bw, bh = o["rect"]
            mw, mh = max(bw, 2), max(bh, 2)
            px, py = to_local(cell, o["frame"], wx, wy)
            if x - (mw - bw) / 2 <= px < x - (mw - bw) / 2 + mw \
                    and y - (mh - bh) / 2 <= py < y - (mh - bh) / 2 + mh and mw * mh < area:
                best, area = o, mw * mh
        return best

    misses = 0
    for o in rows:
        x, y, bw, bh = o["rect"]
        wx, wy = to_world(o["cell"], o["frame"], x + bw / 2.0, y + bh / 2.0)
        if hit(o["cell"], o["level"], wx, wy) is not o:
            misses += 1
    assert misses <= max(1, len(rows) // 50)                 # (Ueberlappungen gleich grosser Rechtecke)


# ------------------------------------------------------------------ Punkte 2/3: Tueren
def test_all_foreign_houses_have_front_door_locks_by_one_rule(env):
    w = env["world"]
    s = mk(env)
    for b in w.coarse_bld.values():
        assert b["lock"] in w.edges[(b["entrance"], b["entry"])]["lock"]
        locked = w.locks_init.get(b["lock"]) == "locked"
        did = s.door_id(*b["doors"][0])
        v = IA.door_view(s, did)
        assert (v["state"] == "locked") == locked and v["lock"] == b["lock"] and v["front"]
        assert v["passable"] == (not locked)
    for b in w.bld.values():
        locked = w.locks_init.get(b["lock"]) == "locked"
        assert (IA.door_view(s, s.door_id(b["entrance"], b["entry"]))["state"] == "locked") == locked


def test_door_state_changes_by_actions_and_blocks_sim(env):
    w = env["world"]
    b = next(b for b in w.bld.values() if w.locks_init.get(b["lock"]) != "locked" and b["containers"])
    s = mk(env)
    s.pos = b["entry"]
    sess = sess_at(env, s, b["entry"], b["cell"])
    did = s.door_id(b["entrance"], b["entry"])
    assert IA.door_view(s, did)["state"] == "closed"
    assert act(sess, "open_door", did).status == "executed"
    assert IA.door_view(s, did)["state"] == "open"
    assert act(sess, "close_door", did).status == "executed"
    assert IA.door_view(s, did)["state"] == "closed"
    # verschlossen: oeffnen geht nicht, Sim blockiert den Weg
    lk = b["lock"]
    s.locks[lk] = "locked"
    assert IA.door_view(s, did)["state"] == "locked"
    assert act(sess, "open_door", did).status != "executed"
    s.pos = b["entrance"]
    assert not s.move(b["entry"]).ok
    # aufgebrochen: durchlaessig, gesondert dargestellt
    s.locks[lk] = "broken"
    assert IA.door_view(s, did) == dict(IA.door_view(s, did), state="broken", passable=True)
    assert s.move(b["entry"]).ok
    s.audit()


def test_barricaded_door_blocks_and_is_marked(env):
    w = env["world"]
    s = mk(env)
    for k in sorted(w.bdoors):
        bd = w.bdoors[k]
        if bd.get("bld") in w.bld and not bd.get("coarse") and k[0] != w.bld[bd["bld"]]["entrance"] \
                and k[1] != w.bld[bd["bld"]]["entrance"]:
            a, c = k
            s.obj_state[s.door_id(a, c)] = {"zustand": "verbarrikadiert"}
            v = IA.door_view(s, s.door_id(a, c))
            assert v["state"] == "barricaded" and not v["passable"]
            s.pos = a
            assert not s.move(c).ok
            return
    pytest.skip("keine Innentuer")


# ------------------------------------------------------------------ Punkt 4: Fenster
def test_windows_exist_with_both_sides_and_targets(env):
    w = env["world"]
    assert len(w.windows) > 10
    for wid, win in w.windows.items():
        assert win["inner"] in w.nodes and win["outer"] in w.nodes and win["inner"] != win["outer"]
        assert win["level"] == 0 and len(win["rect"]) == 4 and win["init"] in ("zu", "offen")
    wid, win = free_window(env)
    s = mk(env)
    s.pos = win["outer"]
    sess = sess_at(env, s, win["outer"], win["cell"])
    row = next(t for t in IA.targets(sess) if t["ref"] == {"kind": "window", "id": WIN.oid(wid)})
    assert row["window"]["state"] == "closed" and row["cell"] == win["cell"]
    assert row["rect"] == win["rect"] and row["frame"] == win["frame"] and row["level"] == 0
    labels = {c.label for c in IA.candidates(sess, ("window", WIN.oid(wid)))}
    assert {"Durchs Fenster sehen", "Fenster öffnen", "Fenster einschlagen"} <= labels


def test_window_open_close_smash_climb_and_barricade(env):
    wid, win = free_window(env)
    oid = WIN.oid(wid)
    s = mk(env)
    s.pos = win["outer"]
    sess = sess_at(env, s, win["outer"], win["cell"])
    t0 = s.t
    # hineinsehen: Zeit, kein Zustandswechsel
    assert act(sess, "window_look", oid).status == "executed" and s.t > t0
    assert WIN.get(s, wid) == "zu"
    # nicht verriegelt: von aussen oeffnen, einsteigen, wieder hinaus
    assert act(sess, "window_open", oid).status == "executed"
    assert WIN.get(s, wid) == "offen" and WIN.display_state(s, wid) == "open"
    t1 = s.t
    assert act(sess, "window_climb", oid).status == "executed"
    assert s.pos == win["inner"] and s.t - t1 >= WIN.MIN["climb"] - 1e-6
    assert act(sess, "window_close", oid).status == "executed" and WIN.get(s, wid) == "zu"
    # Einschlagen: Laerm, ggf. Verletzung, Zustand kaputt (nicht rueckgaengig), danach durchlaessig
    n0 = s.noise_total
    assert act(sess, "window_smash", oid).status == "executed"
    assert WIN.get(s, wid) == "kaputt" and s.noise_total > n0 and WIN.passable(s, wid)
    assert act(sess, "window_close", oid).status != "executed"
    # Verbarrikadieren: von innen, Hammer + Bretter; Bretter sind eine Senke, Bilanz bleibt gruen
    assert act(sess, "window_barricade", oid).status != "executed"          # ohne alles
    give(s, "hammer")
    give(s, "wood_plank", 2)
    assert act(sess, "window_barricade", oid).status == "executed"
    assert WIN.get(s, wid) == "verbarrikadiert" and s.count("wood_plank") == 0
    assert not WIN.passable(s, wid)
    assert act(sess, "window_climb", oid).status != "executed"
    s.audit()
    assert act(sess, "window_unbarricade", oid).status == "executed"
    assert WIN.get(s, wid) == "kaputt"                      # die Scheibe bleibt zerbrochen
    s.audit()


def test_latched_window_needs_smashing_from_outside_and_gloves_help(env):
    w = env["world"]
    wid = next((k for k, v in sorted(w.windows.items())
                if v["latched"] and v["init"] == "zu" and v["bld"] is not None), None)
    if wid is None:
        pytest.skip("kein verriegeltes Fenster")
    win = w.windows[wid]
    s = mk(env)
    s.pos = win["outer"]
    sess = sess_at(env, s, win["outer"], win["cell"])
    assert act(sess, "window_open", WIN.oid(wid)).status != "executed"
    hurt = 0
    for i in range(40):                                     # ohne Handschuhe verletzt Faust gegen Glas oft
        s2 = mk(env)
        s2.pos = win["outer"]
        s2.rng_force.seed(i)
        hp = s2.hp
        WIN.apply(s2, "smash", wid)
        hurt += s2.hp < hp
    assert 5 <= hurt <= 30
    hurt_g = 0
    for i in range(40):
        s2 = mk(env)
        s2.pos = win["outer"]
        s2.personal.append(s2._stack("work_gloves", 1))
        s2.personal[-1]["worn"] = True
        s2.ledger["source"][("lazy", "work_gloves")] += 1
        s2.rng_force.seed(i)
        hp = s2.hp
        WIN.apply(s2, "smash", wid)
        hurt_g += s2.hp < hp
    assert hurt_g < hurt


def test_window_look_from_outside_discovers_corpses(env):
    w = env["world"]
    s = mk(env)
    for wid, win in sorted(w.windows.items()):
        s.pos = win["inner"]
        from proto.housesim import dead as DEAD
        DEAD.ensure_near(s)
        dead = [o for o, d in s.objects.items() if d["klasse"] == "corpse" and d["node"] == win["inner"]]
        if dead and win["bld"] is not None:
            s2 = mk(env)
            s2.pos = win["outer"]
            r = WIN.apply(s2, "look", wid)
            assert r.ok and r.info["dead"] >= 1
            assert set(dead) <= set(s2.discovered["corpses"])
            return
    pytest.skip("kein Fenster mit Leiche dahinter")


# ------------------------------------------------------------------ Punkt 5: Fahrzeug-Beute
def test_vehicle_loot_is_small_and_capped(env):
    w = env["world"]
    from proto.worldgen.osmworld import vehicles as V
    from proto.housesim.world import Container
    node = next(iter(sorted(w.bld.values(), key=lambda b: b["nodes"])))["entrance"]
    cids = []
    for i, tag in enumerate(V.VEHICLE_TAGS * 3):          # je Typ drei Fahrzeuge am selben Eingang
        cid = f"veh_test_{i}"
        w.add_container(Container(cid, node, tag, tag, tag))
        cids.append(cid)
    w.__dict__.pop("_catalog_instances", None)
    w.__dict__.pop("_catalog_drawn", None)
    seen = set()
    for cid in cids:
        tag = w.containers[cid].tag
        loc = CAT.slot_of(tag, w.nodes[w.containers[cid].node].zone)[0]
        assert loc in CAT.VEH_CAPS and loc != "car_repair"
        for seed in (1, 2, 3):
            s = mk(env)
            s.seed = seed
            st = s._generate(cid)
            assert len(st) <= CAT.VEH_TOTAL_STACKS, (cid, tag, len(st))
            assert all(x["qty"] <= CAT.VEH_MAX_QTY for x in st), (cid, tag)
            seen.update(x["item"] for x in st)
        # Werkzeugkiste nur Transporter/Lkw/Traktor: kein Auto liefert Schraubenschluessel-Stapel
        if tag in ("car", "car_electric", "bicycle", "motorcycle"):
            assert loc == "veh_cabin"
    assert seen                                              # ... aber nicht leer
    # je Fahrzeug ein eigener Katalog-Ort: Inhalt haengt nicht davon ab, wie viele am Eingang stehen
    a = mk(env)._generate(cids[0])
    assert [(x["item"], x["qty"]) for x in a] == [(x["item"], x["qty"]) for x in mk(env)._generate(cids[0])]


# ------------------------------------------------------------------ Client-Logik (TS, Node)
def test_client_door_blocking_logic():
    """Verschlossene/verbarrikadierte Tueren sperren den Client-Navigator (client/scripts/openingscheck.mjs)."""
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nicht installiert")
    root = Path(__file__).resolve().parents[1] / "client"
    r = subprocess.run([node, "scripts/openingscheck.mjs"], cwd=root, capture_output=True, text=True,
                       timeout=120)
    if "ERR_UNKNOWN_FILE_EXTENSION" in r.stderr or "Unknown file extension" in r.stderr:
        pytest.skip("Node ohne Typ-Stripping (>= 22.6 noetig)")
    assert r.returncode == 0, r.stdout + r.stderr
