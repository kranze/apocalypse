# Haus-Bot-Test – Ergebnis (Issue #57)

Frage: Erzeugt ein Haus aus dem Generator (#55/#56) **echte Abwägungen**, oder ist
„alles durchsuchen, dann warten“ immer die beste Linie?

Reproduzieren: `python -m proto.housesim --seeds 20` (Seeds 1–20, ca. 30 s; `-v` zeigt je Lauf
eine Zeile mit Todesursache und Entscheidungs-Erklärung). Code: `proto/housesim/`.

## Aufbau (kurz)

- **Welt als Graph**: Räume des Starthauses (aus `proto.worldgen`, Seed) sind Knoten, Türen
  Kanten (Gehzeit aus Weglänge Raummitte–Tür–Raummitte bei 83 m/min, v1). Dazu Keller
  (immer, abgeschlossen), Garage (in ca. 60 % der Seeds, abgeschlossen), 2 Nachbarhäuser,
  Supermarkt, Apotheke als grobe Knoten. Reisezeit zwischen den Außenknoten = A*-Weglänge auf
  dem echten 800×800-Raster mit 2×2-Figur (`proto.worldgen.nav`). Behälter und ihre
  Loot-Tags kommen aus dem Generator; Inhalte entstehen **lazy beim ersten Öffnen**
  (`Random(seed|container-id)`), Verfall wird bis zu diesem Zeitpunkt angewendet.
- **Grundbausteine** (einzige Zustandsänderer): `move, open, take, drop, force, consume, wait,
  sleep`, je mit Ergebnis, Zeitkosten und Ablehnungsgrund; `options(state)` listet sie mit
  vorhergesagten Kosten/Folgen. Nach **jeder** Aktion läuft `audit()` (Bestand == Quellen −
  Senken je Gegenstand; Quellen: `lazy`, `tap`, `byproduct`; Senken: `consumed`, `spoiled`,
  `converted`).
- **Bots** (≥ 5, nur Grundbausteine): `open_all_then_wait`, `kitchen_and_cellar_then_shop`,
  `force_garage_for_tools`, `cautious_no_force`, `early_supermarket_run`, `hoarder_everything`,
  `planner_balanced`. Alle teilen eine kleine Autopilot-Routine (essen/trinken/schlafen bei
  Bedarf); unterschiedlich ist, **was sie beschaffen und riskieren**.

## Ergebnis (20 Seeds, Woche = 7 Tage)

| Strategie | überlebt 7 d | Ø Tage | Ø Reserve (Tage) | Ø geöffnet | Ø aktive Min. | Ø Lärm | Haupt-Todesursache |
|---|---|---|---|---|---|---|---|
| open_all_then_wait | 0/20 | 4,56 | 0,02 | 9,4 | 41 | 0,0 | Durst 10, Hunger 10 |
| kitchen_and_cellar_then_shop | 16/20 | 6,90 | 0,47 | 30,9 | 197 | 6,8 | Hunger 3, Durst 1 |
| force_garage_for_tools | 14/20 | 6,87 | 0,73 | 46,2 | 275 | 13,8 | Durst 3, Hunger 3 |
| cautious_no_force | 9/20 | 6,21 | 0,61 | 28,0 | 131 | 0,0 | Hunger 8, Durst 3 |
| early_supermarket_run | 6/20 | 6,16 | 0,01 | 26,9 | 170 | 9,0 | Durst 14 |
| hoarder_everything | 7/20 | 6,05 | 0,36 | 30,9 | 200 | 7,3 | Hunger 7, Durst 6 |
| planner_balanced | 18/20 | 6,98 | 1,14 | 38,8 | 229 | 6,5 | Durst 1, Hunger 1 |

„aktive Min.“ = Gehen + Suchen + Aufbrechen/Füllen (ohne Warten/Schlafen). Bestwert je Seed
(Score = Überlebenstage, dann Reserve, dann HP; Gleichstand zählt für alle):
planner_balanced 14/20, kitchen_and_cellar_then_shop 8/20, cautious_no_force 7/20,
early_supermarket_run 4/20, force_garage_for_tools 4/20, hoarder_everything 3/20,
open_all_then_wait 0/20. Alleiniger Sieger auf 11/20 Seeds.

## Gate

**Formal bestanden**: keine Strategie ist auf jeder Seed ≥ allen anderen (dominierend:
keine), und die passive Linie `open_all_then_wait` ist **nie** gut – sie stirbt auf allen
20 Seeds (Tag 3,0–7,0). Die Ausgänge hängen nachvollziehbar an Entscheidungen
(Erklärung je Lauf mit `-v`):

- Passiv: kein Wasservorrat vor dem Hahn-Ausfall (Tag 2,5–3,0) → Durst; oder Hunger, obwohl
  teils 3.000–9.000 kcal Kochware im Gepäck liegen, die ohne Strom/Kocher nicht essbar ist.
- `early_supermarket_run`: holt Vorrat, füllt aber vorher keine Flaschen am Hahn und hat zu wenig
  Wasser → 14× Durst. Die Schulter-Aufbrüche kosten zusätzlich HP/Lärm.
- `hoarder_everything`: trägt 4–9 kg Ballast (Bücher, Schuhe, Brettspiel), kann im Laden weniger
  Nützliches einpacken.
- `cautious_no_force`: besucht den Supermarkt nie (in 18/20 Seeds abgeschlossen) → 11/20 sterben
  an Hunger/Durst, bleibt aber lärm- und verletzungsfrei.
- `planner_balanced`: Flaschen füllen, Keller mit Schlüssel/Werkzeug, ein Einkauf am Tag 1 vor
  dem Hahn-Ausfall, bei Bedarf zweiter Gang.

### Ehrliche Einschränkungen des Bestehens

1. **Es gibt einen fast dominierenden Plan.** `planner_balanced` ist auf 18/20 Seeds am Leben und
   auf 14/20 (mit-)best. Der Rest der Seeds geht an andere Linien (meist wenn der Planer
   auf eine arme Seed mit leerem Laden trifft). Das ist keine Dominanz, aber nah dran: die
   „richtige“ Reihenfolge (Wasser horten → Werkzeug/Schlüssel → Einkauf vor Tag 2) ist
   ziemlich eindeutig.
2. **Fehlender Druck – Distanz/Zeit.** Der Supermarkt liegt in diesem 200×200-m-Gebiet im
   Mittel nur ~1 Minute Fußweg entfernt (max. 1,5 min). Zeit kostet praktisch nur Suchen
   (2–8 min je Behälter); die ganze Woche hat ~10.000 Minuten. Der Einkauf ist deshalb nicht
   „teuer“, sondern nur durch Schloss, Lärm, 5 % Straßenrisiko und Traglast gebremst.
3. **Lärm-Folgen sind schwach**: nur Begegnung = −0,25 HP (Wahrscheinlichkeit ∝ Lärm) und
   erhöhtes Risiko beim Schlafen nach aufgebrochener Garagentür. Keine Plünderer, Diebstahl,
   Belagerung. Deshalb ist „mit Werkzeug aufbrechen“ nur wenig riskanter als „nicht aufbrechen“.
4. **Kein Druck aus Kälte/Nacht/Krankheit/Moral/Companion** (nicht im Prototyp). Für ein
   überzeugenderes Gate wären als Nächstes sinnvoll: weiter entfernte/umkämpfte Läden
   (Konkurrenz um Vorräte steigt mit der Zeit – hier nur über „bereits geplünderte Regale“),
   echte Lärmfolgen (Besucher/Diebstahl) und Nachtgefahr.
5. **Bots sind simpel.** Ein Teil der Ergebnisse spiegelt Bot-Schwächen (z. B. kocht keiner
   vor dem Stromausfall vor, niemand nutzt Offenfeuer). Das Gate misst „gibt es Abwägungen“,
   nicht „wie gut ist der beste mögliche Spieler“.

## Parameter, die am meisten zählen

| Parameter | Wert | Quelle |
|---|---|---|
| Hunger/Durst/Schlaf pro Tag | 0,33 / 0,55 / 0,66 | v1 `constants.py` (direkt importiert) |
| Sterbemodell | `1−exp(−3,5·(0,2−Leistung))` je Tag | v1 `DEATH_K`, `CRIT_PERFORMANCE` |
| Strom-Aus / Wasser-Aus | Tag 1,0–3,0 / 2,4–3,0 je Seed (Wasser hält bis 1,5) | v1 `INFRA_*` |
| Verderb ohne Kühlung | Halbwertszeit ÷ 2,5; Kühlschrank-Inhalt „kalt“ bis Strom < 25 % | v1 `SPOILAGE_WARM_FACTOR` |
| Tragelast | 15 kg, Rucksack +10 kg; Gehtempo −50 % bei voller Last | Issue (15–25 kg); Faktor Prototyp |
| Hausvorrat | Ø 5.400 kcal im Erdgeschoss (≈ 2,7 Tage), Keller Ø +3.900 kcal | kalibriert (s. u.) |
| Wasser | Hausvorrat ≈ 1–2 l Flaschen + Hahn bis Tag 2,5–3; 1 l = 0,22 Durst | v1 (35 ml/kg·70 kg) |
| Kochware (Nudeln, Reis, Mehl, Öl) | nur mit Strom in der Küche oder Campingkocher + Gaskartusche | Prototyp-Annahme |
| Straßenrisiko / Lärm-Begegnung | 5 % je Außenweg / `0,0006·Lärm` je 10 min | Prototyp-Annahme |
| Aufbrechen ohne Werkzeug | 15 min, Lärm 5–7, 25 % Verletzung (−0,2 HP); Apotheke nur mit Brecheisen | Prototyp-Annahme |
| Läden bereits geplündert | Supermarkt 30 % + 12 %/Tag der Regale leer (deterministisch je Behälter) | Prototyp-Annahme |

Die **Kochware-Regel** ist der wirkungsstärkste Einzelhebel: viele Hunger-Tode passieren mit
vollem Rucksack aus Nudeln/Reis. Realistisch wäre Offenfeuer als Rückfall; das fehlt (bewusst,
ein Entscheidungshebel mehr würde das Ergebnis in Richtung „Planer gewinnt“ schieben).

## Kleine Korrekturen während der Entwicklung (dokumentiert)

- Erste Loot-Tabellen waren 2–4× zu großzügig (Haus + Keller 12.000–37.000 kcal). Auf
  „Hausvorrat ≈ 2–3 Tage“ kalibriert (Ø 5.400 kcal Erdgeschoss), **bevor** Ergebnisse
  ausgewertet wurden.
- `cooking_oil` ist nur gekocht verwendbar (roh 7.000 kcal/Stück war unrealistisch dicht).
- Lagerware (`*_stock`) wird wie Regalware gelost (wie `worldgen.gen_contents`); vorher fiel sie
  auf „Karton“ zurück.
- Bot-Fehler korrigiert: Kochware zählte als Vorrat; Läden wurden Behälter für Behälter
  halb leer gepackt statt erst zu sichten (jetzt zweiphasig); Nachschub-Gang ignorierte
  bereits durchsuchte Läden. Diese Änderungen betreffen alle Bots gleichermaßen und
  wurden nicht auf das Gate hin getunt (der Ausgang „passiv 0/20“ war von Anfang an so).

## Bekannte Grenzen

- Räume sind Knoten (kein Raster-Weg im Haus); Innen-Gehzeit ist sehr klein (0,1–0,5 min).
- Nachbarhäuser/Läden sind grobe Knoten: Behälter ohne Räume, Reise nur über den Hub „Vor dem
  Haus“ (Paar-Kanten mit A*-Zeit).
- Keller/Garage sind synthetisch (der Generator erzeugt sie nicht).
- Kein Tag/Nacht, kein Wetter, keine Krankheit außer Verderb, keine Tiere, kein Companion.
- Ein Seed-Satz (1–20); Ergebnisse sind je Strategie+Seed exakt reproduzierbar, aber
  Todeswürfe (`Random(seed|death)`) machen einzelne Ausgänge knappe Grenzfälle.

## Nachtrag: Bot-Tabelle nach dem Aktions-Framework (Issue #60)

Die Tabelle (20 Seeds, `python -m proto.housesim --seeds 20`) wurde nach #60 neu gerechnet und
ist **bitgleich** mit der oben dokumentierten (Überlebende, Tage, Reserve, Gewinn-Zähler, Gate
BESTANDEN). Abweichungen gibt es keine, und das ist gewollt:

- Persönliche Gegenstände (Handy, Schlüsselbund, Geldbeutel, Kleidung) liegen in `sim.personal`,
  zählen nicht zur Traglast und werden von den Bots nie angefasst.
- Neue Zustände (Stimmung, Objektzustände, Handy-Akku) ändern nur etwas, wenn eine Aktion sie
  benutzt; Bots rufen weiter die Grundbausteine direkt auf (gleiche RNG-Ströme).
- Der Handy-Akku läuft über die Zeit leer (Leerlauf-Rate aus v1), beeinflusst aber nichts
  außer Handy-Aktionen.
- Leichen (1-2 je Seed, nur ein Objektzustand) sowie Fenster/Türen als Objektklassen sind für Bots
  unsichtbar; der Schlüsselbund öffnet die Garage nur über `open("lock:garage")`, was kein Bot
  tut (sie prüfen `house_key`).
- Der Executor des Text-Clients läuft jetzt über `effects.apply_primitive`; die Äquivalenz zu den
  direkten Sim-Aufrufen ist getestet (`test_primitives_map_to_effects_with_same_state_transition`).

## Nachtrag: Bot-Tabelle nach der friedlichen Welt (Issue #62)

Entscheidung: **Die Welt ist friedlich.** `_encounter` (−0,25 HP), `STREET_RISK`, `NOISE_ENC_K`,
`ENC_HP` und das Einbruchsrisiko beim Schlafen sind aus dem Sim-Kern entfernt; die Einschränkung
„Lärm-Folgen“ und die Parameterzeile „Straßenrisiko / Lärm-Begegnung“ weiter oben beschreiben den
Stand **vor** #62 (historisch). Lärm wird nur noch gezählt (`heard_by_survivors`, Spalte Ø Lärm
unverändert) und als Signal in der Chronik vermerkt, ohne Folge. Verletzungen bleiben physikalisch
(Aufbrechen ohne Werkzeug).

Neu gerechnet (`python -m proto.housesim --seeds 20`, ohne Tuning, Parameter sonst unverändert):

| Strategie | überlebt 7 d | Ø Tage | Ø Reserve (Tage) | Ø geöffnet | Ø aktive Min. | Ø Lärm | Haupt-Todesursache |
|---|---|---|---|---|---|---|---|
| open_all_then_wait | 0/20 | 4,56 | 0,02 | 9,4 | 41 | 0,0 | Durst 10, Hunger 10 |
| kitchen_and_cellar_then_shop | 16/20 | 6,90 | 0,47 | 30,9 | 197 | 6,8 | Hunger 3, Durst 1 |
| force_garage_for_tools | 14/20 | 6,87 | 0,73 | 46,2 | 275 | 13,8 | Durst 3, Hunger 3 |
| cautious_no_force | 9/20 | 6,21 | 0,61 | 28,0 | 131 | 0,0 | Hunger 8, Durst 3 |
| early_supermarket_run | 6/20 | 6,16 | 0,01 | 26,9 | 170 | 9,0 | Durst 14 |
| hoarder_everything | 7/20 | 6,05 | 0,36 | 30,9 | 200 | 7,3 | Hunger 7, Durst 6 |
| planner_balanced | 18/20 | 6,98 | 1,14 | 38,8 | 229 | 6,5 | Durst 1, Hunger 1 |

Gewinn-Zähler: planner_balanced 18/20, force_garage_for_tools 8/20, kitchen_and_cellar_then_shop 8/20,
cautious_no_force 7/20, early_supermarket_run 4/20, hoarder_everything 3/20, open_all_then_wait 0/20.
Dominierend: keine; alleiniger Sieger 8/20 Seeds; **Gate formal BESTANDEN**.

Ehrlich gelesen:
- Überlebende, Ø Tage, Ø Reserve und Todesursachen sind **identisch** mit der Tabelle oben: die alten
  Begegnungen haben in den 20 Seeds kein einziges Mal über Leben oder Tod entschieden (Tod kommt
  durch Hunger/Durst). Das bestätigt die schon dokumentierte Einschränkung 3 („Lärm-Folgen sind
  schwach“) – jetzt gibt es sie gar nicht mehr, und das Ergebnis ändert sich nicht.
- Verändert hat sich nur der Gleichstand-Zähler: ohne HP-Verluste durch Begegnungen verteilt sich der
  HP-Tiebreak (Score = Tage, Reserve, HP) anders. planner_balanced gewinnt häufiger (14 → 18),
  force_garage_for_tools 4 → 8, kitchen_and_cellar_then_shop 8 → 8, cautious_no_force 7 → 7; der
  alleinige Sieger sinkt von 11 auf 8 Seeds, weil mehr Gleichstände entstehen.
- Der Preis für Aufbrechen ist jetzt allein Zeit, Verletzungsrisiko (ohne Werkzeug) und das
  Lärmsignal (spätere Funkschuld/Begegnungen mit Überlebenden). Das Gate wurde nicht verändert und
  nicht getunt; echter Druck muss künftig aus Kälte, Krankheit, Einsamkeit und Moral kommen.


## Nachtrag: Bot-Tabelle nach Außengraph und Grundbestand (Issue #63)

Geändert wurde die Welt, nicht die Bots: (a) Außengraph aus dem Generator (Straßenabschnitte,
Eingangsbereiche, Gärten/Einfahrt, Parkplätze; Türen nur an Eingang ↔ Innen) statt Hub-Kanten,
(b) Katalog/Loot um Haushaltsgegenstände erweitert (Zange, Arbeitshandschuhe, Erste-Hilfe-Set,
Feuerzeug, Decke, Bettlaken, mehr Taschenlampen/Batterien/Kerzen; neue Einträge **hinten** an die
Tabellen angehängt, damit frühere Zufallszüge gleich bleiben), (c) Einkaufswagen-Stellplatz am
Supermarkt-Eingang. Zufallsströme der Welt (Schlösser, Garage, Schlüsselort) sind unverändert.
Neu gerechnet (`python -m proto.housesim --seeds 20`, ohne Tuning):

| Strategie | überlebt 7 d | Ø Tage | Ø Reserve (Tage) | Ø geöffnet | Ø aktive Min. | Ø Lärm | Haupt-Todesursache |
|---|---|---|---|---|---|---|---|
| open_all_then_wait | 0/20 | 4,56 | 0,02 | 9,4 | 41 | 0,0 | Durst 10, Hunger 10 |
| kitchen_and_cellar_then_shop | 15/20 | 6,83 | 0,49 | 30,9 | 199 | 7,0 | Hunger 4, Durst 1 |
| force_garage_for_tools | 13/20 | 6,87 | 0,76 | 42,5 | 263 | 15,4 | Durst 4, Hunger 3 |
| cautious_no_force | 8/20 | 6,04 | 0,61 | 23,9 | 114 | 0,0 | Hunger 8, Durst 4 |
| early_supermarket_run | 6/20 | 6,15 | 0,01 | 26,9 | 172 | 9,0 | Durst 14 |
| hoarder_everything | 4/20 | 5,68 | 0,32 | 30,9 | 205 | 8,4 | Hunger 11, Durst 5 |
| planner_balanced | 17/20 | 6,86 | 1,01 | 38,1 | 231 | 8,2 | Durst 2, Hunger 1 |

Gewinn-Zähler: planner_balanced 17/20, kitchen_and_cellar_then_shop 10/20, force_garage_for_tools
9/20, cautious_no_force 7/20, early_supermarket_run 4/20, hoarder_everything 2/20,
open_all_then_wait 0/20. Dominierend: keine; alleiniger Sieger 7/20 (vorher 8/20); **Gate formal
BESTANDEN**.

Ehrlich gelesen (Vergleich mit der Tabelle nach #62):
- Die Ausgänge verschieben sich leicht (je 1 Überlebender weniger bei kitchen_and_cellar,
  force_garage, cautious, planner_balanced; hoarder −3). Zur Zuordnung wurde der Lauf wiederholt
  **nur mit dem alten Loot** (neuer Graph, alte Tabellen): dann bleiben Überlebende und Tage von
  kitchen_and_cellar (16/20; 6,90), force_garage (14/20), early (6/20), hoarder (7/20; 6,05) und
  planner (18/20) **identisch zu vorher**. Der Verlust kommt also aus dem erweiterten Loot (mehr
  Gepäck-Ballast und Medizin: Decken/Laken/Erste-Hilfe-Set; der Hamsterer nimmt alles mit). Nur
  cautious_no_force (9 → 8/20) und die „geöffnet“/„aktive Min.“-Spalten (force_garage 46,2 → 42,5,
  cautious 28,0 → 23,9, planner 38,8 → 35,9 bei altem Loot) gehen auf den neuen Außengraph
  (längere, realistischere Wege über Straßenabschnitte; Supermarkt im Mittel ~1,8 min / ~100 m)
  zurück.
- Der fast dominierende Plan (`planner_balanced`) bleibt fast dominierend (17/20 am Leben); der
  Außenraum macht Zeit nicht zum Druckmittel (Läden liegen weiter nur 1–2 min entfernt).
- Das Gate wurde nicht verändert und nicht getunt. Die Bots kennen die neuen Möglichkeiten
  (Festlegungen, Einkaufswagen, Handschuhe) nicht; sie rufen weiter die Grundbausteine direkt auf.
- Kosten dieser Änderungen für den Spieler, nicht für die Bots: automatische Voraussetzungen
  (hingehen, durchsuchen, Schlüssel holen) und atomare Ketten gibt es nur im Text-Client
  (`execute.py`), nicht im Bot-Weg.

## Nachtrag: Überlebende im Netz (Issue #64)

Neue Zustandsfelder im Sim-Kern (`my_posts`, `my_answers`, `social_seen`, `reads`) und die Methoden
`post_social`/`reply_social`; alle Antworten und Bitten sind reine Funktionen von Seed und
Spieler-Handlungen (`survivors.simulate`). **Die Simulationsbalance ist unberührt** (keine Änderung
an Bedürfnissen, Verfall, Loot, Wegen, Zufallsströmen; die neuen Aktionen nutzen nur das Handy und
Zeit, die Bots rufen sie nicht auf). Die Bot-Tabelle wurde deshalb **nicht** neu gerechnet; die
Tabelle nach #63 gilt unverändert. Details: `docs/ACTION_FRAMEWORK.md` §10.

Nachtrag zu #64 (neue Prämisse): Alle starben nahezu gleichzeitig nachts; die Welt-Bibel ist
verbindlich. Das Netz-Proto enthält keine Vorab-Krise mehr (Daten und Notruf umgeschrieben), die
Überlebenden folgen einem Dichtemodell (Poisson je Entfernungsring, ~1 von 81.000, nur Regional-/
überregionale Kanäle mit Entfernung, höchstens 2 offene Bitten). Auch das ändert **keine**
Simulationsbalance (Bots unberührt, Tabelle nach #63 gilt weiter). Details: ACTION_FRAMEWORK §10.


## Nachtrag: Charaktererstellung und Profil (Issue #68)

Neues Modul `proto/housesim/profile.py`: `Profile` (Name, Geschlecht, Alter, Wohnort, Familienstand,
Ausbildung, Beruf, `household` = Liste `Member(name, age, relation, group, room)`, `pets` = Liste
`Pet(species, name)`, `skills`, `body`), `to_dict/from_dict/validate/compact`, `build_profile(seed,
antworten)` (fehlende Antworten = Zufall per Seed, Unplausibles wird sanft korrigiert),
`random_profile(seed)` (deterministischer Standard fuer Bots/Tests/Replay) und `dialog(inp, out,
seed)`. `play.py`: ohne `--profile` startet der Dialog, `--profile random` oder `--profile <json>`
ueberspringt ihn; das Profil steht im Start-Eintrag des Logs, `replay.py` stellt es wieder her.

Sim-Kern (`Sim(seed, world, profile=None)`; ohne Profil bleibt alles beim Alten, die Bots sind
unberuehrt und die Bot-Tabelle gilt weiter):
- Haushalt: je Mitglied eine Leiche `corpse:N` (Objekt traegt `member`-Index); Partner im
  Schlafzimmer der Figur, Kinder im zweiten Schlafzimmer, sonst im Wohnzimmer. Namen erst bei der
  Entdeckung (`Sim.corpse_member`, Entdeckungstext in `play.discover`); Chronik/Planer sehen das
  Profil kompakt, Angehoerige nur nach Entdeckung.
- Start-Gegenstaende des Berufs liegen beim ersten Durchsuchen im passenden Behaelter des eigenen
  Hauses (Ledger-Quelle `profile`, Bilanz bleibt gruen).
- Koerperwerte wirken: Tragkraft ersetzt `CARRY_BASE_KG`, Erholung skaliert die HP-Regeneration;
  Faehigkeiten und Ausdauer stehen vorerst nur im Profil.
- Wohnort skaliert die erwarteten Ueberlebenden je Entfernungsring (`profile.WOHNORT_DICHTE`) und
  die Kanalnamen (Stadtforum/Dorfforum); die Karte bleibt die Kleinstadt.


## Nachtrag: Haustiere (Issue #70)

Neues Modul `proto/housesim/pets.py`; Zustand `sim.pets["pet:N"]`, Kernfunktionen
`sim.feed_pet/water_pet/free_pet/take_pet/stroke_pet`, Wirkungen und Kanon-Aktionen gleichen Namens
(`proto/housesim/actions/`). Eigene Tiere aus dem Profil leben im Haus (Hund folgt bei der
Begegnung, Katze bleibt im Haus, Kleintier im Käfig); Nachbartiere je Haus per Seed (20/25/5 %)
sind eingesperrt. Überleben ohne Hilfe deterministisch: ohne Wasser 3-5 Tage (Kleintier 4-8), mit
Wasserquelle etwa 1-3 Wochen. Hunde bellen (hörbar draußen/in Nachbargrundstücken, schwächer mit der
Zeit, Ende bei Tod/Rettung), Katzen sind am Fenster sichtbar. Füttern/Tränken buchen als Senke
`("pet", item)` (neuer Gegenstand `pet_food`; Bilanz bleibt grün); Stimmung über `sim.mood`
(Begleitung +, Retten/Streicheln +, Verlust -). Zusätzlich: `sim.strength` aus der Profil-Tragkraft
und `sim.known_members()` (begrabene Angehörige bleiben der Chronik bekannt). Details:
ACTION_FRAMEWORK "Haustiere (#70)". Tests: `tests/test_pets_proto.py`. Bots unberührt (kein
Profil = keine eigenen Tiere; Nachbartiere beeinflussen die Bot-Bilanz nicht).

## Nachtrag: Objekt-Datenbank im Sim-Kern (Issue #74)

Neues Modul `proto/housesim/catalog.py` liest `tools/objdb/runs/full/objects.json` (9.666 gültige,
31 mit Grund ausgeschlossene Objekte; Pickle-Cache, ~0,1 s). Die 71 Altgegenstände behalten IDs und
Spielwerte und sind per `LEGACY_MAP` DB-Einträgen zugeordnet (Fähigkeiten); alle anderen DB-Objekte
sind neue Items mit abgeleiteten Werten (kcal/Wasser/Haltbarkeit, Heilwert, `force = 3 x pry`, `dig`,
`cover`, Gefäß, Kapazität, Ladung/Füllstand als Zustand). Behälter werden zusätzlich zum Grundstock
aus `found_in` gefüllt (deterministisch je Seed, Küche/Bad/Schlafzimmer/Keller/Werkzeugkasten/Läden/
Apotheke; Höchstzahl Stapel und Nahrungs-/Wasser-/Heil-Obergrenzen halten die Balance: DB-Anteil im
Starthaus ~ +1 Tag Essen). Brecheisen/Schaufel/Decke/Gefäß werden über Fähigkeiten statt fester
Gegenstände geprüft. Schalter „nur alt“ (`HOUSESIM_LEGACY_ONLY=1`, `Sim(legacy_only=...)`,
`--legacy-only`): Tests und Bots (`runner.run`) laufen damit unverändert, die Bot-Tabelle oben
bleibt gültig; `--catalog` schaltet die DB für Bots zu (nicht ausgewertet). Details: ACTION_FRAMEWORK
„Objekt-Datenbank im Sim-Kern (#74)“. Tests: `tests/test_catalog_proto.py`.

## Nachtrag: Haiku-Testspieler (Issue #79)

Ein automatischer Testspieler (`claude-haiku-5-5`, Helfer `app/llm/player.py`) spielt über dieselben
Wege wie der Client: Freitext (`/api/act`), angebotene Optionen (`/api/interact/*`), Handy (`/api/phone*`).
Haiku schlägt nur vor; Übersetzer und Sim-Kern führen aus (Eisernes Prinzip). Zweck: Fehler, Kennzahlen,
Balance – nicht der menschliche Spaß-Test.

    python -m proto.housesim.llm_player --inproc --seed 42 --style neugierig --max-days 1 \
        --narrate template --backend claude --max-cost 0.30
    python -m proto.housesim.llm_player --url http://127.0.0.1:8163 --style sammler   # gegen Server
    python -m proto.housesim.llm_player_report            # Tabelle aus runs/llm_player/*.json

- Zug: Zustand + Handy-Kurzstatus + Optionen der klickbaren Objekte (nur verfügbare, max. 40) + letzte Erzählung
  und eigene Kurzhistorie -> Prompt; Antwort per Tool `play_turn` mit genau einer von `option_id` | `freetext` |
  `phone{app,action,params}` plus `reason` (nur Log). Stile: `vorsichtig|neugierig|sozial|sammler|chaotisch`.
- Limits: `--max-days` (7), `--max-turns`, `--max-cost` (1,00 USD; Spieler + Übersetzer/Erzähler, Abbruch wenn die
  nächste Runde das Limit überschreiten würde), Tod. Preise konfigurierbar (Haiku 1/5, Sonnet 3/15 USD je Mio. Token).
  Bei `--url` ist nur der Spieler-Anteil der Kosten sichtbar.
- Ergebnis: `runs/llm_player/<zeit>_<seed>_<stil>.json` (gitignored) plus das normale Diagnose-Log.
  Abgelehnter Freitext = Ablehnung des Sim-Kerns, Rückfrage oder verworfener Vorschlag laut Log.
- Smoke (Seed 42, neugierig, template, Übersetzer claude): 48 Züge bis 08:05 Spielzeit, 0,29 USD, Kostenlimit
  erreicht; Haiku nutzte fast nur Optionen (kein Freitext), keine Fehler.
