"""Prototyp: Generator fuer ein 200x200-m-Startgebiet auf 0,25-m-Raster (DESIGN v2, #55/#56)."""
from .generator import SIZE, T, dumps, generate
from .viewer import render_html

__all__ = ["SIZE", "T", "generate", "dumps", "render_html"]
