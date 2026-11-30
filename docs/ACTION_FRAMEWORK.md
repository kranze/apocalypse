# Offenes Aktions-Framework (Issue #60)

Ersetzt die starre Liste aus 8 Grundbausteinen als *einzige* Ausdrucksmöglichkeit. Die Grundbausteine
(`move/open/take/drop/force/consume/wait/sleep`) bleiben als Sim-API für Bots; der Executor des
Text-Clients bildet sie über `effects.apply_primitive` auf Wirkungen ab.

```
Spielertext -> Planer (LLM/Stub) -> Intentionen: Baustein-Schritte | action(id,args) | propose_action(Definition)
                                       | parse_plan: Schema + Katalog + Grenzen (actions.validate_definition)
                                       v
                             Aktions-Definition (DATEN) --> Wirkungen (CODE, effects.py) --> Sim-Kern (einziger Schreiber)
                                                            Grenzen/Erhaltung im Code        audit() nach jeder Aktion
```

Eisernes Prinzip: Das LLM liefert nur Intentionen und Definitionen. Eine Definition kann nichts
selbst bewirken, sondern nur Wirkungen aufrufen; diese erzwingen Grenzen und Erhaltung und rufen
Sim-Kernfunktionen. Information stammt nur aus Datenquellen (`sources.py`), nie aus LLM-Text.
Erzähltexte (`erzaehlung`) werden nur aus dem Kanon übernommen.

## 1. Wirkungen (`proto/housesim/effects.py`)

Jede Wirkung: `validate(params, state=None)` (Schema + Grenzen; mit `state` auch Zustandsprüfung),
`apply(params, sim) -> Result`, `describe(result, sim) -> [Satz]`. Grenzen stehen in `LIMITS`,
`OBJ_CLASSES`.

| Wirkung | Zweck | Grenzen / Erhaltung |
|---|---|---|
| `time(minutes, activity?)` | Zeit vergeht, Bedürfnisse laufen | 1..240 min; rest/work/wait |
| `move_item(item, qty, from, to)` | umlagern (here/floor/tap -> inventory, inventory -> floor) | Traglast, nur Sichtbares, qty <= 50; tap = Wasser abfüllen |
| `set_state(object, key, value)` | Objektzustand | door: offen/zu/verschlossen/kaputt/verbarrikadiert; corpse: unberuehrt/zugedeckt; window: offen/zu/verhangen. Physik: Barrikade braucht schweres Möbel im Raum, Zudecken braucht Jacke/Pullover, Abschließen den Schlüsselbund |
| `transform(inputs, outputs, tool?)` | umwandeln/verbrauchen | Output <= Input für Masse, kcal, Wasser, Heilwert, Werkzeugstärke; nur Katalog-Ausgaben; keine Schlüssel/Geräte/Persönliches; Eingaben müssen vorhanden sein (nie aus dem Nichts) |
| `drain(resource, amount)` | Akku/Hunger/Durst/Erschöpfung sinkt | Cap je Ressource (Akku 0,5; Hunger/Durst 0,2; Schlaf 0,3), nur verringern |
| `info(source, query?)` | Information aus Datenquellen | `SOURCES`: phone_status, network, phone_messages, news, window_view, clock; Zeit- und Akkukosten legt die Quelle fest |
| `risk(kind, magnitude)` | Lärm (<= 10) / Verletzungsrisiko (<= 0,5) | Lärm wird nur als Signal gezählt (`heard_by_survivors`, #62), nie als Schaden; Verletzung physikalisch (geseedeter RNG) |
| `mood(delta)` | Stimmung | ±0,2 je Aufruf; wirkt nur schwach auf Erschöpfung (`MOOD_SLEEP_K`) |
| `observe(minutes?)` | rein lesend: Zeit, Ort, Gepäck, Befinden | 0..1 min |
| `charge(minutes)` | Handy laden | nur zu Hause, Strom >= 0,5, Rate aus v1 |
| `post(message)` (#64) | Nachricht des Spielers in Kanäle | `message` = Wortlaut + feste Merkmale (s. §10), ≤ 600 Zeichen, Guard gegen Zusätze; Handy + Akku + Internet; 3 min + 1 je weiterem Kanal; ≤ 6 Beiträge |
| `reply(to, answer, message?)` (#64) | einem gelesenen Überlebenden antworten | `to` = s1..s9/i1..i3 und schon gelesen, `answer` zusagen/auskunft/ablehnen/nachricht, 3 min, ≤ 12 |
| `travel / open / breach / consume / sleep` | bilden die Grundbausteine ab | der Sim-Kern prüft selbst |

Neue Wirkungs-*Arten* sind ein Mod zwischen Sitzungen (Code in `effects.py`), nie ein
Laufzeit-Vorschlag.

## 2. Aktions-Definition (JSON, `proto/housesim/actions/`)

Felder: `id`, `name`, `beschreibung`, `version`, `herkunft` (`canon`|`provisional`), `params`,
`bedingungen`, `kosten` (nur time/drain), `wirkungen`, `ausgaenge` (+ `modifikatoren`),
optional `erzaehlung` (nur Kanon). Parameterwerte sind Literale oder `"$name"` (Verweis auf einen
deklarierten Parameter; dessen min/max muss in die Grenzen der Wirkung passen). Kein Code, keine
Ausdrücke. Parameter-Typen: `int`, `num`, `enum`, `item` (Besitz + optionale Affordance), `message` (#64: Nachricht des Spielers, geprüft über `survivors.normalize_message`, `optional` möglich), `object`
(`door|corpse|window`, muss hier sein). Bedingungsarten: `hat_item`, `hat_affordance`,
`objekt_im_raum`, `ressource`, `zustand`, `ort`. Statische Gesamtgrenzen: <= 12 Wirkungen,
<= 4 Ausgänge, <= 240 min Schlimmstfall.

Ausführung (`actions.run_action`): Parameter binden, Bedingungen prüfen, Kosten buchen, Wirkungen
anwenden, Ausgang mit dem geseedeten `sim.rng_act` ziehen (Modifikatoren verschieben Gewichte nach
Affordance-Stärke im Gepäck). Scheitert eine Wirkung, endet die Aktion (`rejected`, bzw. `partial`,
wenn schon etwas gebucht war); `sim.audit()` läuft immer danach.

Kanon (16, davon neu #64: „Im Forum schreiben“, „Einem Überlebenden antworten“): Handy checken, Soziale Medien ansehen (#62), Handy laden, Tür verbarrikadieren, Barrikade wegräumen, Leiche
zudecken, aus dem Fenster schauen, sich hinsetzen, ausruhen, weinen, innehalten, Wasser abfüllen,
trinken auch ohne Durst, Lage prüfen („wie spät“, „was habe ich dabei“).

Beispiel (Kanon, gekürzt):

```json
{"id": "cover_corpse", "name": "Leiche zudecken", "version": 1, "herkunft": "canon",
 "params": {"leiche": {"typ": "object", "klasse": "corpse"},
            "decke": {"typ": "item", "affordance": "cover"}},
 "bedingungen": [{"art": "hat_affordance", "affordance": "cover"},
                 {"art": "zustand", "objekt": "$leiche", "key": "zustand",
                  "wert": "zugedeckt", "nicht": true}],
 "kosten": [{"effect": "time", "params": {"minutes": 6}}],
 "wirkungen": [{"effect": "set_state", "params": {"object": "$leiche", "key": "zustand",
                                                  "value": "zugedeckt"}},
               {"effect": "transform", "params": {"inputs": [{"item": "$decke", "qty": 1}],
                                                  "outputs": []}},
               {"effect": "mood", "params": {"delta": -0.15}}]}
```

## 3. Persönliches, Handy, Netz

Am Körper (`sim.personal`, zählt nicht zur Traglast): Handy (Akku), Schlüsselbund (öffnet die
Garage), Geldbeutel, Kleidung. Je Seed liegt das Handy stattdessen auf dem Nachttisch (35 %) und
muss genommen werden. Datenquellen (`sources.py`): Mobilfunk-/Internet-Zerfall, Netzqualität und
Akku-Raten aus `app/sim/constants.py` bzw. der Formel aus `devices.network_quality`; Nachrichten
aus `data/news_feed.json` (#64, ereigniskonsistent); `data/phone_messages.json`
(je Seed eine Variante je Kategorie Familie/Gruppe/Arbeit: Alltag bis zur Nacht; ab Tag 2-3 mit Netz
eine automatische Systemmeldung)
und `data/outside_view.json` (Fensterblick). `app/` ist unverändert (nur lesend importiert).

### Datenquellen (`sources.SOURCES`)

`info(source, query)` liest nur aus diesen Quellen; jede nennt Dauer (Minuten), ob sie ein Handy bzw.
Fenster braucht und welche Abfragen erlaubt sind. Das LLM kann keine Quelle hinzufügen (neue Quelle =
Mod zwischen Sitzungen).

| Quelle | Abfrage | Inhalt |
|---|---|---|
| `phone_status`, `network` | `status` | Akku, Netzlage (v1-Timeline) |
| `phone_messages` | `unread`/`all` | `data/phone_messages.json`, je Seed; Lebenszeichen ab Tag 2-3 mit Netz |
| `news` | `latest` | `data/news_feed.json` (Wetter-/Ticker-/Newsletter-Bots, #64) |
| `social` (#62/#64) | `feed` | Beiträge/Antworten/Bitten der Überlebenden (`survivors.py`) + verstummende Profile (`data/social_feed.json`) + ggf. ein News-Fragment; nur mit Internet (Netz-Timeline), sonst „keine Verbindung“; **nur Neues** wird ausgegeben, Bekanntes als „Nichts Neues seit HH:MM“ |
| `window_view` | `view` | `data/outside_view.json` nach Tag |
| `clock` | `now` | Uhrzeit, Tageslicht |
| `call` (#61) | Zielklasse | `data/call_outcomes.json` |

**`call`**: Ziele sind eine feste Klasse: `emergency`, `family:<Name>` (Namen aus `phone_messages.json`),
`work`, `friend`, `neighbour`, `number:<id>` (nur Nummern aus bereits gelesenen Nachrichten) und
`unknown`. Das LLM wählt nur aus `excerpt["contacts"]` oder `unknown`; ein erfundenes Ziel wird
statisch (Definition) bzw. beim Ausführen (unbekannte Nummer) abgelehnt. Der Sim-Kern wählt die erste
passende Regel der Zielklasse aus Mobilfunk-Timeline (`cellular`; unter 0,05 immer „Kein Netz.“), Tag
und Uhrzeit und zieht den Ausgang mit `Random(seed|call|ziel|Anrufnummer)`. Dauer (1-5 min) und
Akkuverbrauch (Online-Rate) buchen sich über `sim.phone_use`, nur mit Handy und Akku. Es gibt nie eine
lebende Antwort (`answered` ist immer false); Mailbox-Ansagen sind Datentext. Beispiel Tag 0 mit Netz:
Notruf: es klingelt ins Leere oder bricht nach langem Klingeln ab (keine Besetzt-/Warteschleifen-Ansage,
Datei `call_outcomes.json`); bei schwachem Netz „Netz nicht verfügbar“. `sources.lifesign_hook` ist der (derzeit leere) Platzhalter für spätere
Lebenszeichen (Funkschuld). Kanon-Aktion: `actions/call_number.json` (Parameter `ziel`); für Tests
ausblendbar (`hide_actions`), das LLM kann sie dann selbst als Definition vorschlagen.

## 4. Lebenszyklus canon / provisional

1. Planer findet eine passende Aktion (`excerpt["actions"]`) und nennt `action_id` + Argumente, oder
2. schlägt per Werkzeug `propose_action` eine neue Definition vor.
3. `parse_plan` validiert (`validate_definition`): Schema, unbekannte Wirkung, Grenzen, Erhaltung,
   Datenquellen. Ablehnung wird dem Spieler mit Grund gezeigt; `ClaudePlanner.repair` erlaubt einen
   Korrekturversuch mit den Ablehnungsgründen.
4. Bei Erfolg: sofort ausgeführt, in der Sitzung **eingefroren** (`ActionRegistry.freeze`, deep copy;
   gleicher Name mit anderem Inhalt bekommt eine neue id) und mit „(neu, vorläufig)“ angezeigt.
5. Eintrag in `proto/housesim/review/pending.jsonl` (gitignored): Vorschlag, auslösende Eingabe,
   Ergebnis, Seed, Sitzungsdatei. Identische Vorschläge werden zusammengezählt.
6. Mensch: `python -m proto.housesim.review list|show <id>|accept <id> [--as <id>]|reject <id>|edit <id>`.
   `accept` schreibt `actions/<id>.json` (herkunft canon) und gilt ab der **nächsten** Sitzung.
   `edit` öffnet den Editor und validiert erneut. Das Spiel liest die Liste nie.

### Lücken in der Review-Liste (#61)

Wünsche ohne passende Aktion/Wirkung meldet der Planer als `gaps` (`wish`, `why`, `missing`).
`missing` ist die Einordnung, was fehlt: `item` (Gegenstand/Typ), `source` (Datenquelle), `effect`
(Wirkungsart), `state` (Objektzustand) oder `unclear`; das LLM schlägt sie vor, sie ist nur Hinweis
(unbekannte Werte werden zu `unclear`). Jede Lücke landet zusätzlich in `review/pending.jsonl` als
`kind: gap` mit Wunsch, Begründung, auslösender Eingabe, Spielstand-Kontext (Zeit, Ort, Akku, Netz,
Bedürfnisse), Seed/Sitzung/Zug. Derselbe Wunsch (Normalisierung: Kleinschrift, ohne Satzzeichen) wird
nur gezählt (`uses`, die letzten 5 Eingaben bleiben). Das Spiel liest die Liste nie.

- `python -m proto.housesim.review list` zeigt „Aktionsvorschläge“ und „Lücken“ getrennt.
- `... review gap-issue <id>` gibt einen Markdown-Entwurf für ein GitHub-Issue **nur aus**; es wird
  nie `gh issue create` aufgerufen (Mensch entscheidet, ob daraus ein Issue wird).
- `accept`/`edit` gelten nur für Aktionsvorschläge; Lücken lassen sich `reject`en.
- Typischer Weg einer Lücke: Mensch liest die Liste, öffnet ein Issue, ein Mod ergänzt Quelle/Wirkung,
  danach genügt ein Kanon-JSON (z. B. `call_number` entstand so aus der Lücke „Notruf wählen“).

## 5. Determinismus, Replay

Alle Ausgänge/Risiken laufen über `sim.rng_act` (Seed `<seed>|act`), Iteration ist sortiert,
vorläufige Definitionen sind eingefroren. Das Sitzungslog enthält je Zug die akzeptierten Schritte
inklusive Definition; `python -m proto.housesim.replay <log>` bzw. `replay.replay()` führt sie ohne
LLM erneut aus und ergibt denselben Zustand.

## 6. Gesprächsqualität

- Gedächtnis: die Chronik (Abschnitt 8) ersetzt das frühere 5-Züge-Gedächtnis (`excerpt["chronicle"]`,
  `excerpt["refs"]`); Eingaben und Erzähltexte darin sind Daten (Injektionsabwehr wie bisher).
- Fragen an die Welt sind `kind=question` (Abschnitt 8), nicht mehr `observe`; freie Handlungen ohne
  Weltänderung -> `time` + `mood` (`sit_down`, `rest`, `cry`, `think`).
- `play.py`: „(neu, vorläufig)“ bei vorläufigen Aktionen, `/aktionen` listet alle bekannten.

## 7. Bekannte Grenzen

- Aktionen sind nur im Rahmen der Wirkungen ausdrückbar; Wünsche ohne passende Wirkung
  (z. B. „Funkgerät bauen“) bleiben Lücken (gaps), bis ein Mod eine Wirkung ergänzt.
- Teilweise ausgeführte *Aktionen* (Definitionen, Fehler mitten in der Kette) sind nicht atomar;
  Bedingungen vorab und Wirkungs-Validierung vor jedem Schritt halten das selten. Atomar sind seit
  #63 die *Executor-Ketten* aus automatischen Vorstufen + Hauptschritt (Abschnitt 9).
- Erzählung für vorläufige Aktionen ist generisch („<Name> (n min)“ + Fakten der Datenquellen).
- Das LLM wählt gelegentlich eine ähnlich klingende Kanon-Aktion statt einen Vorschlag zu machen
  (beobachtet: „Lage prüfen“ für „Handy checken“); die Wirkung bleibt ehrlich, passt aber ggf. nicht
  zum Wunsch. Der Prompt verlangt deshalb, dass eine Aktion das Gewünschte tatsächlich liefert.

## 8. Friedliche Welt, Chronik, Fragen (Issue #62)

Auslöser: erste echte Sitzung (Seed 42, 19 Züge). Entscheidung: **Die Welt ist friedlich** –
keine Feinde, kein PvP/PvE; Spannungen zwischen Menschen ja, Gewalt nie. Gefahren sind Hunger,
Durst, Kälte, Krankheit, Erschöpfung, Unfälle, Einsamkeit.

**Welt-Bibel** (`data/world_bible.md`, `bible.py`): verbindliche Grundlage für Übersetzer und
Erzähler, als eigener statischer System-Block mit Kennzeichnung „Ton und Regeln, keine Fakten“
(`cache_control` auf dem letzten statischen Block, Prompt-Caching). Sie legt Ton fest, nie Fakten.

**Sim-Kern friedlich**: `_encounter`, `STREET_RISK`, `NOISE_ENC_K`, `ENC_HP` und das Einbruchsrisiko
beim Schlafen sind entfernt. Lärm erhöht `sim.heard_by_survivors` (nur gezählt, in der Chronik als
Signal vermerkt, Hook für spätere Funkschuld/Begegnungen mit anderen Überlebenden – keine Begegnung
in diesem Issue). Verletzungen bleiben physikalisch (`force`/`risk injury`).

**Chronik** (`chronicle.py`): Fakten deterministisch aus dem Sim-Log (Bewegung, geöffnet/gefunden,
genommen, aufgebrochen, angerufen + Ausgang, Lücken, Zustandsstufen, Tagwechsel, Infrastruktur-
Ausfälle, Lärm) als Zeilen mit Zeitstempel; **Bezüge** (zuletzt genannte/besuchte Orte, Türen,
Behälter, Gegenstände mit aktuellem Zustand) lösen „die Tür“, „dort“, „das“ auf; die **letzten 4
Erzähltexte im Wortlaut**; bei Tagwechsel eine **Tageszusammenfassung** (deterministisch, ein
LLM darf sie nur umformulieren und wird per `guard_narration`/`guard_peace` geprüft; die Einzelzeilen
des Tages entfallen). `render(sim, budget_tokens)` kürzt die ältesten Einzelzeilen zuerst.
Übersetzer (`intent.interpret`) und Erzähler (`LLMNarrator.write`) bekommen **dieselbe** Chronik.

**Fragen statt Handlungen** (`ask.py`): der Übersetzer setzt `kind` = `question` | `action` |
`meta`, bei Fragen `question = {topic, target}` (`distance`, `can_do`, `inventory`, `seen`,
`network`, `time`, `status`, `where`, `history`, `other`) und `focus` (Bezugs-ID, nur aus dem
Zustandsauszug/Katalog akzeptiert). `parse_plan` verwirft bei Fragen/Meta alle Schritte, Lücken und
Vorschläge. Antworten kommen nur aus Sim-Daten (`Sim.options()`, `LOCKS`, Wegberechnung, Netz) und
Chronik; **keine Zeit, kein Zustand** (Tests vergleichen den Zustand vorher/nachher). „Kann ich X?“
nennt Möglichkeiten und Kosten und führt nichts aus; ohne Ziel wird der Bezug aus der Chronik
aufgelöst. Meta-Fragen („wird das notiert?“) beantwortet das Spiel selbst (Lücken-Status).
Rückfragen vor folgenreichen Aktionen nennen das konkrete Ziel („Kellertür im Flur aufbrechen –
laut, ca. 15 min, ohne Werkzeug“); ein leerer Plan führt nie zu „Nichts geschieht“, sondern zu einer
Rückfrage. Abgelehnte Vorschläge zeigen keinen technischen Grund mehr (der steht im Log).

**Erzähler-Guard**: neben Katalog-Gegenständen/Zahlen verwirft `guard_peace` angedeutete Bedrohung
(„nicht allein“, „etwas lauert“ …), sofern die Fakten sie nicht selbst enthalten (dann gewinnt die
Vorlage).

**Review-Liste**: `ReviewList` schreibt unter pytest ohne expliziten Pfad in ein Wegwerfverzeichnis
(Tests können die echte `review/pending.jsonl` nicht mehr anfassen); IDs sind `max+1`.


## 9. Außenraum, mein Haus, Voraussetzungen (Issue #63)

Auslöser: zweite Spielsitzung (Seed 42). Teil 0 sind die dort gefundenen Fehler, jeder mit
Regressionstest (`tests/test_outdoor_proto.py`).

**Teil 0 – Fehler.**
1. *Auszug vs. `options()`*: ein Behälter galt als „unbekannt“, sobald **irgendeine** Kante in den
   Raum verschlossen war (Flur wegen der Kellertür). Jetzt gibt es **eine** Quelle,
   `Sim.known_containers(node)`, die Zustandsauszug und `options()` gemeinsam nutzen (eigenes Haus,
   besuchte Orte und Läden immer; fremde Häuser erst von innen).
2./3. *Ziel + Aufbrechen*: Schlösser hängen nur noch an der Tür-Kante (Eingangsbereich ↔ Innen),
   `force` geht nur dort. Der Executor ordnet „zum Supermarkt und die Tür aufbrechen“ als
   hingehen → aufbrechen → eintreten (`_walk` bleibt vor der Tür stehen, wenn ein späterer
   Schritt das Schloss behandelt); ohne solchen Schritt endet der Weg vor der Tür mit der
   Ablehnung „verschlossen“. Aufbrechen aus der Ferne ist unmöglich.
4. *Abgeschnittene Erzählung*: `LLMNarrator._ask` prüft `stop_reason == max_tokens` und die
   Satzzeichen-Endung (`play.is_complete`); `max_tokens` von 300 auf 800 (Erzählung) bzw. 500
   (Tageszusammenfassung), `effort: low`. Unvollständig = Vorlage (gilt auch für Antworten).
5. *Fragen*: ein LLM-Aufruf (`LLMNarrator.answer`) bekommt Chronik (ohne IDs) + die
   deterministischen Sim-Daten-Zeilen als Fakten und die Frage als Daten-Block; derselbe Guard wie
   bei der Erzählung (keine neuen Zahlen/Gegenstände, keine Bedrohung). Ohne LLM/bei Verwurf:
   Sim-Daten-Zeilen, der Rückblick ohne Zeitstempel-Klammern (`ask.history_lines`).
6. *Doppelte Namen*: `World.finalize_names` benennt gleichnamige Behälter je Raum eindeutig
   (links/rechts bzw. hinten/vorne nach Position, sonst „Nr. n“; Keller-Regale haben eigene Namen).
7. *Interne IDs*: Anzeigenamen in allen Sim-Gründen/Optionen; `names.scrub` ersetzt als letzte
   Verteidigung jede ID-artige Kennung vor der Ausgabe (`Game.say`); die Chronik für den Erzähler
   enthält keine IDs mehr (`render(ids=False)`).
8. *Eigenes Haus*: Ohne verlorenen Schlüssel hängt der Kellerschlüssel am Schlüsselbund; sonst
   kennt die Figur den Ort (`Sim.home_knowledge`, im Auszug als `home_knowledge`) und der Executor
   holt ihn selbst (hingehen, durchsuchen, nehmen, aufschließen).

**Teil 1 – Außengraph** (`world.py`, Entfernungen = A*-Weglänge auf dem 800×800-Raster, Meter an
jeder Kante, Minuten = Meter / 83 m/min). Knoten (`kind=outdoor`): „Vor dem Haus“ (`outside`),
Einfahrt (`home_drive`, falls das Grundstück eine hat), Garten, „Straße vor …“ je Grundstück,
je Nachbar/Laden „Eingang …“, Garten bzw. Parkplatz („Parkplatz Supermarkt“); die Straßen
verbinden sich über einen Spannbaum plus je Straße die zwei nächsten. Innenräume (`n1`, `n2`,
`super`, `pharm`) bleiben grobe Knoten, Läden mit bekannten Regalen. Die Tür liegt auf der
Kante Eingang ↔ Innen (Garage: Einfahrt/Vor dem Haus ↔ Garage, Keller: Flur ↔ Keller). Der
Zufallsstrom der Welt ist unverändert (gleiche Schlösser/Schlüsselorte wie vorher). Fragen
(„wie weit ist der Supermarkt“) und `observe` nennen Meter und Minuten, der Auszug liefert `places`.
Einkaufswagen (`shopping_cart`, Stellplatz am Supermarkt-Eingang): Kapazität nur draußen/auf ebenem
Boden, er passt nicht ins Haus (`Node.cart_ok`).

**Teil 2 – Mein Haus.** Katalog erweitert (Zange, Arbeitshandschuhe, Erste-Hilfe-Set, Feuerzeug,
Decke, Bettlaken, Einkaufswagen) und an die bestehenden Loot-Tabellen angehängt (Lazy-Erzeugung,
deterministisch). *Festlegungen* (Spielerwissen, wie v1 #54) per `declare(item, qty, container)`:
das LLM beurteilt nur Plausibilität und schlägt Gegenstand/Menge/Ort aus `declarable` vor,
`Sim.declare` klemmt (nur Katalog `DECLARABLE`, nur eigenes Haus samt Keller/Garage, Klasse passend
zum Behälter, Menge je Festlegung, Budget 10 Stück / 12 kg / ein starkes Werkzeug / Heilwert 0,6,
keine Lebensmittel, keine Waffen) und bucht als Quelle `player_declared` (sofort, sonst beim ersten
Öffnen). Die Endbilanz listet sie, `Sim.summary()["declared"]` auch. Abgelehnte/fehlende
Gegenstände nennen Kandidaten aus Sim-Daten (`execute.where_hint`: gesehen wo? sonst bekannte,
noch nicht durchsuchte Behälter, die laut Loot-Tabelle den Gegenstand führen können). Anziehen
(`wear`) verschiebt den Gegenstand an den Körper; Arbeitshandschuhe halbieren das
Verletzungsrisiko beim Aufbrechen.

**Teil 3 – Voraussetzungen und Atomarität** (`execute.py`). Automatisch (harmlos): hingehen,
Behälter hier durchsuchen, bis der Gegenstand sichtbar ist (nur passende Behälter, max. 8), zum
nächsten bekannten Behälter gehen, der ihn führen kann (≤ 6 min, nur über offene Wege oder mit dem
eigenen Schlüssel; zuerst dorthin, wo eine Festlegung liegt), mit vorhandenem/bekanntem Schlüssel
aufschließen, vor dem Aufbrechen zur Tür gehen. **Nie automatisch**: Aufbrechen (bleibt ein
Schritt des Spielers mit Rückfrage und konkretem Ziel). Eine Kette aus automatischen Vorstufen und
Hauptschritt ist atomar: `Sim.snapshot()`/`restore()` sichern den gesamten veränderlichen Zustand
(inkl. Zufallsströme); scheitert der Hauptschritt, nachdem eine Vorstufe etwas gebucht hat, wird
zurückgerollt und als **eine** Ablehnung gemeldet („Es ist nichts passiert …“). Reine Wege
(`move`) und explizite Mehrschritt-Pläne des LLM sind nicht atomar (der Weg zur Tür bleibt
gegangen); `sim.audit()` läuft nach jedem Zug. Mehrere Ablehnungen eines Zuges erscheinen als eine
Zeile (`play.problems`).

## 10. Überlebende im Netz (Issue #64)

**Prämisse (Welt-Bibel, verbindlich):** Fast alle Menschen starben nahezu gleichzeitig innerhalb
etwa einer Stunde, bei der Spielfigur mitten in der Nacht (~03:00; Spielbeginn 07:00). Vorher war
alles normal. Deshalb gibt es im Proto **keine** Vorab-Krisen: keine Behördenmeldungen, keine
leeren Supermärkte, keine überlasteten Netze, keine Notruf-Warteschleife. Daten:

- `phone_messages.json`: Alltag bis zur Nacht (Gute-Nacht-Grüße, Pläne, Fotos, Arbeit), dann Stille;
  „Signale“ sind nur automatische Systemmeldungen (Paketdienst, Zahnarzt-Erinnerung, Anbieter).
- `social_feed.json` (`ambient`, Zeit `t_h` relativ zum Spielbeginn): Nachbarschaftsforum bis zur
  Nacht (unbeantwortete Fragen), verwirrte letzte Beiträge aus anderen Zeitzonen in der einen
  Stunde („Weltweit-Feed“), danach geplante Beiträge („Automatisch“); verstummende Profile.
- `news_feed.json` (ersetzt die v1-Fragmente im Proto): Wetter-/Verkehrs-/Ticker-/Newsletter-Bots
  und deren Stille (Ticker bricht ab, Börse bewegt sich nicht mehr).
- `call_outcomes.json`: Notruf klingelt ins Leere / bricht nach langem Klingeln ab; keine Ansagen
  über Auslastung, keine Warteschleife. Netze sind leer und schnell.
- `outside_view.json`: Auto an grüner Ampel, ein erleuchtetes Fenster, Rasensprenger; keine Menschen.
- Datentest `test_no_pre_event_crisis_content_anywhere` prüft diese Dateien auf Krisenvokabular.

**Realismus der Überlebenden (~1 von 81.000):** `survivors.roster(seed)` zieht per Dichtemodell
(`survivors.json › dichte`): je Entfernungsring Poisson-verteilte Bewohner (0–1 km: 0,001 ≈
Straße, praktisch nie; 1–10 km: 0,35; 10–25 km: 4,5; 25–50 km: 15; 50–60 km: 4 → ~20 bei 50 km),
Entfernung flächengleich, davon nur 20–40 % online (je Seed), davon schreiben 40 % öffentlich.
Nur Online-Menschen kommen vor, höchstens 12 (Aktions-Enum s1..s12). Sie schreiben nur in
Regional-/überregionalen Kanälen („Regionalforum“ ≤ 25 km, „Überregionaler Feed (#WerLebtNoch)“),
mit Entfernung, Richtung und fiktivem Ortsnamen („Ingrid M. (71 km Richtung Nordosten, Lindenau)“).
Nie aus der Nachbarschaft; das Nachbarschaftsforum bleibt stumm.

**Entscheidung Anker:** Es gibt immer einen Anker `s1` (30–80 km entfernt, offen/einsam, `resp ≥ 0,75`,
online bis mind. Tag 3,8, erster Beitrag in den ersten ~7 h), der sicher auf ein Lebenszeichen/eine
Suche antwortet — damit das Spiel nicht tot ist, aber weit weg. Der Rest ist Statistik: typisch 1–3
Antworten auf einen ersten Beitrag, nach 30–330 min (Erreichbarkeit `resp`).

```
Seed ──> roster(seed): Dichtemodell (Poisson je Ring) + Anker      -- Sim-Kern, deterministisch
          ├─> survivor_posts(seed): feste Beitraege + Beitraege der schreibenden Ueberlebenden
Spieler ──> post_social(kind) / reply_social(sid, antwort)           -- Sim-Kern schreibt my_posts / my_answers
          └─> simulate(seed, my_posts, my_answers) -> Antworten, Folgenachrichten, Bitten  (REINE Funktion)
Feed lesen (info social) -> Neues ausfuehrlich, Bekanntes kurz; Wortlaut in sim.reads (Chronik/Fragen)
```

- **Wer/wann/ob:** Archetypen `offen`, `aengstlich`, `misstrauisch`, `einsam` legen Wertebereiche
  fest (Vertrauen, Angst, Erreichbarkeit `resp`). Texte stammen aus `survivors.json`.
- **Beiträge des Spielers:** Aktion `post_social`, `inhalt` = `lebenszeichen` | `suche` |
  `hilfe_angebot` | `frage_lage`. Vorlagentext, kein Freitext.
- **Antworten:** Wahrscheinlichkeit `0,04 + 0,25·resp·(0,5+0,5·trust)` (+0,05 bei Lebenszeichen/
  Suche; Anker sicher), Verzögerung `30 + 300·(1−resp)` Minuten (±40 %), geseedet je (Person,
  Beitrag); nur wenn die Person dann senden kann (Internet-Timeline, eigener Strom).
- **Bitte mit Frist:** `erst` an der ersten Antwort, `nach_kontakt` (ängstlich/misstrauisch) erst an
  der Folgenachricht nach deiner ersten Antwort. Arten: `melden`, `auskunft` (echter Stand von
  Strom/Wasser), `treffen` (grundsätzlich bereit, sich in der Mitte zu treffen). Frist = 4–12 h.
  **Höchstens 2 Bitten gleichzeitig offen** (`MAX_OPEN_REQUESTS`, nach Frist, nicht nach Antwort).
- **Stand einer Bitte** (`request_status`): `offen` → `erfuellt` (melden: zusagen/auskunft; auskunft:
  auskunft; vor der Frist), `zugesagt` (treffen: zusagen), `abgelehnt`, `verfallen` (Nachtrag).
- **Lesen:** neue Antworten/Bitten immer, Beiträge höchstens 5 je Blick (neueste zuerst), Rest als
  „weitere“; Gelesenes in `sim.social_seen`; ohne Neues „Nichts Neues seit HH:MM Uhr.“
  `phone_status` meldet ungelesene Forum-Aktivität.
- **Gedächtnis:** `sim.reads` (Wortlaut), Chronik-Block „Bereits gelesen“ + „Offene Bitten“, Fragethema
  `read` („was schreibt der Wetterdienst?“, „was wollte Ingrid?“) ohne Zeit (`ask._read`).
- **Planer:** `excerpt["social"]["kontakte"]` nennt nur schon gelesene Überlebende (ziel s1..s12, km,
  Richtung, Ort, ggf. Bitte). Erfundene Ziele scheitern (Enum bzw. „noch nichts gelesen“).
- **Bewusst offen:** keine Begegnung vor Ort (`treffen` bleibt `zugesagt`; bräuchte Karte/Wege über
  Dutzende km), kein Freitext im Beitrag, Vertrauen wächst nicht über die Sitzung.

### 10a. Nachrichten gehören dem Spieler (Nachtrag #64, Welt-Bibel)

- **Freier Text:** `post_social`/`reply_social` tragen den Text des Spielers (`message.text`).
  Der Planer extrahiert ihn aus der Eingabe und füllt ein festes Schema; gepostet wird der Wortlaut
  oder – auf Wunsch – eine Übersetzung. `normalize_message` prüft den Text gegen die Eingabe
  (`guard_message`): keine neuen Zahlen, keine neue Behauptungsgruppe (Vorräte, Gesundheit, Wasser,
  Strom, Medizin, Fahrzeug, Familie, Platz, Waffen – zweisprachig), nicht auffällig länger. Bei
  Verdacht wird **der Wortlaut des Spielers** unverändert gepostet (`wortlaut`, Hinweis in der Antwort).
  Erlaubter Fakt aus dem Spielstand: der fiktive eigene Ortsname (`social.eigener_ort`), nur wenn der
  Spieler seinen Ort verlangt. Die 4 festen Vorlagen (`spieler_posts`) sind nur Rückfall des
  Stub-Planers ohne Text (`vorlage`).
- **Merkmale** (LLM schlägt vor, Sim validiert gegen feste Wertemengen): `language` de/en/other,
  `channels` (nachbarschaft, regional, ueberregional, international oder „alle“), `ort`
  keiner/vage/stadt/genau („genau“ nur mit Adresse im Text), `bietet_hilfe`, `bittet_hilfe`,
  `schlaegt_treffen`, `schlaegt_gruppe`, `ton`.
- **Kanäle und Reichweite** (`survivors._reach`): Nachbarschaft 0 (stumm); regional: ≤ 25 km 1,0,
  weiter 0,3; überregional: ≤ 25 km 0,8, weiter 1,0; international: Ausländer 1,0, Inländer 0,4;
  Ausländer sehen nur „international“. Mehrere Kanäle: Maximum. **Sprache** (`_lang_factor`): Inländer
  de 1,0 / en 0,8 (≥ 65 Jahre ×0,5) / sonst 0,3; Ausländer en 1,0 / de 0,12 / sonst 0,3.
  Antwortwahrscheinlichkeit = Grundwert × Reichweite × Sprache × Merkmalsfaktor (Misstrauische reagieren
  auf „genau“ ×0,6, „stadt“ ×0,85; Hilfsangebot ×1,15). Der Anker antwortet sicher, wenn Reichweite ×
  Sprache ≥ 0,7.
- **Absichten** (`_intent`, Sim-Kern): Gruppenvorschlag → `gruppe_ja` (45 %) / `gruppe_schon` („wir sind
  schon zu zweit“, 25 %); Ort stadt/genau bei Offenen/Einsamen ≤ 60 km → `kommt` (35 %: „ich mache mich
  auf den Weg“, erzeugt eine Bitte `treffen`); Ausländer → `unterstuetzung`/`gruppe_ja`. Jede Antwort
  beginnt mit einem Bezugssatz aus den Merkmalen („Deinen Vorschlag, eine Gruppe zu gründen, finde ich
  gut.“) – Vorlagen, nie ein Zitat des Spielertexts.
- **International:** Aus der weltweiten Überlebensrate (`survivors.json › international`: Poisson λ 1,8,
  höchstens 3, 60 % online, ids i1..i3), 2.000–18.000 km entfernt, andere Zeitzonen, Englisch, nur
  Zuspruch/Information, nie eine Bitte, nie „ich komme“.
- **Einstieg/Entdeckung:** Der Einleitungstext nennt keine Toten. `sim.discovered` hält, was die Figur
  weiß; `Sim.discover(nodes)` (Aufruf in `play.discover` nach körperlichem Handeln: Räume betreten,
  ansehen, nehmen, warten – nicht nach reinen Handy-Aktionen) entdeckt Tote im Raum bzw. im Nachbarhaus.
  Erzählung zurückhaltend, Chronik-Zeile „entdeckte …“ und Block „Wissen: …“. Nicht entdeckte
  Leichen stehen nicht im Planer-Auszug; `guard_knowledge` verwirft Erzähltexte mit Toten ohne
  Entdeckung in Fakten/Chronik.
- **Erzählung eigener Nachrichten:** nie durch das LLM, immer die Vorlage: „Du schreibst [auf Englisch]
  in <Kanäle>: „<Wortlaut>“ / Bisher hat niemand geantwortet.“


## Leichen (#69)

Verwesung, Geruch und Gesundheitsrisiken liegen im Sim-Kern (`bodies.py`, Temperatur in
`climate.py`). Neue Wirkungen: `carry_body(object, to=garten|nebenan)` und `bury_body(object)`;
neue Kanon-Aktionen `carry_corpse`, `bury_corpse`, `ventilate`. Verwesung läuft über
Temperatur-Tage (ADD); Hook für die Profil-Kraft: `sim.strength` (1.0 = Durchschnitt).


## Haustiere (#70)

Das Virus befällt nur Menschen: Tiere leben, sind aber in Häusern eingesperrt. Logik in
`pets.py` (Zustand `sim.pets["pet:N"]`), Kernfunktionen `sim.feed_pet/water_pet/free_pet/
take_pet/stroke_pet`. Neue Wirkungen `feed_pet(pet, portions)`, `water_pet`, `free_pet`,
`take_pet`, `stroke_pet`; Kanon-Aktionen mit denselben Namen. Objektklasse `pet` (`objekt_im_raum`,
Parameter `klasse: pet`); `set_state` auf Tiere ist nicht erlaubt (leere Zustandsmenge).

- **Eigene Tiere** (`profile.pets`): Hund wartet vor dem Schlafzimmer und folgt bei der Begegnung,
  Katze versteckt sich in einem Wohnraum und bleibt im Haus, Kleintier im Käfig im Wohnzimmer.
  Tierfutter (`pet_food`) liegt als Vormerkung (Ledger-Quelle `profile`) in Küche/Keller.
- **Nachbartiere:** je Haus (n1, n2) per Seed 20 % Hund, 25 % Katze, 5 % Kleintier, eingesperrt.
- **Überleben ohne Hilfe** (deterministisch je Seed/Tier): ohne Wasserzugang 3-5 Tage (Kleintier im
  Käfig 4-8); mit Wasserquelle (Napf/Toilette, 75-85 %) entfällt der Durst, dann entscheidet das
  Futter: etwa 1-3 Wochen. Futter: normaler Verbrauch bis `FLOOR` 0,3, danach langsames Hungern.
- **Bellen:** nur eingesperrter lebender Hund; hörbar auf Straße/Nachbargrundstücken (Zone
  home/n1/n2) oder bei offenem Fenster, Lautstärke folgt dem Zustand (3 Stufen, dann still);
  Ende bei Tod oder Rettung. Katzen leise, am Fenster sichtbar. Hinweise über `pets.state_facts`
  (play.py), Wissen über `pets.knowledge_line` (Chronik).
- **Retten:** Haus betreten (Schloss/Tür wie gehabt), `free_pet` (Hund folgt, Katze bleibt frei im
  Haus) bzw. `take_pet` (Kleintier, braucht 1,5 kg freie Traglast).
- **Vorräte:** Füttern/Tränken buchen als Senke `("pet", item)` (Tierfutter, bei Hund/Katze auch
  Konserven; Wasser vom Hahn oder aus einer Flasche mit Leerflaschen-Nebenprodukt).
- **Stimmung** (über `sim.mood`, wie `bodies.py`): Tier bei dir +0,025/h je gesundem Tier (max 2),
  Retten +0,12, Streicheln +0,06 (2 h Pause); gestorbenes bekanntes Tier -0,20, eigenes -0,30,
  unbekannt tot aufgefunden -0,10.
- **Integration #68/#69:** `sim.strength` kommt aus `profile.body["tragkraft_kg"] / 15` (ohne Profil
  1,0). `sim.known_members()` hält begrabene Familienmitglieder für die Chronik "bekannt".


## Objekt-Datenbank im Sim-Kern (#74)

Die DB `tools/objdb/runs/full/objects.json` (~9.700 Alltagsobjekte, Schema `tools/objdb/build_schema.py`)
ist **Kanon-Daten**: Sie wird versioniert gelesen und nur über Sim-Kern-Funktionen genutzt
(Eisernes Prinzip). Das LLM sieht nie die ganze DB, nur Kandidatenlisten.

- **Lader** `proto/housesim/catalog.py`: prüft jeden Eintrag mit den harten Regeln aus
  `tools/objdb/validate.py` (Dichte, Energiedichte, Brenner, 0-Maße ...) plus Kanon (Elterntyp, Verb,
  Ort, Material), reservierter ID (`tap_water*`) und Pflichtfeldern. Fehlerhafte Einträge werden
  **ausgeschlossen und protokolliert** (`Catalog.excluded`, Logger `housesim.catalog`), nie korrigiert.
  Stand: 9.666 geladen, 31 ausgeschlossen (15 Dichte, 7 Energiedichte, 3 Brenner ohne Verbrauch,
  2 reservierte ID, 4 ungültige ID). Kompakter Index als Pickle in `proto/housesim/.cache/`
  (selbst-ignorierend, gültig solange Größe/mtime der Quelldatei und `LOADER_VERSION` gleich sind);
  Laden mit Cache ~0,1 s. Indizes: `recs` (id), `by_parent`, `by_loc`, `by_verb`.
- **Altkatalog**: die 71 Items aus `items.py` behalten IDs und Spielwerte. `catalog.LEGACY_MAP` ordnet
  jedem einen DB-Eintrag zu (oder `None`: Schlüssel, Geld, Zeitung ...); Fähigkeiten kommen von dort
  (`items.verbs(name)`), Masse/Heilwert/Kraft bleiben die handgepflegten (Balance, Regression).
  Zugeordnete DB-Einträge werden **nicht zusätzlich gezogen** (der Grundstock deckt sie ab).
- **Abgeleitete Spielwerte** (`catalog.derive_game`, geliefert von `items.info`): `food` -> `kcal`,
  `water`, `hl` (= Haltbarkeit/2, ab 730 Tagen haltbar), `cook`; `medicine` -> `heal` (aus
  `heal_wound/treat_illness/relieve_pain/disinfect`); `pry` -> `force = 3 x pry` (nur tragbare,
  steife Werkzeuge 0,25-25 kg); `dig` ab 0,6; `cover` ab 0,5 (Textil/Leder/Plastik, Kante >= 0,5 m,
  <= 6 kg); `contain_liquid` (dicht, 0,9-2,5 l, kein Nahrungsmittel) -> Gefäß; `carry_items` -> `cap`
  (0,3 kg je Liter); Akku/Brennstoff -> Zustandsvariable `charge`/`fuel_level`/`fill_level`
  (0..1, Stack-Feld `state`, wird beim Nehmen mitkopiert, Bilanz prüft den Bereich).
- **Behälterinhalte** (`Sim._generate`): feste Loot-Tabellen bleiben der Grundstock; die DB ergänzt
  aus `found_in`. Behälter(tag, zone) -> Ort (`catalog.SLOTS`): Küchenschrank/Arbeitsplatte ->
  `home_kitchen`, Kühlschrank (nur Kühlware), Badschrank -> `home_bathroom`, Kleider-/Nachttisch ->
  `home_bedroom`, Wohnzimmerregal/TV/Flur -> `home_living`, Keller -> `home_cellar`, Werkzeugkasten/
  -truhe/Werkbank/Garagenregal -> `home_garage`, Supermarktregale/Kühltheke/Lager -> `supermarket`,
  Apotheke -> `pharmacy` (nur Medizin/Hygiene). Je (Seed, Zone, Ort) wird EINMAL gezogen
  (`count_per_location` als Erwartungswert: floor + Bruchteil-Wahrscheinlichkeit), jedes Objekt in
  genau einen passenden Behälter gewichtet verteilt; Seed-deterministisch (`random.Random` aus
  Seed|Zone|Ort). Spielbarkeit: Höchstzahl Stapel je Ort (70 Haus, 240 Supermarkt, 90 Apotheke; es
  bleiben die spielrelevantesten nach Verb-Gewicht), `DENSITY` für Läden (0,02/0,03) und
  **Bilanz-Obergrenzen** für Nahrung/Wasser/Heilwert aus der DB (`RESOURCE_CAPS`; ungedeckelt lägen
  ~30 Tage Essen im Haus). Wasserkocher liegt in ~80 % der Küchen (DB: 0,8). Gebucht als Quelle
  `("catalog", item)`; `where_hint` kennt DB-Fundorte (`catalog.may_hold`, nur Hinweis).
- **Schalter „nur alt“**: `items.LEGACY_ONLY` (Umgebung `HOUSESIM_LEGACY_ONLY=1`, CLI
  `--legacy-only`), je Sim `Sim(..., legacy_only=True/False)`. Tests setzen ihn in `conftest.py`;
  Bots (`runner.run`) laufen standardmäßig nur alt (`python -m proto.housesim --catalog` schaltet
  die DB zu). Das Sitzungslog trägt `catalog: true/false`, `replay` stellt es wieder her (alte Logs
  ohne Feld = nur alt).
- **Aktionen über Fähigkeiten** (statt fester Gegenstände; Wirkung skaliert mit der Stärke):
  - *Tür aufbrechen* (`sim.force`, `best_tool`, Interaktionsoption): jedes Item mit `force >=`
    Schloss-Schwierigkeit, d. h. `pry >= Schwierigkeit/3` (Keller 0,33, Garage 0,5, Nachbarn 0,67,
    Apotheke 1,0). Hinweistext: „Hebelwerkzeug ab Stärke 0,5“.
  - *Begraben* (`bodies.bury`, `bury_corpse.json`): `dig >= 0,6`; Dauer x `clamp(0,7/dig, 0,7..1,5)`
    innerhalb der 2-4-h-Grenzen (Spaten schneller als Hacke).
  - *Zudecken* (`cover_corpse`, `set_state zugedeckt`): `cover >= 0,5`.
  - *Wasserholen* (`fill_water`, `sim.take("tap_water")`): `contain_liquid >= 0,6` (leere Flasche
    zuerst); jedes Gefäß wird 1:1 zu einer Flasche Leitungswasser (Senke `converted`).
  Neue Bedingungs-Affordances: `dig`, `contain_liquid` (zu `force/stove/cover`).
- **Übersetzer/Erzähler**: Namen aus `name_de` (`names.de`, auch `scrub`); `state_excerpt` liefert
  nur Inventar + Sichtbares, DB-Items mit den stärksten Verben, nie die ganze DB
  (`catalog.candidates`). `transform`-Ausgaben bleiben auf den Altkatalog beschränkt (kein Crafting).
- **Ledger**: jede DB-Stückzahl läuft durch `Sim._generate` (Quelle `catalog`) und die bestehende
  Bilanz (`audit`: Bestand == Quellen - Senken je Item); `audit` prüft zusätzlich `state` in 0..1.
Tests: `tests/test_catalog_proto.py`.
