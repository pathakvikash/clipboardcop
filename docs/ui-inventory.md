# Web UI inventory

Every feature of the web UI, the endpoint it uses, and where it lives now. Routes are hash routes
(`#overview`, `#clipboard`, `#commands`, `#meetings`, `#summaries`, `#chat`, `#settings`).
`tests/test_ui_wiring.py` statically checks (stdlib only) that every `/api/...` path in `script.js`
exists in `clipboardcop/web/app.py` with the HTTP method used (`api()` calls and raw `fetch()`
calls, which are GETs), that every `app.py` route except `/` is referenced by `script.js`, that the
keys of JSON POST bodies built as object literals match the keys the handler reads, and that every
element id used by `script.js` exists in `index.html`. It does not run the UI or check response shapes.

| Feature | Endpoint | Location |
|---|---|---|
| Daemon status (PID, CPU, memory) | `GET /api/daemon/status` | Overview |
| Start / stop daemon | `POST /api/daemon/start`, `POST /api/daemon/stop` | Overview, Meetings (header icons) |
| Services list | `GET /api/meetings/status` | Overview |
| Statistics | `GET /api/stats` | Overview |
| Quick AI: analyze last 20, today, weekly | `POST /api/summary/analyze`, `GET /api/summary/daily/<d>`, `GET /api/summary/weekly/<d>` | Overview |
| Poll AI sessions | `GET /api/summary/status/<id>` | all AI results, Chat |
| Recent entries (5) | `GET /api/entries?limit=5` | Overview |
| Clipboard list, filter (type, pinned, sort, limit) | `GET /api/entries` | Clipboard |
| Clipboard search | `GET /api/entries/search` | Clipboard |
| View entry (text or image) | `GET /api/entries/<id>`, `GET /api/images/<file>` | Clipboard / Overview, viewer dialog |
| Pin / unpin entry | `POST /api/entries/<id>/pin` | Clipboard / Overview |
| Delete entry | `DELETE /api/entries/<id>` | Clipboard / Overview / viewer dialog |
| Delete all text / images | `DELETE /api/entries/by-type/<type>` | Clipboard, Settings (Database) |
| Delete all entries (double confirm) | `DELETE /api/entries/clear-all` | Clipboard, Settings (Database) |
| Copy entry text (NEW, client only) | none (Clipboard API) | Clipboard, Overview, viewer dialog |
| Explain entry (NEW UI) | `POST /api/summary/explain` + status poll | Clipboard / Overview entry icon, viewer dialog, Summaries "Explain" card |
| Commands list, filter, sort, limit | `GET /api/commands` | Commands |
| Commands search | `GET /api/commands/search` | Commands |
| Capture stats badge | `GET /api/commands/stats` | Commands |
| Pin / delete command | `POST /api/commands/<id>/pin`, `DELETE /api/commands/<id>` | Commands |
| Delete all commands (double confirm) | `DELETE /api/commands/clear-all` | Commands |
| Copy command (NEW, client only) | none | Commands |
| Recording start / stop | `POST /api/meetings/record/start`, `.../record/stop` | Meetings |
| Recording / transcribing status, mic warning | `GET /api/meetings/status`, `GET /api/meetings/mic-test` | Meetings |
| Transcript list | `GET /api/meetings/transcripts` | Meetings |
| View / rename / delete transcript | `GET`, `POST .../rename`, `DELETE` on `/api/meetings/transcripts/<name>` | Meetings |
| Diagnostic bundle (audio + text) | `GET /api/meetings/debug-bundle/<name>`, `.../file/<file>` | Meetings (transcript icon) |
| Whisper engine (none / whisper) | `POST /api/meetings/engine` | Settings (moved from Meetings) |
| Whisper model pick / download / delete | `GET /api/meetings/models`, `POST /api/meetings/model`, `.../models/download`, `.../models/delete` | Settings (moved) |
| Diagnostic mode toggle | `POST /api/meetings/debug` | Settings (moved) |
| Dependency readiness | `GET /api/meetings/status` | Settings (moved) |
| System audio probe, open permission settings | `POST /api/meetings/probe`, `POST /api/meetings/open-permission-settings` | Settings (moved) |
| Daily / weekly / custom analysis | see Overview endpoints | Summaries |
| Summarize a connector context | `GET /api/connectors`, `GET /api/connectors/<id>/items`, `POST /api/summarize` | Summaries |
| Chat with optional connector context | `GET /api/connectors`, `GET /api/connectors/<id>/items`, `POST /api/chat` + status poll | Chat |
| Ollama status pill | `GET /api/ollama/status` | Overview, Summaries, Chat |
| Ollama URL / model | `GET /api/ollama/status`, `POST /api/ollama/config` | Settings |
| Ollama diagnostics (NEW UI) | `GET /api/ollama/debug` | Settings ("Run diagnostics") |
| Database info | `GET /api/db/info` | Settings |
| Theme toggle (light / dark, remembered in localStorage) | none | sidebar footer |

## Behaviour notes

- Old "Dashboard" is "Overview"; "Entries" is "Clipboard"; "AI Summaries" is "Summaries".
- Whisper setup moved from Meetings to Settings; Meetings links to it.
- The old UI mirrored Summaries results onto the dashboard. Overview now has its own quick actions and results; Summaries keeps its own.
- Browser `confirm()` / `prompt()` / modal markup are replaced by `<dialog>` elements; the same confirmations are kept (including the second confirmation for delete-all).
- Every API route in `app.py` except `/` is referenced by `script.js` (checked by the wiring test).
