"""Wirkungs-Vokabular (#60) - Ebene 2: Wirkungen sind CODE.

Eine Aktion (Daten, ``actions.py``) aendert die Welt ausschliesslich ueber diese Wirkungen.
Jede Wirkung hat
    validate(params, state=None) -> None | Grund     Schema + Grenzen (immer) + Zustand (wenn state)
    apply(params, state)         -> sim.Result       fuehrt NUR ueber Sim-Kernfunktionen aus
    describe(result, state)      -> [Satz]           Faktensaetze, nur aus dem Ergebnis

Grenzen (Max-Zeit, Max-Masse, erlaubte Zustaende ...) stehen HIER im Code (``LIMITS``,
``OBJ_CLASSES``), nie in Definitionen. Neue Wirkungs-ARTEN sind ein Mod zwischen Sitzungen, kein
Laufzeit-Vorschlag. Erhaltung: transform darf Masse/Energie/Wasser/Heilwert nie vermehren und
nur Katalog-Gegenstaende ausgeben; kein Pfad erzeugt Gegenstaende aus dem Nichts; Information
kommt nur aus ``sources.SOURCES``. Nach jeder Aktion laeuft ``sim.audit()`` (im Sim-Kern).

Die alten Grundbausteine (move/open/take/drop/force/consume/wait/sleep) bleiben als Sim-API fuer
Bots; ``apply_primitive`` bildet sie auf die Wirkungen ab (travel/open/move_item/breach/consume/
time/sleep) - der Executor des Spiels laeuft darueber.
"""
from __future__ import annotations

import re

from . import items as IT
from . import sources as SRC
from . import water as WATERQ
from . import windows as WIN
from .names import HUNGER, SLEEPY, THIRST, de, de_text, stage
from .sim import Result
from .world import LOCKS

# ------------------------------------------------------------------ Grenzen (im Code)
LIMITS = {
    "time_max": 240,            # Minuten je time-Wirkung
    "wait_max": 1440,           # nur Bot-/Primitiv-Weg (sim.wait)
    "move_qty": 50,
    "transform_qty": 20, "transform_lines": 6,
    "consume_qty": 6,
    "charge_min": 10, "charge_max": 240,
    "mood_delta": 0.2,
    "drain_cap": {"phone_battery": 0.5, "hunger": 0.2, "thirst": 0.2, "sleep": 0.3},
    "risk_cap": {"noise": 10.0, "injury": 0.5},
}
OBJ_CLASSES = {
    "door": ("offen", "zu", "verschlossen", "kaputt", "verbarrikadiert"),
    "corpse": ("unberuehrt", "zugedeckt"),
    "window": ("offen", "zu", "verhangen"),
    "pet": (),                       # Tiere (#70): Zustand nur durch den Sim-Kern, nie per set_state
    "wasserstelle": (),              # Wasserquellen (#85): Qualitaet/Verfuegbarkeit nur im Sim-Kern
}
WINDOW_OPS = ("look", "open", "close", "smash", "climb", "barricade", "clear")
TOOL_AFFORDANCES = ("force", "stove", "cover", "contain_liquid", "dig")
CONSERVED = ("kcal", "water", "heal", "force", "cap", "stove", "gas")   # Summe Out <= In
ID_RE = re.compile(r"^[A-Za-z0-9_:|.\-]{1,48}$")


def is_ref(v):
    return isinstance(v, str) and v.startswith("$")


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


# ------------------------------------------------------------------ Basisklasse
class Effect:
    name = ""
    doc = ""
    params = {}      # name -> dict(t=int|num|enum|item|str|items|bool, lo, hi, values, req)

    # -- statische Pruefung (Schema + Grenzen); decl = Parameter-Deklarationen der Aktion
    def check(self, params, decl=None):
        if not isinstance(params, dict):
            return "params muss ein Objekt sein"
        for k in params:
            if k not in self.params:
                return f"{self.name}: unbekannter Parameter {k!r}"
        for k, spec in self.params.items():
            if k not in params:
                if spec.get("req", True):
                    return f"{self.name}: Parameter {k!r} fehlt"
                continue
            why = self._check_value(k, spec, params[k], decl)
            if why:
                return f"{self.name}.{k}: {why}"
        return None

    def _check_value(self, k, spec, v, decl):
        t = spec["t"]
        if is_ref(v):
            name = v[1:]
            d = (decl or {}).get(name)
            if d is None:
                return f"Verweis {v!r} ohne Parameter-Deklaration"
            return _check_ref(spec, d)
        if t in ("int", "num"):
            if not _num(v) or (t == "int" and int(v) != v):
                return "Zahl erwartet" + (" (ganz)" if t == "int" else "")
            if not (spec["lo"] <= v <= spec["hi"]):
                return f"{v} ausserhalb {spec['lo']}..{spec['hi']}"
        elif t == "enum":
            if v not in spec["values"]:
                return f"{v!r} nicht erlaubt (erlaubt: {', '.join(map(str, spec['values']))})"
        elif t == "bool":
            if not isinstance(v, bool):
                return "true/false erwartet"
        elif t == "item":
            if not IT.is_item(v) and not (v == "tap_water" and spec.get("tap")):
                return f"unbekannter Gegenstand {v!r} (nur Katalog)"
        elif t == "str":
            if not isinstance(v, str) or not ID_RE.match(v):
                return "ungueltige Kennung"
        elif t == "message":
            from . import survivors as SURV
            m, why = SURV.normalize_message(v)
            if m is None:
                return "; ".join(why)
        elif t == "items":
            return self._check_items(spec, v, decl)
        return None

    def _check_items(self, spec, v, decl):
        if not isinstance(v, list) or len(v) > LIMITS["transform_lines"]:
            return f"Liste mit hoechstens {LIMITS['transform_lines']} Eintraegen erwartet"
        for e in v:
            if not isinstance(e, dict) or set(e) != {"item", "qty"}:
                return "Eintraege brauchen genau item und qty"
            if is_ref(e["item"]):
                if (decl or {}).get(e["item"][1:]) is None:
                    return f"Verweis {e['item']!r} ohne Parameter-Deklaration"
            elif e["item"] not in IT.ITEMS:
                return f"unbekannter Gegenstand {e['item']!r} (nur Katalog)"
            q = e["qty"]
            if not (_num(q) and int(q) == q and 1 <= q <= LIMITS["transform_qty"]):
                return f"qty 1..{LIMITS['transform_qty']} (ganz) erwartet"
        return None

    # -- Zustandspruefung (nur wenn state gegeben)
    def check_state(self, params, state):
        return None

    def validate(self, params, state=None):
        why = self.check(params)
        if why or state is None:
            return why
        return self.check_state(params, state)

    def apply(self, params, state):
        raise NotImplementedError

    def describe(self, res, state):
        return []

    def doc_line(self):
        ps = []
        for k, s in self.params.items():
            t = s["t"]
            rng = (f"{s['lo']}..{s['hi']}" if t in ("int", "num")
                   else "|".join(map(str, s["values"])) if t == "enum" else t)
            ps.append(f"{k}{'?' if not s.get('req', True) else ''}: {rng}")
        return f"{self.name}({'; '.join(ps)}) - {self.doc}"


def _check_ref(spec, d):
    """Verweis auf einen deklarierten Aktions-Parameter: dessen Grenzen muessen in die der
    Wirkung passen (sonst koennte ein Parameter die Grenze umgehen)."""
    t, dt = spec["t"], d.get("typ")
    if t in ("int", "num"):
        if dt not in ("int", "num") or "min" not in d or "max" not in d:
            return "Parameter braucht typ int/num mit min und max"
        if not (spec["lo"] <= d["min"] <= d["max"] <= spec["hi"]):
            return (f"deklarierter Bereich {d['min']}..{d['max']} ueberschreitet "
                    f"{spec['lo']}..{spec['hi']}")
    elif t == "enum":
        if dt != "enum" or not set(d.get("werte", [])) <= set(spec["values"]):
            return "Parameter-Werte nicht in der erlaubten Menge"
    elif t == "item":
        if dt not in ("item", "enum"):
            return "Parameter muss typ item (oder enum von Gegenstaenden) sein"
        if dt == "enum" and not all(x in IT.ITEMS or (x == "tap_water" and spec.get("tap"))
                                    for x in d.get("werte", [])):
            return "Parameter-Werte sind keine Katalog-Gegenstaende"
    elif t == "str":
        if dt not in ("object", "str", "enum"):
            return "Parameter muss typ object/str/enum sein"
    elif t == "message":
        if dt != "message":
            return "Parameter muss typ message sein"
    elif t == "bool":
        return "Verweis auf bool nicht erlaubt"
    return None


def ok(minutes=0.0, **info):
    return Result(True, minutes, "", **info)


def fail(reason):
    return Result(False, 0.0, reason)


# ------------------------------------------------------------------ Wirkungen
class TimeE(Effect):
    name = "time"
    doc = "Zeit vergeht, Beduerfnisse laufen weiter"
    params = {"minutes": dict(t="num", lo=1, hi=LIMITS["time_max"]),
              "activity": dict(t="enum", values=("rest", "work", "wait"), req=False)}

    def apply(self, p, sim):
        if p.get("activity") == "wait":       # = Grundbaustein wait
            return sim.wait(p["minutes"])
        return sim.pass_time(p["minutes"], p.get("activity", "rest"))


class MoveItemE(Effect):
    name = "move_item"
    doc = "Gegenstand umlagern (Traglast, Erreichbarkeit); tap = Wasser abfuellen"
    params = {"item": dict(t="item", tap=True),
              "qty": dict(t="int", lo=1, hi=LIMITS["move_qty"]),
              "from": dict(t="enum", values=("here", "floor", "inventory", "tap")),
              "to": dict(t="enum", values=("inventory", "floor"))}

    def check(self, p, decl=None):
        why = super().check(p, decl)
        if why:
            return why
        src, dst = p["from"], p["to"]
        if (src == "inventory") != (dst == "floor"):
            return "move_item: nur here/floor/tap -> inventory oder inventory -> floor"
        if p["item"] == "tap_water" and src != "tap":
            return "move_item: tap_water nur von tap"
        if src == "tap" and not is_ref(p["item"]) and p["item"] != "tap_water":
            return "move_item: von tap nur tap_water"
        return None

    def apply(self, p, sim):
        if p["from"] == "inventory":
            return sim.drop(p["item"], p["qty"])
        if p["from"] == "tap":
            return sim.take("tap_water", p["qty"])
        return sim.take(p["item"], p["qty"], "floor" if p["from"] == "floor" else None)

    def describe(self, res, sim):
        return []


class SetStateE(Effect):
    name = "set_state"
    doc = "Objektzustand aus der erlaubten Wertemenge der Klasse (door/corpse/window)"
    params = {"object": dict(t="str"),
              "key": dict(t="enum", values=("zustand",)),
              "value": dict(t="str")}

    def check(self, p, decl=None):
        why = super().check(p, decl)
        if why:
            return why
        o, v = p["object"], p["value"]
        if not is_ref(o):
            cls = o.split(":")[0]
            if cls not in OBJ_CLASSES:
                return f"set_state: unbekannte Objektklasse {cls!r}"
            if not is_ref(v) and v not in OBJ_CLASSES[cls]:
                return (f"set_state: Zustand {v!r} fuer {cls} nicht erlaubt "
                        f"(erlaubt: {', '.join(OBJ_CLASSES[cls])})")
        elif not is_ref(v) and not any(v in vs for vs in OBJ_CLASSES.values()):
            return f"set_state: Zustand {v!r} in keiner Klasse erlaubt"
        return None

    def check_state(self, p, sim):
        o, v = p["object"], p["value"]
        cls = o.split(":")[0]
        if cls not in OBJ_CLASSES:
            return f"unbekannte Objektklasse {cls!r}"
        if v not in OBJ_CLASSES[cls]:
            return f"Zustand {v!r} fuer {cls} nicht erlaubt"
        if o not in sim.objects_here(cls):
            return f"{o} ist hier nicht"
        cur = sim.obj_get(o)
        if cur == "kaputt" and v != "kaputt":
            return "kaputt laesst sich nicht mehr aendern"
        if cls == "window" and o[7:] in sim.world.windows:     # echte Fenster (#95): nur zu/offen
            return WIN.check(sim, "open" if v == "offen" else "close", o[7:])                 if v in ("offen", "zu") else "echte Fenster aendern ihren Zustand nur ueber window"
        if cls == "door":
            if v == "offen":
                a, b = o[5:].split("|")
                e = sim.world.edges.get((a, b))
                if e and e["lock"] and sim.locks.get(e["lock"]) == "locked":
                    return "die Tuer ist verschlossen"
                if cur in ("verbarrikadiert", "verschlossen"):
                    return f"die Tuer ist {cur}"
            if v == "verbarrikadiert" and not sim.heavy_furniture_here():
                return "zum Verbarrikadieren fehlt schweres Moebel im Raum"
            if v == "verschlossen" and not sim.has_key_for("garage"):
                return "zum Abschliessen fehlt der Schluessel"
            if v == "kaputt" and not any(IT.info(s["item"]).get("force", 0) >= 1.0
                                         for s in sim.inv):
                return "zum Zerstoeren fehlt ein Werkzeug"
        if cls == "corpse":
            if v == "zugedeckt" and not any(IT.info(s["item"]).get("cover") for s in sim.inv):
                return "zum Zudecken fehlt etwas Passendes (Jacke, Pullover ...)"
            if cur == "zugedeckt" and v == "unberuehrt":
                return "das laesst sich nicht rueckgaengig machen"
        return None

    def apply(self, p, sim):
        r = sim.set_obj_state(p["object"], p["key"], p["value"])
        r.info.update(object=p["object"], value=p["value"])
        return r

    def describe(self, res, sim):
        oid, v = res.info["object"], res.info["value"]
        cls = oid.split(":")[0]
        name = {"door": "Die Tür", "corpse": "Der Leichnam", "window": "Das Fenster"}[cls]
        word = {"verbarrikadiert": "verbarrikadiert", "zugedeckt": "zugedeckt", "zu": "zu",
                "offen": "offen", "verschlossen": "abgeschlossen", "kaputt": "kaputt",
                "unberuehrt": "unberührt", "verhangen": "verhangen"}.get(v, v)
        return [f"{name} ist jetzt {word}."]


class WindowE(Effect):
    name = "window"
    doc = ("Fenster der Hex-Welt bedienen (#95): look|open|close|smash|climb|barricade|clear; "
           "Zeit, Laerm, Glasverletzung, Bretter und Positionswechsel bucht der Sim-Kern")
    params = {"op": dict(t="enum", values=WINDOW_OPS), "object": dict(t="str")}

    def check_state(self, p, sim):
        o = p["object"]
        if not o.startswith("window:"):
            return f"{o} ist kein Fenster"
        return WIN.check(sim, p["op"], o[7:])

    def apply(self, p, sim):
        return WIN.apply(sim, p["op"], p["object"][7:])

    def describe(self, res, sim):
        return WIN.text(res)


class TransformE(Effect):
    name = "transform"
    doc = ("Gegenstaende umwandeln; Masse, Energie, Wasser, Heilwert und Werkzeugstaerke "
           "bleiben erhalten (Output <= Input), nur Katalog-Ausgaben, Werkzeug-Affordance noetig")
    params = {"inputs": dict(t="items"), "outputs": dict(t="items"),
              "tool": dict(t="enum", values=TOOL_AFFORDANCES, req=False)}

    def check(self, p, decl=None):
        why = super().check(p, decl)
        if why:
            return why
        if not p["inputs"]:
            return "transform: ohne Eingabe kann nichts entstehen"
        lit_in = all(not is_ref(e["item"]) for e in p["inputs"])
        lit_out = all(not is_ref(e["item"]) for e in p["outputs"])
        for e in p["inputs"]:
            if not is_ref(e["item"]) and (IT.personal(e["item"]) or IT.info(e["item"]).get("key")):
                return f"transform: {e['item']} laesst sich nicht verbrauchen"
        for e in p["outputs"]:
            if is_ref(e["item"]):
                return "transform: Ausgaben muessen feste Katalog-Gegenstaende sein"
            inf = IT.info(e["item"])
            if IT.personal(e["item"]) or inf.get("key") or inf.get("device"):
                return f"transform: {e['item']} darf nicht hergestellt werden"
        if lit_in and lit_out:
            return self._conserve(p["inputs"], p["outputs"])
        if p["outputs"]:
            return "transform: Ausgaben nur mit festen Eingaben pruefbar"
        return None

    @staticmethod
    def _sum(lst, prop):
        tot = 0.0
        for e in lst:
            inf = IT.info(e["item"])
            v = inf["mass"] if prop == "mass" else inf.get(prop, 0.0)
            tot += (1.0 if v is True else float(v or 0.0)) * e["qty"]
        return tot

    def _conserve(self, ins, outs):
        for prop in ("mass",) + CONSERVED:
            if self._sum(outs, prop) > self._sum(ins, prop) + 1e-9:
                return (f"transform: Erhaltung verletzt ({prop}: Output "
                        f"{self._sum(outs, prop):.2f} > Input {self._sum(ins, prop):.2f})")
        return None

    def check_state(self, p, sim):
        for e in p["inputs"]:
            if sim.count(e["item"]) < e["qty"]:
                return f"nicht genug {de(e['item'])} im Gepaeck"
        why = self._conserve(p["inputs"], p["outputs"])
        if why:
            return why
        for e in p["inputs"]:
            if IT.personal(e["item"]) or IT.info(e["item"]).get("key"):
                return f"{e['item']} laesst sich nicht verbrauchen"
        tool = p.get("tool")
        if tool and not any(IT.info(s["item"]).get(tool) for s in sim.inv):
            return f"dafuer fehlt ein Gegenstand mit Eigenschaft {tool}"
        return None

    def apply(self, p, sim):
        return sim.transform([(e["item"], e["qty"]) for e in p["inputs"]],
                             [(e["item"], e["qty"]) for e in p["outputs"]], p.get("tool"))



class DrainE(Effect):
    name = "drain"
    doc = "Akku/Energie/Erschoepfung sinkt (nur verringern, mit Obergrenze je Ressource)"
    params = {"resource": dict(t="enum", values=tuple(LIMITS["drain_cap"])),
              "amount": dict(t="num", lo=0.001, hi=0.5)}

    def check(self, p, decl=None):
        why = super().check(p, decl)
        if why:
            return why
        if not is_ref(p["resource"]) and not is_ref(p["amount"]):
            cap = LIMITS["drain_cap"][p["resource"]]
            if p["amount"] > cap:
                return f"drain {p['resource']}: hoechstens {cap}"
        return None

    def check_state(self, p, sim):
        if p["amount"] > LIMITS["drain_cap"][p["resource"]]:
            return f"drain {p['resource']}: hoechstens {LIMITS['drain_cap'][p['resource']]}"
        if p["resource"] == "phone_battery" and not sim.phone_reachable():
            return "das Handy ist nicht bei dir"
        return None

    def apply(self, p, sim):
        return sim.drain(p["resource"], p["amount"])


class InfoE(Effect):
    name = "info"
    doc = ("liefert Information AUS DATENQUELLEN (" + ", ".join(sorted(SRC.SOURCES))
           + "); Zeit/Akku bucht die Quelle; nie LLM-Text als Fakt. Quelle call: query = Ziel "
           "(emergency|family:<Name>|work|friend|neighbour|number:<id>|unknown); Ergebnis nur "
           "aus Daten, nie eine lebende Antwort")
    params = {"source": dict(t="enum", values=tuple(sorted(SRC.SOURCES))),
              "query": dict(t="str", req=False)}

    def check(self, p, decl=None):
        why = super().check(p, decl)
        if why:
            return why
        if not is_ref(p["source"]) and "query" in p and not is_ref(p["query"]):
            if p["query"] not in SRC.SOURCES[p["source"]]["queries"]:
                return f"info: Abfrage {p['query']!r} fuer {p['source']} nicht erlaubt"
        if p.get("source") == "call":
            q = p.get("query")
            if q is None:
                return "info: call braucht ein Ziel (query)"
            if is_ref(q):
                vals = ((decl or {}).get(q[1:]) or {}).get("werte", [])
                bad = [v for v in vals if v not in SRC.SOURCES["call"]["queries"]]
                if bad:
                    return f"info: ungueltige Anrufziele {bad}"
        return None

    def check_state(self, p, sim):
        spec = SRC.SOURCES[p["source"]]
        if spec.get("phone"):
            if not sim.phone_reachable():
                return "das Handy ist nicht bei dir (liegt es noch irgendwo? dann erst nehmen)"
            if sim.devices["phone"]["battery"] < SRC.PHONE_BATTERY_MIN:
                return "der Akku des Handys ist leer"
        if spec.get("window") and not SRC.has_window(sim):
            return "hier gibt es kein Fenster"
        if p["source"] == "call":
            return SRC.call_known(sim, p.get("query"))
        return None

    def apply(self, p, sim):
        spec = SRC.SOURCES[p["source"]]
        if spec.get("dynamic"):         # Dauer/Akku haengen vom Ausgang ab (Anruf)
            data, why = SRC.fetch(sim, p["source"], p.get("query"))
            if why:
                return fail(why)
            r = sim.phone_use(data["minutes"])
            if not r.ok:
                return r
            return ok(data["minutes"], source=p["source"], data=data)
        if spec.get("phone"):
            r = sim.phone_use(spec["minutes"])
            if not r.ok:
                return r
        elif spec["minutes"] > 0:
            r = sim.pass_time(spec["minutes"], "rest")
            if not r.ok:
                return r
        data, why = SRC.fetch(sim, p["source"], p.get("query"))
        if why:
            return fail(why)
        return ok(spec["minutes"], source=p["source"], data=data)

    def describe(self, res, sim):
        src, d = res.info["source"], res.info["data"]
        if src == "phone_status":
            out = [f"Handy: Akku {d['battery']:.0%}.", _net_text(d["network"])]
            if d.get("social_new"):
                out.append(f"Im Forum gibt es {d['social_new']} neue Beiträge oder Antworten.")
            return out
        if src == "network":
            return [_net_text(d["network"])]
        if src == "phone_messages":
            if not d["messages"]:
                return ["Keine neuen Nachrichten."]
            out = []
            for m in d["messages"]:
                if m["kategorie"] == "signal":
                    out.append(f"Neu von {m['von']}: „{m['text']}“")
                else:
                    out.append(f"Nachricht von {m['von']} ({m['wann']}): „{m['text']}“")
            if d.get("more"):
                out.append(f"({d['more']} weitere ungelesene Nachricht(en).)")
            return out
        if src == "news":
            if not d["online"]:
                return ["Nachrichten: keine Verbindung."]
            f = d["fragment"]
            if not f:
                return ["Keine neuen Meldungen."]
            return [f"Meldung ({f['source']}): {f['title']} – {f['text']}"]
        if src == "social":
            return _social_lines(d)
        if src == "window_view":
            return [f"Draußen ({d['light']}): {d['text']}"]
        if src == "clock":
            return [f"Es ist {d['clock']} ({d['light']})."]
        if src == "call":
            return [d["wahl"], d["text"]]
        return []


def _social_lines(d):
    """Feed-Text: NEUES ausfuehrlich, Bekanntes nur kurz ("nichts Neues seit ...")."""
    from . import survivors as SURV
    if not d["online"]:
        return ["Soziale Medien: keine Verbindung, der Feed lädt nicht."]
    out = []
    for m in d["forum"]:
        out.append(f"{m.get('kanal') or 'Forum'}, {m['von']} ({m['wann']}): „{m['text']}“")
    for m in d["replies"]:
        who = "Antwort" if m["kind"] == "reply" else (
            "Nachtrag" if m["kind"] == "nachtrag" else "Antwort auf deine Nachricht")
        out.append(f"{who} von {m['von']} ({m['wann']}): „{m['text']}“")
        if m.get("bitte"):
            b = m["bitte"]
            out.append(f"Bitte an dich: Frist {b['frist']} (Stand: {b['stand']}).")
    for pf in d["profile"]:
        out.append(f"Profil {pf['name']}: {pf['text']}.")
    if d["news"]:
        n = d["news"]
        out.append(f"Geteilte Meldung ({n['source']}): {n['title']} – „{n['text']}“")
    if d.get("more"):
        out.append(f"({d['more']} weitere neue Einträge, die du noch nicht gelesen hast.)")
    since = SURV.hhmm(d["last_t"]) if d.get("last_t") is not None else None
    if not out:
        return [f"Nichts Neues seit {since} Uhr." if since else "Der Feed ist leer."]
    if since and d.get("old") and not d.get("more"):
        out.append(f"Sonst nichts Neues seit {since} Uhr.")
    return out


def _net_text(n):
    if n["online"]:
        how = "WLAN" if n["wifi"] else "Mobilfunk"
        q = n["quality"]
        gut = "gut" if q > 0.6 else ("wackelig" if q > 0.25 else "kaum nutzbar")
        return f"Netz: {how}, Verbindung {gut}."
    if n["cellular"] < 0.05:
        return "Kein Mobilfunknetz."
    return "Mobilfunk schwach, kein Internet."


class RiskE(Effect):
    name = "risk"
    doc = "Laerm (0..10 Einheiten) oder Verletzungsrisiko (0..0.5); Folgen berechnet der Sim-Kern"
    params = {"kind": dict(t="enum", values=("noise", "injury")),
              "magnitude": dict(t="num", lo=0.01, hi=10.0)}

    def check(self, p, decl=None):
        why = super().check(p, decl)
        if why:
            return why
        if not is_ref(p["kind"]) and not is_ref(p["magnitude"]) \
                and p["magnitude"] > LIMITS["risk_cap"][p["kind"]]:
            return f"risk {p['kind']}: hoechstens {LIMITS['risk_cap'][p['kind']]}"
        return None

    def check_state(self, p, sim):
        if p["magnitude"] > LIMITS["risk_cap"][p["kind"]]:
            return f"risk {p['kind']}: hoechstens {LIMITS['risk_cap'][p['kind']]}"
        return None

    def apply(self, p, sim):
        r = sim.add_risk(p["kind"], p["magnitude"])
        r.info.update(kind=p["kind"], magnitude=p["magnitude"])
        return r

    def describe(self, res, sim):
        out = []
        if res.info.get("injured"):
            out.append("Du verletzt dich dabei.")
        elif res.info.get("kind") == "noise" and res.info.get("magnitude", 0) >= 3:
            out.append("Das war nicht leise.")
        return out


class MoodE(Effect):
    name = "mood"
    doc = "kleine Stimmungsaenderung (-0.2..0.2); wirkt hoechstens schwach auf Erschoepfung"
    params = {"delta": dict(t="num", lo=-LIMITS["mood_delta"], hi=LIMITS["mood_delta"])}

    def apply(self, p, sim):
        return sim.add_mood(p["delta"])


def _near_places(sim, n=3):
    """Die naechsten bekannten Ziele ausserhalb des Hauses mit Entfernung (Meter, Minuten) -
    reine Sim-Daten (Weg ueber den Aussengraph)."""
    w = sim.world
    out = []
    for nid in ("super", "pharm", "n1", "n2"):
        r = w.route(sim.pos, nid) if sim.pos != nid else None
        if r and r[1] > 0:
            out.append((w.nodes[nid].name, int(round(r[1], -1)), max(1, round(r[0]))))
    out.sort(key=lambda x: (x[1], x[0]))
    return out[:n]


class ObserveE(Effect):
    name = "observe"
    doc = "rein lesend: Zeit, Umgebung, Inventar, Beduerfnisse (0-1 min)"
    params = {"minutes": dict(t="num", lo=0, hi=1, req=False)}

    def apply(self, p, sim):
        m = p.get("minutes", 0)
        if m > 0:
            r = sim.pass_time(m, "rest")
            if not r.ok:
                return r
        w = sim.world
        data = {"clock": SRC.clock(sim.t), "light": SRC.daylight(sim.t),
                "room": w.nodes[sim.pos].name,
                "carrying": sorted(sim.inv_counts().items()),
                "personal": sorted((s["item"], s["qty"]) for s in sim.personal),
                "needs": {"hunger": sim.hunger, "thirst": sim.thirst, "sleep": sim.sleep_need,
                          "hp": max(0.0, sim.hp)},
                "load": (round(sim.load(), 1), round(sim.capacity(), 1)),
                "near": _near_places(sim)}
        return ok(m, data=data)

    def describe(self, res, sim):
        d = res.info["data"]
        n = d["needs"]
        out = [f"Es ist {d['clock']} ({d['light']}). Du bist: {de_text(d['room'])}.",
               "Du hast dabei: " + (", ".join(f"{q}x {de(i)}" for i, q in d["carrying"])
                                    or "kein Gepäck")
               + "; am Körper: " + ", ".join(de(i) for i, _ in d["personal"]) + ".",
               f"Befinden: {stage(n['hunger'], HUNGER)}, {stage(n['thirst'], THIRST)}, "
               f"{stage(n['sleep'], SLEEPY)}; Gesundheit {n['hp']:.0%}."]
        if d.get("near"):
            out.append("In der Nähe: " + "; ".join(
                f"{de_text(nm)} ca. {m} m, ca. {mi} min" for nm, m, mi in d["near"]) + ".")
        return out


class ChargeE(Effect):
    name = "charge"
    doc = "Handy am Stromnetz laden (nur zu Hause mit Strom; Rate laut v1)"
    params = {"minutes": dict(t="int", lo=LIMITS["charge_min"], hi=LIMITS["charge_max"])}

    def apply(self, p, sim):
        return sim.charge_phone(p["minutes"])

    def describe(self, res, sim):
        return [f"Das Handy lädt (Akku jetzt {sim.devices['phone']['battery']:.0%})."]


class PostE(Effect):
    name = "post"
    doc = ("Beitrag des Spielers in einen oder mehrere Kanaele (nachbarschaft|regional|ueberregional|"
           "international): message = Wortlaut des Spielers (auf Wunsch uebersetzt, nie um Behauptungen "
           "ergaenzt) + Merkmale (Sprache, Kanaele, Ort, Hilfe, Treffen, Gruppe, Ton); braucht Handy, "
           "Akku, Internet; Antworten entscheidet allein der Sim-Kern")
    params = {"message": dict(t="message")}

    def check_state(self, p, sim):
        if not sim.phone_reachable():
            return "das Handy ist nicht bei dir (liegt es noch irgendwo? dann erst nehmen)"
        if sim.devices["phone"]["battery"] < SRC.PHONE_BATTERY_MIN:
            return "der Akku des Handys ist leer"
        return None

    def apply(self, p, sim):
        return sim.post_social(p["message"])

    def describe(self, res, sim):
        from . import survivors as SURV
        m = res.info["message"]
        wo = ", ".join(SURV.channel_name(c, sim.wohnort) for c in m["channels"])
        sprache = {"en": " auf Englisch", "other": " in einer anderen Sprache"}.get(m["language"], "")
        out = [f"Du schreibst{sprache} in {wo}: „{m['text']}“"]
        if m.get("wortlaut"):
            out.append("(Deine Worte stehen unverändert da.)")
        out.append("Bisher hat niemand geantwortet.")
        return out


class ReplyE(Effect):
    name = "reply"
    doc = ("einem bereits gelesenen Ueberlebenden antworten (to = s1..s9 | i1..i3; answer: zusagen | "
           "auskunft | ablehnen | nachricht; message = Wortlaut des Spielers); Folgen entscheidet der "
           "Sim-Kern")
    params = {"to": dict(t="enum", values=tuple(f"s{i}" for i in range(1, 10))
                         + tuple(f"i{i}" for i in range(1, 4))),
              "answer": dict(t="enum", values=("zusagen", "auskunft", "ablehnen", "nachricht")),
              "message": dict(t="message", req=False)}

    def apply(self, p, sim):
        return sim.reply_social(p["to"], p["answer"], p.get("message"))

    def describe(self, res, sim):
        return [f"Du schreibst {res.info['name']}: „{res.info['text']}“"]


class ContactE(Effect):
    name = "contact"
    doc = ("Gespraech mit einem Kontakt ueber Messenger/Telefon/Funk (#98): to = s1..s9, channel, "
           "mode (talk|scan|accept_counter|cancel), offer, direction, message = Wortlaut des Spielers; "
           "Annahme, Bedingungen, Treffpunkt und Zeit entscheidet allein der Sim-Kern")
    params = {"to": dict(t="enum", values=tuple(f"s{i}" for i in range(1, 10)), req=False),
              "channel": dict(t="enum", values=("messenger", "call", "cb", "ham")),
              "mode": dict(t="enum", values=("talk", "scan", "accept_counter", "cancel")),
              "offer": dict(t="enum", values=("none", "location", "supplies", "safety", "rural",
                                              "town", "skills", "help"), req=False),
              "direction": dict(t="enum", values=("open", "i_come", "you_come"), req=False),
              "message": dict(t="message", req=False)}

    def apply(self, p, sim):
        msg = p.get("message")
        return sim.contact_talk(p.get("to", "s1"), p["channel"], p["mode"], p.get("offer", "none"),
                                p.get("direction", "open"), msg["text"] if msg else None)

    def describe(self, res, sim):
        i = res.info
        if i.get("scan"):
            found = i.get("found") or []
            return [f"Du hörst den Funk ab und findest {len(found)} neue Stimme(n)."]
        r = i["result"]
        if r.get("silent"):
            return [f"Du erreichst {i['name']} nicht: keine Antwort."]
        out = [f"{i['name']} antwortet: „{r['reply']}“"]
        if r["talk"]["status"] == "agreed":
            out.append("Ihr habt ein Treffen vereinbart.")
        return out


# -- Wirkungen, die die Grundbausteine des Sim-Kerns abbilden (auch in Definitionen nutzbar;
#    der Sim-Kern prueft jeden Aufruf selbst)
class TravelE(Effect):
    name = "travel"
    doc = "einen Schritt zu einem Nachbarknoten gehen (Sim-Grundbaustein move)"
    params = {"target": dict(t="str")}

    def apply(self, p, sim):
        return sim.move(p["target"])


class OpenE(Effect):
    name = "open"
    doc = "Behaelter durchsuchen bzw. Schloss mit Schluessel oeffnen (Grundbaustein open)"
    params = {"target": dict(t="str")}

    def apply(self, p, sim):
        return sim.open(p["target"])


class BreachE(Effect):
    name = "breach"
    doc = "Schloss aufbrechen (Grundbaustein force; Werkzeug-Staerke, Laerm, Verletzung im Kern)"
    params = {"access": dict(t="enum", values=tuple(sorted(LOCKS))),
              "tool": dict(t="item", req=False)}

    def apply(self, p, sim):
        return sim.force(p["access"], p.get("tool"))


class ConsumeE(Effect):
    name = "consume"
    doc = "essen/trinken/Medizin (Grundbaustein consume); auch_ohne_bedarf nur fuer Wasser"
    params = {"item": dict(t="item", tap=True),
              "qty": dict(t="int", lo=1, hi=LIMITS["consume_qty"]),
              "auch_ohne_bedarf": dict(t="bool", req=False)}

    def apply(self, p, sim):
        return sim.consume(p["item"], p["qty"], allow_sated=bool(p.get("auch_ohne_bedarf")))


class SleepE(Effect):
    name = "sleep"
    doc = "schlafen (Grundbaustein sleep)"
    params = {}

    def apply(self, p, sim):
        return sim.sleep()


class CarryBodyE(Effect):
    name = "carry_body"
    doc = ("Leiche in den Nachbarraum oder in den Garten tragen (#69): langsam, Last nach Kraft, "
           "erschoepfend; ab Stufe 5 Infektionsrisiko (Handschuhe/Maske senken es)")
    params = {"object": dict(t="str"), "to": dict(t="enum", values=("garten", "nebenan", "draussen"))}

    def check(self, p, decl=None):
        why = super().check(p, decl)
        if why:
            return why
        if not is_ref(p["object"]) and not p["object"].startswith("corpse:"):
            return "carry_body: nur Leichen (corpse:N)"
        return None

    def check_state(self, p, sim):
        if p["object"] not in sim.objects_here("corpse"):
            return f"{p['object']} ist hier nicht"
        return None

    def apply(self, p, sim):
        r = sim.carry_body(p["object"], p["to"])
        r.info.update(object=p["object"], to=p["to"])
        return r

    def describe(self, res, sim):
        if res.info.get("died"):
            return []
        to_ = {"garten": "in den Garten.", "draussen": "nach draußen."}.get(res.info.get("to"), "in den Nebenraum.")
        out = ["Du trägst den Leichnam " + to_]
        if res.info.get("infected"):
            out.append("Später wird dir flau; du hast dir etwas eingefangen.")
        return out


class BuryBodyE(Effect):
    name = "bury_body"
    doc = "Leiche im Garten begraben (#69): Schaufel, 2-4 h je nach Kraft, erschoepfend"
    params = {"object": dict(t="str")}

    def check(self, p, decl=None):
        why = super().check(p, decl)
        if why:
            return why
        if not is_ref(p["object"]) and not p["object"].startswith("corpse:"):
            return "bury_body: nur Leichen (corpse:N)"
        return None

    def check_state(self, p, sim):
        if p["object"] not in sim.objects_here("corpse"):
            return f"{p['object']} ist hier nicht"
        return None

    def apply(self, p, sim):
        r = sim.bury_body(p["object"])
        r.info.update(object=p["object"])
        return r

    def describe(self, res, sim):
        if res.info.get("died"):
            return []
        out = ["Du hast den Leichnam begraben. Es ist still im Garten."]
        if res.info.get("infected"):
            out.append("Später wird dir flau; du hast dir etwas eingefangen.")
        return out


class _PetE(Effect):
    """Basis der Haustier-Wirkungen (#70): das Tier muss hier sein; alles Weitere im Sim-Kern."""
    verb = ""

    def check(self, p, decl=None):
        why = super().check(p, decl)
        if why:
            return why
        if not is_ref(p["pet"]) and not p["pet"].startswith("pet:"):
            return f"{self.name}: nur Tiere (pet:N)"
        return None

    def check_state(self, p, sim):
        if p["pet"] not in sim.objects_here("pet"):
            return f"{p['pet']} ist hier nicht"
        return None

    def apply(self, p, sim):
        return getattr(sim, self.name)(p["pet"], *self._extra(p))

    def _extra(self, p):
        return ()


class FeedPetE(_PetE):
    name = "feed_pet"
    doc = ("Tier fuettern (#70): verbraucht Tierfutter (oder Konserven bei Hund/Katze) aus dem "
           "Gepaeck, Ledger-Senke 'pet'")
    params = {"pet": dict(t="str"), "portions": dict(t="int", lo=1, hi=3)}

    def _extra(self, p):
        return (p["portions"],)

    def describe(self, res, sim):
        if res.info.get("died"):
            return []
        return [f"Du gibst {res.info['name']} zu fressen."]


class WaterPetE(_PetE):
    name = "water_pet"
    doc = "Tier traenken (#70): Wasser vom Hahn oder aus einer Flasche (Ledger-Senke 'pet')"
    params = {"pet": dict(t="str")}

    def describe(self, res, sim):
        if res.info.get("died"):
            return []
        return [f"{res.info['name']} trinkt gierig."]


class FreePetE(_PetE):
    name = "free_pet"
    doc = ("eingesperrtes Tier befreien (#70): Hund folgt danach, Katze bleibt im Haus; "
           "hebt die Stimmung")
    params = {"pet": dict(t="str")}

    def describe(self, res, sim):
        if res.info.get("died"):
            return []
        n = res.info["name"]
        if res.info.get("species") == "hund":
            return [f"{n} springt an dir hoch, winselt vor Freude und folgt dir nicht mehr "
                    "von der Seite."]
        return [f"{n} schleicht vorsichtig näher und lässt sich zum ersten Mal wieder "
                "streicheln."]


class TakePetE(_PetE):
    name = "take_pet"
    doc = "Kleintier im Kaefig mitnehmen (#70): braucht freie Traglast, folgt dann dir"
    params = {"pet": dict(t="str")}

    def describe(self, res, sim):
        if res.info.get("died"):
            return []
        return [f"Du nimmst den Käfig mit {res.info['name']} an dich."]


class StrokePetE(_PetE):
    name = "stroke_pet"
    doc = "Tier streicheln (#70): kleiner Stimmungsschub, alle 2 Stunden pro Tier"
    params = {"pet": dict(t="str")}

    def describe(self, res, sim):
        if res.info.get("died"):
            return []
        return [f"Du streichelst {res.info['name']} eine Weile. Es tut euch beiden gut."]


class DrawWaterE(Effect):
    name = "draw_water"
    doc = ("Wasser an einer Wasserstelle holen (#85): braucht leere Flaschen (contain_liquid); "
           "Qualitaet und Verfuegbarkeit bestimmt der Sim-Kern (Brunnen, Bach, Hydrant ...)")
    params = {"object": dict(t="str"), "qty": dict(t="int", lo=1, hi=6)}

    def check(self, p, decl=None):
        why = super().check(p, decl)
        if why:
            return why
        if not is_ref(p["object"]) and not p["object"].startswith("water:"):
            return "draw_water: nur Wasserstellen (water:ID)"
        return None

    def check_state(self, p, sim):
        if p["object"] not in sim.objects_here("wasserstelle"):
            return f"{p['object']} ist hier nicht"
        return None

    def apply(self, p, sim):
        return WATERQ.draw(sim, p["object"][6:], p["qty"])

    def describe(self, res, sim):
        if res.info.get("died"):
            return []
        i = res.info
        return [f"Du füllst {i['qty']} Flasche(n) an: {i['source']}.", i["smell"]]


class TreatWaterE(Effect):
    name = "treat_water"
    doc = ("Wasser aufbereiten (#85): abkochen (Waermequelle), filtern (Wasserfilter) oder "
           "entkeimen (Tabletten); schlechtestes Wasser im Gepaeck zuerst")
    params = {"method": dict(t="enum", values=("boil", "filter", "purify")),
              "qty": dict(t="int", lo=1, hi=6)}

    def check_state(self, p, sim):
        return WATERQ.treat_check(sim, p["method"])

    def apply(self, p, sim):
        return WATERQ.treat(sim, p["method"], p["qty"])

    def describe(self, res, sim):
        if res.info.get("died"):
            return []
        how = {"boil": "kochst", "filter": "filterst", "purify": "entkeimst"}[res.info["method"]]
        return [f"Du {how} {res.info['qty']} Flasche(n) Wasser."]


EFFECTS = {e.name: e for e in (TimeE(), MoveItemE(), SetStateE(), WindowE(), TransformE(), DrainE(),
                               InfoE(), RiskE(), MoodE(), ObserveE(), ChargeE(), PostE(), ReplyE(), ContactE(), TravelE(),
                               OpenE(), BreachE(), ConsumeE(), SleepE(),
                               CarryBodyE(), BuryBodyE(),
                               FeedPetE(), WaterPetE(), FreePetE(), TakePetE(), StrokePetE(),
                               DrawWaterE(), TreatWaterE())}


def vocabulary_text():
    return "\n".join("- " + e.doc_line() for e in EFFECTS.values())


def run(name, params, sim):
    """validate + apply. Rueckgabe sim.Result; bei Ablehnung ok=False mit Grund, Zustand
    unveraendert."""
    e = EFFECTS.get(name)
    if e is None:
        return fail(f"unbekannte Wirkung {name!r}")
    why = e.validate(params, sim)
    if why:
        return fail(why)
    r = e.apply(params, sim)
    return r


# ------------------------------------------------------------------ Grundbausteine -> Wirkungen
def apply_primitive(sim, prim, args):
    """Bildet einen Sim-Grundbaustein auf die Wirkung ab, die ihn ausdrueckt (Executor-Weg).
    Gleicher Zustandsuebergang wie der direkte Aufruf - die Aequivalenz ist getestet."""
    a = tuple(args)
    if prim == "move":
        return EFFECTS["travel"].apply({"target": a[0]}, sim)
    if prim == "open":
        return EFFECTS["open"].apply({"target": a[0]}, sim)
    if prim == "take":
        item, qty = a[0], (a[1] if len(a) > 1 else 1)
        src = a[2] if len(a) > 2 else None
        if item == "tap_water":
            return EFFECTS["move_item"].apply({"item": item, "qty": qty, "from": "tap",
                                               "to": "inventory"}, sim)
        if src in (None, "floor"):
            return EFFECTS["move_item"].apply(
                {"item": item, "qty": qty, "from": "floor" if src == "floor" else "here",
                 "to": "inventory"}, sim)
        return sim.take(item, qty, src)       # gezielter Behaelter: Kernaufruf
    if prim == "drop":
        return EFFECTS["move_item"].apply({"item": a[0], "qty": a[1] if len(a) > 1 else 1,
                                           "from": "inventory", "to": "floor"}, sim)
    if prim == "force":
        return EFFECTS["breach"].apply({"access": a[0], "tool": a[1] if len(a) > 1 else None},
                                       sim)
    if prim == "consume":
        return EFFECTS["consume"].apply({"item": a[0], "qty": a[1] if len(a) > 1 else 1}, sim)
    if prim == "wait":
        return EFFECTS["time"].apply({"minutes": a[0], "activity": "wait"}, sim)
    if prim == "sleep":
        return EFFECTS["sleep"].apply({}, sim)
    if prim == "declare":                    # Spielerwissen (#63): Sim-Kern klemmt und bucht
        return sim.declare(a[0], a[1] if len(a) > 1 else 1, a[2] if len(a) > 2 else None)
    if prim == "wear":
        return sim.wear(a[0])
    return fail(f"unbekannter Baustein {prim}")

