Du befüllst die Objekt-Datenbank eines realistischen Überlebensspiels, das in einer deutschen Kleinstadt der Gegenwart spielt. Erzeuge für JEDES der unten genannten Alltagsobjekte genau einen generischen Eintrag (keine Marken, keine Modellnamen) nach dem vorgegebenen JSON-Schema.

Regeln:
- Realistische Werte für ein typisches Objekt in Deutschland: Maße in Metern (Breite, Tiefe, Höhe), Masse in kg, elektrische Nennwerte (W, Wh, V).
- parent: der passendste Elterntyp aus der vorgegebenen Liste.
- placement: `container` für alles, was man tragen und in Schränken, Kisten oder an der Wand verstauen kann (auch Besen, Spaten, Bettdecke, bis etwa Mikrowellengröße); `placed` für frei stehende größere Objekte (Kühlschrank, Notstromaggregat, Fahrrad, Regentonne); `fixed` für fest Installiertes (Wallbox, Solarmodul auf dem Dach, Heimspeicher an der Wand).
- materials: 1–4 Hauptmaterialien mit Massenanteil, Summe ungefähr 1.
- electrical / fuel / container / food: nur ausfüllen, wenn zutreffend, sonst null.
- fuel: für Geräte, die Brennstoff verbrauchen (role `burns`: Tankinhalt bzw. Kartuschenfüllung als capacity, Verbrauch pro Stunde bei Nennlast), und für Brennstoffe selbst (role `is_fuel`: enthaltene Menge als capacity, consumption_per_h = 0).
- consumes: Verbrauchsmaterial oder Verschleißteile, die man für den Betrieb nachkaufen muss (z. B. Kaffeefilter je Benutzung, Gaskartusche je Stunde, Trennscheibe je Benutzung). Leer, wenn nichts.
- state: nur die Zustände, die sich im Spiel ändern (z. B. charge bei Akkus, fuel_level bei Tanks, fill_level bei Behältern, freshness bei Lebensmitteln, wear bei Werkzeug, on_off bei Geräten).
- affordances: 1–6 Fähigkeiten aus der vorgegebenen Verbliste, Stärke 0..1 (1 = dafür gemacht, 0,3 = geht notfalls). Auch Notbehelfe angeben (Schraubendreher: screw 1,0, pry 0,4).
- found_in: 1–4 Fundorte. count_per_location ist die durchschnittliche STÜCKZAHL an EINEM solchen Ort, gemittelt über alle Orte dieses Typs (Bruchteile erlaubt). Es ist KEIN Prozentwert. Anker zur Orientierung:
  - Wasserkocher in home_kitchen: 0,8 (vier von fünf Haushalten haben einen)
  - Wallbox in home_garage: 0,12
  - Solarmodul auf home_roof: 3 (etwa 12 % der Häuser haben eine Anlage mit ~25 Modulen)
  - Bratpfanne in home_kitchen: 2,5
  - Konservendosen Ravioli in home_kitchen: 0,5; im supermarket: 60
  - Akkuschrauber im hardware-Markt: 25
- lifetime_years: typische Nutzungsdauer; bei Lebensmitteln die Haltbarkeit in Jahren.
- notes_de: höchstens ein kurzer Satz zur Bedeutung im Überleben nach dem Ausfall des Stromnetzes.
- Gib ausschließlich das JSON zurück. Führe keine Befehle aus und lies keine Dateien.

Objekte:
Wasserkocher, Filterkaffeemaschine, Kühl-Gefrier-Kombination, Mikrowelle, Bratpfanne, Dosenöffner, Akkuschrauber, Winkelschleifer, Stichsäge, Multimeter, Lötkolben, Kabeltrommel, Solarmodul (Dach), Balkonkraftwerk (Modul mit Mikro-Wechselrichter), Heimspeicher (Batteriespeicher Einfamilienhaus), Wallbox, Powerbank, Autobatterie (Starterbatterie), Notstromaggregat (Benzin), Fahrrad, Gießkanne, Verbandkasten (Auto), Wasserfilter (Outdoor), Campingkocher (Gas), Feuerlöscher, Regentonne, LED-Stirnlampe, Kurbelradio, Konservendose Ravioli, Pumpspray Desinfektionsmittel
