"""Prototyp: Haus-Bot-Test (DESIGN v2, #57) - Grundbausteine, Weltgraph, Bot-Strategien."""
from .bots import STRATEGIES
from .runner import run, run_all
from .sim import Result, Sim

__all__ = ["Sim", "Result", "STRATEGIES", "run", "run_all"]
