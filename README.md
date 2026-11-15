# VEDANT

A personal AI desktop assistant for Windows with a JARVIS-style look and feel.

- **Chat by text or voice.** Type, or hold a key and talk. Replies are spoken back.
- **A living visualizer.** A circular, animated core that shows standby, listening, thinking and speaking.
- **Long-term memory.** Tell it things once; they are stored in SQLite and offered to the AI when relevant.
- **Reminders, notes and tasks.** Plain commands, saved locally, with desktop notifications.
- **Safe desktop control.** It can open apps, but only the ones on your allowlist. The AI never runs shell commands.
- **Free to run.** Local models through Ollama, or Google Gemini's free tier. No paid APIs.

Version 1.0. Python 3.11+, PySide6, Windows 10/11.

## Setup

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

Then pick an AI provider (below). Without one, the built-in commands, memory, reminders,
voice and app launching still work; only free-form conversation needs a provider.

### AI providers

Both are free. The active one is shown in the chip at the top right of the window.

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

`.env` is gitignored. Keys are only ever read from the environment, never from code or settings.

**Echo (no AI)**: set `"provider": "echo"` to run with a stub that repeats what you say.

Provider problems (server not running, missing model, missing key, rate limit) appear in
the chat as a notice or error. They never crash the app.

## Using VEDANT

### Conversation

Type in the box and press Enter, or hold **F2** (or the **TALK** button), speak, and release.
Anything that is not one of the commands below goes to the AI, together with the recent
conversation and your relevant memories.

### Commands

Type these or say them. They run instantly on your PC and need no AI provider. A leading
"Vedant," or "please" is ignored, and so are capitals and a final full stop.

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
| `open notepad` | Opens an app from the allowlist. Also `launch calculator`, `start paint`. |

**Memory and the AI.** Each message you send to the AI carries the saved memories that share
keywords with it (topped up with your most recent ones), so "which editor do I like?" works
after "remember that my favourite editor is Neovim".

**Reminders.** A timer checks every 5 seconds. When a reminder is due, VEDANT shows a
Windows notification from its tray icon, flashes the taskbar, writes it in the chat and says
it aloud. Reminders that came due while the app was closed fire the next time it starts,
marked as missed. VEDANT must be running for a reminder to fire on time.

**Where it lives.** Everything is in one SQLite file, `data/vedant.db`, created on first run.
Back it up by copying the file; delete it to start fresh.

### Voice

- **Talk:** hold the **TALK** button, or hold **F2**, speak, then release. The recording is
  transcribed and handled like a typed message. Pressing talk while VEDANT is speaking cuts it off.
- **Listen:** replies are spoken with a Windows voice. Click **VOICE ON** to mute or unmute.
- The visualizer shows what is happening: standby, listening (the bars follow your voice),
  thinking, speaking.

Speech-to-text uses the free Google recognizer bundled with SpeechRecognition, so talking
needs an internet connection. Speaking (pyttsx3) works offline.

If the microphone or the speech engine is missing, VEDANT says why in the chat, disables
that button, and keeps working as a text chat.

### Opening apps

`config/apps.json` is the allowlist. It maps the name you say to the program that starts:

```json
{
  "notepad": "notepad.exe",
  "calculator": "calc.exe",
  "explorer": "explorer.exe",
  "paint": "mspaint.exe",
  "chrome": "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
}
```

Add a line to allow another app, then restart VEDANT. Use a full path (with doubled
backslashes) for programs that are not on your `PATH`; `%LOCALAPPDATA%`-style variables are
expanded. An entry is a program only: it cannot carry arguments.

### What the AI is allowed to do

The AI cannot touch your PC directly. When it wants something done it must reply with a
small JSON request, for example `{"action": "add_task", "args": {"title": "book flights"}}`.
VEDANT then:

1. checks the action name against its **action registry** (unknown names are refused),
2. checks every argument (unexpected, missing, wrong-type or oversized arguments are refused),
3. for anything other than opening an allowlisted app, shows a **confirmation dialog** and
   does nothing unless you click **Allow**,
4. runs the registered handler and tells you the real outcome.

The registry holds exactly these actions: `open_app`, `remember`, `recall`, `add_reminder`,
`list_reminders`, `add_note`, `list_notes`, `add_task`, `list_tasks`, `complete_task`.
There is no action that runs a command, opens a file or URL, or deletes anything. `open_app`
takes a *name*, which must be a key in `config/apps.json`; the program is started directly,
with no shell.

Commands you type or say yourself run without the dialog, because you asked for them.

## Configuration

`config/settings.json` (restart VEDANT after editing):

| Key | Default | Meaning |
|-----|---------|---------|
| `user_name` | `""` | What VEDANT calls you. Empty means no name is used. |
| `provider` | `"ollama"` | AI backend: `ollama`, `gemini` or `echo`. |
| `ollama.host` | `http://localhost:11434` | Where the Ollama server listens. |
| `ollama.model` | `llama3.2` | Any model you have pulled with `ollama pull`. |
| `gemini.model` | `gemini-3.5-flash-lite` | Any Gemini model your free-tier key can use. |
| `history_turns` | `12` | How many past exchanges are sent to the model each turn. |
| `request_timeout_seconds` | `120` | How long to wait for the AI before giving up. |
| `voice.speak_replies` | `true` | Speak replies aloud at startup. The **VOICE ON/OFF** button toggles it while running. |
| `voice.rate` | `185` | Speaking speed in words per minute. |
| `voice.voice_name` | `""` | Part of an installed Windows voice name, e.g. `"David"` or `"Zira"`. Empty uses the system default. |
| `voice.language` | `en-US` | The language you speak, as a BCP-47 code (`en-GB`, `en-IN`, `hi-IN`, ...). |
| `voice.max_listen_seconds` | `30` | Longest single recording. |
| `memory.max_injected` | `5` | How many saved memories are given to the AI with each message. `0` turns this off. |

Other files: `config/apps.json` (app allowlist), `.env` (API key), `data/vedant.db` (your data).
A missing `settings.json` or `apps.json` is recreated with defaults.

## Troubleshooting

Run the built-in check first. It tests settings, the database, the speech engine, the
microphone and the AI provider without opening the window:

```powershell
python main.py --selftest
```

| What you see | Cause and fix |
|--------------|---------------|
| `Cannot reach Ollama at http://localhost:11434` | Ollama is not installed or not running. Install it, or run `ollama serve`. |
| `Ollama does not have the model "llama3.2"` | Run `ollama pull llama3.2`, or set `ollama.model` to one you have (`ollama list`). |
| `GEMINI_API_KEY is not set` | Create `.env` from `.env.example` and add your key, then restart. |
| `Gemini error (HTTP 429)` | Free-tier rate limit. Wait a minute. |
| `Gemini error (HTTP 404)` | The model name is wrong or retired. Set `gemini.model` to a current one. |
| The AI answers with odd JSON, or ignores "open ..." requests | Small local models do not always follow the action format. Use the direct commands above, or a larger model. |
| `Voice input is off: no microphone was found` | No recording device. Plug one in, check **Settings > System > Sound > Input**, restart VEDANT. |
| `The microphone could not be opened` | Windows is blocking it. **Settings > Privacy & security > Microphone**: turn on "Let desktop apps access your microphone". |
| `Voice input is off: the PyAudio package is not installed` | `python -m pip install PyAudio`. If pip tries to compile it, upgrade pip first so it picks the prebuilt wheel. |
| `I did not catch that` | The recording was silent or unclear. Check the input level, hold the key for the whole sentence, and start speaking a moment after pressing. |
| `That was too short` | The key was tapped, not held. |
| `The speech service could not be reached` | No internet, or Google's free endpoint is refusing requests. Typing still works. |
| Wrong words for your accent or language | Set `voice.language`. |
| `Spoken replies are off: ...` | pyttsx3 could not start SAPI5. Check a voice exists in **Settings > Time & language > Speech**, then `python -m pip install --force-reinstall pyttsx3 pywin32 comtypes`. |
| No sound, but no error | Check the Windows volume mixer and that the header button says **VOICE ON**. |
| F2 does nothing | The VEDANT window must be focused. Push-to-talk is not a global hotkey. |
| `"x" is not on my list of approved apps` | Add it to `config/apps.json` and restart. |
| `I could not find "x.exe" on this PC` | Use the program's full path in `config/apps.json`. |
| `config/settings.json is invalid` | The file is not valid JSON. Fix it, or delete it to get the defaults back. |

## Tests

```powershell
python -m pytest
```

158 tests cover the memory store and migrations, the action registry and app allowlist,
provider request/response parsing (against a local stub HTTP server), AI reply parsing,
commands and time phrases, settings, and the assistant's confirmation gate. They need no
microphone, speakers, Ollama or API key.

## Building Vedant.exe

```powershell
.\build.ps1
.\dist\Vedant.exe --selftest ; Get-Content .\dist\selftest.txt
.\dist\Vedant.exe
```

`build.ps1` installs PyInstaller and produces a single-file, windowed `dist\Vedant.exe`
(about 80 MB). The exe keeps `config\`, `data\` and an optional `.env` in its own folder and
creates the first two on first run, so you can move `Vedant.exe` anywhere writable.
The build was verified on Windows 11 with Python 3.12 and PyInstaller 6: the packaged
self-test passes and the window opens.

## Project layout

```
main.py        entry point (also --selftest)
ui/            main_window, visualizer, chat_view, theme
core/          assistant (orchestrator), settings, signals, workers, voice_io,
               conversation, commands, timeparse, selftest
ai/            base (provider interface), ollama, gemini, echo, factory, http, prompts, parsing
voice/         stt (push-to-talk speech input), tts (spoken replies)
memory/        db (schema + migrations), store (CRUD)
actions/       registry, apps (allowlist launcher), productivity (memory/reminders/notes/tasks)
config/        settings.json, apps.json
tests/         pytest suite
```

Blocking work (AI calls, microphone capture, transcription) runs on the Qt thread pool, and
text-to-speech on its own thread. Results reach the UI only through Qt signals, so the
window never freezes.

## Dependencies

| Package | Why it is here |
|---------|----------------|
| PySide6 | The UI: window, widgets, custom painting for the visualizer, threads and signals. |
| SpeechRecognition | Speech-to-text client; its built-in Google recognizer is free and needs no key. |
| PyAudio | Microphone capture. SpeechRecognition's `Microphone` class requires it. |
| pyttsx3 | Offline text-to-speech through Windows SAPI5 (pulls in `pywin32` and `comtypes`). |
| pytest | Runs the test suite. Not needed to run the app. |
| pyinstaller | Builds `Vedant.exe`. Installed by `build.ps1`; not needed to run the app. |

The AI providers, the `.env` reader, the time parser and SQLite use only the standard library.

## Known limitations

- **Talking needs internet.** The free Google recognizer is an unofficial, rate-limited
  endpoint with no service guarantee. The speech input sits behind an interface
  (`voice/stt.py`) so an offline engine can replace it.
- **Push-to-talk only works while the window is focused.** There is no global hotkey and no
  always-listening wake word (a stretch goal, deliberately not in v1).
- **Reminders fire only while VEDANT is running.** Missed ones fire at the next start.
- **Reminder times are simple.** Clock times, "in N minutes/hours/days", today, tonight and
  tomorrow are understood. Weekdays ("on Friday") and dates are not; you get a hint instead.
- **Memory search is keyword matching.** "my car" will not find "my vehicle". Embeddings are
  not implemented.
- **No commands to edit or delete** memories, notes, reminders or tasks (other than
  completing a task). Use any SQLite browser on `data/vedant.db`, or delete the file.
- **Commands are English patterns.** Speech in other languages is transcribed (set
  `voice.language`) and sent to the AI, but the built-in commands are recognised in English only.
- **AI-requested actions depend on the model.** Small models sometimes describe an action
  instead of emitting the JSON, or wrap it oddly. The direct commands always work. The model
  is not told the outcome of an action it requested.
- **Replies are not streamed**, so a slow local model shows "THINKING" until the whole answer is ready.
- **The .exe is unsigned and single-file.** Windows SmartScreen may warn on first run, and it
  takes a couple of seconds to start because it unpacks itself each time.
- **Python 3.13+:** SpeechRecognition relies on modules removed from the standard library in
  3.13. Recent releases install replacements automatically; if voice input fails to import,
  use Python 3.11 or 3.12.
- **Windows only.** SAPI5 speech, the dark title bar and the default app allowlist are
  Windows-specific.

## Decisions

Fixed by the brief: PySide6 with a near-black/cyan look and a central circular visualizer; a
calm JARVIS-like personality with a configurable (default empty) user name; a pluggable AI
provider interface with Ollama as default and Gemini's free tier second; push-to-talk with
SpeechRecognition's Google recognizer behind an interface; pyttsx3 for speech; no wake word
in v1; SQLite tables `memories`, `reminders`, `notes`, `tasks` with keyword retrieval; an
app allowlist in `config/apps.json`, AI actions as validated JSON, and confirmation for
anything beyond opening an allowlisted app.

Choices made during the build, each with its reason:

| Decision | Reason |
|----------|--------|
| The repo root is the `vedant/` folder from the spec | `python main.py` runs straight from the folder you cloned. |
| No image assets; the icon and visualizer are drawn with QPainter | Nothing to ship or lose, and it scales to any DPI. |
| Background work goes through one small `Task` helper on `QThreadPool` | One audited place where results cross back to the UI thread via a queued signal. |
| `.env` is read by a 15-line loader instead of `python-dotenv` | One less dependency for a `KEY=VALUE` file. |
| A missing `settings.json` or `apps.json` is recreated from built-in defaults; an invalid one falls back with a notice in the chat | The app should always start. An invalid allowlist allows nothing rather than guessing. |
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
| An AI action is a bare JSON object `{"action": ..., "args": {...}}`; the parser also accepts it inside a code fence or surrounded by prose | Small models rarely produce perfectly bare JSON. Finding it is safe because the registry still validates it. |
| Whatever the model writes around an action is discarded; VEDANT reports the handler's own result | The model cannot claim something happened that did not. |
| `open_app` takes only an app name; programs are started with an argument list and no shell | The AI can never supply a path, arguments or a command line. |
| "open X" is handled locally only when X is on the allowlist; otherwise the sentence goes to the AI | "open notepad" works with no AI at all, while "open the pod bay doors" is still conversation. |
| Commands you type or say run without a confirmation dialog; only AI-requested actions are gated | You already asked for it explicitly. The dialog exists to check the AI, not you. |
| While a confirmation is pending, all other input is blocked, and Cancel is the default button | Nothing can slip past an unanswered prompt, and a stray Enter does not approve it. |
| The app allowlist is read once at startup | Simple and predictable; edit the file and restart. |
| A `--selftest` flag was added | The windowed `.exe` has no console, so this is the only way to check that speech, the database and the bundled encoder work in a packaged build. |
| The `.exe` is a single file that keeps `config\` and `data\` beside itself | One file to copy; your settings and data stay visible and portable. |
| PyInstaller is given `--collect-data speech_recognition` and the pyttsx3 driver as hidden imports | Voice needs the bundled FLAC encoder and a driver that pyttsx3 loads by name; without these the exe runs but voice fails. |
