"""Tests fuer das Smartphone-Overlay (#75): /api/phone*, Stub-Backend, OHNE LLM/Netz.

Jede Handlung ist eine Sim-Kern-Aktion (Zeit + Akku gebucht, scheitert mit Grund); angezeigt wird nur,
was die Figur durch solche Aktionen gesehen hat.
"""
import pytest
from fastapi.testclient import TestClient

from proto.housesim import phone as PH
from proto.housesim import server as S
from proto.housesim import sources as SRC

SEED = 42
DAY = 1440.0


@pytest.fixture
def client(tmp_path):
    c = TestClient(S.create_app(SEED, "stub", "template", tmp_path))
    r = c.post("/api/new", json={"answers": None})
    assert r.status_code == 200, r.text
    return c


def sim(client):
    return client.app.state.holder["session"].sim


def act(client, app, action, params=None):
    r = client.post("/api/phone/action", json={"app": app, "action": action, "params": params or {}})
    assert r.status_code == 200, r.text
    return r.json()


def lose_phone(s):
    s.inv = [x for x in s.inv if x["item"] != "phone"]
    s.personal = [x for x in s.personal if x["item"] != "phone"]
    s.ledger["sink"][("verloren", "phone")] = 1           # Bilanz: das Handy ist fort (Senke)


def offline(monkeypatch):
    real = SRC.network

    def net(s):
        d = dict(real(s))
        d.update(online=False, cellular=0.0, wifi=False, quality=0.0)
        return d
    monkeypatch.setattr(SRC, "network", net)


# ------------------------------------------------------------------ Zustand (nur lesend)
def test_no_session_404(tmp_path):
    c = TestClient(S.create_app(SEED, "stub", "template", tmp_path))
    assert c.get("/api/phone").status_code == 404
    assert c.post("/api/phone/open", json={"app": "social"}).status_code == 404
    assert c.post("/api/phone/action", json={"app": "social", "action": "read"}).status_code == 404


def test_view_is_read_only_and_complete(client):
    s = sim(client)
    t0, b0 = s.t, s.devices["phone"]["battery"]
    d = client.get("/api/phone").json()
    assert d["available"] and d["reason"] is None and d["charging"] is False
    assert d["battery_pct"] == round(b0 * 100) and d["clock"] == "07:00"
    assert [a["id"] for a in d["apps"]] == ["messages", "calls", "social", "contacts", "news", "flashlight",
                                           "settings"]
    assert set(d["network"]) >= {"mobile", "internet", "wifi", "online", "bars", "label"}
    assert d["unread"]["messages"] > 0 and d["unread"]["social"] > 0
    assert d["can_charge"] is True                        # zu Hause, Strom da
    client.get("/api/phone")
    assert (s.t, s.devices["phone"]["battery"]) == (t0, b0)       # lesen kostet nichts


def test_open_shows_only_seen_content_and_books_nothing(client):
    s = sim(client)
    t0 = s.t
    for app in ("messages", "calls", "social", "news", "settings", "flashlight"):
        r = client.post("/api/phone/open", json={"app": app}).json()
        assert r["ok"] and r["minutes"] == 0.0
    assert client.post("/api/phone/open", json={"app": "messages"}).json()["content"]["threads"] == []
    assert client.post("/api/phone/open", json={"app": "social"}).json()["content"]["feed"] == []
    assert client.post("/api/phone/open", json={"app": "news"}).json()["content"]["items"] == []
    assert s.t == t0
    assert client.post("/api/phone/open", json={"app": "spiele"}).status_code == 400


# ------------------------------------------------------------------ Handeln = Sim-Aktion
def test_messages_read_books_time_and_battery(client):
    s = sim(client)
    t0, b0 = s.t, s.devices["phone"]["battery"]
    r = act(client, "messages", "read")
    assert r["ok"] and r["minutes"] == 1.5 and s.t == pytest.approx(t0 + 1.5)
    assert s.devices["phone"]["battery"] < b0 and r["battery_delta_pct"] < 0
    th = r["content"]["threads"]
    assert th and all(m["text"] for t in th for m in t["messages"])
    assert any(t["kategorie"] == "familie" for t in th)           # letzte Nachrichten vor der Nacht
    assert r["phone"]["unread"]["messages"] < 6                  # je Blick nur ein Teil (MAX_SHOWN)
    again = act(client, "messages", "read")                       # nichts Neues: kostet trotzdem Zeit
    assert again["ok"] and again["minutes"] == 1.5


def test_family_call_rings_out_and_costs_time_and_battery(client):
    s = sim(client)
    t0, b0 = s.t, s.devices["phone"]["battery"]
    r = act(client, "calls", "dial", {"contact": "family:Mama"})
    assert r["ok"] and r["minutes"] >= 1 and s.t > t0 and s.devices["phone"]["battery"] < b0
    call = r["content"]["last_call"]
    assert call["target"] == "family:Mama" and call["name"] == "Mama"
    assert call["kind"] != "antwort" and call["text"]             # nie eine lebende Antwort
    assert len(s.calls) == 1 and r["content"]["calls"][0]["idx"] == 0
    c = next(c for c in r["content"]["contacts"] if c["target"] == "family:Mama")
    assert "last_message" not in c                                # noch nichts gelesen -> nichts verraten


def test_dial_typed_number_maps_to_emergency_or_unknown(client):
    r = act(client, "calls", "dial", {"number": "112"})
    assert r["ok"] and r["content"]["last_call"]["target"] == "emergency"
    r = act(client, "calls", "dial", {"number": "0171 555 12"})
    assert r["ok"] and r["content"]["last_call"]["target"] == "unknown"
    for bad in ({}, {"contact": "ghost"}, {"number": "abc"}):
        assert client.post("/api/phone/action", json={"app": "calls", "action": "dial",
                                                      "params": bad}).status_code == 400


def test_social_read_books_time_and_shows_feed(client):
    s = sim(client)
    t0, b0 = s.t, s.devices["phone"]["battery"]
    r = act(client, "social", "read")
    assert r["ok"] and r["minutes"] == 3.0 and s.t == pytest.approx(t0 + 3.0)
    assert s.devices["phone"]["battery"] < b0
    c = r["content"]
    assert c["feed"] and {x["id"] for x in c["channels"]} == {"nachbarschaft", "regional",
                                                              "ueberregional", "international"}
    assert all(x["text"] and x["wann"] for x in c["feed"])
    assert r["phone"]["unread"]["social"] < 14


def test_news_read_shows_headline(client):
    r = act(client, "news", "read")
    assert r["ok"] and r["minutes"] == 3.0
    assert r["content"]["items"] and r["content"]["items"][0]["title"]


def test_post_is_verbatim_in_chosen_channels_and_costs_time(client):
    s = sim(client)
    t0, b0 = s.t, s.devices["phone"]["battery"]
    text = "Ist hier jemand?  Ich bin in Brunnental, 2. Stock."
    r = act(client, "social", "post", {"text": text, "channels": ["nachbarschaft", "regional"]})
    assert r["ok"] and r["minutes"] == 4.0 and s.t == pytest.approx(t0 + 4.0)
    assert s.devices["phone"]["battery"] < b0
    assert s.my_posts[-1]["text"] == "Ist hier jemand? Ich bin in Brunnental, 2. Stock."
    assert s.my_posts[-1]["channels"] == ["nachbarschaft", "regional"]
    mine = r["content"]["my_posts"][-1]
    assert mine["text"] == s.my_posts[-1]["text"] and len(mine["channels"]) == 2


def test_post_validation(client):
    s = sim(client)
    t0 = s.t
    for params in ({"text": "  ", "channels": ["regional"]}, {"text": "Hallo", "channels": []},
                   {"text": "Hallo", "channels": ["mond"]},
                   {"text": "x" * (PH.MAX_TEXT + 1), "channels": ["regional"]}):
        r = client.post("/api/phone/action", json={"app": "social", "action": "post",
                                                   "params": params})
        assert r.status_code == 400, params
    assert s.t == t0 and not s.my_posts


def test_reply_to_survivor_request_books_time_and_battery(client):
    s = sim(client)
    act(client, "social", "post", {"text": "Ich lebe. Wer noch?", "channels": ["alle"]})
    s.t = max(s.t, 500.0)                                          # Antworten treffen ein
    s.devices["phone"]["battery"] = 1.0
    r = act(client, "social", "read")
    reqs = [x for x in r["content"]["feed"] if x.get("bitte")]
    assert reqs, "ein Ueberlebender hat geantwortet und bittet um etwas"
    q = reqs[0]["bitte"]
    assert q["stand"] == "offen" and q["frist"]
    kind = "auskunft" if q["art"] == "auskunft" else "zusagen"
    t0, b0 = s.t, s.devices["phone"]["battery"]
    r = act(client, "social", "reply", {"request_id": q["id"], "answer": kind})
    assert r["ok"] and r["minutes"] == 3.0 and s.t == pytest.approx(t0 + 3.0)
    assert s.devices["phone"]["battery"] < b0
    assert s.my_answers[-1]["sid"] == q["sid"] and s.my_answers[-1]["kind"] == kind
    stand = next(x for x in r["content"]["feed"] if x.get("bitte") and x["bitte"]["id"] == q["id"])
    assert stand["bitte"]["stand"] in ("erfuellt", "zugesagt")
    # freier Wortlaut an einen gelesenen Ueberlebenden
    r = act(client, "social", "reply", {"thread": q["sid"], "text": "Danke, ich melde mich."})
    assert r["ok"]
    # Antwort auf den Beitrag eines bekannten Kontakts fuehrt in dessen Gespraech (#110)
    log = s.contacts["talks"][q["sid"]]["log"]
    assert any(m["text"] == "Danke, ich melde mich." and m["who"] == "me" for m in log)
    r = client.post("/api/phone/action", json={"app": "social", "action": "reply",
                                               "params": {"request_id": "req:zz"}})
    assert r.status_code == 400
    r = act(client, "social", "reply", {"thread": "s9", "text": "Hallo"})   # nie gelesen
    assert not r["ok"] and r["reason"]


# ------------------------------------------------------------------ Ausfaelle: Grund, nichts gebucht
def test_no_phone_overlay_shows_state_and_actions_fail(client):
    s = sim(client)
    lose_phone(s)
    d = client.get("/api/phone").json()
    assert not d["available"] and d["reason_code"] == "no_phone" and d["battery_pct"] is None
    r = client.post("/api/phone/open", json={"app": "messages"}).json()
    assert not r["ok"] and r["reason"] and r["content"] is None
    t0 = s.t
    for app, action, p in (("messages", "read", {}), ("calls", "dial", {"contact": "emergency"}),
                           ("social", "read", {}), ("news", "read", {}),
                           ("social", "post", {"text": "Hi", "channels": ["regional"]}),
                           ("settings", "charge", {"minutes": 30}),
                           ("flashlight", "toggle", {"on": True})):
        r = act(client, app, action, p)
        assert not r["ok"] and r["reason"], (app, action)
    assert s.t == t0 and not s.my_posts and not s.calls


def test_empty_battery_black_screen_and_actions_fail_but_charging_works(client):
    s = sim(client)
    s.devices["phone"]["battery"] = 0.0
    d = client.get("/api/phone").json()
    assert not d["available"] and d["reason_code"] == "battery_empty" and d["battery_pct"] == 0
    t0 = s.t
    for app, action, p in (("messages", "read", {}), ("calls", "dial", {"contact": "emergency"}),
                           ("social", "read", {}), ("news", "read", {})):
        r = act(client, app, action, p)
        assert not r["ok"] and "Akku" in (r["reason"] or ""), (app, action, r["reason"])
    assert s.t == t0 and not s.calls
    r = act(client, "settings", "charge", {"minutes": 60})
    assert r["ok"] and r["minutes"] == 60.0 and s.t == pytest.approx(t0 + 60.0)
    assert s.devices["phone"]["battery"] == pytest.approx(0.5, abs=0.01)
    assert r["phone"]["available"] and r["battery_delta_pct"] == pytest.approx(50.0, abs=1.0)


def test_charge_fails_without_power_or_outside(client):
    s = sim(client)
    s.pos = "outside"
    r = act(client, "settings", "charge", {"minutes": 30})
    assert not r["ok"] and "Steckdose" in r["reason"] and r["minutes"] == 0.0
    assert client.get("/api/phone").json()["can_charge"] is False
    assert client.post("/api/phone/action", json={"app": "settings", "action": "charge",
                                                  "params": {"minutes": "viel"}}).status_code == 400


def test_no_internet_blocks_feed_news_post_reply_without_booking(client, monkeypatch):
    s = sim(client)
    offline(monkeypatch)
    d = client.get("/api/phone").json()
    assert d["network"]["bars"] == 0 and d["network"]["label"] == "Kein Netz"
    assert d["unread"]["social"] == 0
    t0, b0 = s.t, s.devices["phone"]["battery"]
    for app, action, p in (("social", "read", {}), ("news", "read", {}),
                           ("social", "post", {"text": "Hallo", "channels": ["regional"]}),
                           ("social", "reply", {"thread": "s1", "text": "Hallo"})):
        r = act(client, app, action, p)
        assert not r["ok"] and r["reason"] == "Keine Internetverbindung.", (app, action)
    assert (s.t, s.devices["phone"]["battery"]) == (t0, b0) and not s.my_posts
    r = act(client, "messages", "read")                           # lokal gespeichert: geht ohne Netz
    assert r["ok"] and r["content"]["threads"]
    r = act(client, "calls", "dial", {"contact": "family:Mama"})  # Anruf: Ergebnis kommt aus den Daten
    assert r["ok"] and r["content"]["last_call"]["kind"] == "kein_netz"


def test_late_network_decay_from_timeline(client):
    s = sim(client)
    s.t = 6.5 * DAY                                               # Internet laut Timeline weg
    s.devices["phone"]["battery"] = 1.0
    d = client.get("/api/phone").json()
    assert d["network"]["online"] is False
    r = act(client, "social", "post", {"text": "Hallo?", "channels": ["regional"]})
    assert not r["ok"] and r["reason"]


# ------------------------------------------------------------------ Taschenlampe, Protokoll
def test_flashlight_is_presentation_only(client):
    s = sim(client)
    t0, b0 = s.t, s.devices["phone"]["battery"]
    r = act(client, "flashlight", "toggle", {"on": True})
    assert r["ok"] and r["phone"]["flashlight"] is True and r["minutes"] == 0.0
    assert (s.t, s.devices["phone"]["battery"]) == (t0, b0)
    r = act(client, "settings", "flashlight", {"on": False})
    assert r["ok"] and r["phone"]["flashlight"] is False
    assert client.post("/api/phone/action", json={"app": "x", "action": "tanzen"}).status_code == 400


def test_actions_go_through_the_game_turn_and_log(client):
    g = client.app.state.holder["session"].game
    turns0 = g.turn
    r = act(client, "social", "read")
    assert g.turn == turns0 + 1                                   # wie ein Zug (Chronik, Diagnose-Log)
    assert r["state"]["time"]["minutes"] == pytest.approx(3.0, abs=0.1)
    assert r["narration"]
    lines = [ln for _d, ln in g.chron.lines]
    assert lines, "Chronik enthaelt die Handlung"


def test_state_unchanged_by_failed_action(client):
    s = sim(client)
    lose_phone(s)
    inv0 = sorted((x["item"], x.get("n", 1)) for x in s.inv)
    r = act(client, "social", "read")
    assert not r["ok"]
    assert sorted((x["item"], x.get("n", 1)) for x in s.inv) == inv0
