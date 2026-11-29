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
| `travel / open / breach / consume / sleep` | bilden die Grundbausteine ab | der Sim-Kern prüft selbst |

Neue Wirkungs-*Arten* sind ein Mod zwischen Sitzungen (Code in `effects.py`), nie ein
Laufzeit-Vorschlag.

## 2. Aktions-Definition (JSON, `proto/housesim/actions/`)

Felder: `id`, `name`, `beschreibung`, `version`, `herkunft` (`canon`|`provisional`), `params`,
`bedingungen`, `kosten` (nur time/drain), `wirkungen`, `ausgaenge` (+ `modifikatoren`),
optional `erzaehlung` (nur Kanon). Parameterwerte sind Literale oder `"$name"` (Verweis auf einen
deklarierten Parameter; dessen min/max muss in die Grenzen der Wirkung passen). Kein Code, keine
Ausdrücke. Parameter-Typen: `int`, `num`, `enum`, `item` (Besitz + optionale Affordance), `object`
(`door|corpse|window`, muss hier sein). Bedingungsarten: `hat_item`, `hat_affordance`,
`objekt_im_raum`, `ressource`, `zustand`, `ort`. Statische Gesamtgrenzen: <= 12 Wirkungen,
<= 4 Ausgänge, <= 240 min Schlimmstfall.

Ausführung (`actions.run_action`): Parameter binden, Bedingungen prüfen, Kosten buchen, Wirkungen
anwenden, Ausgang mit dem geseedeten `sim.rng_act` ziehen (Modifikatoren verschieben Gewichte nach
Affordance-Stärke im Gepäck). Scheitert eine Wirkung, endet die Aktion (`rejected`, bzw. `partial`,
wenn schon etwas gebucht war); `sim.audit()` läuft immer danach.

Kanon (14): Handy checken, Soziale Medien ansehen (#62), Handy laden, Tür verbarrikadieren, Barrikade wegräumen, Leiche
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
aus `app/data/news_fragments.json` (Auswahl wie `online.pick_news`); neu `data/phone_messages.json`
(je Seed eine Variante je Kategorie Familie/Gruppe/Arbeit; ab Tag 2-3 mit Netz ein Lebenszeichen)
und `data/outside_view.json` (Fensterblick). `app/` ist unverändert (nur lesend importiert).

### Datenquellen (`sources.SOURCES`)

`info(source, query)` liest nur aus diesen Quellen; jede nennt Dauer (Minuten), ob sie ein Handy bzw.
Fenster braucht und welche Abfragen erlaubt sind. Das LLM kann keine Quelle hinzufügen (neue Quelle =
Mod zwischen Sitzungen).

| Quelle | Abfrage | Inhalt |
|---|---|---|
| `phone_status`, `network` | `status` | Akku, Netzlage (v1-Timeline) |
| `phone_messages` | `unread`/`all` | `data/phone_messages.json`, je Seed; Lebenszeichen ab Tag 2-3 mit Netz |
| `news` | `latest` | v1-Fragmente (`app/data/news_fragments.json`) |
| `social` (#62) | `feed` | `data/social_feed.json`: Nachbarschaftsforum + verstummende Profile + ggf. ein News-Fragment; Auswahl je Seed/Tag, nur mit Internet (Netz-Timeline), sonst „keine Verbindung“ |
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
Bandansage wegen Überlastung / Warteschleife / Abbruch, danach zunehmend Freizeichen ohne Antwort oder
„Netz nicht verfügbar“. `sources.lifesign_hook` ist der (derzeit leere) Platzhalter für spätere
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
