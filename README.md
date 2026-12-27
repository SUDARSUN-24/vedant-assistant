# Vedant

[![Tests](https://github.com/SUDARSUN-24/vedant-assistant/actions/workflows/tests.yml/badge.svg)](https://github.com/SUDARSUN-24/vedant-assistant/actions/workflows/tests.yml)

A voice assistant for your Windows laptop. Say **"Hey Vedant"** and talk normally, slang included.
It opens browsers, apps and games, answers with live web info, sees your screen and uses the
mouse and keyboard, finds and cleans up files, sets reminders, and controls sleep, volume and
brightness.

Free to run: wake word and speech recognition run **on your laptop**. Gemini's free tier does
the thinking, the web search and the screen reading.

| | |
| --- | --- |
| **What it is** | A voice assistant for Windows that I can also control from my phone |
| **Live demo** | None: it runs on your own Windows laptop. Case study: https://sudasun.vercel.app/work/vedant |
| **Stack** | Python 3.12, faster-whisper (speech and wake word, on the laptop), Silero VAD, Gemini API free tier, edge-tts, Playwright, Tkinter HUD, Tailscale for the phone link |
| **Run it** | Windows only. Run `setup.ps1`, then double-click `Start-Vedant.bat`. See [Start](#start) |
| **Tests** | `.\.venv\Scripts\python -m pytest` (185 tests). They use fakes for the microphone, AI providers and Tailscale, and run on GitHub Actions (windows-latest) for every push |
| **What I built** | I built all of it myself: the listening and wake word, the Gemini tools, the browser and desktop agents, the phone page and the tests |

![Vedant on a phone: a chat with the laptop, a yes/no card before it sends a LINE message, and a remote screen view of the laptop](docs/screenshots/vedant.webp)

## Start

1. `powershell -ExecutionPolicy Bypass -File .\setup.ps1`. This installs everything, asks for
   your free Gemini key from https://aistudio.google.com/apikey, and runs a self-check.
2. Double-click **Start-Vedant.bat**. A tiny, translucent **Dynamic Island pill** appears at the
   top-center of your screen (plus a tray icon)—it never steals focus from what you're working on,
   expands cleanly when you talk or click it, and auto-collapses back into the pill afterwards.
   Right-click the pill to enable **Quiet mode** (zero pop-ups on replies) or snap it to
   top-center / bottom-right / top-right.
3. Say **"Hey Vedant"**, wait for the beep, then speak. Or press **Ctrl+Alt+J**, or type in the HUD.

**Ctrl+Alt+X** (or saying "Hey Vedant" while it talks) stops it talking. Right-click the HUD or
the tray icon to mute the mic or quit. Drag the HUD anywhere and it remembers where you put it.

## Waking it up

Say **"Hey Vedant"** (or just "Vedant") and wait for the beep, or say it all in one breath:
"Hey Vedant, open Spotify". There's no ready-made wake word model for the name Vedant, so a
small Whisper model (`base.en`) listens for it, and only while someone is talking, so a quiet
room costs nothing. It knows the ways Whisper misspells the name ("Vedank", "Haverdant",
"Haver Daunt"...). Tested with 8 synthetic voices (US, UK, Indian and Thai English): it heard
the name 28 times out of 28, and 64 everyday sentences and 20 noise clips never woke it. Each
check takes about half a second.

## Things to try

| Say | What happens |
|---|---|
| "open chrome and search for cheap flights to Tokyo" | Opens Chrome with the search |
| "play some lofi on youtube" | Opens YouTube, looks at the screen, clicks a video |
| "who won the match last night?" / "bitcoin price?" | Live answer from a web search |
| "what's this error?" / "summarise this page" | Reads your screen |
| "which of these laptops is the better deal?" | Looks at the page and picks one |
| "tell me when my download finishes" | Watches the screen in the background and speaks up |
| "open valorant" / "launch godot" / "open vs code" | Finds the app or game (Start menu, Steam, Epic, Desktop) |
| "close spotify" | Closes it (apps still ask to save your work) |
| "delete the old installers in my downloads" | Lists them, asks you, then sends them to the Recycle Bin |
| "move my screenshots into a folder called Screens" | Creates the folder and moves them |
| "remind me to call mum at 6:30" / "timer 10 minutes" | Speaks and pops a notification when it's due |
| "close my laptop" / "lock it" / "shut down" | Sleeps, locks, shuts down (30 s to cancel) |
| "volume 30" / "brightness 70" / "skip this song" | System controls |
| "why is my laptop slow?" | Checks CPU, RAM, disk and the heaviest apps, then advises |
| "install VLC" | Runs `winget` after you say yes |
| "open my portfolio" | Opens your live site (listed under `my_sites`) |
| "run siam library" / "open tuk tuk rush" | Starts the project's dev server after you say yes, then opens it; Godot games launch |
| "remember I like horror games" | Saved for future recommendations |
| "stop" / "never mind" / "new conversation" | Stops talking / clears the chat history |

## Doing things for you (its own browser)

Vedant has its **own Chrome window** (a separate profile in `data\browser-profile`, so your
normal Chrome is untouched). It reads each page's buttons and text and works step by step.

| Say | What happens |
|---|---|
| "do my Trello: add 'buy milk' to Groceries" | `browser_task` on trello.com |
| "open Claude and ask what project I should do" | `ask_ai`: types your prompt on claude.ai, waits, reads the answer back (also ChatGPT, Gemini, Perplexity, Copilot, DeepSeek, Grok, Mistral) |
| "message Mum on WhatsApp that I'm home" | `send_message`: WhatsApp Web, Messenger, Instagram, Discord in the browser |
| "text Ploy on LINE I'll be late" | `send_message` → `desktop_task`: drives the LINE PC app by screen |
| "open my browser at trello.com/login" | `open_vedant_browser`, to log in once |

- **Log in once** to each site in Vedant's window: on the laptop, or from anywhere with the
  phone's **🌐 Browser** button (below). Logins stay. Vedant never types passwords, codes or card
  numbers. You type them yourself. WhatsApp Web: choose "Log in with phone number" and enter
  the code in WhatsApp on your phone, since a phone can't scan its own screen.
- **When it asks you:** it clicks and types freely while working, but before a final action
  (send, post, submit, buy, delete) it asks yes/no, showing exactly what will be sent.
  Prompts you dictated to an AI chat count as already approved. Adding your own Trello cards
  or notes doesn't ask. Turn it off with `"confirm": {"send": false}` (not recommended).
- **"Stop"** (said, typed, the phone's ✋ Stop button, or Ctrl+Alt+X) stops a task between steps.
- To save the free quota, the model may send up to 4 steps in one reply (type, then click
  Save) when it's sure of them. A batch stops at the first step that fails or opens another
  page, and every final step still asks first. Most tasks take 2-10 Gemini requests.
- The window is a normal Chrome with a debugging port on 127.0.0.1:9223 (this laptop only).

## Memory

Vedant has a **100% local, private 3-layer memory** stored on your laptop (`data\memory.db`,
SQLite + FTS5, plus `data\history.json` / `data\memory.json` / `data\conversations.jsonl`):

1. **Live conversation + rolling summary:** The last 30 exchanges stay verbatim with compact
   tool notes so long chats stay focused. Older turns roll into a local session summary instead
   of being dropped, so Vedant still remembers what you started talking about 40+ turns ago.
2. **Auto-learned personal profile:** Facts you mention naturally ("my name is ...", "I live in ...",
   "my favorite game is ...", "my sister is ...") or save explicitly ("remember ...") are stored
   locally with automatic deduplication and updates when preferences change.
3. **Automatic FTS5 recall:** On every message, Vedant searches your local database in <2 ms and
   pulls in the most relevant older chats and facts automatically. Ask "what do you remember
   about me?" anytime (works even offline). Delete `data\memory.db`, `data\history.json`,
   `data\memory.json` and `data\conversations.jsonl` to wipe everything.

## From your phone

Right-click the HUD (or the tray icon) and choose **Connect phone…**, or say "connect my
phone". Scan the QR code with your phone on the **same Wi-Fi**, then use "Add to Home screen".
From the phone you can chat with Vedant, answer its yes/no questions, see the laptop screen,
and use buttons for play/pause, volume, lock and sleep. Phone requests are answered on the
phone. Tick "Speak on laptop" to hear them out loud as well.

- The QR link holds a secret key. Anyone with it on your Wi-Fi can control the laptop, so
  don't share it. To cancel old links, delete `data\phone_token.txt` and restart Vedant.
- Windows only lets the phone in on a network marked **Private**. Keep public Wi-Fi (cafés,
  campus) marked Public, so nobody there can reach it.
- Turn it off with `"phone_enabled": false` in `config.json`.

**From anywhere (Tailscale).** Away from home (4G, school, any Wi-Fi), the phone reaches the
laptop through [Tailscale](https://tailscale.com), a free private network that links only your own
signed-in devices. Nothing is opened to the internet. Install Tailscale on the laptop and the
phone and sign in to the same account on both. The pairing page then shows a second QR code,
**Anywhere**, which works at home too. The firewall rule "Vedant phone link (Tailscale devices
only)" lets in port 8765 from Tailscale addresses (100.64.0.0/10) only. Away from home the
screen view sends smaller, slower pictures to save mobile data (about 0.5-1 MB a minute with
Live on).

**Secure link with voice (HTTPS).** `tailscale serve --bg 8765` gives Vedant an address like
`https://laptop-xxxx.tailXXXX.ts.net/` (still only your own Tailscale devices). The pairing page's
Anywhere QR uses it when it's on. On https the phone page's **🎙 (microphone) button** works: tap, talk, tap
■, and the laptop's Whisper turns it into words. Requests through this proxy never count as the
laptop itself (the pairing page refuses them). To turn it off: `tailscale serve --https=443 off`.

**Staying reachable.** With the lid shut on the charger the laptop stays on (Windows lid setting
"Do nothing" when plugged in), and while Vedant runs on the charger it tells Windows not to sleep
(`"stay_awake_on_charger"`). On battery it sleeps as normal, so the phone shows the laptop's
battery (🔌 plugged in / 🔋 on battery) at the top, warns you when it's unplugged, and posts a note at 20%. If the
laptop can't be reached, the phone says whether it was last seen on battery (probably asleep).
Vedant also **starts when you sign in to Windows** (a shortcut in your Startup folder), so a
Windows-update restart doesn't cut you off once you're signed in. Turn that off with
`"start_with_windows": false`.

**🌐 Browser (Vedant's own browser on your phone).** Shows just Vedant's Chrome tab, laid out for
your phone's screen (sharp, big enough to tap), instead of the whole laptop screen. Use it to
watch a task as it happens, or to **log in to a site from anywhere**: tap the email box, type in
the bar that appears, tap the password box (the bar hides what you type), then tap Log in. It
talks to Chrome directly, so it doesn't move the laptop's mouse and works with the window
behind others or while a task runs. It has an address bar, Back / Forward / Reload, tabs, and
**📱 Phone / 🖥 Laptop** to switch between the phone layout and the normal one. What you type is
never written to the log (only how many characters). Closing the view gives the page its
normal size back. Bookmark `&open=browser` after the key to open straight into it.

**Control (remote touch).** Tap **Control** on the phone to see the laptop screen live and use it
like a touchscreen: tap to click, **swipe to scroll** (up/down or sideways, and a flick keeps
going), hold to right-click. Two fingers pinch to zoom and move the zoomed picture. The
**Tap:** button switches to double-click, right-click or **Drag** (slide your finger from where
to pick up to where to drop). Buttons below: **Tabs** (previous / next / new / close tab, Back,
Forward, Reload), **Windows** ("All" shows every window to tap one, Alt+Tab, Desktop, Start,
close window) and **Keys** (Type, Enter, Backspace, Esc, Space). Turn the phone sideways and the
buttons move to the side so the screen picture is bigger. Taps work right away, with no
"are you sure?", just like any remote-desktop app, and each one is written to
`data\vedant.log`. Turn remote touch off with `"phone_remote_touch": false`. To open
straight into Control, bookmark the link with `&open=control` added after the key.

## Safety

Deleting, shutting down, clicking, typing and running commands all ask for a **yes** first,
spoken or with the HUD buttons. Deleted files go to the **Recycle Bin**, never straight to
permanent deletion. Windows folders, Program Files, your whole user folder and whole Desktop or
Documents folders can't be deleted at all. Turn individual confirmations off in `config.json`
under `"confirm"`.

## Privacy

- Your voice is turned into text **on the laptop** (Whisper), and your full memory database
  (`data\memory.db`) stays **100% local on your laptop**.
- A built-in **Local Privacy Shield** (`"privacy_redact": true`) automatically masks obvious
  API keys, passwords, PINs, and Luhn-valid payment card numbers on your laptop before they reach
  an AI provider: in what you say, in saved facts, and in older chats that Vedant recalls. It
  goes by wording ("my password is ..."), so it can miss unusual phrasing, and it does not mask
  web pages or screenshots.
- Screenshots go to vision models **only** when you ask about the screen or ask it to click something.
- Free cloud tiers may use request data to improve their products. Don't ask it to read screens
  showing passwords or bank details.

## Settings (`config.json`)

Copy `config.example.json` to `config.json` and change what you like:

- `voice`: any Edge neural voice, e.g. `en-US-GuyNeural`, `en-GB-SoniaNeural`, `en-IN-PrabhatNeural`.
- `offline_voice`: lightweight local Piper ONNX neural voice (`en_GB-alan-medium`, ~60 MB) used automatically when offline; set `"prefer_offline_voice": true` to use it even when online.
- `routines`: custom one-command macros (e.g. `"coding mode"`, `"study mode"`, `"gaming mode"`, `"chill mode"`) that open apps/sites, adjust volume/brightness, and start timers instantly offline.
- `city`: optional default city for daily briefings and weather (otherwise learned automatically from memory).
- `whisper_model`: `base` is faster, `small` is the default, `medium` is more accurate but slower.
- `whisper_language`: `en` by default (twice as fast, and it stops Thai-accented English being
  written out in Thai). Use `th` to talk to it in Thai, or `null` to auto-detect.
- `models`: the Gemini models to try, in order (see "Free Gemini limits" below).
- `wake_model`: the Whisper model that listens for "Vedant". `base.en` (default) is the most accurate; `tiny.en` is twice as fast but misses more.
- `follow_up`: `question` keeps listening after Vedant asks you something; `always` or `never`.
- `custom_apps`: names and paths for apps that aren't installed normally.
- `my_sites`: your own websites, e.g. `{"portfolio": "https://..."}`, so "open my portfolio" opens the site.
- `project_folders`: folders whose project names Vedant learns (it hears them better and can run them).
- `extra_hotwords`: extra words it should expect to hear: names, places, jargon.
- `start_with_windows`: `true` (default) keeps a Vedant shortcut in your Startup folder.

## Checking and improving

```powershell
.\.venv\Scripts\python -m vedant --check                 # tests every part, PASS/FAIL
.\.venv\Scripts\python -m pytest                         # automated tests
.\.venv\Scripts\python scripts\hearing_test.py           # hearing score: accents, slang, noise
.\.venv\Scripts\python scripts\hearing_test.py --record  # hearing score for YOUR voice
.\.venv\Scripts\python -m vedant --text "what's my battery?"   # one typed request, no voice
```

Everything Vedant hears, the tools it uses and any errors are written to `data\vedant.log`.
Check it when something goes wrong.

Add a skill: write a function with type hints and a docstring in `vedant/tools/`, then add it
to `ALL_TOOLS` in `vedant/tools/__init__.py`. Gemini works out when to use it from the docstring.

## Instant commands (no internet, no quota)

These are recognised and done immediately on the laptop, without asking any AI:
"open / close Spotify", "open my portfolio" (any site in `my_sites`), "coding mode" / "study mode" /
"gaming mode" / "chill mode" (any saved routine), "good morning" / "daily briefing", "volume 30",
"turn it up", "mute", "brightness 70", "pause", "next song", "lock my laptop", "close my laptop"
(sleep), "cancel shutdown", "what time is it", "battery", "set a timer for 10 minutes",
"what are my reminders", "what do you remember about me", "weather in Bangkok". Anything else goes
to the AI brain.

## Free AI limits (multi-provider)

Some free Gemini models allow only 20 requests a day, and one request can need 2-3 calls when
Vedant uses tools. Vedant chains **multiple 100% free cloud providers** with zero local LLM RAM/CPU
weight:

- **Gemini** (`GEMINI_API_KEY` from https://aistudio.google.com/apikey): 8-model free chain +
  vision + free Google Search on `gemini-2.5-flash` (DuckDuckGo fallback when exhausted).
- **Groq** (`GROQ_API_KEY` from https://console.groq.com/keys, optional, no credit card):
  sub-second free text/tool models (`openai/gpt-oss-120b`, `qwen/qwen3.8-27b`, `openai/gpt-oss-20b`,
  `llama-3.3-70b-versatile`) with ~1,000+ free req/day. When set, Groq handles fast text/tool turns
  first so Gemini's daily quota is saved for vision, browser/desktop tasks, and Google Search.
- **OpenRouter** (`OPENROUTER_API_KEY` from https://openrouter.ai/keys, optional, no credit card):
  uses `openrouter/free` to auto-route across available free text, tool, and vision models.
- **Cerebras** (`CEREBRAS_API_KEY`, optional) or any `custom_providers` OpenAI-compatible endpoint.

When any model runs out or is overloaded, Vedant rests it in `data\gemini_rest.json` and fails
over to the next working model or provider automatically. Run `python -m vedant --check` to see
which models are ready.

## Limits

- It can't switch the laptop **on**. Software can't power on a laptop that's off. It can sleep,
  lock and shut down, and you wake it with the keyboard or lid.
- On battery, Windows slows the CPU, so hearing takes ~3-4 s instead of ~1-2 s. Plug in for speed.
- Screen clicking is good but not perfect on crowded pages. It moves the mouse to the spot first
  and asks before clicking.

## Version 1

This repo used to hold Vedant 1, a PySide6 desktop app (Ollama/Gemini, SQLite memory,
174 tests). It's still in the history: `git checkout v1`.
