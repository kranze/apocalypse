# FLUX Objekt-DB-Sprites: Prompt-Tuning (Phase 1 von #77)

Testsatz: 20 `placed`/`fixed`-Objekte (Moebel, Geraete, Energie, Garten, Fahrzeug, Werkstatt, Rundes, Flaches),
fester Seed 7, FLUX.2 klein 4B NF4, 4 Schritte, guidance 1.0, Langseite 768 px (Format aus `size_m.w x d` + Rand).
Rohbilder: `tools/flux/out/objdb/<V>/` (gitignored). Kontaktboegen: `art/tests/flux_objdb/` (`sheet_<V>.png` je Variante,
`compare_all.png` Zeilen=Objekte, Spalten=A,A2,B,C,D,E; Zahlen in `qa_summary.json`). Helfer: `tools/flux/objdb_gen.py`,
Auswertung: `tools/flux/objdb_eval.py`, Vorlage: `tools/flux/objdb_prompt.md`.

## Varianten
| V | Ansatz |
|---|---|
| A | Text-zu-Bild, Original-STYLE aus `build_prompts.py` + DB-Beschreibung |
| A2 | wie A, Hintergrund/Schatten/Draufsicht verschaerft ("chroma-key screen", kein Halo) |
| B | A2 + 2 Grok-Referenzen (`kitchen_cabinet`, `workbench`), Multi-Referenz funktioniert (Bildliste) |
| C | automatische Skizze (Rechteck/Kreis in DB-Proportionen, Materialfarbe) + Edit |
| D | A2 ueberarbeitet: "leicht verwittert, nicht verschmutzt", "kein Magenta im Objekt", Kreis-Hinweis, "80 % Bildflaeche" |
| E | D mit Chroma-Gruen (#00FF00) statt Magenta |

## Zeiten (RTX 4070 Laptop 8 GB, Median je Bild, Modell geladen)
A 2,8 s, A2 3,0 s, B 3,9 s, C 5,2 s, D/E 2,5 s. Deutlich schneller als die 16 s bei 832x1248, weil 768 px Langseite.
Achtung: 1024x1024 spillt ins RAM (54 s statt 11 s); ausserdem fragmentiert der VRAM bei wechselnden Formaten
(einzelne Bilder 110-250 s, danach alles langsam) -> `torch.cuda.empty_cache()` nach jedem Bild (im Helfer eingebaut).
Referenzbilder kosten fast nichts (+1 s bei 384 px Langseite).

## QA (artpipe, je 20 Bilder, nach `clean_border`)
| V | Aspekt-Abw. Median | > 15 % | Fringe (Mittel) | Rand-Kontakt | transp. Median |
|---|---|---|---|---|---|
| A | 22,4 % | 17 | 0,0038 | 0 | 0,013 |
| A2 | 16,9 % | 11 | 0,0002 | 0 | 0,006 |
| B | 25,6 % | 15 | 0,0028 | 0 | 0,012 |
| C | 0,8 % | 0 | 0,000 | 0 | 0,001 |
| D | 26,0 % | 15 | 0,000 | 0 | 0,014 |
| E | 24,9 % | 15 | 0,000 | 0 | 0,009 |

Fringe-Warnungen: keine in irgendeiner Variante. Die Zahlen "Aspekt" sind die Abweichung der Objekt-Bounding-Box
von `w/d` der DB; bei `keep_aspect` schrumpft das Sprite entsprechend (kein Verzerren).

Befund artpipe: FLUX setzt oft einen Fremdpixel in die Ecke (0,0). Dann bleibt dort Alpha > 16, `trim` schneidet nicht auf
das Objekt, das Sprite hat grosse leere Raender. `objdb_gen.clean_border()` uebermalt vorher einen 3-px-Rahmen (ohne das
zu aendern, ist die Aspekt-Zahl unbrauchbar: vorher scheinbar 12 %, tatsaechlich 25 %).

## Urteil (eigene Sichtung)
- **A:** Detailreich, aber teils Schraegsicht (Regentonne, Gasflasche, Buerostuhl mit Fuessen von der Seite, Schrank frontal). Pink im Objekt (Stuhl, Rasenmaeher).
- **A2:** Draufsicht besser, aber "worn and dusty" macht jedes Objekt fleckig-grau (Kuehlschrank = Waschmaschine = Herd). Teils Schraegsicht-Reste.
- **B:** Verworfen. Die Referenzen leaken: Werkzeug, Hammer und Schneidebrett erscheinen in Bett, Tisch, Klavier, Generator, Tonne. Zusaetzlich schlechteste Proportionen (25,6 %).
- **C:** Proportionen perfekt (0,8 %, nie > 15 %), sauberes Keying, aber die Skizze zwingt zu flachen Flaechen: Schrank, Herd, Klavier, Generator verlieren Details und sind kaum erkennbar. Runde Objekte nur mit Hand-Hinweis "round". Langsamste Variante.
- **D/E:** Beste Erkennbarkeit und Draufsicht (Bett mit Kissen, Herd mit Platten, Auto, Klavier mit Tasten, Waschmaschine, Drehmaschine), Stil naehe an Grok (klare Konturen, gedeckte Farben), kaum Grime, kein Schatten/Halo (Fringe 0). Rundes (Tonne, Gasflasche) mit Kreis-Hinweis korrekt als Kreis. Schwaechen: Proportionen (Median ~25 %), sehr kleine Dinge (Wallbox 0,3 m) werden unscharf/abstrakt, Magenta-Akzente in D (Rasenmaeher-Rand, Fussballtor-Netz ist ganz magenta und wird teilweise als Objekt behalten); E vermeidet das, hat aber Gruen-Akzente (Netz, Batterie-Streifen).

## Entscheidung
**Variante D** (reines Text-zu-Bild, Magenta, Vorlage `tools/flux/objdb_prompt.md`) als Standard, **E als Retry-Hintergrund**
bei Farbkollision. Gruende: bestes Verhaeltnis aus Erkennbarkeit, korrekter Draufsicht und Stil bei 2,5 s/Bild (1.213 Objekte
in ca. 1 h rechnerisch, mit Retries ca. 1,5 h); Referenzen (B) bringen Leaks statt Stil, Skizzen (C) kosten Erkennbarkeit.
Die Proportionstreue von C laesst sich nicht kopieren; stattdessen Retry-Regeln im Massenlauf (neuer Seed bei Abw. > 35 %).

## Risiken fuer den 1.213er-Lauf
1. Proportionen: ca. 30 % der Objekte > 35 % Abweichung (Wallbox, Tor, Generator, Kessel, Schrank); lange schmale Objekte (3,5:1 und mehr) und Dinge mit Hoehe >> Grundflaeche (Masten, PV-Modul 1,13 x 0,035) haben in der Draufsicht kaum Flaeche -> evtl. Sonderbehandlung/Ausschluss.
2. Kleinteile (< 0,3 m, ~Rohre, Ventile, Leitungen im `fixed`-Bestand): unscharf, abstrakt, keine eindeutige Draufsicht; evtl. eigener Icon-Pfad.
3. Rundheit hat keinen DB-Wert, nur Namensheuristik `ROUND_HINTS`; Kegel, Tanks, Pilze, Baeume, Kaesten ohne Treffer werden eckig.
4. Farbkollision mit dem Key (Magenta/Gruen) -> Retry mit E; Objekte mit rosa/gruenen Hauptfarben brauchen QA-Pruefung auf "halb freigestellt".
5. VRAM-Fragmentierung bei wechselnden Bildformaten: ohne `empty_cache()` wird der Lauf ploetzlich 100x langsamer; 1024-px-Quadrate nie verwenden. Der 8-GB-Rechner darf nebenbei keine GPU-Last haben.
6. artpipe-Eckpixel: ohne `clean_border()` falsche Groesse/Zentrierung.
7. Ein Seed, 20 Objekte: Streuung der Qualitaet pro Objekt ist nicht gemessen; Auswahl nur nach Sicht und automatischer QA.
