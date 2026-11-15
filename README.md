# VEDANT

A personal AI desktop assistant for Windows with a JARVIS-style look: a dark, minimal
window, a circular animated visualizer, text and voice chat, long-term memory, reminders,
notes, tasks, and a strict allowlist for opening desktop apps.

> Status: **Stage 4 of 5 - Memory**. See [Roadmap](#roadmap).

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
| `voice.speak_replies` | `true` | Speak replies aloud at startup. The **VOICE ON/OFF** button toggles it while running. |
| `voice.rate` | `185` | Speaking speed in words per minute. |
| `voice.voice_name` | `""` | Part of an installed Windows voice name, e.g. `"David"` or `"Zira"`. Empty uses the system default. |
| `voice.language` | `en-US` | Language you speak, as a BCP-47 code (`en-GB`, `en-IN`, `hi-IN`, ...). |
| `voice.max_listen_seconds` | `30` | Longest single recording. |
| `memory.max_injected` | `5` | How many saved memories are given to the AI with each message. `0` turns this off. |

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

## Commands

Type these or say them. They run instantly on your PC and work even with no AI provider.
Anything else is treated as conversation and sent to the AI. A leading "Vedant," or
"please" is ignored, and so are capitals and a final full stop.

| Say or type | What happens |
|-------------|--------------|
| `remember that my sister Asha lives in Pune` | Saves a long-term memory. |
| `what do you remember about my sister` | Lists memories matching those keywords. |
| `what do you remember` | Lists the latest memories. |
| `remind me to call Asha at 5pm` | Sets a reminder. Also: `in 10 minutes`, `in an hour`, `at 17:30`, `at noon`, `tomorrow at 9am`, `tonight at 8`, or `remind me in 20 minutes to check the oven`. |
| `list reminders` | Shows pending reminders. |
| `note the demo is on Friday` | Saves a note. Also `take a note: ...`. |
| `list notes` | Shows the latest notes. |
| `add task renew passport` | Adds a task and tells you its number. |
| `list tasks` | Shows open tasks with their numbers. |
| `complete task 2` | Marks a task as done. Also `mark task 2 as done`. |

**Memory and the AI.** Each message you send to the AI carries the saved memories that share
keywords with it (topped up with your most recent ones), so "which editor do I like?" works
after "remember that my favourite editor is Neovim".

**Reminders.** A timer checks every 5 seconds. When a reminder is due, VEDANT shows a
Windows notification from its tray icon, flashes the taskbar, writes it in the chat and says
it aloud. Reminders that came due while the app was closed fire the next time it starts,
marked as missed. VEDANT must be running for a reminder to fire on time.

**Where it lives.** Everything is in one SQLite file, `data/vedant.db`, created on first run.
Back it up by copying the file; delete it to start fresh.

## Voice

- **Talk:** hold the **TALK** button, or hold **F2**, speak, then release. The recording is
  transcribed and sent like a typed message. Pressing talk while VEDANT is speaking cuts it off.
- **Listen:** replies are spoken with a Windows voice. Click **VOICE ON** to mute or unmute.
- The visualizer shows what is happening: standby, listening (bars follow your voice),
  thinking, speaking.

Speech-to-text uses the free Google recognizer bundled with SpeechRecognition, so talking
needs an internet connection. Speaking (pyttsx3) works offline.

If the microphone or the speech engine is missing, VEDANT says why in the chat, disables
that button, and keeps working as a text chat.

### Voice troubleshooting

| What you see | Cause and fix |
|--------------|---------------|
| `Voice input is off: no microphone was found` | No recording device. Plug one in, then check **Settings > System > Sound > Input**. Restart VEDANT. |
| `The microphone could not be opened` | Windows is blocking it. **Settings > Privacy & security > Microphone**: turn on "Let desktop apps access your microphone". Close other apps holding the mic exclusively. |
| `Voice input is off: the PyAudio package is not installed` | `python -m pip install PyAudio`. If pip tries to compile it and fails, upgrade pip first (`python -m pip install --upgrade pip`) so it picks the prebuilt wheel. |
| `I did not catch that` | The recording was silent or unclear. Check the input level in Sound settings, hold the button for the whole sentence, and start speaking a moment after pressing. |
| `That was too short` | The button was tapped, not held. |
| `The speech service could not be reached` | No internet, or Google's free endpoint is refusing requests. Typing still works. |
| Wrong words for your accent or language | Set `voice.language` in `config/settings.json`. |
| `Spoken replies are off: ...` | pyttsx3 could not start SAPI5. Check that a voice exists in **Settings > Time & language > Speech**, then `python -m pip install --force-reinstall pyttsx3 pywin32 comtypes`. |
| No sound, but no error | Check the Windows volume mixer and output device, and that the header button says **VOICE ON**. |
| F2 does nothing | The VEDANT window must be focused. Push-to-talk is not a global hotkey. |

## Tests

```powershell
python -m pytest
```

## Dependencies

| Package | Why it is here |
|---------|----------------|
| PySide6 | The UI: window, widgets, custom painting for the visualizer, threads and signals. |
| pytest | Runs the test suite. Not needed to run the app. |
| SpeechRecognition | Speech-to-text client; its built-in Google recognizer is free and needs no key. |
| PyAudio | Microphone capture. SpeechRecognition's `Microphone` class requires it. |
| pyttsx3 | Offline text-to-speech through Windows SAPI5 (pulls in `pywin32` and `comtypes`). |

## Roadmap

| Stage | Goal | Status |
|-------|------|--------|
| 1 - Foundation (v0.1) | Styled window, animated visualizer, text chat, echo provider | done |
| 2 - Intelligence | Ollama + Gemini providers, conversation history | done |
| 3 - Voice | Push-to-talk input, spoken replies | done |
| 4 - Memory | SQLite memory, reminders, notes, tasks | done |
| 5 - Desktop + release | Allowlisted app launching, tests, `Vedant.exe` | next |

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
| Push-to-talk is the TALK button or the F2 key | F2 is free in a text field (Space and letters are not), and a hold key suits push-to-talk. |
| Push-to-talk records raw microphone frames while held, instead of SpeechRecognition's `listen()` | `listen()` decides by silence when you are done; push-to-talk should end exactly when you release. |
| F2 only works while the window is focused, and recording stops if the window loses focus | No global keyboard hook, and the mic is never left open in the background. |
| pyttsx3 runs on its own long-lived thread with a manually pumped event loop | SAPI5 must stay on one thread, and pumping it ourselves lets speech be interrupted instantly. |
| Talking or typing while VEDANT speaks cuts the speech off | Feels natural, and avoids replies piling up. |
| All replies are spoken when voice is on, including replies to typed messages | One simple rule; the VOICE toggle is one click away. |
| Symbols such as `*`, `#` and backticks are stripped before speaking | Models sometimes emit markdown, which sounds terrible read aloud. |
| edge-tts was not added | It is optional in the spec, needs internet, and pyttsx3 already covers spoken replies offline. |
| The database is `data/vedant.db` next to the app, and is gitignored | Easy to find, back up and delete; personal data never lands in the repo. |
| Schema version is kept in SQLite's `PRAGMA user_version`; migrations are an append-only list | No migration framework needed, and upgrades are one transaction each. |
| If the database cannot be opened, VEDANT runs on an in-memory one and says so | Chat should still work when the disk or file is the problem. |
| The built-in commands are matched by pattern, locally, before the AI is involved | They are instant, work offline and with any provider, and never depend on a model following instructions. |
| Commands and AI-requested actions share one action registry | One validation path and one set of handlers to test. |
| Time phrases are parsed by a small built-in parser, not `dateparser` | Covers the common reminder phrases without a heavy dependency; unknown phrases get a hint instead of a guess. |
| "at 5" with no am/pm means the next time the clock shows 5 | Said at 2 pm it means 5 pm, which is what people intend. |
| Keyword search ignores common words and a plural "s" | "what do you remember about my dogs" should find "my dog is called Rex". |
| The AI receives keyword matches first, then the newest memories as filler | Questions with no useful keywords ("who am I?") still get context. |
| Saving the same memory twice keeps one copy | Repeating yourself should not clutter recall. |
| `list reminders`, `list notes` and `complete task N` were added beside the six required commands | Stored items are not useful if you cannot see them or tick them off. Nothing else was added. |
| Tasks are referred to by their permanent number | "complete task 2" stays unambiguous as the list changes. |
| Reminders are polled every 5 seconds and held back while you are talking or VEDANT is thinking | Simple and accurate enough, and a reminder never talks over you. |
| Reminder notifications use a tray icon balloon plus a taskbar flash | Built into Qt, so no notification library is needed. |
| Command replies are added to the conversation history | The AI can refer to what you just saved ("what did I just add?"). |
