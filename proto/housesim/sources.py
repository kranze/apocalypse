"""Datenquellen fuer ``info`` (#60). Information stammt AUSSCHLIESSLICH hieraus - nie aus dem
LLM. Alles deterministisch (Seed, Tag, bereits Gelesenes).

Wiederverwendet aus v1 (nur lesend importiert, ``app/`` bleibt unveraendert):
  * Mobilfunk-/Internet-Zerfall   app/sim/constants.py (INFRA_CELLULAR_POINTS, INFRA_INTERNET_POINTS)
  * Netzqualitaet                 Formel aus app/sim/devices.py ``network_quality``
                                  (Qualitaet = Internet(Tag) * Zugang; Zugang = max(Mobilfunk,
                                  1.0 bei WLAN mit Strom > WIFI_POWER_MIN); online ab ONLINE_MIN_QUALITY)
  * Akku-Raten                    DEVICE_DRAIN_ONLINE_PER_H / IDLE / CHARGE (constants.py)
  * Nachrichten-Fragmente         app/data/news_fragments.json via app.sim.online.news_fragments()
                                  (Auswahl wie online.pick_news, aber mit Gelesen-Menge im Spielstand)
Neu in diesem Prototyp: data/phone_messages.json, data/outside_view.json.
"""
from __future__ import annotations

import json
import random
from functools import lru_cache
from pathlib import Path

from app.sim import constants as C
from app.sim import decay_world
from app.sim import online as V1ONLINE
from app.sim import rng as V1RNG

DATA = Path(__file__).with_name("data")
START_MIN = 7 * 60               # Anzeige: Spielbeginn 07:00 (nur Darstellung)
DAY = float(C.MINUTES_PER_DAY)
PHONE_BATTERY_MIN = C.DEVICE_MIN_CHARGE
MAX_SHOWN = 4                    # so viele Nachrichten je Blick; der Rest bleibt ungelesen
WINDOW_RTYPES = ("schlafzimmer", "wohnzimmer", "kueche", "bad")


def clock(t):
    m = int(t + START_MIN)
    return f"Tag {m // int(DAY)}, {m % int(DAY) // 60:02d}:{m % 60:02d}"


def daylight(t):
    h = int(t + START_MIN) % int(DAY) // 60
    return "Tageslicht" if 6 <= h < 20 else "dunkel"


@lru_cache(maxsize=1)
def _messages():
    return json.loads((DATA / "phone_messages.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _view():
    return json.loads((DATA / "outside_view.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ Netz
def network(sim):
    """Netzlage am aktuellen Ort (Formel wie v1 devices.network_quality)."""
    tick = int(sim.t / C.TICK_MINUTES)
    internet = round(decay_world._interp(C.INFRA_INTERNET_POINTS,
                                         tick * C.TICK_MINUTES / DAY), 4)
    cellular = round(decay_world._interp(C.INFRA_CELLULAR_POINTS,
                                         tick * C.TICK_MINUTES / DAY), 4)
    at_home = sim.pos in sim.world.home_rooms
    wifi = bool(at_home and sim.power() > C.WIFI_POWER_MIN)
    access = max(cellular, 1.0 if wifi else 0.0)
    q = round(internet * access, 4)
    return {"quality": q, "internet": internet, "cellular": cellular, "wifi": wifi,
            "online": q >= C.ONLINE_MIN_QUALITY}


# ------------------------------------------------------------------ Quellen
def phone_status(sim, query):
    b = sim.devices["phone"]["battery"]
    return {"battery": round(b, 3), "network": network(sim)}


def network_status(sim, query):
    return {"network": network(sim)}


def _thread_messages(sim):
    """Die Nachrichten im Telefon (je Kategorie eine Variante, je Seed)."""
    r = random.Random(f"{sim.seed}|phone_messages")
    out = []
    for kat, variants in sorted(_messages()["kategorien"].items()):
        v = variants[r.randrange(len(variants))]
        for i, m in enumerate(v["nachrichten"]):
            out.append({"id": f"{kat}:{i}", "kategorie": kat, "von": v["von"],
                        "wann": m["wann"], "text": m["text"]})
    return out


def _signal(sim):
    """Optionales Lebenszeichen ab Tag 2-3 (je Seed eine Variante + Schwelle)."""
    sigs = _messages()["signale"]
    r = random.Random(f"{sim.seed}|phone_signal")
    s = sigs[r.randrange(len(sigs))]
    return s, s["day_min"] + r.random() * 0.5


def phone_messages(sim, query):
    seen = sim.phone_seen
    msgs = _thread_messages(sim)
    shown = list(msgs) if query == "all" else [m for m in msgs if m["id"] not in seen]
    unread_more = max(0, len(shown) - MAX_SHOWN)
    shown = shown[:MAX_SHOWN]
    net = network(sim)
    signal = None
    s, day = _signal(sim)
    if net["online"] and sim.day() >= day and s["id"] not in seen:
        signal = {"id": s["id"], "kategorie": "signal", "von": s["von"], "wann": "neu",
                  "text": s["text"]}
        shown.append(signal)
    sim.phone_seen |= {m["id"] for m in shown}
    # zuletzt zuerst
    return {"messages": list(reversed(shown)), "total": len(msgs), "more": unread_more,
            "online": net["online"], "signal": bool(signal)}


def news(sim, query):
    net = network(sim)
    if not net["online"]:
        return {"online": False, "network": net, "fragment": None}
    day = int(sim.day())
    read = sim.news_read
    avail = [f for f in V1ONLINE.news_fragments() if f["id"] not in read and f["day_min"] <= day]
    if not avail:
        return {"online": True, "network": net, "fragment": None}
    cur = [f for f in avail if f["day_max"] >= day] or avail
    idx = int(V1RNG.roll(sim.seed, "news", day, len(read)) * len(cur)) % len(cur)
    f = cur[idx]
    read.add(f["id"])
    return {"online": True, "network": net,
            "fragment": {"id": f["id"], "source": f["source"], "title": f["title"],
                         "text": f["text"]}}


def window_view(sim, query):
    d = sim.day()
    for ph in _view()["phasen"]:
        if ph["day_min"] <= d < ph["day_max"]:
            break
    else:
        ph = _view()["phasen"][-1]
    r = random.Random(f"{sim.seed}|view|{int(d)}")
    return {"text": ph["texte"][r.randrange(len(ph["texte"]))], "light": daylight(sim.t)}


@lru_cache(maxsize=1)
def _social():
    return json.loads((DATA / "social_feed.json").read_text(encoding="utf-8"))


def social(sim, query):
    """Social-Media-Feed (#62): Nachbarschaftsforum + verstummende Profile + (falls vorhanden)
    ein News-Fragment. Ob etwas ankommt, bestimmt die Netz-Timeline; Auswahl je Seed/Tag
    deterministisch. Reine Daten, nichts davon aendert den Spielstand."""
    net = network(sim)
    if not net["online"]:
        return {"online": False, "network": net, "forum": [], "profile": [], "news": None}
    d = sim.day()
    for ph in _social()["phasen"]:
        if ph["day_min"] <= d < ph["day_max"]:
            break
    else:
        ph = _social()["phasen"][-1]
    r = random.Random(f"{sim.seed}|social|{int(d)}")
    n_forum = 2 if net["quality"] > 0.5 else 1
    forum = r.sample(ph["forum"], min(n_forum, len(ph["forum"])))
    profile = r.sample(ph["profile"], min(2, len(ph["profile"])))
    day = int(d)
    avail = [f for f in V1ONLINE.news_fragments() if f["day_min"] <= day <= f["day_max"]]
    news_item = None
    if avail:
        f = avail[int(V1RNG.roll(sim.seed, "social_news", day, 0) * len(avail)) % len(avail)]
        news_item = {"source": f["source"], "title": f["title"], "text": f["text"]}
    return {"online": True, "network": net, "forum": forum, "profile": profile,
            "news": news_item}


def clock_info(sim, query):
    return {"clock": clock(sim.t), "light": daylight(sim.t)}


# ------------------------------------------------------------------ Anrufe (#61)
@lru_cache(maxsize=1)
def _calls():
    return json.loads((DATA / "call_outcomes.json").read_text(encoding="utf-8"))


def family_names():
    return sorted({v["von"] for v in _messages()["kategorien"]["familie"]})


def number_ids():
    return sorted(s["id"] for s in _messages()["signale"])


def call_targets():
    """Alle statisch gueltigen Ziele (feste Zielklasse)."""
    return (("emergency",) + tuple(f"family:{n}" for n in family_names())
            + ("work", "friend", "neighbour") + tuple(f"number:{i}" for i in number_ids())
            + ("unknown",))


def contacts(sim):
    """Kontakte im Handy des Spielers: Namen aus phone_messages.json + Notruf (+ bereits gelesene
    Nummern aus Nachrichten). Alles andere ist 'unknown'. Nur Lesen."""
    out = [{"target": "emergency", "name": "Notruf"}]
    out += [{"target": f"family:{n}", "name": n} for n in family_names()]
    out += [{"target": "work", "name": "Arbeit (Büro)"},
            {"target": "friend", "name": "Freunde"},
            {"target": "neighbour", "name": "Nachbarn"}]
    seen = getattr(sim, "phone_seen", set())
    out += [{"target": f"number:{i}", "name": "Nummer aus gelesener Nachricht"}
            for i in number_ids() if i in seen]
    out.append({"target": "unknown", "name": "unbekannte Nummer"})
    return out


def call_known(sim, target):
    """Grund (str) wenn das Ziel dem Spieler nicht bekannt ist, sonst None."""
    if target not in call_targets():
        return f"unbekanntes Ziel {target!r} (nur Kontakte aus dem Handy oder 'unknown')"
    if target.startswith("number:") and target[7:] not in sim.phone_seen:
        return "diese Nummer kennst du noch nicht (nicht in einer gelesenen Nachricht)"
    return None


def lifesign_hook(sim, target, outcome):
    """Platzhalter fuer spaetere Lebenszeichen (Funkschuld). Aktuell: nie eine Antwort."""
    return None


def _rule_matches(w, day, hour, cellular):
    if "cellular_min" in w and cellular < w["cellular_min"]:
        return False
    if "cellular_max" in w and cellular >= w["cellular_max"]:
        return False
    if "day_min" in w and day < w["day_min"]:
        return False
    if "day_max" in w and day >= w["day_max"]:
        return False
    if "stunden" in w:
        a, b = w["stunden"]
        if not ((a <= hour < b) if a < b else (hour >= a or hour < b)):
            return False
    return True


def call(sim, query):
    """Ergebnis eines Anrufs - NUR aus Datei, Netz-Timeline, Tag/Uhrzeit und Seed. Nie eine
    lebende Antwort. Mailbox-Ansagen sind Text aus der Datendatei."""
    target = query
    cls, _, arg = target.partition(":")
    data = _calls()
    net = network(sim)
    day = sim.day()
    hour = int(sim.t + START_MIN) % int(DAY) // 60
    rules = data["ziele"][cls]
    rule = next(r for r in rules if _rule_matches(r.get("wenn", {}), day, hour, net["cellular"]))
    outs = rule["ausgaenge"]
    r = random.Random(f"{sim.seed}|call|{target}|{len(sim.calls)}")
    x = r.random() * sum(o["gewicht"] for o in outs)
    pick = outs[-1]
    for o in outs:
        x -= o["gewicht"]
        if x < 0:
            pick = o
            break
    name = arg if cls == "family" else ""
    res = {"target": target, "outcome": pick["id"], "kind": pick["kind"],
           "text": pick["text"].replace("{name}", name), "minutes": float(pick["minuten"]),
           "wahl": data["wahl"][cls].replace("{name}", name), "answered": False,
           "network": net}
    lifesign_hook(sim, target, res)           # Platzhalter: liefert derzeit nie etwas
    sim.calls.append((round(sim.t, 2), target, pick["id"]))
    return res


# name -> (Funktion, Minuten je Abruf, braucht Handy, braucht Fenster, erlaubte Queries)
SOURCES = {
    "phone_status": dict(fn=phone_status, minutes=0.5, phone=True, queries=("status",)),
    "network": dict(fn=network_status, minutes=0.2, phone=True, queries=("status",)),
    "phone_messages": dict(fn=phone_messages, minutes=1.5, phone=True,
                           queries=("unread", "all")),
    "news": dict(fn=news, minutes=3.0, phone=True, queries=("latest",)),
    "window_view": dict(fn=window_view, minutes=1.0, window=True, queries=("view",)),
    "social": dict(fn=social, minutes=3.0, phone=True, queries=("feed",)),
    "clock": dict(fn=clock_info, minutes=0.0, queries=("now",)),
    # Anruf: Dauer/Akku je Ausgang (1-5 min); minutes = Obergrenze fuer Schaetzungen
    "call": dict(fn=call, minutes=5.0, phone=True, dynamic=True, queries=call_targets()),
}


def has_window(sim):
    return sim.world.nodes[sim.pos].rtype in WINDOW_RTYPES


def fetch(sim, source, query=None):
    """Liest eine Quelle (aendert nur sim.phone_seen/news_read - 'gelesen'-Buchfuehrung).
    Rueckgabe (data|None, grund|None). Zeit/Akku bucht der aufrufende Effekt."""
    spec = SOURCES.get(source)
    if spec is None:
        return None, f"unbekannte Datenquelle {source!r}"
    if source == "call" and not query:
        return None, "call braucht ein Ziel (emergency, family:<Name>, work, friend, neighbour, unknown)"
    q = query or spec["queries"][0]
    if q not in spec["queries"]:
        return None, f"Abfrage {q!r} fuer {source} nicht erlaubt"
    return spec["fn"](sim, q), None
