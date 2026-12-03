"""#113: interact_do darf die Figur nicht mit einer Objekt-Kachel aus einem anderen Raster umsetzen.
Nur die Umsetzlogik wird geprueft (Stubs fuer IA und Game), kein Weltaufbau noetig."""
from types import SimpleNamespace

from proto.housesim import interact as IA
from proto.housesim import server as SRV

NODE = "n1"


class FakeLayout:
    def frame_of(self, node): return None
    def cell_of(self, node): return (0, 0)
    def level_of(self, node): return 0
    def anchor(self, node, occ=()): return (1, 1)
    def beside(self, node, ref, occ=()): return (ref[0] + 1, ref[1])
    def shaft_tile(self, node): return None


def make(tgt, monkeypatch):
    monkeypatch.setattr(IA, "resolve", lambda s, o: SimpleNamespace(label="x", steps=[], ref="r"))
    monkeypatch.setattr(IA, "check", lambda s, c: (True, None, None))
    monkeypatch.setattr(IA, "info", lambda s, r: tgt)
    sess = SimpleNamespace(
        layout=FakeLayout(), node=NODE, tile=(642, 449), frame=None, level=0, cell=(0, 0),
        sim=SimpleNamespace(pos=NODE),
        game=SimpleNamespace(interact=lambda label, steps: SimpleNamespace(
            rejected=False, narration="ok", events=[])),
        state=lambda: {}, _occupied=lambda n: set())
    sess._same_raster = lambda t, n: SRV.Session._same_raster(sess, t, n)
    return sess


def test_other_frame_keeps_player(monkeypatch):
    sess = make({"tile": (0, 6), "frame": 23, "node": NODE, "kind": "window"}, monkeypatch)
    SRV.Session.interact_do(sess, "window_look")
    assert sess.tile == (642, 449) and sess.frame is None


def test_other_cell_keeps_player(monkeypatch):
    sess = make({"tile": (0, 6), "cell": (5, 5), "node": NODE, "kind": "window"}, monkeypatch)
    SRV.Session.interact_do(sess, "window_look")
    assert sess.tile == (642, 449)


def test_same_raster_far_still_relocated(monkeypatch):
    sess = make({"tile": (10, 10), "frame": None, "node": NODE, "kind": "window"}, monkeypatch)
    SRV.Session.interact_do(sess, "window_look")
    assert sess.tile == (11, 10)


def test_node_change_other_frame_uses_anchor(monkeypatch):
    tgt = {"tile": (0, 6), "frame": 23, "node": "n2", "kind": "door"}
    sess = make(tgt, monkeypatch)
    sess.sim.pos = "n2"
    SRV.Session.interact_do(sess, "door")
    assert sess.tile == (1, 1)
