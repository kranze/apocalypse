"""Automatischer Testspieler (#79): eine Claude-Haiku-Instanz spielt das Haus-Sim.

    python -m proto.housesim.llm_player --inproc --seed 42 --style neugierig --max-days 1 \
        --narrate template --backend claude --max-cost 0.30
    python -m proto.housesim.llm_player --url http://127.0.0.1:8163 --seed 42 --style sammler

Haiku ist nur ein weiterer Spieler (Eisernes Prinzip): Es schickt Freitext, waehlt angebotene
Optionen oder bedient das Handy; alles laeuft durch Uebersetzer und Sim-Kern (``server.Session``
bzw. dieselben HTTP-Endpunkte wie der Browser-Client). Kein schreibender Zugriff auf Sim-Interna;
die wenigen lesenden Zugriffe (Todesursache, Kosten, Diagnose-Log) dienen nur der Auswertung.
LLM-Aufrufe nur ueber ``app.llm.player``. Der API-Key wird nie gelesen oder ausgegeben.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "runs" / "llm_player"

STYLES = {
    "vorsichtig": "Du gehst sehr vorsichtig vor: erst Wasser, Essen und Schlaf sichern, nichts "
                  "Riskantes (kein Aufbrechen, keine unbekannten Orte), lieber im Haus bleiben.",
    "neugierig": "Du bist neugierig: du durchsuchst Räume und Behälter systematisch, schaust in "
                 "den Keller und in die Nachbarschaft und probierst Dinge aus, um die Lage zu verstehen.",
    "sozial": "Du suchst Überlebende: du nutzt das Handy (Nachrichten lesen, anrufen, Social lesen und "
              "posten, News), rufst Familie an und versuchst Kontakt zu anderen Menschen zu bekommen.",
    "sammler": "Du sammelst Vorräte und nützliche Gegenstände (Essen, Wasser, Werkzeug, Kleidung, "
               "Medikamente) und trägst so viel zusammen, wie du sinnvoll tragen kannst.",
    "chaotisch": "Du testest Grenzen: ungewöhnliche, kreative und absurde Freitexte (Dinge "
                 "kombinieren, Unmögliches versuchen, Mehrschritt-Pläne, Gegenstände zweckentfremden). "
                 "Notiere im reason, was du erwartest.",
}

SYSTEM_BASE = (
    "Du spielst ein nüchternes Überlebens-Textspiel als die Hauptfigur (Du-Rolle, Deutsch). Ein "
    "Virus hat fast alle Menschen getötet; du bist in deinem Haus aufgewacht und musst die erste "
    "Woche überleben. Du bist ein automatischer Testspieler: dein Ziel ist, das Spiel wie ein Mensch "
    "zu spielen und dabei Fehler und Lücken sichtbar zu machen.\n\n"
    "Jeder Zug: rufe GENAU EIN MAL das Werkzeug play_turn auf, mit genau EINER der drei Aktionen:\n"
    "- option_id: eine der angebotenen Optionen (exakt die ID aus der Liste),\n"
    "- freetext: eine eigene Handlung in einem Satz in der Ich-Form (z. B. 'Ich schaue in den "
    "Kühlschrank'), wenn keine Option passt,\n"
    "- phone: {app, action, params} für das Handy (Apps: messages, calls, social, news, settings; "
    "z. B. messages.read, calls.dial mit contact, social.read, social.post mit text+channels, "
    "news.read, settings.charge mit minutes).\n"
    "Dazu ein kurzes reason (ein Satz, nur fürs Testlog). Jede Aktion kostet Spielzeit. Du kannst "
    "nur Dinge nutzen, die du hast oder siehst; erfinde keine Gegenstände. Wiederhole keine "
    "Handlung, die gerade abgelehnt wurde; probiere etwas anderes.\n\nSPIELSTIL: "
)

TOOL = {
    "name": "play_turn",
    "description": "Führe genau eine Aktion aus (option_id ODER freetext ODER phone).",
    "input_schema": {
        "type": "object",
        "properties": {
            "reason": {"type": "string", "description": "Ein Satz Begründung (nur Testlog)"},
            "option_id": {"type": "string", "description": "ID einer angebotenen Option"},
            "freetext": {"type": "string", "description": "Eigene Handlung, Ich-Form, ein Satz"},
            "phone": {
                "type": "object",
                "properties": {"app": {"type": "string"}, "action": {"type": "string"},
                               "params": {"type": "object"}},
                "required": ["app", "action"],
            },
        },
        "required": ["reason"],
    },
}

GAP_MARK = "Das kannst du hier noch nicht"
CLARIFY_MARK = "nicht als Handlung verstanden"
HISTORY_N = 6
MAX_OPTION_LINES = 40


# ------------------------------------------------------------------ Umgebungen
class _Err(Exception):
    pass


class InprocEnv:
    """In-process ueber ``server.Session`` (Game + Layout + Interact + Handy), ohne HTTP."""
    mode = "inproc"

    def __init__(self, seed, profile, backend, narrate, log_dir, prices):
        from . import server as S
        from . import interact as IA
        from . import phone as PHONE
        self.S, self.IA, self.PHONE = S, IA, PHONE
        self.seed = seed
        self.s = S.Session(seed, profile, backend, narrate, log_dir)
        p = self.s.game.planner
        pi, po = prices
        if hasattr(p, "PRICE_IN"):          # Uebersetzer/Erzaehler: konfigurierbare Preise
            f = pi / 2.0                    # Cache-Preise im selben Verhaeltnis wie im Standard
            p.PRICE_IN, p.PRICE_OUT = pi, po
            p.PRICE_CACHE_READ, p.PRICE_CACHE_WRITE = 0.10 * f, 2.5 * f
        self.intro = S.GUI_INTRO
        self.log_path = self.s.game.log_path

    def state(self):
        return self.s.state()

    def objects(self):
        return {"objects": self.IA.targets(self.s)}

    def options(self, ref):
        try:
            return self.IA.options(self.s, (ref["kind"], ref["id"]), None)
        except self.IA.InteractError as e:
            raise _Err(str(e))

    def act(self, text):
        return self.s.act(text)

    def do(self, option_id):
        try:
            return self.s.interact_do(option_id)
        except self.IA.InteractError as e:
            raise _Err(str(e))

    def phone(self):
        return self.PHONE.view(self.s)

    def phone_open(self, app):
        try:
            return self.PHONE.content(self.s, app)
        except self.PHONE.PhoneError as e:
            raise _Err(str(e))

    def phone_action(self, app, action, params):
        try:
            return self.PHONE.act(self.s, app, action, params)
        except self.PHONE.PhoneError as e:
            raise _Err(str(e))

    def game_cost(self):
        return float(self.s.game.cost)

    def cause(self):
        sim = self.s.sim
        return None if sim.alive else (sim.cause or "?")

    def last_rec(self):
        return last_turn_rec(self.log_path)


class HttpEnv:
    """Gegen einen laufenden Server (dieselben Endpunkte wie der Browser-Client)."""
    mode = "url"

    def __init__(self, url, seed, answers):
        import httpx
        self.c = httpx.Client(base_url=url.rstrip("/"), timeout=180.0)
        self.seed, self.answers = seed, answers
        self.log_path = None
        r = self._post("/api/new", {"seed": seed, "answers": answers})
        self.intro = r.get("narration") or ""

    def _req(self, method, path, body=None):
        r = self.c.request(method, path, json=body)
        try:
            d = r.json()
        except ValueError:
            d = {"error": r.text[:200]}
        if r.status_code >= 400:
            raise _Err(f"HTTP {r.status_code}: {d.get('error', d)}")
        return d

    def _post(self, path, body):
        return self._req("POST", path, body)

    def state(self):
        return self._req("GET", "/api/state")

    def objects(self):
        return self._req("GET", "/api/objects")

    def options(self, ref):
        return self._post("/api/interact/options", {"ref": ref, "with_item": None})

    def act(self, text):
        return self._post("/api/act", {"text": text})

    def do(self, option_id):
        return self._post("/api/interact/do", {"option_id": option_id})

    def phone(self):
        return self._req("GET", "/api/phone")

    def phone_open(self, app):
        return self._post("/api/phone/open", {"app": app}).get("content")

    def phone_action(self, app, action, params):
        return self._post("/api/phone/action", {"app": app, "action": action, "params": params})

    def game_cost(self):
        return 0.0                      # Server-Kosten (Uebersetzer/Erzaehler) sind von aussen unsichtbar

    def cause(self):
        return None

    def last_rec(self):
        return None


def last_turn_rec(path):
    """Letzter ``kind: turn``-Satz des Diagnose-Logs (nur Lesen)."""
    try:
        for ln in reversed(Path(path).read_text(encoding="utf-8").splitlines()):
            if '"kind": "turn"' in ln:
                return json.loads(ln)
    except (OSError, ValueError):
        pass
    return None


# ------------------------------------------------------------------ Spieler
class StubPlayer:
    """Deterministischer Spieler ohne API (Tests): wechselt Optionen, Freitext und Handy."""
    name = "stub"

    def __init__(self, script=None, cost=0.001):
        self.script, self.cost, self.i = script, cost, 0

    def choose(self, system, user, tool, ctx):
        i, self.i = self.i, self.i + 1
        meta = {"in_tok": 100, "out_tok": 20, "cost_usd": self.cost, "latency_s": 0.0, "error": None}
        if self.script:
            return self.script[i % len(self.script)], meta
        opts = ctx.get("options") or []
        if i % 7 == 3:
            return {"reason": "Handy prüfen", "phone": {"app": "messages", "action": "read"}}, meta
        if i % 5 == 4 or not opts:
            return {"reason": "eigene Idee", "freetext": "Ich trinke ein Glas Wasser."}, meta
        return {"reason": "Option", "option_id": opts[i % len(opts)]["option_id"]}, meta


class HaikuChooser:
    name = "haiku"

    def __init__(self, model=None, price_in=1.0, price_out=5.0, client=None):
        from app.llm import player as LP
        self.p = LP.HaikuPlayer(model or LP.HAIKU_MODEL, client, price_in, price_out)
        self.model = self.p.model

    def choose(self, system, user, tool, ctx):
        raw, meta = self.p.decide(system, user, tool)
        if raw is None and not meta.get("error"):
            meta["error"] = "kein Werkzeugaufruf"
        return raw, meta


# ------------------------------------------------------------------ Prompt
def _status_text(st):
    s = st["status"]
    parts = [f"{k}: {s[k]['label']}" for k in ("hunger", "thirst", "fatigue", "mood", "health")]
    if s.get("illness"):
        parts.append("krank: " + s["illness"])
    parts.append(f"Last {s['load_kg']}/{s['capacity_kg']} kg")
    parts.append("Strom " + ("an" if s["power"] else "AUS") + ", Wasser "
                 + ("an" if s["water"] else "AUS") + f", innen {s['indoor_temp_c']} °C")
    return "; ".join(parts)


def _phone_text(ph):
    if not ph or ph.get("battery_pct") is None:
        return "kein Handy"
    net = (ph.get("network") or {}).get("label", "?")
    un = ph.get("unread") or {}
    t = f"Akku {ph['battery_pct']}%, {net}"
    if un.get("messages") or un.get("social"):
        t += f", ungelesen: {un.get('messages', 0)} Nachrichten, {un.get('social', 0)} Social"
    if not ph.get("available"):
        t += f" (nicht nutzbar: {ph.get('reason')})"
    return t


def collect_options(env, objs):
    """Verfuegbare Optionen der klickbaren Ziele (hier zuerst), gekappt. -> (Zeilen, Optionsliste)."""
    here = [o for o in objs if o.get("here")]
    there = [o for o in objs if not o.get("here")]
    lines, flat = [], []
    for o in here + there:
        if len(flat) >= MAX_OPTION_LINES:
            break
        try:
            d = env.options(o["ref"])
        except _Err:
            continue
        av = [x for x in d.get("options", []) if x.get("available")]
        if not av:
            continue
        loc = "hier" if o.get("here") else o.get("node_name", "?")
        lines.append(f"[{o['name']} ({loc}, {o.get('state') or '-'})]")
        for x in av[:6]:
            if len(flat) >= MAX_OPTION_LINES:
                break
            flat.append(x)
            lines.append(f"  {x['option_id']} | {x['label']} | {x.get('minutes', 0):.0f} min")
    return lines, flat


def build_prompt(st, ph, narr, opt_lines, history, objs):
    t = st["time"]
    inv = ", ".join(f"{i['item']} x{i['qty']}" for i in st["inventory"]) or "nichts"
    prof = st.get("profile") or {}
    elsewhere = [f"{o['name']} ({o.get('node_name', '?')})" for o in objs if not o.get("here")][:12]
    parts = [
        f"TAG {t['day']} {t['clock']} | Ort: {st['player']['node_name']} | Du bist "
        f"{prof.get('name', '?')}, {prof.get('age', '?')}, {prof.get('beruf', '?')}",
        "STATUS: " + _status_text(st),
        "INVENTAR: " + inv,
        "HANDY: " + _phone_text(ph),
    ]
    if st.get("corpses"):
        parts.append("BEKANNTE TOTE: " + ", ".join(
            f"{c.get('name') or 'unbekannt'} ({c['stage_name']}"
            f"{', zugedeckt' if c['covered'] else ''})" for c in st["corpses"]))
    pets = [f"{p.get('name') or p['species']}{' (folgt dir)' if p.get('following') else ''}"
            for p in st.get("pets", []) if p.get("alive")]
    if pets:
        parts.append("TIERE: " + ", ".join(pets))
    if history:
        parts.append("DEINE LETZTEN ZÜGE:\n" + "\n".join(history[-HISTORY_N:]))
    if st.get("log_tail"):
        parts.append("LETZTE EREIGNISSE:\n" + "\n".join(st["log_tail"][-5:]))
    parts.append("LETZTE ERZÄHLUNG: " + (narr or "-")[:700])
    if elsewhere:
        parts.append("WEITERE ZIELE (anderer Ort): " + "; ".join(elsewhere))
    parts.append("OPTIONEN (option_id | Beschreibung | Dauer):\n"
                 + ("\n".join(opt_lines) if opt_lines else "(keine – nutze freetext oder phone)"))
    parts.append("Rufe jetzt play_turn auf.")
    return "\n\n".join(parts)


# ------------------------------------------------------------------ Lauf
class Run:
    def __init__(self, env, chooser, style, seed, max_days=7.0, max_turns=300, max_cost=1.0,
                 log=print):
        self.env, self.chooser, self.style, self.seed = env, chooser, style, seed
        self.max_days, self.max_turns, self.max_cost, self.log = max_days, max_turns, max_cost, log
        self.system = SYSTEM_BASE + STYLES[style]
        self.turns, self.errors, self.history = [], [], []
        self.player_cost = 0.0
        self.tok_in = self.tok_out = 0
        self.counts = Counter()
        self.reasons, self.gaps = Counter(), Counter()
        self.max_turn_cost = 0.0
        self.stopped = None

    def total_cost(self):
        return self.player_cost + self.env.game_cost()

    # -- ein Zug
    def step(self, n, st, narr):
        env = self.env
        try:
            ph = env.phone()
        except Exception:
            ph = None
        objs = []
        try:
            objs = env.objects()["objects"]
        except Exception as e:
            self.errors.append({"turn": n, "where": "objects", "error": f"{type(e).__name__}: {e}"})
        lines, flat = collect_options(env, objs)
        user = build_prompt(st, ph, narr, lines, self.history, objs)
        raw, meta = self.chooser.choose(self.system, user, TOOL,
                                        {"options": flat, "turn": n, "state": st})
        self.player_cost += meta.get("cost_usd", 0.0)
        self.tok_in += meta.get("in_tok", 0)
        self.tok_out += meta.get("out_tok", 0)
        rec = {"turn": n, "day": st["time"]["day"], "clock": st["time"]["clock"],
               "node": st["player"]["node_name"], "player_cost": round(meta.get("cost_usd", 0.0), 5),
               "in_tok": meta.get("in_tok", 0), "out_tok": meta.get("out_tok", 0),
               "prompt_chars": len(user)}
        if meta.get("error") or not isinstance(raw, dict):
            rec.update(kind="skip", error=meta.get("error") or "keine Antwort")
            self.errors.append({"turn": n, "where": "player", "error": rec["error"]})
            self.counts["player_errors"] += 1
            return rec, narr, st
        rec["reason"] = str(raw.get("reason", ""))[:200]
        given = [k for k in ("option_id", "phone", "freetext") if raw.get(k)]
        if len(given) > 1:
            self.counts["multi_action"] += 1
        try:
            if "option_id" in given:
                res = self._do(rec, str(raw["option_id"]), flat)
            elif "phone" in given and isinstance(raw["phone"], dict):
                res = self._phone(rec, raw["phone"])
            elif "freetext" in given:
                res = self._act(rec, str(raw["freetext"])[:300])
            else:
                rec.update(kind="skip", error="leere Aktion")
                self.counts["empty_action"] += 1
                return rec, narr, st
        except _Err as e:
            rec.update(ok=False, rejected=True, reject_reason=str(e)[:200])
            self.counts["invalid_calls"] += 1
            self.history.append(f"- (ungültig) {rec.get('input', '?')}: {e}"[:200])
            return rec, narr, st
        except Exception as e:     # Sim-Kern-/Server-Fehler (u. a. Bilanz-Verstoss)
            kind = type(e).__name__
            rec.update(ok=False, kind="exception", error=f"{kind}: {str(e)[:300]}")
            self.errors.append({"turn": n, "where": "sim", "error": rec["error"],
                                "input": rec.get("input")})
            self.counts["ledger_violations" if "Ledger" in kind or "Bilanz" in str(e)
                        else "exceptions"] += 1
            self.history.append(f"- FEHLER bei {rec.get('input', '?')}")
            return rec, narr, st
        new_narr = res.get("narration") or ""
        st2 = res.get("state") or env.state()
        rec["narration"] = new_narr[:400]
        verdict = "abgelehnt: " + rec.get("reject_reason", "") if rec.get("rejected") else "ok"
        self.history.append(f"- {rec['clock']} {rec['input']} -> {verdict} | {new_narr[:140]}")
        return rec, new_narr, st2

    def _classify(self, rec, narr):
        if GAP_MARK in (narr or ""):
            rec["gap"] = True
        if CLARIFY_MARK in (narr or ""):
            rec["clarify"] = True

    def _act(self, rec, text):
        rec.update(kind="freetext", input=text)
        res = self.env.act(text)
        narr = res.get("narration") or ""
        tr = self.env.last_rec()
        rejected = False
        if tr is not None:
            rej = tr.get("rejections") or []
            rejected = bool(rej) or tr.get("status") in ("clarify", "cancelled") \
                or any(not p.get("ok") for p in tr.get("proposals") or [])
            if rej:
                rec["reject_reason"] = str(rej[0].get("reason"))[:200]
            for g in tr.get("gaps") or []:
                rec["gap"] = True
                self.gaps[str(g.get("wish"))[:120]] += 1
            rec["minutes"] = tr.get("minutes")
            rec["status"] = tr.get("status")
            if tr.get("llm_error"):
                self.errors.append({"turn": rec["turn"], "where": "translator",
                                    "error": str(tr["llm_error"])[:200]})
        self._classify(rec, narr)
        if rec.get("clarify"):
            rejected = True
            rec.setdefault("reject_reason", "Rückfrage: nicht als Handlung verstanden")
        elif tr is None and "Das geht nicht" in narr:
            rejected = True
        if rejected and not rec.get("reject_reason"):
            rec["reject_reason"] = narr[:160] or "?"
        rec["rejected"], rec["ok"] = rejected, not rejected
        if rejected:
            self.reasons[rec["reject_reason"][:120]] += 1
        self.counts["freetext"] += 1
        self.counts["freetext_rejected"] += int(rejected)
        return res

    def _do(self, rec, option_id, flat):
        rec.update(kind="option", input=option_id)
        label = next((x["label"] for x in flat if x["option_id"] == option_id), None)
        if label:
            rec["input"] = f"{option_id} ({label})"
        res = self.env.do(option_id)
        ok = bool(res.get("ok"))
        rec["ok"], rec["rejected"] = ok, not ok
        if not ok:
            rec["reject_reason"] = str(res.get("reason") or "")[:200]
            self.reasons[rec["reject_reason"][:120] or "?"] += 1
            self.counts["options_rejected"] += 1
        self.counts["options"] += 1
        self._classify(rec, res.get("narration") or "")
        return res

    def _phone(self, rec, ph):
        app, action = str(ph.get("app", "")), str(ph.get("action", ""))
        params = ph.get("params") if isinstance(ph.get("params"), dict) else {}
        rec.update(kind="phone", input=f"{app}.{action} {json.dumps(params, ensure_ascii=False)}"[:200])
        res = self.env.phone_action(app, action, params)
        ok = bool(res.get("ok"))
        rec["ok"], rec["rejected"] = ok, not ok
        rec["minutes"] = res.get("minutes")
        if not ok:
            rec["reject_reason"] = str(res.get("reason") or "")[:200]
            self.reasons[rec["reject_reason"][:120] or "?"] += 1
            self.counts["phone_rejected"] += 1
        self.counts["phone"] += 1
        return res

    # -- Schleife
    def run(self):
        env = self.env
        st = env.state()
        narr = env.intro
        n = consec = 0
        t_start = time.time()
        while True:
            if st.get("ended") or not st["player"]["alive"]:
                self.stopped = "tod" if not st["player"]["alive"] else str(st.get("ended"))
                break
            if st["time"]["minutes"] / 1440.0 >= self.max_days:
                self.stopped = "spielzeit"
                break
            if n >= self.max_turns:
                self.stopped = "zuglimit"
                break
            if self.total_cost() + self.max_turn_cost >= self.max_cost:
                self.stopped = "kosten"
                break
            if consec >= 5:
                self.stopped = "fehler"
                break
            n += 1
            c0 = self.total_cost()
            rec, narr, st = self.step(n, st, narr)
            rec["cost_total"] = round(self.total_cost(), 4)
            self.max_turn_cost = max(self.max_turn_cost, self.total_cost() - c0)
            consec = consec + 1 if rec.get("kind") in ("exception", "skip") else 0
            self.turns.append(rec)
            self.log(f"[{n:3d}] T{rec['day']} {rec['clock']} {rec.get('kind', '?'):9s} "
                     f"{'OK  ' if rec.get('ok') else 'NEIN'} {str(rec.get('input', rec.get('error')))[:70]}"
                     f"  ${rec['cost_total']:.3f}")
            if getattr(self, "watch", False):           # --watch: lesbarer Verlauf zum Mitlesen
                if rec.get("reason"):
                    self.log(f"      Haiku denkt: {rec['reason']}")
                if rec.get("narration"):
                    self.log("      " + str(rec["narration"]).replace("\n", "\n      ")[:900])
                self.log("")
        return self.summary(st, time.time() - t_start)

    def summary(self, st, wall):
        env, c = self.env, self.counts
        contacts = posts = 0
        try:
            contacts = len((env.phone_open("calls") or {}).get("calls") or [])
            posts = len((env.phone_open("social") or {}).get("my_posts") or [])
        except Exception:
            pass
        ft = c["freetext"]
        return {
            "run": {"seed": self.seed, "style": self.style, "mode": env.mode,
                    "player": getattr(self.chooser, "name", "?"),
                    "model": getattr(self.chooser, "model", None),
                    "started": datetime.now().isoformat(timespec="seconds"),
                    "wall_s": round(wall, 1),
                    "diagnose_log": str(env.log_path) if env.log_path else None},
            "outcome": {"stopped": self.stopped, "alive": bool(st["player"]["alive"]),
                        "ended": st.get("ended"), "cause": env.cause(),
                        "turns": len(self.turns), "day": st["time"]["day"],
                        "clock": st["time"]["clock"], "game_minutes": st["time"]["minutes"]},
            "metrics": {"freetext_turns": ft, "freetext_rejected": c["freetext_rejected"],
                        "freetext_reject_rate": round(c["freetext_rejected"] / ft, 3) if ft else None,
                        "option_turns": c["options"], "options_rejected": c["options_rejected"],
                        "phone_turns": c["phone"], "phone_rejected": c["phone_rejected"],
                        "invalid_calls": c["invalid_calls"], "multi_action": c["multi_action"],
                        "gaps": sum(self.gaps.values()) or sum(1 for t in self.turns if t.get("gap")),
                        "exceptions": c["exceptions"], "ledger_violations": c["ledger_violations"],
                        "player_errors": c["player_errors"],
                        "corpses_discovered": len(st.get("corpses") or []),
                        "pets_met": sum(1 for p in st.get("pets", []) if not p.get("heard")),
                        "pets_following": sum(1 for p in st.get("pets", []) if p.get("following")),
                        "survivor_contacts": contacts, "posts": posts},
            "cost": {"player_usd": round(self.player_cost, 4),
                     "game_usd": round(env.game_cost(), 4), "total_usd": round(self.total_cost(), 4),
                     "max_usd": self.max_cost, "in_tok": self.tok_in, "out_tok": self.tok_out},
            "top_reject_reasons": self.reasons.most_common(10),
            "top_gaps": self.gaps.most_common(10),
            "errors": self.errors,
            "turns": self.turns,
        }


def write_result(data, out_dir=RUNS):
    d = Path(out_dir)
    d.mkdir(parents=True, exist_ok=True)
    r = data["run"]
    base = f"{datetime.now().strftime('%Y-%m-%d_%H%M%S')}_{r['seed']}_{r['style']}"
    p, n = d / f"{base}.json", 1
    while p.exists():
        n += 1
        p = d / f"{base}_{n}.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return p


def _profile(arg, seed, inproc):
    from . import profile as PROF
    if arg in (None, "random"):
        return PROF.random_profile(seed) if inproc else None
    d = json.loads(Path(arg).read_text(encoding="utf-8"))
    return PROF.Profile.from_dict(d) if inproc else d


def play_one(seed, style, a, chooser=None, log=print):
    """Ein Lauf. ``chooser`` None = Haiku. Rueckgabe: (Ergebnis-dict, Pfad)."""
    if chooser is None:
        chooser = HaikuChooser(a.model, a.price_in, a.price_out)
    if a.inproc:
        env = InprocEnv(seed, _profile(a.profile, seed, True), a.backend, a.narrate, a.log_dir,
                        (a.sonnet_price_in, a.sonnet_price_out))
    else:
        env = HttpEnv(a.url, seed, _profile(a.profile, seed, False))
    run = Run(env, chooser, style, seed, a.max_days, a.max_turns, a.max_cost, log)
    run.watch = getattr(a, "watch", False)
    data = run.run()
    return data, write_result(data, a.out_dir)


def build_parser():
    ap = argparse.ArgumentParser(description="Haiku spielt das Haus-Sim (Testspieler, #79)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--url", help="laufender Server, z. B. http://127.0.0.1:8160")
    g.add_argument("--inproc", action="store_true", help="in-process ueber server.Session")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--watch", action="store_true", help="Begruendung und Erzaehlung je Zug mit ausgeben")
    ap.add_argument("--seeds", help="Liste, z. B. 1,2,3 (mehrere Laeufe nacheinander)")
    ap.add_argument("--style", choices=sorted(STYLES), default="neugierig")
    ap.add_argument("--profile", default="random",
                    help="random | JSON-Datei (inproc: Profil, url: Antworten)")
    ap.add_argument("--backend", choices=("stub", "claude", "channel"), default="claude",
                    help="Uebersetzer (nur --inproc; bei --url bestimmt der Server)")
    ap.add_argument("--narrate", choices=("template", "llm"), default="template")
    ap.add_argument("--max-days", type=float, default=7.0)
    ap.add_argument("--max-turns", type=int, default=400)
    ap.add_argument("--max-cost", type=float, default=1.0,
                    help="USD je Lauf (Spieler + Uebersetzer/Erzaehler)")
    ap.add_argument("--model", default=None, help="Standard: app.llm.player.HAIKU_MODEL")
    ap.add_argument("--price-in", type=float, default=1.0)
    ap.add_argument("--price-out", type=float, default=5.0)
    ap.add_argument("--sonnet-price-in", type=float, default=3.0)
    ap.add_argument("--sonnet-price-out", type=float, default=15.0)
    ap.add_argument("--out-dir", default=str(RUNS))
    ap.add_argument("--log-dir", default=None, help="Diagnose-Log-Verzeichnis (Standard: sessions/)")
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    if a.log_dir is None:
        from .play import SESSIONS
        a.log_dir = str(SESSIONS)
    seeds = [int(x) for x in a.seeds.split(",")] if a.seeds else [a.seed]
    for seed in seeds:
        data, path = play_one(seed, a.style, a)
        o, m, c = data["outcome"], data["metrics"], data["cost"]
        print(f"Lauf seed={seed} stil={a.style}: Abbruch={o['stopped']} Züge={o['turns']} "
              f"Tag {o['day']} {o['clock']} lebt={o['alive']} Freitext-Ablehnung="
              f"{m['freetext_reject_rate']} Lücken={m['gaps']} Fehler={len(data['errors'])} "
              f"Kosten=${c['total_usd']:.3f}")
        print(f"Ergebnis: {path}")
        if data["run"]["diagnose_log"]:
            print(f"Diagnose-Log: {data['run']['diagnose_log']}")
    return 0


if __name__ == "__main__":
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(encoding="utf-8")
        except Exception:
            pass
    sys.exit(main())
