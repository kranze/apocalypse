"""Haiku-Testspieler (#79): kleiner Helfer hinter der LLM-Abstraktionsschicht.

Stellt Modell, Preise und einen einzelnen Tool-Use-Aufruf bereit. Der Client entsteht wie in
``ClaudeBackend`` (``anthropic.Anthropic()``, Key aus ``.env`` via ``app.config``, nie ausgegeben).
Das Modell schlaegt nur einen Zug vor; ausgefuehrt wird er vom Sim-Kern (Eisernes Prinzip).
"""
from __future__ import annotations

import time
from typing import Any

HAIKU_MODEL = "claude-haiku-5-5"
HAIKU_PRICE_IN, HAIKU_PRICE_OUT = 1.0, 5.0        # USD je Mio. Token (konfigurierbar per CLI)
SONNET_PRICE_IN, SONNET_PRICE_OUT = 3.0, 15.0     # Uebersetzer/Erzaehler (Annahme, konfigurierbar)


def usage_cost(in_tok: int, out_tok: int, price_in: float, price_out: float) -> float:
    return ((in_tok or 0) * price_in + (out_tok or 0) * price_out) / 1e6


def make_client() -> Any:
    """Anthropic-Client wie in ``ClaudeBackend`` (laedt ``.env`` ueber ``app.config``)."""
    import app.config  # noqa: F401
    import anthropic
    return anthropic.Anthropic()


class HaikuPlayer:
    """Ein Aufruf je Zug: ``decide(system, user, tool)`` -> (Tool-Eingabe | None, Meta mit Usage)."""

    def __init__(self, model: str = HAIKU_MODEL, client: Any = None,
                 price_in: float = HAIKU_PRICE_IN, price_out: float = HAIKU_PRICE_OUT):
        self.model = model
        self.client = client if client is not None else make_client()
        self.price_in, self.price_out = price_in, price_out

    def decide(self, system: str, user: str, tool: dict, max_tokens: int = 600):
        meta = {"in_tok": 0, "out_tok": 0, "cost_usd": 0.0, "latency_s": 0.0, "error": None}
        t0 = time.time()
        raw = None
        try:
            r = self.client.messages.create(
                model=self.model, max_tokens=max_tokens,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                tools=[tool], tool_choice={"type": "auto"},
                messages=[{"role": "user", "content": user}])
            meta["in_tok"] = (r.usage.input_tokens or 0) + (
                getattr(r.usage, "cache_read_input_tokens", 0) or 0) + (
                getattr(r.usage, "cache_creation_input_tokens", 0) or 0)
            meta["out_tok"] = r.usage.output_tokens or 0
            raw = next((b.input for b in r.content
                        if b.type == "tool_use" and b.name == tool["name"]), None)
            if raw is None:
                meta["text"] = "".join(b.text for b in r.content if b.type == "text")[:500]
        except Exception as e:                      # Netz/API: Zug wird uebersprungen
            meta["error"] = f"{type(e).__name__}: {str(e)[:160]}"
        meta["latency_s"] = round(time.time() - t0, 2)
        meta["cost_usd"] = usage_cost(meta["in_tok"], meta["out_tok"], self.price_in, self.price_out)
        return raw, meta
