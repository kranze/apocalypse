# LLM-Kanal: Spiel-Rollen ueber eine wartende Claude-Code-Sitzung (#80)

Prototyp. Statt der Anthropic-API (Guthaben) beantwortet eine **interaktive Claude-Code-Sitzung auf dem Abo**
die LLM-Anfragen des Spiels (Uebersetzer/Planer, Erzaehler, Ideen). Anbindung ueber einen MCP-**Channel**
(Forschungsvorschau, Doku: code.claude.com/docs/en/channels-reference.md).

```
Spiel-Server --POST /request--> server.mjs (127.0.0.1:8790) --notifications/claude/channel--> Claude-Sitzung
Spiel-Server <--HTTP-Antwort--- server.mjs <------- Werkzeug reply (validiert) --------------- Claude-Sitzung
```

- `server.mjs`: stdio-MCP (capability `experimental['claude/channel']`, Werkzeug `reply`, `instructions`) plus HTTP
  `POST /request`, `GET /health`. `reply` wird gegen das mitgeschickte `input_schema` validiert; ein Fehler geht als
  Werkzeugfehler an Claude zurueck (es korrigiert und ruft `reply` mit derselben `id` erneut auf).
- `app/llm/channel.py`: `ChannelClient` bildet `client.messages.create(...)` nach (Antwort: `.content` mit
  `tool_use`/`text`-Bloecken, `.usage` geschaetzt, `.stop_reason`). `ClaudePlanner`, Erzaehler und Ideen laufen unveraendert.
- Der Haiku-Testspieler (`llm_player.py`) bleibt bei der API; `--backend channel` betrifft nur den Uebersetzer.

## Einrichtung (einmalig)

```powershell
cd tools\channel
npm install
```

Node >= 20 (getestet mit v26). Kein Bun, kein API-Key.

## Manueller Test (User)

1. **Terminal 1** (offen lassen): `powershell -File tools\channel\start-session.ps1`
   - Warnbildschirm: **I am using this for local development** waehlen.
   - Erster Start: "New MCP server found in this project: wasteland" -> **Use this MCP server**.
   - Hinweiszeile "Channels (experimental) messages from server:wasteland ..." muss erscheinen.
   - Bei Org-Policy "blocked": Admin muss Channels aktivieren (Pro/Max ohne Organisation: kein Problem).
2. **Terminal 2**: `curl http://127.0.0.1:8790/health` -> `"session_connected": true`.
3. Rauchtest ohne Spiel:
   `curl -X POST http://127.0.0.1:8790/request -H "Content-Type: application/json" -d "{\"messages\":[{\"role\":\"user\",\"content\":\"Sag Hallo in einem Satz.\"}]}"`
   -> JSON mit `text`; in Terminal 1 siehst du die Anfrage und den `reply`-Aufruf (dort steht die Antwort nicht im Klartext).
4. **Terminal 3**, Spiel-Server (nicht der laufende auf 8160 noetig; eigener Port empfohlen):
   `python -m proto.housesim.server --port 8161 --backend channel --narrate llm`
   Oder Konsole: `python -m proto.housesim.play --backend channel --narrate llm`.
5. Im Browser einen Freitext-Zug spielen. Latenz je Zug: `/health` -> `last_latency_s`, oder in der Sitzungs-Log-Datei
   des Spiels. **Ergebnis hier eintragen:**

   | Datum | Modell | Rolle | Latenz je Anfrage | Bemerkung |
   |---|---|---|---|---|
   | | | | | |

Erste `reply`-Aufrufe fragen ggf. nach Berechtigung, falls `.claude/settings.json` nicht greift (siehe Risiken).

## Konfiguration (Umgebungsvariablen)

| Variable | Standard | Wirkung |
|---|---|---|
| `CHANNEL_PORT` | 8790 | HTTP-Port des Kanal-Servers (Server-Seite) |
| `CHANNEL_TIMEOUT_S` | 120 | Standard-Timeout je Anfrage (ein Client kann `timeout_s` mitsenden) |
| `CHANNEL_CLEAR_AFTER` | 40 | nach so vielen Anfragen: `needs_clear: true` in `/health` + Log |
| `WASTELAND_CHANNEL_URL` | http://127.0.0.1:8790 | Ziel des `ChannelClient` |
| `WASTELAND_CHANNEL_TIMEOUT_S` | 120 | Client-Timeout |

## Tool-Schleifen / Folgenachrichten

Der Client schickt bei jedem Aufruf die **gesamte** Nachrichtenliste (inkl. `tool_use`/`tool_result`-Bloecke, als JSON
serialisiert). Jede Anfrage ist ein eigenes Kanal-Ereignis mit eigener `id`; die Sitzung beantwortet immer die letzte
Nachricht. Zustand lebt im Spiel, nicht in der Sitzung.

## Kontextwachstum

Jede Anfrage bleibt im Kontext der Sitzung. Der Server zaehlt (`since_clear`) und setzt nach `CHANNEL_CLEAR_AFTER`
`needs_clear` in `/health` und schreibt eine Logzeile. **Eine Kanal-Nachricht kann kein `/clear` ausloesen**
(Slash-Befehle werden nur aus Terminal-Eingabe ausgefuehrt; Kanal-Inhalt ist Modell-Kontext). Also: manuell `/clear`
tippen, wenn `needs_clear` true ist. Die `instructions` kommen bei Verbindung; nach `/clear` bleiben sie als
Server-Kontext erhalten (nicht verifiziert, beim ersten Test pruefen) und `CLAUDE.md` wird neu geladen.

## Offene Risiken

- **Warnbildschirm**: nicht automatisierbar, bei jedem Start manuell; kein Headless (`-p` ignoriert das Flag).
- **Permissions**: `permissions.allow` enthaelt nur `mcp__wasteland__reply`. Falls Claude Code doch fragt (z. B. Modus),
  Sitzung nicht unbeaufsichtigt laufen lassen; `--dangerously-skip-permissions` bewusst NICHT verwendet.
- **Latenz**: eine Interaktion pro Anfrage, Sekunden bis zehn Sekunden+; Planer + Erzaehler = 2 Anfragen je Zug.
- **Buendelung**: mehrere Ereignisse waehrend Claude beschaeftigt ist werden zusammen zugestellt; Zuordnung nur ueber `id`.
- **Windows**: `.mcp.json` startet `node ../server.mjs` relativ zum Sitzungsordner; `claude` muss im PATH sein.
- **Nur eine Sitzung / ein Spiel gleichzeitig**; kein Pooling. Port-Konflikt beendet den Server (Log in `claude --debug`).
- Token in `usage` sind Schaetzwerte (Zeichen/4); die Kostenzeilen des Spiels sind fuer diesen Backend bedeutungslos.
- Forschungsvorschau: Flag-Syntax und Protokoll koennen sich aendern.
