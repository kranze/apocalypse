"""HTTP-Schicht fuer das Fahren (#97): ``/api/drive/*``. Reine Vermittlung zwischen Client und
Sim-Kern (``drive.py``): Rechnen und Buchen passiert dort, hier nur Zug-Huelle (Log, Erzaehlung,
Chronik), Figurposition der Darstellung und Spielstand speichern."""
from __future__ import annotations

from fastapi import HTTPException
from pydantic import BaseModel

from . import charge as CH
from . import drive as DR


class DriveReq(BaseModel):
    """Fahrzeug-Aktion bzw. Ziel einer Fahrt (``place`` | ``cell`` | ``lat``+``lon``)."""
    vehicle: str | None = None
    source: str | None = None          # refuel: canister | pump
    mode: str | None = None            # road | offroad | mixed
    place: str | None = None
    cell: str | None = None
    lat: float | None = None
    lon: float | None = None
    charger: str | None = None         # charge: Ladepunkt-ID
    to: float | None = None            # charge: Ziel-Ladestand 0..1 (Standard 1)


def _spec(req):
    return {"place": req.place, "cell": req.cell, "lat": req.lat, "lon": req.lon}


def player_m(sess):
    """Genaue Position der Figur in globalen Metern (Sitzungs-Kachel), None ohne Hex-Welt."""
    w = sess.sim.world
    cw = getattr(w, "cells", None)
    if cw is None or not getattr(sess, "cell", None) or not cw.is_materialized(sess.cell):
        return None
    tile = sess.tile
    if sess.frame is not None:
        gr = w.cell_grids.get(sess.cell)
        if gr is None:
            return None
        tile = gr.world_anchor(sess.frame, tile)
    return cw.frame.tile_to_m(cw.export(sess.cell)["cell"]["origin_tile"], (float(tile[0]), float(tile[1])))


def full_status(sess, vid=None):
    """Fahrstatus plus Ladepunkte in der Naehe der Figur (#104); ``vid`` = angeklicktes Fahrzeug."""
    at = player_m(sess)
    out = DR.status(sess.sim, at, vid)
    if out.get("available"):
        out["chargers"] = CH.status(sess.sim, at)["chargers"]
    return out


def state_field(sess):
    """``state.drive`` fuer ``GET /api/state``: kurz (Sitzt die Figur im Fahrzeug? Welches?)."""
    d = sess.sim.__dict__.get("drive")
    if not d or not d["vehicle"]:
        return {"in_vehicle": False, "vehicle": None}
    return {"in_vehicle": bool(d["in"]), "vehicle": d["vehicle"]}


TEXT = {
    "enter": "Du steigst ein.", "leave": "Du steigst aus.",
    "hotwire": "Du schließt das Fahrzeug kurz.", "jump": "Du gibst Starthilfe.",
    "breakin": "Du brichst das Fahrzeug auf.", "refuel": "Du tankst.",
    "unstick": "Du schaufelst das Fahrzeug frei.", "charge": "Du lädst das Fahrzeug.",
}


def _act(sess, kind, fn):
    """Aktion als Zug ausfuehren (Zeit, Log, Erzaehlung). ``fn()`` -> Ergebnis-Dict mit ``ok``."""
    g, sim = sess.game, sess.sim
    box = {}

    def body():
        g.turn += 1
        t0 = sim.t
        res = box["res"] = fn()
        lines = []
        if res.get("ok"):
            lines.append(TEXT.get(kind, ""))
            if kind == "charge" and res.get("added_kwh") is not None:
                lines[-1] = (f"Du lädst {res['added_kwh']:.1f} kWh in {int(round(res['minutes']))} Minuten"
                             + (" (Strom aus der Solaranlage/dem Heimspeicher)." if res.get("supply") == "island" else "."))
            if kind == "refuel" and res.get("added_l") is not None:
                lines[-1] = f"Du tankst {res['added_l']:.0f} l."
            if kind == "go":
                lines = [e["text"] for e in res.get("events", [])]
                if res.get("stuck"):
                    lines.append("Das Fahrzeug fährt sich fest.")
                elif res.get("arrived"):
                    lines.append(f"Nach {int(res['minutes'])} Minuten ({res['distance_m'] / 1000.0:.1f} km) "
                                 f"bist du am Ziel.")
                elif res.get("died"):
                    lines.append("Du schaffst es nicht bis ans Ziel.")
        elif res.get("reason"):
            lines.append(f"Das geht nicht: {res['reason']}")
        for e in res.get("events", []):
            g._event("travel", e["text"], at_min=e["at_min"], lat=e["lat"], lon=e["lon"])
        if not sim.alive:
            lines.append("Du bist gestorben.")
        for ln in [x for x in lines if x]:
            g.say(ln)
        rec = {"kind": "turn", "turn": g.turn, "t": t0, "day": int(t0 // 1440), "input": f"[fahren {kind}]",
               "input_kind": "drive", "understanding": "Fahren", "plan": [], "gaps": [], "ambiguous": None,
               "invalid": [], "proposals": [], "latency_s": 0.0, "cost_usd": 0.0, "llm_error": None,
               "status": "ok" if res.get("ok") else "rejected", "minutes": round(sim.t - t0, 1),
               "t_end": sim.t, "calls": [], "rejections": [], "narration": "\n".join(lines),
               "facts": lines, "alive": sim.alive}
        g._log(rec)
    turn = g._run_turn(body)
    return turn, box["res"]


def register(app, holder, need, persist):
    """Routen unter ``/api/drive`` (Aufruf aus ``server.create_app``)."""

    def reply(s, kind, turn, res, move=False):
        if move and (res.get("arrived") or res.get("stuck")):
            a = res["arrival"]
            sim = s.sim
            s.node = sim.pos
            s.cell, s.tile = a["cell"], (a["tile"][0], a["tile"][1])
            s.frame, s.level = None, 0
            s.world_tick()
        elif move and res.get("died"):
            s._resync_tile()
        out = {"ok": bool(res.get("ok")), "reason": res.get("reason"), "narration": turn.narration or None,
               "events": turn.events, "result": {k: v for k, v in res.items() if k != "events"},
               "drive": full_status(s), "state": s.state()}
        for k in ("arrived", "stuck", "died", "minutes", "travel_events"):
            if k in res:
                out[k] = res[k]
        out["travel_events"] = res.get("events", [])
        return persist(s, out)

    def guard(fn):
        try:
            return fn()
        except DR.DriveError as e:
            raise HTTPException(e.status, str(e))
        except Exception as e:  # noqa: BLE001
            from . import travel as TR
            if isinstance(e, TR.TravelError):
                raise HTTPException(e.status, str(e))
            raise

    @app.get("/api/drive")
    def drive_status(vehicle: str | None = None):
        s = need()
        with s.lock:
            return guard(lambda: full_status(s, vehicle))

    @app.post("/api/drive/plan")
    def drive_plan(req: DriveReq):
        s = need()
        with s.lock:
            return guard(lambda: DR.plan(s.sim, _spec(req), req.mode, player_m(s)))

    def simple(kind, fn_name, with_vehicle=False):
        def handler(req: DriveReq):
            s = need()
            with s.lock:
                def run():
                    sim = s.sim
                    vid = req.vehicle or DR.D(sim)["vehicle"]
                    if not vid:
                        raise DR.DriveError("Kein Fahrzeug angegeben")
                    fn = getattr(DR, fn_name)
                    at = player_m(s)
                    if kind == "refuel":
                        return _act(s, kind, lambda: fn(sim, vid, req.source or "canister", at))
                    if kind == "unstick":
                        return _act(s, kind, lambda: fn(sim, vid))
                    return _act(s, kind, lambda: fn(sim, vid, at))
                turn, res = guard(run)
                return reply(s, kind, turn, res)
        return handler

    app.post("/api/drive/enter")(simple("enter", "enter"))
    app.post("/api/drive/breakin")(simple("breakin", "break_in"))
    app.post("/api/drive/hotwire")(simple("hotwire", "hotwire"))
    app.post("/api/drive/jump")(simple("jump", "jump_start"))
    app.post("/api/drive/refuel")(simple("refuel", "refuel"))
    app.post("/api/drive/unstick")(simple("unstick", "unstick"))

    @app.get("/api/drive/chargers")
    def drive_chargers():
        s = need()
        with s.lock:
            if s.sim.world.cells is None:
                return {"chargers": []}
            return guard(lambda: CH.status(s.sim, player_m(s)))

    @app.post("/api/drive/charge")
    def drive_charge(req: DriveReq):
        s = need()
        with s.lock:
            def run():
                sim = s.sim
                if sim.world.cells is None:
                    raise DR.DriveError("Fahren gibt es nur in der Hex-Welt (Server mit --cells)", 409)
                at = player_m(s)
                if req.charger:
                    c = CH.find(sim, req.charger)
                else:
                    near = CH.near(sim, at)
                    c = near[0][0] if near else None
                if c is None:
                    raise DR.DriveError("Kein Ladepunkt in der Nähe" if not req.charger
                                        else f"Unbekannter Ladepunkt {req.charger}", 404)
                vid = req.vehicle or CH.pick_vehicle(sim, c)
                if not vid:
                    raise DR.DriveError("Kein E-Auto am Ladepunkt")
                to = 1.0 if req.to is None else req.to
                return _act(s, "charge", lambda: CH.charge(sim, vid, c["id"], to, CH.MAX_MIN, at))
            turn, res = guard(run)
            return reply(s, "charge", turn, res)

    @app.post("/api/drive/leave")
    def drive_leave():
        s = need()
        with s.lock:
            turn, res = guard(lambda: _act(s, "leave", lambda: DR.leave(s.sim)))
            return reply(s, "leave", turn, res)

    @app.post("/api/drive/go")
    def drive_go(req: DriveReq):
        s = need()
        if req.mode not in DR.MODES:
            raise HTTPException(400, "mode: road | offroad | mixed")
        with s.lock:
            if s.sim.world.cells is None:
                return {"ok": False, "available": False,
                        "reason": "Fahren gibt es nur in der Hex-Welt (Server mit --cells)",
                        "narration": None, "events": [], "state": s.state()}
            turn, res = guard(lambda: _act(s, "go", lambda: DR.go(s.sim, _spec(req), req.mode, player_m(s))))
            return reply(s, "go", turn, res, move=True)
