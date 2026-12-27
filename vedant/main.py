"""Starts Vedant: HUD + tray on the main thread, a listener thread for the mic, a worker
thread that sends requests to the brain and speaks the replies.

  python -m vedant               normal start
  python -m vedant --check       test microphone, models, voice and the Gemini key
  python -m vedant --text "..."  one request, typed, answer printed (no mic, no HUD)
"""
from __future__ import annotations

import argparse
import ctypes
import logging
import queue
import re
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

from .context import ctx, parse_yes_no
from .settings import DATA, load_settings

log = logging.getLogger("vedant")

STOP_PHRASES = re.compile(r"^(stop|cancel|never ?mind|shut up|be quiet|quiet|that's all|thats all|"
                          r"nothing|forget it|nvm)\W*$", re.I)
RESET_PHRASES = re.compile(r"^(new (conversation|chat|topic)|start over|reset)\W*$", re.I)
TOOL_LABELS = {
    "open_website": "Opening the browser", "search_web": "Searching the web",
    "get_weather": "Checking the weather", "watch_screen": "Starting to watch the screen",
    "open_app": "Opening the app", "list_apps": "Checking your apps", "close_app": "Closing it",
    "find_files": "Searching your files", "list_folder": "Looking in the folder",
    "delete_files": "Preparing to delete", "look_at_screen": "Looking at your screen",
    "click_on": "Finding where to click", "type_text": "Typing", "press_keys": "Pressing keys",
    "system_status": "Checking the laptop", "run_command": "Running a command",
    "run_project": "Starting your project",
    "set_reminder": "Setting a reminder", "daily_briefing": "Preparing your briefing",
    "run_routine": "Running routine", "list_routines": "Checking routines",
    "save_routine": "Saving routine", "delete_routine": "Removing routine",
    "power": "Power", "quit_vedant": "Shutting down Vedant", "remember": "Remembering",
    "browser_task": "Working in my browser", "ask_ai": "Asking the other AI",
    "send_message": "Getting the message ready", "open_vedant_browser": "Opening my browser",
    "desktop_task": "Working in the app",
}


def setup_logging(console: bool) -> None:
    DATA.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = RotatingFileHandler(DATA / "vedant.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if console and sys.stderr:
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)
    for noisy in ("httpx", "httpx2", "httpcore", "httpcore2", "google_genai", "urllib3", "faster_whisper", "primp"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def make_client(settings):
    if not settings.api_key:
        return None
    from google import genai

    # Always the free Gemini Developer API. Newer AI Studio keys ("AQ." format) otherwise get
    # routed to Google Cloud Vertex, which needs billing. v1beta has the "-latest" aliases.
    # timeout is in ms: without one, a stalled request would freeze Vedant forever.
    return genai.Client(api_key=settings.api_key, vertexai=False,
                        http_options={"api_version": "v1beta", "timeout": 30_000})


def friendly_error(e: Exception) -> str:
    code = getattr(e, "code", None)
    msg = str(e)
    low = msg.lower()
    if code in (400, 401, 403) and ("API key" in msg or "API_KEY" in msg or "key" in low or code != 400):
        return "My AI API key isn't working. Run setup.ps1 to add a fresh free key (Gemini, Groq, or OpenRouter)."
    if code == 429:
        return "I've used up today's free AI limit across my configured providers. Add a free Groq or OpenRouter key in setup.ps1 for more headroom."
    if code in (500, 502, 503) or "overloaded" in low:
        return "The AI service is overloaded right now. Try again in a minute."
    if code == 504 or isinstance(e, TimeoutError) or "timeout" in type(e).__name__.lower() or "timed out" in low or "deadline_exceeded" in low:
        return "The AI took too long to reply. Try again in a moment."
    if "getaddrinfo" in low or "connecterror" in type(e).__name__.lower() or "networkerror" in type(e).__name__.lower() or "connect" in low:
        return "I can't reach the internet right now."
    return f"Something went wrong: {msg[:120]}"


class Vedant:
    def __init__(self, settings):
        from .audio import Listener, Transcriber
        from .brain import Brain
        from .hud import HUD
        from .voice import Voice

        self.s = settings
        self.requests: queue.Queue[tuple[str, str]] = queue.Queue()
        self.voice = Voice(
            settings.voice,
            settings.speech_rate,
            offline_voice=settings.get("offline_voice", "en_GB-alan-medium"),
            prefer_offline=bool(settings.get("prefer_offline_voice", False)),
        )
        self.client = make_client(settings)
        self.brain = Brain(settings, self.client, history_file=DATA / "history.json",
                           log_file=DATA / "conversations.jsonl")
        ctx.settings = settings
        ctx.genai_client = self.client
        ctx.gemini = self.brain.gemini
        ctx.say = self.voice.say
        ctx.confirm = self.confirm
        ctx.announce = self.announce
        self.hud = HUD(settings, on_text=lambda t: self.requests.put(("typed", t)),
                       on_listen=self.listen_now, on_stop=self.stop_talking, on_quit=self.shutdown,
                       get_level=lambda: self.listener.level, on_mute=self.set_muted,
                       on_phone=lambda: self.open_phone_pairing(),
                       on_voice_mode=self.set_voice_mode)
        ctx.status = self._status
        from .audio import build_hotwords

        self.transcriber = Transcriber(settings.whisper_model, settings.whisper_language,
                                       settings.whisper_threads, build_hotwords(settings),
                                       beam_size=settings.get("whisper_beam_size", 2))
        self.listener = Listener(settings, self.transcriber, on_text=self.heard,
                                 on_state=self.hud.set_state, is_speaking=self.voice.speaking.is_set,
                                 on_barge_in=self.voice.stop)
        self.busy = threading.Event()
        self._cancel_confirm = None
        self.source = ""  # where the request being handled came from: voice, typed, phone...
        from .phone import PhoneLink

        self.phone = PhoneLink(settings.phone_port, actions=self._phone_actions(),
                               on_ask=self._phone_ask, name=settings.assistant_name,
                               on_voice=self._phone_voice)
        self.phone.remote_enabled = bool(settings.phone_remote_touch)
        ctx.open_phone_pairing = self.open_phone_pairing
        ctx.quit = lambda: self.hud.post(self.hud.quit)

    def _status(self, text: str):
        """A progress line on the HUD and the phone (tools report their steps here)."""
        self.hud.set_status(text)
        self.phone.set_status(None, text)

    def cancel_task(self) -> bool:
        """Stop a long browser or desktop task between steps. True if one was running."""
        cancelled = False
        cancel_confirm = self._cancel_confirm
        if cancel_confirm is not None:
            cancel_confirm()
            cancelled = True
        if self.busy.is_set():
            ctx.cancel.set()
            cancelled = True
        return cancelled

    # ----- phone -----
    def _phone_ask(self, text: str, speak: bool):
        if STOP_PHRASES.match(text.strip()) and self.cancel_task():
            self.phone.add("you", text, "phone")
            self.phone.add("vedant", "Stopping…")
            return
        self.requests.put(("phone-speak" if speak else "phone", text))

    def _phone_voice(self, audio_path: str, speak: bool) -> str:
        """A voice message recorded on the phone: transcribe it here with the same Whisper
        (slang hotwords and all), then handle it like a typed phone request."""
        from faster_whisper import decode_audio

        audio = decode_audio(audio_path, sampling_rate=16000)
        text = self.transcriber.transcribe(audio).strip()
        if text:
            self._phone_ask(text, speak)
        return text

    def _phone_actions(self) -> dict:
        from .tools import system

        def stop():
            self.voice.stop()
            if self.cancel_task():
                return "Stopping the task."
            return "Stopped talking."

        def listen():
            self.listen_now()
            return "Listening on the laptop now."

        return {
            "lock": lambda: system.power("lock"), "sleep": lambda: system.power_now("sleep"),
            "vol_up": lambda: system.set_volume("up"), "vol_down": lambda: system.set_volume("down"),
            "mute": lambda: system.set_volume("mute"),
            "play_pause": lambda: system.media_control("play_pause"),
            "next": lambda: system.media_control("next"),
            "stop_talking": stop, "listen": listen,
        }

    def open_phone_pairing(self) -> str:
        from .tools.web import open_website

        if not self.phone.server:
            return "The phone link is switched off (phone_enabled in config.json)."
        open_website(f"http://127.0.0.1:{self.phone.port}/pair")
        from .phone import tailscale_ip

        if tailscale_ip():
            return ("Opened the pairing page on the laptop. Scan the 'At home' code for Wi-Fi, or "
                    "the 'Anywhere' code to use it from anywhere through Tailscale.")
        return ("Opened the pairing page on the laptop: scan the QR code with the phone, on the "
                "same Wi-Fi. To use it from anywhere, sign in to Tailscale on the laptop and phone.")

    # ----- input -----
    def heard(self, text: str):
        if text and STOP_PHRASES.match(text.strip()) and self.cancel_task():
            self.voice.stop()
            self.hud.set_status("Stopping…")
            return
        if text:
            self.requests.put(("voice", text))
        else:
            self.hud.set_status("Didn't catch anything.")
            self.hud.set_state("idle")

    def listen_now(self):
        self.voice.stop()
        self.listener.request_capture()

    def stop_talking(self):
        self.voice.stop()
        self.cancel_task()

    def set_muted(self, muted: bool):
        self.listener.muted = muted
        self.hud.set_status("Microphone muted. Type below, or unmute from the tray." if muted else "")

    def set_voice_mode(self, prefer_offline: bool):
        self.voice.prefer_offline = bool(prefer_offline)
        self.hud.set_status("Voice: fast local (Piper)" if prefer_offline else "Voice: online (Edge-TTS)")

    # ----- confirmation for risky actions -----
    def confirm(self, question: str, detail: str = "") -> bool:
        decided = threading.Event()
        result = {"v": False}

        def decide(v: bool):
            if not decided.is_set():
                result["v"] = v
                decided.set()

        self._cancel_confirm = lambda: decide(False)
        try:
            self.hud.ask_confirm(question, detail, decide)
            self.phone.ask_confirm(question, detail, decide)  # the phone can answer any yes/no
            if self.source.startswith("phone"):
                self.phone.set_status("working", "Waiting for your yes or no…")
                self.hud.set_status("Waiting for a yes or no from the phone…")
                decided.wait(120)
            elif self.listener.muted or not self.listener.running.is_set():
                self.voice.say(question + " Click yes or no.")
                decided.wait(60)
            else:
                again = ""
                for attempt in range(2):
                    if decided.is_set():
                        break
                    self.voice.say(question if attempt == 0 else again)
                    if decided.is_set():
                        break
                    heard: dict = {}
                    req = self.listener.request_capture(callback=lambda t: heard.setdefault("t", t),
                                                        start_timeout=8)
                    wait_until = time.monotonic() + 30
                    while not decided.is_set() and not req.done.is_set() and time.monotonic() < wait_until:
                        decided.wait(0.1)
                    if decided.is_set():
                        break
                    answer = parse_yes_no(heard.get("t", ""))
                    if answer is not None:
                        decide(answer)
                        break
                    # Didn't hear, or unclear: ask once more before treating it as a no.
                    again = ("I didn't hear you. Yes or no?" if not heard.get("t")
                             else "Sorry, was that a yes or a no?")
        finally:
            self._cancel_confirm = None
        decide(False)
        self.hud.hide_confirm()
        self.phone.clear_confirm()
        self.phone.set_status("working", "")
        self.hud.set_state("working")
        log.info("confirm %r -> %s", question, result["v"])
        return result["v"]

    # ----- the worker -----
    def _on_tool(self, name, args):
        label = TOOL_LABELS.get(name, name.replace("_", " ").capitalize()) + "…"
        self.hud.set_state("working")
        self.hud.set_status(label)
        self.phone.set_status("working", label)

    def _handle(self, source: str, text: str):
        self.source = source
        if source in ("say", "speak"):  # "speak" = the HUD already shows other text
            if source == "say":
                self.hud.show_reply(text)
                self.phone.add("vedant", text)
            self.hud.set_state("speaking")
            self.voice.say(text)
            return
        aloud = source not in ("phone",)  # a phone request is answered on the phone only
        self.hud.show_user(text)
        self.hud.set_status("")
        self.phone.add("you", text, source)
        if STOP_PHRASES.match(text.strip()):
            self.voice.stop()
            self.hud.show_reply("Okay.")
            self.phone.add("vedant", "Okay.")
            return
        if RESET_PHRASES.match(text.strip()):
            self.brain.reset()
            self.hud.show_reply("Fresh start. What's up?")
            self.phone.add("vedant", "Fresh start. What's up?")
            if aloud:
                self.voice.say("Fresh start. What's up?")
            return
        self.hud.set_state("thinking")
        self.phone.set_status("thinking", "")
        try:
            reply = self.brain.ask(text, on_tool=self._on_tool, source=source)
            error = False
        except Exception as e:
            log.exception("brain failed")
            reply, error = friendly_error(e), True
        self.hud.set_status("")
        self.hud.show_reply(reply)
        self.phone.add("vedant", reply)
        self.phone.set_status("idle", "")
        if not aloud:
            return
        self.hud.set_state("error" if error else "speaking")
        self.voice.say(reply)
        policy = self.s.follow_up
        if not error and source == "voice" and (
                policy == "always" or (policy == "question" and reply.rstrip().endswith("?"))):
            self.listener.request_capture(callback=self._follow_up, start_timeout=self.s.follow_up_seconds)

    def _follow_up(self, text: str):
        if text:
            self.requests.put(("voice", text))
        else:
            self.hud.set_state("idle")

    def _worker(self):
        while True:
            source, text = self.requests.get()
            self.busy.set()
            try:
                self._handle(source, text)
            except Exception:
                log.exception("request failed")
            finally:
                self.busy.clear()
                self.source = ""
                if self.requests.empty():
                    self.hud.set_state("idle")
                    self.phone.set_status("idle", "")

    # ----- start-up -----
    def _boot(self):
        from .tools.apps import INDEX
        from .tools.reminders import ReminderWatcher

        threading.Thread(target=INDEX.build, daemon=True, name="app-index").start()
        try:
            self.hud.set_status("Loading speech recognition (first run downloads it)…")
            self.transcriber.load()
            self.hud.set_status("Loading wake word…")
            self.listener.load_wake_word()
        except Exception as e:
            log.exception("wake word / whisper failed to load")
            self.hud.set_status(f"Voice input failed to load: {e}. You can still type.")
        try:
            self.listener.start()
        except Exception as e:
            log.exception("microphone failed")
            self.hud.set_status(f"No microphone: {e}. You can still type.")
        ReminderWatcher(self.reminder_due).start()
        if self.s.phone_enabled:
            try:
                self.phone.start()
            except OSError as e:
                log.warning("phone link couldn't start on port %s: %s", self.s.phone_port, e)
        self._hotkeys()
        if self.s.get("stay_awake_on_charger", True):
            threading.Thread(target=stay_awake_on_charger, args=(60, self.low_battery), daemon=True,
                             name="awake").start()
        try:
            from . import startup

            startup.sync(bool(self.s.get("start_with_windows", True)))
        except Exception:
            log.exception("start-with-Windows check failed")
        threading.Thread(target=self._worker, daemon=True, name="worker").start()
        self.hud.set_state("idle")
        if not self.brain.ready:
            self.hud.show_reply("I'm online, but I need a free AI API key to think.")
            self.hud.set_status("Run setup.ps1 to add a free Gemini, Groq, or OpenRouter key.")
            self.requests.put(("speak", "I'm online, but I need a free AI API key. Run the setup script to add one."))
        else:
            self.hud.show_reply("Online and ready.")
            self.hud.set_status(f"Say “Hey Vedant” or press {self.s.hotkey.title()}.")
            self.requests.put(("speak", "Online and ready."))

    def _hotkeys(self):
        try:
            import keyboard

            keyboard.add_hotkey(self.s.hotkey, self.listen_now)
            keyboard.add_hotkey(self.s.stop_hotkey, self.stop_talking)
        except Exception as e:
            log.warning("hotkeys unavailable: %s", e)

    def announce(self, text: str):
        from .voice import chime

        self.hud.notify(self.s.assistant_name, text)
        chime("alert")
        self.requests.put(("say", text))

    def low_battery(self, pct: int):
        """On battery and low: say so on the phone, since the laptop will drop off soon."""
        self.phone.add("note", f"Laptop battery is at {pct}% and it isn't plugged in. When it runs out "
                               "or the lid closes, it sleeps and I go offline. Plug it in to keep me reachable.")
        self.hud.set_status(f"Battery {pct}%: plug in to keep the phone link up.")

    def reminder_due(self, message: str):
        from .voice import chime

        self.hud.notify("Reminder", message)
        chime("alert")
        self.requests.put(("say", f"Reminder: {message}"))

    def shutdown(self):
        self.voice.stop()
        self.listener.stop()
        if self.phone._browser is not None:
            self.phone._browser.close()
        self.phone.stop()
        try:
            import keyboard

            keyboard.unhook_all_hotkeys()
        except Exception:
            pass

    def run(self):
        threading.Thread(target=self._boot, daemon=True, name="boot").start()
        self.hud.run()


def stay_awake_on_charger(check_every: float = 60, on_low=None, low_at: int = 20) -> None:
    """While plugged in, tell Windows not to sleep (so the phone can always reach Vedant).
    On battery, let it sleep as normal. The screen can still turn off. on_low(percent) is
    called once each time the battery drops to low_at% while unplugged."""
    import psutil

    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    holding = None
    warned = False
    while True:
        try:
            bat = psutil.sensors_battery()
            plugged = bat is None or bool(bat.power_plugged)
            pct = int(bat.percent) if bat is not None else 100
        except Exception:
            plugged, pct = True, 100
        if plugged:
            warned = False
        elif pct <= low_at and not warned and on_low:
            warned = True
            try:
                on_low(pct)
            except Exception:
                log.exception("low battery warning failed")
        if plugged != holding:
            flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if plugged else 0)
            ctypes.windll.kernel32.SetThreadExecutionState(flags)
            log.info("stay awake: %s", "on (charging)" if plugged else "off (battery)")
            holding = plugged
        time.sleep(check_every)


_MUTEX = None


def single_instance() -> bool:
    global _MUTEX
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _MUTEX = kernel32.CreateMutexW(None, False, "Global\\VedantAssistantMutex")
        return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def text_mode(settings, text: str) -> None:
    from .brain import Brain

    client = make_client(settings)
    ctx.settings, ctx.genai_client = settings, client
    ctx.say = lambda t: print(f"[Vedant says] {t}")

    def ask_console(question, detail=""):
        print(f"[confirm] {question}\n{detail}")
        return parse_yes_no(input("yes/no> ")) is True

    ctx.confirm = ask_console
    brain = Brain(settings, client, history_file=DATA / "history.json",
                  log_file=DATA / "conversations.jsonl")
    ctx.gemini = brain.gemini
    try:
        print(brain.ask(text, on_tool=lambda n, a: print(f"[tool] {n} {a}")))
    except Exception as e:
        print(friendly_error(e))


def main(argv=None):
    p = argparse.ArgumentParser(prog="vedant")
    p.add_argument("--check", action="store_true", help="test mic, models, voice and Gemini key")
    p.add_argument("--text", help="send one typed request and print the answer")
    p.add_argument("--debug", action="store_true", help="show full errors in --check")
    args = p.parse_args(argv)
    settings = load_settings()
    setup_logging(console=sys.stderr is not None and (args.check or args.text is not None or sys.stdout is not None))
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    if args.check:
        from .check import run_check

        sys.exit(run_check(settings))
    if args.text is not None:
        text_mode(settings, args.text)
        return
    if not single_instance():
        log.info("Vedant is already running")
        return
    Vedant(settings).run()


if __name__ == "__main__":
    main()
