"""Aktions-Definitionen (#60) - Ebene 1: Aktionen sind DATEN.

Eine Definition (JSON, deutsche Schluessel) beschreibt eine Aktion deklarativ:

    id, name, beschreibung, version, herkunft (canon | provisional)
    params        {name: {typ: int|num|enum|item|object, min,max,werte,affordance,klasse,default}}
    bedingungen   [{art: hat_item|hat_affordance|objekt_im_raum|ressource|zustand|ort, ...}]
    kosten        [{effect: time|drain, params}]         (immer, vor den Wirkungen)
    wirkungen     [{effect: <Vokabular>, params}]        (immer)
    ausgaenge     [{name, gewicht, wirkungen}]           (einer wird per Seed gezogen)
    modifikatoren [{ausgang, affordance, pro_einheit, max}]   (Gewicht += pro_einheit*Staerke)
    erzaehlung    (optional, nur Kanon) Satz, der der Erzaehlung vorangestellt wird

Keine Ausdruecke, kein Code: Parameterwerte sind Literale oder ``"$name"`` (Verweis auf einen
deklarierten Parameter; dessen Grenzen muessen in die der Wirkung passen). Die Definition kann
NICHTS selbst bewirken: jede Zustandsaenderung laeuft ueber ``effects`` (Grenzen/Erhaltung im
Code) und damit ueber den Sim-Kern. Der Ausgang wird mit dem geseedeten ``sim.rng_act`` gezogen.

``ActionRegistry`` haelt Kanon (JSON-Dateien in ``actions/``) und vorlaeufige Definitionen der
laufenden Sitzung (eingefroren: deep copy, danach unveraenderlich).
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import effects as FX
from . import items as IT
from . import sources as SRC
from .names import de

CANON_DIR = Path(__file__).with_name("actions")
ID_RE = re.compile(r"^[a-z][a-z0-9_]{2,39}$")
PARAM_RE = re.compile(r"^[a-z][a-z0-9_]{0,19}$")
TOP_KEYS = {"id", "name", "beschreibung", "version", "herkunft", "params", "bedingungen",
            "kosten", "wirkungen", "ausgaenge", "modifikatoren", "erzaehlung"}
MAX_PARAMS, MAX_CONDITIONS, MAX_EFFECTS, MAX_OUTCOMES, MAX_MODIFIERS = 5, 8, 12, 4, 4
MAX_ACTION_MIN = 240
RESOURCES = ("phone_battery", "hunger", "thirst", "sleep", "health", "power", "water")
OBJECT_CLASSES_COND = ("door", "corpse", "window", "pet", "moebel", "hahn", "wasserstelle")
AFFORDANCES = ("force", "stove", "cover", "contain_liquid", "dig")


# ------------------------------------------------------------------ Validierung
def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validate_definition(d):
    """Vollstaendige statische Pruefung. Rueckgabe: Liste von Gruenden ([] = gueltig)."""
    why = []
    if not isinstance(d, dict):
        return ["Definition muss ein Objekt sein"]
    extra = set(d) - TOP_KEYS
    if extra:
        why.append(f"unbekannte Felder: {', '.join(sorted(map(str, extra)))}")
    if not isinstance(d.get("id"), str) or not ID_RE.match(d.get("id", "")):
        why.append("id: Kleinbuchstaben/Ziffern/_ (3-40 Zeichen, Buchstabe am Anfang)")
    for k, mx in (("name", 60), ("beschreibung", 300)):
        v = d.get(k)
        if not isinstance(v, str) or not v.strip() or len(v) > mx:
            why.append(f"{k}: Text 1..{mx} Zeichen erforderlich")
    if d.get("herkunft", "provisional") not in ("canon", "provisional"):
        why.append("herkunft: canon oder provisional")
    if "version" in d and not (isinstance(d["version"], int) and not isinstance(d["version"], bool)
                               and d["version"] >= 1):
        why.append("version: ganze Zahl >= 1")
    decl = d.get("params", {})
    why += _check_params(decl)
    if why and not isinstance(decl, dict):
        return why
    decl = decl if isinstance(decl, dict) else {}
    conds = d.get("bedingungen", [])
    if not isinstance(conds, list) or len(conds) > MAX_CONDITIONS:
        why.append(f"bedingungen: Liste mit hoechstens {MAX_CONDITIONS} Eintraegen")
    else:
        for c in conds:
            why += _check_condition(c, decl)
    calls = []
    for key, allowed in (("kosten", ("time", "drain")), ("wirkungen", None)):
        lst = d.get(key, [])
        if not isinstance(lst, list):
            why.append(f"{key}: Liste erwartet")
            continue
        for c in lst:
            w = _check_call(c, decl, allowed)
            if w:
                why.append(f"{key}: {w}")
            else:
                calls.append(c)
    outs = d.get("ausgaenge", [])
    worst_out = 0.0
    if not isinstance(outs, list) or len(outs) > MAX_OUTCOMES:
        why.append(f"ausgaenge: Liste mit hoechstens {MAX_OUTCOMES} Eintraegen")
    else:
        names = set()
        for o in outs:
            if not isinstance(o, dict) or set(o) - {"name", "gewicht", "wirkungen"}:
                why.append("ausgaenge: Eintrag braucht name/gewicht/wirkungen")
                continue
            if not isinstance(o.get("name"), str) or not o["name"] or o["name"] in names:
                why.append("ausgaenge: name fehlt oder doppelt")
            names.add(o.get("name"))
            g = o.get("gewicht")
            if not (_is_num(g) and 0 < g <= 100):
                why.append("ausgaenge: gewicht muss 0..100 (>0) sein")
            sub = []
            ws = o.get("wirkungen", [])
            if not isinstance(ws, list):
                why.append("ausgaenge: wirkungen muss eine Liste sein")
                continue
            for c in ws:
                w = _check_call(c, decl, None)
                if w:
                    why.append(f"ausgaenge[{o.get('name')}]: {w}")
                else:
                    sub.append(c)
            worst_out = max(worst_out, _minutes(sub, decl))
            calls_out = len(sub)
            if len(calls) + calls_out > MAX_EFFECTS:
                why.append(f"hoechstens {MAX_EFFECTS} Wirkungen je Ausfuehrung")
    mods = d.get("modifikatoren", [])
    if not isinstance(mods, list) or len(mods) > MAX_MODIFIERS:
        why.append(f"modifikatoren: Liste mit hoechstens {MAX_MODIFIERS} Eintraegen")
    else:
        onames = {o.get("name") for o in outs if isinstance(o, dict)} if isinstance(outs, list) \
            else set()
        for m in mods:
            ok = (isinstance(m, dict) and set(m) == {"ausgang", "affordance", "pro_einheit", "max"}
                  and m["ausgang"] in onames and m["affordance"] in AFFORDANCES
                  and _is_num(m["pro_einheit"]) and 0 <= m["pro_einheit"] <= 0.5
                  and _is_num(m["max"]) and 0 <= m["max"] <= 1)
            if not ok:
                why.append("modifikatoren: {ausgang, affordance, pro_einheit<=0.5, max<=1}")
    if len(calls) > MAX_EFFECTS:
        why.append(f"hoechstens {MAX_EFFECTS} Wirkungen je Ausfuehrung")
    if not calls and not (isinstance(outs, list) and outs):
        why.append("keine Wirkung: eine Aktion muss etwas bewirken")
    if not why and _minutes(calls, decl) + worst_out > MAX_ACTION_MIN:
        why.append(f"Gesamtdauer > {MAX_ACTION_MIN} min")
    return why


def _check_params(decl):
    if not isinstance(decl, dict) or len(decl) > MAX_PARAMS:
        return [f"params: Objekt mit hoechstens {MAX_PARAMS} Parametern"]
    why = []
    for name, p in decl.items():
        if not PARAM_RE.match(str(name)) or not isinstance(p, dict):
            why.append(f"params.{name}: ungueltig")
            continue
        t = p.get("typ")
        allowed = {"typ", "beschreibung", "default"}
        if t in ("int", "num"):
            allowed |= {"min", "max"}
            if not (_is_num(p.get("min")) and _is_num(p.get("max")) and p["min"] <= p["max"]):
                why.append(f"params.{name}: min/max erforderlich")
            elif "default" in p and not (_is_num(p["default"])
                                         and p["min"] <= p["default"] <= p["max"]):
                why.append(f"params.{name}: default ausserhalb min..max")
        elif t == "enum":
            allowed |= {"werte"}
            vals = p.get("werte")
            if not (isinstance(vals, list) and 1 <= len(vals) <= 12
                    and all(isinstance(x, str) for x in vals)):
                why.append(f"params.{name}: werte (1..12 Texte) erforderlich")
            elif "default" in p and p["default"] not in vals:
                why.append(f"params.{name}: default nicht in werte")
        elif t == "item":
            allowed |= {"affordance"}
            if "affordance" in p and p["affordance"] not in AFFORDANCES:
                why.append(f"params.{name}: affordance unbekannt")
        elif t == "message":
            allowed |= {"optional"}
        elif t == "object":
            allowed |= {"klasse"}
            if p.get("klasse") not in FX.OBJ_CLASSES:
                why.append(f"params.{name}: klasse muss door/corpse/window/pet sein")
        else:
            why.append(f"params.{name}: typ muss int|num|enum|item|object|message sein")
            continue
        if set(p) - allowed:
            why.append(f"params.{name}: unbekannte Felder {sorted(set(p) - allowed)}")
    return why


def _check_condition(c, decl):
    if not isinstance(c, dict) or "art" not in c:
        return ["bedingungen: Eintrag mit 'art' erforderlich"]
    a = c["art"]
    spec = {"hat_item": {"art", "item", "menge"}, "hat_affordance": {"art", "affordance", "min"},
            "objekt_im_raum": {"art", "klasse"}, "ressource": {"art", "ressource", "min", "max"},
            "zustand": {"art", "objekt", "key", "wert", "nicht"}, "ort": {"art", "typ"}}
    if a not in spec:
        return [f"bedingungen: unbekannte Art {a!r}"]
    if set(c) - spec[a]:
        return [f"bedingungen.{a}: unbekannte Felder {sorted(set(c) - spec[a])}"]
    if a == "hat_item" and (not IT.is_item(c.get("item")) and not FX.is_ref(c.get("item"))):
        return ["bedingungen.hat_item: Katalog-Gegenstand erforderlich"]
    if a == "hat_affordance" and c.get("affordance") not in AFFORDANCES:
        return [f"bedingungen.hat_affordance: affordance aus {AFFORDANCES}"]
    if a == "objekt_im_raum" and c.get("klasse") not in OBJECT_CLASSES_COND:
        return [f"bedingungen.objekt_im_raum: klasse aus {OBJECT_CLASSES_COND}"]
    if a == "ressource":
        if c.get("ressource") not in RESOURCES:
            return [f"bedingungen.ressource: aus {RESOURCES}"]
        if not any(_is_num(c.get(k)) for k in ("min", "max")):
            return ["bedingungen.ressource: min und/oder max erforderlich"]
    if a == "zustand":
        o = c.get("objekt")
        if FX.is_ref(o):
            if decl.get(o[1:], {}).get("typ") != "object":
                return ["bedingungen.zustand: Verweis muss auf einen object-Parameter zeigen"]
        elif not (isinstance(o, str) and o.split(":")[0] in FX.OBJ_CLASSES):
            return ["bedingungen.zustand: objekt unbekannt"]
        if not isinstance(c.get("wert"), str):
            return ["bedingungen.zustand: wert erforderlich"]
    if a == "ort" and c.get("typ") not in ("home", "outside"):
        return ["bedingungen.ort: home oder outside"]
    return []


def _check_call(c, decl, allowed):
    if not isinstance(c, dict) or set(c) - {"effect", "params"} or "effect" not in c:
        return "Eintrag braucht effect und params"
    e = FX.EFFECTS.get(c["effect"])
    if e is None:
        return f"unbekannte Wirkung {c['effect']!r}"
    if allowed is not None and c["effect"] not in allowed:
        return f"{c['effect']} hier nicht erlaubt (nur {', '.join(allowed)})"
    return e.check(c.get("params", {}), decl)


def _minutes(calls, decl):
    """Schlimmstfall-Dauer (Minuten) einer Aufrufliste."""
    tot = 0.0
    for c in calls:
        p = c.get("params", {})
        name = c["effect"]
        if name == "time":
            tot += _val_max(p.get("minutes"), decl)
        elif name == "charge":
            tot += _val_max(p.get("minutes"), decl)
        elif name == "observe":
            tot += _val_max(p.get("minutes", 0), decl)
        elif name == "info":
            src = p.get("source")
            tot += (SRC.SOURCES[src]["minutes"] if src in SRC.SOURCES
                    else max(s["minutes"] for s in SRC.SOURCES.values()))
        elif name == "transform":
            tot += 1.0
        elif name == "carry_body":
            tot += 60.0
        elif name == "bury_body":
            tot += 240.0
        elif name in ("feed_pet", "water_pet", "free_pet", "take_pet", "stroke_pet"):
            tot += 10.0
        elif name in ("sleep", "breach", "open", "travel", "consume", "move_item"):
            tot += 15.0
    return tot


def _val_max(v, decl):
    if FX.is_ref(v):
        return float(decl.get(v[1:], {}).get("max", 0))
    return float(v) if _is_num(v) else 0.0


def fingerprint(d):
    return hashlib.sha1(json.dumps(d, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def estimate_minutes(d, args=None):
    """Obergrenze der Dauer (fuer Rueckfragen); nur Lesen."""
    decl = d.get("params", {})
    calls = list(d.get("kosten", [])) + list(d.get("wirkungen", []))
    worst = max([_minutes(o.get("wirkungen", []), decl) for o in d.get("ausgaenge", [])] or [0])
    return _minutes(calls, decl) + worst


# ------------------------------------------------------------------ Ausfuehrung
@dataclass
class ActionResult:
    id: str
    ok: bool
    status: str                     # executed | partial | rejected
    reason: str = ""
    minutes: float = 0.0
    outcome: str = ""
    facts: list = field(default_factory=list)
    effects: list = field(default_factory=list)   # dict(effect, ok, reason)
    provisional: bool = False


def _bind(sim, d, args):
    decl = d.get("params", {})
    args = args if isinstance(args, dict) else {}
    bound = {}
    for name, p in sorted(decl.items()):
        t = p["typ"]
        v = args.get(name, p.get("default"))
        if t in ("int", "num"):
            if v is None:
                return None, f"Parameter {name} fehlt"
            if not _is_num(v) or (t == "int" and int(v) != v):
                return None, f"Parameter {name}: Zahl erwartet"
            if not (p["min"] <= v <= p["max"]):
                return None, f"Parameter {name}: {v} ausserhalb {p['min']}..{p['max']}"
            bound[name] = int(v) if t == "int" else float(v)
        elif t == "enum":
            if v is None:
                v = p["werte"][0]
            if v not in p["werte"]:
                return None, f"Parameter {name}: {v!r} nicht erlaubt ({', '.join(p['werte'])})"
            bound[name] = v
        elif t == "item":
            aff = p.get("affordance")
            if v is None and aff:
                cands = sorted(s["item"] for s in sim.inv if IT.info(s["item"]).get(aff))
                v = cands[0] if cands else None
            if not isinstance(v, str) or not IT.is_item(v) or sim.count(v) < 1:
                return None, (f"Parameter {name}: dafuer fehlt ein passender Gegenstand"
                              + (f" ({aff})" if aff else ""))
            if aff and not IT.info(v).get(aff):
                return None, f"Parameter {name}: {de(v)} taugt dafuer nicht"
            bound[name] = v
        elif t == "message":
            from . import survivors as SURV
            if v is None:
                if p.get("optional"):
                    bound[name] = None
                    continue
                return None, f"Parameter {name}: es fehlt der Text der Nachricht"
            m, why = SURV.normalize_message(v)
            if m is None:
                return None, f"Parameter {name}: " + "; ".join(why)
            bound[name] = m
        elif t == "object":
            cands = sim.objects_here(p["klasse"])
            if v is None:
                if len(cands) == 1:
                    v = cands[0]
                elif not cands:
                    return None, f"hier gibt es kein {p['klasse']}"
                else:
                    return None, (f"Parameter {name}: welches? Optionen: " + ", ".join(cands))
            if v not in cands:
                return None, f"Parameter {name}: {v!r} ist hier nicht (hier: {', '.join(cands) or '-'})"
            bound[name] = v
    return bound, None


def _res(value, bound):
    if FX.is_ref(value):
        return bound[value[1:]]
    if isinstance(value, list):
        return [{k: _res(x, bound) for k, x in e.items()} for e in value]
    return value


def _resolve(params, bound):
    """Verweise aufloesen; ein nicht gesetzter optionaler Parameter (None) entfaellt."""
    return {k: _res(v, bound) for k, v in params.items()
            if not (FX.is_ref(v) and bound.get(v[1:], 0) is None)}


def _cond_fail(c, sim, bound):
    a = c["art"]
    if a == "hat_item":
        item = bound.get(c["item"][1:]) if FX.is_ref(c["item"]) else c["item"]
        n = c.get("menge", 1)
        return None if sim.count(item) >= n else f"dafuer brauchst du {de(item)} (bei dir)"
    if a == "hat_affordance":
        need = c.get("min", 0.01)
        best = max([float(IT.info(s["item"]).get(c["affordance"]) or 0) for s in sim.inv] or [0])
        return None if best >= need else f"dafuer fehlt ein Gegenstand mit Eigenschaft {c['affordance']}"
    if a == "objekt_im_raum":
        k = c["klasse"]
        if k == "moebel":
            return None if sim.heavy_furniture_here() else "hier steht kein schweres Moebel"
        if k == "hahn":
            return None if sim.world.nodes[sim.pos].tap else "hier gibt es keinen Wasserhahn"
        return None if sim.objects_here(k) else f"hier gibt es kein {k}"
    if a == "ressource":
        v = {"phone_battery": sim.devices["phone"]["battery"], "hunger": sim.hunger,
             "thirst": sim.thirst, "sleep": sim.sleep_need, "health": sim.hp,
             "power": sim.power(), "water": sim.water_pressure()}[c["ressource"]]
        if "min" in c and v < c["min"]:
            return f"{c['ressource']} ist zu niedrig"
        if "max" in c and v > c["max"]:
            return f"{c['ressource']} ist zu hoch"
        return None
    if a == "zustand":
        o = bound[c["objekt"][1:]] if FX.is_ref(c["objekt"]) else c["objekt"]
        eq = sim.obj_get(o, c.get("key", "zustand")) == c["wert"]
        if c.get("nicht"):
            return f"{o} ist bereits {c['wert']}" if eq else None
        return None if eq else f"{o} ist nicht {c['wert']}"
    if a == "ort":
        home = sim.pos in sim.world.home_rooms
        return None if (home == (c["typ"] == "home")) else \
            ("das geht nur zu Hause" if c["typ"] == "home" else "das geht nur draussen")
    return "unbekannte Bedingung"


def _draw(sim, d):
    outs = d.get("ausgaenge", [])
    if not outs:
        return None
    w = {o["name"]: float(o["gewicht"]) for o in outs}
    for m in d.get("modifikatoren", []):
        best = max([float(IT.info(s["item"]).get(m["affordance"]) or 0) for s in sim.inv] or [0])
        w[m["ausgang"]] += min(m["max"], m["pro_einheit"] * best) * sum(w.values())
    r = sim.rng_act.random() * sum(w.values())
    acc = 0.0
    for o in outs:                       # feste Reihenfolge = Reihenfolge der Definition
        acc += w[o["name"]]
        if r < acc:
            return o
    return outs[-1]


def run_action(sim, d, args=None):
    """Fuehrt eine (validierte) Definition aus. Reihenfolge: Parameter binden, Bedingungen,
    Kosten, Wirkungen, gezogener Ausgang. Jede Wirkung laeuft ueber ``effects.run`` (validate +
    apply im Sim-Kern); schlaegt eine fehl, endet die Aktion (rejected bzw. partial)."""
    res = ActionResult(d["id"], False, "rejected",
                       provisional=d.get("herkunft") == "provisional")
    if not sim.alive:
        res.reason = "tot"
        return res
    bound, why = _bind(sim, d, args)
    if why:
        res.reason = why
        return res
    for c in d.get("bedingungen", []):
        why = _cond_fail(c, sim, bound)
        if why:
            res.reason = why
            return res
    outcome = _draw(sim, d)
    calls = list(d.get("kosten", [])) + list(d.get("wirkungen", []))
    if outcome:
        calls += outcome["wirkungen"]
        res.outcome = outcome["name"]
    t0 = sim.t
    done = []
    for c in calls:
        params = _resolve(c.get("params", {}), bound)
        r = FX.run(c["effect"], params, sim)
        res.effects.append({"effect": c["effect"], "ok": r.ok, "reason": r.reason})
        if not r.ok:
            res.reason = r.reason
            res.status = "partial" if done else "rejected"
            break
        done.append((c["effect"], r))
    else:
        res.status, res.ok = "executed", True
    res.minutes = sim.t - t0
    sim.audit()
    if done or res.ok:
        sim.action_log.append((t0, d["id"], res.outcome))
        sim.stats["actions"] += 1
        res.facts = _facts(sim, d, res, done)
    return res


def _facts(sim, d, res, done):
    out = []
    if d.get("herkunft") == "canon" and d.get("erzaehlung"):
        out.append(d["erzaehlung"])
    else:
        out.append(f"{d['name']} ({res.minutes:.0f} min).")
    if res.outcome in ("teilerfolg",):
        out.append("Es gelingt nur teilweise.")
    elif res.outcome in ("fehlschlag",):
        out.append("Es gelingt nicht richtig.")
    for name, r in done:
        out += FX.EFFECTS[name].describe(r, sim)
    return out


# ------------------------------------------------------------------ Kanon + Sitzungs-Register
def load_canon(directory=CANON_DIR):
    out = {}
    for p in sorted(Path(directory).glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        bad = validate_definition(d)
        if bad:
            raise ValueError(f"Kanon {p.name} ungueltig: {'; '.join(bad)}")
        if d.get("herkunft") != "canon":
            raise ValueError(f"Kanon {p.name}: herkunft muss canon sein")
        out[d["id"]] = d
    return out


class ActionRegistry:
    """Kanon (Dateien) + vorlaeufige Definitionen dieser Sitzung (eingefroren)."""

    def __init__(self, canon_dir=CANON_DIR, hidden=()):
        self.canon = load_canon(canon_dir)
        self.hidden = set(hidden)
        self.provisional = {}

    def get(self, aid):
        if aid in self.provisional:
            return self.provisional[aid]
        if aid in self.canon and aid not in self.hidden:
            return self.canon[aid]
        return None

    def visible(self):
        ids = sorted((set(self.canon) - self.hidden) | set(self.provisional))
        return [self.get(i) for i in ids]

    def catalog(self):
        """Kompakte Sicht fuer den Planer (id, Name, Beschreibung, Parameter, Herkunft)."""
        out = []
        for d in self.visible():
            out.append({"id": d["id"], "name": d["name"], "beschreibung": d["beschreibung"],
                        "params": {k: {kk: vv for kk, vv in v.items() if kk != "beschreibung"}
                                   for k, v in d.get("params", {}).items()},
                        "herkunft": d.get("herkunft", "canon")})
        return out

    def prepare(self, raw):
        """Rohvorschlag -> (Definition, Probleme). Setzt herkunft=provisional, version=1,
        saeubert die id; vergibt bei Kollision mit anderem Inhalt eine freie id."""
        if not isinstance(raw, dict):
            return None, ["Definition muss ein Objekt sein"]
        d = copy.deepcopy({k: v for k, v in raw.items() if k in TOP_KEYS})
        d.pop("erzaehlung", None)                # Erzaehltexte nur aus dem Kanon
        d["herkunft"], d["version"] = "provisional", 1
        raw_id = str(d.get("id", ""))
        d["id"] = re.sub(r"[^a-z0-9_]", "_", raw_id.lower())[:40]
        why = validate_definition(d)
        if why:
            return None, why
        base, n = d["id"], 1
        while True:
            cur = self.provisional.get(d["id"]) or (
                self.canon.get(d["id"]) if d["id"] not in self.hidden else None)
            if cur is None or fingerprint({**cur, "herkunft": "provisional", "version": 1}) \
                    == fingerprint(d):
                break
            n += 1
            d["id"] = f"{base[:36]}_{n}"
        return d, []

    def freeze(self, d):
        """Definition fuer diese Sitzung einfrieren (idempotent). Rueckgabe: True wenn neu."""
        if d["id"] in self.provisional or (d["id"] in self.canon and d["id"] not in self.hidden):
            return False
        self.provisional[d["id"]] = copy.deepcopy(d)
        return True
