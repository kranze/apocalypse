"""HTTP-Schicht fuer Bauen und Graben (#99): ``/api/build/*``. Reine Vermittlung zwischen Client und
Sim-Kern (``construct.py``): Rechnen und Buchen passiert dort; hier nur Zug-Huelle (Log, Erzaehlung,
Chronik), Figurposition fuer die Reichweite und Spielstand speichern."""
from __future__ import annotations

from fastapi import HTTPException
from pydantic import BaseModel

from . import construct as CS


class BuildReq(BaseModel):
    plan: str | None = None          # place/check: Bauplan-ID
    cell: str | None = None
    x: int | None = None
    y: int | None = None
    rot: int = 0
    id: str | None = None            # Bauwerk/Grab-ID
    kind: str | None = None          # dig: pit | trench | grave | mass_grave | pond | wall
    rect: list[int] | None = None    # dig/fill: [x, y, w, h] in Kacheln
    machine: bool = True
    corpse: str | None = None
    what: str | None = None          # act: toggle | draw | use | stow | fetch
    item: str | None = None
    qty: int = 1


def at_of(sess):
    """Position der Figur im Weltraster der Zelle: ``{"cell", "tile"}`` (None ohne Hex-Welt)."""
    w = sess.sim.world
    cw = getattr(w, "cells", None)
    if cw is None or not getattr(sess, "cell", None):
        return None
    tile = sess.tile
    if sess.frame is not None:
        gr = (w.cell_grids or {}).get(sess.cell)
        if gr is None:
            return None
        tile = gr.world_anchor(sess.frame, tile)
    return {"cell": sess.cell, "tile": (float(tile[0]), float(tile[1]))}


def _act(sess, kind, fn, text):
    """Aktion als Zug ausfuehren (Zeit, Log, Erzaehlung). ``fn()`` -> Ergebnis-Dict mit ``ok``."""
    g, sim = sess.game, sess.sim
    box = {}

    def body():
        g.turn += 1
        t0 = sim.t
        res = box["res"] = fn()
        lines = []
        if res.get("ok"):
            lines.append(text(res) if callable(text) else text)
        elif res.get("reason"):
            lines.append(f"Das geht nicht: {res['reason']}")
        if not sim.alive:
            lines.append("Du bist gestorben.")
        for ln in [x for x in lines if x]:
            g.say(ln)
        rec = {"kind": "turn", "turn": g.turn, "t": t0, "day": int(t0 // 1440), "input": f"[bauen {kind}]",
               "input_kind": "build", "understanding": "Bauen", "plan": [], "gaps": [], "ambiguous": None,
               "invalid": [], "proposals": [], "latency_s": 0.0, "cost_usd": 0.0, "llm_error": None,
               "status": "ok" if res.get("ok") else "rejected", "minutes": round(sim.t - t0, 1),
               "t_end": sim.t, "calls": [], "rejections": [], "narration": "\n".join(lines),
               "facts": lines, "alive": sim.alive}
        g._log(rec)
    turn = g._run_turn(body)
    return turn, box["res"]


def register(app, holder, need, persist):
    """Routen unter ``/api/build`` (Aufruf aus ``server.create_app``)."""

    def guard(fn):
        try:
            return fn()
        except CS.BuildError as e:
            raise HTTPException(e.status, str(e))

    def reply(s, turn, res, cell=None):
        c = cell or (s.cell if getattr(s, "cell", None) else None)
        out = {"ok": bool(res.get("ok")), "reason": res.get("reason"),
               "narration": turn.narration or None, "events": turn.events,
               "result": dict(res), "state": s.state()}
        if c:
            out["build"] = CS.status(s.sim, c)
        return persist(s, out)

    def cell_of(s, req):
        c = req.cell or getattr(s, "cell", None)
        if not c:
            raise CS.BuildError("Bauen gibt es nur in der Hex-Welt (Server mit --cells)", 409)
        return c

    @app.get("/api/build")
    def build_status():
        s = need()
        with s.lock:
            if getattr(s.sim.world, "cells", None) is None:
                return {"available": False, "reason": "Bauen gibt es nur in der Hex-Welt (Server mit --cells)"}
            return guard(lambda: CS.status(s.sim, s.cell, at_of(s)))

    @app.post("/api/build/check")
    def build_check(req: BuildReq):
        s = need()
        with s.lock:
            def run():
                cell = cell_of(s, req)
                if req.plan:
                    ok, why, rect = CS.check_place(s.sim, req.plan, cell, req.x, req.y, req.rot, at_of(s))
                    return {"ok": ok, "reason": why, "rect": list(rect) if rect else None}
                if req.kind and req.rect:
                    return CS.dig_plan(s.sim, req.kind, cell, req.rect, at_of(s), req.machine)
                raise CS.BuildError("plan oder kind+rect angeben")
            return guard(run)

    def simple(path, fn):
        def handler(req: BuildReq):
            s = need()
            with s.lock:
                def run():
                    cell = cell_of(s, req)
                    return fn(s, req, cell)
                turn, res, cell = guard(run)
                return reply(s, turn, res, cell)
        app.post(f"/api/build/{path}")(handler)

    def do_place(s, req, cell):
        if not req.plan or req.x is None or req.y is None:
            raise CS.BuildError("plan, x und y angeben")
        t, r = _act(s, "place", lambda: CS.place(s.sim, req.plan, cell, req.x, req.y, req.rot, at_of(s)),
                    lambda r: f"Du baust: {CS.PLANS[r['type']]['name']}.")
        return t, r, cell

    def do_demolish(s, req, cell):
        t, r = _act(s, "demolish", lambda: CS.demolish(s.sim, req.id, at_of(s)),
                    "Du reißt das Bauwerk ab und sortierst das brauchbare Material aus.")
        return t, r, cell

    def do_dig(s, req, cell):
        if not req.kind or not req.rect:
            raise CS.BuildError("kind und rect angeben")
        t, r = _act(s, "dig", lambda: CS.dig(s.sim, req.kind, cell, req.rect, at_of(s), req.machine),
                    lambda r: f"Du hebst aus: {CS.KIND_DE[r['kind']]} ({r['m3']:.1f} m³)"
                              + (" mit der Maschine." if r.get("machine") else "."))
        return t, r, cell

    def do_fill(s, req, cell):
        if not req.rect:
            raise CS.BuildError("rect angeben")
        t, r = _act(s, "fill", lambda: CS.restore_ground(s.sim, cell, req.rect, at_of(s), req.machine),
                    "Du schüttest zu und ebnest ein.")
        return t, r, cell

    def do_bury(s, req, cell):
        if not req.corpse:
            raise CS.BuildError("corpse angeben")
        t, r = _act(s, "bury", lambda: CS.bury_in_grave(s.sim, req.corpse, req.id, at_of(s)),
                    "Du legst den Toten ins Grab.")
        return t, r, cell

    def do_act(s, req, cell):
        what, bid, sim = req.what, req.id, s.sim
        at = at_of(s)
        if what == "toggle":
            t, r = _act(s, "gate", lambda: CS.toggle_gate(sim, bid, at),
                        lambda r: "Du öffnest das Tor." if r["open"] else "Du schließt das Tor.")
        elif what == "draw":
            t, r = _act(s, "draw", lambda: CS.draw_water(sim, bid, req.qty, at),
                        lambda r: f"Du füllst {r['qty']} Flaschen ab.")
        elif what == "use":
            t, r = _act(s, "use", lambda: CS.use_toilet(sim, bid, at), "Du benutzt die Toilette.")
        elif what == "stow":
            t, r = _act(s, "stow", lambda: CS.stow(sim, bid, req.item, req.qty, at), "Du lagerst es ein.")
        elif what == "fetch":
            t, r = _act(s, "fetch", lambda: CS.fetch(sim, bid, req.item, req.qty, at), "Du holst es aus dem Lager.")
        else:
            raise CS.BuildError("what: toggle | draw | use | stow | fetch")
        c = CS.get(sim, bid)[0] or cell
        return t, r, c

    simple("place", do_place)
    simple("demolish", do_demolish)
    simple("dig", do_dig)
    simple("fill", do_fill)
    simple("bury", do_bury)
    simple("act", do_act)
