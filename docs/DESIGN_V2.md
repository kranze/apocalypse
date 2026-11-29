# Wasteland – DESIGN v2 (Entwurf)

> Status: **Entwurf, nicht beschlossen.** Ersetzt nach Freigabe `DESIGN.md` (v1).
> Was v1 sagt und hier nicht widerrufen wird, gilt weiter (Survival-Biologie,
> Ressourcen-Erhaltung, Agenten-Schichten, Konfliktquellen, Funk-Tech, Civ-Brücke).
> Offene Entscheidungen sind mit **[OFFEN]** markiert und in §11 gesammelt.
>
> Rev. 2 (2026-11-29): Zweitmeinung (Claude Fable) eingearbeitet – Diagnose
> zuerst, aktionsbasierte Zeit, Hybrid Stapel/Instanz, kleineres Objektmodell,
> abgedichtete Laufzeit-Erweiterung, neue Baureihenfolge.

---

## 1. Warum ein Redesign – und was wir noch nicht wissen

Der Vertical Slice „Die erste Woche“ (v1) ist technisch fertig und per
Strategie-Bots balanciert (`docs/BALANCE.md`). v2 will:

- von „Karte als Menü“ zu einer **Spielwelt mit Figuren**,
- von einer flachen Item-Tabelle zu einem **systemischen, erweiterbaren Objektmodell**,
- Claude als **festen Mit-Entwickler** („lebendes Spiel“).

**Aber:** Keines davon behebt *nachweislich* ein Spaßproblem, solange die
Diagnose fehlt. Das Fun-Gate (`SLICE_WOCHE1.md` §7) ist vermutlich **ungeprüft**:
Bis Commit f4f545d (2026-10-25) fiel der Adjudikator wegen eines API-Limits
immer auf den Stub zurück.

### 1.1 Hypothesen (aus den Docs abgeleitet, durch Spieltests zu prüfen)

| # | Hypothese | Adressiert durch |
|---|---|---|
| H1 | Zu viel Warten (Normal-Pace wartet ~2 h am Stück, Hoarder ab Tag 3 nur noch Warten) | Aktionsdichte, Szene (§3) |
| H2 | Die passivste Strategie gewinnt (Online: News lesen, Download-Balken) | Balancing, Szene-Entscheidungen |
| H3 | Auto-Versorgung und Auto-Loot-Planung nehmen die Mikro-Entscheidungen weg | weniger Automatik |
| H4 | Score-Ende nach 60–90 min ohne Fortsetzung, obwohl „Gemeinschaft aufbauen“ versprochen ist | Fortsetzung / Phase 2 |
| H5 | Freitext hat zu wenig Material (flacher Katalog, wenige Effekte) | Affordances (§5.4) |

**[OFFEN]** Ergebnis der Diagnose (§12 Schritt 0) hier eintragen. Erst danach
wird §3 freigegeben.

---

## 2. Pfeiler (unverhandelbar)

1. **Echte Orte.** Die Welt ist OpenStreetMap. Dein Zuhause ist dein Zuhause.
2. **Virus-Prämisse.** Fast alle tot, ~100.000 Überlebende weltweit, keine Zombies.
   Der Gegner ist Zeit, Zerfall, Natur.
3. **Vom Überleben zur Gemeinschaft.** Phasen von Tagen bis Generationen.
4. **Eisernes Prinzip.** Sim-Kern = einzige Wahrheit. LLMs schlagen vor, der
   Sim-Kern validiert und schreibt. Neu für v2 präzisiert:
   > **Neue *Typen* darf eine KI vorschlagen. Neue *Instanzen* entstehen nur
   > durch Sim-Kern-Regeln.** Typen sind dabei selbst Regeln und werden
   > entsprechend streng geprüft (§7.1).
5. **So realistisch wie spielrelevant.** Realismus entsteht durch systemische
   Regeln (Material × Fähigkeit × Physik). **Eine Eigenschaft wird erst
   eingeführt, wenn ein System sie liest.**
6. **Lebendes Spiel.** Inhalte wachsen zur Laufzeit, Regeln wachsen zwischen den
   Sitzungen – beides mit Claude, beides abgesichert.
7. **Determinismus bleibt testbar.** Seed-Tests und Strategie-Bots
   (`scripts/balance_sim.py`) müssen in jeder Phase weiter funktionieren.

---

## 3. Zwei Maßstäbe

| | Strategische Karte | Lokale Szene |
|---|---|---|
| Darstellung | OSM-Karte | Top-Down-Kachelwelt mit Figuren, ~1 m/Kachel |
| Ausschnitt | Region bis Kontinent | ~200 × 200 m um den Spieler |
| Bewegung | Reise über Straßengraph, kostet Spielzeit | Figur läuft, animiert |
| Zweck | Routen, Ziele, Reisen, Funk, Überblick | Durchsuchen, Tragen, Bauen, Begegnungen |

### 3.1 Zeitmodell: aktionsbasiert (entschieden)
Jede Aktion (inkl. „gehe zu x,y“) kostet Spielzeit; der Sim-Kern rückt in
diskreten, deterministischen Schritten vor. Der Client **animiert** die
Ausführung flüssig. Ohne Eingabe steht die Welt.
Gründe: Echtzeit würde Seed-Tests und Bots zerstören (Ergebnis hinge vom
Eingabe-Timing), LLM-Latenz erzwänge ohnehin ständige Pausen, und Echtzeit
lohnt nur mit Reaktionsdruck (Kampf), der nicht im Scope ist.

### 3.2 Die Szene muss Entscheidungen erzeugen
Laufen allein ist kein Spiel. Die Szene ist nur gerechtfertigt, wenn sie
Entscheidungen bietet, die die Karte nicht hatte. Kandidaten:
- **Tragen/Volumen:** was passt in Rucksack, Arme, Einkaufswagen – wie oft laufen?
- **Sichtlinien und Dunkelheit:** was sehe ich, was muss ich ausleuchten?
- **Lärm:** Scheibe einschlagen vs. Schloss knacken – wer/was hört es?
- **Verschlossene Türen:** Werkzeug, Zeit, Kraft (→ Affordances §5.4).
Mindestens eine davon gehört in den Szene-Prototyp.

### 3.3 Übergang Karte ↔ Szene
- Ziel auf der Karte wählen → Reise → Ankunft öffnet die Szene. Herauszoomen
  führt zurück. **Harter Schnitt** ist erlaubt; „nahtloser Zoom“ ist kein Ziel.
- **Gebäude betreten ist nahtlos:** das Dach blendet aus, darunter der Innenraum.
- **[OFFEN]** Strategische Karte weiter in Leaflet oder ebenfalls in Phaser
  (gerasterte OSM-Ebene)? Zwei Kartensysteme bedeuten doppelte Koordinaten-,
  Kamera- und Eingabelogik.

---

## 4. Innenräume (prozedural aus OSM)

OSM liefert Grundriss, Typ (`building`, `shop`, `amenity`), oft `building:levels`,
selten `entrance`. Innenräume liefert es praktisch nie. Daher:

1. Grundriss rastern, **Tür** an OSM-`entrance` oder an die straßenzugewandte Seite.
2. **Raumaufteilung nach Typ-Vorlage** (Gebäude-Archetypen, Daten, erweiterbar):
   Wohnhaus, Supermarkt, Apotheke, Baumarkt, Tankstelle, Praxis …
3. **Möbel und Behälter** nach Raumtyp. Inhalt entsteht weiterhin **lazy** beim
   ersten Durchsuchen (v1-Mechanik).
4. **Deterministisch:** `seed = hash(world_seed, osm_id)`.
5. **Stockwerke** aus `building:levels`; Wechsel über Treppen-Kacheln.
6. **Schwierige Grundrisse sind der Normalfall**, nicht die Ausnahme: L-Formen,
   Reihenhäuser, Blockränder mit Hof, Mehrfamilienhäuser.
   - **Mehrfamilienhaus:** Treppenhaus + **eine** zugängliche Wohnung, übrige
     Wohnungen verschlossen (aufbrechbar = Entscheidung, §3.2).
   - **Große Gebäude** (Mall, Klinik): gleiche Logik – zugänglicher Kernbereich,
     Rest verschlossen oder gesperrt.
7. Spielerwissen (#54) bekommt echte Orte: der deklarierte Akku steht im Keller.

Der Generator ist Sim-Kern-Code. Ein LLM darf höchstens Flair-Text beisteuern.
**Risiko:** technisch das riskanteste Stück von v2 – darum im Prototyp mit den
hässlichsten echten Grundrissen testen, nicht mit fünf bequemen Häusern.

---

## 5. Objektmodell

### 5.0 Ausgangslage (v1)
- `item_catalog`: flache Typ-Tabelle, im Code breit referenziert.
- `location_inventory` / `group_inventory`: **Mengen-Stapel** (`item_id`,
  `quantity`, `quality`), keine Instanzen.
- `knowledge_base` mit Topics wie `provides:heat`: **Vorläufer der Affordances**.
- `capabilities`: persistenter **Welt-State** aus adjudizierten Aktionen
  (z. B. `ssid_beacon` mit Upkeep) – *nicht* Objekt-Fähigkeiten. Namenskollision
  beachten: Objekt-Fähigkeiten heißen in v2 **Affordances**.

### 5.1 Materialien
Eigene Tabelle. **Start: ~15 Materialien, 4–5 Eigenschaften**, die heute eine
Regel speisen: Masse/Dichte, brennbar, dicht, zerbrechlich, essbar.
Weitere Eigenschaften (Wärmeleitung, Härte …) kommen erst mit dem System, das
sie liest (Feuer, Bruch, Wärme).

### 5.2 Archetypen (Typen)
`Behälter → Flasche → PET-Flasche 1,5 l`. **Vererbung max. 3 Ebenen**, darüber
Komposition. **Start: 60–100 Archetypen** für Wohnung und Supermarkt; weitere
Orte, wenn sie ins Spiel kommen.

### 5.3 Komponenten
Ein Objekt hat nur die Aspekte, die es braucht; jede Komponente hat ein Schema
(Pydantic) mit Plausibilitätsgrenzen. Startsatz nach Bedarf, z. B. `physical`,
`container`, `food`, `electrical`. Weitere (`fuel`, `durability`, `medical`,
`wearable`) erst mit ihrem System.

### 5.4 Affordances (Objekt-Fähigkeiten)
Objekte deklarieren, was sie können, mit Stärke 0–1:
`Schraubenzieher: hebeln 0.4, schrauben 1.0, stechen 0.3`.
Aktionen und Rezepte fordern **Affordances**, nicht bestimmte Objekte. Brücke
zum Freitext: „Ich hebel das Fenster mit dem Schraubenzieher auf“ wird über
Affordance-Werte und Material entschieden.
Entwickelt aus `knowledge_base` `provides:*`, nicht aus `capabilities`.

### 5.5 Stapel und Instanzen (Hybrid)
- **Stapel** bleiben für Fungibles (Wasser, Konserven, Munition, Brennstoff):
  wie v1 `item_id + quantity + quality`.
- **Instanzen** nur für Dinge mit Eigenzustand (Geräte mit Ladung, Behälter mit
  Inhalt, Werkzeug mit Verschleiß).
- Der v1-Katalog wird über einen **Adapter** gelesen, nicht in einem Schritt
  ersetzt. Ledger und Bilanz-Prüfung müssen beide Formen abdecken.

---

## 6. Figuren

- Spieler, Companion und spätere Gruppenmitglieder sind **Figuren in der Szene**
  mit Position, Blickrichtung, aktueller Tätigkeit.
- Biologie wie v1 (Durst, Hunger, Schlaf, Verletzung, Exposition).
- Agenten-Schichten wie v1 §7.
- Companion: LLM wählt *Intentionen* aus einem kuratierten Optionen-Set, die
  Figur führt sie über Sim-Kern-Aktionen aus.
- **Wegfindung liegt im Sim-Kern.** Der Client animiert nur den gelieferten Pfad
  – sonst entsteht eine zweite Wahrheit im Browser.

---

## 7. Lebendes Spiel: Erweitern mit Claude

### 7.1 Ebene Inhalt – zur Laufzeit
Erlaubt zur Laufzeit: **Archetypen und Materialien.** Rezepte nur mit harter
Erhaltungsprüfung (s. u.). **Ereignisse nicht** – die gehören zu §7.2.

Ablauf: Claude schlägt einen Typ als strukturierte Daten vor → Sim-Kern prüft →
Typ wird versioniert mit Herkunft `llm_proposed` angelegt.

**Abdichtung (Typen sind Regeln, Regeln können Ressourcen erzeugen):**
1. **Pflicht-Elterntyp aus dem Kanon** (`curated`). Werte werden an die
   Hüllkurve des Elterntyps geklemmt (Richtwert ±20 %). Eine 800-Wh/kg-Batterie
   besteht keine Prüfung, auch wenn jede Einzelzahl „physikalisch möglich“ wäre.
2. **Affordance-Obergrenzen je Elterntyp** – ein Löffel hebelt nicht mit 1.0.
3. **Loot-Zugehörigkeit kommt nie vom LLM.** Häufigkeit und Fundort leitet der
   Sim-Kern aus der Klasse des Elterntyps ab. Ein neuer Typ **ersetzt** einen
   bestehenden im selben Budget-Slot, er erzeugt keinen Zusatzwert.
4. **Rezepte:** Masse- und Energieerhaltung als harte Prüfung (Output ≤ Input),
   sonst Ablehnung.
5. **Determinismus:** Das Typ-Set wird **pro Spielstand eingefroren**.
   `llm_proposed`-Typen sind erst im **nächsten** Spielstand loot-fähig, damit
   sie keine Seeds unentdeckter Orte verändern.
6. **Kein Hintertür-Spawn:** Ein Spielerwunsch („ich finde ein Solarmodul“)
   darf einen Typ vorschlagen, aber **keine Instanz** erzeugen. Der einzige
   Spieler-Instanzpfad bleibt die #54-Deklaration mit ihren Grenzen.
7. **Kanon-Review** ist die eigentliche semantische Sicherung (Schema erkennt
   keinen Unsinn mit plausiblen Zahlen). **[OFFEN]** Besitzer und Rhythmus.

Provenance: `curated` > `player_verified` > `llm_proposed`.

### 7.2 Ebene Regeln – zwischen den Sitzungen
Neue Systeme (Feuer, Regenwasser, Landwirtschaft, Funk) und Ereignisse als **Mods**:
- Mod-Ordner mit definierten Hooks in die Tick-Phasen (Reihenfolge aus
  CLAUDE.md bleibt bindend).
- Geladen nur, wenn Tests **und** Bilanz-Prüfung grün sind.
- Kein Code entsteht im laufenden Spiel.

### 7.3 Werkstatt-Wunsch
Im Spiel: „Ich will Regenwasser sammeln können.“ → GitHub-Issue → Claude Code /
Codex baut es → Tests → Merge → nächste Sitzung. Kommt zuletzt; der
Issue-Workflow existiert ohnehin schon.

---

## 8. Grafik

- Strenge **Top-Down-Sicht**, Kachelsatz (Böden, Wände, Möbel, Vegetation),
  Figuren-Sprites, Item-Icons, Porträts.
- **Bis zum Szene-Gate nur Platzhalter.** Kunst vor dem Fun-Beweis ist Verschwendung.
- Danach: **Style Bible** (Kachelgröße, Palette, Lichtrichtung, Strichstärke),
  Erzeugung mit **Grok**, **Nachbearbeitungs-Pipeline** (Hintergrund entfernen,
  skalieren, Palette reduzieren, Sprite-Sheets packen).
- Heavy Content bleibt abstrahiert wie in v1.
- **Entschieden (2026-11-29): gezeichneter Stil, keine Pixel-Art.** Raster
  0,25 m; Assets werden mit **32 px je Kachel (128 px/m)** erstellt.
  Standardansicht herausgezoomt mit ca. 10–16 px je Kachel (20–40 m Sicht),
  Zoom von ca. 50 m Überblick bis ca. 8 m Nahsicht, Herunterskalieren per
  Mipmaps.
- Nicht pro Kachel zeichnen: Böden als großflächige Texturen, Wände als
  Auto-Tiles, Möbel/Autos/Figuren als ein Sprite über mehrere Kacheln
  (z. B. Doppelbett 1,6 × 2,0 m = 205 × 256 px).
- Grok-Rohbilder werden in der Pipeline auf diese Zielgröße gerechnet; eine
  spätere Änderung der Auflösung erfordert nur einen neuen Pipeline-Lauf.

---

## 9. KI-Rollen in der Entwicklung

| Wer | Rolle |
|---|---|
| **Claude (Opus)** | Design-Lead, Orchestrator, Architektur, Issues, Review, Wächter des Eisernen Prinzips |
| **Claude (Sonnet/Haiku)** | Implementierung per Sub-Agent |
| **Claude (Fable)** | unabhängige Zweitmeinung zu Design-Entscheidungen |
| **Codex** | Implementierung klar abgegrenzter Issues. Liest `AGENTS.md` → Regeln mit `CLAUDE.md` synchron halten |
| **Grok** | Bilder/Sprites; Red-Team gegen Adjudikator und Typ-Vorschläge (§7.1); Recherche; optional zweiter LLM-Anbieter hinter `app/llm/` |

Regel: **pro Dateibereich genau ein Implementierer.** GitHub-Issues sind die
gemeinsame Schnittstelle. Grok-API-Details und Bildrechte vor Einsatz prüfen.

---

## 10. Tech-Stack

- **Backend bleibt:** Python + FastAPI + SQLite, Sim-Kern, Ledger, Bilanz-Prüfung,
  OSM-Laden, LLM-Abstraktion.
- **Lokale Szene: Phaser 4 + TypeScript + Vite** (entschieden 2026-11-29).
  Client zeichnet und sendet Intentionen; Backend liefert Kachelraster, Pfade
  und Zustand. Gründe: Claude kann den Browser-Client selbst prüfen, Python-Kern
  bleibt, für aktionsbasierte Zeit (§3.1) ausreichend.
  Verworfen: Godot (getrennter Client, schwerere visuelle Prüfung durch Agenten),
  PixiJS (nur Renderer).
- **Vor dem Prototyp festlegen:** Chunk-Format und Delta-Protokoll für Szene-Daten
  (200 × 200 Kacheln × Stockwerke als rohes JSON ist zu viel).
- **Toolchain-Sprung bewusst:** `app/web/` hat heute keinen Build-Schritt;
  TypeScript + Vite ist eine zweite Toolchain neben Python.
- **Agenten-Regeln für Phaser:** nur Phaser-4-API (Modelle kennen überwiegend
  Phaser 3), Phaser-Skills in `.claude/skills/`, ein Feature pro Gespräch,
  Spezifikation vor Code, visuelle Prüfung per Browser-Vorschau statt nur Typcheck.

---

## 11. Offene Entscheidungen

1. **Diagnose v1** – Ergebnis der Spieltests mit echtem LLM (§1.1).
2. ~~Zeit in der lokalen Szene~~ → **aktionsbasiert** (§3.1)
3. ~~Engine für die lokale Szene~~ → **Phaser 4** (§10)
4. ~~Große Gebäude~~ → **zugänglicher Kern, Rest verschlossen** (§4)
5. **Strategische Karte** – Leaflet behalten oder in Phaser? (§3.3)
6. ~~Grafikstil~~ → **gezeichnet, 32 px je 0,25-m-Kachel** (§8)
7. **Kanon-Review** – wer, wie oft (§7.1).
8. **Startregion** – frei wählbar oder festes Testviertel (Straße des Besitzers)?

---

## 12. Baureihenfolge (riskantestes und billigstes zuerst)

0. **Diagnose (Tage, nicht Wochen).** 2–3 protokollierte v1-Durchläufe mit
   echtem LLM. Hypothesen H1–H5 bestätigen oder verwerfen, §1.1 ausfüllen.
1. **Affordances + dünnes Objektmodell im bestehenden v1-Spiel.** ~15
   Materialien, 60–100 Archetypen, Stapel/Instanz-Hybrid über Adapter.
   Prüft billig, ob Freitext damit zündet (H5) – ohne neue Engine.
2. **Szene-Prototyp:** echte Straße mit den hässlichsten Grundrissen,
   Innenräume, Figur, Dach blendet aus, Wegfindung im Sim-Kern, **mindestens
   eine Szene-Entscheidung** (§3.2). Platzhaltergrafik.
   **Gate:** *Erzeugt die Szene Entscheidungen, die die Karte nicht hatte?*
   Wenn nein: §3 neu denken, bevor weiter gebaut wird.
3. **Slice v1 in die Szene heben** (Woche 1, Companion, Verfall). Erst hier
   zeigt sich, ob die Szene das Spiel trägt.
4. **Grafik-Test:** Style Bible + 10 Icons + 20 Kacheln mit Grok, Pipeline.
5. **Laufzeit-Typen (§7.1)** mit Grok-Red-Team gegen die Abdichtung.
6. **Mods (§7.2) und Werkstatt-Wunsch (§7.3).**

Der vollständige Objektmodell-Ausbau (mehr Materialien, Komponenten, Orte)
folgt erst nach dem Szene-Gate und immer zusammen mit dem System, das ihn liest.
