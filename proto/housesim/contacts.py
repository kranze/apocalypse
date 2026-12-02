"""Kontakte (#98): Online-Ueberlebende finden und verhandeln, wer zu wem zieht.

Eisernes Prinzip: Das LLM spielt die Gegenseite NUR als Vorschlag (``PROPOSER``: Antworttext und
eine Absicht ``intent``). Annahme, Bedingungen, Treffpunkt und Zeit entscheidet allein diese
Sim-Kern-Bewertung (``assess``) aus Vertrauen, Plausibilitaet der Angebote (gegen den echten Besitz
des Spielers), Entfernung/Reisezeit, Verfuegbarkeit und Standortguete (Land schlaegt Stadt). Alles,
was das LLM ueber Vorraete oder Zustaende behauptet, hat keine Wirkung: Zahlen/Behauptungen im
Text werden verworfen (``SURV.guard_message``), widerspricht die Absicht dem Ergebnis, ersetzt eine
Sim-Vorlage den Text. Es entstehen keine Gegenstaende: die Vorraete des Kontakts sind Profil-
Information, kein Inventar. Der Kontakt wird bei der Ankunft zum Begleiter (oder in die Warteschlange
fuer die Gemeinschaft #101, wenn schon einer da ist).

Zustand: reine Dicts in ``sim.__dict__["contacts"]`` (Spielstand-tauglich, ohne eigene Klassen).
Die Existenz der Kontakte stammt aus der Ueberlebenden-Sim (``survivors.roster``); hier kommen
abgeleitete, je Seed deterministische Profilwerte dazu.
"""
from __future__ import annotations

import math
import random

from app.sim import constants as C
from app.sim import decay_world

from . import sources as SRC
from . import survivors as SURV

DAY = float(C.MINUTES_PER_DAY)
OFFERS = ("none", "location", "supplies", "safety", "rural", "town", "skills", "help")
DIRECTIONS = ("open", "i_come", "you_come")          # i_come: Spieler geht hin; you_come: Kontakt kommt
CHANNELS = ("messenger", "call", "cb", "ham")
MODES = ("talk", "scan", "accept_counter", "cancel")
NEEDS = ("wasser", "nahrung", "sicherheit", "unterkunft", "medizin", "gesellschaft")
MAX_LOG = 40                      # Zeilen je Gespraech
MIN_CALL_CELL = 0.05              # Mobilfunk-Qualitaet, ab der Anrufe gehen
MESSAGE_MIN, CALL_MIN, RADIO_MIN = 4.0, 8.0, 10.0
FOOT_KMH, VEHICLE_KMH = 4.5, 40.0
MAX_FOOT_H, MAX_ANY_H = 10.0, 14.0   # laenger ist niemand zu Fuss bzw. ueberhaupt unterwegs
PREP_MIN = 90.0                   # Aufbruch/Vorbereitung bis zum Losgehen
WAIT_H = 14.0                     # so lange wartet jemand am Treffpunkt
ARRIVE_M = 400.0
RADIO_WINDOW_DAYS = 5.0           # so lange nach dem Ausfall der Kontakt noch Strom fuers Funkgeraet hat
CB_BASE_KM, HAM_BASE_KM = 12.0, 80.0
BEARING = {"Norden": 0, "Nordosten": 45, "Osten": 90, "Südosten": 135, "Süden": 180,
           "Südwesten": 225, "Westen": 270, "Nordwesten": 315}
SKILLS_BY_JOB = {"Krankenpfleger": ("medizin",), "Krankenschwester": ("medizin",),
                 "Elektriker": ("strom",), "Elektrikerin": ("strom",), "Tischler": ("holz", "bauen"),
                 "Tischlerin": ("holz", "bauen"), "Gärtner": ("anbau",), "Gärtnerin": ("anbau",),
                 "Koch": ("kochen",), "Köchin": ("kochen",), "Bäcker": ("kochen",),
                 "Bäckerin": ("kochen",), "Busfahrer": ("fahren",), "Busfahrerin": ("fahren",),
                 "Lehrer": ("anleiten",), "Lehrerin": ("anleiten",)}
EXTRA_SKILLS = ("anbau", "holz", "kochen", "fahren", "strom", "bauen", "jagen", "naehen")

# Standort-Gewichte (Land schlaegt Stadt): Wasser/Brunnen, Felder, Hoefe, wenig Leichen, Holz
SITE_W = {"water": 0.28, "farmland": 0.20, "farms": 0.12, "corpses": 0.22, "wood": 0.18}
SITE_RANGES = {   # Stat -> (lo, hi) je Art; synthetisch, wenn keine Uebersichts-DB-Daten vorliegen
    "rural": {"water": (.5, 1.), "farmland": (.5, 1.), "farms": (.35, .9), "corpses": (.0, .25),
              "wood": (.4, 1.)},
    "town": {"water": (.25, .7), "farmland": (.05, .35), "farms": (.0, .25), "corpses": (.3, .65),
             "wood": (.1, .5)},
    "city": {"water": (.1, .5), "farmland": (.0, .12), "farms": (.0, .08), "corpses": (.6, 1.),
             "wood": (.0, .25)}}
HOME_KIND = {"dorf": "rural", "kleinstadt": "town", "grossstadt": "city"}

# Hook: ``(sim, key, kind, km, richtung) -> {water, farmland, farms, corpses, wood} | None`` fuer
# echte Werte aus der Uebersichts-DB. Ohne Treffer bleiben die synthetischen Werte.
SITE_PROVIDER = None
# Hook: ``(sim, ctx) -> {"reply": str, "intent": str, ...} | None`` (das LLM der Gegenseite)
PROPOSER = None


# ------------------------------------------------------------------ Zustand
def state(sim):
    st = sim.__dict__.get("contacts")
    if st is None:
        st = sim.__dict__["contacts"] = {"v": 1, "talks": {}, "known": [], "companion": None,
                                         "queue": [], "events": []}
    return st


def active(sim):
    st = sim.__dict__.get("contacts")
    return bool(st and st["talks"])


def _talk(st, sid):
    return st["talks"].setdefault(sid, {"sid": sid, "status": "none", "trust": None, "turns": 0,
                                       "offers": [], "penalised": [], "log": [], "counter": None,
                                       "meeting": None, "channel": None})


def _log(t, who, text, now):
    t["log"].append({"t": round(now, 1), "who": who, "text": text})
    del t["log"][:-MAX_LOG]


def name(sim, sid):
    s = SURV.by_id(sim.seed, sid, sim.wohnort)
    return s["name"] if s else sid


def set_proposer(fn):
    global PROPOSER
    PROPOSER = fn


# ------------------------------------------------------------------ Profile
def _roster(sim):
    return [s for s in SURV.roster(sim.seed, sim.wohnort) if not s.get("intl")]


def known_ids(sim):
    """Kontakte: im Feed gelesene Ueberlebende plus per Funk gefundene."""
    ids = {s["id"] for s in SURV.seen_survivors(sim) if not s.get("intl")}
    ids |= set(state(sim)["known"]) if sim.__dict__.get("contacts") else set()
    return sorted(ids, key=lambda x: int(x[1:]))


def _kind_for(sim, s):
    r = random.Random(f"{sim.seed}|site|{s['id']}")
    p_rural = 0.30 + min(s["km"], 60) / 150.0 + (0.15 if sim.wohnort == "dorf" else 0.0)
    return "rural" if r.random() < p_rural else ("town" if r.random() < 0.8 else "city")


def _stats(sim, key, kind, s=None):
    if SITE_PROVIDER is not None:
        got = SITE_PROVIDER(sim, key, kind, s["km"] if s else 0, s["richtung"] if s else "")
        if got:
            return {k: round(min(1.0, max(0.0, float(got[k]))), 3) for k in SITE_W}
    r = random.Random(f"{sim.seed}|sitestat|{key}")
    return {k: round(lo + r.random() * (hi - lo), 3) for k, (lo, hi) in SITE_RANGES[kind].items()}


def site_score(st):
    """Standortguete 0..1: Wasser, Felder, Hoefe, WENIG Leichen, Holz."""
    return round(sum(SITE_W[k] * ((1.0 - st[k]) if k == "corpses" else st[k]) for k in SITE_W), 3)


def home_site(sim):
    kind = HOME_KIND.get(sim.wohnort, "town")
    st = _stats(sim, "home", kind)
    return {"kind": kind, "stats": st, "score": site_score(st)}


def profile(sim, sid):
    """Abgeleitetes Profil (deterministisch je Seed): Standort, Vorraete, Faehigkeiten, Beduerfnisse,
    Persoenlichkeit, Fahrzeug, Funk."""
    s = SURV.by_id(sim.seed, sid, sim.wohnort)
    if s is None:
        return None
    r = random.Random(f"{sim.seed}|contact|{sid}")
    kind = _kind_for(sim, s)
    stats = _stats(sim, sid, kind, s)
    skills = list(SKILLS_BY_JOB.get(s["beruf"], ()))
    while len(skills) < 2:
        c = EXTRA_SKILLS[r.randrange(len(EXTRA_SKILLS))]
        if c not in skills:
            skills.append(c)
    needs = {"einsam": ["gesellschaft"], "aengstlich": ["sicherheit"],
             "misstrauisch": ["sicherheit", "nahrung"], "offen": []}[s["arch"]]
    pool = [n for n in NEEDS if n not in needs]
    needs = needs + [pool[r.randrange(len(pool))] for _ in range(1 if needs else 2)]
    needs = list(dict.fromkeys(needs))
    food_days = round(2 + r.random() * (30 if kind == "rural" else 12), 1)
    if "nahrung" in needs:                       # Vorraete passen zu den Beduerfnissen (#110)
        food_days = min(food_days, 4.5)
    if stats["water"] > 0.6 and "wasser" in needs:
        needs.remove("wasser")
    return {"id": sid, "name": s["name"], "km": s["km"], "richtung": s["richtung"],
            "ortname": s["ortname"], "beruf": s["beruf"], "age": s["age"], "arch": s["arch"],
            "site": {"kind": kind, "stats": stats, "score": site_score(stats)},
            "supplies": {"food_days": food_days,
                         "water": "brunnen" if stats["water"] > 0.6 else "leitung/regen"},
            "skills": skills, "needs": needs, "trust": s["trust"], "fear": s["fear"],
            "resp": s["resp"], "vehicle": r.random() < (0.75 if kind == "rural" else 0.5),
            "cb": r.random() < (0.45 if kind == "rural" else 0.2),
            "ham": r.random() < 0.12, "terrain": round(r.random(), 2)}


WATER_LABEL = {"brunnen": "Brunnen", "leitung/regen": "Leitung und Regenwasser"}


def water_label(w):
    return WATER_LABEL.get(w, w)


def clock_text(t):
    """Spielzeit -> "Tag 3, 14:30" (Anzeige, gleiche Zaehlung wie das Tagebuch: Tag 1 = Start)."""
    m = int(t + SRC.START_MIN)
    return f"Tag {m // int(DAY) + 1}, {m % int(DAY) // 60:02d}:{m % 60:02d}"


def travel_text(h):
    return f"{int(round(h * 60))} Minuten" if h < 1.5 else f"{h:.1f} Stunden".replace(".", ",")


def _supplies_label(days):
    return "wenig" if days < 5 else "einige Tage" if days < 14 else "reichlich"


# ------------------------------------------------------------------ Netzfenster
def _internet(t):
    return decay_world._interp(C.INFRA_INTERNET_POINTS, t / DAY)


def _cell(t):
    return decay_world._interp(C.INFRA_CELLULAR_POINTS, t / DAY)


def _closes(fn, now, horizon_days=40):
    """Erste Zeit >= now, ab der ``fn(t)`` falsch ist (Raster 6 h); None = bleibt offen."""
    t = now
    end = now + horizon_days * DAY
    while t < end:
        if not fn(t):
            return t
        t += 360.0
    return None


def window(sim):
    """Das Netzfenster: je Kanal Zustand und wann er sich schliesst (deterministisch aus der
    Verfalls-Timeline). Rein lesend."""
    from . import sources as SRC
    net = SRC.network(sim)
    now = sim.t
    wifi_until = sim.power_off_day * DAY if net["wifi"] else None

    def internet_ok(t):
        acc = max(_cell(t), 1.0 if (wifi_until is not None and t < wifi_until) else 0.0)
        return _internet(t) * acc >= C.ONLINE_MIN_QUALITY

    ch = []

    def add(cid, name, ok_now, closes_t, note=""):
        left = None if closes_t is None else max(0.0, closes_t - now)
        ch.append({"id": cid, "name": name, "open": bool(ok_now),
                   "closes_t": None if closes_t is None else round(closes_t, 1),
                   "closes_in_min": None if left is None else round(left, 1),
                   "note": note})
    inet = bool(net["online"])
    add("messenger", "Messenger, Foren, soziale Netze", inet, _closes(internet_ok, now) if inet else now)
    cell_ok = net["cellular"] >= MIN_CALL_CELL
    add("call", "Telefon", cell_ok, _closes(lambda t: _cell(t) >= MIN_CALL_CELL, now) if cell_ok else now)
    rs = radio_status(sim)
    add("cb", "CB-Funk (Lkw)", rs["cb"]["available"], None, rs["cb"]["why"] or "")
    add("ham", "Amateurfunk", rs["ham"]["available"], None, rs["ham"]["why"] or "")
    online_ch = [c for c in ch if c["id"] in ("messenger", "call") and c["open"]]
    left = [c["closes_in_min"] for c in online_ch if c["closes_in_min"] is not None]
    nxt = max(left) if left else 0.0                 # solange einer der beiden Online-Kanaele offen ist
    phase = ("closed" if not online_ch else "closing" if nxt < 2 * DAY else "open")
    return {"channels": ch, "phase": phase, "online_left_min": round(nxt, 1),
            "urgency": round(max(0.0, min(1.0, 1.0 - nxt / (4 * DAY))), 2) if online_ch else 1.0,
            "label": ("Das Netzfenster ist zu." if not online_ch else
                      f"Das Netz hält noch etwa {_fmt(nxt)}.")}


def _fmt(minutes):
    if minutes >= 2 * DAY:
        return f"{int(minutes // DAY)} Tage"
    if minutes >= 120:
        return f"{int(minutes // 60)} Stunden"
    return f"{int(minutes)} Minuten"


# ------------------------------------------------------------------ Funk
def _in_truck(sim):
    d = sim.__dict__.get("drive")
    if not d or not d.get("in") or not d.get("vehicle"):
        return False
    try:
        from . import drive as DR
        return DR.view(sim, d["vehicle"], None).get("type") == "truck"
    except Exception:  # noqa: BLE001 - kein Fahrzeug-Zugriff (z. B. Einzel-Ausschnitt)
        return False


def _ham_sites(sim):
    return list(getattr(sim.world, "__dict__", {}).get("ham_antennas") or [])


def radio_status(sim):
    cb_ok = _in_truck(sim)
    ham_ok = bool(_ham_sites(sim)) and bool(sim.power_ok())
    return {"cb": {"available": cb_ok, "range_km": CB_BASE_KM,
                   "why": None if cb_ok else "Dafür brauchst du ein Funkgerät im Lkw."},
            "ham": {"available": ham_ok, "range_km": HAM_BASE_KM,
                    "why": None if ham_ok else "Keine Amateurfunk-Antenne mit Strom in der Nähe."}}


def radio_range(kind, p):
    """Reichweite je Funkart; Gelaende (Holz, Huegel) daempft."""
    base = CB_BASE_KM if kind == "cb" else HAM_BASE_KM
    return round(base * (1.0 - 0.45 * p["terrain"] - 0.15 * p["site"]["stats"]["wood"]), 1)


def radio_reach(sim, sid, kind):
    """(ok, Grund): ist der Kontakt per Funk erreichbar? Gegenseite braucht Geraet, Strom, Reichweite."""
    p = profile(sim, sid)
    s = SURV.by_id(sim.seed, sid, sim.wohnort)
    if p is None or not p[kind]:
        return False, "Die Gegenseite hat kein solches Funkgerät."
    if sim.t > s["offline_t"] + RADIO_WINDOW_DAYS * DAY:
        return False, "Dort bleibt es still."
    if p["km"] > radio_range(kind, p):
        return False, "Außer Reichweite."
    return True, None


def channel_ok(sim, sid, channel):
    """Kann ``channel`` jetzt mit ``sid`` genutzt werden? (ok, Grund). Prueft eigenes Handy/Netz/Funk
    und die Gegenseite (Strom, Internet-Timeline)."""
    from . import sources as SRC
    s = SURV.by_id(sim.seed, sid, sim.wohnort)
    if s is None:
        return False, "Den Kontakt gibt es nicht."
    if channel in ("messenger", "call"):
        if not sim.phone_reachable():
            return False, "Das Handy ist nicht bei dir."
        if sim.devices["phone"]["battery"] < C.DEVICE_MIN_CHARGE:
            return False, "Der Akku des Handys ist leer."
        net = SRC.network(sim)
        if channel == "messenger" and not net["online"]:
            return False, "Keine Internetverbindung."
        if channel == "call" and net["cellular"] < MIN_CALL_CELL:
            return False, "Kein Mobilfunk."
        return True, None
    rs = radio_status(sim)
    if not rs[channel]["available"]:
        return False, rs[channel]["why"]
    return radio_reach(sim, sid, channel)


def _counterpart_up(sim, s, channel):
    """Antwortet die Gegenseite jetzt? Messenger: Internet + Strom; Anruf: Mobilfunk + Strom."""
    if channel == "messenger":
        return SURV.sender_ok(s, sim.t)
    if channel == "call":
        return sim.t < s["offline_t"] and _cell(sim.t) >= MIN_CALL_CELL
    return True        # Funk: Reichweite/Strom schon in channel_ok geprueft


# ------------------------------------------------------------------ Besitz des Spielers
def player_assets(sim):
    from . import items as IT
    kcal = sum(IT.info(x["item"]).get("kcal", 0) * x["qty"] for x in sim.inv)
    water = sum(IT.info(x["item"]).get("water", 0) * x["qty"] for x in sim.inv)
    try:
        from . import travel as TR
        veh = bool(TR.has_car_key(sim))
    except Exception:  # noqa: BLE001
        veh = False
    skills = []
    prof = sim.profile
    if prof is not None:
        skills = list(SKILLS_BY_JOB.get(getattr(prof, "beruf_label", lambda: "")(), ()))
    return {"food_days": round(kcal / 2000.0, 1), "water_l": round(water, 1), "vehicle": veh,
            "skills": skills}


def can_player_move(sim):
    return getattr(sim.world, "cells", None) is not None


# ------------------------------------------------------------------ Bewertung (Sim-Kern)
def _plausible(sim, offer, assets, home):
    """Stimmt das Angebot mit der Wirklichkeit ueberein? (Sim-Wissen, nie LLM)"""
    if offer == "supplies":
        return assets["food_days"] >= 1.0
    if offer in ("rural", "location"):
        return home["kind"] != "city" if offer == "rural" else True
    if offer == "town":
        return home["kind"] in ("town", "city")
    if offer == "safety":
        return not sim.home_insecure
    if offer == "skills":
        return bool(assets["skills"])
    return True


def _covers(offer, p, dest_kind, assets, home):
    out = set()
    if offer == "location":
        out |= {"unterkunft"} | ({"wasser"} if home["stats"]["water"] > .4 else set())
    elif offer == "supplies":
        out |= {"nahrung"} | ({"wasser"} if assets["water_l"] > 1 else set())
    elif offer == "safety":
        out |= {"sicherheit"}
    elif offer == "rural" and dest_kind == "rural":
        out |= {"wasser", "nahrung"}
    elif offer == "town":
        out |= {"medizin", "unterkunft"}
    elif offer == "skills":
        out |= {"medizin"} if "medizin" in assets["skills"] else {"gesellschaft"}
    elif offer == "help":
        out |= {"gesellschaft", "sicherheit"}
    return out


def _travel_h(km, vehicle):
    return km / (VEHICLE_KMH if vehicle else FOOT_KMH)


def _option(sim, p, who, assets, home):
    """Eine Richtung: who = 'they' (Kontakt kommt zum Spieler) | 'you' (Spieler geht hin)."""
    if who == "you" and not can_player_move(sim):
        return {"who": who, "feasible": False, "why": "Du kannst dich hier nicht auf den Weg machen."}
    mover_veh = p["vehicle"] if who == "they" else assets["vehicle"]
    h = _travel_h(p["km"], mover_veh)
    cap = MAX_ANY_H if mover_veh else MAX_FOOT_H
    dest = home if who == "they" else p["site"]
    dest_kind = dest["kind"]
    ok = h <= cap
    util = 0.6 * dest["score"] + 0.4 * max(0.0, 1.0 - h / 12.0)
    return {"who": who, "feasible": ok, "why": None if ok else "zu weit zu Fuß", "hours": round(h, 2),
            "dest_kind": dest_kind, "dest_score": dest["score"], "utility": round(util, 3),
            "vehicle": bool(mover_veh)}


def assess(sim, sid, t, direction=None):
    """Sim-Kern-Urteil ueber den aktuellen Stand des Gespraechs. Rein lesend (ausser Berechnung).
    Rueckgabe: dict(code accept|counter|hold|decline, score, threshold, parts, option, ...)."""
    p = profile(sim, sid)
    assets = player_assets(sim)
    home = home_site(sim)
    opts = {w: _option(sim, p, w, assets, home) for w in ("they", "you")}
    feas = [o for o in opts.values() if o["feasible"]]
    wanted = {"you_come": "they", "i_come": "you"}.get(direction or "open")
    best = max(feas, key=lambda o: (o["utility"], o["who"] == "they")) if feas else None
    chosen = best          # Land schlaegt Stadt: der bessere Ort gewinnt, ausser der Wunsch ist fast so gut
    if wanted and opts[wanted]["feasible"] and best and opts[wanted]["utility"] >= best["utility"] - 0.08:
        chosen = opts[wanted]
    parts = {"trust": round(t["trust"], 3)}
    need = set(p["needs"])
    cov = set()
    for off in t["offers"]:
        cov |= _covers(off, p, (chosen or {}).get("dest_kind", "town"), assets, home)
    parts["need"] = round(len(need & cov) / len(need), 3) if need else 1.0
    parts["site"] = round(chosen["dest_score"], 3) if chosen else 0.0
    parts["distance"] = round(max(0.0, 1.0 - chosen["hours"] / 12.0), 3) if chosen else 0.0
    score = round(0.30 * parts["trust"] + 0.25 * parts["need"] + 0.25 * parts["site"]
                  + 0.20 * parts["distance"], 3)
    thr = round(0.42 + 0.22 * p["fear"] - 0.10 * p["resp"], 3)
    need_turns = 1 + math.ceil(2 * p["fear"])
    out = {"score": score, "threshold": thr, "parts": parts, "option": chosen, "options": opts,
           "need_turns": need_turns, "wanted": wanted, "requested_ok": bool(wanted and opts[wanted]["feasible"])}
    if chosen is None:
        out["code"], out["why"] = "decline", "Der Weg ist für beide zu weit."
    elif t["turns"] < need_turns or t["trust"] < 0.35:
        out["code"], out["why"] = "hold", "Ich muss dich erst besser kennenlernen."
    elif score < thr:
        out["code"], out["why"] = "hold", "Das überzeugt mich noch nicht."
    elif wanted and wanted != chosen["who"]:
        out["code"], out["why"] = "counter", "Lieber andersherum."
    elif wanted and not opts[wanted]["feasible"]:
        out["code"], out["why"] = "counter", opts[wanted]["why"]
    else:
        out["code"], out["why"] = "accept", ""
    return out


def _conditions(sim, p, v, deadline=None):
    c = [{"kind": "deadline",
          "text": (f"Wer bis {clock_text(deadline)} nicht da ist, wird nicht mehr angetroffen."
                   if deadline is not None else "Wer zu spät kommt, findet niemanden mehr.")}]
    if "wasser" in p["needs"]:
        c.append({"kind": "water", "text": "Sorge für sauberes Wasser."})
    if "sicherheit" in p["needs"]:
        c.append({"kind": "safe", "text": "Komm allein und ohne Lärm."})
    if "medizin" in p["needs"]:
        c.append({"kind": "medicine", "text": "Medizin wäre wichtig."})
    return c


def _latlon_offset(ll, km, richtung):
    b = math.radians(BEARING.get(richtung, 0))
    lat, lon = ll
    return (lat + km * math.cos(b) / 111.32,
            lon + km * math.sin(b) / (111.32 * max(0.2, math.cos(math.radians(lat)))))


def _player_ll(sim):
    if not can_player_move(sim):
        return None
    try:
        from . import travel as TR
        return TR.player_ll(sim)[0]
    except Exception:  # noqa: BLE001
        return None


def _dist_m(a, b):
    r = 6371000.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dl = math.radians(b[1] - a[1])
    x = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(x)))


def _to_m(sim, ll):
    cw = getattr(sim.world, "cells", None)
    if cw is None or ll is None:
        return None
    try:
        x, y = cw.frame.to_m(ll[0], ll[1])
        return [round(x, 1), round(y, 1)]
    except Exception:  # noqa: BLE001
        return None


def markers(sim):
    """Karten-Marker fuer vereinbarte Treffpunkte (globale Meter, wo bekannt). Rein lesend."""
    st = sim.__dict__.get("contacts")
    out = []
    for sid, t in sorted((st or {"talks": {}})["talks"].items()):
        m = t.get("meeting")
        if t["status"] == "agreed" and m and m["point"].get("m"):
            out.append({"sid": sid, "name": name(sim, sid), "m": m["point"]["m"],
                        "who_moves": m["who_moves"], "t_meet": m["t_meet"], "deadline": m["deadline"],
                        "label": m["point"].get("name") or "Treffpunkt"})
    return out


def _agree(sim, p, t, v):
    opt = v["option"]
    h = opt["hours"]
    ll = _player_ll(sim)
    if opt["who"] == "they":
        point = {"kind": "home", "name": "Dein Zuhause", "ll": list(ll) if ll else None}
    else:
        point = {"kind": "site", "name": p["ortname"],
                 "ll": list(_latlon_offset(ll, p["km"], p["richtung"])) if ll else None,
                 "site_kind": p["site"]["kind"]}
    point["m"] = _to_m(sim, point["ll"])
    t_meet = sim.t + PREP_MIN + h * 60.0
    t["status"] = "agreed"
    t["counter"] = None
    t["meeting"] = {"who_moves": opt["who"], "point": point, "agreed_t": round(sim.t, 1),
                    "t_meet": round(t_meet, 1), "deadline": round(t_meet + WAIT_H * 60.0, 1),
                    "hours": h, "vehicle": opt["vehicle"], "dest_kind": opt["dest_kind"],
                    "km": p["km"], "travel": travel_text(h),
                    "arrive_text": clock_text(t_meet), "deadline_text": clock_text(t_meet + WAIT_H * 60.0),
                    "conditions": _conditions(sim, p, v, t_meet + WAIT_H * 60.0), "score": v["score"]}


# ------------------------------------------------------------------ Gespraech
SYSTEM = ("Du spielst die Gegenseite in einem friedlichen Survival-Spiel: einen Ueberlebenden, der "
          "per Chat/Funk mit dem Spieler verhandelt, wer zu wem zieht. Du bekommst dein Profil, den "
          "Gespraechsverlauf und die letzte Nachricht des Spielers. Antworte NUR mit einem JSON-Objekt: "
          '{"reply": "1-3 Saetze auf Deutsch in Ich-Form", "intent": "accept|counter|hold|decline"}. '
          "Du entscheidest nichts: das Spiel bewertet Zusagen selbst. Nenne keine Mengen oder Zahlen und "
          "erfinde keine Vorraete, Orte oder Zustaende, die nicht im Profil stehen.")


def _fallback_reply(intent, p):
    return {"accept": f"Einverstanden, ich bin dabei. Ich bin {p['name'].split()[0]}.",
            "counter": "Das geht so nicht ganz. Lass uns das andersherum versuchen.",
            "hold": "Ich weiß nicht recht. Erzähl mir mehr, dann sehen wir weiter.",
            "decline": "Das ist mir zu weit. Tut mir leid."}[intent]


def stub_propose(sim, ctx):
    """Deterministische Gegenseite ohne LLM (Tests/Stub-Backend)."""
    p = ctx["profile"]
    intent = "accept" if (ctx["trust"] > 0.6 and p["fear"] < 0.55) else "hold"
    return {"reply": _fallback_reply(intent, p), "intent": intent}


def _template(code, p, v):
    first = p["name"].split()[0]
    if code == "accept":
        who = ("Ich komme zu dir." if v["option"]["who"] == "they" else "Ich erwarte dich bei mir.")
        return f"Abgemacht. {who}"
    if code == "counter":
        who = ("Dann komme ich lieber zu dir." if v["option"]["who"] == "they"
               else "Besser, du kommst zu mir.")
        return f"{first}: Das passt so nicht. {who}"
    if code == "decline":
        return "Das ist zu weit für uns beide."
    return v["why"] or "Ich muss darüber nachdenken."


def _facts(p, assets):
    return " ".join([p["name"], p["ortname"], p["beruf"], p["richtung"]] + p["skills"] + p["needs"])


def precheck(sim, sid, mode):
    """Grund, warum ein Gespraechszug nicht geht (vor jeder Zeitbuchung), sonst None."""
    p = profile(sim, sid)
    if p is None or SURV.by_id(sim.seed, sid, sim.wohnort).get("intl"):
        return "unbekannter Kontakt"
    if sid not in known_ids(sim):
        return f"{p['name']} kennst du noch nicht."
    t = (sim.__dict__.get("contacts") or {"talks": {}})["talks"].get(sid) or {}
    status = t.get("status", "none")
    if status == "arrived":
        return f"{p['name']} ist schon bei dir."
    if mode == "cancel" and status not in ("agreed", "counter"):
        return "Es gibt keine Verabredung."
    if mode == "accept_counter" and not t.get("counter"):
        return "Es liegt kein Gegenvorschlag vor."
    if mode in ("talk", "accept_counter") and status == "agreed":
        return "Ihr habt schon etwas ausgemacht."
    return None


def talk(sim, sid, channel, mode="talk", offer="none", direction="open", text=None):
    """Ein Gespraechszug des Spielers; Zeit ist schon gebucht. Rueckgabe dict mit ``ok``, ``reply``,
    ``verdict`` (Sim-Urteil), ``talk``. Nur diese Funktion aendert den Kontaktzustand."""
    st = state(sim)
    p = profile(sim, sid)
    s = SURV.by_id(sim.seed, sid, sim.wohnort)
    if p is None or s.get("intl"):
        return {"ok": False, "reason": "unbekannter Kontakt"}
    if sid not in known_ids(sim):
        return {"ok": False, "reason": f"{p['name']} kennst du noch nicht."}
    t = _talk(st, sid)
    if t["status"] in ("arrived",):
        return {"ok": False, "reason": f"{p['name']} ist schon bei dir."}
    if t["trust"] is None:
        t["trust"] = round(p["trust"] * 0.55, 3)        # Fremde: Vertrauen muss erst wachsen
    t["channel"] = channel
    if mode == "cancel":
        if t["status"] in ("agreed", "counter"):
            t["status"] = "cancelled"
            t["trust"] = round(max(0.0, t["trust"] - 0.15), 3)
            t["meeting"] = None
            t["counter"] = None
            _log(t, "system", "Du hast die Verabredung abgesagt.", sim.t)
            return {"ok": True, "reply": "Verabredung abgesagt.", "verdict": None, "talk": t}
        return {"ok": False, "reason": "Es gibt keine Verabredung."}
    if offer not in OFFERS or direction not in DIRECTIONS:
        return {"ok": False, "reason": "ungültiges Angebot"}
    if mode == "accept_counter":
        if not t["counter"]:
            return {"ok": False, "reason": "Es liegt kein Gegenvorschlag vor."}
        direction = t["counter"]["direction"]
        text = text or "Einverstanden, machen wir es so."
    if t["status"] == "agreed":
        return {"ok": False, "reason": "Ihr habt schon etwas ausgemacht."}
    line = " ".join(str(text or "").split())[:SURV.MAX_MSG] or _offer_line(offer, direction)
    _log(t, "me", line, sim.t)
    t["turns"] += 1
    # --- Plausibilitaet gegen die Wirklichkeit (Sim-Wissen)
    assets, home = player_assets(sim), home_site(sim)
    note = None
    if offer != "none" and offer not in t["offers"]:
        if _plausible(sim, offer, assets, home):
            t["offers"].append(offer)
            t["trust"] = round(min(1.0, t["trust"] + 0.06), 3)
        elif offer not in t["penalised"]:
            t["penalised"].append(offer)
            t["trust"] = round(max(0.0, t["trust"] - 0.15), 3)
            note = "Das klingt nicht glaubwürdig."
    t["trust"] = round(min(1.0, t["trust"] + 0.04 * p["resp"]), 3)
    if not _counterpart_up(sim, s, channel):
        _log(t, "system", "Keine Antwort.", sim.t)
        return {"ok": True, "reply": None, "silent": True, "verdict": None, "talk": t,
                "reason": "Keine Antwort."}
    v = assess(sim, sid, t, direction)
    # --- Vorschlag der Gegenseite (LLM bzw. Stub); nur Text + Absicht, nie Zustaende
    ctx = {"profile": p, "trust": t["trust"], "log": list(t["log"][-8:]), "offer": offer,
           "direction": direction, "message": line, "channel": channel}
    prop = None
    try:
        prop = (PROPOSER or stub_propose)(sim, ctx)
    except Exception:  # noqa: BLE001 - die Gegenseite ist optional
        prop = None
    if not isinstance(prop, dict):
        prop = stub_propose(sim, ctx)
    intent = prop.get("intent") if prop.get("intent") in ("accept", "counter", "hold", "decline") else None
    reply = " ".join(str(prop.get("reply") or "").split())[:400]
    code = v["code"]
    overruled = False
    if intent != code or not reply or not SURV.guard_message(reply, "", _facts(p, assets)):
        reply, overruled = _template(code, p, v), True       # Sim-Urteil gilt; LLM-Text verworfen
    if note:
        reply = note + " " + reply
    if code == "accept":
        _agree(sim, p, t, v)
    elif code == "counter":
        t["status"] = "counter"
        t["counter"] = {"direction": "you_come" if v["option"]["who"] == "they" else "i_come",
                        "who_moves": v["option"]["who"], "hours": v["option"]["hours"],
                        "dest_kind": v["option"]["dest_kind"]}
    else:
        t["status"] = "open" if code == "hold" else "declined"
        if code == "hold":
            t["counter"] = None
    _log(t, "them", reply, sim.t)
    return {"ok": True, "reply": reply, "verdict": _public_verdict(v), "talk": t,
            "llm_overruled": overruled, "intent": intent}


def _offer_line(offer, direction):
    base = {"none": "Hallo, ich bin auch noch hier.", "location": "Du kannst zu mir kommen.",
            "supplies": "Ich habe Vorräte, die ich teilen würde.", "safety": "Bei mir ist es ruhig und sicher.",
            "rural": "Hier ist es ländlich, mit Wasser und Feldern.", "town": "In der Stadt gibt es Medizin und Material.",
            "skills": "Ich kann anpacken und habe Fähigkeiten.", "help": "Ich helfe dir gern."}[offer]
    tail = {"open": "", "i_come": " Ich komme zu dir.", "you_come": " Komm du zu mir."}[direction]
    return base + tail


def _public_verdict(v):
    return {"code": v["code"], "score": v["score"], "threshold": v["threshold"], "parts": v["parts"],
            "who_moves": (v["option"] or {}).get("who"), "why": v["why"]}


def scan(sim, channel):
    """Funk abhoeren (Zeit schon gebucht): findet Kontakte in Reichweite, die ein Geraet haben."""
    st = state(sim)
    found = []
    for s in _roster(sim):
        if s["id"] in known_ids(sim):
            continue
        ok, _ = radio_reach(sim, s["id"], channel)
        if ok:
            st["known"].append(s["id"])
            found.append(s["id"])
    return {"ok": True, "found": found}


# ------------------------------------------------------------------ Zeit (Sim-Kern-Phase 4)
def update(sim):
    """Verabredungen fortschreiben: Ankunft, Verpassen. Idempotent; nur wenn es Kontakte gibt."""
    st = sim.__dict__.get("contacts")
    if not st:
        return
    for _sid, t in sorted(st["talks"].items()):
        m = t.get("meeting")
        if t["status"] != "agreed" or not m:
            continue
        if m["who_moves"] == "they":
            if sim.t < m["t_meet"]:
                continue
            if sim.t > m["deadline"]:
                _miss(sim, t, "Du warst nicht da; er ist wieder gegangen.")
            elif _player_near(sim, m["point"]):
                _arrive_or_noshow(sim, st, t)
        else:   # Spieler geht hin: ab der Vereinbarung bis zur Frist
            if sim.t > m["deadline"]:
                _miss(sim, t, "Du bist nicht gekommen; er ist weitergezogen.")
            elif m["point"].get("ll") is not None and _player_near(sim, m["point"]):
                _arrive_or_noshow(sim, st, t)


def _player_near(sim, point):
    ll = point.get("ll")
    if ll is None:
        return True            # ohne Geometrie (Einzel-Ausschnitt): zeitbasiert
    me = _player_ll(sim)
    return me is not None and _dist_m(me, tuple(ll)) <= ARRIVE_M


def _miss(sim, t, text):
    t["status"] = "missed"
    t["trust"] = round(max(0.0, (t["trust"] or 0.0) - 0.2), 3)
    _log(t, "system", text, sim.t)
    state(sim)["events"].append({"t": round(sim.t, 1), "sid": t["sid"], "kind": "missed", "text": text})


def _arrive_or_noshow(sim, st, t):
    p = profile(sim, t["sid"])
    rel = 0.55 + 0.40 * t["trust"] - 0.15 * p["fear"]
    roll = random.Random(f"{sim.seed}|arrive|{t['sid']}").random()
    if roll > rel:
        _miss(sim, t, f"{p['name']} ist nicht erschienen.")
        return
    t["status"] = "arrived"
    t["arrived_t"] = round(sim.t, 1)
    entry = {"sid": t["sid"], "name": p["name"], "skills": p["skills"], "needs": p["needs"],
             "trust": t["trust"], "arrived_t": round(sim.t, 1), "site": p["site"]["kind"]}
    if st["companion"] is None:
        st["companion"] = entry
        text = f"{p['name']} ist da und bleibt bei dir (Begleiter)."
    else:
        st["queue"].append(entry)
        text = f"{p['name']} ist da und wartet auf einen Platz in der Gemeinschaft."
    _log(t, "system", text, sim.t)
    st["events"].append({"t": round(sim.t, 1), "sid": t["sid"], "kind": "arrived", "text": text})


# ------------------------------------------------------------------ Anzeige
def view(sim):
    """Alles fuer die Kontakte-App (nur lesend). Vor dem Aufruf kennt der Spieler nur Gelesenes."""
    st = sim.__dict__.get("contacts") or {"talks": {}, "known": [], "companion": None, "queue": [],
                                         "events": []}
    items = []
    for sid in known_ids(sim):
        p = profile(sim, sid)
        t = st["talks"].get(sid)
        chans = {}
        for ch in CHANNELS:
            ok, why = channel_ok(sim, sid, ch)
            chans[ch] = {"ok": ok, "why": why}
        item = {"sid": sid, "name": p["name"], "beruf": p["beruf"], "km": p["km"],
                "richtung": p["richtung"], "ort": p["ortname"],
                "site": {"kind": p["site"]["kind"], "score": p["site"]["score"],
                         "stats": p["site"]["stats"]},
                "supplies": _supplies_label(p["supplies"]["food_days"]), "water": water_label(p["supplies"]["water"]),
                "skills": p["skills"], "needs": p["needs"],
                "persona": {"arch": p["arch"], "fear": round(p["fear"], 2), "resp": round(p["resp"], 2)},
                "trust": None if not t or t["trust"] is None else round(t["trust"], 2),
                "status": t["status"] if t else "none",
                "channels": chans, "log": list(t["log"]) if t else [], "counter": t["counter"] if t else None,
                "meeting": t["meeting"] if t else None,
                "radio_range_km": {"cb": radio_range("cb", p), "ham": radio_range("ham", p)}}
        items.append(item)
    return {"window": window(sim), "people": items, "home": home_site(sim),
            "assets": player_assets(sim), "companion": st["companion"], "queue": list(st["queue"]),
            "events": list(st["events"][-5:]), "offers": list(OFFERS), "directions": list(DIRECTIONS),
            "can_move": can_player_move(sim), "radio": radio_status(sim),
            "meetings": [{"sid": sid, **tt["meeting"], "name": profile(sim, sid)["name"]}
                         for sid, tt in sorted(st["talks"].items())
                         if tt["status"] == "agreed" and tt["meeting"]],
            "markers": markers(sim)}


# ------------------------------------------------------------------ LLM-Rolle (Vorschlag)
def llm_proposer(planner):
    """Proposer ueber das Client-Objekt eines ``ClaudePlanner`` (Claude/Kanal). Ohne Client: None
    (-> Stub). Fehler/ungueltige Antwort -> None. Nur ``reply`` und ``intent`` werden gelesen."""
    client = getattr(planner, "client", None)
    model = getattr(planner, "model", None)
    if client is None or model is None:
        return None

    def propose(sim, ctx):
        import json
        p = ctx["profile"]
        user = json.dumps({"profil": {k: p[k] for k in ("name", "beruf", "arch", "needs", "skills",
                                                        "richtung", "km")},
                           "vertrauen": ctx["trust"], "verlauf": ctx["log"],
                           "angebot": ctx["offer"], "richtung_vorschlag": ctx["direction"],
                           "nachricht": ctx["message"], "kanal": ctx["channel"]}, ensure_ascii=False)
        r = client.messages.create(model=model, max_tokens=400, system=SYSTEM,
                                   output_config={"effort": "low"},
                                   messages=[{"role": "user", "content": user}])
        txt = "".join(b.text for b in r.content if b.type == "text").strip()
        a, b = txt.find("{"), txt.rfind("}")
        return json.loads(txt[a:b + 1]) if a >= 0 <= b else None
    return propose
