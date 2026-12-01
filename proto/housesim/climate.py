"""Einfaches, deterministisches Temperaturmodell (#69).

Reine Funktionen von (Seed, Spielzeit t in Minuten, Startdatum): keine eigene Zustandshaltung,
daher reproduzierbar und snapshot-/restore-sicher. Nur der Sim-Kern ruft sie auf.

- Aussen: Jahreszeit (Kosinus ueber das Jahr) + Tageskurve (Maximum 15 Uhr) + geseedetes
  Tagesrauschen (zwischen den Tagen linear verbunden, also stetig).
- Innen: solange der Strom (Heizung) laeuft ~20 Grad; danach Annaeherung an die Aussen-
  temperatur mit Zeitkonstante ``INDOOR_TAU_DAYS`` (Tagesmittel + gedaempfte Tagesschwankung).
"""
from __future__ import annotations

import math
import random

START_DOY = 135                # Standard-Startdatum: Mitte Mai (15. Mai = Tag 135 im Jahr)
INDOOR_HEATED_C = 20.0
INDOOR_TAU_DAYS = 1.5          # Zeitkonstante nach Ausfall der Heizung (1-2 Tage)
INDOOR_SWING_K = 0.25          # Anteil der Tagesschwankung, der nach innen durchschlaegt
YEAR_MEAN_C, YEAR_AMP_C = 10.5, 9.5      # Jahresmittel / halbe Jahresamplitude (Mitteleuropa)
COLDEST_DOY = 20
DAY_AMP_C = 4.5                # halbe Tagesamplitude
NOISE_SD_C, NOISE_MAX_C = 2.5, 5.0
DAY_MIN = 1440.0
_noise_cache = {}


def _start_min():
    from .sources import START_MIN       # Spielbeginn 07:00 (Anzeige-Offset der Spielzeit)
    return float(START_MIN)


def start_doy(sim):
    """Startdatum (Tag im Jahr); Konfig: ``sim.start_doy`` (Standard Mitte Mai)."""
    return getattr(sim, "start_doy", START_DOY)


def _day_noise(seed, day_index):
    k = (seed, day_index)
    if k not in _noise_cache:
        r = random.Random(f"{seed}|temp|{day_index}")
        _noise_cache[k] = max(-NOISE_MAX_C, min(NOISE_MAX_C, r.gauss(0.0, NOISE_SD_C)))
    return _noise_cache[k]


def _clock_min(t):
    """Absolute Spielminute seit Mitternacht des Starttages."""
    return t + _start_min()


def daily_mean(sim, t):
    """Tagesmittel der Aussentemperatur (Jahreszeit + Rauschen) zur Zeit t."""
    cm = _clock_min(t)
    d = cm / DAY_MIN                              # Tage seit Mitternacht des Starttages
    doy = start_doy(sim) + d
    season = YEAR_MEAN_C - YEAR_AMP_C * math.cos(2 * math.pi * (doy - COLDEST_DOY) / 365.0)
    # Rauschen: Mittelpunkte der Tage (12 Uhr) als Stuetzstellen, dazwischen linear
    x = d - 0.5
    i = math.floor(x)
    f = x - i
    noise = (1 - f) * _day_noise(sim.seed, i) + f * _day_noise(sim.seed, i + 1)
    return season + noise


def outdoor_temp(sim, t):
    """Aussentemperatur in Grad C zur Spielzeit t (Minuten)."""
    hour = (_clock_min(t) % DAY_MIN) / 60.0
    return daily_mean(sim, t) + DAY_AMP_C * math.cos(2 * math.pi * (hour - 15.0) / 24.0)


def heating_off_t(sim):
    """Spielminute, ab der die Heizung ausfaellt (Strom faellt unter die Warm-Schwelle)."""
    return float(getattr(sim, "cold_end_min", 1e18))


def indoor_temp(sim, t):
    """Raumtemperatur in Grad C: ~20 solange Strom/Heizung laeuft, danach Annaeherung nach aussen."""
    t0 = heating_off_t(sim)
    if t <= t0:
        return INDOOR_HEATED_C
    mean = daily_mean(sim, t)
    swing = outdoor_temp(sim, t) - mean
    decay = math.exp(-((t - t0) / DAY_MIN) / INDOOR_TAU_DAYS)
    return mean + (INDOOR_HEATED_C - mean) * decay + INDOOR_SWING_K * swing * (1.0 - decay)


CELLAR_BASE_C = 12.0           # Keller (#83): kuehl und traege, kaum Tages-/Heizungseinfluss
CELLAR_SEASON_K = 0.12         # Anteil der Jahreszeitenschwankung (Jahresmittel +-9,5 -> +-1,1 Grad)
CELLAR_HEATED_BONUS_C = 0.5    # solange die Heizung laeuft, etwas waermer


def cellar_temp(sim, t):
    """Kellertemperatur in Grad C: ~10-14, ohne Tagesgang und ohne Rauschen (rein jahreszeitlich)."""
    doy = start_doy(sim) + _clock_min(t) / DAY_MIN
    season = YEAR_MEAN_C - YEAR_AMP_C * math.cos(2 * math.pi * (doy - COLDEST_DOY) / 365.0)
    heated = CELLAR_HEATED_BONUS_C if t <= heating_off_t(sim) else 0.0
    return CELLAR_BASE_C + CELLAR_SEASON_K * (season - YEAR_MEAN_C) + heated


def temp_at(sim, t, indoor, level=0):
    """Temperatur am Ort: Keller (``level < 0``, innen) kuehl und gleichmaessig, sonst innen/aussen."""
    if indoor and level < 0:
        return cellar_temp(sim, t)
    return indoor_temp(sim, t) if indoor else outdoor_temp(sim, t)
