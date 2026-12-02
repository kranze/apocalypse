# Asset-Liste Runde 4 (Issue #65)

Quelle der Codes: `proto/worldgen/data.py` (`GROUND`, `STRUCT`, `OBJ`, `DIM`) und die `legend` einer
Generator-Ausgabe (`python -m proto.worldgen --seed 42`). Raster 0,25 m, Assets mit 128 px/m
(32 px je Kachel). Stil: DESIGN_V2 §8 (gezeichnet, Draufsicht, kein Schatten).
Fertige Dateien: `art/sprites/` (`manifest.json`, `mapping.json`, `contact_sheet.png`); Rohbilder
`art/raw/round4/`; Prompts und Skripte `art/prompts/`.

Herkunft: **G** = Grok `image_gen`, **E** = Grok `image_edit` (Referenzskizze), **P** = prozedural
(Pillow, `art/prompts/make_procedural.py`), **R** = Rohbild aus Runde 2 (`art/tests/grok_02`) übernommen.

## Boden (Mapping `ground`) – Texturen, kachelbar
| Code | Asset | Kachel | Herkunft |
|---|---|---|---|
| grass | boden_gras | 2,0 m | G |
| park_grass | boden_park | 2,0 m | G |
| asphalt | boden_asphalt | 2,0 m | G |
| sidewalk | boden_gehweg | 2,0 m | G |
| path | boden_kies | 2,0 m | G |
| driveway | boden_pflaster | 2,0 m | G |
| lot | boden_parkplatz (weiße Boxlinie mittig, Stellplatz 2,5 m) | 2,5 m | G |
| floor | boden_holz (Standard Innenboden) | 2,0 m | G |
| canopy | boden_beton (Tankstellendach) | 2,0 m | G |
| buffer | boden_gras | 2,0 m | G |
| carport | boden_beton | 2,0 m | G |

Zusatz (nicht im Generator, für Raumtypen/Beet): boden_fliesen (Bad/Küche), boden_teppich, boden_erde (Beet).
Dach (Überblendung): dach_ziegel, dach_flach (je 2,0 m).

## Struktur (Mapping `struct`)
| Code | Asset | Herkunft / Hinweis |
|---|---|---|
| wall | wall_int (0,25 m), wall_ext (0,5 m = 2 Zellen dick) | P: 4x4-Autotile-Sheet, Textur aus Grok (wand_putz / wand_klinker) |
| door | door_closed / door_open / door_broken, door_glass (Laden), door_garage (2,5 m), door_gate (3,0 m) | P |
| window | window (1,0 m) | P |
| fence | fence (Autotile) | P |
| hedge | hedge (0,5 m Buschstück) | G |
| tree | tree_a / tree_b / tree_c (Kronen 3,0 / 2,5 / 3,5 m) | G |
| post | post (0,25 m) | P |

**Autotile-Format** (`wall_int`, `wall_ext`, `fence`): PNG 128x128 = 4x4 Zellen à 32 px (0,25 m).
Index = `N*1 + E*2 + S*4 + W*8` (Nachbarzelle gleicher Struktur vorhanden), zeilenweise von oben links.
Wand: Kontur/Deckkante nur an Seiten ohne Nachbar, Außenecken abgerundet. Grenze: nur 4er-Nachbarschaft
(keine Diagonalen), daher leichte Kerben bei Innenecken. Die Textur ist eine 32-px-Periode der
kachelbaren Grok-Textur und damit zwischen Nachbarzellen nahtlos.
Warum prozedural: dünne 0,25-m-Streifen mit exakten Maßen und Auto-Tile-Passung sind mit Grok nicht
zuverlässig (Seitenverhältnis, Randpassung); Texturen kommen trotzdem von Grok.
Türen: geschlossen/aufgebrochen 1,0 x 0,25 m (Außenwand 0,5 m: Client skaliert Höhe x2); offen 0,25 x 1,0 m,
Scharnier oben (Anker topleft). Doppeltüren/Fensterbreiten 1,0–1,5 m: Client streckt oder kachelt `window`.

## Objekte (Mapping `objects`) – Sprites, Draufsicht, Soll-Maße in m (Breite x Tiefe)
Wohnen/Schlafen: bed_double 1,6x2,0 (R) · bed_single 0,9x2,0 · wardrobe 1,5x0,6 (R) · nightstand 0,4x0,4 ·
sofa 2,0x0,9 (R) · tv_stand 1,2x0,4 · living_room_shelf 1,0x0,4 · coffee_table 1,0x0,6 · hallway_cabinet 1,0x0,4
Küche/Bad: fridge 0,6x0,6 (R) · kitchen_counter 2,4x0,6 · kitchen_cabinet 1,2x0,6 · kitchen_table 1,2x0,8 ·
toilet 0,4x0,7 · sink 0,6x0,5 · shower 0,9x0,9 · bathroom_cabinet 0,6x0,3
Laden: shelf 4,0x1,0 · counter 2,4x0,8 · cooler 2,0x0,8 · oven 2,0x0,9
Industrie/Lager: storage_crate 0,8x0,8 · storage_rack 2,0x0,5 · workbench 2,0x0,8 · metal_rack 3,0x0,6 ·
high_rack 3,0x1,1 · lathe 2,4x1,0 · tool_chest 1,0x0,6 · car_lift 4,0x2,5 · tire_rack 3,0x0,6 ·
assembly_line 6,0x1,0 · parts_bin_rack 3,0x1,1 · office_desk 1,6x0,8 · office_cabinet 0,8x0,4
Außen: fuel_pump 0,6x1,2 · shed 2,0x2,5 · bench 1,8x0,5 · remains 0,5x0,5 (abstrakte Decke, nichts Drastisches) ·
car 1,8x4,5 → car_grau; Varianten car_rot, car_blau, car_weiss, car_orange (R; Runde 5: alle fünf neu per Referenzskizze, 4,2 m, `make_car_refs.py`)
Zusatz ohne Generatortyp: trash_bin 0,6x0,6.
Alle Objekt-Typen aus `OBJ` (39 inkl. `car`, `remains`) sind abgedeckt. Bei Rohbildern mit stark
abweichendem Seitenverhältnis (>15 %) ist `keep_aspect` gesetzt: das Sprite ist dann in einer Achse kleiner als
das Generator-Maß; maßgeblich sind `width_m`/`height_m` in `manifest.json` (Client zentriert im Footprint).

## Figuren (Grok `image_edit` aus Pillow-Referenzskizzen, `art/prompts/make_refs.py`)
figur_spieler, figur_spieler_geh (Petrol-Jacke, Rucksack) · figur_gefaehrte, figur_gefaehrte_geh
(Rost-Jacke, blond, Pferdeschwanz) · figur_ueberlebender (graues Mantel, Senfmütze). 0,5 m, Blick nach oben
(Norden); Blickrichtung über Ohren/Haaransatz, keine Nasenspitze. Client rotiert.

## Offen / bewusst nicht erzeugt
- Wasser/Gewässer, Straßenmarkierungen (Mittellinie, Zebrastreifen), Gullideckel: der Generator kennt sie nicht (nur
  `asphalt`); Markierung ggf. später als Decal.
- Dachtypen je Gebäude (Satteldach-Firstlinie, Kanten): nur zwei Dachtexturen, Auswahl nach Gebäudetyp im Client.
- Diagonal-Nachbarn bei Wänden (Innenecken-Kerben), animierte Türen, Fensterbreiten ≠ 1 m: nicht umgesetzt.
- Item-Icons und Porträts: gehören nicht zu #65.

## Pipeline-Bericht (`art/sprites/report.json`) und Qualitätsnotizen
Lauf: `python -m tools.artpipe --src art/raw/round4 --out art/sprites --manifest tools/artpipe/assets.json --key auto`
(das Pipeline-Manifest `tools/artpipe/assets.json` wird aus `art/prompts/build_assets_json.py` erzeugt).
Danach: `make_procedural.py`, `postfix_enclosed.py`, `build_manifest.py` (schreibt manifest/mapping/Vorschaublatt).
Reihenfolge der Schritte und alle Prompts: `art/prompts/`.
- Keine Randberührung, keine Fringe-Warnungen. Alle Texturen nahtlos (seam < 0,03).
- Verbleibende Warnungen sind **Seitenverhältnis-Abweichungen >15 %** (Grok zeichnet Möbel oft schlanker/breiter als
  das Soll). Für diese Sprites ist `keep_aspect` gesetzt (Liste `art/prompts/keep_aspect.json`): Bild unverzerrt, in
  einer Achse kleiner als das Generator-Maß, `manifest.json` trägt die tatsächlichen Maße. Betrifft: assembly_line,
  bed_double, bench, car_blau, car_orange, fuel_pump, high_rack, kitchen_cabinet, kitchen_table, lathe, metal_rack,
  oven, parts_bin_rack, shed, shelf, wardrobe sowie alle Figuren (Schulterbreite 0,5 m, Tiefe ~0,4 m = gewollt).
- Nachbearbeitung: `dach_ziegel` zeigte Naht -> `make_seamless.py` (Half-Shift-Blend, Original unter
  `art/raw/round4/orig/`). `bench` hatte Lücken mit eingeschlossenem Magenta -> neu erzeugt (Prompt "ohne Lücken");
  car_lift, high_rack, metal_rack, tire_rack, tree_c: eingeschlossene Magentareste per `postfix_enclosed.py`
  transparent gesetzt (Rand-Flood-Fill der Pipeline erreicht sie nicht).
- Figuren: image_edit vermischte anfangs mehrere Skizzen im Arbeitsordner -> eine Referenz je Lauf; erster Versuch der
  Geh-Posen wirkte wie Winken -> Referenz entschärft und neu erzeugt.
- Bekannte Schwächen: `remains` wirkt eher wie ein grauer Stoffknäuel (gewollt abstrakt); `shed` ist nur das
  Dach; Wand-Innenecken ohne Diagonalen-Kerbung; Texturen sind teils fotonäher als die Möbel (Stilbruch gering,
  Skalierung auf 10–16 px/Kachel nivelliert das).

## Stockwerke, Keller, Treppenhaeuser, Aufzuege (#83): fehlende Sprites (fuer eine FLUX-Runde)
Der Client nutzt Platzhalter (Code in `client/src/props.ts`) bzw. Mapping auf bestehende Sprites
(`art/sprites/mapping.json`: `cellar_shelf` und `storage_cage` -> `storage_rack`, `cellar_crate` -> `storage_crate`,
`tool_box` -> `tool_chest`). Noch **kein** eigenes Sprite (Objekt-Typ, Footprint):
- `stairs` (Treppe, 1,0 x 2,0 m, Draufsicht, Stufen + Richtungspfeil nach oben; begehbar) - Platzhalter: Holzstufen mit Pfeil.
- `elevator` (Aufzugkabine/-tuer, 1,5 x 1,5 m, Draufsicht: Metalltuer mit Pfeilen; begehbar) - Platzhalter: graue Doppeltuer.
- `cellar_shelf` (Kellerregal, 1,2 x 0,4 m, Metall-/Holzregal mit Einmachglaesern), `cellar_crate` (Kiste 0,7 x 0,7 m),
  `storage_cage` (Kellerabteil-Gitter 1,0 x 1,5 m), `tool_box` (Werkzeugkasten 0,6 x 0,4 m).
- `boiler` (Heizkessel 0,7 x 0,7 m), `washer` (Waschmaschine 0,6 x 0,6 m), `mailboxes` (Briefkastenanlage 1,0 x 0,3 m, noch nicht genutzt).
- Boden `keller` (Beton/Estrich statt Parkett) fuer Kellerebenen - heute dieselbe Bodentextur wie im Haus.
- Optional: Treppenloch/Absturzkante und Aufzugsanzeige (Pfeil ausgegraut ohne Strom).

## Wasserquellen (Issue #85) – noch zu zeichnen (Platzhalter im Client, blau/rot getönt)
Objekttypen aus `water_sources[]` (OSM-Export, Generator `proto/worldgen/osmworld/water.py`), freie Objekte ohne Gebäude.
Nach dem Zeichnen je Eintrag in `art/sprites/mapping.json` unter `objects` ergänzen (Name = Typ).
| Objekttyp | Motiv | Größe | Herkunft |
|---|---|---|---|
| well_hand | Brunnen mit Handschwengelpumpe (Gusseisen, Steintrog) | 1,5x1,5 m | G |
| well_pump | Brunnen mit Elektropumpe (Pumpenkasten, Rohr) | 1,5x1,5 m | G |
| well_open | offener Schachtbrunnen mit Eimer (Steinring) | 1,5x1,5 m | G |
| drinking_fountain | Trinkwasserstelle/Trinkbrunnen (Säule mit Hahn) | 1,0x1,0 m | G |
| hydrant | Überflurhydrant (Säule, rot, Klauenanschluss) | 0,5x0,5 m | G |
| fountain_deco | Zierbrunnen (rundes Becken, Mittelsäule) | 4,0x4,0 m | G |
Bodentexturen (später): Bachlauf, Teichufer.

## Fahrzeuge (Issue #93) – noch zu zeichnen (Platzhalter im Client)
Freie Objekte der Hex-Welt (`vehicle`-Export, siehe `docs/CLIENT_API.md`). **Draufsicht, Front oben (Norden), Fahrzeug geradeaus, Hintergrund
transparent**; der Client dreht das Sprite um die Mitte (`angle`). Nach dem Zeichnen je Eintrag in `art/sprites/mapping.json` unter `objects` ergänzen
(Name = Typ; Farbvarianten wie bei `car` unter `extra.objects_variants`). Maße = Sprite-Größe in m (Breite x Länge, Manifest `width_m`/`height_m`).
| Objekttyp | Motiv | Größe | Herkunft |
|---|---|---|---|
| car | Pkw (existiert: `car_grau` + 4 Farbvarianten, 1,8x4,0 m) | 1,8x4,5 m | R |
| car_electric | Kompakt-/Mittelklasse-E-Auto, geschlossene Front, Ladeklappe, hellblau/weiß/grau-Varianten | 1,85x4,6 m | G |
| van | Transporter (Kastenwagen), Flachdach, Hecktüren, weiß/grau-Varianten | 2,0x5,5 m | G |
| truck | Lkw mit Planenaufbau (Kabine oben, Plane), Rückleuchten | 2,5x9,5 m | G |
| tractor | Traktor, Kabine mittig, große Hinterräder, grün/rot-Varianten | 2,4x4,5 m | G |
| farm_trailer | Landwirtschaftlicher Kipp-Anhänger, offene Ladewanne, Deichsel oben | 2,4x6,0 m | G |
| excavator | Kettenbagger, Ausleger/Löffel nach oben, gelb | 2,6x6,5 m | G |
| wheel_loader | Radlader, Schaufel oben, Knicklenkung, gelb/orange | 2,6x7,0 m | G |
| motorcycle | Motorrad von oben (Lenker, Tank, Sitz) | 0,8x2,1 m | G |
| bicycle | Fahrrad von oben (zwei Räder, Lenker), liegt/steht | 0,6x1,8 m | G |
Optional (Zustand): Variante mit **aufgeklappten Türen** für `car`/`car_electric`/`van` (`doors_open`, Unfall-/Fluchtszenen), Unfallspuren (Glassplitter, Bremsspur) als Bodendecal.

## Türen und Fenster mit Zustand (Issue #95) – prozedural, keine Platzhalter nötig
Der Client zeichnet Türblatt (zu/offen/aufgebrochen/verbarrikadiert, verschlossen = rote Tönung + Schloss) und Fenster (zu/offen/eingeschlagen/verbarrikadiert)
selbst als Vektorformen (`client/src/openings.ts`). Optional später als Sprites (Draufsicht, Rechteck-Maße = Kachelrechteck der Tür/des Fensters, transparent):
`door_open` (Blatt aufgeschwenkt), `door_broken` (Splitter), `door_barricaded` (Bretter), `lock_icon` (0,5 m), `window_open`, `window_broken`, `window_barricaded`. Bis dahin kein Eintrag in `mapping.json` nötig.


## Bauen und Graben (Issue #99) – bisher prozedurale Platzhalter in `client/src/build.ts`
Optional später als Sprites (Draufsicht, Rechteck = Kachelrechteck des Bauwerks, transparent, 128 px/m):
`bau_hochbeet` (2,0 × 1,0 m, Holzrahmen mit Erde), `bau_gewaechshaus` (4,0 × 3,0 m, Glas/Folie mit Rahmen), `bau_zaun` (2,0 m Feld, Autotile), `bau_tor_zu` / `bau_tor_offen` (1,5 m),
`bau_stall` (5,0 × 4,0 m, Dach), `bau_huehnerstall` (2,0 × 2,0 m), `bau_regentonne` (1,0 m rund, Füllstand als Wasserfläche), `bau_zisterne` (2,0 m, Deckel),
`bau_komposttoilette` (1,5 m Häuschen), `bau_barrikade` (3,0 × 0,5 m, Bretter und Möbel), `bau_holzlager` (3,0 × 1,5 m, Scheite gestapelt).
Boden (kachelbar bzw. Rechteckfüllung): `boden_grube`, `boden_graben`, `boden_grab` (mit Aushub am Rand), `boden_massengrab`, `boden_erdwall` (aufgeschüttet, Hügelschatten),
`boden_teich` (Wasser, Uferrand, Füllstand), `boden_huegel` (zugeschüttetes Grab, kleines Kreuz). Interaktions-Icons: Spaten, Hammer.
