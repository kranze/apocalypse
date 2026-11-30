# Client (Phaser 4) – Startgebiet-Ansicht (Issue #66)

Zeigt das von `proto.worldgen` erzeugte Startgebiet (Kein Gameplay, keine Sim-Kern-Anbindung).
Stack: Phaser 4.2.1 (exakt gepinnt), TypeScript, Vite.

## Starten
```
cd client
npm install
npm run dev          # http://127.0.0.1:5173  (predev erzeugt fehlende Daten/Sprites automatisch)
npm run typecheck    # tsc --noEmit
npm run build        # -> client/dist
```
Steuerung (Issue #67): Linksklick = hinlaufen (A*), WASD/Pfeile = gehen (Shift = laufen, 1,4 / 3 m/s),
Mausrad = Zoom (ca. 50 m bis 8 m Sichtbreite), Ziehen = Kamera entkoppeln, H = Kamera zurueck auf die Figur,
G = Gesamtkarte, P = Pfad anzeigen, Hover = Tooltip (Raum/Objekt/Boden).
Selbsttest der Wegfindung: `node scripts/navcheck.mjs` (braucht `public/data/start_area.json`).
Daecher blenden aus bei Sichtbreite < 16 m, sowie wenn Zeiger oder Figur im Gebaeude sind.

## Datenfluss
- `npm run worldgen -- --seed 42` ruft aus dem Repo-Root `python -m proto.worldgen` auf
  (Interpreter via `PYTHON=...` ueberschreibbar) und kopiert das JSON nach
  `public/data/start_area.json` (gitignored). Der Client laedt `data/start_area.json`.
- Sprites: `npm run sprites` kopiert `../art/sprites` (`manifest.json`, `mapping.json`, PNGs)
  nach `public/sprites/` (gitignored). Es wird nur gelesen; `art/` wird nie beschrieben.
  Vertrag: `manifest.json` `{name: {file, kind, width_m, height_m, tile_m, anchor}}`,
  `mapping.json` `{ground|struct|objects: {code-name: asset-name}}`. Die Figur nimmt
  Asset `player`/`figur_a`, Daecher optional Asset `roof`/`dach`.
- Fehlende/halbe Assets: Platzhalterfarben aus der Generator-Legende.
- Dev-Fallback: `sprites` kopiert zusaetzlich PNGs aus `art/tests/grok_02|03/out` nach
  `public/sprites-dev/` und der Client nutzt sie fuer einige Objekte (siehe `src/assets.ts`),
  solange kein echtes Mapping existiert.

## Aufbau
`src/main.ts` Start/Laden, `src/scene.ts` Kamera/Eingabe/Tooltip, `src/terrain.ts` Boden+Struktur
als lazy gerenderte Chunk-Texturen mit 3 LOD-Stufen, `src/props.ts` Objekte, Schatten, Figur,
Daecher, `src/nav.ts` Begehbarkeit/A*/Kollision (Port von `proto/worldgen/nav.py`), `src/world.ts` JSON-Modell + Raster-Lookups, `src/assets.ts` Asset-Index.
Bekannte Grenzen: Objekte werden nur gedreht, wenn Footprint-/Sprite-Format abweichen
(Blickrichtung ist im Generator nicht abgelegt); autotile-Assets werden wie Texturen behandelt.

## Spielbarer Client (Issue #72)
Vertrag: `docs/CLIENT_API.md`. Server und Client starten:
```
python -m proto.housesim.server --port 8160 --backend stub     # im Repo-Root (Server: Issue #71)
cd client && npm run dev                                       # http://127.0.0.1:5173, /api -> :8160 (Vite-Proxy)
```
Ablauf: Charaktererstellung (Overlay) -> Spiel (Protokoll + Freitext rechts, Statusleiste oben). Klick-Laufen meldet
bei Raumwechsel bzw. Ankunft `POST /api/move`; bei `ok:false` springt die Figur auf `state.player.tile` zurueck.
Vom Sim-Kern per Freitext bewegte Figuren laufen mit der Wegfindung zu `state.player.tile`.
Leichen/Tiere: Sprites `corpse_*`, `pet_*` (`mapping.extra.state_sprites` bzw. Manifest-Name), sonst Platzhalter.
Ohne Server: Kartenansicht mit Hinweis. `?mock=1` (z. B. `http://127.0.0.1:5173/?mock=1`) nutzt `src/mock.ts`
statt des Servers (Testtext: "Ich gehe in die Kueche", "Bello komm her"; Wohnzimmer betreten entdeckt eine
Leiche, das Bad ist verschlossen). Neue Dateien: `api.ts`, `mock.ts`, `creation.ts`, `ui.ts`/`ui.css`, `entities.ts`.

## Klickbare Objekte und Inventar (#73)
Objekte (Behälter, Türen, Leichen, Tiere, Wasserhahn) sind anklickbar: Hover hebt sie hervor, Klick öffnet ein Menü mit
den Optionen des Sim-Kerns (`src/interact.ts`, Server: `docs/CLIENT_API.md` „Interaktion“). Inventar: Taste I bzw. Knopf in
der Statusleiste; Gegenstand anklicken = „Benutzen mit …“. Für Tests parallel zum Spiel:
`API_TARGET=http://127.0.0.1:8161 VITE_PORT=5174 npm run dev` (Launch-Einträge `sim-server-test`, `client-test`).

## Smartphone-Overlay (#75)
Taste M bzw. Knopf „Handy (M)“: `src/phone.ts` + `src/phone.css`, Server `proto/housesim/phone.py` (`/api/phone*`, Vertrag:
`docs/CLIENT_API.md`). Jede Handlung ist eine Sim-Kern-Aktion (Zeit + Akku); der Client zeigt nur an. `?mock=1` liefert Scheindaten.
