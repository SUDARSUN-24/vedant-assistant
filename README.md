# VEDANT

A personal AI desktop assistant for Windows with a JARVIS-style look: a dark, minimal
window, a circular animated visualizer, text and voice chat, long-term memory, reminders,
notes, tasks, and a strict allowlist for opening desktop apps.

> Status: **Stage 1 of 5 - Foundation (v0.1)**. See [Roadmap](#roadmap).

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
| `provider` | `"echo"` | AI backend. Stage 1 ships only the `echo` stub. |

Secrets never go in the repo. Copy `.env.example` to `.env` (gitignored) for API keys.

## Dependencies

| Package | Why it is here |
|---------|----------------|
| PySide6 | The UI: window, widgets, custom painting for the visualizer, threads and signals. |

## Roadmap

| Stage | Goal | Status |
|-------|------|--------|
| 1 - Foundation (v0.1) | Styled window, animated visualizer, text chat, echo provider | done |
| 2 - Intelligence | Ollama + Gemini providers, conversation history | next |
| 3 - Voice | Push-to-talk input, spoken replies | pending |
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
