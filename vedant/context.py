"""Shared state the tools need: settings, the HUD, the voice, a confirm() hook.

main.py fills this in at start-up. Tests swap in fakes.
"""
from __future__ import annotations

import logging
import re
import threading
from contextlib import contextmanager
from typing import Callable

log = logging.getLogger("vedant")

# Only Master Sun's own voice can say yes to these, twice. No button, key, phone tap or setting can.
MASTER_ONLY = {"delete", "power", "quit"}
_ENDS = re.compile(r"\b(?:delet(?:e|es|ing)|remov(?:e|es|ing)|uninstall(?:ing)?|eras(?:e|es|ing)|format|empty|trash|recycle bin|factory reset|reset|"
                   r"shut ?down|power off|restart|reboot|sign out|log out|hibernate)\b", re.I)
_ENDS_COMMAND = re.compile(r"\b(?:remove-\w+|clear-\w+|format-\w+|stop-\w+|restart-\w+|uninstall\S*|rm|del|erase|rd|rmdir|ri|format|shutdown|taskkill|diskpart|cipher|logoff|reg delete|"
                           r"sc delete|git (?:reset|clean|push))\b|::delete|\.delete\(|-force\b", re.I)


class Context:
    def __init__(self):
        self.settings = None
        self.genai_client = None  # google.genai.Client
        self.gemini = None  # vedant.gemini.Gemini: the model chain, shared by the brain and tools
        self.say: Callable[[str], None] = lambda text: None
        self.status: Callable[[str], None] = lambda text: None  # short HUD line
        self.confirm: Callable[[str, str], bool] = lambda question, detail="": False
        # the same, but only the master's own voice counts: (question, detail, how many times)
        self.confirm_master: Callable[..., bool] = lambda question, detail="", times=2: False
        # say something on its own (not as a reply), e.g. when a screen watch spots its target
        self.announce: Callable[[str], None] = lambda text: None
        # set by "stop" / the stop hotkey / the phone's Stop button: long tasks (browser and
        # desktop agents) check it every step and stop
        self.cancel = threading.Event()
        self.quit: Callable[[], None] | None = None
        self.rest: Callable[[], None] | None = None  # go quiet until "Hey Vedant"
        self.point: Callable[..., None] = lambda x, y, label="": None  # show Pilot's own pointer there
        self.mark: Callable[..., None] = lambda box=None, label="", stay=0.0: None  # a ring around something
        # What the user says while Pilot works ("no, the other one") goes to Pilot, not in the queue.
        self.notes: list[str] = []
        self._guided = False
        self._notes_lock = threading.Lock()
        self.later: Callable[[str], None] = lambda text: None  # a request for after this task
        self.request = ""  # what the user just said, in their own words
        self.voiceid = None  # vedant.voiceid.VoiceID
        self.sleep_now = threading.Event()  # the laptop was told to sleep: stop keeping it awake
        self.stage = None  # vedant.stage.Stage: Vedant's own full screen
        self.learn_voice: Callable[[], str] | None = None  # asks for a few sentences and learns the voice

    @contextmanager
    def listening_in(self):
        """While this is open, tell() hands the user's words to the running task."""
        with self._notes_lock:
            self.notes, self._guided = [], True
        try:
            yield
        finally:
            with self._notes_lock:
                left, self.notes, self._guided = self.notes, [], False
            if not self.cancel.is_set():
                for text in left:  # said just as it finished: a request like any other
                    self.later(text)

    def tell(self, text: str) -> bool:
        """Give the running task something the user just said. False = no task is taking notes."""
        with self._notes_lock:
            if self._guided:
                self.notes.append(text)
            return self._guided

    @property
    def guided(self) -> bool:
        """A running task is taking notes."""
        return self._guided

    def take_notes(self) -> list[str]:
        with self._notes_lock:
            got, self.notes = self.notes, []
        return got

    @staticmethod
    def spoken_checks(kind: str, question: str, detail: str = "") -> int:
        """How many times the master has to say it out loud: 0 = an ordinary yes is enough."""
        # What's typed or sent may say "delete" without deleting anything; a button called that is another matter.
        said = re.sub(r'(?<!click )["“][^"”]*["”]|^Type: .*', "", question)
        if kind in MASTER_ONLY or _ENDS.search(said) or (kind == "commands" and _ENDS_COMMAND.search(detail)):
            return 2
        return 1 if kind in ("commands", "voice") else 0

    def needs_confirm(self, kind: str) -> bool:
        if self.settings is None:
            return True
        return bool(self.settings.get("confirm", {}).get(kind, True))

    def ask_permission(self, kind: str, question: str, detail: str = "") -> bool:
        """Ask before a risky action. Config can turn a kind off, except what only the master's voice may allow."""
        times = self.spoken_checks(kind, question, detail)
        if times:
            return self.confirm_master(question, detail, times)
        if not self.needs_confirm(kind):
            return True
        return self.confirm(question, detail)


ctx = Context()


YES_WORDS = {
    "yes", "yeah", "yep", "yup", "ya", "yah", "sure", "ok", "okay", "confirm", "confirmed",
    "affirmative", "correct", "proceed", "go", "absolutely", "definitely", "aight", "bet",
    "fine", "please",
}
NO_WORDS = {"no", "nope", "nah", "cancel", "stop", "don't", "dont", "negative", "wait", "abort"}
YES_PHRASES = ("do it", "go ahead", "go for it", "send it", "sounds good", "of course", "why not")


def parse_yes_no(text: str) -> bool | None:
    """True for yes, False for no, None if unclear. 'No' wins over 'yes'."""
    t = text.lower().replace(",", " ").replace(".", " ").replace("!", " ").replace("?", " ")
    words = set(t.split())
    if words & NO_WORDS or "never mind" in t or "not now" in t:
        return False
    if words & YES_WORDS or any(p in t for p in YES_PHRASES):
        return True
    return None
