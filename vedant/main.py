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
import socket
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

from .audio import doubt, fragment
from .context import ctx, parse_yes_no
from .gemini import _is_network_error
from .master import MASTER
from .settings import DATA, load_settings

log = logging.getLogger("vedant")

STOP_PHRASES = re.compile(r"^(stop|cancel|never ?mind|shut up|be quiet|quiet|that's all|thats all|"
                          r"nothing|forget it|nvm)\W*$", re.I)
# Said while Vedant is busy or talking, these can only mean "stop what you're doing".
STOP_NOW = re.compile(r"^(?:(?:ok|okay|no|please|hey|wait|just|vedant|bro)\W+)*(?:stop|cancel|quit|abort|never ?mind|"
                      r"shut up|be quiet|enough|forget it|leave it|wait)(?:\W+(?:it|that|this|now|please|talking|there|"
                      r"stop|vedant|everything|doing (?:it|that)|the task))*\W*$", re.I)
# Without the name, only this changes what Pilot is doing: they may be talking to someone else.
CHANGE = re.compile(r"^(?:(?:ok|okay|oh|wait|sorry|vedant)\W+)*(?:no|not|nope|wait|actually|instead|i mean|i meant|wrong|the other|use|make it|change|also|and then|skip|go back)\b", re.I)
OVER = re.compile(r"^(?:that's all|thats all|be quiet|quiet|shut up|nothing)\W*$", re.I)  # and the conversation is over
RESET_PHRASES = re.compile(r"^(new (conversation|chat|topic)|start over|reset)\W*$", re.I)
TOOL_LABELS = {
    "open_website": "Opening the browser", "search_web": "Searching the web", "play_on_youtube": "Finding it on YouTube",
    "get_weather": "Checking the weather", "watch_screen": "Starting to watch the screen",
    "open_app": "Opening the app", "list_apps": "Checking your apps", "close_app": "Closing it",
    "find_files": "Searching your files", "list_folder": "Looking in the folder",
    "delete_files": "Preparing to delete", "look_at_screen": "Looking at your screen",
    "video_control": "Using the video",
    "click_on": "Finding where to click", "type_text": "Typing", "press_keys": "Pressing keys",
    "system_status": "Checking the laptop", "run_command": "Running a command",
    "run_project": "Starting your project",
    "set_reminder": "Setting a reminder", "daily_briefing": "Preparing your briefing",
    "run_routine": "Running routine", "list_routines": "Checking routines",
    "voice_id": "Setting up Voice ID", "save_routine": "Saving routine", "delete_routine": "Removing routine",
    "power": "Power", "rest": "Going quiet", "quit_vedant": "Shutting down Vedant", "remember": "Remembering",
    "browser_task": "Working in my browser", "ask_ai": "Asking the other AI",
    "send_message": "Getting the message ready", "open_vedant_browser": "Opening my browser",
    "desktop_task": "Working in the app", "show_me": "Showing you where",
    "look_through_camera": "Looking through the camera",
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


STARTED = time.monotonic()


def internet() -> bool:
    try:
        return bool(socket.getaddrinfo("generativelanguage.googleapis.com", 443))
    except OSError:
        return False


# Said while the user waits, so a slow answer doesn't sound like it's been ignored.
NUDGES = ((6, "Still on it."), (18, "This one's taking a bit longer."))


def same_line(text: str, line: str) -> bool:
    """Did they say the line they were asked to? Speech-to-text may get a few words wrong."""
    from rapidfuzz import fuzz

    clean = lambda t: " ".join(re.findall(r"[a-z0-9]+", t.lower().replace("'", "")))
    return fuzz.token_set_ratio(clean(text), clean(line)) >= 65 and fuzz.ratio(clean(text), clean(line)) >= 45


class Vedant:
    def __init__(self, settings):
        from .audio import Listener
        from .brain import Brain
        from .ducking import Ducker
        from .hud import HUD
        from .stage import Faces, Stage
        from .voice import Voice
        from .voiceid import VoiceID

        self.s = settings
        self.show_at_start = True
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
        ctx.confirm_master = self.confirm_master
        ctx.announce = self.announce
        self.ducker = Ducker(settings.get("other_sound_while_listening", 20), DATA / "ducked.json")
        self.stage = ctx.stage = Stage(self._stage_event)
        if not settings.get("full_screen", True):
            self.stage.broken = "switched off in config.json"
        panel = HUD(settings, on_text=lambda t: self._take("typed", t),
                       on_listen=self.listen_now, on_stop=self.stop_talking, on_quit=self.shutdown,
                       get_level=lambda: self.listener.level, on_mute=self.set_muted,
                       on_phone=lambda: self.open_phone_pairing(),
                       on_voice_mode=self.set_voice_mode, on_state=self.ducker.state, on_quit_ask=self.ask_to_quit,
                       on_screen=lambda: threading.Thread(target=self.stage.show, daemon=True).start())
        self.hud = Faces(panel, self.stage)
        ctx.status = self._status
        ctx.point = self._point
        ctx.mark = self.hud.mark
        ctx.later = lambda t: self.requests.put((self.source or "voice", t))
        from .audio import hearing

        self.transcriber = hearing(settings)
        self.listener = Listener(settings, self.transcriber, on_text=self.heard,
                                 on_state=self._ears, is_speaking=self.voice.speaking.is_set,
                                 on_barge_in=self.voice.stop)
        self.voiceid = VoiceID(DATA)
        self.listener.whose = self._whose
        self.listener.on_stranger = self._not_master
        self.listener.talk_voice, self.listener.on_talk, self.listener.on_talk_over = self._talk_voice, self._talked, self._talk_over
        self.listener.like, self.listener.soften, self.listener.is_stop = self.voiceid.closeness, self.voice.soften, self._said_stop
        self.listener.saying = lambda: self.voice.saying
        self.listener.own_sound = self.voice.just_played
        self.listener.on_mic = self.hud.set_status
        self.listener.may_cut_in = lambda: self._cancel_confirm is None and not self._learning
        self._last_me = self._asked_again = -99.0  # when Master Sun was last heard, and last asked to say it again
        self._learning = False
        self._phone_sound: queue.Queue | None = None  # voice messages that answer a serious question
        ctx.voiceid, ctx.learn_voice = self.voiceid, self.learn_voice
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
        ctx.rest = self.rest
        self._doubt = ("", "")  # (the last request, how unclear it was: see audio.doubt)
        self._did = False  # a tool ran during this request
        self._declined = False  # the user said no to something during this request
        self._answer = ""  # what the user said straight after Vedant's own question

    def _status(self, text: str):
        """A progress line on the HUD and the phone (tools report their steps here)."""
        self.hud.set_status(text)
        self.phone.set_status(None, text)

    def _point(self, x: int, y: int, label: str = ""):
        self.hud.point(x, y, label)
        time.sleep(0.3)  # let it get there before the button is pressed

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
        if STOP_NOW.match(text.strip()) and self.cancel_task():
            self.phone.add("you", text, "phone")
            self.phone.add("vedant", "Stopping…")
            return
        self._take("phone-speak" if speak else "phone", text)

    def _phone_voice(self, audio_path: str, speak: bool) -> str:
        """A voice message recorded on the phone: transcribe it here with the same ears
        (slang hotwords and all), then handle it like a typed phone request."""
        from faster_whisper import decode_audio

        audio = decode_audio(audio_path, sampling_rate=16000)
        text = self.transcriber.transcribe(audio).strip()
        if self._phone_sound is not None:
            self._phone_sound.put((text, audio))
            return text
        if text and self.voiceid.who(audio) == "other":
            self.phone.add("note", f"That didn't sound like {MASTER}, so I left it.")
            return text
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
            "lock": lambda: system.power("lock"),
            "sleep": lambda: f"Only {MASTER}'s voice can do that. Hold the microphone here and say: put the laptop to sleep.",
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
    def rest(self):
        """Go quiet until someone says "Hey Vedant" (just hearing the name isn't enough)."""
        self.listener.resting = True
        self.listener.close_talk()

    def _ears(self, state: str):
        if state == "listening":
            self.voice.warm()
        self.hud.set_state(state)

    def _go_idle(self):
        if self.listener.capturing:
            return  # it's listening to the next thing already
        self.hud.set_state("resting" if self.listener.resting else "open" if self.listener.in_talk else "idle")

    # ----- a conversation: "Hey Vedant" once, then just talk -----
    def _stay(self, source: str, seconds: float | None = None):
        """After an answer the master can go on for a while without the name. Only that voice, never anyone else's."""
        secs = float(self.s.get("conversation_seconds", 60) or 0)
        if source == "voice" and secs > 0 and self.voiceid.knows_owner and not (self.listener.resting or self.listener.muted):
            self.listener.stay_open(seconds or secs)

    def _talk_voice(self, audio, text) -> str:
        who = self.voiceid.clearly(audio)
        if who == "me":
            return ""
        if who == "short" and self.busy.is_set() and (text is None or STOP_NOW.match(text.strip())):
            return ""  # "stop" is too short to tell a voice by, and nobody should have to say it twice
        return who or "unknown"

    def _said_stop(self, heard: str, sound) -> bool:
        """"Stop" or "wait" while it's talking: one word is too short to know a voice by, so only a clearly different one is
        left alone."""
        if not STOP_NOW.match(heard.strip()) or self._cancel_confirm is not None or self.voiceid.who(sound) == "other":
            return False
        self.stop_talking()
        return True

    def _talk_over(self):
        if not self.busy.is_set():
            self._go_idle()

    def _talked(self, text: str):
        """Said in a conversation, without the name first."""
        said = text.strip()
        unclear = doubt(text, self.transcriber.sure) if text else ""
        working = ctx.guided and not STOP_NOW.match(said) and not CHANGE.match(said)
        if not said or unclear == "scrambled" or working:
            if working:
                self._status("Say \"Hey Vedant\" first to change what I'm doing.")
            if not self.busy.is_set():
                self._go_idle()
            return
        self._unnamed = text
        self.heard(text)

    def heard(self, text: str):
        self._doubt = (text, doubt(text, self.transcriber.sure) if text else "")
        if text and STOP_NOW.match(text.strip()) and self.cancel_task():
            self.voice.stop()
            self.hud.set_status("Stopping…")
            return
        if text:
            self._take("voice", text)
        else:
            self.hud.set_status("Didn't catch anything.")
            self._go_idle()

    def _take(self, source: str, text: str):
        """A new request, or, while Pilot works, a correction for it: "no, the other one"."""
        if self._cancel_confirm is None and not STOP_NOW.match(text.strip()) and ctx.tell(text):
            log.info("told the running task: %r", text)
            self.hud.show_user(text)
            self.phone.add("you", text, source)
            self._status("Got it…")
            return
        self.requests.put((source, text))

    def listen_now(self):
        self.listener.resting = False
        self.voice.stop()
        self.listener.request_capture()

    def stop_talking(self):
        self.voice.stop()
        self.cancel_task()

    def set_muted(self, muted: bool):
        self.listener.muted = muted
        if muted and self.listener.in_talk:
            self.listener.close_talk()
            self._talk_over()
        self.stage.tell("muted", on=muted)
        self.hud.set_status("Microphone muted. Type below, or unmute from the tray." if muted else "")

    def set_voice_mode(self, prefer_offline: bool):
        self.voice.prefer_offline = bool(prefer_offline)
        self.hud.set_status("Voice: fast local (Piper)" if prefer_offline else "Voice: online (Edge-TTS)")

    # ----- the full screen -----
    def _stage_event(self, m: dict):
        """Something was typed or pressed on Vedant's own screen."""
        ev = m.get("ev")
        if ev == "typed":
            self._take("typed", str(m.get("text", ""))[:2000])
        elif ev == "stop":
            self.stop_talking()
        elif ev == "mute":
            self.hud.post(self.hud._toggle_mute)
        elif ev in ("yes", "no"):
            self.hud.answered(ev == "yes")
        elif ev == "laptop":
            self.stage.mirror(bool(m.get("on")))
        elif ev in ("front", "tabs") and self.stage.front != self._panel_away:  # the small panel would only be in the way
            self._panel_away = self.stage.front
            self.hud.post(self.hud._hide if self._panel_away else self.hud._show)

    _panel_away = False
    _unnamed = ""  # the last request that came without "Hey Vedant", in a conversation
    _half: tuple = (0.0, [])  # the lines already said when learning the voice was stopped

    def _levels(self):
        """The petals move with the voice: the user's, or Vedant's own."""
        import math

        while self.listener.running.is_set():
            time.sleep(0.07)
            if self.stage.front and not self.stage.active:
                t = time.monotonic()
                self.stage.send("level", level=round(0.35 + 0.3 * math.sin(t * 9) * math.sin(t * 4.3), 2)
                                if self.voice.speaking.is_set() else round(self.listener.level, 2))

    # ----- whose voice is it -----
    LINES = ("Hey Vedant, what's the weather like today?", "Go ahead Vedant, that's exactly what I want.",
             "Open YouTube and play some music for me.", "Move my screenshots into a new folder.",
             "Yes Vedant, I am really sure, blue mountain.", "Remind me to call home at six thirty.",
             "Find my portfolio and open the first project.", "This is how I talk when I'm not in a hurry.")

    def _whose(self, audio, text, answer=False) -> str:
        """"" if this may go on, else why not. Only one voice gives orders here."""
        if not self.voiceid.knows_owner:
            return "" if text is None else "unknown"
        who, now = self.voiceid.who(audio), time.monotonic()
        self._was_answer = answer
        log.info("voice check: %s (%.2f, %.1f s of speech)", who, self.voiceid.last, self.voiceid.seconds)
        if text is None:  # only the name so far. Too little to rule anyone out by, so then the order has to settle it
            doubt = who == "other"
            if doubt and self.voiceid.ruled_out():
                return "other"
            if who == "me" and self.voiceid.seconds >= 0.8:
                self._last_me = now
            self._named, self._name_doubt = now, now if doubt else -99.0
            return "doubt" if doubt else ""
        named, self._named = now - self._named < 60 and not answer, -99.0
        doubt = now - self._name_doubt < 60
        if who == "me" and doubt and not self.voiceid.beyond_doubt():
            who = "unsure"
        if who == "other" and named and not self.voiceid.ruled_out():  # called by name: ask, don't just leave it
            who, doubt, self._name_doubt = "unsure", True, now
        if who == "me":
            self._name_doubt = -99.0
            if self.voiceid.seconds >= 0.8:  # one word is no reason to trust the next one
                self._last_me = now
            return ""
        if who == "other":
            return "other"
        if STOP_NOW.match(text.strip()) or STOP_PHRASES.match(text.strip()):
            return ""  # stopping is never made difficult
        # A word or two is too little to tell anyone by. It only counts soon after a sentence that was clearly his.
        close = who == "short" or (who == "unsure" and self.voiceid.last >= 0.28)
        return "" if close and not doubt and now - self._last_me < (120 if answer else 30) else who

    _was_answer, _left = False, ""
    _named = _name_doubt = -99.0  # when it was last called by name, and when that didn't sound like the master

    def _not_master(self, why: str):
        now = time.monotonic()
        self._left = why  # confirm() says so when it asks again
        if why == "unknown":
            if not self._learning and not any(s == "learn" for s, _ in list(self.requests.queue)):
                self.requests.put(("learn", ""))
        elif why == "other":
            self.hud.set_status(f"That wasn't {MASTER}, so I left it.")
        elif why == "broken":
            self.hud.set_status("I can't check voices right now, so I'm not taking spoken orders. You can type.")
        elif now - self._asked_again > 20 and not self._was_answer and not self.busy.is_set():
            self._asked_again = now
            self.requests.put(("again", ""))
        else:
            self.hud.set_status(f"I wasn't sure that was you, {MASTER}. A longer sentence helps.")

    def _own_business(self, what: str):
        """Things Vedant starts itself: learn the voice, ask to hear it again, ask before quitting."""
        self.source = "voice"
        if what == "learn":
            if self.voiceid.knows_owner:
                return
            reply = self.learn_voice()
        elif what == "quit":
            from .tools.system import quit_vedant

            ctx.cancel.clear()
            reply = quit_vedant().replace("The user said no, staying online.", "Okay, I'm staying.")
        else:
            reply = f"I'm not sure that was you, {MASTER}. Say it again, a bit longer."
        self.hud.show_reply(reply)
        self.hud.set_state("speaking")
        self.voice.say(reply)
        if what == "again":
            self.listener.request_capture(callback=self._follow_up, start_timeout=8)

    def ask_to_quit(self):
        """Quit from the menu. Once it knows the master's voice, only that voice can end it."""
        if self.voiceid.knows_owner and self.listener.running.is_set():
            self.requests.put(("quit", ""))
        else:
            self.hud.post(self.hud.quit)

    def _next_sound(self, stop: threading.Event, seconds: float):
        """(words, sound) of the next thing said: into the laptop's microphone, or as a voice message from the phone."""
        if self._phone_sound is not None:
            end = time.monotonic() + 90
            while time.monotonic() < end and not stop.is_set():
                try:
                    return self._phone_sound.get(timeout=0.2)
                except queue.Empty:
                    continue
            return "", None
        heard: dict = {}
        req = self.listener.request_capture(callback=lambda t: heard.setdefault("t", t or ""), start_timeout=seconds,
                                            anyone=True, keep_sound=True)
        end = time.monotonic() + 30
        while not req.done.is_set() and not stop.is_set() and time.monotonic() < end:
            stop.wait(0.1)
        if not req.done.is_set():
            self.listener.cancel(req)
        return heard.get("t", ""), req.audio

    WORDS = ("river", "mountain", "garden", "window", "orange", "seven", "coffee", "banana", "winter", "purple", "elephant",
             "paper", "monkey", "silver", "music", "yellow")

    def confirm_master(self, question: str, detail: str = "", times: int = 2) -> bool:
        """For deleting, switching off, quitting and commands: only Master Sun's own voice can say yes, with a whole
        sentence. The second time has two random words in it, so a recording from before is no use."""
        import random

        phone = self.source.startswith("phone")
        if not self.voiceid.knows_owner:
            self.voice.say(f"I have to know your voice before I do that, {MASTER}. Say: learn my voice.")
            return False
        if not phone and (self.listener.muted or not self.listener.running.is_set()):
            self.voice.say("I only do that when I hear you say it. Turn my microphone on and ask me again.")
            return False
        stop = threading.Event()
        self._cancel_confirm = stop.set
        self._phone_sound = queue.Queue() if phone else None
        yes = False
        try:
            for n in range(times):
                words = random.SystemRandom().sample(self.WORDS, 2) if n else []
                line = f"Yes Vedant, I am really sure, {' '.join(words)}." if n else "Yes Vedant, this is Master Sun, go ahead."
                yes = self._hear_master(question, detail, line, words, n, times, stop)
                if not yes:
                    break
        finally:
            self._cancel_confirm = self._phone_sound = None
            self.hud.hide_confirm()
            self.phone.clear_confirm()
            self.hud.set_state("working")
        self._declined = self._declined or not yes
        log.info("master check %r -> %s", question, yes)
        return yes

    def _hear_master(self, question, detail, line, words, n, times, stop) -> bool:
        from rapidfuzz import fuzz

        step = f"Check {n + 1} of {times}. " if times > 1 else ""
        say = f"{step}Say: “{line}”"
        no = lambda v: stop.set() if not v else None  # a button can only stop it
        self.hud.ask_confirm(question, detail, no, voice=True, say=say)
        self.phone.ask_confirm(question, f"{detail}\n{say} (as a voice message)".strip(), no, voice=True)
        ask = f"{question} If you mean it, say: {line}" if n == 0 else f"Second check. Say: {line}"
        for turn in range(3):
            if stop.is_set():
                return False
            if self._phone_sound is None:
                self.voice.say(ask)
            elif turn:
                self.phone.add("note", ask)
            if stop.is_set():
                return False
            text, sound = self._next_sound(stop, 9)
            if stop.is_set() or (text and (STOP_NOW.match(text.strip()) or parse_yes_no(text) is False)):
                return False
            if not text or sound is None:
                ask = f"I didn't hear you. Say: {line}"
                continue
            who = self.voiceid.sure(sound)
            log.info("master check heard %r: %s (%.2f, %.1f s)", text, who, self.voiceid.last, self.voiceid.seconds)
            if who == "short" or parse_yes_no(text) is None:
                ask = f"I need the whole sentence. Say: {line}"
            elif who != "me":
                ask = f"I'm not sure that's you. Once more, close to the laptop: {line}"
            elif any(fuzz.partial_ratio(w, text.lower()) < 75 for w in words):
                ask = f"Those weren't the two words. Say: {line}"
            else:
                self._last_me = time.monotonic()
                return True
        self.voice.say(f"I couldn't be sure that was {MASTER}, so I'm leaving it.")
        return False

    def learn_voice(self) -> str:
        """Ask for a few short lines and learn the master's voice from them. Happens at the very first start; after
        that, only the voice it knows can have it learned again."""
        if self.source.startswith("phone"):
            return "I need to hear you on the laptop's microphone for that. Say \"learn my voice\" when you're there."
        if self.listener.muted or not self.listener.running.is_set():
            return "Turn my microphone on first, then ask me again."
        first = not self.voiceid.knows_owner
        if not first and not self.confirm_master("Learn your voice again?", "", 1):
            return "Okay, I'm keeping the voice I know."
        stop = threading.Event()
        self._cancel_confirm, self._learning = stop.set, True  # "stop" works here too
        wrong_line = False
        clips, of = list(self._half[1]) if time.monotonic() - self._half[0] < 900 else [], len(self.LINES)
        self._half, had = (0.0, []), len(clips)
        show = lambda on, line="", how="": self.stage.tell("learn", on=on, line=line, how=how, of=of, done=len(clips))
        try:
            threading.Thread(target=self._try_load_voiceid, daemon=True).start()  # downloads the models the first time
            hello = (f"Hello, {MASTER}. First I have to learn your voice, so I only ever listen to you. " if first else "Okay. ") \
                + ("Let's go on where we stopped. " if clips else "") + "Repeat after me: I say a short line, then you say the same line after the beep."
            show(True, "Say eight short lines, so I know your voice.", "Find a quiet spot. Nobody else should talk now.")
            self.voice.say(hello)
            for n, line in list(enumerate(self.LINES, 1))[had:]:
                if n == 2 and not clips:  # nobody there: don't go on talking to an empty room
                    return f"I didn't hear anything, {MASTER}. Say \"Hey Vedant\" when you're ready, and I'll learn your voice."
                for go in range(3):  # again if nothing was heard, or something else was
                    if stop.is_set():
                        break
                    self.hud.set_status(f"Line {n} of {of}. Say: {line}")
                    show(True, line, f"Line {n} of {of}. Say this after the beep:")
                    self.voice.say((f"That wasn't the line. Say: {line}" if go and wrong_line else f"Say: {line}" if n == 1 or go else line))
                    text, sound = self._next_sound(stop, 8)
                    wrong_line = bool(text) and not same_line(text, line)
                    log.info("line %d: %r%s", n, text, " (not the line)" if wrong_line else "")
                    if text and STOP_NOW.match(text.strip()):
                        stop.set()
                    if sound is not None and not stop.is_set() and not wrong_line and text and self.voiceid.enough(sound):
                        clips.append(sound)
                        break
                if stop.is_set():
                    break
            if stop.is_set():
                self._half = (time.monotonic(), clips)
                return "Okay, I stopped." + (" I'll keep the lines you said. Say \"Hey Vedant\" and we go on from there." if clips and first else "")
            self.hud.set_state("working")
            wrong = self.voiceid.learn(clips)
        except Exception as e:
            log.exception("couldn't learn the voice")
            return f"I couldn't learn your voice: {str(e)[:100]}."
        finally:
            self._cancel_confirm, self._learning = None, False
            show(False)
            self.hud.set_status("")
        if wrong:
            return f"That didn't work: {wrong}. Find a quiet spot and say \"Hey Vedant\" to try again."
        self._last_me = time.monotonic()
        self._stay("voice")
        return f"I know your voice now, {MASTER}. From now on I only listen to you. What can I do for you?"

    def _try_load_voiceid(self):
        try:
            self.voiceid.load()
        except Exception as e:
            log.info("voice ID isn't ready: %s", e)

    # ----- confirmation for risky actions -----
    def confirm(self, question: str, detail: str = "") -> bool:
        decided = threading.Event()
        result = {"v": False, "how": ""}
        req = None

        def decide(v: bool, how: str = "button"):
            if not decided.is_set():
                result.update(v=v, how=how)
                decided.set()

        self._cancel_confirm = lambda: decide(False, "stopped")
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
                    self._left = ""
                    req = self.listener.request_capture(callback=lambda t: heard.setdefault("t", t),
                                                        start_timeout=8, answer=True)
                    wait_until = time.monotonic() + 30
                    while not decided.is_set() and not req.done.is_set() and time.monotonic() < wait_until:
                        decided.wait(0.1)
                    if decided.is_set():
                        break
                    answer = parse_yes_no(heard.get("t", ""))
                    if answer is not None:
                        decide(answer, "voice")
                        break
                    # Didn't hear, or unclear: ask once more before treating it as a no.
                    again = ("I'm not sure that was you. Say it longer, like: yes Vedant, go ahead." if self._left
                             else "I didn't hear you. Yes or no?" if not heard.get("t")
                             else "Sorry, was that a yes or a no?")
        finally:
            self._cancel_confirm = None
            if req is not None:  # answered with a button: don't keep recording for this question
                self.listener.cancel(req)
        decide(False, "no answer")
        self._declined = self._declined or not result["v"]
        self.hud.hide_confirm()
        self.phone.clear_confirm()
        self.phone.set_status("working", "")
        self.hud.set_state("working")
        log.info("confirm %r -> %s (%s)", question, result["v"], result["how"])
        return result["v"]

    # ----- the worker -----
    def _on_tool(self, name, args):
        self._did = True
        label = TOOL_LABELS.get(name, name.replace("_", " ").capitalize()) + "…"
        self.hud.set_state("working")
        self.hud.set_status(label)
        self.phone.set_status("working", label)

    def _back_online(self) -> bool:
        """Wait a moment for the internet. Just after the laptop starts, the Wi-Fi isn't connected yet: "open my projects"
        failed 25 seconds after the start for that."""
        self._status("Waiting for the internet…")
        until = time.monotonic() + (20 if time.monotonic() - STARTED < 180 else 3)
        while not ctx.cancel.is_set():
            if internet():
                return True
            if time.monotonic() >= until:
                break
            time.sleep(0.5)
        return False

    def _nudge(self, done: threading.Event):
        """Say something short if the answer is taking a while."""
        began = time.monotonic()
        for after, line in NUDGES:
            if done.wait(max(0.0, after - (time.monotonic() - began))):
                return
            if self._cancel_confirm is None and not ctx.cancel.is_set():
                self.voice.say(line)

    def _handle(self, source: str, text: str):
        self.source = source
        if source in ("say", "speak"):  # "speak" = the HUD already shows other text
            if source == "say":
                self.hud.show_reply(text)
                self.phone.add("vedant", text)
            self.hud.set_state("speaking")
            self.voice.say(text)
            return
        if source in ("learn", "again", "quit"):
            return self._own_business(source)
        ctx.cancel.clear()  # a "stop" for the last request isn't meant for this one
        self.listener.resting = False  # talked to it: it's awake again
        unnamed = source == "voice" and text == self._unnamed
        self._unnamed = ""
        self._stay(source, 900)  # while it works: "stop", or the next thing
        self._declined = self._did = False
        aloud = source not in ("phone",)  # a phone request is answered on the phone only
        self.hud.show_user(text)
        self.hud.set_status("")
        self.phone.add("you", text, source)
        if STOP_PHRASES.match(text.strip()):
            self.voice.stop()
            if OVER.match(text.strip()):
                self.listener.close_talk()
            else:
                self._stay(source)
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
        answered = threading.Event()
        if aloud:
            threading.Thread(target=self._nudge, args=(answered,), daemon=True, name="nudge").start()
        try:
            # A short answer to Vedant's own question ("Sudarsun...") isn't half a sentence.
            scrap = source == "voice" and text != self._answer and fragment(text)
            unclear = self._doubt[1] if source == "voice" and text == self._doubt[0] else ""
            ask = lambda: self.brain.ask(text, on_tool=self._on_tool, source=source, scrap=scrap,
                                         unsure=unclear == "unsure", scrambled=unclear == "scrambled", unnamed=unnamed)
            try:
                reply = ask()
            except Exception as e:
                if not _is_network_error(e) or self._did or not self._back_online():
                    raise
                log.info("the internet is there now: asking again")
                reply = ask()
            error = False
        except Exception as e:
            log.exception("brain failed")
            reply, error = friendly_error(e), True
        finally:
            answered.set()
        self.hud.set_status("")
        self._stay(source)
        if not reply and unnamed:  # it wasn't said to Vedant
            log.info("that wasn't for me: %r", text)
            self.hud.show_user("")
            self.phone.set_status("idle", "")
            return
        self.hud.show_reply(reply)
        self.phone.add("vedant", reply)
        self.phone.set_status("idle", "")
        if not aloud:
            return
        if ctx.cancel.is_set() and not self._did:
            return  # they said stop: the best answer is silence
        if source == "voice" and not self._did and any(s == "voice" for s, _ in list(self.requests.queue)):
            return  # they've already said it again: answer that one, not this old one
        self.hud.set_state("error" if error else "speaking")
        self.voice.say(reply)
        self._stay(source)
        policy = self.s.follow_up
        # After a "no" the user often says what they meant instead, so listen for that too.
        if not error and source == "voice" and not self.listener.resting and not self.listener.capturing and (
                policy == "always" or (policy == "question" and (
                    reply.rstrip().endswith("?") or self._declined))):
            self.listener.request_capture(callback=self._follow_up, start_timeout=self.s.follow_up_seconds, answer=True)

    def _follow_up(self, text: str):
        if text:
            self._answer = text
            self.heard(text)
        else:
            self._go_idle()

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
                if self.listener.in_talk:
                    self._stay("voice")  # the time counts from the end of the answer
                if self.requests.empty():
                    self._go_idle()
                    self.phone.set_status("idle", "")

    # ----- start-up -----
    def _boot(self):
        from .tools.apps import INDEX
        from .tools.reminders import ReminderWatcher

        threading.Thread(target=lambda: self.transcriber.right_as_they_are([a.name for a in INDEX.build()]), daemon=True, name="app-index").start()
        try:
            threading.Thread(target=self.stage.start, daemon=True, name="stage-start").start()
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
        if self.voiceid.knows_owner:
            threading.Thread(target=self._try_load_voiceid, daemon=True, name="voice-id").start()
        ReminderWatcher(self.reminder_due).start()
        if self.s.phone_enabled:
            try:
                self.phone.start()
            except OSError as e:
                log.warning("phone link couldn't start on port %s: %s", self.s.phone_port, e)
        if self.show_at_start:
            self.stage.show()
        threading.Thread(target=self._levels, daemon=True, name="levels").start()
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
        elif self.voiceid.knows_owner or not self.listener.running.is_set():
            self.hud.show_reply(f"Hello, {MASTER}.")
            self.hud.set_status("Say “Hey Vedant”. I only listen to you.")
            self.requests.put(("speak", f"Hello, {MASTER}."))
        if self.listener.running.is_set() and not self.voiceid.knows_owner:
            if self.show_at_start:
                self.requests.put(("learn", ""))  # before anything else
            else:  # the laptop was just switched on, and maybe nobody's sitting there
                self.hud.set_status("Say “Hey Vedant” and I'll learn your voice first.")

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
        self.stage.close()
        self.listener.stop()
        self.ducker.close()  # put other apps' sound back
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
        if ctx.sleep_now.wait(check_every):  # told to sleep: let go, and only hold on again once it's been woken up
            ctx.sleep_now.clear()
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
            log.info("stay awake: off (told to sleep)")
            holding = None
            time.sleep(180)


def run_at_full_speed() -> None:
    """Windows slows down programs with no window in front, on battery most of all, and a busy game takes
    the rest. Hearing the user can't wait for that, so ask for full speed and go slightly ahead."""
    class Throttling(ctypes.Structure):
        _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong), ("StateMask", ctypes.c_ulong)]

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        me = ctypes.c_void_p(kernel32.GetCurrentProcess())
        off = Throttling(1, 1, 0)  # 1 = "slow this program down to save power": 0 = never
        kernel32.SetProcessInformation(me, 4, ctypes.byref(off), ctypes.sizeof(off))
        kernel32.SetPriorityClass(me, 0x8000)  # above normal
    except Exception as e:
        log.debug("couldn't ask for full speed: %s", e)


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

    def not_here(question, detail="", times=2):
        print(f"[{question} Only {MASTER}'s own voice can allow that, so not from here.]")
        return False

    ctx.confirm, ctx.confirm_master = ask_console, not_here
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
    p.add_argument("--quiet", action="store_true", help="start without opening the full screen (used when Windows starts)")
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
    run_at_full_speed()
    app = Vedant(settings)
    app.show_at_start = not args.quiet
    app.run()


if __name__ == "__main__":
    main()
