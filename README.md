# VEDANT

A personal AI desktop assistant for Windows with a JARVIS-style look: a dark, minimal
window, a circular animated visualizer, text and voice chat, long-term memory, reminders,
notes, tasks, and a strict allowlist for opening desktop apps.

> Status: **Stage 2 of 5 - Intelligence**. See [Roadmap](#roadmap).

## Setup

Requires Windows and Python 3.11 or newer.

```powershell
cd Vedant_Sun
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python main.py
```

If PowerShell refuses to run `Activate.ps1`, run this once and try again:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

## Configuration

`config/settings.json`:

| Key | Default | Meaning |
|-----|---------|---------|
| `user_name` | `""` | What VEDANT calls you. Empty means no name is used. |
| `provider` | `"ollama"` | AI backend: `ollama`, `gemini`, or `echo` (offline stub that repeats you). |
| `ollama.host` | `http://localhost:11434` | Where the Ollama server listens. |
| `ollama.model` | `llama3.2` | Any model you have pulled with `ollama pull`. |
| `gemini.model` | `gemini-3.5-flash-lite` | Any Gemini model your free-tier key can use. |
| `history_turns` | `12` | How many past exchanges are sent to the model each turn. |
| `request_timeout_seconds` | `120` | How long to wait for the AI before giving up. |

Restart VEDANT after editing the file. Secrets never go in the repo.

### AI providers

Both are free. The active one is shown in the top-right chip.

**Ollama (default, runs locally, works offline)**

```powershell
winget install Ollama.Ollama
ollama pull llama3.2
```

Ollama starts on its own after install. If VEDANT says it cannot reach it, run `ollama serve`.

**Google Gemini (free tier, needs internet)**

1. Create a free key at <https://aistudio.google.com/apikey>.
2. Copy `.env.example` to `.env` and paste the key after `GEMINI_API_KEY=`.
3. Set `"provider": "gemini"` in `config/settings.json`.

```powershell
Copy-Item .env.example .env
notepad .env
```

Provider problems (server not running, missing model, missing key, rate limit) are shown
in the chat as a notice or error. They never crash the app.

## Tests

```powershell
python -m pytest
```

## Dependencies

| Package | Why it is here |
|---------|----------------|
| PySide6 | The UI: window, widgets, custom painting for the visualizer, threads and signals. |
| pytest | Runs the test suite. Not needed to run the app. |

## Roadmap

| Stage | Goal | Status |
|-------|------|--------|
| 1 - Foundation (v0.1) | Styled window, animated visualizer, text chat, echo provider | done |
| 2 - Intelligence | Ollama + Gemini providers, conversation history | done |
| 3 - Voice | Push-to-talk input, spoken replies | next |
| 4 - Memory | SQLite memory, reminders, notes, tasks | pending |
| 5 - Desktop + release | Allowlisted app launching, tests, `Vedant.exe` | pending |

## Decisions

Choices made during the build, each with its reason.

| Decision | Reason |
|----------|--------|
| The repo root is the `vedant/` folder from the spec | `python main.py` runs straight from the folder you cloned. |
| No image assets; the icon and visualizer are drawn with QPainter | Nothing to ship or lose, and it scales to any DPI. |
| Background work goes through one small `Task` helper on `QThreadPool` | One audited place where results cross back to the UI thread via a queued signal. |
| `.env` is read by a 15-line loader instead of `python-dotenv` | One less dependency for a `KEY=VALUE` file. |
| A missing `config/settings.json` is recreated from built-in defaults; an invalid one falls back to defaults with a notice in the chat | The app should always start. |
| Transcript is a single rich-text log rather than chat bubbles | Reads cleanly, text stays selectable, and it suits the console look. |
| Providers call Ollama and Gemini over REST with `urllib`, not `requests` or vendor SDKs | Zero extra dependencies, and a smaller, more reliable `.exe`. |
| Default Ollama model is `llama3.2` | Small (about 2 GB), fast on a laptop CPU, good enough for short spoken answers. |
| Default Gemini model is `gemini-3.5-flash-lite` | Listed as stable and recommended for new projects in Google's model docs (checked November 2026). Older 2.x models are shut down or deprecated. |
| Replies are not streamed | Replies are short and spoken as a whole; streaming would add complexity for little gain. |
| The provider is health-checked once at startup, in a worker thread | You learn that Ollama is down or the key is missing before you type anything. |
| History is kept as whole user/assistant turns and trimmed by turn | The message list always starts with a user message, which Gemini requires. |
| A failed AI call is not added to history | Retrying does not send the model a dangling question. |
| Provider tests run real HTTP against a local stub server | Exercises the actual request and error paths without needing Ollama or a key. |
