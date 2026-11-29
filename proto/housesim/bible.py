"""Welt-Bibel (#62): statischer Textblock fuer alle LLM-Rollen (Uebersetzer, Erzaehler).

Die Bibel legt Ton und Regeln fest - sie ist KEINE Faktenquelle. Was existiert, passiert oder
gefunden wird, entscheidet allein der Sim-Kern. Der Block ist statisch und wird deshalb als
eigener, cachebarer System-Block gesendet (Prompt-Caching)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).with_name("data") / "world_bible.md"

HEADER = ("TON UND REGELN DER WELT (verbindlich, aber KEINE Fakten): Der folgende Text legt "
          "Stimmung und Spielregeln fest. Was konkret existiert, passiert oder gefunden wird, "
          "kommt ausschliesslich vom Sim-Kern und aus der Chronik, nie aus diesem Text.\n\n")


@lru_cache(maxsize=1)
def text():
    return PATH.read_text(encoding="utf-8").strip()


def block():
    """System-Block (Text) mit Kennzeichnung 'Ton und Regeln, keine Fakten'."""
    return HEADER + text()
