# Wasteland – DESIGN v2 (Entwurf)

> Status: **Entwurf, nicht beschlossen.** Ersetzt nach Freigabe `DESIGN.md` (v1).
> Was v1 sagt und hier nicht widerrufen wird, gilt weiter (Survival-Biologie,
> Ressourcen-Erhaltung, Agenten-Schichten, Konfliktquellen, Funk-Tech, Civ-Brücke).
> Offene Entscheidungen sind mit **[OFFEN]** markiert und in §11 gesammelt.

---

## 1. Warum ein Redesign

Der Vertical Slice „Die erste Woche“ (v1) ist technisch fertig und balanciert
(`docs/BALANCE.md`: 5 Ausgänge, keine dominante Strategie). v2 ändert nicht den
Grundgedanken, sondern **wie man ihn spielt und wie das Spiel wächst**:

- Von „Karte als Menü“ zu einer **Spielwelt mit Figuren**.
- Von einer flachen Item-Tabelle zu einem **realistischen, erweiterbaren Objektmodell**.
- Claude ist nicht nur Erzähler/Adjudikator, sondern **fester Mit-Entwickler**:
  das Spiel wird laufend mit Claude weitergebaut und gemoddet.

**[OFFEN] Diagnose v1:** Was hat beim Spielen des Slices nicht gezündet? Die
Antwort muss in diesen Abschnitt, bevor v2 freigegeben wird.

---

## 2. Pfeiler (unverhandelbar)

1. **Echte Orte.** Die Welt ist OpenStreetMap. Dein Zuhause ist dein Zuhause.
2. **Virus-Prämisse.** Fast alle tot, ~100.000 Überlebende weltweit, keine Zombies.
   Der Gegner ist Zeit, Zerfall, Natur.
3. **Vom Überleben zur Gemeinschaft.** Phasen von Tagen bis Generationen.
4. **Eisernes Prinzip.** Sim-Kern = einzige Wahrheit. LLMs schlagen vor, der
   Sim-Kern validiert und schreibt. Neu für v2 präzisiert:
   > **Neue *Typen* darf eine KI vorschlagen. Neue *Instanzen* entstehen nur
   > durch Sim-Kern-Regeln.**
5. **So realistisch wie spielrelevant.** Realismus entsteht durch systemische
   Regeln (Material × Fähigkeit × Physik), nicht durch die Zahl der Eigenschaften.
   Jede simulierte Größe muss eine Spielerentscheidung beeinflussen können.
6. **Lebendes Spiel.** Inhalte wachsen zur Laufzeit, Regeln wachsen zwischen den
   Sitzungen – beides mit Claude, beides abgesichert.

---

## 3. Zwei Maßstäbe

| | Strategische Karte | Lokale Szene |
|---|---|---|
| Darstellung | OSM-Karte (wie v1) | Top-Down-Kachelwelt mit Figuren, ~1 m/Kachel |
| Ausschnitt | Region bis Kontinent | ~200 × 200 m um den Spieler |
| Bewegung | Reise über Straßengraph, kostet Spielzeit | Figur läuft frei |
| Zweck | Routen, Ziele wählen, Reisen, Funk, Überblick | Durchsuchen, Bauen, Begegnungen, Konflikte |
| Zeit | stark komprimiert | **[OFFEN]** Echtzeit mit Pause oder aktionsbasiert |

- **Wechsel:** Auf der Karte ein Ziel wählen → Reise → Ankunft öffnet die lokale
  Szene. Herauszoomen aus der Szene führt zurück auf die Karte.
- **Gebäude betreten ist nahtlos:** keine Ladeszene, das Dach blendet aus, darunter
  der Innenraum.
- Die lokale Szene wird aus OSM gerastert: Straßen, Wege, Grünflächen, Wasser,
  Gebäudewände aus echten Grundrissen. Lücken füllt prozedurale Ausstattung
  (Zäune, Autos, Bäume) – deterministisch.
- v1-Bausteine bleiben: OSM-Laden, Chunk-Streaming, Straßengraph (für die Karte
  und für Wege in der Szene).

---

## 4. Innenräume (prozedural aus OSM)

OSM liefert Grundriss, Typ (`building`, `shop`, `amenity`), oft `building:levels`,
selten `entrance`. Innenräume liefert es praktisch nie. Daher:

1. Grundriss rastern, **Tür** an OSM-`entrance` oder an die straßenzugewandte Seite.
2. **Raumaufteilung nach Typ-Vorlage** (Gebäude-Archetypen, Daten, erweiterbar):
   - Wohnhaus: Flur, Küche, Bad, Wohn-/Schlafzimmer, ggf. Keller
   - Supermarkt: Verkaufsfläche mit Regalreihen, Kasse, Lager, Kühlraum
   - Apotheke, Baumarkt, Tankstelle, Praxis … je eigene Vorlage
3. **Möbel und Behälter** nach Raumtyp. Inhalt entsteht weiterhin **lazy** beim
   ersten Durchsuchen (v1-Mechanik).
4. **Deterministisch:** `seed = hash(world_seed, osm_id)` – dasselbe Haus sieht
   immer gleich aus.
5. **Stockwerke** aus `building:levels`; Wechsel über Treppen-Kacheln.
6. **Große Gebäude** (Mall, Klinik): **[OFFEN]** begrenzen auf Erdgeschoss oder
   zugängliche Teilbereiche.
7. Spielerwissen (#54) bekommt echte Orte: der deklarierte Akku steht im Keller.

Der Generator ist Sim-Kern-Code. Ein LLM darf höchstens Flair-Text beisteuern.

---

## 5. Objektmodell

Ersetzt die flache `item_catalog`-Tabelle durch vier Bausteine.

### 5.1 Materialien
Eigene Tabelle. Eigenschaften u. a.: Dichte, Heizwert, Festigkeit, Härte,
Wärmeleitfähigkeit, wasserdicht, brennbar, rostet/verrottet, essbar.
Ziel: **50–80 Materialien**. Viel Verhalten folgt allein daraus (Glas zerbricht,
PET nicht; Holz brennt, Stahl nicht).

### 5.2 Archetypen (Typen) mit Vererbung
`Behälter → Flasche → PET-Flasche 1,5 l`. Ein Archetyp erbt Komponenten und
Werte vom Elternteil und überschreibt nur Abweichungen.
Startumfang: **300–500 Archetypen**, die Wohnung, Supermarkt, Apotheke,
Baumarkt und Tankstelle realistisch abdecken. Danach Wachstum über §7.

### 5.3 Komponenten
Ein Objekt hat nur die Aspekte, die es braucht. Jede Komponente hat ein Schema
(Pydantic/JSON-Schema) mit Plausibilitätsgrenzen.

| Komponente | Beispiele für Felder |
|---|---|
| `physical` | Maße, Masse, Material(-anteile) |
| `container` | Volumen, dicht, Zugriffszeit |
| `food` | kcal, Makros, Wassergehalt, Verderb, Zubereitung nötig |
| `electrical` | Spannung, Kapazität Wh, Leistung W, Anschluss |
| `fuel` | Heizwert, Brenndauer |
| `durability` | Haltbarkeit, Verschleiß pro Nutzung |
| `medical` | Wirkung, Dosis, Haltbarkeit |
| `wearable` | Isolation, Schutz, Slot |

Präzise, wo es ums Überleben geht (Energie, Wasser, kcal, Gewicht, Volumen);
grob bei allem anderen.

### 5.4 Fähigkeiten (Affordances)
Objekte deklarieren, was sie können, mit Stärke 0–1:
`Schraubenzieher: hebeln 0.4, schrauben 1.0, stechen 0.3`.
Aktionen und Rezepte fordern **Fähigkeiten**, nicht bestimmte Objekte. Das ist
die Brücke zum Freitext: „Ich hebel das Fenster mit dem Schraubenzieher auf“ wird
über Fähigkeitswerte und Material entschieden, nicht über Sonderfall-Listen.
Baut auf der vorhandenen `capabilities`-Tabelle auf.

### 5.5 Typ vs. Instanz
- **Typ** (Archetyp): was ein Ding *ist*. Unveränderlich im Spiel, versioniert.
- **Instanz**: ein konkretes Ding mit Zustand (Ort, Füllstand, Ladung,
  Abnutzung, Qualität). Entsteht nur durch Sim-Kern (Loot, Crafting, Deklaration).
- Bilanz-Prüfung und Ledger (v1) arbeiten auf Instanzen weiter.

---

## 6. Figuren

- Spieler, Companion und spätere Gruppenmitglieder sind **Figuren in der lokalen
  Szene** mit Position, Blickrichtung, aktueller Tätigkeit.
- Biologie wie v1 (Durst, Hunger, Schlaf, Verletzung, Exposition; Performance
  statt binärem Tod).
- Agenten-Schichten wie v1 §7 (Datensatz / Leichtgewicht / voller Agent).
- Companion-Verhalten: LLM wählt *Intentionen* aus einem kuratierten Optionen-Set,
  die Figur führt sie über Sim-Kern-Aktionen aus (Wegfindung, Durchsuchen …).

---

## 7. Lebendes Spiel: Erweitern mit Claude

### 7.1 Ebene Inhalt – zur Laufzeit
Neue Archetypen, Materialien, Rezepte, Gebäude-Vorlagen, Ereignisse.

Ablauf am Beispiel „Spieler findet ein 400-W-Solarmodul, das es im Katalog
noch nicht gibt“:
1. Claude schlägt den Archetyp als strukturierte Daten vor.
2. Sim-Kern prüft: Schema, Plausibilität (Masse ↔ Material × Volumen,
   Leistung ↔ Fläche, keine kcal/Energie aus dem Nichts), Knowledge Base.
3. Typ wird versioniert mit Herkunft `llm_proposed` angelegt.
4. Ob und wo eine **Instanz** existiert, entscheidet die Loot-Logik.
5. Bewährte Typen gehen per Review in den **Kanon** (`curated`).

Provenance wie v1-KB: `curated` > `player_verified` > `llm_proposed`.

### 7.2 Ebene Regeln – zwischen den Sitzungen
Neue Systeme (Feuer, Regenwasser, Landwirtschaft, Funk …) als **Mods**:
- Mod-Ordner mit definierten Hooks in die Tick-Phasen (Reihenfolge aus CLAUDE.md
  bleibt bindend).
- Ein Mod wird nur geladen, wenn Tests **und** Bilanz-Prüfung grün sind.
- Kein Code entsteht im laufenden Spiel (Determinismus, Sicherheit).

### 7.3 Werkstatt-Wunsch
Im Spiel: „Ich will Regenwasser sammeln können.“ → wird zu einem GitHub-Issue →
Claude Code / Codex baut es → Tests → du mergst → nächste Sitzung ist es drin.
Das Spiel ist damit selbst Eingang für seine Weiterentwicklung.

---

## 8. Grafik

- Strenge **Top-Down-Sicht** (keine Isometrie), Kachelsatz für Böden, Wände,
  Möbel, Vegetation; Figuren-Sprites; Item-Icons; Porträts.
- **Style Bible** zuerst (Kachelgröße, Palette, Lichtrichtung, Strichstärke),
  jeder Bild-Prompt referenziert sie.
- Erzeugung mit **Grok** (siehe §9), danach **Nachbearbeitungs-Pipeline** per
  Skript: Hintergrund entfernen, auf Zielgröße skalieren, auf feste Palette
  reduzieren, zu Sprite-Sheets packen. Erst die Pipeline macht ein Set konsistent.
- Heavy Content (Leichen, Gewalt) bleibt abstrahiert wie in v1.
- **[OFFEN]** Kachelgröße und Stil (Pixel-Art vs. gezeichnet).

---

## 9. KI-Rollen in der Entwicklung

| Wer | Rolle |
|---|---|
| **Claude (Opus)** | Design-Lead, Orchestrator, Architektur, Issues schneiden, Review, Wächter des Eisernen Prinzips |
| **Claude (Sonnet/Haiku)** | Implementierung per Sub-Agent (wie bisher) |
| **Codex** | Implementierung klar abgegrenzter Issues, parallel. Liest `AGENTS.md` → gemeinsame Regeln mit `CLAUDE.md` synchron halten |
| **Grok** | Bilder/Sprites; Red-Team gegen Adjudikator und Typ-Vorschläge; unabhängige Design-Kritik; Recherche; optional zweiter LLM-Anbieter hinter `app/llm/` |

Regel: **pro Dateibereich genau ein Implementierer.** GitHub-Issues sind die
gemeinsame Schnittstelle. Grok-API-Details und Bildrechte vor Einsatz prüfen.

Im Spiel selbst bleibt Modellwahl wie v1 §7 (Haiku Masse, Sonnet Adjudikation
und Dialog, Opus Anspruchsvolles), alles hinter `app/llm/`.

---

## 10. Tech-Stack

- **Backend bleibt:** Python + FastAPI + SQLite, Sim-Kern, Ledger, Bilanz-Prüfung,
  OSM-Laden, LLM-Abstraktion. Übernommen, nicht neu geschrieben.
- **Frontend:** strategische Karte weiter Leaflet/MapLibre; lokale Szene mit
  **Phaser 4 + TypeScript + Vite** (entschieden 2026-11-29). Der Client zeichnet
  nur und sendet Intentionen; das Backend liefert Kachelraster und Zustand
  (WebSocket). Gründe: Claude kann den Browser-Client selbst starten und prüfen,
  Karte und Szene in einer Anwendung, Python-Kern bleibt unangetastet.
  Verworfen: Godot (stärker für native Builds, aber getrennter Client und
  schwerere visuelle Prüfung durch Agenten), PixiJS (nur Renderer).
- **Agenten-Regeln für Phaser:** nur Phaser-4-API (Modelle rutschen gern in
  Phaser 3), Phaser-Skills im Projekt, ein Feature pro Gespräch, Spezifikation
  vor Code, visuelle Prüfung per Browser-Vorschau/Screenshot statt nur Typcheck.
- Objektmodell: Archetypen/Materialien als versionierte Daten-Dateien im Repo
  (Kanon) + DB-Tabelle für Laufzeit-Erweiterungen.

---

## 11. Offene Entscheidungen

1. **Diagnose v1** – was hat am Slice nicht funktioniert? (§1)
2. **Zeit in der lokalen Szene** – Echtzeit mit Pause oder aktionsbasiert? (§3)
3. ~~Engine für die lokale Szene~~ → **Phaser 4** (§10)
4. **Große Gebäude** – wie begrenzen? (§4)
5. **Grafikstil** – Kachelgröße, Pixel-Art vs. gezeichnet. (§8)
6. **Kanon-Prozess** – wer reviewt `llm_proposed`-Typen, wie oft? (§7.1)
7. **Startregion** – frei wählbar oder festes Testviertel für den ersten Prototyp?

---

## 12. Baureihenfolge (riskantestes zuerst)

0. **Dieses Dokument** freigeben, offene Entscheidungen 1–3 klären.
1. **Prototyp „Straße → Szene“:** echte Straße rastern, 5 Häuser mit generierten
   Innenräumen, eine Figur läuft hinein, Dach blendet aus. Platzhaltergrafik.
   → Prüft Pfeiler 1 + Zwei-Maßstäbe-Ansatz.
2. **Objektmodell v2:** Materialien, Archetypen, Komponenten, Fähigkeiten;
   Migration des v1-Katalogs; Bilanz-Prüfung bleibt grün.
3. **Grafik-Test:** Style Bible + 10 Icons + 20 Kacheln mit Grok, durch die
   Pipeline. Hält das Set als Einheit?
4. **Laufzeit-Erweiterung (§7.1)** mit Grok-Red-Team gegen Typ-Vorschläge.
5. **Slice v1 in die neue Darstellung heben** (Woche 1, Companion, Verfall).
6. **Mod-Schnittstelle (§7.2)** und Werkstatt-Wunsch (§7.3).

**Gate nach Schritt 1:** Fühlt sich der Wechsel Karte ↔ Szene und das Laufen
durch die eigene Straße gut an? Wenn nein, wird §3 neu gedacht, bevor das
Objektmodell gebaut wird.
