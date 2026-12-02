# Wasteland v2 – Roadmap „Vom Überleben zur Gemeinschaft“

Stand: 2026-12. Ergänzt `DESIGN_V2.md`. Vorbild sind klassische Survival-Spiele
(Sammeln → Bauen → Versorgen), aber in der echten Welt aus OSM und ohne Monster:
Der Gegner sind Zeit, Verfall, Wetter, Krankheit und Einsamkeit.

Eisernes Prinzip gilt unverändert: Der Sim-Kern ist die einzige Quelle der
Wahrheit, das LLM schlägt nur vor (Dialog, Verhandlung, Erzählung).

## Spielbogen

1. **Die ersten Tage** – Haus, Nachbarschaft, Leichen, Netz bricht nach und nach
   weg (Verfalls-Timeline). Plündern, Wasser, Strom aus PV/Akkus.
2. **Kontakte, solange das Netz steht** – Online andere Überlebende finden,
   verhandeln, wer zu wem zieht. Das Fenster schließt sich mit Mobilfunk und
   Internet. Danach nur noch Funk (CB/Amateurfunk, Kurzwelle) und Begegnungen.
3. **Der Umzug aufs Land** – Land ist besser: Brunnen, Felder, Höfe, Tiere,
   weniger Leichen, Holz. Fahrzeuge per Klick, auf Straße oder querfeldein.
4. **Selbstversorgung** – Felder bestellen, Gewächshaus, Saatgut, Tiere halten
   und züchten, Vorräte konservieren, Energie (PV, Speicher, E-Auto als Akku,
   Holz) und Wasser sichern.
5. **Gemeinschaft** – Mitglieder versorgen, die mithelfen (Aufgaben, Fähigkeiten,
   Stimmung). Die Welt verändert sich durch das, was wir bauen und graben.

## Säulen und Epics

| Säule | Epic (Issue) | Kern |
|---|---|---|
| Zeit & Natur | #96 Sonnenstand, Jahreszeiten, Wetter, echte Schatten | ein Sonnenmodell für Licht, Schatten, PV-Ertrag, Pflanzenwachstum, Temperatur |
| Energie | #84 PV aus OSM + sichtbar auf Dächern/Freiflächen | Ertrag aus Sonnenmodell, Schnee auf Modulen, Speicher, Inselbetrieb, E-Auto bidirektional |
| Mobilität | #97 Fahren per Klick (Straße/Gelände) | Route nach Modus, Verbrauch, Gelände, Lärm, Pannen |
| Kontakte | #98 Online-Kontakte und Verhandlung | Netzfenster, Profile, Vertrauen, „wer kommt zu wem“, Funk danach |
| Bauen | #99 Welt veränderbar | Bagger/Spaten: Gruben, Massengrab, Gräben; Bauten: Gewächshaus, Hochbeet, Zaun, Stall, Regentonne |
| Landwirtschaft | #100 Felder, Saatgut, Wachstum | Saison, Wetter, Bewässerung, Ernte, Lagerung, Saatgut gewinnen |
| Tiere | #100 Tierhaltung und Zucht | Hühner, Ziegen, Kaninchen, Schafe, Kühe von Höfen; Futter, Ställe, Nachwuchs, Produkte |
| Gemeinschaft | #101 Mitglieder, Aufgaben, Versorgung | Bedürfnisse aller, Aufgaben verteilen, Fähigkeiten, Stimmung, Konflikte |
| Orte | #102 Logistikzentrum (Versandlager) | fast alles da, aber riesig: lange Suche, Gänge, Sektionen, Hinweise |
| Basis | #91 Speichern/Laden | Voraussetzung für lange Partien |

## Eigene Ideen (Vorschläge)

- **Alterung der Vorräte**: Benzin wird nach ~1 Jahr schlecht (Diesel länger, Stabilisator hilft), Medikamente laufen ab, Akkus entladen sich selbst, Konserven halten Jahre.
- **Winter als großer Gegner**: Leitungen frieren, Heizen mit Holz, Holzvorrat für den Winter anlegen (Säge, Spalten, Trocknen), Schneelast, kurze Tage = wenig PV.
- **Feuer**: Kerzen, Öfen, Blitz, Trockenheit → Haus- und Flächenbrände, die sich ausbreiten; Löschen mit Wasser/Hydrant.
- **Natur holt sich die Stadt zurück**: Gras auf Straßen, verwilderte Hunde in Rudeln (echte Gefahr), Wildtiere in Dörfern, Ratten bei Leichen und offenen Vorräten.
- **Hygiene**: Latrine, Kompost, Leichen begraben senkt Krankheit; Massengrab mit Bagger als großes Gemeinschaftsprojekt.
- **Funk als Netz danach**: CB-Funk in Lkw, Amateurfunk-Antennen aus OSM, Reichweite nach Gelände.
- **Wissen sichern**: Bücher aus Bibliotheken, Downloads solange Internet geht (Katalog besteht schon) → schaltet Fähigkeiten frei.
- **Hunde als Begleiter**: Haustiere (#94) zähmen, sie warnen, jagen, finden Dinge.
- **Karte des Wissens**: was ich wo gesehen habe, Markierungen, Notizen; Gerüchte von Kontakten.

## Reihenfolge (Vorschlag)

1. #95 Türen/Fenster/Klicks fertig, #91 Speichern
2. Zeit & Natur (Sonne, Jahreszeiten, Wetter, Schatten) – Grundlage für PV, Landwirtschaft, Winter
3. #84 PV sichtbar und mit Ertrag aus dem Sonnenmodell
4. Fahren per Klick
5. Online-Kontakte und Verhandlung (Netzfenster!)
6. Bauen/Graben → Landwirtschaft → Tiere → Gemeinschaft
7. Logistikzentrum

Jeder Schritt endet spielbar und wird vom Spieler getestet.
