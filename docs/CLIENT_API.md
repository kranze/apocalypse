# Client-API v0 (Phaser-Client ↔ Haus-Sim)

Vertrag zwischen `proto/housesim/server.py` (Sim-Kern hinter HTTP) und dem Phaser-Client in
`client/`. Der Sim-Kern bleibt die einzige Wahrheit: Der Client zeigt an und schickt Absichten
(Freitext, Klick-Ziel). Er bucht nie selbst Zeit, Ressourcen oder Zustände.

- Server: FastAPI, `python -m proto.housesim.server --port 8160 [--backend claude|stub] [--narrate llm|template]`
- Client-Dev-Server leitet `/api/*` per Vite-Proxy an `http://127.0.0.1:8160` weiter.
- Eine Sitzung pro Server-Prozess (Single-Player). Jede Sitzung schreibt wie `play.py` ein
  Diagnose-Log nach `proto/housesim/sessions/` (gleiches Format, damit Auswertung/Replay gehen).
- Karte: Der Client lädt weiter `client/public/data/start_area.json`. Der Server erzeugt die Welt mit
  demselben Seed (Standard 42) und prüft beim Start, dass `seed` übereinstimmt (sonst Fehler 409).
- Koordinaten: immer Kachel-Koordinaten des Generators `[x, y]` (0,25-m-Raster). Räume heißen
  `r<room.id>` wie in `world.py`.

## Endpunkte

### `GET /api/profile/options`
Fragen der Charaktererstellung aus `profile.py` (eine Quelle für CLI und GUI):
```json
{"questions": [{"key": "sex", "label": "Geschlecht", "kind": "choice",
                "choices": [{"value": "w", "label": "weiblich"}, ...], "allow_random": true},
               {"key": "name", "label": "Name", "kind": "text", "suggestion": "Lena Hofmann"},
               {"key": "kinder", "label": "Kinder", "kind": "children", ...}]}
```
Abhängige Fragen (Kinder-Altersgruppen, Filter nach Alter) beschreibt der Server; der Client rendert
nur. `POST /api/profile/preview` mit `{"answers": {...}}` liefert das fertige Profil (inkl. Korrekturen)
für die Zusammenfassung, ohne eine Sitzung zu starten.

### `POST /api/new`
`{"seed": 42, "answers": {...} | null}` (`null` = Zufallsprofil) → `{"narration": "<Intro>", "state": State}`

### `GET /api/state` → `State`

### `POST /api/act`
`{"text": "Ich schaue in den Kühlschrank"}` → `{"narration": "...", "events": [Event], "state": State}`
Derselbe Ablauf wie ein Zug in `play.py` (Übersetzer → Sim-Kern → Erzähler, Fragen ohne
Seiteneffekte, Lücken notiert). `play.py` und Server teilen sich diese Funktion.

### `POST /api/move`
`{"tile": [x, y]}`: Der Spieler ist im Client dorthin gelaufen bzw. will dorthin. Der Server
bestimmt den Knoten (Raum, der die Kachel enthält, sonst nächster Außenknoten) und bewegt die Figur
über die normale Sim-Kern-Bewegung (Zeit, Türen, Schlösser, Entdeckungen). Innerhalb desselben
Knotens kostet Laufen vorerst keine Spielzeit.
→ `{"ok": true|false, "narration": "..."|null, "events": [Event], "state": State}`
Bei `ok: false` (z. B. verschlossene Tür) bleibt die Figur, `state.player.tile` ist die gültige Position.

## State
```json
{
  "seed": 42,
  "time": {"day": 0, "clock": "07:12", "minutes": 12.0},
  "player": {"node": "r3", "node_name": "Küche", "tile": [417, 263], "alive": true},
  "status": {"hunger": {"label": "satt", "value": 0.1}, "thirst": {...}, "fatigue": {...},
             "mood": {"label": "ruhig", "value": 0.5}, "health": {"label": "gesund", "value": 1.0},
             "illness": null | "Durchfall", "load_kg": 3.2, "capacity_kg": 17.0,
             "power": true, "water": true, "indoor_temp_c": 20.1},
  "profile": {"name": "Lena Hofmann", "age": 34, "beruf": "Pflegekraft", "wohnort": "Kleinstadt"},
  "corpses": [{"id": "corpse:1", "tile": [430, 250], "name": "Jonas" | null, "stage": 3,
               "stage_name": "beginnende Verwesung", "visual": "fresh|decayed|skeleton",
               "covered": false}],
  "pets": [{"id": "pet:1", "species": "hund|katze|kleintier", "name": "Bello" | null,
            "tile": [436, 258], "alive": true, "following": false, "own": true}],
  "inventory": [{"item": "Taschenlampe", "qty": 1}],
  "log_tail": ["07:05 Du stehst auf.", "..."]
}
```
- `corpses`: nur entdeckte Leichen (vorher nicht im State, auch nicht als Sprite). `name` erst nach
  Entdeckung. `visual`: Stufe 1–3 `fresh`, 4–8 `decayed`, 9–10 `skeleton`; `covered` hat Vorrang in der
  Darstellung.
- `tile` von Leichen/Tieren ist Darstellung, kein Sim-Zustand: der Server wählt deterministisch eine
  freie Kachel im Raum des Objekts (Partner bevorzugt neben dem Bett). Ein folgender Hund steht neben dem
  Spieler.
- `pets`: eigene Tiere, sobald gesehen; Nachbartiere erst, wenn gesehen/gehört (gehört = ohne `tile`).

## Zeit & Natur (#96)
`GET /api/state` (und alle State-Antworten) enthalten zusätzlich — berechnet vom Sim-Kern (`proto/housesim/nature.py`),
rein deterministisch aus Seed, Spielzeit, Startdatum und Standort:
```json
{"date": {"month": 5, "day": 15, "doy": 135, "text": "15.05.", "weekday": 2, "weekday_de": "Mittwoch"},
 "sun": {"az": 112.4, "el": 22.0, "sunrise": "05:30", "sunset": "20:31", "day_length_h": 15.01, "phase": "tag|daemmerung|nacht"},
 "weather": {"kind": "clear|cloudy|rain|thunder|fog|snow|frost", "label": "klar|bewölkt|Regen|…", "temp_c": 14.2,
             "wind_dir": 270, "wind_ms": 3.1, "precip_mm_h": 0.0, "precip_kind": null | "rain" | "snow",
             "cloud": 0.5, "pv_factor": 0.9, "rain_collect_l_m2_h": 0.0},
 "light": {"outdoor": 0.9, "here": 0.9, "dark": false},
 "ground": {"snow_cm": 0.0, "wet": 0.0, "walk_factor": 1.0, "swe_mm": 0.0}}
```
- `sun.az`: Grad im Uhrzeigersinn ab Norden (0 N, 90 O, 180 S); `el`: Höhe über dem Horizont (negativ = unter dem
  Horizont). `sunrise`/`sunset`: Zonenzeit `HH:MM` (Standardzeit der Zone, keine Sommerzeit), `null` bei Polartag/-nacht.
- `weather.wind_dir`: Richtung, **aus der** der Wind kommt (Grad, wie im Wetterbericht). `cloud` 0..1; `pv_factor` =
  Anteil des Klarhimmel-Ertrags (Grundlage für PV, #84); `rain_collect_l_m2_h`: auffangbare Regenmenge in l je m² und
  Stunde (Schnee zählt nicht). `temp_c` = Außentemperatur inkl. Wetter (die Raumtemperatur bleibt `status.indoor_temp_c`).
- `light.outdoor` 0..1 (Sonnenhöhe/Bewölkung); `light.here` am Ort der Figur (drinnen: Fensterlicht oder, bei Strom,
  Lampen); `dark`: so dunkel, dass man ohne Lichtquelle kaum etwas sieht (Taschenlampe/Kerze). Bisher nur Anzeige.
- `ground.snow_cm`: Schneehöhe (Tieflage Mitteleuropa: Januar typisch 0–15 cm). Modell (#103): Schneewasseräquivalent
  `swe_mm` ab einem Klima-Startzustand 14 Tage vor Spielbeginn fortgeschrieben; Neuschnee 10:1, Setzung ~7 %/Tag,
  Schmelze ~4 mm/K/Tag plus Regen auf Schnee; deterministisch je Seed. `wet` 0..1 = Nässe des Bodens.
- `ground.walk_factor` (≥ 1) wirkt auf die Zeit von Wegen im Freien (`sim.edge_cost`): Schnee bremst bis +60 %.
- Standort/Datum: Server-Flags `--start-date MM-DD` (Standard 15.05.), `--lat`/`--lon` (Standard: Ursprung der
  `--overview`-DB; ohne Hex-Welt der dokumentierte generische Standard 48.0 / 11.0). Zeitzone = `round(lon / 15)`.
- Client: Tageslicht-Tönung nach `sun.el`, Regen/Schnee-Partikel, Nebel, Nässe/Schneedecke, **Schatten** aus Gebäude-
  Grundriss + Höhe (`buildings[].height_m` aus OSM `height`, sonst `levels` · 3 m, sonst 3 m) in Richtung
  Azimut + 180°, Länge `h / tan(el)` (Referenz `nature.shadow_polygon`, Client `client/src/shadows.ts`), Bäume als
  Ellipsen (nur bis 90 m Sichtbreite); je Zelle gecacht, Neuberechnung erst bei > 2° Azimut-/1,5° Höhenänderung.
  Der Export (`--source osm`) trägt `height_m` nur, wenn OSM `height` getaggt ist; `--source gen` bleibt byte-identisch.

## Event
`{"kind": "discovery|pet|smell|status|travel|info", "text": "..."}` für Hinweise im Client (Toast/Log).
`discovery` gibt es genau einmal je entdecktem Raum und trägt zusätzlich `"names": [...]` (alle dort
Entdeckten; leer bei Nachbarhaus/unbekannt). Der Text steht schon in `narration`; der Client zeigt ihn
nur als Hinweis, nicht doppelt im Protokoll.

## Fehler
HTTP 400 (ungültige Eingabe), 404 (keine Sitzung), 409 (Seed passt nicht), 500 mit `{"error": "..."}`.

## Umsetzungsstand / Abweichungen (Server #71)
- Optionen: Werte sind die Schlüssel aus `profile.py` (`sex`: `weiblich|maennlich|divers`, `age_range`:
  Index 0-3, `kinder`: 0-3 + `kind_groups`: Liste je Kind, `haustiere`: `keine|hund|katze|hund_katze|kleintier`,
  `ausbildung`, `beruf`). Fragen: `choice`, `text` (mit `suggestion`/`suggestions` je Geschlecht),
  `children` (`group_key`, `group_choices` je Alters-Index). `beruf.valid_for[ausbildung][age_range]`
  nennt gültige Berufe. Fehlende/ungültige Antworten = Zufall per Seed (nie Fehler); `preview` liefert
  das Profil plus `summary` und `beruf_label`.
- `/api/new`: `seed` optional; weicht er vom Server-Seed ab, 409. Intro ohne CLI-Meta-Hinweis.
- Zugbestätigungen („Das ist folgenreich … Wirklich?“) gibt es im Server nicht (`confirm=False`);
  Folgenreiches (Aufbrechen) bleibt ein Schritt mit konkretem Ziel.
- State: `status.*.value` 0..1, 1 = bestmöglich (satt, ausgeruht, gesund, gefasst). Auch `mood.value`
  ist 0..1 (`(mood + 1) / 2` aus der Sim-Kern-Skala -1..1; Start 0.5 = "ruhig").
  `status.water` ist bool. `profile.wohnort` ist das Anzeigelabel. Zusätzlich `ended`
  (`null|"tod"|"tag7"`) und bei nur gehörten Tieren `heard: true` mit `tile: null`, `name: null`.
- Event-`kind` hier: `discovery`, `pet`, `smell`, `status`, `info`.
- `/api/move`: Kachel im selben Raum = gratis; Kachel auf Möbel im selben Raum -> `ok: false`.
  Kacheln in fremden Gebäuden werden auf den nächsten Außenknoten abgebildet. `player.tile` nach
  einem Freitext-Zug mit Raumwechsel = Raummitte (freie Kachel), nach Move auf das Klickziel.
- Darstellungs-Kacheln (reine Präsentation): deterministisch je (ID, Knoten) gewählt, frei von
  blockierenden Möbeln; Partner-Leiche neben dem Bett; folgender Hund neben dem Spieler;
  Tiere in Nachbarhäusern liegen auf dem Knotenpunkt des Hauses.

## Charaktererstellung: Antwortformat und Zusammenfassung
- Der Client schickt exakt die `value`-Werte aus `/api/profile/options`. **Zufall = Schlüssel weglassen**
  (oder einen beliebigen ungültigen Marker wie `"zufall"`); der Server wählt per Seed. Zusätzlich
  `answers.reroll` (int, optional) würfelt den Zufall neu (Vorschau und `/api/new` mit denselben
  Antworten liefern dasselbe Profil).
- `kinder`: Zahl 0-3, `kind_groups`: Liste je Kind (`kleinkind|schulkind|jugendlich`, `null` = Zufall).
- `name`: nur senden, wenn der Spieler wirklich einen eingegeben hat. Ohne Name wählt der Server einen
  zum (ggf. zufälligen) Geschlecht passenden; Vorschläge je Geschlecht in `suggestions`.
- `POST /api/profile/preview` liefert zusätzlich `summary_rows`: `[{"label", "text", "keys": [Fragen]}]`
  (Name, Alter, Wohnort, Familie mit Namen, Haustiere, Beruf). Das ist die einzige Quelle der
  Zusammenfassung; der Client zeigt keine Rohdaten.
- Haushaltsmitglieder haben `sex` (`weiblich|maennlich`, in altem JSON aus dem Namen abgeleitet, sonst
  neutrale Formulierung). Erzählung: „deine Partnerin Heike“, „dein Sohn Markus“.
- Entdeckungen: Leichen im Raum der Figur werden bei der ersten körperlichen Handlung dort bemerkt
  (vor der Handlung, nie erst beim Verlassen) bzw. beim Betreten eines Raums; ein Satz je Raum.
- Beim Laden: `GET /api/state` vorhanden -> Client bietet „Weiterspielen“ (Figur auf `player.tile`,
  Leichen/Tiere aus dem State) oder „Neues Spiel“.

## Interaktion: klickbare Objekte, Optionen, Ideen (#73)
Der Client zeigt anklickbare Ziele und die Optionen dazu; **Optionen, Verfügbarkeit, Dauer und Gründe kommen
aus dem Sim-Kern** (`proto/housesim/interact.py`), der Client berechnet nichts. Ausgeführt wird immer über den
normalen Zugweg (`Game.interact`: Zeit, Ledger, Entdeckungen, Erzähler, Log wie ein Freitext-Zug).

### `GET /api/objects` → `{"objects": [Object]}`
Klickbare Ziele des Starthauses und des aktuellen Ortes:
```json
{"ref": {"kind": "container|door|corpse|pet|tap", "id": "o317"}, "name": "Kühlschrank",
 "node": "r89", "node_name": "Küche", "rect": [421, 261, 2, 2], "tile": [421, 261],
 "here": true, "state": "ungeöffnet|durchsucht|verschlossen|zu|zugedeckt|..."}
```
- `ref.id`: Behälter `o<id>`/`cel<n>`, Tür `door:<a>|<b>` (sortiert; `door:cellar|r91` = Kellertür), Leiche `corpse:N`
  (nur entdeckte), Tier `pet:N` (nur gesehene, mit Kachel), Wasserhahn = Raumknoten (`r88`).
- `rect` (Kacheln, `[x, y, w, h]`) ist die Trefferfläche; `null` ohne Kartenposition (Keller-Behälter ohne passendes
  Kellerobjekt, nur wenn die Figur dort ist; mit Stockwerken (#83) haben Keller-Behälter `rect` und `level: -1`). Die Kellertür bekommt eine Markierungskachel im Flur (reine Darstellung). Leichen/Tiere:
  `tile` wie im State, der Client nimmt für die Trefferfläche die tatsächliche Sprite-Position.
- Seit #95 zusätzlich Ziele `ref.kind` `window` und die Zustandsfelder `door`/`window` (siehe „Türen und Fenster (#95)“). Nicht enthalten (Sim kennt dafür keine Aktion bzw. Position): Möbel ohne Inhalt, Fenster und Türen oberhalb des Erdgeschosses fremder Gebäude.

### `POST /api/interact/options`
`{"ref": {"kind", "id"}, "with_item": "crowbar" | null}` →
```json
{"ref": {...}, "name": "Kellertür", "with_item": null | {"item": "crowbar", "name": "Brecheisen/Brechstange"},
 "prefix": "Kellertür: ", "note": null,
 "options": [{"option_id": "door/door:cellar|r91/force.tool", "label": "...", "group": "Aktion|Inhalt|Idee",
              "minutes": 5.2, "available": false, "reason": "Dafür fehlt ein Werkzeug – Brecheisen würde helfen",
              "uses": [{"item": "crowbar", "name": "Brecheisen/Brechstange"}], "needs": ["Brecheisen/Brechstange"],
              "idea": false}]}
```
- Quellen: (1) Aktions-JSONs (`actions/`), deren Objekt-Parameter zur Ziel-Klasse passt (corpse, pet, door, Hahn),
  Gegenstands-Parameter mit Eigenschaft (`cover`, `force`) je Kandidat aus dem Inventar, Aufzählungen je Wert
  („in den Garten“/„in den Nebenraum“); (2) Grundbausteine: Behälter durchsuchen, **bekannten** Inhalt einzeln/alle
  nehmen, Tür durchgehen/aufschließen/aufbrechen (mit passendem Werkzeug bzw. ohne, mit Risiko im Label), Hahn
  trinken, Inventar-Gegenstand essen/anziehen/ablegen (`kind: "item"`).
- `available`/`minutes`/`reason` stammen aus dem **Trockenlauf**: Snapshot → `execute.run_plan` → Restore. Der Zustand
  ändert sich nie; `minutes` enthält den Weg zum Objekt. Nicht verfügbare Optionen bleiben mit Grund und `needs`
  (fehlende Gegenstände) sichtbar. Zustandswidersprüche („bereits zugedeckt“, Hund nicht eingesperrt) werden
  ausgeblendet. Sortierung: verfügbar zuerst, dann Gruppe (Aktion, Inhalt), dann Dauer.
- `with_item` (Benutzen-mit): nur Optionen, die diesen Gegenstand benutzen (`uses`); sonst leer mit `note`.
  Unbekannter/nicht getragener Gegenstand: 400. `prefix` füllt „Eigene Idee…“ im Freitextfeld vor.

### `POST /api/interact/ideas` („Mehr Ideen…“)
Gleicher Body → `{"ref", "options": [Option mit idea=true], "proposed": n, "dropped": n, "note"}`.
Das LLM (`planner.ideas`, Stub deterministisch) schlägt bis zu 5 Pläne vor. Jeder Vorschlag wird wie Freitext
geparst (`intent.parse_plan`: nur bekannte Bausteine/IDs/Aktionen) und verworfen, wenn: ungültige Schritte, `declare`
oder neue Aktionsdefinitionen, kein Bezug zum Objekt, schon als Standardoption vorhanden, **der Trockenlauf scheitert**
oder nichts bewirkt (0 min). Nur bestätigte Ideen kommen zurück; die Verwerfungsgründe stehen im Sitzungs-Log
(`kind: "ideas"`). LLM-Fehler → leere Liste. Ideen leben bis zur nächsten Anfrage zu diesem Ziel im Sitzungs-Cache.

### `POST /api/interact/do`
`{"option_id": "..."}` → `{"ok": true|false, "reason": null|"...", "narration": "...", "events": [Event], "state": State}`.
Der Server prüft die Option vor der Ausführung erneut im Trockenlauf; ist sie nicht (mehr) verfügbar, gibt es
`ok: false` mit Grund und **nichts wird gebucht**. Sonst läuft sie als Zug (inkl. Gehen zum Objekt, falls die Figur nicht
am Knoten ist). Unbekannte ID: 404; veraltete Option/Idee: 409. Hat der Sim-Kern die Figur umgesetzt, steht
`state.player.tile` neben dem Objekt.

### State: Inventar
`inventory[]` hat zusätzlich zu `item` (deutscher Name, `qty`): `id` (Katalog-ID), `unit_kg`, `mass_kg`,
`quality` (0..1, nur Verderbliches, sonst `null`), `state` (`frisch|noch gut|angegangen`|`null`), `edible`.

### Client-Bedienung
Hover über ein Objekt: Hervorhebung + Name/Zustand; Klick öffnet das Menü am Cursor (Boden-Klick läuft wie bisher).
Menü: verfügbare Optionen (Zeit, benutzter Gegenstand), ausgegraut mit Grund/„benötigt“, Gruppe „Inhalt“, „Mehr Ideen …“
(lädt die vom Sim-Kern geprüften Ideen nach), „Eigene Idee …“ (füllt die Freitextzeile, z. B. „Kühlschrank + Milch: “).
Option wählen: Figur läuft hin (Wegfindung, Raumwechsel werden wie üblich gemeldet), dann `do`. Inventar-Panel
(Taste I / Knopf in der Statusleiste): Menge, Masse, Zustand; Klick = Benutzen-mit-Modus (nächster Objekt-Klick zeigt die
Optionen für diese Kombination, Esc/Boden-Klick bricht ab); „⋯“ = Optionen des Gegenstands selbst.
Dev: `API_TARGET` (Proxy-Ziel, Standard `http://127.0.0.1:8160`) und `VITE_PORT` (Standard 5173) in `vite.config.ts`.

## Gedrehtes Starthaus: Frames und Positionen `{frame, tile}` (#76)
Optional (`python -m proto.worldgen --rotate-start 17`, Server `--rotate-start 17`, Client `npm run worldgen -- --rotate-start 17`):
Das Starthaus-Grundstück steht um einen Winkel gedreht in der Welt und hat ein **eigenes Kachelraster (Frame)**. Ohne
Option (0°) ist der Export byte-identisch zu vorher und alle Felder unten fehlen bzw. sind `null`.

**Export (`start_area.json`)**: `frames[]` mit `id`, `kind: "plot"`, `plot`, `angle` (Grad, im Uhrzeigersinn, y nach unten),
`origin` (Weltkachel-Koordinate der lokalen Ecke (0,0), float), `width`/`height`, `ground`/`struct` (base64 wie global, lokal)
und `portals[]`: `{id, frame, local: [x, y], world: [x, y]}` = freier 2x2-Anker im Frame ↔ freier Anker draußen (vom Generator
einmal berechnet und per Erreichbarkeit validiert; je Randöffnung des Frames, z. B. Zaunlücke/Einfahrt). Gebäude, Räume und
Objekte des Frames tragen `frame: <id>` und **lokale** Kacheln (Räume/Objekte/Türen/`player_start`); `player_start_frame` nennt
den Frame der Startkachel. Die Legende `struct` hat dann den Zusatz `"frame"`: Footprint-Maske im globalen Raster (blockiert,
unsichtbar). Transformation: `welt = origin + R(angle) * lokal`, `R = [[cos, -sin], [sin, cos]]`. Wegfindung: A* je Raster
plus Portal-Sprünge (Client und Sim nutzen nur die exportierten Anker); WASD: Eingabevektor um −angle in den Frame drehen.

**Server**: Jede Position ist `{frame, tile}`, `frame: null` = Welt. Die Felder stehen als Geschwister von `tile`:
`state.player.frame`, `corpses[].frame`, `pets[].frame`, `objects[].frame` (gilt für `rect` und `tile`). `POST /api/move` nimmt
`{"tile": [x, y], "frame": null | id}` (Standard `null`; unbekannter Frame: 400). Die Zahlen derselben Kachel in Welt und Frame
sind verschiedene Orte; der Sim-Kern (`world.node_at_tile(x, y, frame)`) löst sie je Raster auf. Welt-Kacheln direkt vor einem
Tor gehören zum Knoten „Vor dem Haus“.

## Stockwerke, Keller, Treppenhäuser, Aufzüge: Positionen `{frame, level, tile}` (#83)

**Modell**: Eine Ebene ist ein eigenes Kachelraster *im Host-Raster des Gebäudes* (Welt oder Frame, gleiche Ausrichtung und
**gleiche Koordinaten** wie das Erdgeschoss). Ebene `-1` = Keller, `0` = Erdgeschoss, `1..n` = Obergeschosse. Ebene 0 liegt
unverändert in den normalen Rastern (`struct`, `rooms`, `objects`); ohne Eintrag verhält sich ein Gebäude wie bisher (nur Ebene 0).
Treppe und Aufzug sind **vertikale Portale**: begehbare Objekte (`type` `stairs`/`elevator`, `blocks: false`, `shaft` = Schacht-ID),
auf jeder Ebene am selben Rechteck. Wasser und Strom gelten gebäudeweit; der Aufzug fährt nur mit Strom.

**Export** (`start_area.json`):
- `levels[]` (nur Ebenen ≠ 0): `{building, level, frame, rect: [x, y, w, h], struct (base64, w*h), rooms[], objects[], doors[], loose[]}`.
  `rect` = Gebäude-Rechteck im Host-Raster; Räume/Objekte/Türen tragen Host-Koordinaten und global eindeutige IDs (`r<id>` bleibt eindeutig
  über alle Ebenen), `level` je Raum/Objekt. Die Legende `struct` hat den Zusatz `"void"` (Kachel außerhalb des Grundrisses, nicht begehbar).
- `buildings[i].level_range` `[min, max]`, `buildings[i].shafts[]`: `{id, kind: "stairs"|"elevator", rect, levels, rooms: {Ebene: Raum-ID}}`,
  bei Mehrfamilienhäusern `flats[]`: `{id, level, name, rooms, door, entry_room, lockable}` (Wohnungstür, `kind: "flat"` in `doors`) und
  `start_flat`; `player_start_level` (Ebene der Startkachel).
- `building:levels` aus OSM bestimmt die Geschosse (n − 1 Obergeschosse), sonst wird nach Typ/Vorlage geschätzt; Keller nach Typ
  (Starthaus und Mehrfamilienhäuser immer). Fiktiver Generator und OSM-Import nutzen dasselbe Modul (`proto/worldgen/levels.py`).

**Server**:
- `state.player.level`, `corpses[].level`, `pets[].level`, `objects[].level` (Standard 0, gilt wie `frame` für `rect`/`tile`).
  `POST /api/move` nimmt `{"tile", "frame", "level"}` (Standard `0`); eine Kachel ohne Raum auf dieser Ebene → `ok: false`.
- `state.building` (nur bei Stockwerken): `{level_range, levels: [{level, name}], shafts: [{id, kind, rect, levels}], elevator_power}`.
- Neue klickbare Ziele (`/api/objects`): `ref.kind` `stairs`/`elevator`, `ref.id` = `"<Schacht>@<Ebene>"` (je Ebene ein Ziel, `level` gesetzt).
  `POST /api/interact/options` liefert die Ziel-Etagen als Optionen („Treppe hinauf: 1. Obergeschoss“, „Aufzug nach: Erdgeschoss“);
  ohne Strom sind alle Aufzug-Optionen `available: false` („Der Aufzug steht – ohne Strom fährt er nicht“), die Treppe geht immer. Ausführen wie
  üblich über `/api/interact/do`; danach steht `state.player` auf der Ebene und der Schachtkachel der Zielebene.
- Sim-Kern: je Raum und Ebene ein Knoten (`Node.level`); der Keller ist **ein** Knoten `cellar` (Schloss „Kellertür“ an der Treppe);
  fremde Wohnungen sind grobe, lockbare Knoten (`flat<id>`, Schloss `flat_<id>`). Treppe: 0,3 min je Stockwerk, mit Last bis ×2,5 aufwärts
  (abwärts 40 % davon) plus Anstrengung (Durst); Aufzug: 0,25 min + 0,08 je Stockwerk, nur bei Strom. Keller: 10–14 °C, Ware hält länger
  (Verderb ×0,6), Leichen verwesen langsamer. Client: zeigt nur die Ebene der Figur (Etagenanzeige links); Klick auf Treppe/Aufzug
  öffnet das Optionsmenü; die Übersicht (G) zeigt Gebäude von außen.

## Hex-Welt: Zellen, Koordinaten, Positionen `{cell, frame, level, tile}` (#88)

Optional (Server `--cells local/saves/welt.sqlite --overview local/overview.sqlite [--extracts local/osm_extracts]`; ohne die
Option bleibt alles wie oben: ein Einzel-Ausschnitt = Sonderfall „eine Zelle“, `--world-file` und Generator unverändert).
Die Welt besteht aus **Zellen** (H3 Stufe 10, ~66 m Kantenlänge, Hex-String als ID), die **bei Bedarf angelegt** und im
Spielstand gespeichert werden (`proto/worldgen/hexworld/cells.py`).

**Koordinatenmodell („Zelle + lokaler Versatz“ im gemeinsamen metrischen System)**
- Gemeinsames System: lokale Projektion um den Start, Meter, x Ost, y Süd; globale Kachel = Meter / `tile_m` (0,25 m).
- Jede Zelle ist ein **normaler Export** (`GET /api/cell/<id>`, Format wie `start_area.json`, 800 × 800 Kacheln, `frames`, `portals`,
  `levels`, Räume, Objekte **in lokalen Kacheln der Zelle** – Frames, Portale und Nav-Code bleiben unverändert je Zelle).
  Zusatz `cell`: `{id, res, start, version, origin_tile: [ox, oy], origin_m, center_m, hex_m: [[x, y] × 6]}`.
  **Globale Kachel = lokale Kachel + `origin_tile`** (ganzzahlig); `hex_m` = Sechseck in globalen Metern; das Raster ist auf Sechseck +
  eigene Gebäude zentriert und umfasst beide. Gebäude tragen `osm` (`w123`/`r123`).
- **Besitz**: Eine Zelle besitzt die Kacheln ihres Sechsecks plus 10 m Hof um ihre **eigenen** Gebäude, abzüglich der Grundrisse fremder
  Gebäude. Alles andere ist **`void`** (Boden `void`, Struktur `void`: nicht begehbar, **nicht zeichnen**). Ein Gebäude gehört der Zelle
  seines Mittelpunkts und wird dort immer ganz erzeugt (Frames, Innenräume, Etagen, Kinderzimmer); berührte Nachbarn sparen den Grundriss
  aus. Straßen/Boden werden aus denselben globalen Daten gemalt und laufen nahtlos über die Grenze, Bäume sind positionsgebunden
  deterministisch. Zeichnen = je Zelle um `origin_tile` versetzt, `void` überspringen.
- Deterministisch aus Welt-Seed + Zell-ID (+ Quelldaten); **einmal angelegt nie neu erzeugt** (Spielstand `CellStore`: `cells` =
  Export, `cell_state` = spätere Änderungen je Zelle/Schlüssel, `meta`). Nur die **Startzelle** (Zelle des Starthauses) hat `player_start`;
  für andere Zellen liefert `GET /api/cell/<id>` die Rastermitte.
- Grenze: ein eigenes Gebäude muss samt 10 m Hof in 200 m passen (sonst wird es massiv gemalt).

**Server**
- `state.player.cell` (+ `corpses[].cell`, `pets[].cell`, `objects[].cell`, `null` im Einzel-Ausschnitt); `state.world` nur im Zellmodus:
  `{mode: "cells", cell, start_cell, cells: [Zell-IDs], pending: [im Hintergrund angelegte]}`.
- `POST /api/move {"tile", "frame", "level", "cell"}`: `cell` = Zelle, deren Raster die Kachel meint (Standard: aktuelle; unbekannte/nicht
  angelegte → 400). Liegt die Kachel (global) im Sechseck einer **anderen** Zelle, rechnet der Server sie in deren Raster um (legt die
  Zelle ggf. sofort an) und setzt `state.player.cell`. Die Sim-Weltgraph-Kanten zwischen Zellen: Luftlinie × 1,35.
- `GET /api/world` → `{mode: "area"}` bzw. `{mode: "cells", start_cell, cells, pending, tile_m, size}`.
- `GET /api/cells` → `{start_cell, cells: [{id, origin_tile, center_m, start, frames, buildings: [{id, type, osm}]}], pending, errors}`.
- `GET /api/cell/<id>[?create=1]` → Export der Zelle (404, wenn nicht angelegt und ohne `create`).
- `POST /api/cells/materialize {"cells": [...] | "building": "w123" | "poi": "n123" | "around": "<Zelle>", "ring": 1}` →
  `{new, cells}`. **Anlegen nach Ort**: Gebäude/POI legt **alle** vom Gebäude berührten Zellen an (z. B. ein Baumarkt über mehrere Felder).
- `GET /api/places?kind=supermarket|pharmacy&limit=5` → grobe Orte aus der Übersicht (`id`, `type`, `cell`, `dist_m`, `xy_m`,
  `materialized`): „nicht angelegte Orte“ mit Gebäudetyp und Entfernung.
- **Vorausladen**: bei `GET /api/state` und jedem Zug prüft der Server, welche Nachbarzellen weniger als 45 m von der Figur entfernt sind
  (Abstand zum Sechseck), und legt sie in einem Hintergrund-Thread an (keine Doppelaufträge, Fehler in `errors`); der Spielzug wartet
  nicht. Neu angelegte Zellen bekommen einen Geländeknoten `cell_<id>` im Weltgraph (`World.sync_cells`).
- Sim-Kern (`proto/housesim/world.py: build(seed, cells=…)`): Starthaus aus der Startzelle, Nachbarhäuser/Supermarkt/Apotheke aus
  **allen** angelegten Zellen (fehlt ein Pflichtort, wird er aus der Übersicht gesucht und nach Ort angelegt; sonst Ersatzgebäude), je
  Zelle ein Raster-Kontext (Wegfindung in der Zelle, zwischen Zellen Luftlinie × 1,35). `Node.cell` ist die Zelle des Knotens.

**Client** (`client/src/cells.ts`): beim Start `GET /api/world`; im Zellmodus Detail der Zelle der Sitzung (`state.player.cell`, sonst
Startzelle) per `GET /api/cell/<id>?create=1`. Klick auf eine `void`-Kachel (andere Zelle) → `POST /api/move {tile, cell}`; wechselt
`state.player.cell`, lädt der Client die Seite neu (Sitzung läuft serverseitig weiter, `sessionStorage` überspringt den Dialog).
**Mehrzellen-Ansicht (#90)**: Der Client zeichnet alle angelegten Zellen in der Nähe der Figur (Mitte < 200 m, ab 450 m wieder verworfen) in
einem Bild: je Zelle um `cell.origin_tile` versetzt, `void`-Kacheln übersprungen (`client/src/celllayer.ts`, `cells.ts: CellLoader`). Nachbarn
laden Frames lazy und zeigen Dächer; Logik (Navigation, Objekte, Figur) hängt an der **aktiven** Zelle. Die Begehbarkeit der aktiven Zelle
nimmt auf ihren `void`-Kacheln die Begehbarkeit der Nachbarzelle, die sie besitzt. Betritt die Figur (draußen, Ebene 0) eine Kachel, die eine
geladene Nachbarzelle besitzt, wird diese aktiv (Koordinaten, Kamera und Versatz werden umgerechnet, kein Neuladen) und der Client meldet
`POST /api/move {tile, cell: <neue Zelle>}`. Zellwechsel durch den Server (Reise, Freitext) ohne Zielposition in der Nähe laden/legen die Zelle
an (`/api/cell/<id>?create=1`) und stellen die Figur auf `state.player.tile`. Klick auf ein Ziel jenseits der Grenze läuft bis zum Rand und
setzt nach dem Wechsel zum Ziel fort. Übersichtskarte (Taste K / Knopf „Karte“): siehe „Übersichtskarte-API (#90)".

## Reisen über das Straßennetz (#89)

Nur in der Hex-Welt (Server mit `--cells`). Der Client fragt nur; **Route, Dauer, Kosten, Sperren und Ereignisse entscheidet
allein der Sim-Kern** (`proto/housesim/travel.py`, deterministisch aus Seed und Kante, kein LLM). Im Einzel-Ausschnitt ist Reisen
„nicht verfügbar“: `plan`/`GET /api/travel` liefern `available: false` + `reason`, `go` liefert `ok: false, available: false`.

**Ziel** (in `plan` und `go`, genau eines): `{"place": "w123" | "n123"}` (Gebäude/POI aus `GET /api/places`), `{"cell": "<Zell-ID>"}`
oder `{"lat": .., "lon": ..}`. Unbekannter Ort → 404, fehlendes/ungültiges Ziel oder `mode` → 400.

### `GET /api/travel` → Zustand für die Karte (keine Zeit)
`{available, reason, position: {cell, lat, lon}, vehicles: [{id, kind: "car"|"bicycle", cell, lat, lon, nearby, model?, fuel_level?,
fuel_l?, capacity_l?, l_per_100km?, has_key?}], carried_fuel_l, has_car_key, bike_in_pack, trips: [{t, mode, to, minutes, km, fuel_l, events, arrived}]}`

### `POST /api/travel/plan` `{Ziel…, "mode": "foot|bicycle|car"?}` → Plan (nur lesend, keine Zeit)
```json
{"available": true, "reason": null, "origin": {"cell", "lat", "lon"},
 "destination": {"kind": "place|cell|point", "id", "cell", "lat", "lon", "type", "name", "materialized": false},
 "air_m": 8157.9, "recommended": "car" | null,
 "modes": {"foot|bicycle|car": {
   "mode", "available": true, "reason": null | "kein Auto in der Nähe" | "kein Autoschlüssel" | "Treibstoff reicht nicht: …" | "Der Weg ist versperrt, …",
   "distance_m", "minutes", "polyline": [[lat, lon], …] (≤ 400 Punkte),
   "costs": {"hunger", "thirst", "sleep", "fuel_l"}, "after": {"hunger", "thirst", "sleep"}, "warnings": ["Danach sehr niedrig: Durst"],
   "detour": {"extra_m", "extra_min", "blocked": [{"eid", "hw", "kind", "lat", "lon"}]},
   "fuel": {"need_l", "tank_l", "canister_l", "capacity_l"} (nur Auto), "vehicle": "car1"|"bike1"|null}}}
```
Ohne `mode` alle drei; Modi ohne Fahrzeug tragen nur `mode/available/reason`. `costs` sind Abnahmen der Bedürfnisse (0..1-Skala
wie `status.*`), `after` die Werte danach. `detour.blocked` = Sperrstellen auf der **direkten** Route (mit Ort und Art); die Route in
`polyline` umgeht sie, `extra_min` ist der Zeitverlust (`extra_m` kann negativ sein, wenn die schnellere Ausweichroute kürzer ist).

### `POST /api/travel/go` `{Ziel…, "mode": "foot|bicycle|car"}` → Fahrt ausführen
`{ok, reason, died, arrived, minutes, narration, events: [Event kind "travel"], travel: {…, arrival}, travel_events: [{kind: "travel", id, text,
at_min, lat, lon}], state}`. `ok: false` (Modus nicht möglich, Ziel schon hier, Ziel nicht anlegbar) bucht nichts. Bei `arrived: true`:
`travel.arrival = {cell, tile: [x, y], node, node_name, new_cells: [..], destination}`; `state.player.{cell, tile}` zeigen den neuen
Standort, der Client lädt wie beim Zellwechsel (`/api/cell/<id>?create=1`) die Zielzelle. Zusätzlich `travel.distance_m`, `fuel_used_l`,
`fuel_left_l` (Auto), `detour`, `extra_event_min`.

**Kostenmodell (Sim-Kern):** Fuß 4,5 km/h, Rad 14 km/h (nur Kanten mit `foot`), Auto je Straßenklasse (35–110 km/h × 0,8 für Wracks,
Einbahnstraßen beachtet). Last bremst Gehen wie `Sim.edge_cost` (+50 % bei voller Last), Rad halb so stark, Auto gar nicht. Zu-/Abgang
(Tür ↔ nächster Straßenknoten) zu Fuß. Zeit und Bedürfnisse bucht `Sim._advance` (Hunger/Durst/Schlaf; Durst zusätzlich je Fuß-km, Rad 0,7×,
Auto nur Zugang). **Auto** braucht ein Fahrzeug im Umkreis von 150 m (`vehicles[].nearby`), den Schlüssel („car“ am Schlüsselbund) und
Treibstoff: Verbrauch/h aus der Objekt-DB bei 40 km/h Reisetempo gibt l/km; fehlt Sprit im Tank, werden `fuel_canister` (10 l) vor der
Abfahrt nachgefüllt (4 min je Kanister). Treibstoff ist kein Ledger-Gegenstand (`stats_f.fuel_burned_l`); das Auto steht nach der Fahrt am Ziel.
**Sperren:** je Kante deterministisch aus (Seed, Kante) („liegengebliebene Autos“, „umgestürzter Baum“ …); das Auto trifft sie viel häufiger als
Rad/Fuß (Fuß-Sperren ⊂ Rad-Sperren ⊂ Auto-Sperren). Die Route weicht aus; gibt es keinen Umweg, ist der Modus `available: false`.
**Ereignisse** (`proto/housesim/data/travel_events.json`, datengetrieben, gewaltfrei): Wirkungen nur Verzögerung, Stimmung, Fund am Straßenrand
(Ledger-Quelle `roadside`), Lebenszeichen; deterministisch je Fahrt, höchstens 4; ihre Position (`lat`, `lon`) liegt auf der Route.
**Ankunft:** die Zielzellen werden angelegt (alle vom Gebäude berührten, `materialize_place`), der Weltgraph nachgezogen (`sync_cells`), die Figur
steht an der Haustür des Zielgebäudes (bei Zelle/Koordinate/POI nahe dem Ziel auf freier Kachel).

## Fahren (#97)
Nur in der Hex-Welt (Server mit `--cells`). Fahrzeuge sind die freien Export-Objekte aus #93; **Fahren, Verbrauch, Festfahren und Ankunft entscheidet allein der
Sim-Kern** (`proto/housesim/drive.py`, Gelände-Rechenkern `driveterrain.py`, HTTP `drive_api.py`; deterministisch aus Seed, kein LLM). Die Fahrzeug-ID ist
`"<Zell-ID>:o<Objekt-ID>"` (zugleich die Behälter-ID in `/api/interact` und `/api/objects`, `kind: "container"`). Fahrzeuge in der Startzelle haben bis zur ersten Fahrt
keinen Sim-Behälter (Bestand aus #92/#93); beim Wegfahren wird er angelegt.

**Ablauf:** hinlaufen -> `enter` (Schlüssel/Schloss) -> startklar machen (Schlüssel, `hotwire`, `jump`, `refuel`) -> Ziel wählen (`plan`) -> `go` -> am Ziel steigt die
Figur aus, das Fahrzeug bleibt „dein“ Fahrzeug (`vehicle`) und steht dort. Im Fahrzeug sitzend kann die Figur nicht laufen (`POST /api/move` -> 409); bei
`state.drive.in_vehicle` blendet der Client das Figur-Sprite aus.

### Zustand
`state.drive = {in_vehicle: bool, vehicle: "<id>" | null}` (nur Hex-Welt). `/api/objects`: bei fahrbaren Fahrzeugen zusätzlich `vehicle: {drivable, locked, mine, stuck}` ->
Client bietet im Kontextmenü „Einsteigen / Fahren“ an.

`GET /api/drive` -> `{available, reason, in_vehicle, vehicle: {id, type, cell, x, y, w, h, angle, unit: "l"|"kwh", capacity, level (0..1), amount, locked, key_in, wired, stuck,
flat (null = noch unbekannt), moved, start: {key, wired, flat, empty, locked, can_hotwire, p_hotwire, hotwire_tool, leads, can_jump, can_break_in, key_spot}, pumps: [..],
cargo_kg, seats}, passengers, canister_l, moved: {id: {cell, x, y, w, h, angle}}, trips: [..]}`.

### Aktionen (alle Zeit-Züge, Antwort `{ok, reason, narration, events, result, drive, state}`)
- `POST /api/drive/enter {vehicle}`: einsteigen (Figur höchstens 10 m entfernt). Verschlossen ohne Schlüssel -> `ok: false`.
- `POST /api/drive/breakin {vehicle}`: aufbrechen (Brecheisen/Hammer/Schraubenschlüssel; 3 min, laut; Chance nach Kraft des Werkzeugs, deterministisch je Versuch).
- `POST /api/drive/hotwire {vehicle?}`: kurzschließen (Schraubenzieher/Zange/Schraubenschlüssel + Fähigkeit Mechanik/Elektrik; 10 min je Versuch; Elektroautos gar nicht).
- `POST /api/drive/jump {vehicle}`: Starthilfe bei leerer Starterbatterie (`vehicle_jump_leads` + zweites Fahrzeug < 20 m mit gutem Akku oder Ersatzbatterie `car_starter_battery`; 8 min).
  Die Starterbatterie ist je Fahrzeug einmal ausgewürfelt (Chance 25 % + 3 % je Tag seit Ausbruch).
- `POST /api/drive/refuel {vehicle, source: "canister"|"pump"}`: tanken aus Kanistern im Gepäck (`fuel_canister`, 10 l, 4 min je Kanister) oder an einer Zapfsäule
  (`fuel_pump` im Umkreis von 25 m, braucht Strom, Vorrat je Säule endlich 300–4000 l). E-Autos laden hier nicht.
- `POST /api/drive/unstick {vehicle?}`: festgefahrenes Fahrzeug befreien (25 min, mit Schaufel 12 min; nach 3 Versuchen sicher).
- `POST /api/drive/leave`: aussteigen.
**Schlüssel:** das eigene Haushaltsauto (nächstes Auto am Starthaus) öffnet/startet mit dem Schlüsselbund. Sonst: `key_in` (Schlüssel steckt), Gegenstand `car_key`
(entsteht nur beim ersten Öffnen eines Behälters in einem Haus < 80 m vom Fahrzeug, Ledger-Quelle `vehicle_key`) oder Kurzschließen.

### Fahrt planen und ausführen
Ziel wie bei Reisen: `{"place": ..}` | `{"cell": ..}` | `{"lat": .., "lon": ..}`. Modus `mode`: `road` (Straßengraph, umfährt Sperren und Unfallszenen mit >= 2 Wracks aus #93),
`offroad` (Raster-A* querfeldein; Straßen zählen nur als fester Weg) oder `mixed` (Raster mit Straßentempo).
- `POST /api/drive/plan {Ziel…, mode?}` (nur lesend, ohne `mode` alle drei; nur wenn die Figur im Fahrzeug sitzt) -> `{available, reason, ready, ready_reason, vehicle, start,
  destination, modes: {road|offroad|mixed: {mode, label, available, reason, distance_m, minutes, polyline [[lat, lon], …], polyline_m [[x, y], …], fuel: {unit, need, have,
  capacity, range_km, per_100km}, stuck_p, noise: "leise|mittel|laut", classes: {"Wiese": 0.6, …}, warnings, detour (nur road)}}, recommended}`.
  `polyline_m` = globale Meter (x Ost, y Süd) wie die Übersichtskarte; Gelände ≤ 12 km Luftlinie.
- `POST /api/drive/go {Ziel…, mode}` -> wie Reisen: `{ok, reason, narration, events, travel_events, arrived, stuck, died, minutes, result: {distance_m, energy_used, unit, fuel_left,
  polyline, polyline_m (bis zum Ziel bzw. Festfahr-Punkt), vehicle, arrival: {cell, tile, node, destination, new_cells}}, state}`. `ok: false` bucht nichts. Bei `stuck: true`
  (nur Gelände/Schnee) steht das Fahrzeug am Festfahr-Punkt (`arrival`), die Figur sitzt weiter drin, bis `unstick` gelingt. Der Client lädt danach die Welt neu (Fahrzeug an neuer Stelle).

**Modell (Sim-Kern):** Profile je Typ (`driveterrain.PROFILES`: Tempofaktor 0..1 je Boden, 0 = gesperrt): Pkw/Transporter/Lkw/Motorrad nur Straße, Feldweg, Wiese und Acker
(Wald, Wasser, Gebäude, Zäune/Grundstücke, Mauern sperren), Traktor zusätzlich Gebüsch und durch Zäune, Bagger/Radlader langsam, aber geländegängig (Bagger auch Mauern).
Gelände aus Übersichts-DB (Landnutzung, Gewässer, Gebäude, Straßengraph; Wohngebiete = Grundstücke mit Zäunen) und, wo Zellen angelegt sind, aus dem Zell-Export (Mauern, Zäune,
Hecken, Bäume, befestigter Boden). Naturmodell #96: Nässe und Schnee bremsen weichen Boden und erhöhen die Festfahr-Gefahr (stärker bei wenig Grip). Verbrauch = l bzw. kWh je 100 km
(Pkw 7, Transporter 10,5, Lkw 28, Traktor 22, Motorrad 4,5, E-Auto 17 kWh …) × Bodenfaktor (Wiese 1,5, Acker 1,8, Gebüsch 2,2 …) × (1 + 0,3 × Ladung); Ladung = Inhalt des
Fahrzeugbehälters + Traglast der Figur gegen die Ladefläche. Festfahren: Gefahr je km je Boden × (1 − Grip) × Wetter, gezogen deterministisch aus (Seed, Fahrzeug, Fahrtenzähler).
Lärm geht als Signal an `Sim._make_noise` (Überlebende können ihn hören). Ereignisse unterwegs wie beim Reisen (`data/travel_events.json`, Modus „car“).
**Bilanz:** Treibstoff/Akku stehen in einer eigenen Bilanz (`sim.drive["fuel"]`, Quellen `initial`/`canister`/`pump`, Senke `burn`); `Sim.audit()` prüft Tanks == Quellen − Senken.
Mitfahrer: folgende Haustiere (`passengers`); Sitze je Typ in `drive.SPEC`.

### Bewegte Fahrzeuge im Zell-Export
Der Export wird nie verändert; `GET /api/cell/<id>` legt `sim.drive` darüber: ein weggefahrenes Fahrzeug fehlt in seiner Ursprungszelle und steht in der Zielzelle als Objekt mit
`id` = 1 000 000 + Original-ID, `vid` = Fahrzeug-ID, `moved: true`, neuem `x/y/w/h/angle`; Fahrzeuge mit geändertem Zustand tragen `vid` und aktuelle `vehicle.fuel|battery`, `locked`,
`key_in`, `stuck`. Der Behälter (Beute, Ladung) wandert mit (`/api/objects` zeigt die neue Position). Die Abweichungen stehen im Spielstand (#91); nach dem Laden setzt
`drive.reapply` die Behälter an ihre Orte.

## Smartphone-Overlay (#75)
Aufbereitung in `proto/housesim/phone.py`; der Client (`client/src/phone.ts`) zeigt nur an. **Jede Handlung ist eine
Sim-Kern-Aktion** über `Game.interact` (ein Zug: Zeit, Akku, Chronik, Diagnose-Log; Erzählung nur als Vorlage, nie LLM –
der Wortlaut des Spielers/der Nachrichten bleibt unverändert). Angezeigt wird nur, was die Figur durch solche Aktionen schon
*gesehen* hat (`phone_seen`, `social_seen`, `news_read`, `calls`).

### `GET /api/phone` → `Phone` (nur lesend, keine Zeit)
```json
{"available": true, "reason": null, "reason_code": null | "dead" | "no_phone" | "battery_empty",
 "battery_pct": 80 | null, "charging": false, "clock": "07:00", "day": 0, "flashlight": false,
 "network": {"mobile": 0.6, "internet": 0.9, "wifi": true, "online": true, "bars": 0..4, "label": "Kein Netz|Netz ohne Internet|WLAN verbunden|Verbunden"} | null,
 "apps": [{"id": "messages|calls|social|news|flashlight|settings", "name": "Nachrichten", "badge": 6}],
 "unread": {"messages": 6, "social": 14}, "can_charge": true, "can_charge_reason": null}
```
Ohne Handy (`no_phone`): `battery_pct`/`network` null. Leerer Akku: `available:false` (schwarzer Bildschirm); Laden geht trotzdem.
`charging` ist immer `false` (Laden ist eine Zeit-Aktion, kein Dauerzustand). `can_charge`: zu Hause mit Strom (Powerbank gibt es im Sim nicht).

### `POST /api/phone/open` `{"app": "messages"}` → `{ok, reason, minutes: 0, narration: null, events: [], phone, state, content}`
Kostet nichts; `content` = bereits Gesehenes der App (`null`, wenn das Handy nicht benutzbar ist; unbekannte App: 400).
- `messages`: `{threads: [{from, kategorie, messages: [{id, wann, text}]}], unread}`
- `calls`: `{contacts: [{target, name, last_message?}], calls: [{idx, clock, day, target, name, kind, text}] (neueste zuerst), last_call, emergency_numbers}`.
  `last_message` nur bei Familie und nur, wenn die Nachricht gelesen ist. Familienkontakte kommen aus den Datenquellen (Mama/Papa/Schwester).
- `social`: `{channels: [{id, name}], feed: [{id, sid, von, kind, kanal, channel, wann, clock, day, t, text, bitte?: {id, art, frist, stand, sid}}]
  (neueste zuerst), my_posts, my_answers, profiles, reply_targets: [{sid, name}], unread, online, post_kinds, max_text}`
- `news`: `{items: [{id, source, title, text, clock, day}], online}`
- `settings`: `{battery_pct, hours_active, hours_standby, charge_per_hour_pct, can_charge, can_charge_reason, charge_options, network}`
- `flashlight`: `{on, note}`

### `POST /api/phone/action` `{"app", "action", "params"}` → `{ok, reason, minutes, battery_delta_pct, narration, events, phone, state, content}`
`action` darf auch als `"app.action"` kommen. `ok:false` + `reason` bei Sim-Kern-Ablehnung (nichts gebucht); unbekannte App/Aktion
oder ungültige Parameter: 400. `content` ist der Inhalt der betroffenen App nach der Aktion.

| Aktion | Parameter | Sim-Aktion | Zeit |
|---|---|---|---|
| `messages.read` | `all?` | `info phone_messages` (neu angelegte Definition `phone_messages_read`) | 1,5 min, je Blick höchstens 4 neue |
| `calls.dial` | `contact` (z. B. `family:Mama`, `emergency`) **oder** `number` (112/110/911 → Notruf, sonst `unknown`) | `call_number` | Ausgang aus `call_outcomes.json` (1–5 min); klingelt ins Leere, nie eine lebende Antwort |
| `social.read` | `channel?` (nur Anzeigefilter im Client) | `social_media` | 3 min |
| `social.post` | `text` (≤ 600), `channels` (≥ 1 aus `nachbarschaft|regional|ueberregional|international|alle`), `language?` (`de|en|other`), `kind?` (`lebenszeichen|suche|hilfe_angebot|frage_lage`) | `post_social` (Text als `wortlaut`) | 3 min + 1 je weiterem Kanal |
| `social.reply` | `request_id` **oder** `thread`/`sid` (nur Gelesene), `answer?` (`zusagen|auskunft|ablehnen|nachricht`), `text?` | `reply_social` | 3 min |
| `news.read` | – | `info news` (`phone_news_read`) | 3 min |
| `settings.charge` (auch `charge`) | `minutes` 15–180 (60) | `phone_charge` | Dauer; +50 %/h, nur zu Hause mit Strom |
| `settings.flashlight` (auch App `flashlight`) | `on` | keine (nur Darstellung) | 0 – der Sim-Kern kennt kein Licht |

Akku: jede Handy-Zeit läuft über `sim.phone_use` (Online-Rate 30 %/h, `battery_delta_pct` im Ergebnis). Fail-fast mit Grund und
ohne Buchung: kein Handy, Akku leer (außer Laden), kein Internet (`social.read/post/reply`, `news.read`: „Keine
Internetverbindung.“), keine Steckdose/kein Strom (Laden). Nachrichten lesen geht offline; Anrufen ohne Netz liefert das Datenergebnis
`kein_netz`. Das Handy-Telefonbuch kennt nur die Datenquellen-Kontakte (Haushaltsmitglieder sind keine Kontakte).

### Client
Taste **M** oder Knopf „Handy (M)“ (Zähler = Ungelesenes) öffnet das Overlay, Esc/M/× schließt; offen sperrt es die Spieltasten,
Tippen im Handy blockiert sie ebenfalls. Der Client holt `GET /api/phone` nach jeder Zustandsänderung. Apps: Nachrichten (Chats,
„Neue Nachrichten abrufen“), Telefon (Kontakte, Wählfeld, Anrufliste), Social (Kanalfilter, Feed aktualisieren, Schreiben mit
Kanalwahl, Antworten, Zusagen/Auskunft/Ablehnen bei Bitten, „Meine Beiträge“), News, Taschenlampe, Einstellungen (Akku, Laden).
Jede Aktion zeigt „…“, dann „Erledigt · n min · Akku −x %“ bzw. den Grund; die Erzählung steht zusätzlich im Protokoll.
Mock (`?mock=1`) hat Handy-Endpunkte mit Scheindaten.

## Übersichtskarte-API (#90)
Vektordaten für eine Papierkarten-Ansicht (`proto/housesim/overview_api.py`, nur lesend, nur im Zellmodus; sonst 404 `{"error"}`).
Alle Koordinaten sind **globale Meter** wie im Spiel (x Ost, y Süd, `GlobalFrame`). Gelesen wird die Übersichts-DB über eine **eigene**
Nur-Lese-Verbindung (kein Konflikt mit dem Generator). Es gehen nur Typ-Vokabular und IDs raus, nie OSM-Namen oder andere Tag-Werte.

- `GET /api/overview?x0=&y0=&x1=&y1=&z=` (Box in globalen Metern, `z` 0..3; Box-Kante je Stufe höchstens 600 / 2500 / 10000 / 60000 m,
  sonst 400). Antwort (kompakt, `Cache-Control: max-age=60`, Server-LRU 64):
  `{z, u, res, bbox, roads, buildings, areas, pois, cells}`; Koordinaten als **ganze Zahlen in Einheiten `u` Meter**
  (`u` = 0,1 / 1 / 4 / 16 für z0..z3), außer POIs (Meter, 1 Nachkommastelle).
  - `roads`: `{klasse: [[x,y,x,y,…], …]}`, Klassen `motorway trunk primary secondary tertiary minor service path`.
  - `buildings`: `[{id: "w123", t, a: m², p: [x,y,…]}]`, Ring ohne wiederholten Schlusspunkt; `t` = `house apartments garage shed retail industrial public farm roof other`.
  - `areas`: `{art: [[x,y,…], …]}`, Arten `water river stream wood grass farmland residential industrial park pitch scrub`; Flächen = Ringe,
    `river`/`stream` = offene Linien.
  - `pois`: `[{id, t: "<art>:<wert>", x, y}]` (shop/amenity/craft/office/man_made/power/entrance/water), nach Stufe gefiltert.
  - `cells`: `[{id, p: [x,y × 6]}]` Hexfelder der Stufe `res` (10/9/8/8; bei z3 nur bis 2500 Felder, sonst leer).
  - Detail je `z`: z0 alles (Vereinfachung 0,4 m); z1 ohne Fuß-/Dienstwege, Gebäude ≥ 40 m² (1,5 m), Flächen 4 m; z2 Gebäude ≥ 800 m²,
    nur Wasser/Wald/Acker/Wiese/Siedlung/Gewerbe, POIs nur große Läden/Apotheke/Tankstelle/Klinik/Wasser (6 m / 25 m); z3 nur Hauptstraßen
    (bis secondary), Wasser und große Flächen (120 m), keine Gebäude/POIs. Obergrenzen: 6000 Wege, 4000 Gebäude, 1500 Flächen, 800 POIs
    (es fallen die kleinsten weg). Messwerte (Stadtgebiet, Radius 25 km): z0 ~90 KB / 0,1 s, z1 ~300 KB / 0,2 s, z2 ~180 KB / 0,5 s, z3 ~150 KB / 1 s.
- `GET /api/overview/state` → `{player: {x, y, cell} | null, start_cell, cells: [angelegte Stufe-10-Zellen], c9, c8 (Eltern angelegter Zellen), pending}`.
- `GET /api/overview/cell/<id>` (Stufe 8/9/10, sonst 400) → `{id, res, center: [x, y], type, counts: {buildings, roads, pois: {art: n}},
  dist_m}` plus `materialized` (Stufe 10) bzw. `materialized_count`/`children` (angelegte Stufe-10-Kinder) und `children_total`.
  `type`: `water`, sonst häufigste Gebäudegruppe, sonst Flächenart, `road` oder `open`.
- `GET /api/overview/building/<bid>` → `{id, type (Spiel-Vokabular), group, area_m2, center, cell, cells, materialized (alle berührten
  Zellen angelegt), dist_m, poi_types}`; unbekannt: 404. Anlegen weiterhin über `POST /api/cells/materialize {"building": bid}`.
- `dist_m` = Luftlinie in Metern von der Figur, ohne Sitzung von der Mitte der Startzelle.

## Photovoltaik (#84)
Eisernes Prinzip: nur der Sim-Kern (`proto/housesim/pv.py`) rechnet und ändert Zustand; Geometrie kommt aus dem Export.

**Export** (`pv` im Zell-Export, nur OSM-Quelle; Kacheln des Rasters, Längen in Kacheln; Extrakt-Cache `EXTRACT_VERSION` 3):
```json
{"pv": {"roofs":  [{"osm": "w123", "building": 7, "kwp": 9.9, "source": "osm|est|sim", "tilt": 32.0, "az": 180.0, "year": null,
                    "arrays": [{"x": 424.0, "y": 424.0, "ang": 0.0, "w": 44.0, "h": 11.5, "cols": 11, "rows": 2}]}],
        "fields": [{"id": "w9201", "kwp": 1500.0, "tilt": 25.0, "az": 180.0, "arrays": [...]}]}}
```
- `array`: gedrehtes Rechteck um (`x`,`y`) (Mitte), Drehung `ang` Grad (lokale u-Achse), Maße `w`,`h`, Modulraster `cols`×`rows`.
- OSM: `generator:source=solar` (+ `power=generator`, Knoten oder Fläche), `power=plant`+`plant:source=solar`; Dachanlage bei
  `generator:place=roof` oder Lage im Gebäudeumriss, sonst Fläche ≥ 150 m² = Freifläche (Ost-West-Tische, je Zelle der Anteil,
  dessen Reihenmitte in der Zelle liegt; `kwp` je Zelle anteilig). Leistung aus `generator:output:electricity`, sonst aus der
  Modulfläche geschätzt (`source` `est`); ohne OSM-Anlage entstehen deterministisch ein paar Dachanlagen (`sim`, nach Gebäudetyp).
  Ausrichtung: Satteldach nach der Südseite (`roof:direction`/`roof:orientation`/`roof:angle` werden beachtet), Flachdach aufgeständert nach Süden.
- Alte gespeicherte Zellen ohne `pv` bleiben gültig (keine Anlagen).

**State** `pv`: `{"here": null | {kwp, w, w_possible, battery_kwh, battery_pct, island, island_inverter, switch, grid, powered, source, tilt, az, snow_cover},
"fields": [{id, kwp, w}]}` — `here`: Anlage des Gebäudes der Figur (Starthaus über die Heimat-Knoten), `w` = aktuelle Leistung (0 bei
Netzausfall ohne Inselbetrieb), `w_possible` = was die Sonne liefern würde, `grid` = öffentliches Netz da, `powered` = Gebäude hat Strom.
`fields`: Freiflächen der aktuellen Zelle (höchstens 8). `status.power`/`building.elevator_power` folgen `sim.power_ok()`
(Netz **oder** Inselbetrieb der Anlage am Ort).
- Ertrag: `kWp · G/1000 · 0,8 · pv_factor(Bewölkung) · (1 − Schnee)`, `G` = Klarhimmel-Einstrahlung auf die Modulebene aus Sonnenhöhe/-azimut
  und Neigung/Ausrichtung (Nacht 0); Schnee deckt ab 2 cm alles zu.
- Speicher (nach Gebäudetyp/Alter/Größe wahrscheinlich), Akku wird aus Überschuss geladen und deckt nachts die Hauslast (450 W).
  Nach Netzausfall schaltet ein normaler Wechselrichter ab (kein Strom im Haus). **Inselbetrieb** (`island`): inselfähiger Wechselrichter
  (selten) oder Speicher + Umschalter (`switch`); dann Strom, solange PV ≥ 150 W oder der Akku Reserve hat.
- `POST /api/pv/install {"kind": "island_inverter" | "transfer_switch"}` → `{ok, text, pv, state}`: rüstet die Anlage am Ort nach; verbraucht
  `solar_inverter` bzw. `transfer_switch` + ein Kabel (`inverter_cable` …), braucht Schraubenzieher oder Zange, kostet 120/60 min.
  Die Teile liegen selten in Baumarkt-/Elektrohandel-Regalen (`hardware_shelf`, `electronics_shelf`).
- `GET /api/objects`: Zielart `pv` (`ref.id` `pv:<Schlüssel>`, `state` z. B. „1,8 kW, Akku 60 %, Inselbetrieb möglich“, `pv` = wie `state.pv.here`);
  nur zur Anzeige (keine Optionen, Umbau über `/api/pv/install`).
- Spielstand: Akku, Zeitstempel und Umbauten stecken in `Sim.pv_state` (#91, kein neues Format).
- Client (`client/src/pv.ts`): dunkelblaue Modulraster mit Rahmen und Fugen auf den Dächern (blenden mit dem Dach aus, wenn man drin ist) und Modulreihen
  der Freiflächen; Schnee (`ground.snow_cm`) deckt weiß ab, dezenter Glanz nach Sonnenstand; nur bei Änderung neu gezeichnet, außerhalb des Bilds/in der Übersicht ausgeblendet.

## Wasserquellen (#85)
Detail-Export (Zelle bzw. OSM-Ausschnitt) enthält `water_sources: [{id, type, x, y, props}]` (Kacheln des Rasters; nur Typ-Vokabular, nie Namen).
`type`: Entnahme `well spring drinking_water fountain hydrant stream river pond lake`, Infrastruktur `water_tower pumping_station reservoir_covered`.
`props`: `pump` (`manual|powered|none`, nur `well`), `flowing`, `drinkable` (Beschilderung), `hydrant` (`pillar|underground|wall|pipe`), `area_m2`.
Brunnen, Trinkwasserstelle, Hydrant und Zierbrunnen stehen zusätzlich als freie `objects` (`well_hand well_pump well_open drinking_fountain hydrant fountain_deco`, ohne Sprite: Platzhalter).
Interaktion: neue Zielart `water` (`/api/interact`, ID `water:<id>`; `state` = `sauber|trüb|faulig|läuft|versiegt`), Aktionen `draw_water` und `treat_water`, Gegenstände `water_good|murky|foul|filtered|boiled|purified`.
Alte gespeicherte Zellen ohne `water_sources` bleiben gültig (keine Quellen); neue Zellen und der Extrakt-Cache (`EXTRACT_VERSION` 2) enthalten sie.

## Fahrzeuge (#93)
Zell-Export (Hex-Welt, nur OSM-Quelle) enthält zusätzlich zu den Garagen-Autos **freie Fahrzeuge** in `objects` (`building` -1, kein `frame`;
`--source gen` und der Einzel-Ausschnitt bleiben unverändert). Typen (`type`, Größe Breite x Länge in m, `loot_tag` = Typ):
`car` 1,8x4,5, `car_electric` 1,85x4,6, `van` 2,0x5,5, `truck` 2,5x9,5, `tractor` 2,4x4,5, `farm_trailer` 2,4x6,0, `excavator` 2,6x6,5,
`wheel_loader` 2,6x7,0, `motorcycle` 0,8x2,1, `bicycle` 0,6x1,8 (`blocks` false, nur das Fahrrad). Zusatzfelder je Fahrzeug:
```json
{"id": 412, "type": "car", "x": 301, "y": 240, "w": 18, "h": 7, "blocks": true, "building": -1, "room": -1,
 "loot_tag": "car", "contents": [{"item": "flashlight", "count": 1}],
 "angle": 90, "size_m": [1.8, 4.5],
 "vehicle": {"fuel": 0.42, "battery": null, "tank_l": 50, "battery_kwh": null, "locked": false, "key_in": false,
             "doors_open": false, "scene": "street", "charge_cable": false}}
```
- `angle`: Grad im Uhrzeigersinn, 0 = Front nach Norden (oben), 90 = Front nach Osten; Drehpunkt = Mitte des Rechtecks. Nahe Himmelsrichtungen (±5°) sind gerastet.
- `x/y/w/h` (Kacheln) = **achsenparallele Umschließungsbox** des gedrehten Fahrzeugs (Sim-Kern/Klickraster kennen nur Rechtecke); `size_m` = echte
  Größe `[Breite, Länge]` für Sprite/Platzhalter, unabhängig von der Drehung. Der Client zeichnet bei gesetztem `angle` mit `size_m` um die Boxmitte gedreht.
- `vehicle.fuel`/`battery`: Füllstand 0..1 (Verbrenner bzw. E-Auto; `null` bei Anhänger/Fahrrad bzw. dem anderen Antrieb), `tank_l`/`battery_kwh`
  Kapazität. Deterministisch; etwa 30 % sind leer (nach dem Ausbruch). `locked` (Türen/Lenkradschloss), `key_in` (Schlüssel steckt, nur bei
  `locked` false, selten), `doors_open` (v. a. Unfall/Flucht), `charge_cable` (E-Auto: Ladekabel vorhanden).
- `vehicle.scene`: `street` (Straßenrand/vereinzelt), `lot` (Parkplatz-Stellplatz), `yard` (Gewerbe/Hof), `site` (Baustelle), `crash` (Unfall an Kreuzung,
  quer, Türen teils offen), `flight` (stehengelassenes Fahrzeug am Verkehrsknoten).
- `contents`: wie bei allen Behältern (feste Tabellen mit Gegenständen, die der Sim-Kern kennt; nichts ist erfunden). Das Plündern selbst läuft über den
  allgemeinen Behälter-Weg (`loot_tag` + `contents`), Fundorte im Katalog siehe `proto/housesim/catalog.py` (`SLOTS`): seit #95 hat jedes Fahrzeug eine **eigene kleine Fundstelle** (`veh_cabin` Handschuhfach/Ablage für alle, `veh_tools` Werkzeugkiste nur Transporter/Lkw, `veh_farm` nur Traktor/Anhänger) mit harten Kappen (feste Tabelle + DB zusammen höchstens 6 Stapel, je Stapel 1–3 Stück, `VEH_CAPS`); nie mehr Werkstatt-Mengen.
- Verteilung (deterministisch je Zelle aus Seed + Zell-ID, Generator `proto/worldgen/osmworld/vehicles.py`): Straßenrand an Wohnstraßen
  (`parking:lane*`, sonst Heuristik nach Straßentyp), Parkplätze (`amenity=parking`) im Stellplatz-Raster (bei Läden/Gewerbe dichter), Transporter/Lkw auf
  Gewerbe-/Industrieflächen, Traktor + Anhänger auf `landuse=farmyard` und an Hofgebäuden, Bagger/Radlader auf `landuse=construction`, Motorräder und
  Fahrräder vereinzelt, wenige Unfall-/Fluchtszenen an Kreuzungen. Immer ganz im eigenen Sechseck, nie auf Gebäude/Wand/Baum/Objekt, die Achsenbox
  berührt nie den 1,6-m-Mittelstreifen einer Straße, Tür- und Eingangszonen bleiben frei; höchstens 90 Fahrzeuge je Zelle, 40 je Parkplatz.
- Sprites: `art/sprites/mapping.json` → `objects` (Typ → Sprite, Front oben); fehlende Sprites zeichnet der Client als Draufsicht-Platzhalter (Farbe je Typ,
  Windschutzscheibe/Kabine, aufgeklappte Türen bei `doors_open`). Sprite-Liste: `art/ASSETLIST.md`.

## Türen und Fenster (#95)
Zustand und Aktionen kommen aus dem Sim-Kern; der Client rechnet nichts (`client/src/openings.ts` zeichnet nur, `scene.ts` sperrt nur den Laufweg).

**Zustandsfelder in `GET /api/objects`** (zusätzlich zu `state`, dem deutschen Anzeigewort):
```json
{"ref": {"kind": "door", "id": "door:<Zelle>:bf5|<Zelle>:r12"}, "rect": [17, 56, 4, 2], "frame": 5, "level": 0, "cell": "<Zelle>",
 "state": "verschlossen",
 "door": {"state": "open|closed|locked|broken|barricaded", "passable": false, "lock": "<Zelle>:bld5", "front": true}}
{"ref": {"kind": "window", "id": "window:<Zelle>_5_3"}, "name": "Fenster (Wohnzimmer)", "rect": [12, 0, 4, 1], "frame": 5, "level": 0, "cell": "<Zelle>",
 "state": "zu", "window": {"state": "open|closed|broken|barricaded", "passable": false, "latched": true}}
```
- `door.state`: `open`/`closed` (Blatt), `locked` (Schloss `lock` verschlossen), `broken` (aufgebrochen bzw. kaputt), `barricaded`. `door.passable` ist `false`
  bei `locked` und `barricaded`: **der Client-Navigator sperrt diese Türkacheln** (`nav.applyBlocks`), schon der Klick-Weg läuft nicht hindurch. `door.front`:
  Haustür (eine Seite ist draußen). `door.lock`: Schloss-ID oder `null`. Nach jeder Aktion neu holen (der Client lädt `/api/objects` nach jedem Zug).
- Haustüren **aller** fremden Häuser stehen als Ziele (`door:<Eingang>|<Raum>`): auch die Grobknoten „Nachbarhaus 1/2“, Supermarkt und Apotheke
  (`door:n1|n1_front`); sie verwenden dieselbe Schloss-Regel wie jedes fremde Haus (in der Hex-Welt ~80 % der Häuser verschlossen). Ihre Möbel (`cell:oN`) haben
  `cell`/`frame`/`level`/`rect` wie alle anderen.
- Fenster: `ref.id` = `window:<Zelle>_<Gebäude>_<n>`; `rect` = Fensterband-Segment (höchstens 6 Kacheln) im Raster von `frame` (Ebene 0), `node` = die Seite, von der
  gehandelt wird (innen, wenn die Figur im Gebäude ist, sonst der Eingang). Nur Fenster des Starthauses und fremder Gebäude in Sichtweite. `window.latched`: von
  außen nicht zu öffnen (nur einschlagen). Anfangs ~10 % der Fenster offen. Fenster bleiben als `struct: window`-Kacheln im Navigator unbegehbar; Durchsteigen ist eine Aktion.

**Klick-Zuordnung.** Frame-IDs sind nur je Zelle eindeutig: ein Ziel gehört zu `(cell, frame, level)`, die Trefferfläche ist `rect` in dessen lokalem Raster. Der Client
rechnet den Zeiger je Ziel in das Raster der *eigenen* Zelle zurück (Zellversatz + Frame-Drehung der Layer-Daten dieser Zelle); Ziele geladener Nachbarzellen sind
klickbar (laufen tut dann der Sim-Kern). Behälter am Toten (Tasche/Geldbeutel) liegen nebeneinander (`rect` um 2 Kacheln versetzt).

**Optionen (`POST /api/interact/options`).**
- Tür: `door/<id>/go.<Knoten>`, `unlock`, `force.<tool|bare>`, dazu Aktionen `open_door` („Tür öffnen“, nur geschlossene, nicht verschlossene), `close_door`,
  `barricade_door`, `clear_barricade`. Ist der Weg zu einem Behälter von einer verschlossenen Haustür versperrt, bietet **der Behälter selbst** `unlock`/`force` der Tür
  gleich mit an (die Durchsuchen-Option bleibt mit Grund gesperrt).
- Fenster (`kind: "window"`, Aktionen `actions/window_*.json`, Wirkung `window` in `effects.py`, Logik `proto/housesim/windows.py`):
  `window_look` (hineinsehen/hinaussehen, 1 min: Raum, Tote – entdeckt sie –, Tiere), `window_open`/`window_close` (0,5 min; von außen nur unverriegelt),
  `window_smash` (1 min, Lärm 3 mit Werkzeug / 4 mit der Faust, Faust gegen Glas 35 % Verletzung, Handschuhe senken das Risiko), `window_climb` (3 min, setzt die Figur auf die
  andere Seite; eingeschlagen: 20 % Scherbenrisiko; nicht mit Einkaufswagen, nicht mit voller Last), `window_barricade` (von innen, 15 min, Hammer + 2 Bretter
  `wood_plank`/`interior_wood_board`/…, Bretter sind eine Senke `used`, Lärm 1,5), `window_unbarricade` (von innen, 8 min, Werkzeug). Zustände `zu | offen | kaputt | verbarrikadiert`
  (`kaputt` bleibt: nach dem Lösen der Bretter ist die Scheibe weiter zerbrochen); offene/kaputte Fenster zählen für Lüften/Geruch/Tiere.
- Alles läuft über Sim-Kern-Funktionen (Zeit, Ledger grün); der Client zeigt nur Optionen und Zustand.

**Darstellung im Client** (`client/src/openings.ts`, prozedural – keine neuen Sprites nötig): Tür zu = Blatt in der Öffnung · offen = Blatt im 90°-Winkel am
Scharnier aufgeschwenkt · verschlossen = rot getönt + Schloss-Symbol · aufgebrochen = Splitter in der Öffnung · verbarrikadiert = Bretter mit Nägeln.
Fenster zu = Scheibe · offen = zwei aufgeschwenkte Flügel · eingeschlagen = Scherben + Risse · verbarrikadiert = senkrechte Bretter. Gezeichnet bei Sichtbreite ≤ 120 m
(Fenster ≤ 60 m), nicht in der Gesamtansicht.

## Automatisches Speichern (#91)

Der Server speichert die Partie nach jedem abgeschlossenen Zug/Move/Interaktion/Reise atomar (Hex-Welt: Tabelle `game` im `--cells`-SQLite; sonst `local/saves/haus_auto.sav`) und lädt sie beim Start; `GET /api/state` liefert sie dann direkt, der Client bietet „Weiterspielen“. `POST /api/new` ersetzt den Stand. Unbekannte/alte Formatversionen oder beschädigte Stände werden abgelehnt (neues Spiel, kein Absturz). `--no-save` schaltet es ab. Umsetzung: `proto/housesim/savegame.py` (`FORMAT_VERSION`).

### Kontakte-App (#98)
App `contacts`; `open` liefert `content` = `{window, people, home, companion, queue, events, offers, directions, can_move, radio, markers}`.
`window` = Netzfenster (je Kanal `open`, `closes_in_min`; `phase` open|closing|closed, `urgency` 0..1). `people` = bekannte Überlebende mit
Profil (Entfernung/Richtung, Standort Land/Stadt, Vorräte grob, Fähigkeiten, Bedürfnisse, Persönlichkeit, Vertrauen), Gespräch (`log`),
`status` (none|open|counter|agreed|declined|cancelled|missed|arrived), `counter`, `meeting`. `state.meetings` = Marker der Treffpunkte (globale Meter).

| Aktion | Parameter | Sim-Aktion | Zeit |
|---|---|---|---|
| `contacts.talk` | `sid`, `channel` (`messenger|call|cb|ham`), `offer?` (`none|location|supplies|safety|rural|town|skills|help`), `direction?` (`open|i_come|you_come`), `text?` | `contact_talk` | Messenger 4, Anruf 8, Funk 10 min |
| `contacts.accept_counter` / `contacts.cancel` | `sid`, `channel` | `contact_manage` | 4 bzw. 0 min |
| `contacts.scan` | `channel` (`cb|ham`) | `contact_manage` | 10 min |

Das LLM der Gegenseite liefert nur Text und Absicht; Annahme, Bedingungen, Treffpunkt und Zeit entscheidet allein `contacts.assess`
(Vertrauen, Plausibilität gegen den echten Besitz, Reisezeit, Standortgüte „Land schlägt Stadt“). Behauptungen im Text haben keine Wirkung.

## Bauen und Graben (Issue #99)
Nur Hex-Welt (`--cells`). Alles läuft als Sim-Kern-Zug (`proto/housesim/construct.py`, HTTP in `build_api.py`): Material wird als Senke `built` gebucht,
Abriss gibt einen Teil als Quelle `salvaged` zurück, Aushub steht in einer eigenen Erdbilanz (Löcher == Haufen + Wälle). Der Client berechnet nichts.

**Zustand**: `sim.terra` (`cells[Zelle] = {g: {"x,y": Code}, b: {id: Bau}, pool, graves}`) wandert mit dem Spielstand; älteren Ständen ohne das Feld legt
`construct.T`/`reapply` Standardwerte an. Zusätzlich je Zelle im Zell-Spielstand (`cell_state[Zelle, "terrain"]`, Diff zur generierten Zelle, der Export
selbst bleibt unverändert); kennt der Sim-Zustand die Zelle nicht, wird von dort gelesen.

**Export** `GET /api/cell/<id>` bekommt bei Änderungen `terrain` = `{cell, g: [[x,y,w,h,code]], b: [Bau], graves, pool_m3, codes}` (Codes: pit 1, trench 2, grave 3,
mass_grave 4, wall 5, pond 6, mound 7) und `struct` trägt auf sperrenden Kacheln den Code `post` (Wegfindung des Clients blockiert, offene Tore nicht).

| Route | Body | Wirkung |
|---|---|---|
| `GET /api/build` | – | `plans[]` (Name, Maße in Kacheln, `mats[{need,have}]`, `tools`, `minutes` je Helferzahl, `affordable`), `terrain`, `dig` (Werkzeug, Maschine, Regeln), `effects` |
| `POST /api/build/check` | `plan,x,y,rot` bzw. `kind,rect,machine` | Vorschau: `ok`, `reason`, bei Graben `m3`, `minutes`, `fuel_l`; bucht nichts |
| `POST /api/build/place` | `plan,x,y,rot` (0/90) | baut; Material zuerst vom Boden an der Stelle, dann Gepäck; Zeit vergeht |
| `POST /api/build/demolish` | `id` | reißt ab, Teil des Materials liegt danach am Boden |
| `POST /api/build/dig` | `kind` (pit/trench/grave/mass_grave/pond/wall), `rect` `[x,y,w,h]`, `machine` | von Hand (Spaten, Kraft) oder mit Bagger/Radlader (Zeit nach m³/h, Diesel aus dem Tank) |
| `POST /api/build/fill` | `rect`, `machine` | Löcher zuschütten (braucht Aushub), Wälle einebnen; Gräber nur im Ganzen, mit Toten wird ein Hügel |
| `POST /api/build/bury` | `corpse`, `id?` | Leiche am Ort der Figur in ein offenes Grab/Massengrab legen (Kontaktrisiko wie Tragen) |
| `POST /api/build/act` | `what` (toggle/draw/use/stow/fetch), `id`, `item`, `qty` | Tor, Wasser aus Tonne/Zisterne/Teich, Toilette, Holzlager |

Antworten wie beim Fahren: `ok`, `reason`, `narration`, `events`, `state`, dazu `build` (frischer Status der Zelle). Funktion der Bauten: Regentonne/Zisterne sammeln
Niederschlag aus dem Wettermodell (`nature.rain_collect_l_m2_h`, nachgerechnet beim Zugriff, Überlauf geht verloren), Gewächshaus setzt `effects().greenhouse`
(`season_days` +42, `frost_protect_c` +6; Hook für #100), Hochbeet `soil_bonus`, Ställe `animal_housing`, Komposttoilette `toilet`.
Interaktion: Bauten erscheinen als Ziele `structure` (`state.structure` im Objekt) mit „Bauwerk bedienen / abreißen“.
Client: `client/src/build.ts` (Taste B: Bauplan-Liste, Geister-Vorschau grün/rot mit R = drehen; Grab-Modus mit zwei Eckklicks; Darstellung als Platzhalter).
