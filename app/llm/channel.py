"""Kanal-Client (#80): bildet ``anthropic.Anthropic().messages.create`` nach.

Die Anfrage geht per HTTP an ``tools/channel/server.mjs`` (127.0.0.1:8790), der sie als
MCP-Channel-Ereignis in eine wartende Claude-Code-Sitzung (Abo statt API) schiebt. Die Antwort
(``reply``-Aufruf, vom Kanal-Server gegen das Werkzeug-Schema validiert) wird in ein Objekt mit
``.content`` / ``.usage`` / ``.stop_reason`` gewandelt, damit ``ClaudePlanner``, Erzaehler und
Ideen unveraendert laufen. Nur Standardbibliothek; kein API-Key.

Eisernes Prinzip: das Ergebnis ist ein Vorschlag; geschrieben wird nur vom Sim-Kern.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any

DEFAULT_URL = os.environ.get("WASTELAND_CHANNEL_URL", "http://127.0.0.1:8790")
DEFAULT_TIMEOUT_S = float(os.environ.get("WASTELAND_CHANNEL_TIMEOUT_S", "120"))


class ChannelError(RuntimeError):
    """Kanal nicht erreichbar, keine Sitzung, Fehlerantwort oder Timeout."""

    def __init__(self, msg: str, status_code: int = 0):
        super().__init__(msg)
        self.status_code = status_code


class ChannelTimeout(ChannelError):
    pass


@dataclass
class TextBlock:
    text: str
    type: str = "text"


@dataclass
class ToolUseBlock:
    name: str
    input: dict
    id: str = ""
    type: str = "tool_use"


@dataclass
class Usage:
    """Geschaetzt (Zeichen/4); die Sitzung meldet keine Token. Cache-Felder 0."""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


@dataclass
class ChannelResponse:
    content: list = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    stop_reason: str = "end_turn"
    model: str = "channel"
    role: str = "assistant"
    id: str = ""
    latency_s: float | None = None


def _jsonable(o: Any) -> Any:
    """Bloecke aus frueheren Antworten (Dataclasses/SDK-Objekte) -> JSON-faehig (Tool-Schleifen)."""
    if isinstance(o, (str, int, float, bool)) or o is None:
        return o
    if isinstance(o, dict):
        return {k: _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if hasattr(o, "model_dump"):
        return _jsonable(o.model_dump())
    if hasattr(o, "__dict__"):
        return {k: _jsonable(v) for k, v in vars(o).items() if not k.startswith("_")}
    return str(o)


def _est_tokens(*parts: Any) -> int:
    n = sum(len(p if isinstance(p, str) else json.dumps(_jsonable(p), ensure_ascii=False)) for p in parts)
    return max(1, n // 4)


class _Messages:
    def __init__(self, client: "ChannelClient"):
        self._c = client

    def create(self, *, model: str | None = None, messages: list, system: Any = None,
               tools: list | None = None, tool_choice: dict | None = None,
               max_tokens: int = 1024, timeout: float | None = None, **ignored: Any) -> ChannelResponse:
        # model, output_config, temperature ... werden bewusst ignoriert: die Sitzung bestimmt das Modell.
        return self._c._request(messages, system, tools, tool_choice, max_tokens, timeout)


class ChannelClient:
    """Drop-in fuer ``anthropic.Anthropic()`` (nur ``.messages.create``)."""

    def __init__(self, url: str | None = None, timeout_s: float | None = None):
        self.url = (url or DEFAULT_URL).rstrip("/")
        self.timeout_s = DEFAULT_TIMEOUT_S if timeout_s is None else timeout_s
        self.messages = _Messages(self)

    def health(self) -> dict:
        try:
            with urllib.request.urlopen(self.url + "/health", timeout=5) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise ChannelError(f"Kanal-Server nicht erreichbar ({self.url}): {e}") from e

    def _request(self, messages, system, tools, tool_choice, max_tokens, timeout) -> ChannelResponse:
        timeout_s = self.timeout_s if timeout is None else float(timeout)
        rid = uuid.uuid4().hex[:8]
        payload = {"id": rid, "system": _jsonable(system), "messages": _jsonable(messages),
                   "tools": _jsonable(tools or []), "tool_choice": _jsonable(tool_choice),
                   "max_tokens": max_tokens, "timeout_s": timeout_s}
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.url + "/request", data=data, method="POST",
                                     headers={"Content-Type": "application/json; charset=utf-8"})
        try:
            with urllib.request.urlopen(req, timeout=timeout_s + 10) as r:
                body = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read().decode("utf-8"))
            except Exception:
                err = {}
            msg = err.get("error") or e.reason
            cls = ChannelTimeout if e.code == 504 else ChannelError
            raise cls(f"Kanal HTTP {e.code}: {msg}", e.code) from None
        except (urllib.error.URLError, OSError) as e:
            raise ChannelError(f"Kanal-Server nicht erreichbar ({self.url}): {e}") from e
        return self._to_response(body, system, messages, tools, rid)

    @staticmethod
    def _to_response(body: dict, system, messages, tools, rid: str) -> ChannelResponse:
        content: list = []
        text = body.get("text")
        tool_name = body.get("tool_name")
        if text:
            content.append(TextBlock(text=text))
        if tool_name:
            inp = body.get("input")
            content.append(ToolUseBlock(name=tool_name, input=inp if isinstance(inp, dict) else {},
                                        id=f"toolu_{rid}"))
        usage = Usage(input_tokens=_est_tokens(system or "", messages, tools or []),
                      output_tokens=_est_tokens(text or "", body.get("input") or ""))
        return ChannelResponse(content=content, usage=usage,
                               stop_reason="tool_use" if tool_name else "end_turn",
                               id=rid, latency_s=body.get("latency_s"))
