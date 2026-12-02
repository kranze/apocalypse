"""Bewegung im Inneren (synthetisch): Tuerkacheln gehoeren zum Raum (Keller, Nachbarhaus), Fenster-Einstieg
in ein Nachbarhaus und Ausgang durch die verschlossene Haustuer von innen. Fiktiver Ursprung, kein Netz."""
from proto.housesim import windows as WIN
from proto.housesim import execute as EX
from proto.housesim.intent import Plan, Step
from proto.housesim.server import Layout

from test_hex_buildings import env, mk  # noqa: F401
from test_openings import act, sess_at


def _entered(env):
    """Spieler klettert durch ein offenes Fenster in ein Nachbarhaus mit mehreren Raeumen."""
    w = env["world"]
    for wid, win in sorted(w.windows.items()):
        if win["bld"] is None or win["latched"]:
            continue
        nb = [n for n in w.adj[win["inner"]] if w.edges[(win["inner"], n)]["lock"] is None
              and w.nodes[n].kind == "room"]
        if nb:
            break
    else:
        raise AssertionError("kein Nachbarhaus mit Innentuer")
    s = mk(env)
    s.pos = win["outer"]
    sess = sess_at(env, s, win["outer"], win["cell"])
    assert act(sess, "window_open", WIN.oid(wid)).status == "executed"
    assert act(sess, "window_climb", WIN.oid(wid)).status == "executed"
    return w, s, win, sess


def _go(s, node):
    out = EX.run_plan(s, Plan(text="x", steps=[Step("move", target=node)], understanding=""))
    return out, [c for c in out.calls if not c.ok]


def test_inside_rooms_reachable_after_window_climb(env):
    w, s, win, _ = _entered(env)
    bld = w.nodes[win["inner"]].bld
    rooms = [n for n in w.nodes if w.nodes[n].bld == bld and w.nodes[n].kind == "room"]
    assert len(rooms) > 1
    for r in rooms:
        _out, bad = _go(s, r)
        assert not bad, bad
        assert s.pos == r


def test_front_door_opens_from_inside_without_key(env):
    w, s, win, _ = _entered(env)
    lid = next(l for l, g in w.guard.items() if l in w.foreign_locks and w.nodes[g].bld == w.nodes[win["inner"]].bld)
    assert s.locks[lid] == "locked"
    _go(s, w.guard[lid])
    assert s.pos == w.guard[lid] and not s.has_key_for(lid)
    assert s.can_unlock(lid)
    assert any(o["prim"] == "open" and o["args"] == ("lock:" + lid,) for o in s.options())
    out, bad = _go(s, win["outer"])
    assert not bad, bad
    assert s.pos == win["outer"] and s.locks[lid] == "open"
    s.audit()
    # von aussen bleibt eine andere verschlossene Haustuer zu
    other = next(l for l in w.foreign_locks if l != lid and s.locks[l] == "locked")
    assert not s.can_unlock(other)


def test_door_tile_belongs_to_room_and_move_is_accepted(env):
    w = env["world"]
    n = next(n for n in w.nodes.values() if n.passage and n.rects and n.bld)
    x, y, dw, dh = n.passage[0]
    cands = w.passage_at(x, y, frame=n.frame, level=n.level, cell=n.cell)
    assert n.id in cands
    assert w.node_at_tile(x, y, frame=n.frame, level=n.level, cell=n.cell) in cands
    assert Layout(w, 1).contains(n.id, (x, y))


def test_cellar_door_tiles_belong_to_cellar_node(env):
    w = env["world"]
    cel = w.nodes["cellar"]
    if not cel.rects or not cel.passage:
        import pytest
        pytest.skip("synthetisches Starthaus ohne Kellerraeume mit Innentueren")
    x, y, _dw, _dh = cel.passage[0]
    assert w.node_at_tile(x, y, frame=cel.frame, level=-1, cell=env["world"].home_cell) == "cellar"
    assert Layout(w, 1).contains("cellar", (x, y))
