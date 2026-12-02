"""Chronik (#62): das Gedaechtnis der Erzaehlung.

Fakten stammen DETERMINISTISCH aus dem Sim-Log (Ergebnisse der Sim-Grundbausteine und
Zustandsvergleiche), nie aus LLM-Text. Aufbau:

  * kurze Zeilen mit Zeitstempel (Ort/Bewegung, geoeffnet/gefunden, genommen, aufgebrochen,
    angerufen + Ausgang, Luecken, Zustandsaenderungen, Tagwechsel, Infrastruktur-Ausfaelle,
    Laerm als gezaehltes Signal)
  * Bezuege: zuletzt genannte/besuchte Ziele (Ort, Tuer/Schloss, Behaelter, Gegenstand) mit
    ihrem AKTUELLEN Zustand aus dem Sim-Kern - damit "die Tuer", "dort", "das" aufloesbar sind
  * die letzten 4 Erzaehltexte im Wortlaut (Erzaehler knuepft daran an)
  * bei Tagwechsel eine Tageszusammenfassung (deterministisch; ein LLM darf sie nur
    umformulieren, ``summarizer``), die Einzelzeilen des Tages werden dadurch ersetzt

``render`` kuerzt auf ein Token-Budget (aelteste Einzelzeilen zuerst). Uebersetzer und
Erzaehler bekommen dieselbe Chronik. Die Chronik schreibt NIE in den Sim-Zustand.
"""
from __future__ import annotations

from collections import Counter, deque

from . import bodies as BODIES
from . import pets as PETS
from . import sources as SRC
from .names import DE_OTYPE, HUNGER, SLEEPY, THIRST, de, de_text, stage
from .sim import DAY
from .world import LOCKS

NARRATIONS_KEPT = 4
FOCUS_KEPT = 4
CHARS_PER_TOKEN = 3.0          # grobe Schaetzung fuer deutschen Text
NARRATION_CAP = 600            # Zeichen je Erzahltext im Prompt (Wortlaut bleibt erhalten)
LOCK_STATE_DE = {"locked": "verschlossen", "open": "offen", "broken": "aufgebrochen"}


def est_tokens(text):
    return int(len(text) / CHARS_PER_TOKEN) + 1


def _day_of(t):
    return int((t + SRC.START_MIN) // int(DAY))


def _stamp(t):
    return SRC.clock(t)


def _lvl(v, hi=0.5, lo=0.02):
    return "an" if v > hi else ("schwach" if v > lo else "aus")


def infra_state(sim):
    """Infrastruktur-Lage aus dem Sim-Kern (Strom, Wasser, Mobilfunk, Internet)."""
    net = SRC.network(sim)
    power = "an" if sim.power_ok() else ("flackert" if sim.power() > 0 else "aus")
    return {"Strom": power, "Leitungswasser": _lvl(sim.water_pressure()),
            "Mobilfunk": _lvl(net["cellular"], 0.5, 0.05),
            "Internet": _lvl(net["internet"], 0.5, 0.05)}


def snapshot(sim):
    return {"pos": sim.pos, "infra": infra_state(sim),
            "hunger": stage(sim.hunger, HUNGER), "thirst": stage(sim.thirst, THIRST),
            "sleep": stage(sim.sleep_need, SLEEPY), "hp": max(0.0, sim.hp),
            "heard": sim.heard_by_survivors}


def room_name(sim, nid):
    return de_text(sim.world.nodes[nid].name) if nid in sim.world.nodes else str(nid)


_CANON_NAMES = None


def action_label(aid):
    """Deutsche Bezeichnung einer Handlung; nie die interne ID (#108)."""
    global _CANON_NAMES
    if _CANON_NAMES is None:
        try:
            from . import actions as ACT
            _CANON_NAMES = {k: d.get("name") for k, d in ACT.load_canon().items()}
        except Exception:
            _CANON_NAMES = {}
    return _CANON_NAMES.get(aid) or "Handlung"


def lock_name(lid):
    return de_text(LOCKS[lid]["name"]) if lid in LOCKS else str(lid)


def container_label(sim, cid):
    c = sim.world.containers.get(cid)
    return de_text(c.name) if c else str(cid)


PRIM_DE = {"move": "gehen", "open": "öffnen", "take": "nehmen", "drop": "ablegen",
           "force": "aufbrechen", "consume": "verbrauchen", "wait": "warten", "sleep": "schlafen",
           "action": "Handlung", "declare": "festlegen", "wear": "anziehen"}


class Chronicle:
    def __init__(self, summarizer=None):
        self.summarizer = summarizer        # callable(day, fact_lines) -> text|None (LLM, optional)
        self.lines = []                     # (day, text) des laufenden Tages
        self.summaries = []                 # (day, text) abgeschlossener Tage
        self.narrations = deque(maxlen=NARRATIONS_KEPT)
        self.focus = []                     # [(kind, id)] neueste zuerst
        self.day = 0
        self.prev = None
        self.stats = {}                     # day -> Zaehler fuer die deterministische Zusammenfassung
        self.dropped = 0                    # zuletzt beim Rendern gekuerzte Zeilen

    # ------------------------------------------------------------ Schreiben
    def start(self, sim):
        self.prev = snapshot(sim)
        self.day = _day_of(sim.t)
        self.mention("node", sim.pos)

    def _st(self, day=None):
        return self.stats.setdefault(self.day if day is None else day, {
            "orte": [], "geoeffnet": 0, "genommen": Counter(), "aufgebrochen": [],
            "anrufe": 0, "luecken": 0, "laerm": 0.0, "ausfaelle": [], "gescheitert": 0,
            "aktionen": 0})

    def add(self, t, text):
        self.lines.append((self.day, f"[{_stamp(t)}] {text}"))

    def mention(self, kind, ident):
        if not ident:
            return
        key = (kind, ident)
        self.focus = [key] + [f for f in self.focus if f != key]
        self.focus = self.focus[:FOCUS_KEPT]

    def add_narration(self, text):
        if text and text.strip():
            self.narrations.append(text.strip())

    def _roll_days(self, sim, t_end):
        new = _day_of(t_end)
        while self.day < new:
            self._close_day(self.day)
            self.day += 1
            self.add(self.day * int(DAY) - SRC.START_MIN, f"Tagwechsel: Tag {self.day} beginnt.")

    def _close_day(self, day):
        facts = [x for d, x in self.lines if d == day]
        base = self._summary_text(day)
        text = base
        if self.summarizer is not None and facts:
            try:
                alt = self.summarizer(day, facts)
            except Exception:
                alt = None
            if alt:
                text = alt.strip()
        self.summaries.append((day, text))
        self.lines = [(d, x) for d, x in self.lines if d != day]

    def _summary_text(self, day):
        st = self._st(day)
        bits = []
        if st["orte"]:
            bits.append("besucht: " + ", ".join(st["orte"][:6]))
        if st["geoeffnet"]:
            bits.append(f"{st['geoeffnet']} Behälter durchsucht")
        if st["genommen"]:
            bits.append("genommen: " + ", ".join(f"{n}x {de(i)}" for i, n
                                                 in sorted(st["genommen"].items())[:6]))
        if st["aufgebrochen"]:
            bits.append("aufgebrochen: " + ", ".join(st["aufgebrochen"]))
        if st["anrufe"]:
            bits.append(f"{st['anrufe']} Anruf(e) ohne Antwort")
        if st["aktionen"]:
            bits.append(f"{st['aktionen']} Handlung(en)")
        if st["laerm"]:
            bits.append(f"Lärm {st['laerm']:.0f} (nur als Signal vermerkt)")
        if st["gescheitert"]:
            bits.append(f"{st['gescheitert']} gescheiterte(r) Versuch(e)")
        if st["ausfaelle"]:
            bits.append("Ausfälle: " + ", ".join(st["ausfaelle"]))
        return f"Tag {day} (Zusammenfassung): " + ("; ".join(bits) or "ruhig, kaum etwas geschehen") + "."

    def record_turn(self, sim, out, t0, gaps=(), plan=None):
        """Fakten dieses Zuges aus den Sim-Ergebnissen (``out.calls``) und Zustandsvergleichen."""
        self._roll_days(sim, sim.t)
        st = self._st()
        t = t0
        hops = []

        def flush(tt):
            if hops:
                names = [room_name(sim, h) for h in hops]
                self.add(tt, "ging nach " + " → ".join(names))
                for n in names:
                    if n not in st["orte"]:
                        st["orte"].append(n)
                self.mention("node", hops[-1])
                hops.clear()

        for c in out.calls:
            t += c.minutes
            if not c.ok:
                continue
            a = c.args
            if c.prim == "move":
                hops.append(a[0])
                continue
            flush(t - c.minutes)
            if c.prim == "open":
                if str(a[0]).startswith("lock:"):
                    self.add(t, f"schloss {lock_name(a[0][5:])} auf")
                    self.mention("lock", a[0][5:])
                else:
                    found = c.info.get("contents", [])
                    cnt = ", ".join(f"{q}x {de(i)}" for i, q, *_ in found) or "nichts"
                    node = sim.world.containers[a[0]].node if a[0] in sim.world.containers else ""
                    self.add(t, f"durchsuchte {container_label(sim, a[0])} "
                                f"({room_name(sim, node)}): fand {cnt}")
                    st["geoeffnet"] += 1
                    self.mention("container", a[0])
            elif c.prim == "take":
                if a[0] == "tap_water":
                    self.add(t, f"füllte {a[1]} Flasche(n) am Hahn")
                else:
                    self.add(t, f"nahm {a[1]}x {de(a[0])}")
                    st["genommen"][a[0]] += a[1]
                    self.mention("item", a[0])
            elif c.prim == "drop":
                self.add(t, f"legte {a[1]}x {de(a[0])} ab")
            elif c.prim == "force":
                tool = f"mit {de(a[1])}" if a[1] else "ohne Werkzeug"
                noise = c.info.get("noise") or 0
                self.add(t, f"brach {lock_name(a[0])} auf (am Ort: {room_name(sim, c.info.get('at', sim.pos))}; "
                            f"{tool}, {c.minutes:.0f} min"
                            + (", laut" if noise >= 5 else "")
                            + (", verletzte sich dabei" if c.info.get("injured") else "") + ")")
                st["aufgebrochen"].append(lock_name(a[0]))
                self.mention("lock", a[0])
            elif c.prim == "declare":
                n = c.info.get("qty", a[1])
                cid = a[2] if len(a) > 2 else ""
                self.add(t, f"legte fest (Spielerwissen): {n}x {de(a[0])} liegt in "
                            f"{container_label(sim, cid)} ({room_name(sim, sim.world.containers[cid].node) if cid in sim.world.containers else ''})")
            elif c.prim == "wear":
                self.add(t, f"zog {de(a[0])} an")
            elif c.prim == "consume":
                self.add(t, f"konsumierte {a[1]}x {de(a[0])}")
            elif c.prim == "wait":
                self.add(t, f"wartete {c.minutes:.0f} min")
            elif c.prim == "sleep":
                self.add(t, f"schlief {c.minutes / 60:.1f} h")
            elif c.prim == "action":
                facts = [f for f in c.info.get("facts", []) if f]
                st["aktionen"] += 1
                if a and a[0] in ("post_social", "reply_social"):
                    self.add(t, "schrieb im Forum: " + (facts[0][:140] if facts else "?"))
                elif a and a[0] == "call_number":
                    st["anrufe"] += 1
                    self.add(t, "rief an: " + " – ".join(f[:110] for f in facts[:2]))
                else:
                    self.add(t, f"{action_label(a[0] if a else None)}: "
                                + (" ".join(f[:100] for f in facts[:2]) or "ohne Ergebnis"))
        flush(t)
        for rj in out.rejections:
            st["gescheitert"] += 1
            tgt = rj["args"][0] if rj.get("args") else ""
            self.add(sim.t, f"gescheitert: {PRIM_DE.get(rj['prim'], rj['prim'])} "
                            f"{self._name(sim, *self._kind(sim, str(tgt).replace('lock:', '')))}"
                            f": {de_text(rj['reason'])}")
            if rj["prim"] == "force" and tgt in LOCKS:
                self.mention("lock", tgt)
        for g in gaps:
            st["luecken"] += 1
            self.add(sim.t, f"Lücke gemeldet: {g['wish'][:100]}")
        self._diff(sim, st)
        if plan is not None:
            for s in plan.steps:
                if s.prim in ("move", "open", "force") and s.target:
                    tgt = s.target[5:] if str(s.target).startswith("lock:") else s.target
                    kind = ("node" if tgt in sim.world.nodes else
                            "lock" if tgt in LOCKS else
                            "container" if tgt in sim.world.containers else None)
                    if kind and s.prim != "move":
                        self.mention(kind, tgt)

    def _diff(self, sim, st):
        cur = snapshot(sim)
        prev = self.prev or cur
        for k, v in cur["infra"].items():
            if v != prev["infra"][k]:
                self.add(sim.t, f"Infrastruktur: {k} {v}")
                st["ausfaelle"].append(f"{k} {v}")
        for key, label in (("hunger", "Hunger"), ("thirst", "Durst"), ("sleep", "Müdigkeit")):
            if cur[key] != prev[key]:
                self.add(sim.t, f"{label}: {cur[key]}")
        if cur["hp"] < prev["hp"] - 0.01:
            self.add(sim.t, f"Gesundheit gesunken auf {cur['hp']:.0%}")
        if cur["heard"] > prev["heard"]:
            gain = cur["heard"] - prev["heard"]
            st["laerm"] += gain
            self.add(sim.t, f"Lärm gemacht (+{gain:.0f}, gesamt {cur['heard']:.0f}); als Signal "
                            "vermerkt - bisher hat niemand reagiert")
        self.prev = cur

    def record_question(self, sim, topic, target=None):
        """Fragen aendern nichts am Zustand; vermerkt wird nur, WORUM es ging (Bezuege)."""
        if target:
            if target in sim.world.nodes:
                self.mention("node", target)
            elif target in LOCKS:
                self.mention("lock", target)
            elif target in sim.world.containers:
                self.mention("container", target)
            else:
                self.mention("item", target)
        self.add(sim.t, f"gefragt: {topic}" + (f" ({self._name(sim, *self._kind(sim, target))})"
                                               if target else ""))

    def _kind(self, sim, ident):
        if ident in sim.world.nodes:
            return "node", ident
        if ident in LOCKS:
            return "lock", ident
        if ident in sim.world.containers:
            return "container", ident
        return "item", ident

    # ------------------------------------------------------------ Lesen
    def _name(self, sim, kind, ident):
        if kind == "node":
            return room_name(sim, ident)
        if kind == "lock":
            return lock_name(ident)
        if kind == "container":
            return container_label(sim, ident)
        return de(ident)

    def refs(self, sim):
        """Bezuege (neueste zuerst) mit aktuellem Zustand aus dem Sim-Kern - strukturiert."""
        out = []
        for kind, ident in self.focus:
            if kind == "node" and ident not in sim.world.nodes:
                continue
            r = {"kind": {"node": "Ort", "lock": "Tür/Schloss", "container": "Behälter",
                          "item": "Gegenstand"}[kind], "id": ident,
                 "name": self._name(sim, kind, ident)}
            if kind == "lock" and ident in sim.locks:
                r["zustand"] = LOCK_STATE_DE.get(sim.locks[ident], sim.locks[ident])
            if kind == "container":
                r["zustand"] = "durchsucht" if ident in sim.contents else "noch nicht durchsucht"
            if kind == "node":
                r["hier"] = ident == sim.pos
            out.append(r)
        return out

    def knowledge_block(self, sim):
        """Was die Figur WEISS (Welt-Bibel): Tote erst nach Entdeckung. Erzaehler/Uebersetzer
        setzen nichts voraus, was hier nicht steht."""
        d = getattr(sim, "discovered", {"corpses": [], "neighbours": []})
        fam = (f"Familie tot aufgefunden ({len(d['corpses'])})" if d["corpses"]
               else "Familie noch nicht entdeckt")
        nb = "Nachbarn tot aufgefunden" if d["neighbours"] else "Nachbarn unbekannt"
        body = BODIES.knowledge_line(sim)
        pets = PETS.knowledge_line(sim)
        out = f"Wissen: {fam}; {nb}." + (f" {body}" if body else "") + (f" {pets}" if pets else "")
        prof = getattr(sim, "profile", None)
        if prof is not None:
            out = prof.compact(sim.known_members()) + chr(10) + out
        return out

    def reads_block(self, sim, n=6):
        """Gelesenes im WORTLAUT (nicht nur Titel) + offene Bitten mit Frist, aus dem Sim-Kern:
        so beantworten Fragen ("was schreibt das Wetterdienst?") sich aus dem Gedaechtnis und
        der Erzaehler kann Bekanntes kurz halten."""
        from . import survivors as SURV
        parts = []
        rd = getattr(sim, "reads", [])
        if rd:
            parts.append("Bereits gelesen (Wortlaut, neueste zuletzt):\n" + "\n".join(
                f"- [{SURV.hhmm(r['t'])}] {r['von']}: {r['text'][:200]}" for r in rd[-n:]))
        qs = [q for q in SURV.requests_known(sim) if q["status"] in ("offen", "zugesagt")]
        if qs:
            parts.append("Offene Bitten: " + "; ".join(
                f"{q['von']} ({q['kind']}, Frist {q['frist']}, Stand {q['status']})" for q in qs))
        return "\n".join(parts)

    def recent(self, n=8):
        return [x for _, x in self.lines][-n:]

    def render(self, sim, budget_tokens=900, ids=True):
        """Chronik-Text fuer Uebersetzer und Erzaehler, gekuerzt auf ``budget_tokens``."""
        head = (f"Jetzt: {_stamp(sim.t)} | Ort: {room_name(sim, sim.pos)}")
        refs = self.refs(sim)
        ref_txt = ""
        if refs:
            parts = []
            for r in refs:
                z = f", {r['zustand']}" if r.get("zustand") else (
                    ", hier" if r.get("hier") else "")
                parts.append(f"{r['name']} ({r['kind']} {r['id']}{z})" if ids
                             else f"{r['name']} ({r['kind']}{z})")
            ref_txt = ("Bezüge, neueste zuerst (\"die Tür\", \"dort\", \"das\" meinen zuerst "
                       "diese): " + "; ".join(parts))
        reads = (self.knowledge_block(sim) + "\n" + self.reads_block(sim)).strip()
        narr = ""
        if self.narrations:
            narr = "Letzte Erzähltexte (wörtlich, neueste zuletzt):\n" + "\n".join(
                f"- {n[:NARRATION_CAP]}" for n in self.narrations)
        fixed = [head] + ([ref_txt] if ref_txt else []) + ([reads] if reads else [])
        summ = [t for _, t in self.summaries]
        budget = int(budget_tokens * CHARS_PER_TOKEN)
        used = sum(len(x) + 1 for x in fixed) + len(narr) + 1
        # Zusammenfassungen: neueste zuerst behalten, aelteste zuerst opfern
        keep = []
        for t in reversed(summ):
            if used + len(t) + 1 <= budget * 0.5 + len(head):
                keep.append(t)
                used += len(t) + 1
        keep.reverse()
        body = []
        dropped = 0
        for k, (_, x) in enumerate(reversed(self.lines)):
            if used + len(x) + 1 > budget:
                dropped = len(self.lines) - k      # alles Aeltere faellt weg
                break
            body.append(x)
            used += len(x) + 1
        body.reverse()
        self.dropped = dropped
        parts = list(fixed)
        if keep:
            parts.append("Frühere Tage:\n" + "\n".join(keep))
        if dropped:
            parts.append(f"(… {dropped} ältere Einträge gekürzt)")
        if body:
            parts.append("Ereignisse (heute):\n" + "\n".join(body))
        if narr:
            parts.append(narr)
        return "\n".join(parts)
