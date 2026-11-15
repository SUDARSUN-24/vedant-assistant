# VEDANT - project rules for Claude

VEDANT is a personal AI desktop assistant for Windows (JARVIS-style). The user has
limited time: a working, polished, portfolio-ready app beats a large unfinished one.
**Do not add features outside the scope list.**

## Scope (v1)
- Text chat with an AI, push-to-talk voice input, spoken replies.
- Animated circular visualizer reacting to idle / listening / thinking / speaking.
- Long-term memory in SQLite.
- Approved desktop commands (open allowlisted apps only).
- Reminders, notes and simple tasks.
- Out of scope for v1: always-listening wake word, embeddings, paid APIs.

## Working rules
- Python 3.11+, Windows target. Use `pathlib`. README commands are PowerShell, not bash.
- Keep the UI responsive: AI calls, voice capture and TTS run in worker threads and talk
  to the UI through Qt signals. Never block the UI thread.
- The AI must never run arbitrary shell commands. It returns structured JSON for an
  action; the app validates it against the action registry, then runs it. Anything beyond
  opening an allowlisted app needs a confirmation prompt in the UI.
- No paid services. No hardcoded secrets. Keys come from environment / `.env` (gitignored).
- Install only the dependencies a stage needs; state why each is there in README.
- Keep modules small and focused (about 300 lines max).
- Do not ask questions unless truly blocked. Record every choice in README "Decisions"
  with a one-line reason, and mirror it in the Decisions section below.
- Each stage must run and be verified before the next starts. Commit at the end of each
  stage with a clear message. After each stage give a 5-line status with the exact
  command to try it, then continue automatically.

## Layout
The repository root *is* the `vedant/` folder from the spec.

```
main.py        entry point
ui/            main window, visualizer widget, chat view, theme
core/          assistant orchestrator, settings loader, event signals, workers
ai/            base provider, ollama.py, gemini.py, prompts.py
voice/         stt.py, tts.py (degrade gracefully if library or mic is missing)
memory/        db.py (schema + migrations), store.py (CRUD)
actions/       registry.py, apps.py, productivity.py
config/        settings.json, apps.json
tests/         pytest
```

## Commands
```powershell
.\.venv\Scripts\Activate.ps1
python main.py          # run the app
python -m pytest        # run tests
python main.py --selftest   # headless check of every subsystem
.\build.ps1             # build dist\Vedant.exe
```

## Stage plan
| Stage | Goal | Status |
|-------|------|--------|
| 1 - Foundation (v0.1) | venv, structure, styled window, visualizer, text chat, echo provider | done |
| 2 - Intelligence | Ollama + Gemini providers behind one interface, history, errors in chat | done |
| 3 - Voice | push-to-talk STT, spoken replies, visualizer tied to voice, graceful fallback | done |
| 4 - Memory | SQLite + migrations, remember/recall/remind/note/task commands, reminder timer | done |
| 5 - Desktop + release | action registry, allowlisted apps, confirmation dialog, test suite, PyInstaller | done |

All five stages are complete (v1.0). Not yet verified on the build machine, because Ollama was
not installed and no `GEMINI_API_KEY` was set: a live reply from a real provider, and
recognition of a real human voice through the microphone. Everything around them was verified
(stub-server round trips, mic capture, the recognizer on synthesized speech).

Stretch goals, only if the user asks: wake word, embeddings, edge-tts.

## Decisions
Given by the user (not up for debate):
- PySide6 UI: near-black background, cyan accent, circular visualizer in the center, name "VEDANT".
- Personality: calm, concise, JARVIS-like. User name is a config value, empty by default.
- Pluggable AI provider interface. Default: Ollama at localhost. Second: Gemini free tier via `GEMINI_API_KEY`.
- Voice in: push-to-talk, SpeechRecognition + free Google recognizer, behind an interface.
- Voice out: pyttsx3 (offline SAPI5). edge-tts optional. Wake word is a stretch goal, not v1.
- Memory: SQLite tables `memories`, `reminders`, `notes`, `tasks`; keyword retrieval first.
- Desktop: `config/apps.json` allowlist; AI emits JSON actions validated by a registry.

Made during the build (mirrored in README "Decisions"):
- Repo root is the `vedant/` folder from the spec, so `python main.py` runs from the root.
- No image assets: icon and visualizer are drawn with QPainter.
- All background work goes through `core/workers.py` (`run_async`), which delivers results on the UI thread.
- `.env` is read by a small loader in `core/settings.py`, not python-dotenv.
- Missing settings file is recreated from defaults; an invalid one falls back with a chat notice.
- Transcript is one rich-text log (`ui/chat_view.py`), not bubbles.
- Providers use REST via `urllib` (`ai/http.py`); no `requests`, no vendor SDKs.
- Defaults: Ollama `llama3.2`; Gemini `gemini-3.5-flash-lite` (2.x models are shut down/deprecated as of Nov 2026 - check Google's model docs before changing).
- No streaming. Provider `health()` runs once at startup in a worker.
- History (`core/conversation.py`) is whole turns only; failed calls are not recorded.
- Provider tests use a local stub HTTP server, so they need neither Ollama nor a key.
- Push-to-talk = TALK button or F2 (window-focused only); records raw frames while held (`voice/stt.py`).
- pyttsx3 lives on one dedicated thread with a manually pumped loop (`voice/tts.py`). Do not call
  pyttsx3 from any other thread. After `stop()`, SAPI emits a stray end-of-stream event ~0.4 s later;
  the idle pump and post-stop drain exist to swallow it - keep them.
- `core/voice_io.py` is the only bridge between voice backends and Qt signals.
- Talking/typing interrupts speech. All replies are spoken when VOICE is on. No edge-tts.
- DB is `data/vedant.db` (gitignored). Schema version = `PRAGMA user_version`; `memory/db.py`
  MIGRATIONS is append-only - never edit a shipped migration. DB failure -> in-memory fallback.
- The store is used from the UI thread only (queries are tiny). Do not touch it from workers.
- Built-in commands are regex-matched in `core/commands.py` before the AI is asked, and run
  through the same `ActionRegistry` the AI uses.
- Time phrases: `core/timeparse.py` (no dateparser). Unknown phrase -> hint, never a guess.
- AI context gets keyword-matched memories, then newest as filler (`Store.relevant_memories`).
- Extra commands beyond the spec's six: list reminders, list notes, complete task N. No more.
- Reminders: 5 s QTimer poll, deferred while busy/listening; tray balloon + taskbar flash.
- AI actions: bare JSON `{"action","args"}` found by `ai/parsing.py` (tolerates fences/prose),
  validated by `actions/registry.py`. Text the model writes around an action is discarded;
  the handler's result is what the user hears.
- Confirmation: `ActionSpec.confirm` defaults to True. Only `open_app` sets it False. User-typed
  or spoken commands skip the dialog; AI-requested ones never do. Pending confirmation = busy.
- `open_app` takes a name only; `actions/apps.py` starts the allowlisted exe with no shell.
  "open X" is a local command only when X is allowlisted.
- `python main.py --selftest` (core/selftest.py) checks every subsystem headlessly; it is how a
  packaged build is verified. `build.ps1` builds `dist\Vedant.exe` (onefile, windowed) and needs
  `--collect-data speech_recognition` + pyttsx3 driver hidden imports.
- When frozen, `app_root()` is the exe's folder: config/, data/ and .env live beside Vedant.exe.
