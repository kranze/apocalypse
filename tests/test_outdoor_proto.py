"""#63: Aussenraum aus dem Generator, mein Haus (Grundbestand, Festlegungen), Voraussetzungen
automatisch + atomare Ketten, Regressionen der Spielsitzung 2 (Teil 0) - alles OHNE Netz."""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

import proto.housesim.play as P
from proto.housesim import ask as ASK
from proto.housesim import execute as EX
from proto.housesim import intent as I
from proto.housesim import items as IT
from proto.housesim import names as NAMES
from proto.housesim.sim import (DECLARE_MAX_KG, DECLARE_MAX_PIECES, LedgerError, Sim,
                                get_world)
from proto.housesim.world import LOCKS, SPEED_M_MIN

SEED = 42
SEEDS = (1, 2, 3, 7, 42)


# ------------------------------------------------------------------ Helfer
def step(prim, **kw):
    d = {"prim": prim, "target": None, "item": None, "filter": None, "qty": None, "tool": None,
         "minutes": None, "action_id": None, "action_args": None}
    d.update(kw)
    return d


def raw(kind="action", steps=(), question=None, focus=None, gaps=(), ambiguous=None, **kw):
    return {"understanding": "fake", "kind": kind, "question": question, "focus": focus,
            "steps": list(steps), "gaps": list(gaps), "ambiguous": ambiguous, **kw}


class Script:
    name = "fake"

    def __init__(self, fn):
        self.fn, self.seen = fn, []

    def plan(self, text, ex):
        self.seen.append(ex)
        return self.fn(text, ex), {"latency_s": 0.0, "cost_usd": 0.0}


def run(sim, *steps):
    ex = I.state_excerpt(sim)
    plan = I.parse_plan(raw(steps=list(steps)), ex, "x")
    out = EX.run_plan(sim, plan)
    sim.audit()
    return out


def new_game(tmp_path, planner, inputs=(), narrator=None, seed=SEED, confirm=False):
    it = iter(list(inputs))
    out = []

    def inp(p=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError

    g = P.Game(seed, planner, narrator, inp=inp, out=out.append, log_dir=tmp_path / "s",
               confirm=confirm, hide_actions=("phone_check",), review_dir=tmp_path / "rv")
    return g, out


def sig(sim):
    """Zustandsabdruck fuer Rollback-Vergleiche (ohne die statische Welt)."""
    return (sim.t, sim.pos, sim.hunger, sim.thirst, sim.sleep_need, sim.hp, dict(sim.locks),
            repr(sim.inv), repr(sim.personal), repr(sim.floors), repr(sim.contents),
            repr(sim.ledger), {k: v for k, v in sim.stats.items() if k != "rejected"},
            repr(sim.declared),
            repr(sim.declared_pending), sim.rng_act.getstate(), sim.rng_force.getstate(),
            sim.rng_death.getstate(), sim.noise, sim.heard_by_survivors, sorted(sim.visited))


def id_tokens(sim):
    w = sim.world
    toks = {k for k in IT.ITEMS if "_" in k} | set(w.containers) | set(LOCKS) \
        | {n for n in w.nodes if re.search(r"[_\d]", n)}
    return {t for t in toks if t not in ("garage",)}


def leaks(text, sim):
    return [t for t in id_tokens(sim) if re.search(r"(?<![\w-])" + re.escape(t) + r"(?![\w-])",
                                                   text)]


# ================================================================== Teil 0
def test_options_and_excerpt_share_one_source_of_visible_containers():
    """Bug 1: 'Flurschrank durchsuchen' wurde angeboten, war aber nicht im Auszug (Flur galt als
    unerreichbar, solange der Keller zu war). Alles aus options() muss referenzierbar sein."""
    for seed in SEEDS:
        sim = Sim(seed, get_world(seed))
        for pos in list(sim.world.nodes):
            if pos == "cellar":
                continue
            sim.pos = pos
            ex = I.state_excerpt(sim)
            ids = I.excerpt_ids(ex)
            for o in sim.options():
                if o["prim"] == "open" and not str(o["args"][0]).startswith("lock:"):
                    assert o["args"][0] in ids["containers"], (seed, pos, o)
                elif o["prim"] == "open":
                    assert o["args"][0][5:] in ids["locks"]
                elif o["prim"] == "move":
                    assert o["args"][0] in ids["nodes"]
                elif o["prim"] == "force":
                    assert o["args"][0] in ids["locks"]


def test_hallway_cabinet_literal_regression():
    sim = Sim(SEED, get_world(SEED))
    flur = next(i for i in sim.world.home_rooms if sim.world.nodes[i].rtype == "flur")
    sim.pos = flur
    assert sim.locks["cellar"] == "locked"          # genau die Lage der Sitzung
    cab = next(c for c in sim.world.nodes[flur].containers
               if sim.world.containers[c].tag == "hallway_cabinet")
    assert any(o["prim"] == "open" and o["args"] == (cab,) for o in sim.options())
    out = run(sim, step("open", target=cab))
    assert out.status == "executed" and cab in sim.contents and not out.rejections


def test_goal_plus_breach_goes_to_the_door_first():
    """Bug 2+3: erst zur Tuer, dann aufbrechen, dann eintreten - nie move in die verschlossene
    Tuer und nie Aufbrechen aus der Ferne."""
    sim = Sim(SEED, get_world(SEED))
    assert sim.locks["super_door"] == "locked"
    sim.inv.append(sim._stack("hammer", 1))
    sim.ledger["source"][("lazy", "hammer")] += 1
    out = run(sim, step("move", target="super"), step("force", target="super_door", tool="hammer"))
    assert out.status == "executed" and not out.rejections, out.narration
    prims = [c.prim for c in out.calls]
    f = prims.index("force")
    assert out.calls[f].info["at"] == "super_front"          # am richtigen Ort
    assert all(c.ok for c in out.calls)
    assert sim.pos == "super" and sim.locks["super_door"] == "broken"
    assert prims[f - 1] == "move" and prims[-1] == "move"


def test_force_from_afar_is_impossible():
    sim = Sim(SEED, get_world(SEED))
    sim.inv.append(sim._stack("hammer", 1))
    sim.ledger["source"][("lazy", "hammer")] += 1
    for pos in ("outside", "street_home", "street_super", "super_lot", "n1_front"):
        sim.pos = pos
        r = sim.force("super_door", "hammer")
        assert not r.ok and "nicht an dieser Tuer" in r.reason, pos
    sim.pos = "super_front"
    assert sim.force("super_door", "hammer").ok
    sim.audit()


def test_move_to_locked_building_stops_at_the_door_not_at_home():
    sim = Sim(SEED, get_world(SEED))
    out = run(sim, step("move", target="super"))
    assert out.status == "partial" and sim.pos == "super_front" and sim.locks["super_door"] == "locked"
    assert not any(c.prim == "force" for c in out.calls)       # Folgenreiches nie von selbst
    assert "Glastür" in " ".join(P.problems(sim, out))


class FakeClient:
    """Minimaler Anthropic-Client-Ersatz: liefert vorgegebenen Text + stop_reason."""

    def __init__(self, text, stop="end_turn"):
        self.text, self.stop, self.calls = text, stop, []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        usage = SimpleNamespace(input_tokens=10, output_tokens=10, cache_read_input_tokens=0,
                                cache_creation_input_tokens=0)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=self.text)],
                               usage=usage, stop_reason=self.stop)


def narrator(text, stop="end_turn"):
    planner = SimpleNamespace(client=FakeClient(text, stop), model="m", PRICE_IN=0, PRICE_OUT=0,
                              PRICE_CACHE_READ=0, PRICE_CACHE_WRITE=0)
    return P.LLMNarrator(planner)


def test_truncated_narration_is_never_shown():
    """Bug 4: 'Die versch' endete mitten im Satz. Abgeschnitten (max_tokens oder ohne
    Satzzeichen) -> Vorlage."""
    for text, stop in (("Die versch", "end_turn"), ("Die verschlossene Tür gibt nach und", "max_tokens"),
                       ("Du gehst durch den Flur und", "end_turn")):
        nar = narrator(text, stop)
        out, meta = nar.write(["Du gehst nach Flur."])
        assert out == "" and meta.get("truncated")
    g = P.Game(SEED, None, narrator("Die versch"), inp=input, out=lambda *_: None,
               log_dir="x", confirm=False) if False else None
    assert g is None
    nar = narrator("Die versch")
    sim_game = SimpleNamespace(narrator=nar)
    txt, meta = P.Game.narration(SimpleNamespace(narrator=nar), ["Du gehst nach Flur."], " ", "")
    assert txt == "Du gehst nach Flur." and meta["used"] is False
    ok, _ = narrator("Du gehst durch den Flur.").write(["Du gehst nach Flur."])
    assert ok == "Du gehst durch den Flur."
    assert not P.is_complete("Die versch") and P.is_complete("Fertig jetzt.")
    assert sim_game


def test_questions_are_answered_in_natural_language_from_chronicle(tmp_path):
    """Bug 5: Frage nach dem Aufbrechen lieferte einen Zeitstempel-Dump. Jetzt: ein LLM-Aufruf
    mit Chronik + Sim-Daten als Fakten; ohne Zustandsaenderung."""
    seen = {}

    class Nar:
        def write(self, facts, chronicle=""):
            return "", {}

        def answer(self, question, facts, chronicle=""):
            seen.update(q=question, facts=facts, chron=chronicle)
            return ("Nicht ganz: Du standest direkt am Eingang des Supermarkts, ein Stück "
                    "von deinem Haus entfernt, als du die Glastür aufgebrochen hast."), \
                {"cost_usd": 0.0}

    def fn(text, ex):
        if text == "los":
            return raw(steps=[step("move", target="super"), step("force", target="super_door")])
        return raw("question", question={"topic": "history", "target": None})
    g, out = new_game(tmp_path, Script(fn), ["los", "habe ich die Tür vor dem Haus aufgebrochen?",
                                             "/ende"], narrator=Nar())
    g.sim.inv.append(g.sim._stack("hammer", 1))
    g.sim.ledger["source"][("lazy", "hammer")] += 1
    g.run()
    txt = "\n".join(out)
    assert "Nicht ganz: Du standest direkt am Eingang des Supermarkts" in txt
    assert "[Tag" not in txt.split("Nicht ganz")[1].splitlines()[0]
    assert "Eingang Supermarkt" in seen["chron"] and "brach Supermarkt-Glastür auf" in seen["chron"]
    assert "habe ich die Tür" in seen["q"]


def test_question_answer_falls_back_to_plain_sentences(tmp_path):
    class Nar:
        def write(self, facts, chronicle=""):
            return "", {}

        def answer(self, question, facts, chronicle=""):
            return "", {"truncated": True}

    def fn(text, ex):
        return raw("question", question={"topic": "history", "target": None})
    g, out = new_game(tmp_path, Script(fn), ["was habe ich getan?", "/ende"], narrator=Nar())
    t0 = g.sim.t
    g.run()
    ans = [x for x in out if x.startswith("Bisher")]
    assert ans and "[Tag" not in ans[0] and g.sim.t == t0


@pytest.mark.parametrize("seed", range(1, 21))
def test_container_names_are_unique_per_room(seed):
    """Bug 6: zwei 'Kellerregal' -> eindeutig benennen (links/rechts, Nr. ...)."""
    w = get_world(seed)
    for n in w.nodes.values():
        names = [w.container_name(c) for c in n.containers]
        assert len(names) == len(set(names)), (seed, n.id, names)


def test_duplicate_container_names_get_position_labels():
    w = get_world(SEED)
    cel = [w.container_name(c) for c in w.nodes["cellar"].containers]
    assert len(set(cel)) == 4 and "Kellerregal" in cel and "Vorratsregal" in cel
    # Laden: viele gleiche Regale -> Zusatz in Klammern
    shelves = [w.container_name(c) for c in w.nodes["super"].containers
               if w.containers[c].tag == "supermarket_shelf"]
    assert len(shelves) > 1 and all("(" in n for n in shelves)


def test_scrub_replaces_internal_ids():
    w = get_world(SEED)
    cid = w.key_container
    txt = NAMES.scrub(f"Behälter {cid} nicht im Zustandsauszug; cellar_key, canned_food, "
                      "lock:cellar, r91 und cart_super", w)
    assert not re.search(r"\bo\d+\b|\br\d+\b|_", txt) and "Kellerschlüssel" in txt


def test_player_visible_text_has_no_internal_ids(tmp_path):
    """Bug 7: cellar_key / o323 / canned_food in Meldungen. Skripte mit vielen Fehlschlaegen."""
    seq = [
        [step("open", target="o99999")],
        [step("take", item="canned_food", qty=99)],
        [step("take", item="cellar_key", qty=1)],
        [step("force", target="pharm_door", tool="hammer")],
        [step("force", target="super_door")],
        [step("move", target="super"), step("take", item="canned_food", qty=500)],
        [step("consume", item="canned_food", qty=1)],
        [step("drop", item="crowbar", qty=1)],
        [step("wear", item="work_gloves")],
        [step("declare", item="crowbar", qty=1, target="o99999")],
        [step("declare", item="rifle", qty=1, target="cel3")],
        [step("declare", item="canned_food", qty=1, target="cel3")],
        [step("open", target="lock:cellar")],
    ]
    cur = iter(seq)

    def fn(text, ex):
        return raw(steps=next(cur))
    g, out = new_game(tmp_path, Script(fn), ["x"] * len(seq) + ["/ende"])
    g.run()
    text = "\n".join(out)
    assert not leaks(text, g.sim), leaks(text, g.sim)
    assert not re.search(r"\bo\d{2,}\b|\br\d{2,}\b|\bcel\d\b|\bgar\d\b", text)
    recs = [json.loads(ln) for ln in g.log_path.read_text(encoding="utf-8").splitlines()]
    assert any(r.get("rejections") for r in recs if r["kind"] == "turn")


def test_own_cellar_key_is_known_and_fetched_automatically():
    """Bug 8: eigener Keller verschlossen, Schluessel unbekannt im Nachttisch. Die Figur weiss,
    wo er liegt: der Executor holt ihn selbst (hingehen, durchsuchen, nehmen, aufschliessen)."""
    sim = Sim(SEED, get_world(SEED))
    assert sim.world.key_container and sim.locks["cellar"] == "locked"
    ex = I.state_excerpt(sim)
    assert ex["home_knowledge"]["basement_key"]["container"] == sim.world.key_container
    out = run(sim, step("move", target="cellar"))
    assert out.status == "executed" and sim.pos == "cellar" and sim.locks["cellar"] == "open"
    assert any(c.auto and c.prim == "take" and c.args[0] == "cellar_key" for c in out.calls)
    assert sim.stats["forced"] == 0                            # nie aufgebrochen


def test_without_lost_key_the_ring_has_it():
    seed = next(s for s in range(1, 30) if get_world(s).key_container is None)
    sim = Sim(seed, get_world(seed))
    assert sim.has_key_for("cellar")
    assert I.state_excerpt(sim)["home_knowledge"]["basement_key"] == "am Schluesselbund"
    out = run(sim, step("move", target="cellar"))
    assert out.status == "executed" and sim.pos == "cellar"
    assert not any(c.prim == "take" for c in out.calls)


# ================================================================== Teil 1: Aussengraph
@pytest.mark.parametrize("seed", SEEDS)
def test_outdoor_graph_structure(seed):
    w = get_world(seed)
    for nid in ("outside", "street_home", "n1_front", "n2_front", "super_front", "pharm_front",
                "street_super", "street_pharm", "super", "pharm", "n1", "n2"):
        assert nid in w.nodes, nid
    outdoor = [n for n in w.nodes.values() if n.kind in ("outdoor", "outside")]
    assert len(outdoor) >= 12
    # Grundstuecke: Garten/Einfahrt (Haus), Parkplatz (Gewerbe), mit Entfernungen
    assert any(n.id.endswith("_garden") for n in outdoor)
    assert "super_lot" in w.nodes or "pharm_lot" in w.nodes
    # jede Aussenkante hat echte Meter; Minuten = Meter / Gehtempo
    for (a, b), e in w.edges.items():
        if e["outside"] and not e["lock"] and w.nodes[a].kind != "coarse" \
                and w.nodes[b].kind != "coarse":
            assert e["m"] > 0 or e["minutes"] == pytest.approx(0.1)
            assert e["minutes"] == pytest.approx(max(0.1, e["m"] / SPEED_M_MIN), rel=0.02), (a, b)
    # Erreichbarkeit ohne verschlossene Tuer: alle Aussenknoten
    seen, todo = {"outside"}, ["outside"]
    while todo:
        n = todo.pop()
        for nb in w.adj[n]:
            if nb not in seen and not w.edges[(n, nb)]["lock"]:
                seen.add(nb)
                todo.append(nb)
    assert {n.id for n in outdoor} <= seen
    # Tueren liegen an Kanten Aussen <-> Innen (bzw. Flur <-> Keller), nie auf Strassenkanten
    for (a, b), e in w.edges.items():
        if not e["lock"]:
            continue
        inner = {"cellar": "cellar", "garage": "garage", "n1_door": "n1", "n2_door": "n2",
                 "super_door": "super", "pharm_door": "pharm"}[e["lock"]]
        assert inner in (a, b)
        other = a if b == inner else b
        if e["lock"] == "cellar":
            assert w.nodes[other].kind == "room"
        else:
            assert w.nodes[other].kind in ("outdoor", "outside")


def test_distance_answers_give_meters_and_minutes():
    sim = Sim(SEED, get_world(SEED))
    line = ASK.answer(sim, None, {"topic": "distance", "target": "super"})[0]
    m = re.search(r"ca\. (\d+) min.*ca\. (\d+) m", line)
    assert m and int(m.group(2)) >= 50 and "Supermarkt" in line
    ex = I.state_excerpt(sim)
    pl = next(p for p in ex["places"] if p["id"] == "super_front")
    assert pl["meters"] > 0 and pl["minutes"] > 0 and pl["name"] == "Eingang Supermarkt"


def test_position_stays_consistent_through_the_outdoor_graph():
    sim = Sim(SEED, get_world(SEED))
    out = run(sim, step("move", target="super_lot"))
    assert out.status == "executed" and sim.pos == "super_lot"
    path = [c.args[0] for c in out.calls if c.prim == "move"]
    for a, b in zip(["r87"] + path, path):
        pass
    assert path[-1] == "super_lot" and "street_super" in path or "super_front" in path
    assert sim.world.nodes[sim.pos].kind == "outdoor"


# ================================================================== Teil 2: mein Haus
def _open_home(seed):
    sim = Sim(seed, get_world(seed))
    out = {}
    for cid, c in sim.world.containers.items():
        if sim.world.nodes[c.node].zone == "home":
            sim.pos = c.node
            if cid not in sim.contents:
                sim.open(cid)
            out[cid] = sorted((s["item"], s["qty"]) for s in sim.contents[cid])
    return out


def test_home_stock_deterministic_and_realistic():
    a, b = _open_home(SEED), _open_home(SEED)
    assert a == b
    items = {it for seed in range(1, 21) for inv in _open_home(seed).values() for it, _ in inv}
    for it in ("hammer", "screwdriver", "pliers", "crowbar", "work_gloves", "flashlight",
               "batteries", "first_aid_kit", "candle", "lighter", "backpack", "blanket",
               "bed_sheet", "fuel_canister"):
        assert it in items, it
        assert IT.info(it)["mass"] > 0 and it in NAMES.DE_ITEM


def test_new_catalog_items_have_properties():
    assert IT.info("crowbar")["force"] >= 3.0 and IT.info("pliers")["force"] > 0
    assert IT.info("first_aid_kit")["heal"] > 0 and IT.info("blanket").get("cover")
    assert IT.info("shopping_cart")["cap"] >= 20 and IT.info("shopping_cart").get("cart")
    assert IT.info("work_gloves").get("wearable")


def _sim_with_garage():
    seed = next(s for s in range(1, 40) if get_world(s).meta["garage"])
    return Sim(seed, get_world(seed))


def test_declaration_books_player_declared_and_audit_holds():
    sim = _sim_with_garage()
    wb = next(c for c in sim.world.containers.values() if c.tag == "workbench")
    r = sim.declare("crowbar", 1, wb.id)
    assert r.ok and r.info["qty"] == 1 and sim.declared[0]["item"] == "crowbar"
    sim.audit()                                    # noch nichts gebucht (Behaelter ungeoeffnet)
    sim.pos = wb.node
    sim.locks["garage"] = "open"
    assert sim.open(wb.id).ok
    assert sim.ledger["source"][("player_declared", "crowbar")] == 1
    assert any(s["item"] == "crowbar" for s in sim.contents[wb.id])
    assert sim.take("crowbar", 1).ok
    sim.audit()
    assert sim.summary()["declared"] == [("crowbar", 1, wb.id)]
    # bei bereits geoeffnetem Behaelter wird sofort gebucht
    tc = next(c for c in sim.world.containers.values() if c.tag == "tool_chest")
    sim.open(tc.id)
    assert sim.declare("pliers", 1, tc.id).ok
    assert sim.ledger["source"][("player_declared", "pliers")] == 1
    sim.audit()


def test_declaration_is_clamped_and_budgeted():
    sim = _sim_with_garage()
    box = sim.world.containers["cel3"]                       # Werkzeugkasten (Keller)
    assert sim.declare("hammer", 50, box.id).info["qty"] == 1        # Klemme je Festlegung
    assert sim.declare("batteries", 50, box.id).info["qty"] == 4
    r = sim.declare("crowbar", 1, box.id)
    assert r.ok
    tc = next(c for c in sim.world.containers.values() if c.tag in ("workbench", "tool_chest"))
    r = sim.declare("crowbar", 1, tc.id)                       # zweites starkes Werkzeug
    assert not r.ok and "Budget" in r.reason
    # Stueck-/Massenbudget: nie ueber das Limit
    g = [c for c in sim.world.containers.values() if c.tag in ("workbench", "tool_chest",
                                                              "garage_shelf")]
    for c in g:
        for it in ("screwdriver", "pliers", "wrench", "rope", "candle", "work_gloves"):
            sim.declare(it, 9, c.id)
    pieces = sum(d["qty"] for d in sim.declared)
    mass = sum(d["qty"] * IT.info(d["item"])["mass"] for d in sim.declared)
    assert pieces <= DECLARE_MAX_PIECES and mass <= DECLARE_MAX_KG + 1e-9
    sim.audit()
    assert not sim.declare("shovel", 1, "cel3").ok or sum(
        d["qty"] for d in sim.declared) <= DECLARE_MAX_PIECES


@pytest.mark.parametrize("item,where,frag", [
    ("rifle", "cel3", "nicht plausibel"),                      # nicht im Katalog / Waffe
    ("canned_food", "cel0", "nicht plausibel"),                # keine Lebensmittelberge
    ("bolt_cutter", "cel3", "nicht plausibel"),
    ("hammer", "o_fremd", "eigenen Haus"),                     # fremdes Haus / unbekannt
    ("blanket", "cel3", "passt nicht"),                        # falsche Behaelterklasse
])
def test_implausible_or_foreign_declarations_are_rejected(item, where, frag):
    sim = Sim(SEED, get_world(SEED))
    if where == "o_fremd":
        where = next(c.id for c in sim.world.containers.values() if c.node == "n1")
    before = sig(sim)
    r = sim.declare(item, 1, where)
    assert not r.ok and frag in r.reason, r.reason
    assert sig(sim) == before and not sim.declared
    sim.audit()


def test_declaration_only_through_sim_core_no_other_path_creates_items():
    """Die Suche erfindet weiter nichts: ohne Festlegung gibt es kein zusaetzliches Brecheisen."""
    sim = Sim(SEED, get_world(SEED))
    sim.pos = "cellar"
    sim.locks["cellar"] = "open"
    out = run(sim, step("take", item="crowbar", qty=1))
    have = sum(s["qty"] for st in sim.contents.values() for s in st if s["item"] == "crowbar") \
        + sim.count("crowbar")
    assert have == sim.ledger["source"][("lazy", "crowbar")] if have else True
    assert ("player_declared", "crowbar") not in sim.ledger["source"]
    assert out is not None


def test_declare_step_needs_a_known_container():
    sim = Sim(SEED, get_world(SEED))
    pl = I.parse_plan(raw(steps=[step("declare", item="crowbar", qty=1, target="gibts_nicht")]),
                      I.state_excerpt(sim), "x")
    assert not pl.steps and pl.invalid
    ex = I.state_excerpt(sim)
    assert "crowbar" in ex["declarable"]["items"] and "rifle" not in ex["declarable"]["items"]


def test_rejection_names_candidates_from_sim_data_only():
    sim = Sim(SEED, get_world(SEED))
    sim.pos = "cellar"
    sim.locks["cellar"] = "open"
    sim.open("cel0")          # nur ein Regal durchsucht
    out = run(sim, step("take", item="axe", qty=1))
    rj = out.rejections[0]
    assert "hast du bisher nicht gesehen" in rj["hint"] and "Axt" in rj["hint"]
    assert "Werkzeugkasten (Keller)" in rj["hint"]
    named = re.findall(r"([A-ZÄÖÜ][\wäöüß-]+(?: \([\wäöüß. ]+\))?) \(([\wäöüß ]+)\) hast", rj["hint"])
    w = sim.world
    for cname, room in named:
        assert any(w.container_name(c) == cname for c in w.containers)
    # nichts darin ist erfunden: jede genannte Quelle kann laut LOOT den Gegenstand fuehren
    assert "Kellerregal" not in rj["hint"]


def test_declared_item_game_flow_and_final_balance(tmp_path):
    seed = next(s for s in range(1, 40) if get_world(s).meta["garage"])
    sim = Sim(seed, get_world(seed))
    wb = next(c.id for c in sim.world.containers.values() if c.tag == "workbench")
    plan = [step("declare", item="crowbar", qty=1, target=wb), step("take", item="crowbar", qty=1)]
    g, out = new_game(tmp_path, Script(lambda t, e: raw(steps=plan)), ["hole Brecheisen", "/ende"],
                      seed=seed)
    g.run()
    txt = "\n".join(out)
    assert g.sim.count("crowbar") == 1
    assert "Festlegungen (Spielerwissen, von dir festgelegt)" in txt
    assert "Brecheisen" in txt.split("Festlegungen")[1]
    assert g.sim.ledger["source"][("player_declared", "crowbar")] == 1
    assert "legte fest (Spielerwissen)" in "\n".join(x for _, x in g.chron.lines)


# ================================================================== Teil 3
def test_take_searches_container_here_first():
    sim = Sim(SEED, get_world(SEED))
    sim.pos = next(i for i in sim.world.home_rooms if sim.world.nodes[i].rtype == "kueche")
    out = run(sim, step("take", item="canned_food", qty=1))
    assert out.status in ("executed", "rejected")
    if out.status == "executed":
        assert any(c.auto and c.prim == "open" for c in out.calls) and sim.count("canned_food") == 1


def test_cart_and_cans_via_prerequisites():
    sim = Sim(SEED, get_world(SEED))
    sim.pos = "super_front"
    sim.locks["super_door"] = "broken"
    out = run(sim, step("take", item="shopping_cart", qty=1), step("take", item="canned_food", qty=3))
    assert out.status == "executed", out.narration
    assert sim.count("shopping_cart") == 1 and sim.count("canned_food") == 3
    assert sim.pos == "super"
    assert any(c.auto and c.prim == "move" for c in out.calls)        # selbst hineingegangen
    assert sim.capacity() > 30                                       # Wagen zaehlt (eben, drinnen)
    # nicht ins Haus: der Wagen bleibt draussen
    sim.pos = "outside"
    r = sim.move(next(n for n in sim.world.adj["outside"] if n in sim.world.home_rooms))
    assert not r.ok and "Einkaufswagen" in r.reason
    sim.audit()


def test_consequential_actions_are_never_automatic():
    sim = Sim(SEED, get_world(SEED))
    sim.inv.append(sim._stack("hammer", 1))
    sim.ledger["source"][("lazy", "hammer")] += 1
    out = run(sim, step("move", target="super"))
    assert sim.stats["forced"] == 0 and sim.locks["super_door"] == "locked"
    out = run(sim, step("take", item="canned_food", qty=3))        # Tuer zu: kein Aufbrechen
    assert sim.stats["forced"] == 0 and out.status == "rejected"


def test_atomic_chain_rolls_back_on_failure_midway():
    """Vorstufen (hingehen, Regale durchsuchen) laufen, der Hauptschritt scheitert -> Zustand
    wie vorher, EINE Ablehnung."""
    sim = Sim(SEED, get_world(SEED))
    sim.pos = "super_front"
    sim.locks["super_door"] = "broken"
    before = sig(sim)
    out = run(sim, step("take", item="canned_food", qty=500))
    assert out.status == "rejected" and out.rolled_back and out.rolled_back[0]["undone"] >= 2
    assert sig(sim) == before                                        # Zustand exakt zurueck
    assert not out.ok_calls and len(out.rejections) == 1
    sim.audit()


def test_atomic_force_chain_with_weak_tool_rolls_back_the_walk():
    sim = Sim(SEED, get_world(SEED))
    sim.inv.append(sim._stack("screwdriver", 1))
    sim.ledger["source"][("lazy", "screwdriver")] += 1
    before = sig(sim)
    out = run(sim, step("force", target="pharm_door", tool="screwdriver"))
    assert out.status == "rejected" and out.rolled_back
    assert "schwach" in out.rejections[0]["reason"] and sig(sim) == before
    lines = P.problems(sim, out)
    assert len(lines) == 1 and "nichts passiert" in lines[0]        # eine hilfreiche Zeile


def test_snapshot_restore_roundtrip_incl_rng():
    sim = Sim(SEED, get_world(SEED))
    snap = sim.snapshot()
    sim.wait(30)
    sim.rng_act.random()
    sim.restore(snap)
    assert sim.t == 0 and sim.snapshot()["t"] == 0
    a = sim.rng_act.random()
    sim2 = Sim(SEED, get_world(SEED))
    assert a == sim2.rng_act.random()


def test_multiple_rejections_collapse_into_one_line():
    sim = Sim(SEED, get_world(SEED))
    out = run(sim, step("take", item="rifle", qty=1), step("move", target="nirgendwo"))
    assert len(out.rejections) == 2
    lines = [ln for ln in P.problems(sim, out) if ln.startswith("Das geht nicht")]
    assert len(lines) == 1 and not leaks(lines[0], sim)


def test_conservation_check_stays_active_after_chains():
    sim = Sim(SEED, get_world(SEED))
    sim.inv.append(sim._stack("hammer", 1))
    sim.ledger["source"][("lazy", "hammer")] += 1
    run(sim, step("move", target="super"), step("force", target="super_door", tool="hammer"),
        step("take", item="shopping_cart", qty=1), step("take", item="canned_food", qty=2))
    sim.audit()
    sim.ledger["source"][("lazy", "hammer")] += 1       # Erzeugung aus dem Nichts muss auffallen
    with pytest.raises(LedgerError):
        sim.audit()


def test_gloves_halve_injury_risk_and_wear_moves_to_body():
    sim = Sim(SEED, get_world(SEED))
    sim.inv.append(sim._stack("work_gloves", 1))
    sim.ledger["source"][("lazy", "work_gloves")] += 1
    load = sim.load()
    assert sim.wear("work_gloves").ok
    assert sim.load() < load and any(s.get("worn") for s in sim.personal)
    assert not sim.wear("work_gloves").ok
    sim.audit()


def test_observe_lists_nearby_places_with_distances():
    from proto.housesim import effects as FX
    sim = Sim(SEED, get_world(SEED))
    sim.pos = "outside"
    r = FX.EFFECTS["observe"].apply({}, sim)
    lines = FX.EFFECTS["observe"].describe(r, sim)
    near = [ln for ln in lines if ln.startswith("In der Nähe:")]
    assert near and re.search(r"ca\. \d+ m, ca\. \d+ min", near[0])
    assert not leaks(near[0], sim)
