"""Smartphone-Overlay (#75): Aufbereitung und Aktionen fuer ``/api/phone*``.

Eisernes Prinzip: Dieses Modul LIEST den Sim-Zustand nur (``view``, ``content``) und fuehrt jede
Handlung als Sim-Kern-Aktion aus (``act``): ueber ``play.Game.interact`` mit einem Aktions-Schritt
(``phone_check``-Familie: ``call_number``, ``social_media``, ``post_social``, ``reply_social``,
``phone_charge`` bzw. die gleich aufgebauten Definitionen fuer Nachrichten/News). Damit kosten
Handlungen Spielzeit und Akku (``sim.phone_use``), scheitern ohne Handy/Akku/Netz mit Grund, und
nichts entsteht aus dem Nichts. Angezeigt wird nur, was der Spieler durch Sim-Aktionen bereits
GESEHEN hat (``phone_seen``, ``social_seen``, ``news_read``, ``calls``). Posts/Antworten sind der
Wortlaut des Spielers (``wortlaut``), das LLM ist hier nie beteiligt (Erzaehlung nur als Vorlage).
Einzige reine Darstellung ohne Sim-Wirkung: die Taschenlampe (der Sim-Kern kennt kein Licht).
"""
from __future__ import annotations

import copy

from app.sim import constants as C
from app.sim import decay_world

from . import actions as ACT
from . import contacts as CON
from . import sources as SRC
from . import survivors as SURV

APPS = (("messages", "Nachrichten"), ("calls", "Telefon"), ("social", "Social"), ("contacts", "Kontakte"),
        ("news", "News"),
        ("flashlight", "Taschenlampe"), ("settings", "Einstellungen"))
EMERGENCY_NUMBERS = ("112", "110", "911")
MAX_TEXT = SURV.MAX_MSG


class PhoneError(Exception):
    """Ungueltige Anfrage (HTTP 400): unbekannte App/Aktion, fehlende Parameter."""


# Definitionen fuer Handlungen ohne eigene Kanon-Aktion (gleicher Aufbau wie actions/*.json, damit
# ``actions.run_action`` sie genauso validiert/ausfuehrt; Replay nimmt die eingefrorene Definition).
def _info_def(aid, name, source, query, erz):
    return {"id": aid, "name": name, "beschreibung": name + " (Handy-Overlay).", "version": 1,
            "herkunft": "canon",
            "bedingungen": [{"art": "hat_item", "item": "phone"},
                            {"art": "ressource", "ressource": "phone_battery", "min": 0.02}],
            "wirkungen": [{"effect": "info", "params": {"source": source, "query": query}}],
            "erzaehlung": erz}


DEF_MESSAGES = {q: _info_def("phone_messages_read", "Nachrichten lesen", "phone_messages", q,
                             "Du öffnest die Nachrichten auf dem Handy.") for q in ("unread", "all")}
DEF_NEWS = _info_def("phone_news_read", "Nachrichten-App öffnen", "news", "latest",
                     "Du öffnest die Nachrichten-App.")


# ------------------------------------------------------------------ Lesen
def _clock(sim):
    m = int(sim.t + SRC.START_MIN)
    return f"{m % 1440 // 60:02d}:{m % 60:02d}", m // 1440


def _hhmm(t):
    m = int(t + SRC.START_MIN)
    return f"{m % 1440 // 60:02d}:{m % 60:02d}", m // 1440


def _reason(sim):
    """(Code, Text) warum das Handy nicht benutzbar ist, sonst (None, None)."""
    if not sim.alive:
        return "dead", "Du bist tot."
    if not sim.phone_reachable():
        return "no_phone", "Das Handy ist nicht bei dir."
    if sim.devices["phone"]["battery"] < SRC.PHONE_BATTERY_MIN:
        return "battery_empty", "Der Akku des Handys ist leer."
    return None, None


def _network(sim):
    net = SRC.network(sim)
    access = max(net["cellular"], 1.0 if net["wifi"] else 0.0)
    bars = 0 if (access < 0.05 and not net["wifi"]) else max(1, min(4, round(access * 4)))
    label = ("Kein Netz" if bars == 0 else "Netz ohne Internet" if not net["online"]
             else "WLAN verbunden" if net["wifi"] else "Verbunden")
    return {"mobile": round(net["cellular"], 2), "internet": round(net["internet"], 2),
            "wifi": bool(net["wifi"]), "online": bool(net["online"]), "bars": bars,
            "label": label}


def _signal_due(sim, online):
    sig, day = SRC._signal(sim)
    return sig if (online and sim.day() >= day and sig["id"] not in sim.phone_seen) else None


def _unread(sim, net):
    seen = sim.phone_seen
    n = sum(1 for m in SRC._thread_messages(sim) if m["id"] not in seen)
    n += 1 if _signal_due(sim, net["online"]) else 0
    social = SURV.unseen_count(sim) if net["online"] else 0
    return {"messages": n, "social": social}


def can_charge(sim):
    if not sim.phone_reachable():
        return False, "Das Handy ist nicht bei dir."
    if sim.pos not in sim.world.home_rooms:
        return False, "Hier gibt es keine Steckdose."
    if sim.power() < C.CHARGE_POWER_MIN:
        return False, "Es gibt keinen Strom."
    return True, None


def view(s):
    """Zustand des Handys (nur lesend, keine Zeit)."""
    sim = s.sim
    clock, day = _clock(sim)
    code, why = _reason(sim)
    has = sim.phone_reachable()
    out = {"available": code is None, "reason": why, "reason_code": code,
           "battery_pct": int(round(sim.devices["phone"]["battery"] * 100)) if has else None,
           "charging": False, "clock": clock, "day": day,
           "flashlight": bool(getattr(s, "phone_flashlight", False)) and code is None,
           "apps": [{"id": i, "name": n} for i, n in APPS]}
    if not has:
        out.update(network=None, unread={"messages": 0, "social": 0}, can_charge=False,
                   can_charge_reason=why)
        return out
    net = _network(sim)
    ok, cwhy = can_charge(sim)
    unread = _unread(sim, net) if code is None else {"messages": 0, "social": 0}
    out.update(network=net, unread=unread, can_charge=ok, can_charge_reason=cwhy)
    badges = {"messages": unread["messages"], "social": unread["social"],
              "contacts": 1 if CON.window(sim)["phase"] == "closing" else 0}
    for a in out["apps"]:
        a["badge"] = badges.get(a["id"], 0)
    return out


def _contact_name(target, contacts):
    for c in contacts:
        if c["target"] == target:
            return c["name"]
    return "Unbekannte Nummer"


def _call_texts(sim):
    """Alle Anrufe (neueste zuerst) mit Ergebnis-Text aus der Datendatei (Netz zum Anrufzeitpunkt)."""
    data = SRC._calls()
    contacts = SRC.contacts(sim)
    out = []
    for idx, (t, target, oid) in enumerate(sim.calls):
        cls, _, arg = target.partition(":")
        day = t / SRC.DAY
        hour = int(t + SRC.START_MIN) % int(SRC.DAY) // 60
        cell = decay_world._interp(C.INFRA_CELLULAR_POINTS, int(t / C.TICK_MINUTES) * C.TICK_MINUTES / SRC.DAY)
        outs = []
        for rule in data["ziele"][cls]:
            outs += [(o, SRC._rule_matches(rule.get("wenn", {}), day, hour, cell))
                     for o in rule["ausgaenge"] if o["id"] == oid]
        pick = next((o for o, m in outs if m), outs[0][0] if outs else None)
        name = arg if cls == "family" else ""
        clock, d = _hhmm(t)
        out.append({"idx": idx, "t": round(t, 1), "clock": clock, "day": d, "target": target,
                    "name": _contact_name(target, contacts), "outcome": oid,
                    "kind": pick["kind"] if pick else "",
                    "text": (pick["text"].replace("{name}", name) if pick else "")})
    out.reverse()
    return out


def _content_messages(s):
    sim = s.sim
    seen = sim.phone_seen
    msgs = [m for m in SRC._thread_messages(sim) if m["id"] in seen]
    sig, _day = SRC._signal(sim)
    if sig["id"] in seen:
        msgs.append({"id": sig["id"], "kategorie": "signal", "von": sig["von"], "wann": "",
                     "text": sig["text"]})
    threads = {}
    for m in msgs:
        th = threads.setdefault(m["von"], {"from": m["von"], "kategorie": m["kategorie"],
                                           "messages": []})
        th["messages"].append({"id": m["id"], "wann": m["wann"], "text": m["text"]})
    net = _network(sim)
    return {"threads": list(threads.values()), "unread": _unread(sim, net)["messages"]}


def _content_calls(s):
    sim = s.sim
    seen_msgs = {m["von"]: m for m in SRC._thread_messages(sim) if m["id"] in sim.phone_seen}
    contacts = []
    for c in SRC.contacts(sim):
        item = dict(c)
        last = seen_msgs.get(c["name"])
        if c["target"].startswith("family:") and last:
            item["last_message"] = {"wann": last["wann"], "text": last["text"]}
        contacts.append(item)
    calls = _call_texts(sim)
    return {"contacts": contacts, "calls": calls, "last_call": calls[0] if calls else None,
            "emergency_numbers": list(EMERGENCY_NUMBERS)}


def _content_social(s):
    sim = s.sim
    wo = sim.wohnort
    channels = [{"id": c, "name": SURV.channel_name(c, wo)} for c in SURV.CHANNELS]
    by_name = {c["name"]: c["id"] for c in channels}
    allev, _reqs = SURV.timeline(sim)
    feed = []
    for e in allev:
        if e["id"] not in sim.social_seen:
            continue
        clock, day = _hhmm(e["t"])
        item = {"id": e["id"], "sid": e.get("sid"), "von": e["von"], "kind": e["kind"],
                "kanal": e.get("kanal") or "", "channel": by_name.get(e.get("kanal") or ""),
                "wann": SURV.ago(sim.t, e["t"]), "clock": clock, "day": day, "t": round(e["t"], 1),
                "text": e["text"]}
        q = e.get("req")
        if q:
            st = SURV.request_status(q, sim.my_answers, sim.t)
            item["bitte"] = {"id": q["id"], "art": q["kind"], "frist": q["frist"], "stand": st,
                             "sid": q["sid"]}
        feed.append(item)
    feed.sort(key=lambda x: (-x["t"], x["id"]))
    mine = []
    for p in sim.my_posts:
        clock, day = _hhmm(p["t"])
        mine.append({"idx": p["idx"], "clock": clock, "day": day, "text": p["text"],
                     "channels": [SURV.channel_name(c, wo) for c in p["channels"]],
                     "kind": p.get("kind")})
    answers = []
    for a in sim.my_answers:
        sv = SURV.by_id(sim.seed, a["sid"], wo)
        clock, day = _hhmm(a["t"])
        answers.append({"idx": a["idx"], "clock": clock, "day": day, "sid": a["sid"],
                        "an": sv["name"] if sv else a["sid"], "kind": a["kind"], "text": a["text"]})
    profiles = [{"name": r["von"], "text": r["text"]} for r in sim.reads if r["src"] == "profil"]
    net = _network(sim)
    return {"channels": channels, "feed": feed, "my_posts": mine, "my_answers": answers,
            "profiles": profiles,
            "reply_targets": [{"sid": sv["id"], "name": sv["name"]}
                              for sv in SURV.seen_survivors(sim)],
            "unread": SURV.unseen_count(sim) if net["online"] else 0,
            "online": net["online"], "post_kinds": list(SURV.POST_KINDS),
            "max_text": MAX_TEXT, "last_view": sim.social_last_t}


def _content_contacts(s):
    return CON.view(s.sim)


def _content_news(s):
    sim = s.sim
    frags = {f["id"]: f for f in SRC._news_feed()}
    items = []
    for r in sim.reads:
        if r["src"] == "meldung" and r["id"].startswith("news:"):
            f = frags.get(r["id"][5:])
            if f:
                clock, day = _hhmm(r["t"])
                items.append({"id": f["id"], "source": f["source"], "title": f["title"],
                              "text": f["text"], "clock": clock, "day": day})
    items.reverse()
    return {"items": items, "online": _network(sim)["online"]}


def _content_settings(s):
    sim = s.sim
    b = sim.devices["phone"]["battery"]
    ok, why = can_charge(sim)
    return {"battery_pct": int(round(b * 100)),
            "hours_active": round(b / C.DEVICE_DRAIN_ONLINE_PER_H["smartphone"], 1),
            "hours_standby": round(b / C.DEVICE_DRAIN_IDLE_PER_H["smartphone"], 0),
            "charge_per_hour_pct": int(C.DEVICE_CHARGE_PER_H["smartphone"] * 100),
            "can_charge": ok, "can_charge_reason": why, "network": _network(sim),
            "charge_options": [15, 30, 60, 120]}


def content(s, app):
    """Inhalt einer App: nur bereits Gesehenes. Ohne benutzbares Handy ``None``."""
    if app not in dict(APPS):
        raise PhoneError(f"unbekannte App {app!r}")
    if _reason(s.sim)[0] is not None and not (app == "contacts" and s.sim.alive):
        return None
    fn = {"messages": _content_messages, "calls": _content_calls, "social": _content_social,
          "contacts": _content_contacts,
          "news": _content_news, "settings": _content_settings,
          "flashlight": lambda s_: {"on": bool(getattr(s_, "phone_flashlight", False)),
                                    "note": "Nur Anzeige: Der Sim-Kern kennt noch kein Licht."}}[app]
    return fn(s)


# ------------------------------------------------------------------ Handeln
def _action_def(s, aid):
    d = s.game.registry.get(aid) or ACT.load_canon().get(aid)
    if d is None:
        raise PhoneError(f"Aktion {aid} nicht verfügbar")
    return copy.deepcopy(d)


def _step(s, aid, args):
    from .intent import Step
    return Step("action", action=aid, args=dict(args), definition=_action_def(s, aid))


def _dial_target(params):
    t = params.get("contact") or params.get("target")
    if t:
        if t not in SRC.call_targets():
            raise PhoneError(f"unbekannter Kontakt {t!r}")
        return t
    num = "".join(ch for ch in str(params.get("number") or "") if ch.isdigit())
    if not num:
        raise PhoneError("Kontakt oder Nummer fehlt")
    return "emergency" if num in EMERGENCY_NUMBERS else "unknown"


def _message(params, text, channels):
    kind = params.get("kind")
    raw = {"text": text, "language": params.get("language") or "de", "channels": channels,
           "wortlaut": True}
    if kind in SURV.POST_KINDS:
        raw["vorlage"] = kind
    if kind == "hilfe_angebot":
        raw["bietet_hilfe"] = True
    msg, why = SURV.normalize_message(raw, text)
    if msg is None:
        raise PhoneError("Keine gültige Nachricht: " + "; ".join(why))
    return msg


def _text(params, key="text"):
    text = " ".join(str(params.get(key) or "").split())
    if not text:
        raise PhoneError("Der Text fehlt.")
    if len(text) > MAX_TEXT:
        raise PhoneError(f"Der Text ist zu lang (höchstens {MAX_TEXT} Zeichen).")
    return text


def _plan(s, key, params):
    """(Label, Schritte, braucht_internet) fuer eine Handy-Handlung - sonst PhoneError."""
    from .intent import Step
    if key == "messages.read":
        q = "all" if params.get("all") else "unread"
        d = copy.deepcopy(DEF_MESSAGES[q])
        return "Nachrichten lesen", [Step("action", action=d["id"], args={}, definition=d)], False
    if key == "news.read":
        d = copy.deepcopy(DEF_NEWS)
        return "Nachrichten-App öffnen", [Step("action", action=d["id"], args={}, definition=d)], True
    if key == "social.read":
        return "Soziale Medien ansehen", [_step(s, "social_media", {})], True
    if key == "calls.dial":
        target = _dial_target(params)
        return "Anrufen", [_step(s, "call_number", {"ziel": target})], False
    if key == "social.post":
        text = _text(params)
        chans = params.get("channels") or []
        if isinstance(chans, str):
            chans = [chans]
        if not chans:
            raise PhoneError("Wähle mindestens einen Kanal.")
        bad = [c for c in chans if c not in SURV.CHANNELS and c != "alle"]
        if bad:
            raise PhoneError(f"Unbekannter Kanal {bad[0]!r}")
        return "Im Forum schreiben", [_step(s, "post_social", {"nachricht": _message(params, text, chans)})], True
    if key == "social.reply":
        sid = params.get("sid") or params.get("thread")
        rid = params.get("request_id")
        if not sid and rid:
            q = next((q for q in SURV.requests_known(s.sim) if q["id"] == rid), None)
            if q is None:
                raise PhoneError("Diese Bitte kennst du nicht.")
            sid = q["sid"]
        if not sid:
            raise PhoneError("Empfänger fehlt (request_id oder thread).")
        answer = params.get("answer") or "nachricht"
        if answer not in SURV.ANSWERS:
            raise PhoneError(f"Unbekannte Antwortart {answer!r}")
        if answer == "nachricht" and not rid and sid in CON.known_ids(s.sim):
            # Antwort auf den Beitrag eines bekannten Kontakts = dessen Gespraech (#110): gleicher
            # Sim-Kern-Pfad wie contacts.talk (Kanal Messenger); keine zweite, getrennte Welt.
            args = {"kanal": "messenger", "ziel": sid, "angebot": "none", "richtung": "open"}
            if str(params.get("text") or "").strip():
                args["nachricht"] = _message(params, _text(params), ["regional"])
            return "Kontakt aufnehmen", [_step(s, "contact_talk", args)], False
        args = {"ziel": sid, "antwort": answer}
        if str(params.get("text") or "").strip() or answer == "nachricht":
            args["nachricht"] = _message(params, _text(params), ["regional"])
        return "Antworten", [_step(s, "reply_social", args)], True
    if key in ("contacts.talk", "contacts.scan", "contacts.accept_counter", "contacts.cancel"):
        mode = key.split(".")[1]
        channel = params.get("channel") or "messenger"
        if channel not in CON.CHANNELS:
            raise PhoneError(f"Unbekannter Kanal {channel!r}")
        args = {"kanal": channel}
        if mode != "scan":
            sid = params.get("sid")
            if not sid:
                raise PhoneError("Kontakt fehlt (sid).")
            args["ziel"] = sid
        if mode != "talk":
            label = {"scan": "Funk abhören", "cancel": "Verabredung absagen"}.get(mode, "Zusagen")
            return label, [_step(s, "contact_manage", dict(args, modus=mode))], False
        offer = params.get("offer") or "none"
        direction = params.get("direction") or "open"
        if offer not in CON.OFFERS or direction not in CON.DIRECTIONS:
            raise PhoneError("Ungültiges Angebot oder ungültige Richtung.")
        args.update(angebot=offer, richtung=direction)
        if str(params.get("text") or "").strip():
            args["nachricht"] = _message(params, _text(params), ["regional"])
        return "Kontakt aufnehmen", [_step(s, "contact_talk", args)], False
    if key == "settings.charge":
        try:
            minutes = int(params.get("minutes", 60))
        except (TypeError, ValueError):
            raise PhoneError("minutes muss eine Zahl sein")
        return "Handy laden", [_step(s, "phone_charge", {"minuten": minutes})], False
    raise PhoneError(f"unbekannte Handy-Aktion {key!r}")


def _key(app, action):
    action = str(action or "")
    if "." in action:
        return action
    if action == "charge":
        return "settings.charge"
    if app == "flashlight":
        return "settings.flashlight"
    return f"{app}.{action}"


def _snapshot(sim):
    return (sim.t, sim.devices["phone"]["battery"], len(sim.calls))


def act(s, app, action, params):
    """Handy-Handlung als Sim-Kern-Aktion. Rueckgabe: ok, reason, minutes, battery_delta_pct,
    narration, events, phone, state, content (+ ``new`` bei Anruf-Ergebnis)."""
    params = params or {}
    key = _key(app, action)
    sim = s.sim
    if key == "settings.flashlight":
        code, why = _reason(sim)
        if code:
            return _result(s, False, why, 0.0, 0.0, "", [], key)
        s.phone_flashlight = bool(params.get("on"))
        txt = "Du schaltest die Taschenlampe des Handys " + ("an." if s.phone_flashlight else "aus.")
        return _result(s, True, None, 0.0, 0.0, txt, [], key)
    label, steps, needs_net = _plan(s, key, params)
    t0, b0, _n = _snapshot(sim)
    # Fail-fast mit lesbarem Grund (nichts gebucht); der Sim-Kern prueft dieselben Bedingungen
    # bei der Ausfuehrung noch einmal selbst.
    code, why = _reason(sim)
    if key.startswith("contacts."):              # Funk braucht kein Handy; Kanalpruefung im Sim-Kern
        code, why = (None, None) if (params.get("channel") in ("cb", "ham") or key.endswith("cancel"))             else (code, why)
        CON.set_proposer(CON.llm_proposer(getattr(s.game, "planner", None)))
    if key == "settings.charge":                 # Laden geht auch mit leerem Akku
        code, why = (code, why) if code in ("dead", "no_phone") else (None, None)
        if code is None:
            ok_c, why_c = can_charge(sim)
            code, why = (None, None) if ok_c else ("no_outlet", why_c)
    elif needs_net and code is None and not SRC.network(sim)["online"]:
        code, why = "offline", "Keine Internetverbindung."
    if code:
        return _result(s, False, why, 0.0, 0.0, why, [], key)
    res = s.game.interact(label, steps, llm=False)
    out = s.game._out
    why = None
    if res.rejected and out is not None:
        why = (out.rejections[0].get("reason") if out.rejections else None) or "Das geht nicht."
    t1, b1, _n1 = _snapshot(sim)
    return _result(s, not res.rejected, why, t1 - t0, (b1 - b0) * 100.0, res.narration,
                   res.events, key)


def _result(s, ok, why, minutes, dbat, narration, events, key):
    app = key.split(".")[0]
    app = app if app in dict(APPS) else "settings"
    return {"ok": bool(ok), "reason": why, "minutes": round(minutes, 1),
            "battery_delta_pct": round(dbat, 1), "narration": narration, "events": events,
            "phone": view(s), "state": s.state(), "content": content(s, app)}
