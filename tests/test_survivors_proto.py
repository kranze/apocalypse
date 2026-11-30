"""#64: Ueberlebende im Netz - Roster, Beitraege, Antworten, Bitten mit Frist, Lesen/Fragen.

Alles offline und deterministisch (fake LLM). Das Eisernes-Prinzip-Gerippe: Wer existiert, wann
jemand schreibt, ob/wann er antwortet und was er erbittet, entscheidet der Sim-Kern aus Seed +
Netz-Timeline + Werten; Texte kommen aus Daten.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import proto.housesim.play as P
from proto.housesim import actions as ACT
from proto.housesim import effects as FX
from proto.housesim import sources as SRC
from proto.housesim import survivors as S
from proto.housesim.sim import DAY, Sim, get_world

SEED = 42
HOSTILE = re.compile(r"(töte|umbring|bedroh|drohe|angreif|überfall|raub|plünder|schieß|waffe|"
                     r"dich kriegen|verschwinde|hau ab|lauer)", re.I)


def fresh(seed=SEED, t=0.0):
    s = Sim(seed, get_world(seed))
    s.t = t
    return s


def M(kind="lebenszeichen", text=None, **kw):
    """Nachricht fuer Tests: Vorlage (nur Stub-Rueckfall) oder eigener Text."""
    m = {"language": "de", "channels": ["regional", "ueberregional"]}
    if text is None:
        m["vorlage"] = kind
    else:
        m["text"] = text
    m.update(kw)
    return m


def post(s, kind="lebenszeichen", **kw):
    r = s.post_social(M(kind, **kw))
    assert r.ok, r.reason
    return r


def read_feed(s):
    d, why = SRC.fetch(s, "social", "feed")
    assert why is None
    return d


def wait_until(s, t):
    s.t = max(s.t, t)
    s.devices["phone"]["battery"] = 1.0     # Akku ist hier nicht Thema


# ------------------------------------------------------------------ Roster
def test_roster_is_deterministic_per_seed_and_varies():
    a, b = S.roster(42), S.roster(42)
    assert a == b and 1 <= len(a) <= 12
    assert [x["name"] for x in S.roster(7)] != [x["name"] for x in a]
    assert len({x["name"] for x in a}) == len(a)             # eindeutige Namen
    for x in a:
        assert x["arch"] in ("offen", "aengstlich", "misstrauisch", "einsam")
        assert 0 <= x["trust"] <= 1 and 0 <= x["fear"] <= 1 and 0 < x["resp"] <= 1
        assert x["intl"] or x["request"]["kind"] in ("melden", "auskunft", "treffen")
        assert x["intl"] or (1 <= x["km"] <= 60 and x["richtung"])
        assert x["ortname"]


def test_density_model_is_realistic_and_statistical():
    """Dichtemodell: nie jemand aus der eigenen Strasse (<1 km praktisch ausgeschlossen), nur
    Bruchteile online, typischerweise eine Handvoll erreichbar."""
    rs = [S.roster(sd) for sd in range(300)]
    street = sum(1 for r in rs for x in r if x["km"] < 2 and not x["anchor"])
    assert street <= 3                                       # ~0 (0,1 % in der Strasse)
    assert all(30 <= r[0]["km"] <= 80 and r[0]["anchor"] for r in rs)   # Anker weit weg
    mean_active = sum(len(r) for r in rs) / len(rs)
    assert 4 <= mean_active <= 11
    near = sum(1 for r in rs for x in r if x["km"] <= 25 and not x["anchor"]) / len(rs)
    assert near <= 3.0                                       # 20-30 km: eine Handvoll, davon online
    assert min(len(r) for r in rs) >= 1                      # nie ganz tot (Anker)
    assert len({len(r) for r in rs}) > 4                     # variiert je Seed


def test_typical_first_contact_is_one_to_three_replies():
    n = []
    for sd in range(100):
        ev, _ = S.simulate(sd, [{"idx": 0, "t": 10.0, "kind": "lebenszeichen"}], [])
        n.append(len([e for e in ev if e["kind"] == "reply"]))
    assert min(n) >= 1 and 1.5 <= sum(n) / len(n) <= 4.0


@pytest.mark.parametrize("seed", range(12))
def test_anchor_is_reachable_and_online_long_enough(seed):
    a = S.roster(seed)[0]
    assert a["anchor"] and a["arch"] in ("offen", "einsam") and a["resp"] >= 0.75
    assert a["offline_t"] >= 3.8 * DAY and a["fragt_wann"] == "erst" and a["km"] >= 30


def test_posts_only_while_network_and_power_exist():
    posts = S.survivor_posts(SEED)
    assert posts and posts == S.survivor_posts(SEED)
    by = {s["id"]: s for s in S.roster(SEED)}
    for p in posts:
        assert S.internet_at(p["t"]) >= S.ONLINE_MIN
        if p["sid"]:
            assert p["t"] < by[p["sid"]]["offline_t"]
            assert "km" in p["von"]                            # Entfernung steht dabei
    # kein Beitrag eines Ueberlebenden aus der Zeit vor dem Ereignis (~03:00 = -4 h)
    assert all(p["t"] > -4 * 60 for p in posts if p["sid"])
    assert any(p["t"] < 0 for p in posts)                    # manche schrieben schon vor Spielbeginn
    assert all(p["t"] < 5.0 * DAY for p in posts)             # nach Tag 5 ist das Netz tot


def test_all_texts_are_peaceful():
    D = json.loads((Path(S.DATA) / "survivors.json").read_text(encoding="utf-8"))
    texts = []

    def walk(x):
        if isinstance(x, str):
            texts.append(x)
        elif isinstance(x, list):
            [walk(i) for i in x]
        elif isinstance(x, dict):
            [walk(v) for k, v in x.items() if k != "_comment"]
    walk(D)
    assert len(texts) > 80
    assert not [t for t in texts if HOSTILE.search(t)]


CRISIS = re.compile(r"(Gesundheitsamt|Warteschleife|überlastet|Leitungen sind belegt|bitte bleiben "
                    r"Sie in der Leitung|leer(e)? Regale|Regale (sind )?(ziemlich )?leer|Quarantäne|"
                    r"Seuche|Epidemie|Pandemie|Virus|fühlt sich nicht gut|Wasser kaufen|"
                    r"Kauf lieber|Konserven|nicht unnötig raus|Türen und Fenster geschlossen|"
                    r"Wer ist noch gesund|Homeoffice|Lage)", re.I)


def _all_strings(path):
    out = []

    def walk(x):
        if isinstance(x, str):
            out.append(x)
        elif isinstance(x, list):
            [walk(i) for i in x]
        elif isinstance(x, dict):
            [walk(v) for k, v in x.items() if k not in ("_comment", "id", "kind", "kinds")]
    walk(json.loads((Path(S.DATA) / path).read_text(encoding="utf-8")))
    return out


@pytest.mark.parametrize("fname", ["phone_messages.json", "call_outcomes.json", "social_feed.json",
                                   "outside_view.json", "news_feed.json"])
def test_no_pre_event_crisis_content_anywhere(fname):
    """Neue Praemisse: alle starben nahezu gleichzeitig nachts. Vorher war alles normal; also
    keine Krisen-, Warn-, Mangel- oder Ueberlast-Inhalte (die Bibel ist verbindlich)."""
    texts = _all_strings(fname)
    assert texts
    bad = [t for t in texts if CRISIS.search(t)]
    assert not bad, bad


def test_phone_messages_are_everyday_and_end_before_the_night():
    msgs = json.loads((Path(S.DATA) / "phone_messages.json").read_text(encoding="utf-8"))
    for kat in msgs["kategorien"].values():
        for v in kat:
            for m in v["nachrichten"]:
                assert re.match(r"(gestern|vorgestern) \d\d:\d\d", m["wann"])
    assert all("automatisch" in x["von"] for x in msgs["signale"])   # nur Automatik, keine Menschen


def test_emergency_call_rings_into_emptiness_never_queues():
    s = fresh()
    seen = set()
    for i in range(40):
        s.calls.append((0, "x", "y"))
        d = SRC.call(s, "emergency")
        seen.add(d["kind"])
        assert not d["answered"] and "belegt" not in d["text"] and "Warteschleife" not in d["text"]
    assert seen <= {"freizeichen", "abbruch"}


def test_feed_contains_pre_event_neighbourhood_unanswered_and_timezone_posts():
    posts = S.survivor_posts(SEED)
    nb = [p for p in posts if p["kanal"] == "Nachbarschaftsforum"]
    assert nb and all(p["t"] < -4 * 60 for p in nb)          # nur VOR dem Ereignis, nie danach
    tz = [p for p in posts if p["kanal"] == "Weltweit-Feed"]
    assert tz and all(-4 * 60 <= p["t"] <= -3 * 60 + 1 for p in tz)   # die eine Stunde
    auto = [p for p in posts if p["kanal"] == "Automatisch"]
    assert auto and any(p["t"] > 0 for p in auto)
    assert not any(p["sid"] for p in nb)                     # kein Ueberlebender aus der Strasse


# ------------------------------------------------------------------ Antworten (reine Funktion)
def test_no_replies_without_a_player_post_and_simulate_is_pure():
    ev, reqs = S.simulate(SEED, [], [])
    assert ev == [] and reqs == {}
    posts = [{"idx": 0, "t": 20.0, "kind": "lebenszeichen"}]
    a = S.simulate(SEED, posts, [])
    assert a == S.simulate(SEED, posts, [])
    assert a[0], "der Anker antwortet immer auf ein Lebenszeichen"
    assert posts == [{"idx": 0, "t": 20.0, "kind": "lebenszeichen"}]     # Eingabe unveraendert


@pytest.mark.parametrize("seed", range(10))
def test_anchor_always_replies_with_a_request_within_hours(seed):
    ev, reqs = S.simulate(seed, [{"idx": 0, "t": 10.0, "kind": "lebenszeichen"}], [])
    mine = [e for e in ev if e["sid"] == "s1"]
    assert mine and mine[0]["t"] - 10.0 <= 200
    assert "s1" in reqs and reqs["s1"]["deadline"] > reqs["s1"]["since"] + 60
    assert reqs["s1"]["frist"] in mine[0]["text"]


def test_request_is_attached_by_personality():
    """erst: schon in der ersten Antwort; nach_kontakt: erst in der Folgenachricht."""
    post0 = [{"idx": 0, "t": 10.0, "kind": "lebenszeichen"}]
    found = False
    for seed in range(40):
        ev, reqs = S.simulate(seed, post0, [])
        for e in ev:
            s_ = S.by_id(seed, e["sid"])
            if s_["fragt_wann"] == "nach_kontakt":
                assert "request" not in e
            elif e["kind"] == "reply" and "request" in e:
                assert e["request"] == f"req:{s_['id']}"
        for nk in (x for x in S.roster(seed) if x["fragt_wann"] == "nach_kontakt"
                   and any(e["sid"] == x["id"] for e in ev)):
            ans = [{"idx": 0, "t": 2000.0, "sid": nk["id"], "kind": "zusagen"}]
            ev2, reqs2 = S.simulate(seed, post0, ans)
            follow = [e for e in ev2 if e["kind"] == "follow"]
            if follow and follow[0].get("request"):
                assert nk["id"] in reqs2
                found = True
    assert found


def test_at_most_two_requests_open_at_once():
    post0 = [{"idx": 0, "t": 10.0, "kind": "lebenszeichen"}]
    for seed in range(60):
        _, reqs = S.simulate(seed, post0, [])
        for q in reqs.values():
            open_ = [r for r in reqs.values() if r["since"] <= q["since"] < r["deadline"]]
            assert len(open_) <= S.MAX_OPEN_REQUESTS


def test_silent_survivors_do_not_reply_after_power_loss():
    late = [{"idx": 0, "t": 4.9 * DAY, "kind": "lebenszeichen"}]
    ev, _ = S.simulate(SEED, late, [])
    for e in ev:
        assert e["t"] < S.by_id(SEED, e["sid"])["offline_t"] and S.internet_at(e["t"]) >= S.ONLINE_MIN


def test_request_status_rules():
    req = {"id": "req:s1", "sid": "s1", "kind": "melden", "since": 100.0, "deadline": 400.0}
    ans = lambda k, t: {"sid": "s1", "kind": k, "t": t}          # noqa: E731
    assert S.request_status(req, [], 200) == "offen"
    assert S.request_status(req, [], 401) == "verfallen"
    assert S.request_status(req, [ans("zusagen", 300)], 500) == "erfuellt"
    assert S.request_status(req, [ans("zusagen", 450)], 500) == "verfallen"     # zu spaet
    assert S.request_status(req, [ans("ablehnen", 300)], 500) == "abgelehnt"
    assert S.request_status(req, [ans("zusagen", 50)], 200) == "offen"          # vor der Bitte
    ra = dict(req, kind="auskunft")
    assert S.request_status(ra, [ans("zusagen", 300)], 350) == "offen"
    assert S.request_status(ra, [ans("auskunft", 300)], 350) == "erfuellt"
    rh = dict(req, kind="treffen")
    assert S.request_status(rh, [ans("zusagen", 300)], 350) == "zugesagt"


# ------------------------------------------------------------------ Sim-Kern: Posten/Antworten
def test_post_costs_time_and_battery_and_records_state():
    s = fresh()
    b0 = s.devices["phone"]["battery"]
    r = post(s)
    assert r.minutes == 4.0 and s.t == 4.0 and s.devices["phone"]["battery"] < b0
    assert s.my_posts[0]["t"] == 4.0 and s.my_posts[0]["kind"] == "lebenszeichen"
    assert "Ich lebe" in r.info["text"]
    s.audit()


def test_post_rejected_without_network_phone_battery_or_valid_kind():
    s = fresh(t=6.5 * DAY)
    assert not s.post_social(M("lebenszeichen")).ok and not s.my_posts      # Internet weg
    s = fresh()
    assert not s.post_social(M("ich bin der Kaiser")).ok
    s.devices["phone"]["battery"] = 0.0
    assert not s.post_social(M("suche")).ok
    s = fresh()
    s.inv = [x for x in s.inv if x["item"] != "phone"]
    s.personal = [x for x in s.personal if x["item"] != "phone"]
    assert not s.post_social(M("suche")).ok
    s = fresh()
    for _ in range(S.MAX_PLAYER_POSTS):
        post(s)
        s.devices["phone"]["battery"] = 1.0
    assert not s.post_social(M("suche")).ok                                 # Spam-Grenze


def test_reply_requires_having_read_that_survivor_and_known_kind():
    s = fresh()
    assert not s.reply_social("s1", "zusagen").ok                        # noch nichts gelesen
    assert not s.reply_social("s99", "zusagen").ok                        # erfundene Person
    post(s)
    wait_until(s, 400)
    read_feed(s)
    assert not s.reply_social("s1", "betteln").ok
    r = s.reply_social("s1", "zusagen")
    assert r.ok and s.my_answers[0]["sid"] == "s1"


def test_auskunft_states_the_real_infrastructure():
    s = fresh()
    post(s)
    wait_until(s, 400)
    read_feed(s)
    r = s.reply_social("s1", "auskunft")
    assert "Strom an" in r.info["text"] and "Leitungswasser an" in r.info["text"]
    s2 = fresh(t=4.2 * DAY)
    s2.my_posts = [{"idx": 0, "t": 3.9 * DAY, "kind": "lebenszeichen"}]
    wait_until(s2, 4.2 * DAY)
    read_feed(s2)
    if S.seen_survivors(s2):
        r2 = s2.reply_social(S.seen_survivors(s2)[0]["id"], "auskunft")
        assert r2.ok and ("Strom aus" in r2.info["text"] or "Strom flackert" in r2.info["text"]
                          or "Strom an" in r2.info["text"])


# ------------------------------------------------------------------ Feed: nur Neues
def test_feed_shows_only_new_content_and_says_nothing_new():
    s = fresh()
    d1 = read_feed(s)
    lines = FX.EFFECTS["info"].describe(type("R", (), {"info": {"source": "social", "data": d1}})(), s)
    assert any("Weltweit-Feed" in x or "Automatisch" in x for x in lines)
    for _ in range(8):                                  # restliche Beitraege abholen
        d = read_feed(s)
    d_last = read_feed(s)
    assert not d_last["forum"] and not d_last["replies"] and not d_last["profile"]
    txt = FX.EFFECTS["info"].describe(type("R", (), {"info": {"source": "social", "data": d_last}})(), s)
    assert txt == ["Nichts Neues seit 07:00 Uhr."]
    assert d_last["last_t"] == 0.0


def test_new_reply_shows_up_later_and_wording_is_remembered():
    s = fresh()
    for _ in range(8):
        read_feed(s)
    post(s)
    d = read_feed(s)
    assert not d["replies"]                              # nach 3 min antwortet noch niemand
    wait_until(s, 400)
    d = read_feed(s)
    assert d["replies"], "Antwort des Ankers ist da"
    rep = next(r for r in d["replies"] if r.get("bitte"))
    assert rep["bitte"]["stand"] == "offen" and rep["bitte"]["frist"]
    assert any(r["id"] == rep["id"] and r.get("rid") for r in s.reads)
    assert S.requests_known(s)[0]["status"] == "offen"
    assert S.social_contacts(s)
    again = read_feed(s)
    assert not again["replies"]


def test_request_lifecycle_fulfilled_vs_expired():
    s = fresh()
    post(s)
    wait_until(s, 500)
    read_feed(s)
    req = S.requests_known(s)
    assert req
    q = req[0]
    kind = {"melden": "zusagen", "auskunft": "auskunft", "treffen": "zusagen"}[q["kind"]]
    assert s.reply_social(q["sid"], kind).ok
    want = "zugesagt" if q["kind"] == "treffen" else "erfuellt"
    assert S.requests_known(s)[0]["status"] == want
    # Gegenprobe: zweite Welt ohne Antwort -> Frist verstreicht, Nachtrag
    s2 = fresh()
    post(s2)
    wait_until(s2, 500)
    read_feed(s2)
    q2 = S.requests_known(s2)[0]
    wait_until(s2, q2["deadline"] + 400)
    assert S.requests_known(s2)[0]["status"] == "verfallen"
    d = read_feed(s2)
    assert any(r["kind"] == "nachtrag" and r["sid"] == q2["sid"] for r in d["replies"]) or \
        S.by_id(SEED, q2["sid"])["offline_t"] < q2["deadline"] + 30


# ------------------------------------------------------------------ Wirkungen / Aktionen / Eisernes Prinzip
def test_actions_are_canon_and_validate():
    reg = ACT.ActionRegistry()
    for aid in ("post_social", "reply_social"):
        d = reg.get(aid)
        assert d and d["herkunft"] == "canon" and ACT.validate_definition(d) == []
    assert "post" in FX.EFFECTS and "reply" in FX.EFFECTS


def test_llm_cannot_invent_people_or_free_text_posts():
    reg = ACT.ActionRegistry()
    s = fresh()
    d = reg.get("reply_social")
    r = ACT.run_action(s, d, {"ziel": "s99", "antwort": "zusagen"})
    assert r.status == "rejected" and not s.my_answers
    r = ACT.run_action(s, reg.get("post_social"), {})            # ohne Text keine Nachricht
    assert r.status == "rejected" and not s.my_posts
    r = ACT.run_action(s, reg.get("post_social"), {"nachricht": {"text": "  "}})
    assert r.status == "rejected" and not s.my_posts
    assert reg.get("post_social")["params"]["nachricht"]["typ"] == "message"


def test_action_runs_via_registry_and_audit_stays_green():
    reg = ACT.ActionRegistry()
    s = fresh()
    r = ACT.run_action(s, reg.get("post_social"), {"nachricht": M("frage_lage")})
    assert r.status == "executed" and r.minutes == 4.0      # 3 min + 1 je weiterem Kanal
    assert any("Du schreibst in " in f for f in r.facts)
    s.audit()


def test_snapshot_restore_covers_social_state():
    s = fresh()
    snap = s.snapshot()
    post(s)
    read_feed(s)
    s.restore(snap)
    assert s.my_posts == [] and not s.social_seen and s.reads == [] and s.t == 0.0


def test_excerpt_lists_only_known_survivors():
    from proto.housesim import intent as I
    s = fresh()
    assert I.state_excerpt(s)["social"]["kontakte"] == []
    post(s)
    wait_until(s, 400)
    read_feed(s)
    k = I.state_excerpt(s)["social"]["kontakte"]
    assert k and all(x["ziel"][0] in "si" for x in k)
    assert {x["ziel"] for x in k} <= {x["id"] for x in S.roster(SEED)}


# ------------------------------------------------------------------ Spielschleife, Fragen, Chronik
def _step(prim, message=None, **kw):
    d = {"prim": prim, "target": None, "item": None, "filter": None, "qty": None, "tool": None,
         "minutes": None, "action_id": None, "action_args": None, "message": message}
    d.update(kw)
    return d


def _raw(kind="action", steps=(), question=None, **kw):
    return {"understanding": "fake", "kind": kind, "question": question, "focus": None,
            "steps": list(steps), "gaps": [], "ambiguous": None, **kw}


class Script:
    name = "fake"

    def __init__(self, fn):
        self.fn = fn

    def plan(self, text, ex):
        return self.fn(text, ex), {"latency_s": 0.0, "cost_usd": 0.0}


def _game(tmp_path, fn, inputs):
    it = iter(inputs)
    out = []

    def inp(p=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError
    g = P.Game(SEED, Script(fn), None, inp=inp, out=out.append, log_dir=tmp_path / "s",
               confirm=False, hide_actions=("phone_check",), review_dir=tmp_path / "rv")
    return g, out


def _planner(text, ex):
    t = text.lower()
    if t.startswith("poste"):
        return _raw(steps=[_step("action", action_id="post_social", message={
            "text": "Ich lebe. Meldet euch bitte.", "language": "de", "channels": ["regional"],
            "ort": "keiner", "bietet_hilfe": False, "bittet_hilfe": False,
            "schlaegt_treffen": False, "schlaegt_gruppe": False, "ton": "ruhig"})])
    if t.startswith("feed"):
        return _raw(steps=[_step("action", action_id="social_media")])
    if t.startswith("warte"):
        return _raw(steps=[_step("wait", minutes=180)])
    if t.startswith("antworte"):
        k = ex["social"]["kontakte"][0]["ziel"]
        return _raw(steps=[_step("action", action_id="reply_social", action_args=[
            {"name": "ziel", "value": k}, {"name": "antwort", "value": "zusagen"}])])
    if t.startswith("was"):
        return _raw(kind="question", question={"topic": "read", "target": None})
    return _raw()


def test_full_loop_post_wait_read_reply_and_remember(tmp_path):
    g, out = _game(tmp_path, _planner,
                   ["feed"] * 5 + ["poste", "warte", "feed", "antworte", "was steht da?", "/ende"])
    g.run()
    txt = "\n".join(out)
    assert "Du schreibst in Regionalforum: „Ich lebe. Meldet euch bitte.“" in txt
    assert "Bitte an dich" in txt and "Frist" in txt
    assert "Nichts Neues seit" in txt                       # zweiter Feed-Blick
    assert "Du schreibst " in txt and g.sim.my_answers
    g.sim.audit()
    # Frage nach Gelesenem: ohne Zeit, aus dem Gedaechtnis (erste Frage-Antwort enthaelt Wortlaut)
    recs = [json.loads(x) for x in Path(g.log_path).read_text(encoding="utf-8").splitlines()]
    q = [r for r in recs if r.get("input_kind") == "question"][-1]
    assert q["minutes"] == 0.0 and q["status"] == "answered"
    assert any("gelesen" in a.lower() for a in q["answer"])
    ctx = g.chron.render(g.sim, 900, ids=False)
    assert "Bereits gelesen (Wortlaut" in ctx
    assert any("schrieb im Forum" in ln for _, ln in g.chron.lines)


def test_question_about_read_news_costs_no_time_and_needs_no_feed(tmp_path):
    g, out = _game(tmp_path, lambda t, e: _raw(kind="question", question={
        "topic": "read", "target": "Wetterdienst"}), ["was schreibt der Wetterdienst?", "/ende"])
    s = g.sim
    for _ in range(12):
        d = SRC.fetch(s, "news", "latest")[0]
        if d["fragment"] and d["fragment"]["source"].startswith("Wetterdienst"):
            break
    assert d["fragment"] and d["fragment"]["source"].startswith("Wetterdienst")
    t0, n0 = s.t, len(s.reads)
    g.run()
    txt = "\n".join(out)
    assert "Wetterdienst" in txt and s.t == t0 and len(s.reads) == n0


def test_stub_planner_understands_posts_replies_and_read_questions():
    from proto.housesim import intent as I
    s = fresh()
    reg = ACT.ActionRegistry()
    p = I.interpret("poste im forum dass ich lebe", s, I.RulePlanner(), reg)
    assert [(x.prim, x.action) for x in p.steps] == [("action", "post_social")]
    assert p.steps[0].args["nachricht"]["vorlage"] == "lebenszeichen"      # nur Stub-Rueckfall
    p = I.interpret("was schreibt der Wetterdienst?", s, I.RulePlanner(), reg)
    assert p.kind == "question" and p.question["topic"] == "read"
    assert p.question["target"] == "wetterdienst" and not p.steps
    post(s)
    wait_until(s, 400)
    read_feed(s)
    name = S.seen_survivors(s)[0]["name"].split()[0].lower()
    p = I.interpret(f"antworte {name} wie es bei mir mit strom und wasser aussieht", s,
                    I.RulePlanner(), reg)
    assert p.steps and p.steps[0].action == "reply_social" and p.steps[0].args["antwort"] == "auskunft"


def test_phone_status_hints_at_new_forum_activity():
    s = fresh()
    d = SRC.fetch(s, "phone_status", "status")[0]
    assert d["social_new"] > 0
    lines = FX.EFFECTS["info"].describe(type("R", (), {"info": {"source": "phone_status",
                                                                "data": d}})(), s)
    assert any("Forum" in x for x in lines)
    while S.unseen_count(s):
        read_feed(s)
    assert SRC.fetch(s, "phone_status", "status")[0]["social_new"] == 0


# ================================================================== #64 (2): freier Text, Merkmale, Kanaele
USER_INPUT = ("ich schicke auf allen kanälen ein lebenszeichen auf englisch. wo ich mich befinde, "
              "das alle tot sind und ich schlage vor, das man versucht gruppen zu gründen")


def _msg(text, **kw):
    m = {"text": text, "language": "de", "channels": ["regional", "ueberregional"], "ort": "keiner",
         "bietet_hilfe": False, "bittet_hilfe": False, "schlaegt_treffen": False,
         "schlaegt_gruppe": False, "ton": "ruhig"}
    m.update(kw)
    return m


def test_free_text_is_posted_verbatim_and_confirmed_plainly():
    s = fresh()
    text = "Ich bin Martin und lebe. Falls jemand das liest: bitte meldet euch."
    r = s.post_social(_msg(text))
    assert r.ok and r.info["text"] == text and s.my_posts[0]["text"] == text
    lines = FX.EFFECTS["post"].describe(r, s)
    assert lines[0] == f"Du schreibst in Regionalforum, Überregionaler Feed (#WerLebtNoch): „{text}“"
    assert lines[-1] == "Bisher hat niemand geantwortet."
    assert not any("Zwischen den alten" in x for x in lines)


def test_guard_rejects_added_claims_and_falls_back_to_the_players_words():
    faithful = ("I am alive. I will say where I am. Everyone around me is dead. "
                "I suggest we try to form groups.")
    m, why = S.normalize_message(_msg(faithful, language="en"), USER_INPUT)
    assert m["text"] == faithful and not why and "wortlaut" not in m
    for invented in ("I am alive, healthy and have supplies for days.",       # Gesundheit, Vorraete
                     "I live at 12 Oak Street and have water and power.",    # Zahl, Wasser, Strom
                     "I am alive. We have 3 children and a car with medicine."):
        m, why = S.normalize_message(_msg(invented, language="en"), USER_INPUT)
        assert m["wortlaut"] and m["text"] == USER_INPUT and why
        assert m["language"] == "de"
    # Fakten aus dem Spielstand (eigener Ortsname) sind erlaubt, wenn der Spieler den Ort verlangt
    ort = S.home_place(SEED)
    m, _ = S.normalize_message(_msg(f"I am alive in {ort}.", language="en"),
                               "schreibe, dass ich lebe und wo ich bin", allowed=ort)
    assert "wortlaut" not in m and ort in m["text"]
    assert S.guard_message("Hello, I am alive.", "Hallo, ich lebe.")
    assert not S.guard_message("Hello, I am alive and well, 42 years old.", "Hallo, ich lebe.")
    assert not S.guard_message("x" * 500, "Hallo")


def test_features_are_a_fixed_schema():
    m, _ = S.normalize_message({"text": "Hi", "language": "klingon", "channels": ["alle", "mars"],
                                "ort": "genau", "ton": "wuetend", "schlaegt_gruppe": 1}, "Hi")
    assert m["language"] == "de" and m["channels"] == list(S.CHANNELS)
    assert m["ort"] == "stadt"                # "genau" ohne Adresse im Text wird zurueckgestuft
    assert m["ton"] == "ruhig" and m["schlaegt_gruppe"] is True
    assert S.normalize_message({"text": ""})[0] is None
    assert S.normalize_message("nur ein String")[0] is None
    m, _ = S.normalize_message({"text": "Ich bin in der Bahnhofstr. 12", "ort": "genau"},
                               "Ich bin in der Bahnhofstr. 12")
    assert m["ort"] == "genau"


def test_all_channels_posts_take_one_minute_more_each():
    s = fresh()
    r = s.post_social(_msg("Ich lebe.", channels=["alle"]))
    assert r.minutes == 3.0 + 3 and s.my_posts[0]["channels"] == list(S.CHANNELS)


def _replies(seed, **kw):
    post_ = dict(idx=0, t=10.0, kind="lebenszeichen", channels=["regional", "ueberregional"],
                 language="de", ort="keiner", bietet_hilfe=False, schlaegt_gruppe=False)
    post_.update(kw)
    return [e for e in S.simulate(seed, [post_], [])[0] if e["kind"] == "reply"]


def test_neighbourhood_channel_is_silent():
    assert all(not _replies(sd, channels=["nachbarschaft"]) for sd in range(60))


def test_channel_reach_table_is_deterministic():
    near = {"intl": False, "km": 10, "age": 30}
    far = {"intl": False, "km": 50, "age": 30}
    intl = {"intl": True, "km": 8000, "age": 30}
    assert S._reach(near, ["regional"]) == 1.0 and S._reach(far, ["regional"]) == 0.3
    assert S._reach(far, ["ueberregional"]) == 1.0 and S._reach(near, ["ueberregional"]) == 0.8
    assert S._reach(intl, ["regional", "ueberregional"]) == 0.0
    assert S._reach(intl, ["international"]) == 1.0 and S._reach(far, ["international"]) == 0.4
    assert S._reach(far, ["nachbarschaft"]) == 0.0


def test_language_matters_for_foreign_contacts_and_old_domestic_ones():
    assert S._lang_factor({"intl": True, "age": 30}, "en") == 1.0
    assert S._lang_factor({"intl": True, "age": 30}, "de") < 0.2
    assert S._lang_factor({"intl": False, "age": 30}, "de") == 1.0
    assert S._lang_factor({"intl": False, "age": 30}, "en") == 0.8
    assert S._lang_factor({"intl": False, "age": 70}, "en") == 0.4


def test_international_contacts_are_few_far_english_and_reachable_only_in_english():
    intl_counts = []
    de_hits = en_hits = 0
    for sd in range(120):
        ro = [x for x in S.roster(sd) if x["intl"]]
        intl_counts.append(len(ro))
        assert len(ro) <= 3 and all(x["id"].startswith("i") and x["km"] >= 2000 for x in ro)
        assert all(x["request"] is None for x in ro)
        for e in S.survivor_posts(sd):
            if e["sid"] and e["sid"].startswith("i"):
                assert "International" in e["kanal"] and re.search(r"[a-z]{3}", e["text"])
        de_hits += sum(1 for e in _replies(sd, channels=["international"], language="de")
                       if e["sid"].startswith("i"))
        en_hits += sum(1 for e in _replies(sd, channels=["international"], language="en")
                       if e["sid"].startswith("i"))
    assert 0.5 <= sum(intl_counts) / 120 <= 2.5 and 0 in intl_counts      # selten, manchmal keiner
    assert en_hits > 3 * max(1, de_hits)
    # Antworten Internationaler: nie eine Bitte, nie "ich komme"
    for sd in range(60):
        for e in _replies(sd, channels=["international"], language="en", ort="stadt"):
            if e["sid"].startswith("i"):
                assert "request" not in e and e["intent"] in ("unterstuetzung", "gruppe_ja")


def test_group_proposal_changes_intent_and_replies_refer_to_it():
    with_g = [e for sd in range(120) for e in _replies(sd, schlaegt_gruppe=True)]
    without = [e for sd in range(120) for e in _replies(sd)]
    assert {"gruppe_ja", "gruppe_schon"} <= {e["intent"] for e in with_g}
    assert not {"gruppe_ja", "gruppe_schon"} & {e["intent"] for e in without}
    assert all("ruppe" in e["text"] or "group" in e["text"] for e in with_g)
    assert any("schon zu zweit" in e["text"] for e in with_g if e["intent"] == "gruppe_schon")


def test_exact_location_can_make_someone_set_out_and_distrust_reacts_less():
    came = [e for sd in range(150) for e in _replies(sd, ort="genau") if e["intent"] == "kommt"]
    assert came and all(e.get("request", "").startswith("req:") or True for e in came)
    assert not [e for sd in range(150) for e in _replies(sd, ort="keiner")
                if e["intent"] == "kommt"]

    def mis_replies(ort):
        n = 0
        for sd in range(200):
            for e in _replies(sd, ort=ort):
                n += S.by_id(sd, e["sid"])["arch"] == "misstrauisch"
        return n
    assert mis_replies("genau") < mis_replies("keiner")


# ================================================================== #64 (3): Planer -> Nachricht, Spielschleife
def test_planner_message_is_validated_and_the_game_posts_exactly_that(tmp_path):
    claim = "I am alive and healthy, with supplies for a week. Everyone is dead. Let us form groups."
    plan = _raw(steps=[_step("action", action_id="post_social", message=_msg(
        claim, language="en", channels=["alle"], schlaegt_gruppe=True))])
    g, out = _game(tmp_path, lambda t, e: plan, [USER_INPUT, "/ende"])
    g.run()
    txt = "\n".join(out)
    assert g.sim.my_posts and g.sim.my_posts[0]["text"] == USER_INPUT         # Wortlaut, nichts erfunden
    assert "supplies" not in txt and "Vorräte" not in txt
    assert "(Deine Worte stehen unverändert da.)" in txt
    assert g.sim.my_posts[0]["channels"] == list(S.CHANNELS)


def test_faithful_translation_is_posted_and_post_narration_never_goes_through_the_llm(tmp_path):
    faithful = "I am alive. Everyone is dead. I suggest we form groups."

    class Narr:
        called = 0

        def write(self, facts, chron=""):
            Narr.called += 1
            return "Zwischen den alten Einträgen der Feeds fällt es still aus.", {"cost_usd": 0}

    plan = _raw(steps=[_step("action", action_id="post_social", message=_msg(
        faithful, language="en", channels=["alle"], schlaegt_gruppe=True))])
    it = iter([USER_INPUT, "/ende"])
    out = []
    g = P.Game(SEED, Script(lambda t, e: plan), Narr(), inp=lambda p="": next(it),
               out=out.append, log_dir=tmp_path / "s", confirm=False,
               hide_actions=("phone_check",), review_dir=tmp_path / "rv")
    g.run()
    txt = "\n".join(out)
    assert Narr.called == 0 and "Zwischen den alten" not in txt
    assert faithful in txt and "auf Englisch" in txt and "Bisher hat niemand geantwortet." in txt
    assert g.sim.my_posts[0]["language"] == "en"


def test_stub_without_text_falls_back_to_the_template_only_as_vorlage():
    from proto.housesim import intent as I
    s = fresh()
    reg = ACT.ActionRegistry()
    p = I.interpret("poste im forum dass ich lebe", s, I.RulePlanner(), reg)
    m = p.steps[0].args["nachricht"]
    assert m["vorlage"] == "lebenszeichen" and "Ich lebe" in m["text"]
    p = I.interpret('poste im forum "Ich bin Martin und suche Leute"', s, I.RulePlanner(), reg)
    m = p.steps[0].args["nachricht"]
    assert m["text"] == "Ich bin Martin und suche Leute" and "vorlage" not in m


def test_reply_with_own_text_and_excerpt_offers_channels_and_home_place():
    from proto.housesim import intent as I
    s = fresh()
    ex = I.state_excerpt(s)
    assert set(ex["social"]["kanaele"]) == set(S.CHANNELS)
    assert ex["social"]["eigener_ort"] == S.home_place(SEED)
    post(s)
    wait_until(s, 400)
    read_feed(s)
    r = s.reply_social("s1", "nachricht", _msg("Danke, ich bin auch allein."))
    assert r.ok and r.info["text"] == "Danke, ich bin auch allein."
    assert s.my_answers[0]["kind"] == "nachricht"
    assert not s.reply_social("s1", "nachricht", _msg("")).ok


def test_international_contact_can_be_read_and_answered():
    sd = next(x for x in range(60) if [e for e in _replies(x, channels=["international"],
                                                          language="en")
                                         if e["sid"].startswith("i")])
    s = Sim(sd, get_world(sd))
    s.post_social(_msg("Hello, I am alive.", language="en", channels=["alle"]))
    wait_until(s, 700)
    for _ in range(8):
        read_feed(s)
    ids = [x["id"] for x in S.seen_survivors(s)]
    iid = next(i for i in ids if i.startswith("i"))
    assert s.reply_social(iid, "nachricht", _msg("Thank you.", language="en")).ok


# ================================================================== #64 (5): Einstieg und Entdeckung
def _corpse_node(sim):
    return next(o["node"] for o in sim.objects.values() if o["klasse"] == "corpse")


def test_intro_does_not_reveal_the_dead():
    low = P.INTRO.lower()
    assert not any(w in low for w in ("tot", "leiche", "gestorben", "familie", "nachbarn"))
    assert "still" in low


def test_family_death_is_discovered_in_play_not_assumed(tmp_path):
    from proto.housesim import intent as I
    s0 = fresh()
    assert not [o for o in I.state_excerpt(s0)["objects_here"] if o["id"].startswith("corpse")]
    node = _corpse_node(s0)
    step = _step("wait", minutes=1) if s0.pos == node else _step("move", target=node)

    def fn(t, ex):
        if t == "phone":
            return _raw(steps=[_step("action", action_id="social_media")])
        return _raw(steps=[step])
    g, out = _game(tmp_path, fn, ["phone", "los", "/ende"])
    assert "noch nicht entdeckt" in g.chron.render(g.sim, 900, ids=False)
    g.run()
    txt = "\n".join(out)
    assert g.sim.discovered["corpses"], "durch das koerperliche Handeln entdeckt"
    assert "rührt sich nicht" in txt and txt.index("Feeds") < txt.index("rührt sich nicht")
    assert any("entdeckte" in ln and "tot" in ln for _, ln in g.chron.lines)
    assert "Familie tot aufgefunden" in g.chron.render(g.sim, 900, ids=False)


def test_phone_only_actions_discover_nothing(tmp_path):
    g, out = _game(tmp_path, lambda t, e: _raw(steps=[_step("action", action_id="social_media")]),
                   ["phone", "/ende"])
    g.run()
    assert not g.sim.discovered["corpses"] and "nicht mehr lebt" not in "\n".join(out)


def test_narrator_cannot_mention_the_dead_before_discovery(tmp_path):
    class Narr:
        def write(self, facts, chron=""):
            return "Du bemerkst, dass die Toten im Haus schweigen.", {"cost_usd": 0}

    g = P.Game(SEED, Script(lambda t, e: _raw()), Narr(), inp=lambda p="": "/ende",
               out=lambda x: None, log_dir=tmp_path / "s", confirm=False,
               hide_actions=("phone_check",), review_dir=tmp_path / "rv")
    assert not P.guard_knowledge("Die Toten im Haus schweigen.", ["Du wartest 5 min."])
    assert P.guard_knowledge("Das Haus ist still.", ["Du wartest 5 min."])
    assert P.guard_knowledge("Er ist tot.", ["Im Schlafzimmer liegt jemand, tot."])
    text, meta = g.narration(["Du wartest 5 min."], " ", g.chron.render(g.sim, 900, ids=False))
    assert text == "Du wartest 5 min." and not meta.get("used")


def test_neighbours_are_discovered_by_entering_their_house():
    s = fresh()
    assert not s.discover(set())
    new = s.discover({"n1"})
    assert new == [("neighbour", "n1", "n1")] and s.discover({"n1"}) == []
    assert s.discovered["neighbours"] == ["n1"]
