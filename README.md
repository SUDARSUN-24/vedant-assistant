# Vedant

[![Tests](https://github.com/SUDARSUN-24/vedant-assistant/actions/workflows/tests.yml/badge.svg)](https://github.com/SUDARSUN-24/vedant-assistant/actions/workflows/tests.yml)

A voice assistant for your Windows laptop. Say **"Hey Vedant"** and talk normally, slang included.
It opens browsers, apps and games, answers with live web info, sees your screen, does whole tasks
in your windows without touching your mouse, finds and cleans up files, sets reminders, and controls
sleep, volume and brightness. It has its own full screen, and it only listens to its owner's voice. You can also **control the laptop from your phone**, from anywhere.

Free to run: wake word and speech recognition run **on your laptop**. Gemini's free tier does
the thinking, the web search and the screen reading.

| | |
| --- | --- |
| **What it is** | A voice assistant for Windows that I can also control from my phone |
| **Live demo** | None: it runs on your own Windows laptop. Case study: https://sudasun.vercel.app/work/vedant |
| **Stack** | Python 3.12, Parakeet (speech) and faster-whisper (wake word), both on the laptop, Silero VAD, Gemini API free tier, edge-tts, Playwright, WebView2 (its own full screen), Tkinter HUD, Tailscale for the phone link |
| **Run it** | Windows only. Double-click `Install-Vedant.bat`, then `Start-Vedant.bat`. See [Start](#start) |
| **Tests** | `.\.venv\Scripts\python -m pytest` (890 tests). They use fakes for the microphone, AI providers and Tailscale, and run on GitHub Actions (windows-latest) for every push |
| **What I built** | I built all of it myself: the listening and wake word, the Gemini tools, the browser and desktop agents, the phone page and the tests |

![Vedant on a phone: a chat with the laptop, a yes/no card before it sends a LINE message, and a remote screen view of the laptop](docs/screenshots/vedant.webp)

## Start

1. Double-click **Install-Vedant.bat**. It installs everything (Python too, if it's missing), opens the
   page for your free Gemini key, asks whether to start with Windows, and runs a self-check.
2. Double-click **Start-Vedant.bat**. Vedant's full screen opens, and the first time it learns your voice. When that screen is
   hidden, a tiny, translucent **Dynamic Island pill** appears at the
   top-center of your screen (plus a tray icon)—it never steals focus from what you're working on,
   expands cleanly when you talk or click it, and auto-collapses back into the pill afterwards.
   Right-click the pill to enable **Quiet mode** (zero pop-ups on replies) or snap it to
   top-center / bottom-right / top-right.
3. Say **"Hey Vedant"**, wait for the beep, then speak. After an answer you can just go on talking, no name needed. Or press **Ctrl+Alt+J**, or type in the HUD.

**Ctrl+Alt+X** (or "Hey Vedant, stop") stops it: talking, thinking, or in the middle of a task. Right-click the HUD or
the tray icon to mute the mic or quit. Drag the HUD anywhere and it remembers where you put it.

## Waking it up

Say **"Hey Vedant"** (or just "Vedant") and wait for the beep, or say it all in one breath:
"Hey Vedant, open Spotify". There's no ready-made wake word model for the name Vedant, so a
small Whisper model (`base.en`) listens for it, and only while someone is talking, so a quiet
room costs nothing. It knows the ways Whisper misspells the name ("Vedank", "Haverdant",
"Haver Daunt"...). Tested with 8 synthetic voices (US, UK, Indian and Thai English): it caught
40 of 40 calls, and 100 everyday sentences never woke it. Words that really sound like the name
("verdant") can. Each check takes about a quarter of a second.

### How well it hears

What comes after the name is turned into words by [Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2)
(NVIDIA, CC BY 4.0), also on the laptop. Measured on an i9-13900H, with room echo and noise added:

| 64 sentences by three real Hindi speakers | Words wrong | Time |
|---|---|---|
| Parakeet (now) | **4.8%** | 0.4 s |
| Whisper small (before) | 17.9% | 2.1 s |

Names it can't know are its weak side ("Canteen Flow"), so it's told your own words from `my_sites`, `project_folders` and
`extra_hotwords`, and near misses are put right. It uses about 850 MB of memory. For other languages, or if it can't be
downloaded, Whisper does the job as before.

### Then just talk

You only say the name to start. After each answer Vedant keeps listening for **60 seconds**, and whatever its owner says next is for it:
"What's the weather?" ... "And tomorrow?" ... "Remind me to take an umbrella." The small label says "Just talk" while that's on.

- Only the owner's voice counts, and it has to be a little clearer than after the name. Anyone else, or a video, isn't even turned into words.
- If you talk to someone else in the room, it should notice and stay silent. The AI decides that, so now and then it will answer anyway.
- "That's all" or "go to sleep" ends it at once. After that, or after a minute of silence, it needs "Hey Vedant" again.
- **Talk over it:** when it hears something like your voice while it's talking, it lowers its own, checks that it's you, then stops
  and listens. "Stop" and "Hey Vedant" work too. Nobody else can cut in. It works best when its own voice isn't loud next to yours.
- While it works, "stop" or "no, the other one" is enough.
- `"conversation_seconds"` in `config.json` changes the time; `0` means you always say the name.

## Its own full screen

Vedant opens as one full screen of its own. Websites, YouTube, PDFs and pictures open **inside it**, in tabs, so your own
browser, windows and tabs stay exactly as they were. The sky follows the time of day, and the sun moves with the voice, yours or its own.

- "Hide your screen" / "show your screen" / "where is your screen?" / "go home" (the pages stay open) / "show me my laptop" (your laptop's screen, live, inside it).
- It can still see and use the whole laptop. When it opens a real program or shows you how to do something, its screen steps aside.
- Real programs (Spotify, Word, games) can't open inside another window, so they open on the laptop as always.
- "Open it in my Chrome" still uses your Chrome.
- It has its own logins (`data\screen-profile`), so sign in once to the sites you want it to use. Some sites may refuse to sign in there.
- Esc puts the screen away only when pressed twice. To bring it back: click the tray icon, or say "show your screen".
- "Check what Spotify is doing" looks at that window even when it's behind others or minimised, and leaves it where it was.
- It uses the Edge engine that comes with Windows 11 (WebView2): about 170 MB when it's just showing, 600 MB with YouTube open.
  If that's missing, or with `"full_screen": false`, everything opens in your browser as before.

## Only one voice

The first time it starts, Vedant learns its owner's voice from eight short lines. After that it **only listens to that voice**:
anyone else is ignored, "Hey Vedant" or not, and so are videos. There's no way to switch that off, and only the owner's voice can have
it learned again. Its name and what it calls its owner are fixed in `vedant/master.py`, and no order, setting or saved memory changes them.

**Deleting, sleep, restart, shutting down, signing out and closing Vedant** are asked twice, each time for a whole sentence in that voice.
The second sentence has two random words, so an old recording isn't enough. Running a command is asked once, or twice if it deletes or
switches something off. No button, key, phone tap or setting can say yes to these; they can only say no.

How good is it? Tested on recordings of 24 real people (748 clips, with echo and noise added), not on a real microphone at home:

| Speech | Its owner is accepted | Someone else passes as the owner |
|---|---|---|
| An order of 1.8 s | 93% | 0.8% |
| An order of 2.5 s or more | 99-100% | about 1% |
| Going on without the name, 1.5 / 2.5 / 4 s | 82 / 95 / 98% | 2 sentences in 173 minutes of non-stop talk |
| A serious yes, 2.5-4 s | 91-97% each try, it asks up to 3 times | 0.2-0.4% |

- With other people talking in the background it's stricter: at 10 dB quieter than you, 84% of orders and 67% of serious sentences pass the first time.
- One or two words say little about a voice. If they aren't clearly the owner's, they only count within 30 seconds of a clear sentence
  from its owner, or 2 minutes when they answer a question it asked. In that time someone else's "yes" to an ordinary question could pass.
- "Stop" always works, unless it's clearly someone else.
- Someone who sounds very much like the owner, or a good copy of the voice, could still pass. Typing on the laptop and the paired phone still
  work for ordinary things, so lock the laptop when you leave it.
- It saves 768 numbers that describe the voice (`data\voice_id.npz`), never the sound. Nothing leaves the laptop.

## Pilot: whole tasks on your screen

"Fill in this form: my name is Sun, city Bangkok, tick vegetarian and save it." Pilot reads the
names of the buttons and boxes from Windows, plans a few steps at a time, and presses and fills them in
**without using your mouse or keyboard**, so you can keep working. A small blue pointer shows what it's
doing. In testing, seven steps in a form took 4.6 seconds.

- **Correct it while it works:** "Hey Vedant, no, the city is Chiang Mai" changes the plan at once. If you ask about
  something else, it does that afterwards.
- **Esc**, "stop" or Ctrl+Alt+X stops it between steps, and it tells you how far it got. **"Keep going"** carries on from
  there (for 15 minutes). A long job pauses by itself after 30 steps.
- It asks before it sends, posts, buys, installs or turns something off, and deleting needs your voice twice. A "no" ends the task.
- It never types passwords.
- Pressing Enter and shortcuts do need the real keyboard, and windows with nothing to read (games, drawings)
  need a screenshot and the real mouse, which is slower. It waits until you're not moving the mouse.

## Show me how

"Show me how to change my wallpaper", "where do I click to export?" Vedant draws a ring around what to press, says it, and
waits until you've done it before it shows the next step. You do the clicking, so you learn it. Say "next" or "I can't see
that", or press Esc to stop.

## Finding things on a web page

"Find Ember Sanctum on my portfolio", "scroll to the contact part", "open the game from my website". Vedant reads the whole page
through Windows, also what's far below the part that shows, scrolls to it, puts a ring around it and opens it if you asked. A name
that was heard wrong still counts when it sounds alike ("Emperor's Stick" finds Ember Sanctum). If it isn't on the page, it says so.

"Open five of my projects as tabs" opens the page's real links and leaves out the ones that show an error. "Close the other
tabs", "close all tabs except GitHub and my portfolio" closes tabs one by one; if it can't see a tab you want to keep, it closes nothing.

## Camera

"What am I holding?", "read this label", "how do I look?" Vedant takes one new photo with the laptop's camera each time, only when you ask.
It isn't saved, but it does go to the AI that answers (Google's free plan may use it to improve their products).
`"camera": false` in `config.json` turns this off.

## Things to try

| Say | What happens |
|---|---|
| "search for cheap flights to Tokyo" / "... in my Chrome" | Opens the search on its own screen, or in your Chrome |
| "play some lofi on youtube" | Finds it and starts playing, in about a second |
| "take a screenshot" / "minimise everything" / "make the screen brighter" | Instant |
| "who won the match last night?" / "bitcoin price?" | Live answer from a web search |
| "what's this error?" / "summarise this page" | Reads your screen |
| "which of these laptops is the better deal?" | Looks at the page and picks one |
| "tell me when my download finishes" | Watches the screen in the background and speaks up |
| "open valorant" / "launch godot" / "open vs code" | Finds the app or game (Start menu, Steam, Epic, Desktop) |
| "close spotify" | Closes it (apps still ask to save your work) |
| "delete the old installers in my downloads" | Lists them, asks for your voice twice, then sends them to the Recycle Bin |
| "move my screenshots into a folder called Screens" | Creates the folder and moves them |
| "open my screenshots" | Opens the folder at once, wherever OneDrive keeps it |
| "close YouTube" / "close the video" | Closes only that tab; the other tabs stay open |
| "copy the pictures I selected and paste them into Claude" | Copies, switches to Claude and pastes. It asks before each key press and says which window it goes to. A "no" stops everything |
| "remind me to call mum at 6:30" / "timer 10 minutes" | Speaks and pops a notification when it's due |
| "close my laptop" / "lock it" / "shut down" | Sleeps, locks, shuts down (30 s to cancel). All but locking need your voice twice |
| "go to sleep" / "take a rest" | Vedant itself goes quiet until you say "Hey Vedant". The laptop stays on |
| "open the second video" / "click the sign in button" | Finds it by name through Windows in under a second (adverts aren't counted), clicks it, and tells you what changed |
| "like this video" | Presses Like and only says "liked" when the button is really on |
| "open Claude and write a prompt for ..." | Opens Claude on its screen with the prompt written in; you press Enter |
| "make this video fullscreen", "pause the video", "next video" | Uses the player's own keys on YouTube, Netflix, Twitch and VLC, and checks that it worked |
| "fill in this form and save it" / "turn on night light in settings" | Pilot does all the steps, see above |
| "learn my voice" | Learns your voice again, if it's you who asks |
| "show your screen" / "hide your screen" / "show me my laptop" | Its own full screen |
| "open chrome with my work profile" | Opens that Chrome profile. Plain "open chrome" uses the last one you used |
| "volume 30" / "brightness 70" / "skip this song" | System controls |
| "why is my laptop slow?" | Checks CPU, RAM, disk and the heaviest apps, then advises |
| "install VLC" | Runs `winget` after you say yes |
| "open my portfolio" | Opens your live site (listed under `my_sites`) |
| "run siam library" / "open tuk tuk rush" | Starts the project's dev server after you say yes, then opens it; Godot games launch |
| "remember I like horror games" | Saved for future recommendations |
| "stop" / "never mind" / "new conversation" | Stops talking / clears the chat history |

## Doing things for you (on its own screen)

Tasks on websites happen in a new tab on Vedant's own screen, so the page you have open and your
normal Chrome are untouched. It reads each page's buttons and text and works step by step.

| Say | What happens |
|---|---|
| "do my Trello: add 'buy milk' to Groceries" | `browser_task` on trello.com |
| "open Claude and ask what project I should do" | `ask_ai`: types your prompt on claude.ai, waits, reads the answer back (also ChatGPT, Gemini, Perplexity, Copilot, DeepSeek, Grok, Mistral) |
| "message Mum on WhatsApp that I'm home" | `send_message`: WhatsApp Web, Messenger, Instagram, Discord in the browser |
| "text Ploy on LINE I'll be late" | `send_message` → `desktop_task`: drives the LINE PC app by screen |
| "open my browser at trello.com/login" | `open_vedant_browser`, to log in once |

- **Log in once** to each site on Vedant's screen: on the laptop, or from anywhere with the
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
- Its tabs have a debugging port on 127.0.0.1:9224 (this laptop only). Without its own screen it uses a separate Chrome window, port 9223.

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
and use buttons for play/pause, volume and lock. Sleeping, deleting and other serious things need your voice there too: send
the sentence as a voice message. Phone requests are answered on the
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

**🌐 Browser (Vedant's own browser on your phone).** Shows just the tab on Vedant's screen, laid out for
your phone's screen (sharp, big enough to tap), instead of the whole laptop screen. Use it to
watch a task as it happens, or to **log in to a site from anywhere**: tap the email box, type in
the bar that appears, tap the password box (the bar hides what you type), then tap Log in. It
talks to the tab directly, so it doesn't move the laptop's mouse and works with the window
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

Deleting, sleeping, shutting down, closing Vedant and running commands need **the owner's own voice**, see [Only one voice](#only-one-voice).
Typing and risky clicks (send, buy, install, allow, save...) ask for a **yes** first, spoken or with a button. Deleted files go to the **Recycle Bin**, never straight to
permanent deletion. Windows folders, Program Files, your whole user folder and whole Desktop or
Documents folders can't be deleted at all. The ordinary questions can be turned off in `config.json`
under `"confirm"`; the ones that need the owner's voice can't.

## Privacy

- Your voice is turned into text **on the laptop**, and your full memory database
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
- `hearing`: `parakeet` (default, English) or `whisper`.
- `whisper_model`: used with `"hearing": "whisper"` and for other languages. `base` is faster, `small` is the default, `medium` is more accurate but slower.
- `whisper_language`: `en` by default (twice as fast, and it stops Thai-accented English being
  written out in Thai). Use `th` to talk to it in Thai, or `null` to auto-detect.
- `models`: the Gemini models to try, in order (see "Free Gemini limits" below).
- `wake_model`: the Whisper model that listens for "Vedant". `base.en` (default) is the most accurate; `tiny.en` is twice as fast but misses more.
- `conversation_seconds`: how long after an answer you can go on without "Hey Vedant" (60). `0` = always say the name.
- `follow_up`: `question` keeps listening after Vedant asks you something, or after you say no to
  something; `always` or `never`.
- `chrome_profile`: the Chrome profile "open Chrome" uses, e.g. `Work`. Empty = the last one you used.
- `pilot`: `true` finds buttons and links by name through Windows (UI Automation) first; a screenshot is
  only used when that isn't enough. `false` always uses the screenshot.
- `full_screen`: `true` (default) opens things on Vedant's own screen; `false` uses your browser.
- `other_sound_while_listening`: how loud other apps stay while Vedant listens and answers, in % (20).
  `0` leaves them alone.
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
"set a twenty five minute timer", "remind me in ten minutes to check the oven", "what windows are open", "take a screenshot",
"minimise everything", "make it darker", "what are my reminders", "what do you remember about me", "learn my voice", "weather in Bangkok", "open YouTube", "scroll down", "close the other tabs", "find ... on this page",
"like this video". "What am I holding" and "what's on the screen" go straight to a picture. Anything else goes
to the AI brain.

## Free AI limits (multi-provider)

Some free Gemini models allow only 20 requests a day, and one request can need 2-3 calls when
Vedant uses tools. Vedant chains **multiple 100% free cloud providers** with zero local LLM RAM/CPU
weight:

- **Gemini** (`GEMINI_API_KEY` from https://aistudio.google.com/apikey): 8-model free chain +
  vision + free Google Search on `gemini-2.5-flash` (DuckDuckGo fallback when exhausted).
- **Groq** (`GROQ_API_KEY` from https://console.groq.com/keys, optional, no credit card):
  sub-second free text/tool models (`openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`)
  each with its own daily limit (seen on 28 Dec 2026: 100 requests a day on each `gpt-oss` model, coming back a few an
  hour). When set, Groq handles fast text/tool turns first so Gemini's daily
  quota is saved for vision, browser/desktop tasks, and Google Search. Groq's free limit is about
  7,000-8,000 tokens a minute per model, so it gets a shorter request (`vedant/light.py`) and hands
  long tasks to Gemini.
- **OpenRouter** (`OPENROUTER_API_KEY` from https://openrouter.ai/keys, optional, no credit card):
  uses `openrouter/free` to auto-route across available free text, tool, and vision models.
- **Cerebras** (`CEREBRAS_API_KEY`, optional) or any `custom_providers` OpenAI-compatible endpoint.

If a model hasn't answered after about 2 seconds, Vedant asks the next one as well and takes whichever answers first
(`"ask_second_model": false` turns that off). Simple actions need one AI call, not two: the result is spoken as it is.

When any model runs out or is overloaded, Vedant rests it in `data\gemini_rest.json` and fails
over to the next working model or provider automatically. Run `python -m vedant --check` to see
which models are ready.

## Limits

- It can't switch the laptop **on**. Software can't power on a laptop that's off. It can sleep,
  lock and shut down, and you wake it with the keyboard or lid.
- On battery, Windows slows the CPU, so hearing takes longer. Plug in for speed.
- Screen clicking is good but not perfect on crowded pages. It moves the mouse to the spot first, and
  asks before risky clicks.

## Version 1

This repo used to hold Vedant 1, a PySide6 desktop app (Ollama/Gemini, SQLite memory,
174 tests). It's still in the history: `git checkout v1`.
