"""Kinderzimmer (#82): welche Raeume eines Wohnhauses werden Kinderzimmer?

Eigene kleine Funktion, damit der Generator-Grundriss (feste Vorlagen) und der parametrische
OSM-Grundriss dieselbe Regel nutzen. Reine Entscheidung ohne Geometrie: der Aufrufer meldet
Kandidaten (zusaetzliche Schlafraeume, die nicht das Elternschlafzimmer sind) und baut die Raeume
mit ``room_def``.
"""
from __future__ import annotations

KIDS_TYPE = "kinderzimmer"
KIDS_NAME = "Kinderzimmer"
# Wahrscheinlichkeit, dass ein Kandidat zum Kinderzimmer wird (sonst Schlafzimmer 2 / Gaestezimmer)
KIDS_P = {"efh_large": 0.95, "efh_small": 0.85, "dhh": 0.8, "osm": 0.85}
KIDS_MAX = 2                    # hoechstens zwei Kinderzimmer je Haus
KIDS_MIN_AREA_M2 = 5.5          # kleinere Raeume taugen nicht (Bett + Schrank muessen passen)
KIDS_MAX_AREA_M2 = 22.0         # zu grosse Raeume bleiben Schlafzimmer / Wohnraeume
JUGEND_P = 0.4                  # Anteil Jugendzimmer (Jugendbett statt Kinderbett)


def pick_kids_rooms(rng, candidates, p=KIDS_P["osm"]):
    """candidates: [{"id": beliebig, "area_m2": float}]; Rueckgabe: Liste der ids, die
    Kinderzimmer werden (hoechstens KIDS_MAX, in Kandidatenreihenfolge). Genau ein Zufallszug je
    zulaessigem Kandidaten (deterministisch aus dem uebergebenen rng)."""
    out = []
    for c in candidates:
        if not KIDS_MIN_AREA_M2 <= c.get("area_m2", KIDS_MIN_AREA_M2) <= KIDS_MAX_AREA_M2:
            continue
        if len(out) < KIDS_MAX and rng.random() < p:
            out.append(c["id"])
    return out


# Nutzung eines Kandidatenraums, wenn er kein Kinderzimmer wird: Schlafzimmer 2 (genug Platz fuer
# ein Doppelbett) oder, bei kleinen Raeumen, Arbeitszimmer/Gaestezimmer
ALT_ROOMS = {"schlafzimmer2": ("Schlafzimmer 2", "schlafzimmer", "schlafzimmer2"),
             "arbeitszimmer": ("Arbeitszimmer", "arbeitszimmer", "arbeitszimmer")}


def room_def(is_kids, rng, alt="schlafzimmer2"):
    """(Name, Raumtyp, Einrichtungsschluessel) fuer einen Kandidatenraum."""
    if not is_kids:
        return ALT_ROOMS[alt]
    return KIDS_NAME, KIDS_TYPE, "jugendzimmer" if rng.random() < JUGEND_P else "kinderzimmer"
