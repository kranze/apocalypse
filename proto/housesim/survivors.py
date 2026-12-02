"""Ueberlebende im Netz (#64): Kontakt, Antworten, Bitten mit Frist.

Eisernes Prinzip: WER existiert, WANN jemand schreibt, OB und WANN jemand antwortet und WORUM er
bittet, entscheidet allein dieser Code aus Seed + Netz-Timeline + Persoenlichkeitswerten
(``roster``). Die Texte stammen aus ``data/survivors.json`` (Vorlagen). Ein LLM darf hoechstens
innerhalb der gegebenen Fakten umformulieren (das Spiel prueft das mit seinen Guards) und erfindet
keine Personen, Zusagen oder Gegenstaende. Alles hier ist eine REINE Funktion von
(seed, Beitraege/Antworten des Spielers, Zeit); gespeichert wird nur, was der Spieler tut
(``sim.my_posts``, ``sim.my_answers``) und was er gelesen hat (``sim.social_seen``) - das
schreibt ausschliesslich der Sim-Kern (``Sim.post_social`` / ``Sim.reply_social``).

Friedlich (Welt-Bibel): Ueberlebende sind einsam, aengstlich, hoffnungsvoll oder vorsichtig, nie
feindselig. Jede Nachricht eines Ueberlebenden setzt voraus, dass er zu diesem Zeitpunkt Internet
hat (globale Timeline, v1) und noch Strom (``offline_t``); danach schweigt er.
"""
from __future__ import annotations

import json
import random
from functools import lru_cache
from pathlib import Path

from app.sim import constants as C
from app.sim import decay_world

from .profile import WOHNORT_DICHTE, WOHNORT_KANAL

DATA = Path(__file__).with_name("data")
DAY = float(C.MINUTES_PER_DAY)
ONLINE_MIN = 0.1                 # Internet-Timeline: darunter sendet niemand mehr
POST_KINDS = ("lebenszeichen", "suche", "hilfe_angebot", "frage_lage")
ANSWERS = ("zusagen", "auskunft", "ablehnen", "nachricht")
MAX_PLAYER_POSTS = 6
MAX_PLAYER_ANSWERS = 12
MAX_OPEN_REQUESTS = 2          # gleichzeitig offene Bitten
MAX_SHOWN = 5                    # so viele neue Eintraege je Feed-Blick


@lru_cache(maxsize=1)
def _data():
    return json.loads((DATA / "survivors.json").read_text(encoding="utf-8"))


def internet_at(t):
    """Internet-Qualitaet der globalen Timeline zur Zeit ``t`` (Minuten seit Spielbeginn)."""
    return decay_world._interp(C.INFRA_INTERNET_POINTS, t / DAY)


def _wb(r, spec):
    keys = sorted(spec)
    x = r.random() * sum(spec[k] for k in keys)
    for k in keys:
        x -= spec[k]
        if x < 0:
            return k
    return keys[-1]


def clock(t):
    from . import sources as SRC
    return SRC.clock(t)


def hhmm(t):
    return clock(t).split(", ")[1]


def ago(now, t):
    d = max(0.0, now - t)
    if d < 5:
        return "gerade eben"
    if d < 60:
        return f"vor {int(d)} Minuten"
    if d < 120:
        return "vor 1 Stunde"
    if d < DAY:
        return f"vor {int(d // 60)} Stunden"
    n = int(d // DAY)
    return "vor 1 Tag" if n == 1 else f"vor {n} Tagen"


# ------------------------------------------------------------------ Roster (Dichtemodell)
def _poisson(r, lam):
    import math
    L, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= r.random()
        if p <= L:
            return k
        k += 1


def label(s):
    """Anzeigename mit Entfernung: "Ingrid M. (38 km Richtung Osten, Brunnental)"."""
    if s.get("intl"):
        km = f"{s['km']:,}".replace(",", ".")
        return f"{s['name']} ({s['ortname']} · {km} km)"
    return f"{s['name']} ({s['km']} km Richtung {s['richtung']}, {s['ortname']})"


def kanal(s, wohnort="kleinstadt"):
    if s.get("intl"):
        return channel_name("international", wohnort)
    return channel_name("regional", wohnort) if s["km"] <= 25 else channel_name("ueberregional", wohnort)


_AVOID = {}


def avoid_first_name(seed, first):
    """Vorname der Spielfigur (#110): Kontakte tragen nie denselben Vornamen. Pro Seed gemerkt,
    damit die vielen roster()-Aufrufer ihre Signatur behalten; der Cache-Schluessel enthaelt ihn."""
    _AVOID[seed] = str(first or "").strip()


def roster(seed, wohnort="kleinstadt"):
    return _roster(seed, wohnort, _AVOID.get(seed, ""))


@lru_cache(maxsize=64)
def _roster(seed, wohnort="kleinstadt", avoid=""):
    """Die erreichbaren Ueberlebenden (nur ONLINE-Menschen kommen vor; alle anderen sind fuer
    das Spiel stumm). Dichtemodell: je Entfernungsring Poisson-verteilte Bewohner
    (``dichte.ringe``), jeder mit ``online_anteil`` online, nur ein Teil schreibt oeffentlich.
    Je Seed deterministisch. Entscheidung (dokumentiert): Es gibt immer einen "Anker" (s1),
    30-80 km entfernt, offen/einsam, gut erreichbar und bis spaet online - damit das Spiel am
    ersten Tag nicht tot ist; er ist weit weg, nie aus der Strasse."""
    D = _data()
    C_ = D["dichte"]
    fak = WOHNORT_DICHTE.get(wohnort, WOHNORT_DICHTE["kleinstadt"])   # Wohnort (#68)
    r = random.Random(f"{seed}|survivors")
    p_on = C_["online_anteil"][0] + r.random() * (C_["online_anteil"][1] - C_["online_anteil"][0])
    kms = []
    for (lo, hi, lam), fk in zip(C_["ringe"], fak):
        for _ in range(_poisson(r, lam * fk)):
            km = (lo * lo + r.random() * (hi * hi - lo * lo)) ** 0.5      # flaechengleich
            if r.random() < p_on:
                kms.append(km)
    kms.sort()
    kms = kms[:C_["max_aktiv"] - 1]
    a0, a1 = C_["anker_km"]
    people = [(a0 + r.random() * (a1 - a0), True)] + [(k, False) for k in kms]
    out, used = [], set()
    arch_names = sorted(D["archetypen"])
    for i, (km, anchor) in enumerate(people):
        arch = r.choice(("offen", "einsam")) if anchor else arch_names[r.randrange(len(arch_names))]
        A = D["archetypen"][arch]
        sex = r.choice(("m", "f"))
        while True:
            vor = D["vornamen"][sex][r.randrange(len(D["vornamen"][sex]))]
            ini = D["nachnamen_initialen"][r.randrange(len(D["nachnamen_initialen"]))]
            name = f"{vor} {ini}."
            if name not in used and vor != avoid:
                used.add(name)
                break
        beruf = D["berufe"][r.randrange(len(D["berufe"]))][0 if sex == "m" else 1]
        val = {k: round(A[k][0] + r.random() * (A[k][1] - A[k][0]), 3)
               for k in ("trust", "fear", "resp")}
        first_t = (-0.1 + r.random() * 1.8) * DAY
        offline_t = (2.5 + r.random() * 2.0) * DAY            # Strom/Akku des Ueberlebenden
        posts = r.random() < C_["post_anteil"]
        if anchor:
            val["resp"] = max(val["resp"], 0.75)
            offline_t = max(offline_t, 3.8 * DAY)
            first_t = r.random() * 0.3 * DAY
            posts = True
        kind = _wb(r, A["anfragen"])
        req = {"kind": kind, "hours": round(4 + r.random() * 8, 1)}
        ortname = D["orte"][r.randrange(len(D["orte"]))]
        out.append({"id": f"s{i + 1}", "vorname": vor, "name": name, "sex": sex,
                    "age": 24 + r.randrange(55), "beruf": beruf, "km": max(1, int(round(km))),
                    "richtung": C_["richtungen"][r.randrange(8)], "ortname": ortname,
                    "ort": "in " + ortname, "arch": arch, **val, "posts": posts,
                    "first_t": first_t, "offline_t": offline_t,
                    "fragt_wann": "erst" if anchor else A["fragt_wann"], "request": req,
                    "anchor": anchor, "intl": False})
    out += _international(seed, r, D, arch_names)
    return tuple(out)


def _international(seed, r, D, arch_names):
    """Internationale Kontakte aus der weltweiten Ueberlebensrate: wenige, sehr weit weg (ausserhalb
    jeder Reichweite), andere Zeitzonen, schreiben Englisch. Je Seed deterministisch; ids i1..i3."""
    I = D["international"]
    ri = random.Random(f"{seed}|intl")
    n = min(I["max"], _poisson(ri, I["lambda"]))
    pool = list(I["personen"])
    out = []
    for k in range(n):
        if ri.random() > I["online_anteil"]:
            continue
        p = pool.pop(ri.randrange(len(pool)))
        arch = arch_names[ri.randrange(len(arch_names))]
        A = D["archetypen"][arch]
        val = {kk: round(A[kk][0] + ri.random() * (A[kk][1] - A[kk][0]), 3)
               for kk in ("trust", "fear", "resp")}
        loc_hour = (ri.random() * 24)             # Zeitzone: schreibt zu seiner Tageszeit
        first_t = ((ri.random() * 1.6) + (p["utc"] - 1) / 24.0 * 0.2) * DAY
        out.append({"id": f"i{len(out) + 1}", "vorname": p["name"].split()[0], "name": p["name"],
                    "sex": "x", "age": 25 + ri.randrange(45), "beruf": "",
                    "km": ri.randrange(p["km"][0], p["km"][1]), "richtung": "", "ortname": p["ort"],
                    "ort": p["ort"], "arch": arch, **val, "posts": True,
                    "first_t": first_t, "offline_t": (2.5 + ri.random() * 2.0) * DAY,
                    "fragt_wann": "nie", "request": None, "anchor": False, "intl": True,
                    "utc": p["utc"], "_h": round(loc_hour, 1)})
    return out


def by_id(seed, sid, wohnort="kleinstadt"):
    return next((s for s in roster(seed, wohnort) if s["id"] == sid), None)


def sender_ok(s, t):
    """Kann der Ueberlebende zur Zeit ``t`` senden? (Internet-Timeline + eigener Strom)"""
    return t < s["offline_t"] and internet_at(t) >= ONLINE_MIN


def _fill(text, s, extra=None):
    d = {"vorname": s["vorname"], "name": s["name"], "beruf": s["beruf"], "ort": s["ort"]}
    d.update(extra or {})
    text = text.replace("aus {ort}", "aus {ortname}")      # "aus in X" -> "aus X" (#110)
    d["ortname"] = s.get("ortname", s["ort"])
    for k, v in d.items():
        text = text.replace("{" + k + "}", str(v))
    return text


# ------------------------------------------------------------------ Beitraege im Feed
@lru_cache(maxsize=1)
def _ambient():
    """Feste Beitraege (data/social_feed.json 'ambient'): Alltag bis zur Nacht, verwirrte
    letzte Beitraege aus anderen Zeitzonen, danach automatische Beitraege. Nur Daten."""
    f = json.loads((DATA / "social_feed.json").read_text(encoding="utf-8"))
    return tuple({"id": a["id"], "kind": "post", "sid": None, "von": a["von"], "kanal": a["kanal"],
                  "t": a["t_h"] * 60.0, "text": a["text"]} for a in f["ambient"])


@lru_cache(maxsize=64)
def survivor_posts(seed, wohnort="kleinstadt"):
    """Alle Beitraege der Woche (Zeit, Art, Text): reine Funktion des Seeds. Feste Beitraege
    (Nachbarschaft/Zeitzonen/Automatik) + Beitraege der oeffentlich schreibenden Ueberlebenden,
    letztere nur solange Netz und Strom da sind."""
    D = _data()
    out = [dict(a) for a in _ambient()]
    for s in roster(seed, wohnort):
        if not s["posts"]:
            continue
        r = random.Random(f"{seed}|post|{s['id']}")
        kinds = [r.choice(("lebenszeichen", "suche")), "stimmung", "ausdauer"]
        if s.get("intl"):
            kinds = kinds[:1]                     # wenige Beitraege: ein Lebenszeichen
        t, k = s["first_t"], 0
        while k < len(kinds) and t < s["offline_t"]:
            if internet_at(t) >= ONLINE_MIN:
                pool = (D["international"]["posts"][s["arch"]] if s.get("intl")
                        else D["posts"][s["arch"]][kinds[k]])
                out.append({"id": f"{s['id']}:p{k}", "kind": "post", "sid": s["id"],
                            "von": label(s), "kanal": kanal(s, wohnort), "t": t,
                            "text": _fill(pool[r.randrange(len(pool))], s)})
                k += 1
            t += (0.4 + 0.8 * r.random()) * DAY
        last = s["offline_t"] - 0.1 * DAY
        if s.get("intl"):
            continue
        if last > 0 and internet_at(last) >= ONLINE_MIN:
            pool = D["posts"][s["arch"]]["leise"]
            out.append({"id": f"{s['id']}:p9", "kind": "post", "sid": s["id"], "von": label(s),
                        "kanal": kanal(s, wohnort), "t": last,
                        "text": _fill(pool[r.randrange(len(pool))], s)})
    out.sort(key=lambda p: (p["t"], p["id"]))
    return tuple(out)


# ------------------------------------------------------------------ Antworten / Bitten
def _delay(r, s):
    """Antwortverzoegerung in Minuten: Erreichbarkeit (resp) bestimmt die Groesse."""
    return (30 + 300 * (1 - s["resp"])) * (0.6 + 0.8 * r.random())


def _reply_prob(s, kind):
    p = 0.04 + 0.25 * s["resp"] * (0.5 + 0.5 * s["trust"])
    if kind in ("lebenszeichen", "suche"):
        p += 0.05
    return min(0.97, p)


def _make_request(seed, s, t_msg, force=None):
    D = _data()
    q = dict(s["request"], kind=force) if force else s["request"]
    r = random.Random(f"{seed}|req|{s['id']}")
    pool = D["anfragen"][q["kind"]]
    deadline = t_msg + q["hours"] * 60
    same_day = int((deadline + 420) // DAY) == int((t_msg + 420) // DAY)
    frist = (hhmm(deadline) if same_day else clock(deadline)) + " Uhr"
    text = _fill(pool[r.randrange(len(pool))], s, {"frist": frist})
    return {"id": f"req:{s['id']}", "sid": s["id"], "kind": q["kind"], "since": t_msg,
            "deadline": deadline, "frist": frist, "text": text, "von": label(s)}


def request_status(req, answers, now):
    """Stand einer Bitte, rein aus den Antworten des Spielers: offen | erfuellt | zugesagt |
    abgelehnt | verfallen."""
    for a in sorted(answers, key=lambda a: a["t"]):
        if a["sid"] != req["sid"] or a["t"] < req["since"]:
            continue
        if a["kind"] == "ablehnen":
            return "abgelehnt"
        if a["t"] > req["deadline"]:
            continue
        if req["kind"] == "melden" and a["kind"] in ("zusagen", "auskunft", "nachricht"):
            return "erfuellt"
        if req["kind"] == "auskunft" and a["kind"] == "auskunft":
            return "erfuellt"
        if req["kind"] == "treffen" and a["kind"] == "zusagen":
            return "zugesagt"
    return "verfallen" if now > req["deadline"] else "offen"


def _answer_outcome(req, a):
    """Wirkung EINER Antwort auf eine (sichtbare) Bitte: erfuellt|zugesagt|abgelehnt|kontakt."""
    if req is None or a["t"] < req["since"]:
        return "abgelehnt" if a["kind"] == "ablehnen" else "kontakt"
    st = request_status(req, [a], a["t"])
    return st if st in ("erfuellt", "zugesagt", "abgelehnt") else "kontakt"


# ------------------------------------------------------------------ Nachrichten des Spielers
CHANNELS = ("nachbarschaft", "regional", "ueberregional", "international")
LANGS = ("de", "en", "other")
ORT_LEVELS = ("keiner", "vage", "stadt", "genau")
TONES = ("ruhig", "hoffnungsvoll", "aengstlich", "traurig", "sachlich")
MAX_MSG = 600


def channel_name(ch, wohnort="kleinstadt"):
    return WOHNORT_KANAL.get(wohnort, {}).get(ch) or _data()["kanaele"][ch]


def home_place(seed):
    """Fiktiver Heimatort der Spielfigur (Fakt fuer den Planer, falls der Spieler seinen Ort nennen
    will). Je Seed fest; keiner der Orte der Ueberlebenden."""
    pool = _data()["heimatorte"]
    return pool[random.Random(f"{seed}|home").randrange(len(pool))]


# Behauptungsgruppen (zweisprachig): kommt eine Gruppe in der Nachricht vor, aber nicht im
# Originaltext des Spielers, hat das LLM etwas hinzuerfunden -> die Nachricht wird verworfen.
CLAIM_GROUPS = {
    "vorraete": ("vorrat", "vorräte", "supplies", "provisions", "food", "lebensmittel", "nahrung",
                 "konserven"),
    "gesundheit": ("gesund", "healthy", "unverletzt", "uninjured", "wohlauf", "in good health",
                   "unharmed", "no injur", "not sick", "nicht krank"),
    "wasser": ("wasser", "water"),
    "strom": ("strom", "electricity", "power ", "electric"),
    "waffen": ("waffe", "weapon", "gun"),
    "medizin": ("medizin", "medicine", "medikament", "medical", "arzt", "doctor", "nurse"),
    "fahrzeug": ("auto ", "car ", "fahrzeug", "vehicle", "truck", "bike", "fahrrad"),
    "platz": ("platz für", "room for", "space for", "bett", "shelter", "unterkunft", "schlafplatz"),
    "familie": ("familie", "family", "kinder", "children", "wife", "husband"),
}
LOC_TOKEN = None


def _norm(s):
    return " " + s.lower().replace("ß", "ss") + " "


def guard_message(out, inp, allowed=""):
    """True, wenn ``out`` (Beitragstext, evtl. uebersetzt) keine Behauptung enthaelt, die der Spieler
    nicht gemacht hat: keine Zahl, keine Behauptungsgruppe (Vorraete, Gesundheit, Wasser, Strom,
    Medizin, ...) und kein auffaellig laengerer Text. ``allowed`` = Fakten, die der Planer aus dem
    Spielstand bekam (z. B. der eigene Ortsname)."""
    o, i, a = _norm(out), _norm(inp), _norm(allowed)
    for g in CLAIM_GROUPS.values():
        if any(t in o for t in g) and not any(t in i for t in g):
            return False
    import re
    nums = set(re.findall(r"\d+", i + a))
    if any(n not in nums for n in re.findall(r"\d+", o)):
        return False
    return len(out) <= 2.5 * len(inp) + 120


def derive_kind(msg):
    """Art der Nachricht fuer die Antwortlogik (aus den Merkmalen)."""
    if msg.get("vorlage") in POST_KINDS:
        return msg["vorlage"]
    if msg.get("bietet_hilfe") and not msg.get("bittet_hilfe"):
        return "hilfe_angebot"
    if msg.get("schlaegt_gruppe") or msg.get("schlaegt_treffen") or msg.get("bittet_hilfe"):
        return "suche"
    if msg.get("text", "").strip().endswith("?"):
        return "frage_lage"
    return "lebenszeichen"


def normalize_message(raw, player_text="", allowed=""):
    """Rohnachricht (LLM-Vorschlag) -> (Nachricht|None, Gruende). Schema fest; Text maximal 600
    Zeichen; Merkmale nur aus festen Wertemengen. Prueft den Text gegen den Originaltext des
    Spielers (``guard_message``): bei Verdacht auf hinzugefuegte Behauptungen werden die WORTE DES
    SPIELERS selbst gepostet (``wortlaut=True``). Die Vorlage ``vorlage`` ist nur ein Rueckfall
    fuer den Stub ohne Text."""
    if not isinstance(raw, dict):
        return None, ["keine Nachricht"]
    why = []
    vor = raw.get("vorlage") if raw.get("vorlage") in POST_KINDS else None
    text = " ".join(str(raw.get("text") or "").split())[:MAX_MSG]
    wortlaut = bool(raw.get("wortlaut"))
    if not text and vor:
        text = _data()["spieler_posts"][vor]
    if not text:
        return None, ["Nachricht ohne Text"]
    if not vor and player_text and not guard_message(text, player_text, allowed):
        text = " ".join(player_text.split())[:MAX_MSG]
        wortlaut = True
        why.append("Text enthielt Neues; die Worte des Spielers werden unveraendert gepostet")
    lang = raw.get("language") if raw.get("language") in LANGS else "de"
    if wortlaut:
        lang = "de" if why else lang
    chans = []
    for c in raw.get("channels") or []:
        if c == "alle":
            chans = list(CHANNELS)
            break
        if c in CHANNELS and c not in chans:
            chans.append(c)
    if not chans:
        chans = ["regional", "ueberregional"]
    ort = raw.get("ort") if raw.get("ort") in ORT_LEVELS else "keiner"
    if ort == "genau" and not (any(ch.isdigit() for ch in text) or "str" in text.lower()):
        ort = "stadt"                       # keine Adresse im Text -> hoechstens die Stadt
    msg = {"text": text, "language": lang, "channels": chans, "ort": ort,
           "bietet_hilfe": bool(raw.get("bietet_hilfe")), "bittet_hilfe": bool(raw.get("bittet_hilfe")),
           "schlaegt_treffen": bool(raw.get("schlaegt_treffen")),
           "schlaegt_gruppe": bool(raw.get("schlaegt_gruppe")),
           "ton": raw.get("ton") if raw.get("ton") in TONES else "ruhig"}
    if wortlaut:
        msg["wortlaut"] = True
    if vor:
        msg["vorlage"] = vor
    return msg, why


# ------------------------------------------------------------------ Reichweite / Sprache
def _reach(s, channels):
    """Wer sieht eine Nachricht in diesen Kanaelen? (deterministische Tabelle, siehe Doku)"""
    best = 0.0
    for ch in channels:
        if ch == "nachbarschaft":
            v = 0.0                              # stumm: niemand aus der Strasse lebt
        elif s.get("intl"):
            v = 1.0 if ch == "international" else 0.0
        elif ch == "regional":
            v = 1.0 if s["km"] <= 25 else 0.3
        elif ch == "ueberregional":
            v = 0.8 if s["km"] <= 25 else 1.0
        else:                                    # international: nur wer Englisch liest
            v = 0.4
        best = max(best, v)
    return best


def _lang_factor(s, language):
    if s.get("intl"):
        return {"en": 1.0, "de": _data()["international"]["versteht_deutsch"], "other": 0.3}[language]
    f = {"de": 1.0, "en": 0.8, "other": 0.3}[language]
    if language == "en" and s["age"] >= 65:
        f *= 0.5
    return f


def _feature_factor(s, msg):
    f = 1.0
    if s["arch"] == "misstrauisch":
        f *= {"genau": 0.6, "stadt": 0.85}.get(msg["ort"], 1.0)
    if msg["bietet_hilfe"]:
        f *= 1.15
    return f


def _intent(s, msg, rr):
    """Was will die Antwort? standard | gruppe_ja | gruppe_schon | kommt | unterstuetzung"""
    if s.get("intl"):
        return "gruppe_ja" if msg["schlaegt_gruppe"] else "unterstuetzung"
    if msg["schlaegt_gruppe"]:
        x = rr.random()
        if x < 0.45:
            return "gruppe_ja"
        if x < 0.7:
            return "gruppe_schon"
    if msg["ort"] in ("stadt", "genau") and s["km"] <= 60 and s["arch"] in ("offen", "einsam") \
            and rr.random() < 0.35:
        return "kommt"
    return "standard"


def _bezug(s, msg):
    """Ein Satz, der sich auf ein extrahiertes Merkmal bezieht (Vorlage, nie ein Zitat)."""
    D = _data()
    B = D["international"]["bezug"] if s.get("intl") else D["bezug"]
    for key, cond in (("gruppe", msg["schlaegt_gruppe"]), ("ort_genau", msg["ort"] == "genau"),
                      ("ort_stadt", msg["ort"] == "stadt"), ("hilfe", msg["bietet_hilfe"])):
        if cond:
            return B[key]
    return ""


def simulate(seed, my_posts, my_answers, wohnort="kleinstadt"):
    """Alle Antworten, Folgenachrichten und Bitten der Ueberlebenden auf das, was der Spieler
    getan hat. Reine Funktion; Ergebnis (events, requests).

    * Auf jeden Beitrag antwortet jeder noch nicht angesprochene Ueberlebende mit
      Wahrscheinlichkeit ``_reply_prob`` x Kanal-Reichweite x Sprachfaktor x Merkmalsfaktor, nach
      ``_delay`` - nur wenn er dann senden kann. Merkmale (Gruppe, Ort, Hilfe) bestimmen die
      Absicht und einen Bezugssatz; der Text kommt aus Vorlagen.
    * Auf jede Antwort des Spielers folgt (wenn der Ueberlebende senden kann) EINE Folgenachricht.
    * Die Bitte (mit Frist) haengt an der ersten passenden Nachricht; ``kommt`` erzeugt eine Bitte
      vom Typ ``treffen``. Internationale Kontakte bitten nie.
    * Verstreicht die Frist unbeantwortet, schreibt der Ueberlebende einen Nachtrag.
    """
    D = _data()
    events, reqs, engaged = [], {}, set()
    items = ([("post", p["t"], p) for p in my_posts] + [("answer", a["t"], a) for a in my_answers])
    items.sort(key=lambda x: (x[1], 0 if x[0] == "post" else 1))

    def attach(s, ev, first_contact_msg, force=None):
        """Bitte an die Nachricht haengen, wenn die Regel passt und noch keine existiert."""
        if s["id"] in reqs or s.get("intl"):
            return
        # hoechstens MAX_OPEN_REQUESTS gleichzeitig offene Bitten (nach Zeit, nicht nach Antwort)
        if sum(1 for q in reqs.values() if q["deadline"] > ev["t"]) >= MAX_OPEN_REQUESTS:
            return
        if force or s["fragt_wann"] == "erst" or first_contact_msg == "follow":
            reqs[s["id"]] = _make_request(seed, s, ev["t"], force)
            ev["request"] = reqs[s["id"]]["id"]
            ev["text"] += " " + reqs[s["id"]]["text"]

    for kind, _, it in items:
        if kind == "post":
            msg = {"channels": it.get("channels") or ["regional", "ueberregional"],
                   "language": it.get("language", "de"), "ort": it.get("ort", "keiner"),
                   "bietet_hilfe": it.get("bietet_hilfe", False),
                   "schlaegt_gruppe": it.get("schlaegt_gruppe", False)}
            for s in roster(seed, wohnort):
                if s["id"] in engaged or not sender_ok(s, it["t"]):
                    continue
                vis = _reach(s, msg["channels"]) * _lang_factor(s, msg["language"])
                if vis <= 0:
                    continue
                rr = random.Random(f"{seed}|reply|{s['id']}|{it['idx']}")
                anchor = s.get("anchor") and it["kind"] in ("lebenszeichen", "suche") and vis >= 0.7
                p = _reply_prob(s, it["kind"]) * vis * _feature_factor(s, msg)
                if not (anchor or rr.random() < p):
                    continue
                t = it["t"] + _delay(rr, s)
                if not sender_ok(s, t):
                    continue
                intent = _intent(s, msg, rr)
                bezug = _bezug(s, msg)
                if s.get("intl"):
                    pool = D["international"]["antworten"][
                        intent if intent in D["international"]["antworten"] else "standard"]
                else:
                    pool = (D["intents"][intent] if intent in D["intents"]
                            else D["antworten"][s["arch"]][it["kind"]])
                body = _fill(pool[rr.randrange(len(pool))], s)
                ev = {"id": f"r:{s['id']}:{it['idx']}", "kind": "reply", "sid": s["id"],
                      "von": label(s), "t": t, "intent": intent,
                      "text": (bezug + " " + body).strip()}
                engaged.add(s["id"])
                attach(s, ev, "reply", "treffen" if intent == "kommt" else None)
                events.append(ev)
        else:
            s = by_id(seed, it["sid"], wohnort)
            engaged.add(s["id"])
            rr = random.Random(f"{seed}|follow|{s['id']}|{it['idx']}")
            t = it["t"] + _delay(rr, s) * 0.6
            if not (sender_ok(s, it["t"]) and sender_ok(s, t)):
                continue
            req = reqs.get(s["id"])
            out = _answer_outcome(req, it)
            if s.get("intl"):
                pool = D["international"]["antworten"]["standard"]
            else:
                pool = D["folgen"][s["arch"]][out]
            ev = {"id": f"f:{s['id']}:{it['idx']}", "kind": "follow", "sid": s["id"],
                  "von": label(s), "t": t, "text": _fill(pool[rr.randrange(len(pool))], s)}
            attach(s, ev, "follow")
            events.append(ev)
    now_end = 99 * DAY
    for sid, req in sorted(reqs.items()):
        s = by_id(seed, sid, wohnort)
        if request_status(req, my_answers, now_end) == "verfallen" and sender_ok(s, req["deadline"] + 30):
            events.append({"id": f"n:{sid}", "kind": "nachtrag", "sid": sid, "von": label(s),
                           "t": req["deadline"] + 30, "text": D["verfallen"][s["arch"]]})
    events.sort(key=lambda e: (e["t"], e["id"]))
    return events, reqs


def timeline(sim):
    """Alle Feed-Eintraege (Beitraege + Antworten), nach Zeit, mit Anzeige-Feldern."""
    events, reqs = simulate(sim.seed, sim.my_posts, sim.my_answers, sim.wohnort)
    allev = list(survivor_posts(sim.seed, sim.wohnort)) + events
    for e in allev:
        e["req"] = reqs.get(e.get("request")[4:]) if e.get("request") else None
    allev.sort(key=lambda e: (e["t"], e["id"]))
    return allev, reqs


# ------------------------------------------------------------------ Lesen (rein)
def visible_unseen(sim):
    """Neue (ungelesene) Eintraege, die jetzt schon da sind - neueste zuerst."""
    allev, _ = timeline(sim)
    new = [e for e in allev if e["t"] <= sim.t and e["id"] not in sim.social_seen]
    return sorted(new, key=lambda e: (-e["t"], e["id"]))


def seen_survivors(sim):
    """Ueberlebende, von denen der Spieler schon etwas gelesen hat (id -> Roster-Eintrag)."""
    allev, _ = timeline(sim)
    ids = {e["sid"] for e in allev if e["id"] in sim.social_seen}
    return [s for s in roster(sim.seed, sim.wohnort) if s["id"] in ids]


def requests_known(sim):
    """Bitten, die der Spieler schon gelesen hat, mit aktuellem Stand."""
    allev, reqs = timeline(sim)
    out = []
    for e in allev:
        if e.get("request") and e["id"] in sim.social_seen:
            q = reqs[e["request"][4:]]
            out.append(dict(q, status=request_status(q, sim.my_answers, sim.t)))
    return out


def social_contacts(sim):
    """Fuer den Planer: bekannte Ueberlebende (ziel = id), mit offener Bitte falls vorhanden."""
    known = {q["sid"]: q for q in requests_known(sim)}
    out = []
    for s in seen_survivors(sim):
        c = {"ziel": s["id"], "name": s["name"], "km": s["km"], "richtung": s["richtung"],
             "ort": s["ortname"]}
        q = known.get(s["id"])
        if q:
            c["bitte"] = {"art": q["kind"], "frist": q["frist"], "stand": q["status"]}
        out.append(c)
    return out


def unseen_count(sim):
    return len(visible_unseen(sim))


# ------------------------------------------------------------------ Texte des Spielers
def post_text(kind):
    return _data()["spieler_posts"][kind]


def infra_text(sim):
    p = "an" if sim.power_ok() else ("flackert" if sim.power() > 0 else "aus")
    w = sim.water_pressure()
    wt = "an" if w > 0.5 else ("schwach" if w > 0.02 else "aus")
    return f"Strom {p}, Leitungswasser {wt}"


def answer_text(kind, sim, s):
    """Text der Antwort des Spielers. ``auskunft`` nennt den WIRKLICHEN Stand aus dem Sim-Kern."""
    if kind == "auskunft":
        return f"Bei mir: {infra_text(sim)}."
    if kind == "zusagen":
        return "Ja, ich bin da und helfe, so gut ich kann."
    return "Tut mir leid, das kann ich gerade nicht."
