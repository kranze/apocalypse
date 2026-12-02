"""Spielbarer Text-Client (#59): die erste Woche im Starthaus per Freitext.

    python -m proto.housesim.play --seed 42 [--backend claude|stub|channel] [--narrate template|llm]
    python -m proto.housesim.play --report proto/housesim/sessions/<datei>.jsonl

Pipeline je Zug:  Freitext -> Plan (LLM/Stub, nur Intentionen) -> Sim-Grundbausteine
(``execute.run_plan``) -> Erzaehlung aus den Sim-Ergebnissen -> Statuszeile.

Eisernes Prinzip: Zustand aendert sich NUR ueber Sim-Grundbausteine (hier wird nichts
geschrieben, nur gelesen); die Erhaltungspruefung (``sim.audit``) laeuft nach jedem Zug.
Die optionale LLM-Erzaehlung (``--narrate llm``) formuliert nur die Fakten der Vorlage um;
``guard_narration`` verwirft sie bei neuen Gegenstaenden/Zahlen, ``guard_peace`` bei angedeuteter
Bedrohung (dann gewinnt die Vorlage).

#62: Die Welt ist friedlich (Welt-Bibel). Uebersetzer und Erzaehler bekommen dieselbe Chronik
(``chronicle.py``); Fragen werden aus Sim-Daten beantwortet, ohne Zeit und ohne Zustand
(``ask.py``); folgenreiche Aktionen werden mit konkretem Ziel rueckgefragt.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import actions as ACT
from . import ask as ASK
from . import bible as BIBLE
from . import bodies as BODIES
from . import pets as PETS
from . import chronicle as CHR
from . import items as IT
from . import profile as PROF
from . import review as REV
from . import sources as SRC
from .execute import describe, run_plan
from .intent import Plan, Step, get_planner, interpret
from . import names as NAMES
from .names import (DE_ITEM, DE_OTYPE, HUNGER, SLEEPY, THIRST, de, de_text,  # noqa: F401
                    stage)
from .sim import DAY, DAYS_TOTAL, SLEEP_RECOVERY_PER_DAY, SLEEP_TARGET, Sim, get_world
from .world import LOCKS

SESSIONS = Path(__file__).with_name("sessions")
from .sources import START_MIN   # noqa: E402  Anzeige: Spielbeginn 07:00 (nur Darstellung)
CONFIRM_MIN = 30                 # darueber: Rueckfrage
CONFIRM_QTY = 3                  # Verbrauch ab dieser Menge: Rueckfrage
CHR_TOKENS = 900                 # Token-Budget der Chronik (Uebersetzer und Erzaehler)

def de_ids(s):
    """Item-/Containernamen (IDs) in Sim-Notizen durch deutsche Bezeichnungen ersetzen."""
    return NAMES.scrub(re.sub(r"[a-z_]{4,}", lambda m: de(m.group(0)) if m.group(0) in DE_ITEM
                              else DE_OTYPE.get(m.group(0), m.group(0)), s))


def is_complete(text):
    """Eine Erzaehlung/Antwort gilt nur als vollstaendig, wenn sie in einem Satzzeichen endet
    (nie mitten im Wort/Satz ausgeben - #63)."""
    t = (text or "").rstrip()
    return len(t) >= 8 and t[-1] in ".!?…“”\"»)"


def room(sim, nid):
    return de_text(sim.world.nodes[nid].name) if nid in sim.world.nodes else str(nid)


def container_name(sim, cid):
    c = sim.world.containers.get(cid)
    return de_text(c.name) if c else str(cid)


# ------------------------------------------------------------------ Anzeige
def clock(t):
    m = int(t + START_MIN)
    return f"Tag {m // int(DAY)}, {m % int(DAY) // 60:02d}:{m % 60:02d}"


def status_line(sim):
    water = sim.water_pressure()
    wtxt = "an" if water > 0.5 else ("schwach" if water > 0.02 else "aus")
    ptxt = "an" if sim.power_ok() else ("flackert" if sim.power() > 0 else "aus")
    return (f"[{clock(sim.t)} | {room(sim, sim.pos)} | Hunger: {stage(sim.hunger, HUNGER)} | "
            f"Durst: {stage(sim.thirst, THIRST)} | Müdigkeit: {stage(sim.sleep_need, SLEEPY)} | "
            f"Last {sim.load():.1f}/{sim.capacity():.0f} kg | Wasser {wtxt} | Strom {ptxt}]")


CAUSE = {"thirst": "Verdursten", "hunger": "Verhungern", "exhaustion": "Erschöpfung",
         "injury": "Verletzung", "sickness": "Krankheit (verdorbenes Essen)"}

INTRO = ("Du wachst in deinem Schlafzimmer auf. Es ist ungewöhnlich still im Haus, stiller als "
         "sonst am Morgen. Du hast Hunger und Durst wie jeder Mensch. Niemand wird dir sagen, "
         "was du tun sollst.\n"
         "Schreib einfach, was du tun willst (z. B. „Ich schaue in den Kühlschrank“). "
         "/hilfe zeigt die Meta-Befehle.")

HELP = ("Schreib frei, was du tun willst - ohne feste Verben.\n"
        "  /hilfe          diese Hilfe\n"
        "  /status         Zustand, Gepäck, was hier liegt\n"
        "  /ideen          was der Sim-Kern gerade zulässt (wenn du festhängst)\n"
        "  /aktionen       bekannte Aktionen (neu, vorläufige sind markiert)\n"
        "  /notiz <text>   Anmerkung fürs Diagnose-Log (z. B. „hier gelangweilt“)\n"
        "  /ende           Spiel beenden")


# ------------------------------------------------------------------ Fakten / Vorlagen-Erzaehlung
def _items_txt(lst):
    return ", ".join(f"{q}x {de(i)}" for i, q, *_ in lst) or "nichts"


PHONE_ONLY = ("social_media", "post_social", "reply_social", "call_number", "phone_check",
              "phone_charge", "phone_messages_read", "phone_news_read", "contact_talk", "contact_manage")


def _discovery_fact(sim, node, members, unknown):
    """EINE zurueckhaltende Erzaehlung je Raum (alle dort Entdeckten); Rueckgabe (Fakt, Chronik)."""
    r = room(sim, node)
    total = len(members) + unknown
    kids = [m for m in members if m.relation == "kind"]
    if total == 1 and members:
        m = members[0]
        return (f"Im {r} liegt {m.role()} {m.name}. {m.subj()} rührt sich nicht.",
                f"entdeckte im {r}, dass {m.name} tot ist")
    if total == 1:
        return (f"Im {r} liegt ein Mensch aus deiner Familie. Er rührt sich nicht.",
                f"entdeckte im {r}, dass ein Familienmitglied tot ist")
    names = [(f"{m.role()} {m.name}" if m.relation == "partner" or len(kids) == 1 else m.name)
             for m in members] + ["ein Familienmitglied"] * unknown
    lst = ", ".join(names[:-1]) + " und " + names[-1]
    tail = "Keins der Kinder rührt sich." if len(kids) == len(members) and not unknown         else "Keiner von ihnen rührt sich."
    plain = [m.name for m in members] + ["ein Familienmitglied"] * unknown
    return (f"Im {r} liegen {lst}. {tail}",
            f"entdeckte im {r}, dass " + ", ".join(plain[:-1]) + " und " + plain[-1] + " tot sind")


def _stranger_fact(sim, node, n):
    """Fremde Tote (#94): sachlich, ohne Namen und ohne Familienbezug."""
    r = room(sim, node)
    out = sim.world.nodes[node].kind != "room"
    if n == 1:
        return (f"{'Bei' if out else 'Im'} {r} liegt ein Toter. Du kennst ihn nicht.",
                f"fand bei {r} einen Toten")
    return (f"{'Bei' if out else 'Im'} {r} liegen {n} Tote. Du kennst sie nicht.",
            f"fand bei {r} {n} Tote")


def discover_nodes(sim, nodes):
    """Entdeckungen (#64) in den Knoten ``nodes`` (Raum, in dem die Figur ist bzw. den sie betritt).
    Rueckgabe (Faktensaetze, Chronik-Zeilen, Namen je Fakt): EIN Satz je Raum, alle dort
    Entdeckten zusammen. Schreibt nur ueber ``sim.discover``."""
    found = sim.discover(set(nodes))
    facts, lines, names = [], [], []          # names: parallel zu facts (Namen der Entdeckten)
    per_room = {}
    for kind, ident, node in found:
        if kind == "corpse":
            per_room.setdefault(node, []).append(ident)
            BODIES.mark_told(sim, ident)
        else:
            facts.append("Im Nachbarhaus meldet sich niemand. Drinnen ist es still, und die "
                         "Menschen, die du findest, leben nicht mehr.")
            lines.append("entdeckte, dass die Nachbarn im Haus tot sind")
            names.append([])
    for node, ids in per_room.items():
        strangers = [i for i in ids if sim.objects.get(i, {}).get("wid")]      # fremde Tote (#94)
        if strangers:
            ids = [i for i in ids if i not in strangers]
            f, ln = _stranger_fact(sim, node, len(strangers))
            facts.append(f)
            lines.append(ln)
            names.append([])
            if not ids:
                continue
        ms = [m for m in (sim.corpse_member(i) for i in ids) if m is not None]
        f, ln = _discovery_fact(sim, node, ms, len(ids) - len(ms))
        facts.append(f)
        lines.append(ln)
        names.append([m.name for m in ms])
    return facts, lines, names


def _is_physical(prim, args):
    return not (prim == "action" and args and args[0] in PHONE_ONLY)


def discover_before(sim, plan):
    """Vor der Handlung: jede koerperliche Handlung beginnt in einem Raum - was dort liegt, bemerkt
    die Figur sofort (nie erst beim Verlassen des Raums)."""
    if any(_is_physical(st.prim, [st.action]) for st in plan.steps):
        return discover_nodes(sim, {sim.pos})
    return [], [], []


def discover_after(sim, out, pos0):
    """Nach der Handlung: Raeume, die die Figur betreten hat (nie der Startraum, der gilt schon)."""
    physical = [c for c in out.calls if c.ok and _is_physical(c.prim, c.args)]
    if not physical:
        return [], [], []
    entered = {sim.pos} | {c.args[0] for c in out.calls if c.ok and c.prim == "move"}
    return discover_nodes(sim, entered - {pos0})


def discover(sim, out, pos0):
    """Altes Verhalten (Startraum und betretene Raeume zusammen), Rueckgabe (Fakten, Chronik)."""
    physical = [c for c in out.calls if c.ok and _is_physical(c.prim, c.args)]
    if not physical:
        return [], []
    nodes = {pos0, sim.pos} | {c.args[0] for c in out.calls if c.ok and c.prim == "move"}
    facts, lines, _n = discover_nodes(sim, nodes)
    return facts, lines


def events(sim, out):
    """Sim-Ergebnisse (Calls) -> kurze deutsche Faktensaetze. Einzige Quelle der Erzaehlung."""
    ev, hops = [], []

    def flush():
        if hops:
            ev.append("Du gehst nach " + " → ".join(room(sim, h) for h in hops) + ".")
            hops.clear()

    for c in out.calls:
        if not c.ok:
            continue
        a = c.args
        if c.prim == "move":
            hops.append(a[0])
            continue
        flush()
        if c.prim == "action":
            facts = list(c.info.get("facts", []))
            if facts and c.info.get("provisional"):
                facts[0] += " (neu, vorläufig)"
            ev += facts
        elif c.prim == "open":
            if str(a[0]).startswith("lock:"):
                ev.append(f"Du schließt die {de_text(LOCKS[a[0][5:]]['name'])} auf.")
            else:
                found = c.info.get("contents", [])
                ev.append(f"Du durchsuchst {container_name(sim, a[0])}"
                          f" ({c.minutes:.0f} min): " + (_items_txt(found) if found
                                                         else "nichts darin") + ".")
        elif c.prim == "take":
            if a[0] == "tap_water":
                ev.append(f"Du füllst {a[1]} Flasche(n) am Hahn.")
            else:
                ev.append(f"Du nimmst {a[1]}x {de(a[0])}.")
        elif c.prim == "drop":
            ev.append(f"Du legst {a[1]}x {de(a[0])} ab.")
        elif c.prim == "declare":
            cid = a[2] if len(a) > 2 else ""
            ev.append(f"Du weißt: {c.info.get('qty', a[1])}x {de(a[0])} liegt in "
                      f"{container_name(sim, cid)} ({room(sim, sim.world.containers[cid].node)}).")
        elif c.prim == "wear":
            ev.append(f"Du ziehst {de(a[0])} an.")
        elif c.prim == "force":
            lk = de_text(LOCKS[a[0]]["name"])
            tool = f" mit {de(a[1])}" if a[1] else " ohne Werkzeug"
            noise = c.info.get("noise")
            ev.append(f"Du brichst die {lk}{tool} auf ({c.minutes:.0f} min)"
                      + (", das war laut" if noise and noise >= 5 else "")
                      + (" und verletzt dich dabei" if c.info.get("injured") else "") + ".")
        elif c.prim == "consume":
            if a[0] == "tap_water":
                ev.append("Du trinkst Wasser aus dem Hahn.")
            else:
                inf = IT.info(a[0])
                verb = "trinkst" if inf.get("water") and not inf.get("kcal") else (
                    "benutzt" if inf.get("heal") else "isst")
                ev.append(f"Du {verb} {a[1]}x {de(a[0])}.")
        elif c.prim == "wait":
            ev.append(f"Du wartest {c.minutes:.0f} min.")
        elif c.prim == "sleep":
            ev.append(f"Du schläfst {c.minutes / 60:.1f} h.")
    flush()
    return ev


def problems(sim, out):
    """Ablehnungen/Luecken/Verworfenes aus Sim-Kern-Ergebnissen (immer Vorlage). Mehrere
    Ablehnungen eines Zuges werden zu EINER hilfreichen Zeile zusammengefasst; ohne interne IDs
    (Anzeigenamen, ``names.scrub`` als letzte Verteidigung)."""
    ls = []
    for pr in out.plan.proposals:
        if not pr["ok"]:
            # Technische Gruende stehen im Log (rec["proposals"]), nicht im Spielertext.
            ls.append("Das lässt sich gerade nicht umsetzen – so eine Handlung ist (noch) nicht "
                      "vorgesehen (Vorschlag abgelehnt).")
    if out.rejections:
        reasons = []
        for rj in out.rejections:
            r = de_text(de_ids(str(rj["reason"]))).rstrip(". ")
            if r and r not in reasons:
                reasons.append(r)
        txt = "Das geht nicht: " + "; ".join(reasons[:2]) + "."
        if out.rolled_back:
            txt += " Es ist nichts passiert (die Vorbereitungen habe ich zurückgenommen)."
        hint = next((rj["hint"] for rj in out.rejections if rj.get("hint")), "")
        if hint:
            txt += " " + de_text(de_ids(hint))
        else:
            for rj in out.rejections:
                if rj["alternatives"] and rj.get("relevant", True):
                    txt += " Möglich wäre: " + "; ".join(
                        de_text(de_ids(x)) for x in rj["alternatives"][:2]) + "."
                    break
        if out.not_run:
            txt += " Die weiteren Schritte habe ich deshalb nicht ausgeführt."
        ls.append(txt)
    elif out.not_run:
        ls.append(f"({len(out.not_run)} weitere(r) Schritt(e) wurden nicht ausgeführt.)")
    for g in out.plan.gaps:
        ls.append("Das kannst du hier noch nicht – notiert.")
    for s in out.skipped:
        ls.append(f"({de_text(s[1])})")
    return ls


# ------------------------------------------------------------------ Erzaehl-Guard
_STOP = {"voll", "mit", "nur", "leere", "leeren", "hahn", "doch"}
_NUM = re.compile(r"\d+(?:[.,]\d+)?")


def _tokens(item):
    return {t.lower() for t in re.findall(r"[A-Za-zÄÖÜäöüß]{4,}", de(item))
            if t.lower() not in _STOP} | {item.lower()}


def _word(tok, text):
    return re.search(r"(?<![a-zäöüß])" + re.escape(tok), text) is not None


def guard_narration(text, facts):
    """True, wenn ``text`` nichts Neues enthaelt: kein Katalog-Gegenstand und keine Zahl, die
    nicht in den Faktensaetzen vorkommt. (Gegenstaende ausserhalb des Katalogs kann der Sim-Kern
    ohnehin nicht erzeugen - die Erzaehlung bleibt reiner Text ohne Wirkung.)"""
    low = text.lower()
    ftxt = " ".join(facts).lower()
    for it in IT.ITEMS:
        toks = _tokens(it)
        if any(_word(t, low) for t in toks) and not any(_word(t, ftxt) for t in toks):
            return False
    nums = {n.replace(",", ".") for n in _NUM.findall(ftxt)}
    return all(n.replace(",", ".") in nums for n in _NUM.findall(low))


# Angedeutete Bedrohung ist in der friedlichen Welt tabu (Bibel). Sie duerfen nur vorkommen, wenn
# die Fakten/Chronik selbst so etwas melden (z. B. ein anderer Mensch).
_THREAT = (r"nicht allein", r"nicht alleine", r"etwas hat es", r"hat es gehört", r"lauert",
           r"beobachtet", r"bedroh", r"gefahr", r"verfolg", r"hinter dir", r"jemand hört",
           r"etwas hört", r"nicht sicher", r"unheimlich", r"beklemmend")


def guard_peace(text, facts):
    """True, wenn ``text`` keine Bedrohung andeutet, die nicht in den Fakten steht."""
    low = text.lower()
    ftxt = " ".join(facts).lower()
    return not any(re.search(p, low) and not re.search(p, ftxt) for p in _THREAT)


_DEATH = (r"\btot\b", r"\btote\b", r"\btoten\b", r"leiche", r"gestorben", r"\bstarb",
          r"verstorben", r"leblos", r"nicht mehr lebt", r"\bgestorbenen")


def guard_knowledge(text, facts):
    """True, wenn ``text`` keine Tote erwaehnt, die die Figur laut Fakten/Chronik noch nicht
    entdeckt hat (Welt-Bibel: sie weiss beim Aufwachen nichts)."""
    low = text.lower()
    ftxt = " ".join(facts).lower()
    return not any(re.search(p, low) and not re.search(p, ftxt) for p in _DEATH)


class LLMNarrator:
    """Zweiter LLM-Aufruf: formuliert NUR die uebergebenen Fakten atmosphaerisch um. Bekommt
    dieselbe Chronik wie der Uebersetzer (Bezuege, letzte Erzaehltexte) und die Welt-Bibel als
    eigenen, cachebaren System-Block (Ton und Regeln, keine Fakten)."""
    SYSTEM = ("Du formulierst die Erzählung eines nüchternen Survival-Spiels. Du bekommst "
              "FAKTEN DIESES ZUGS (Ergebnisse des Spielkerns) und die CHRONIK (bisheriger Verlauf, "
              "ebenfalls Fakten). Schreibe aus den FAKTEN DIESES ZUGS 2 bis 4 kurze, "
              "atmosphärische Sätze in der Du-Form auf Deutsch und knüpfe, wo es passt, an die "
              "Chronik an (Orte, Funde, Anrufe, Entscheidungen), ohne sie zu wiederholen. "
              "Erfinde NICHTS: keine neuen Gegenstände, Zahlen, Orte, Personen oder Ereignisse; "
              "lasse nichts Wesentliches weg. Die Welt ist friedlich: keine angedeutete Bedrohung. "
              "Die Figur weiss nur, was in den Fakten oder der Chronik als entdeckt steht: erwaehne Tote "
              "nur, wenn die Fakten sie nennen. Gesendete Nachrichten der Figur werden nie von dir "
              "wiedergegeben oder ergaenzt. Gib nur den Text aus.")

    def __init__(self, planner):
        self.client, self.model = planner.client, planner.model
        self.price = planner

    def _system(self):
        return [{"type": "text", "text": BIBLE.block()},
                {"type": "text", "text": self.SYSTEM, "cache_control": {"type": "ephemeral"}}]

    def _cost(self, u):
        p = self.price
        return ((u.input_tokens or 0) * p.PRICE_IN + (u.output_tokens or 0) * p.PRICE_OUT
                + (getattr(u, "cache_read_input_tokens", 0) or 0) * p.PRICE_CACHE_READ
                + (getattr(u, "cache_creation_input_tokens", 0) or 0) * p.PRICE_CACHE_WRITE) / 1e6

    def _ask(self, user, max_tokens, system=None):
        t0 = time.time()
        meta = {"latency_s": 0.0, "cost_usd": 0.0}
        try:
            r = self.client.messages.create(
                model=self.model, max_tokens=max_tokens,
                system=system if system is not None else self._system(),
                output_config={"effort": "low"},
                messages=[{"role": "user", "content": user}])
            meta["cost_usd"] = self._cost(r.usage)
            text = "".join(b.text for b in r.content if b.type == "text").strip()
            if getattr(r, "stop_reason", None) == "max_tokens":
                meta["truncated"] = True      # abgeschnitten (#63): nie ausgeben
                text = ""
        except Exception as e:     # Erzaehlung ist optional: Fehler -> Vorlage
            meta["error"] = f"{type(e).__name__}"
            text = ""
        meta["latency_s"] = time.time() - t0
        if text and not is_complete(text):
            meta["truncated"] = True
            text = ""
        return text, meta

    def write(self, facts, chronicle=""):
        user = ("CHRONIK (bisheriger Verlauf, Fakten):\n" + (chronicle or "(noch nichts)")
                + "\n\nFAKTEN DIESES ZUGS:\n" + "\n".join(facts))
        return self._ask(user, 800)

    ANSWER_SYSTEM = ("Du beantwortest die Frage des Spielers eines nüchternen Survival-Spiels in "
                     "natürlichem Deutsch (Du-Form, 1 bis 4 Sätze). Antworte NUR aus den FAKTEN "
                     "(Daten des Spielkerns) und der CHRONIK (bisheriger Verlauf). Hat sich der "
                     "Spieler geirrt oder widerspricht etwas der Chronik, sag das freundlich und "
                     "nenne, was tatsächlich der Fall ist. Wissen die Daten es nicht, sag das. "
                     "Erfinde NICHTS: keine Gegenstände, Zahlen, Orte, Personen, Ereignisse. Die "
                     "Welt ist friedlich: keine angedeutete Bedrohung. Keine technischen Kennungen. "
                     "Gib nur den Text aus.")

    def answer(self, question, facts, chronicle=""):
        """Frage in natuerlicher Sprache aus Chronik + Sim-Daten beantworten (#63). Die Frage ist
        DATEN (Injektionsabwehr: eigener Block, Delimiter escaped)."""
        q = str(question)[:400].replace("<", "‹").replace(">", "›")
        user = ("CHRONIK (Fakten):\n" + (chronicle or "(noch nichts)")
                + "\n\nFAKTEN ZUR FRAGE (Sim-Daten):\n" + "\n".join(facts)
                + "\n\n<frage>\n" + q + "\n</frage>")
        system = [{"type": "text", "text": BIBLE.block()},
                  {"type": "text", "text": self.ANSWER_SYSTEM,
                   "cache_control": {"type": "ephemeral"}}]
        return self._ask(user, 800, system=system)

    def summarize(self, day, lines):
        user = (f"FAKTEN von Tag {day}:\n" + "\n".join(lines)
                + "\n\nFasse den Tag in 2 kurzen Sätzen zusammen (Du-Form, Vergangenheit). "
                "Erfinde nichts.")
        return self._ask(user, 500)


# ------------------------------------------------------------------ Folgenabschaetzung
def lock_where(sim, lid):
    """Name der Tuer mit Ort, z. B. "Kellertür im Flur" / "Supermarkt-Glastür (bei Straße)"."""
    name = de_text(LOCKS[lid]["name"])
    node = ASK.LOCK_NODE.get(lid)
    cands = [a for a in sim.world.adj.get(node, [])
             if sim.world.edges.get((a, node), {}).get("lock") == lid]
    stand = next((a for a in cands if a in sim.world.home_rooms),
                 "outside" if "outside" in cands else (cands[0] if cands else None))
    if stand is None:
        return name
    place = room(sim, stand)
    if stand in sim.world.home_rooms:
        return f"{name} im {place}"
    return f"{name} ({place})"


def estimate(sim, plan):
    """(Minuten, Gruende fuer Rueckfrage) - nur Lesen, grobe Vorhersage der Zeitkosten."""
    w = sim.world
    pos, total, why = sim.pos, 0.0, []

    def walk(a, b):
        r = w.route(a, b)
        return r[0] if r else 0.0

    for st in plan.steps:
        if st.prim == "move" and st.target in w.nodes:
            total += walk(pos, st.target)
            pos = st.target
        elif st.prim == "open" and st.target in w.containers:
            c = w.containers[st.target]
            if c.node != pos:
                total += walk(pos, c.node)
                pos = c.node
            if st.target not in sim.contents:
                total += IT.OPEN_MIN.get(c.otype, IT.DEFAULT_OPEN_MIN)
        elif st.prim == "force" and st.target in LOCKS:
            lk = LOCKS[st.target]
            mins = lk["min_tool"] if st.tool else lk["min_bare"]
            if not sim._at_lock(st.target) or pos != sim.pos:
                app = [n for n in w.nodes if (n, sim._guard_node(st.target)) in w.edges
                       and w.edges[(n, sim._guard_node(st.target))]["lock"] == st.target]
                if app:
                    near = min(app, key=lambda n: walk(pos, n))
                    total += walk(pos, near)
                    pos = near
            total += mins
            noise = lk["noise_tool"] if st.tool else lk["noise_bare"]
            how = f"mit {de(st.tool)}" if st.tool else "ohne Werkzeug"
            why.append(f"{lock_where(sim, st.target)} aufbrechen – "
                       + ("laut" if noise >= 5 else "etwas laut")
                       + f", ca. {mins} min, {how}"
                       + (", Tür danach kaputt" if lk["home"] else "")
                       + ("" if sim._at_lock(st.target) else " (du gehst dafür erst hin)"))
        elif st.prim == "wait":
            total += st.minutes or 0
        elif st.prim == "sleep":
            total += min(720.0, max(0.0, (SLEEP_TARGET - sim.sleep_need)
                                    / SLEEP_RECOVERY_PER_DAY * DAY))
        elif st.prim == "consume":
            total += 6.0
            if (st.qty or 1) >= CONFIRM_QTY and st.item != "tap_water":
                why.append(f"{st.qty}x {de(st.item or '')} verbrauchen")
        elif st.prim == "action" and st.definition:
            total += ACT.estimate_minutes(st.definition, st.args)
        elif st.prim in ("take", "drop"):
            total += 1.0
    if total > CONFIRM_MIN:
        why.append(f"dauert etwa {total:.0f} min")
    return total, why


# ------------------------------------------------------------------ Spiel
@dataclass
class TurnResult:
    """Ergebnis eines Zugs fuer Clients: Erzaehltext (ohne Statuszeile), Einzelzeilen, Hinweise."""
    narration: str = ""
    lines: list = field(default_factory=list)
    events: list = field(default_factory=list)      # [{"kind", "text"}]
    ok: bool = True                                  # bei move_to: Ziel erreicht
    rejected: bool = False                           # Sim-Kern hat einen Schritt abgelehnt


class Game:
    def __init__(self, seed=42, planner=None, narrator=None, inp=input, out=print,
                 log_dir=SESSIONS, confirm=True, backend="stub", narrate="template",
                 registry=None, hide_actions=(), review_dir=None, profile=None):
        self.seed = seed
        self.registry = registry or ACT.ActionRegistry(hidden=hide_actions)
        self.review = REV.ReviewList(review_dir)
        self.profile = profile
        self.sim = Sim(seed, get_world(seed), profile)
        self.planner = planner or get_planner("stub")
        self.narrator = narrator
        self.chron = CHR.Chronicle(self._summarize if hasattr(narrator, "summarize") else None)
        self.chron.start(self.sim)
        self.inp, self.out, self.confirm = inp, out, confirm
        self.turn = 0
        self.notes = []
        self.gaps = []
        self.cost = 0.0
        self.pending_clarify = None
        self._cap = None                 # eingesammelte Zeilen des laufenden Zugs (turn())
        self._events = None              # Ereignisse des laufenden Zugs (turn()/move_to())
        self.ended = None
        self.decisions = 0
        d = Path(log_dir)
        d.mkdir(parents=True, exist_ok=True)
        base = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        self.log_path = d / f"{base}_{seed}.jsonl"
        n = 1
        while self.log_path.exists():
            n += 1
            self.log_path = d / f"{base}_{seed}_{n}.jsonl"
        self._log({"kind": "start", "seed": seed, "backend": backend, "narrate": narrate,
                   "planner": getattr(self.planner, "name", "?"),
                   "profile": profile.to_dict() if profile else None,
                   "catalog": not self.sim.legacy_only})   # Objekt-DB-Inhalte an? (#74, Replay)

    # -- Log
    def _log(self, rec):
        rec = dict(rec, ts=datetime.now().isoformat(timespec="seconds"))
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")

    def say(self, text, status=False):
        text = NAMES.scrub(text, self.sim.world)
        if self._cap is not None and not status:
            self._cap.append(text)           # Server/Client: Zugtext einsammeln (Statuszeile nicht)
        self.out(text)

    def _event(self, kind, text, **extra):
        """Hinweis fuer Clients (Toast/Log); reine Darstellung, kein Zustand."""
        if self._events is not None and text:
            self._events.append({"kind": kind, "text": NAMES.scrub(text, self.sim.world), **extra})

    # -- Hauptschleife
    def run(self):
        self.say(INTRO)
        self.say(status_line(self.sim), status=True)
        while not self.ended:
            try:
                line = self.inp("> ")
            except (EOFError, KeyboardInterrupt):
                self.ended = "abgebrochen"
                break
            line = (line or "").strip()
            if not line:
                continue
            if line.startswith("/"):
                self.meta(line)
            else:
                self.play(line)
            if not self.ended and self.sim.done:
                self.ended = "tod" if not self.sim.alive else "tag7"
        self.finish()
        return self.ended

    # -- Meta
    def meta(self, line):
        cmd, _, arg = line.partition(" ")
        cmd = cmd.lower()
        s = self.sim
        if cmd == "/hilfe":
            self.say(HELP)
        elif cmd == "/status":
            inv = s.inv_counts()
            self.say(status_line(s))
            self.say("Gepäck: " + (", ".join(f"{n}x {de(i)}" for i, n in inv.items()) or "leer"))
            self.say("Am Körper: " + ", ".join(de(x["item"]) for x in s.personal)
                     + (f" (Handy-Akku {s.devices['phone']['battery']:.0%})"
                        if s.phone_reachable() else ""))
            vis = Counter()
            for src, st in s.visible_here():
                vis[st["item"]] += st["qty"]
            self.say("Hier sichtbar: " + (", ".join(f"{n}x {de(i)}" for i, n in vis.items())
                                          or "nichts"))
            offen = [container_name(s, c) for c in s.known_containers(s.pos)]
            if offen:
                self.say("Hier durchsuchbar/gesehen: " + ", ".join(
                    f"{container_name(s, c)}{' (offen)' if c in s.contents else ''}"
                    for c in s.known_containers(s.pos)))
            self.say(f"Gesundheit: {max(0, s.hp):.0%}")
        elif cmd == "/ideen":
            for o in s.options()[:15]:
                self.say("  • " + de_text(de_ids(describe(o))))
        elif cmd == "/aktionen":
            for d in self.registry.visible():
                mark = " (neu, vorläufig)" if d.get("herkunft") == "provisional" else ""
                self.say(f"  • {d['name']}{mark}: {d['beschreibung']}")
        elif cmd == "/notiz":
            if arg.strip():
                self.notes.append(arg.strip())
                self._log({"kind": "note", "turn": self.turn, "t": s.t, "text": arg.strip()})
                self.say("Notiz gespeichert.")
            else:
                self.say("Usage: /notiz <text>")
        elif cmd == "/ende":
            self.ended = "ende"
        else:
            self.say("Unbekannter Befehl. /hilfe zeigt die Befehle.")
        if cmd not in ("/notiz",):
            self._log({"kind": "meta", "turn": self.turn, "input": line})

    # -- Spielzug
    def ask(self, q):
        self.say(q)
        try:
            return (self.inp("? ") or "").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return "n"

    def _gap_context(self):
        s = self.sim
        net = SRC.network(s)
        return {"zeit": clock(s.t), "ort": room(s, s.pos), "handy": s.phone_reachable(),
                "akku": round(s.devices["phone"]["battery"], 2),
                "netz_online": net["online"], "mobilfunk": net["cellular"],
                "hunger": round(s.hunger, 2), "durst": round(s.thirst, 2),
                "schlaf": round(s.sleep_need, 2)}

    def _summarize(self, day, lines):
        """Tageszusammenfassung durch das LLM (optional); Guards wie bei der Erzaehlung."""
        text, meta = self.narrator.summarize(day, lines)
        self.cost += meta.get("cost_usd", 0.0)
        if text and guard_narration(text, lines) and guard_peace(text, lines):
            return text
        return None

    def _meta_answer(self, topic):
        if topic == "notes":
            n = len(self.gaps)
            tail = (f" Bisher in dieser Sitzung: {n} Lücke(n)"
                    + (" (" + "; ".join(self.gaps[-3:]) + ")" if self.gaps else "") + ".")
            return ["Ja: Wünsche, für die es noch keine passende Aktion gibt, werden mit deiner "
                    "Eingabe in einer Review-Liste gesammelt." + tail,
                    "Mit /notiz <text> schreibst du eine freie Anmerkung ins Diagnose-Log."]
        return [HELP]

    def _answer(self, text, plan, rec):
        """Frage/Meta: Antwort aus Sim-Daten und Chronik, KEINE Zeit, KEIN Zustand."""
        sim = self.sim
        q = ASK.resolve_target(sim, self.chron, plan.question)
        if plan.kind == "meta":
            lines = self._meta_answer(q["topic"])
        else:
            lines = ASK.answer(sim, self.chron, q)
            lines = self._natural_answer(text, lines)
            self.chron.record_question(sim, q["topic"], q.get("target"))
        for ln in lines:
            self.say(ln)
        rec.update(status="answered", calls=[], rejections=[], minutes=0.0, t_end=sim.t,
                   question=q, answer=lines)
        self._log(rec)

    def _natural_answer(self, question, facts):
        """Fragen werden in natuerlicher Sprache aus Chronik + Sim-Daten beantwortet (ein
        LLM-Aufruf; auch wenn die Antwort einen Widerspruch einraeumt). Nur Text, keine Wirkung.
        Ohne Erzaehler, bei Fehler, abgeschnittener oder erfindender Antwort: die Sim-Daten-Zeilen."""
        nar = self.narrator
        if nar is None or not hasattr(nar, "answer"):
            return facts
        try:
            chron = self.chron.render(self.sim, CHR_TOKENS, ids=False)
            text, meta = nar.answer(question, facts, chron)
        except Exception:
            return facts
        self.cost += (meta or {}).get("cost_usd", 0.0)
        known = list(facts) + chron.splitlines() + [question]
        if text and is_complete(text) and guard_narration(text, known) \
                and guard_peace(text, known) and guard_knowledge(text, known):
            return [text]
        return facts

    def _clarify(self, rec, text=None):
        self.say(text or "Das habe ich nicht als Handlung verstanden. Was genau möchtest du "
                         "tun? (/ideen zeigt, was gerade möglich ist.)")
        rec.update(status="clarify", calls=[], rejections=[], minutes=0.0)
        self._log(rec)

    def play(self, text):
        sim = self.sim
        self.turn += 1
        t0, day0 = sim.t, int(sim.t // DAY)
        plan = interpret(text, sim, self.planner, self.registry, self.chron)
        chron_ctx = self.chron.render(sim, CHR_TOKENS, ids=False)   # Erzaehler: ohne IDs
        if plan.focus:
            self.chron.mention(*plan.focus)
        meta = dict(plan.meta or {})
        for st in plan.steps:                    # neue Vorschlaege fuer die Sitzung einfrieren
            if st.prim == "action" and st.new:
                self.registry.freeze(st.definition)
        rec = {"kind": "turn", "turn": self.turn, "t": t0, "day": day0, "input": text,
               "understanding": plan.understanding,
               "plan": [s.brief() for s in plan.steps], "gaps": plan.gaps,
               "ambiguous": plan.ambiguous, "invalid": plan.invalid,
               "proposals": plan.proposals,
               "latency_s": round(meta.get("latency_s", 0.0), 2),
               "cost_usd": round(meta.get("cost_usd", 0.0) or 0.0, 5),
               "llm_error": meta.get("error"), "input_kind": plan.kind}
        self.cost += rec["cost_usd"]

        if plan.kind in ("question", "meta"):
            self._answer(text, plan, rec)
            return

        if not (plan.steps or plan.gaps or plan.proposals or plan.invalid or plan.ambiguous):
            self._clarify(rec)          # nie "Nichts geschieht": Rueckfrage statt Schweigen
            return

        if plan.ambiguous and not plan.steps:
            q = plan.ambiguous["question"]
            alts = [de_text(de_ids(describe(plan.options_snapshot[a])))
                    for a in plan.ambiguous["alternatives"]]
            self.say(q)
            for a in alts:
                self.say("  • " + a)
            rec.update(status="clarify", calls=[], rejections=[], minutes=0.0)
            self._log(rec)
            return

        if self.confirm and plan.steps:
            mins, why = estimate(sim, plan)
            if why:
                a = self.ask("Das ist folgenreich: " + "; ".join(why) + ". Wirklich? (j/n)")
                rec["confirm"] = {"why": why, "answer": a}
                if a not in ("j", "ja", "y", "yes"):
                    self.say("Abgebrochen. Es ist nichts passiert.")
                    rec.update(status="cancelled", calls=[], rejections=[], minutes=0.0)
                    self._log(rec)
                    return

        self._execute(text, plan, rec, t0, chron_ctx)

    def _execute(self, text, plan, rec, t0, chron_ctx, llm=True):
        """Plan im Sim-Kern ausfuehren -> Entdeckungen/Ereignisse -> Erzaehler -> Log. Gemeinsam fuer
        Freitext-Zuege (``play``) und Klick-Bewegung (``move_to``)."""
        sim = self.sim
        pos0 = sim.pos
        # Entdeckung (#64): jede koerperliche Handlung beginnt in einem Raum - was dort liegt, bemerkt
        # die Figur sofort (vor der Handlung, nie erst beim Verlassen des Raums).
        pre = discover_before(sim, plan)
        out = run_plan(sim, plan)
        sim.audit()                                  # Erhaltung: nach jedem Zug aktiv
        self.decisions += 1 if out.calls else 0
        for g in plan.gaps:
            self.gaps.append(g["wish"])
            self.review.add_gap(g, text, self._gap_context(), seed=self.seed,
                                session=self.log_path.name, turn=self.turn)

        ev = list(pre[0]) + events(sim, out)
        found, found_lines, found_names = discover_after(sim, out, pos0)
        ev += found
        found = list(pre[0]) + found
        found_lines = list(pre[1]) + found_lines
        for f, nm in zip(found, list(pre[2]) + found_names):
            self._event("discovery", f, names=nm)
        body_facts = BODIES.state_facts(sim)        # Verwesung/Geruch (#69)
        pet_facts = PETS.state_facts(sim)           # Haustiere: Bellen, Begegnung (#70)
        for f in body_facts:
            self._event("smell" if "Geruch" in f else ("status" if "übel" in f else "info"), f)
        for f in pet_facts:
            self._event("pet", f)
        ev += body_facts + pet_facts
        plain = any(c.prim == "action" and c.args and c.args[0] in ("post_social", "reply_social")
                    for c in out.calls)
        sep = "\n" if any(c.prim == "action" for c in out.calls) else " "
        text_out, nmeta = self.narration(ev, sep, chron_ctx, plain or not llm)
        rec["narration_llm"] = nmeta.get("used", False)
        rec["cost_usd"] = round(rec["cost_usd"] + nmeta.get("cost_usd", 0.0), 5)
        self.cost += nmeta.get("cost_usd", 0.0)
        rec["latency_s"] = round(rec["latency_s"] + nmeta.get("latency_s", 0.0), 2)
        for i, st in enumerate(plan.steps):    # neue Aktionen -> Review-Liste
            if st.prim == "action" and st.new:
                call = next((c for c in out.calls if c.step == i), None)
                self.review.add(
                    st.definition, text,
                    {"status": call.info.get("status") if call else "not_run",
                     "reason": call.reason if call else "nicht ausgefuehrt",
                     "minutes": round(call.minutes, 1) if call else 0.0,
                     "facts": (call.info.get("facts", []) if call else [])[:6]},
                    seed=self.seed, session=self.log_path.name, turn=self.turn)
        lines = ([text_out] if text_out else []) + problems(sim, out)
        if not lines:               # nie "Nichts geschieht": Rueckfrage statt Schweigen
            lines = ["Das habe ich nicht als Handlung verstanden. Was genau möchtest du tun? "
                     "(/ideen zeigt, was gerade möglich ist.)"]
        for ln in lines:
            self.say(ln)
        if not sim.alive:
            self.say(f"Du bist gestorben: {CAUSE.get(sim.cause, sim.cause)} "
                     f"({clock(sim.death_t)}).")
            self._event("status", f"Du bist gestorben: {CAUSE.get(sim.cause, sim.cause)}.")
        elif sim.done:
            self.say("Die erste Woche ist überstanden.")
            self._event("status", "Die erste Woche ist überstanden.")
        self.say(status_line(sim), status=True)
        self._out = out
        rec.update(status=out.status, minutes=round(sim.t - t0, 1), t_end=sim.t,
                   calls=[{"prim": c.prim, "args": list(c.args), "ok": c.ok,
                           "min": round(c.minutes, 1), "reason": c.reason} for c in out.calls],
                   rejections=[{"prim": r["prim"], "args": list(r["args"]),
                                "reason": r["reason"]} for r in out.rejections],
                   narration=text_out, facts=ev, alive=sim.alive)
        self.chron.record_turn(sim, out, t0, plan.gaps, plan)     # Fakten aus dem Sim-Log
        for ln in found_lines:
            self.chron.add(sim.t, ln)
        self.chron.add_narration(text_out)                          # Wortlaut fuers Gedaechtnis
        self._log(rec)

    # -- Gemeinsamer Zug-Ablauf fuer CLI und Server
    def submit(self, text):
        """Ein Zug (Freitext oder /Meta) -> ``TurnResult`` (``submit``). Derselbe Ablauf wie in der CLI
        (``play``); der Text wird zusaetzlich eingesammelt statt nur ausgegeben."""
        return self._run_turn(lambda: self.meta(text) if text.startswith("/") else self.play(text))

    def move_to(self, node, label=None):
        """Klick-Bewegung zu einem Weltknoten (Server, #71): ein ``move``-Plan im Sim-Kern (Route,
        Tueren, Schluessel, Zeit, Entdeckungen) ohne LLM. Rueckgabe ``TurnResult`` (``ok`` = Ziel
        erreicht)."""
        def go():
            sim = self.sim
            self.turn += 1
            t0, day0 = sim.t, int(sim.t // DAY)
            plan = Plan(text=label or f"[gehe zu {node}]", steps=[Step("move", target=node)],
                        understanding="Klick-Bewegung")
            rec = {"kind": "turn", "turn": self.turn, "t": t0, "day": day0, "input": plan.text,
                   "understanding": plan.understanding, "plan": [s.brief() for s in plan.steps],
                   "gaps": [], "ambiguous": None, "invalid": [], "proposals": [],
                   "latency_s": 0.0, "cost_usd": 0.0, "llm_error": None, "input_kind": "move"}
            self._execute(plan.text, plan, rec, t0, "", llm=False)
        res = self._run_turn(go)
        res.ok = (node == self.sim.pos)
        return res

    def travel(self, spec, mode):
        """Reise (#89): Sim-Kern-Fahrt ueber das Strassennetz (``travel.go``), ohne LLM. Ereignisse
        unterwegs und Ankunft werden erzaehlt (Vorlage), geloggt und in die Chronik geschrieben.
        Rueckgabe (``TurnResult``, Ergebnis-Dict von ``travel.go``)."""
        from . import travel as TR
        box = {}

        def go():
            sim = self.sim
            self.turn += 1
            t0, day0 = sim.t, int(sim.t // DAY)
            res = box["res"] = TR.go(sim, spec, mode)
            lines = [e["text"] for e in res.get("events", [])]
            for e in res.get("events", []):
                self._event("travel", e["text"], at_min=e["at_min"], lat=e["lat"], lon=e["lon"])
            if res.get("arrived"):
                a = res["arrival"]
                lines.append(f"Nach {int(res['minutes'])} Minuten ({res['distance_m'] / 1000.0:.1f} km) "
                             f"bist du am Ziel.")
                self._event("travel", lines[-1], arrived=True, cell=a["cell"])
                self.chron.add(sim.t, f"Reise ({mode}) ueber {res['distance_m'] / 1000.0:.1f} km, "
                                      f"{int(res['minutes'])} Minuten.")
            elif res.get("died"):
                lines.append("Du schaffst es nicht bis ans Ziel.")
            elif not res.get("ok"):
                lines.append(f"Die Reise geht nicht: {res.get('reason')}")
            if not sim.alive:
                self.say(f"Du bist gestorben: {CAUSE.get(sim.cause, sim.cause)} ({clock(sim.death_t)}).")
            for ln in lines:
                self.say(ln)
            self.say(status_line(sim), status=True)
            rec = {"kind": "turn", "turn": self.turn, "t": t0, "day": day0, "input": f"[reise {mode}]",
                   "input_kind": "travel", "understanding": "Reise", "plan": [], "gaps": [],
                   "ambiguous": None, "invalid": [], "proposals": [], "latency_s": 0.0, "cost_usd": 0.0,
                   "llm_error": None, "status": "ok" if res.get("ok") else "rejected",
                   "minutes": round(sim.t - t0, 1), "t_end": sim.t, "calls": [], "rejections": [],
                   "narration": "\n".join(lines), "facts": lines, "alive": sim.alive,
                   "travel": {k: res.get(k) for k in ("ok", "reason", "minutes", "distance_m", "mode")}}
            self._log(rec)
        r = self._run_turn(go)
        return r, box["res"]

    def interact(self, label, steps, llm=True):
        """Klick-Interaktion (#73): vom Sim-Kern geprueftes Schrittpaket wie ein Zug ausfuehren (Zeit,
        Ledger, Entdeckungen, Erzaehler, Log) - nur ohne Planer-LLM. ``rejected`` = Sim-Kern lehnte ab.
        ``llm=False``: nur die Vorlage erzaehlen (Handy-Overlay: Wortlaut bleibt unveraendert)."""
        def go():
            sim = self.sim
            self.turn += 1
            t0, day0 = sim.t, int(sim.t // DAY)
            plan = Plan(text=label, steps=list(steps), understanding="Klick-Interaktion")
            rec = {"kind": "turn", "turn": self.turn, "t": t0, "day": day0, "input": label,
                   "understanding": plan.understanding, "plan": [s.brief() for s in plan.steps],
                   "gaps": [], "ambiguous": None, "invalid": [], "proposals": [],
                   "latency_s": 0.0, "cost_usd": 0.0, "llm_error": None, "input_kind": "interact"}
            self._execute(label, plan, rec, t0, self.chron.render(sim, CHR_TOKENS, ids=False), llm=llm)
        return self._run_turn(go)

    def _run_turn(self, fn):
        self._cap, self._events, self._out = [], [], None
        try:
            fn()
            if not self.ended and self.sim.done:
                self.ended = "tod" if not self.sim.alive else "tag7"
            out = self._out
            return TurnResult(narration="\n".join(self._cap), lines=list(self._cap),
                              events=list(self._events), ok=True,
                              rejected=bool(out and out.rejections))
        finally:
            self._cap = self._events = None

    def narration(self, ev, sep=" ", chronicle="", plain=False):
        template = sep.join(ev)
        if not ev or self.narrator is None or plain:     # eigene Nachrichten: immer die Vorlage
            return template, {}
        try:
            try:
                text, meta = self.narrator.write(ev, chronicle)
            except TypeError:                  # aeltere Erzaehler ohne Chronik-Parameter
                text, meta = self.narrator.write(ev)
        except Exception:
            return template, {}
        meta = dict(meta or {})
        # Chronik-Fakten duerfen wieder aufgegriffen werden (Anknuepfen), Neues nicht.
        known = list(ev) + chronicle.splitlines()
        if text and is_complete(text) and guard_narration(text, known) \
                and guard_peace(text, known) and guard_knowledge(text, known):
            meta["used"] = True
            return text, meta
        meta["used"] = False       # Widerspruch/Erfindung -> Vorlage gewinnt
        return template, meta

    def finish(self):
        s, sm = self.sim, self.sim.summary()
        self.say("")
        if self.ended == "tod":
            self.say(f"=== Ende: gestorben an {CAUSE.get(s.cause, s.cause)} am Tag "
                     f"{int((s.death_t + START_MIN) // DAY)} ===")
        elif self.ended == "tag7":
            self.say("=== Ende: Tag 7 erreicht – du hast die erste Woche überlebt ===")
        else:
            self.say("=== Spiel beendet ===")
        self.say(f"Bilanz: {sm['days']:.1f} Tage, {self.turn} Züge, {self.decisions} "
                 f"Entscheidungen, {sm['opened']} Behälter geöffnet, "
                 f"{len(self.gaps)} Lücken, {len(self.notes)} Notizen.")
        if s.declared:
            self.say("Festlegungen (Spielerwissen, von dir festgelegt): " + "; ".join(
                f"{d['qty']}x {de(d['item'])} in {container_name(s, d['cid'])} "
                f"({room(s, s.world.containers[d['cid']].node)})" for d in s.declared) + ".")
        self._log({"kind": "end", "reason": self.ended, "summary": sm, "turns": self.turn,
                   "decisions": self.decisions, "gaps": self.gaps, "notes": self.notes,
                   "cost_usd": round(self.cost, 4)})


# ------------------------------------------------------------------ Report
def report(path):
    recs = [json.loads(ln) for ln in Path(path).read_text(encoding="utf-8").splitlines()
            if ln.strip()]
    turns = [r for r in recs if r.get("kind") == "turn"]
    end = next((r for r in recs if r.get("kind") == "end"), {})
    rej_turns = [r for r in turns if r.get("rejections")]
    calls = sum(len(r.get("calls", [])) for r in turns)
    rej = sum(len(r.get("rejections", [])) for r in turns)
    gaps = [g["wish"] for r in turns for g in r.get("gaps", [])]
    notes = [r for r in recs if r.get("kind") == "note"]
    per_day = defaultdict(float)
    for r in turns:
        per_day[int((r["t"] + START_MIN) // DAY)] += r.get("minutes", 0.0)
    status = Counter(r.get("status") for r in turns)
    lat = [r["latency_s"] for r in turns if r.get("latency_s")]
    L = [f"Sitzung: {Path(path).name}",
         f"Züge: {len(turns)}   Ausgang: {end.get('reason', 'unvollständig')}",
         f"Status: " + ", ".join(f"{k}={v}" for k, v in sorted(status.items())),
         f"Ablehnungsquote: {len(rej_turns)}/{len(turns)} Züge mit Ablehnung "
         f"({len(rej_turns) / max(1, len(turns)):.0%}); {rej}/{calls} Bausteinaufrufe abgelehnt",
         f"Lücken ({len(gaps)}): " + ("; ".join(gaps) if gaps else "keine"),
         f"Notizen ({len(notes)}):"]
    L += [f"  [Zug {n['turn']}, {clock(n['t'])}] {n['text']}" for n in notes] or ["  keine"]
    L.append("Spielzeit je Tag (min): " + (", ".join(
        f"Tag {d}: {m:.0f}" for d, m in sorted(per_day.items())) or "-"))
    L.append(f"Kosten: ${sum(r.get('cost_usd', 0.0) for r in turns):.3f}"
             + (f"   mittlere Latenz {sum(lat) / len(lat):.1f}s" if lat else ""))
    return "\n".join(L)


# ------------------------------------------------------------------ CLI
def main(argv=None, inp=input, out=print):
    ap = argparse.ArgumentParser(description="Starthaus per Freitext spielen (v2-Prototyp, #59)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--backend", choices=("stub", "claude", "channel"), default="stub")
    ap.add_argument("--narrate", choices=("template", "llm"), default="template")
    ap.add_argument("--report", metavar="DATEI", help="Sitzungslog zusammenfassen und beenden")
    ap.add_argument("--profile", metavar="random|DATEI",
                    help="Charakterprofil: random (deterministisch per Seed) oder JSON-Datei; "
                         "ohne Angabe startet der Dialog")
    ap.add_argument("--no-confirm", action="store_true", help="keine Rückfragen bei Folgenreichem")
    ap.add_argument("--log-dir", default=str(SESSIONS))
    ap.add_argument("--legacy-only", action="store_true",
                    help="Behaelter nur mit den festen Loot-Tabellen (ohne Objekt-DB, #74)")
    a = ap.parse_args(argv)
    if a.legacy_only:
        IT.LEGACY_ONLY = True
    if a.report:
        out(report(a.report))
        return 0
    if a.profile is None:
        profile = PROF.dialog(inp, out, a.seed)
    elif a.profile == "random":
        profile = PROF.random_profile(a.seed)
    else:
        profile = PROF.Profile.from_dict(json.loads(Path(a.profile).read_text(encoding="utf-8")))
    planner = get_planner(a.backend)
    narrator = None
    if a.narrate == "llm":
        if hasattr(planner, "client"):
            narrator = LLMNarrator(planner)
        else:
            out("Hinweis: --narrate llm braucht --backend claude oder channel; es bleibt bei der Vorlage.")
    g = Game(a.seed, planner, narrator, inp=inp, out=out, log_dir=a.log_dir,
             confirm=not a.no_confirm, backend=a.backend, narrate=a.narrate, profile=profile)
    g.run()
    out(f"Diagnose-Log: {g.log_path}")
    return 0


if __name__ == "__main__":
    for st in (sys.stdout, sys.stderr, sys.stdin):
        try:
            st.reconfigure(encoding="utf-8")
        except Exception:
            pass
    sys.exit(main())
