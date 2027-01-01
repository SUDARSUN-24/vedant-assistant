"""Listening: always-on 'Hey Vedant' wake word, recording until you stop talking, and
local Whisper speech-to-text. Audio never leaves the laptop at this stage."""
from __future__ import annotations

import ctypes
import logging
import queue
import re
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import sounddevice as sd
from rapidfuzz import fuzz

from .master import MASTER

log = logging.getLogger("vedant.audio")

RATE = 16000
FRAME = 1280  # 80 ms, the chunk size openWakeWord expects

# Things Whisper "hears" in silence or noise. Treat these as nothing.
HALLUCINATIONS = {"", "you", "thank you", "thanks for watching", "thank you for watching",
                  "bye", "okay", ".", "uh", "um", "hmm", "so", "subtitles by the amara.org community"}


@dataclass
class CaptureRequest:
    start_timeout: float
    callback: Callable[[str], None]
    beep: bool = True
    keep_audio: bool = False  # after a wake word: keep what was said straight after it
    anyone: bool = False  # don't check the voice here: whoever asked for this checks it (or is learning it)
    talk: bool = False  # said in a conversation, without the name first
    answer: bool = False  # it answers a question of Vedant's, so it may be as short as "yes"
    own: int = 0  # so many samples at the start have Vedant's own voice in them: no use for telling who it is
    own_words: str = ""  # what it was saying then
    audio: np.ndarray | None = None  # what was recorded, for learning or checking the master's voice
    name_sound: list = field(default_factory=list)  # "Hey Vedant", said just before: more of the voice to go by
    keep_sound: bool = False
    preroll: list = field(default_factory=list)  # audio from just before (holds "Hey Vedant")
    done: threading.Event = field(default_factory=threading.Event)
    cancelled: threading.Event = field(default_factory=threading.Event)  # no longer needed


# The name, the ways Whisper writes it. Measured 2026-11-30 on 8 synthetic voices (US, UK,
# Indian, Thai English): "Vedant", "Vedank", "Vadant", "Bedant", "Vidhant", and "Hey Vedant"
# run together or split wrong: "Haverdant", "Hevedant", "He-va-dant", "Haver Daunt", "the Daunt".
_NAME_WORD = re.compile(r"^(v|b|w)[eiya]{1,2}d+h?(a|aa|u|au)n+(t|th|k|d)?a?$")
_JOINED = re.compile(r"^h[aey]{1,2}(ve|va|ver|vi|v)r?d(a|aa|au)u?n+(t|th|k|d)?$")
_GREETED = re.compile(r"^(?:okay|ok|hello|hey|hi|yo)(?=[vb])")  # "Okayvedant" in one word
_SPLIT_HEAD = re.compile(r"^h[aey]{1,2}(ve|va|ver|vi)r?$")
_SPLIT_TAIL = re.compile(r"^d(a|aa|au)u?n+(t|th|k)?$")
_GREETINGS = {"hey", "hi", "hello", "ok", "okay", "yo", "oi"}
# Just the end of the name ("Hey the Daunt", "The Daunt"): only after one of these, or first.
_TAIL_AFTER = {"the", "a", "da", "de", "he", "hey", "ve", "va", "ok", "okay", "yo", "hi"}
# Words Whisper should expect: the name, slang, and apps people name a lot.
HOTWORDS = ("Vedant, lowkey, no cap, fr, ngl, bussin, rizz, mid, bet, sus, slay, vibe, "
            "bro, lofi, YouTube, Spotify, Discord, VS Code, Valorant")
MOST_HINTS = 520  # characters. Whisper reads about 220 word pieces of hints and silently drops the rest: with 40 old
# folder names in the list, the user's own sites were cut off. A shorter list is quicker too (2.3 s instead of 3.0).
MIC_GONE = 4.0  # seconds without any sound data, not even silence
MIN_SPEECH = 0.3  # seconds; shorter blips before a pause don't count as a request
# After a pause in the middle of a sentence ("So, it is..."), wait this long for the rest.
PAUSE_GRACE = 1.5
EARLY = 0.32  # seconds of quiet after which it starts working out the words
# Whisper's own certainty (average log-probability). In testing, clear and noisy speech it got
# right scored -0.48 or better. In real talk, "Go to sleep" was right at -0.56, and unclear
# sound became "Highkey" at -0.65 and "Peakhouse, S.S.S.S" at -1.45. "Make this video fullscreen"
# was right at -0.59; "Open YouTube" became "Or YouTube" at -0.82; people talking nearby became a
# list of names at -0.99.
UNSURE = -0.65
SCRAMBLED = -0.95
# A verb on its own ("Open") needs the rest of the sentence.
_NEEDS_MORE = {"open", "search", "find", "tell", "show", "message", "send", "remind", "run", "launch",
               "click", "type", "close", "delete", "move", "start", "call", "turn", "set"}
_DANGLING = {"and", "or", "but", "because", "the", "a", "an", "my", "with", "of", "if", "um", "uh"}
_COMMANDS = {"open", "close", "play", "pause", "stop", "search", "find", "show", "tell", "run", "start",
             "launch", "turn", "set", "remind", "message", "send", "call", "delete", "move", "scroll",
             "click", "type", "what", "who", "when", "where", "why", "how", "yes", "no", "yeah", "nah"}


def _words(text: str) -> list[re.Match]:
    return list(re.finditer(r"[A-Za-z]+(?:-[A-Za-z]+)*", text))


def _name_at(words: list[re.Match], i: int) -> int | None:
    """If the name starts at words[i], the character position where it ends."""
    w = words[i].group().lower().replace("-", "")
    if _NAME_WORD.match(w) or _JOINED.match(w) or _NAME_WORD.match(_GREETED.sub("", w)):
        return words[i].end()
    if i + 1 < len(words) and _SPLIT_HEAD.match(w) \
            and _SPLIT_TAIL.match(words[i + 1].group().lower().replace("-", "")):
        return words[i + 1].end()
    if _SPLIT_TAIL.match(w) and w.endswith(("t", "th")) \
            and (i == 0 or words[i - 1].group().lower() in _TAIL_AFTER):
        return words[i].end()
    return None


def find_name(text: str) -> int | None:
    """Where the last mention of the name ends in the text, or None if it isn't there."""
    words, end = _words(text), None
    for i in range(len(words)):
        end = _name_at(words, i) or end
    return end


def has_name(text: str) -> bool:
    return find_name(text) is not None


_WAS = re.compile(r"^(?:was|wars|watts|what)(?= (?:on|in) (?:the|my|this|that)\b| (?:the|my) (?:colou?r|name|time|weather|date|score|price|"
                  r"size|meaning|difference|latest|best|battery|temperature|title|problem|error|matter|plan|point)\b| (?:up|happening|"
                  r"going on|wrong|new|next|that|this|playing|open|running)\b)", re.I)
_BEFORE = re.compile(r"\b(?:yesterday|earlier|before|ago|last (?:night|week|time|year|month)|then|back then|good|bad|right|ok|okay|it)\b", re.I)


def whats(text: str) -> str:
    """"Was on the screen" -> "What's on the screen": said quickly, "what's" is often heard as "was"."""
    if len(text.split()) < 2 or _BEFORE.search(text) or not _WAS.match(text):
        return text
    return _WAS.sub("What's", text)


_ON_YOUTUBE = re.compile(r"\b(on|in|open) (?:v ?2|1?u2|you ?too?|v to|you two)(?=\W*$)", re.I)
_PLAY = re.compile(r"^(?:lay|slay|pray|clay|slave)[\s,]+(?=.+\b(?:on|in) (?:youtube|spotify)\b)|^play(?!(?:lists?|ing|er|ers|ful|ed|s|back|time|ground|station|book|off|offs|house)\b)(?=[a-z]{4,}.*\bon (?:youtube|spotify)\b)", re.I)


# "Hey Vedant, close the video" said in one go: "Closed the video".
_DONE = re.compile(r"^(play|close|open|pause|show|search|scroll|start|click|mute)e?d (?=\w)(?!captions?\b)", re.I)
_CLAUDE = re.compile(r"^((?:open|ask|tell) )(?:the )?(?:claw|clod|clock|clawed|klaud|clot)(?= (?:and |to )?(?:write|ask|tell|type|paste|make|give|to|if|what|how|for)\b)", re.I)


def sounds_like(text: str) -> str:
    """Slips that came back again and again right after the name: "Lay Blinding Lights on YouTube", "Playbending Lights
    On V2", "Close the V2"."""
    text = _CLAUDE.sub(r"\1Claude", text)
    text = re.sub(r"\bto night\b", "tonight", re.sub(r"^loki\b(?=,? (?:i|this|that|it|we|you|kinda)\b)", "Lowkey", text, flags=re.I), flags=re.I)
    text = _ON_YOUTUBE.sub(r"\1 YouTube", text)
    text = re.sub(r"^((?:close|pause|stop|like|mute) the) v ?2(?=\W*$)", r"\1 video", text, flags=re.I)
    return _PLAY.sub("Play ", text)


def _tidy(rest: str) -> str:
    rest = re.sub(r"^(?:['’]s\b)?[\s,.!?;:\-]*", "", rest).strip()
    if len(re.sub(r"\W", "", rest)) < 2:
        return ""
    return whats(sounds_like(rest[:1].upper() + rest[1:]))


# "Hey Vedant" when it's the start of a follow-up, as the bigger model once wrote it.
_HEARD_AS = re.compile(r"^(?:have (?:it|a) done|here we done|he?a?[vm]e?r?[- ]?(?:d[aeo]n|don[et]?|dunk)|h[ae]medon|hevedon|ember don)\s*[,.!]\s*(?=\w)", re.I)


def strip_wake(text: str) -> str:
    """'Hey Vedant, open Spotify' -> 'Open Spotify'; 'Hey Vedant.' -> ''. The name only counts
    at the start (after an optional 'hey')."""
    words = _words(text)
    start = 1 if words and words[0].group().lower() in _GREETINGS else 0
    end = _name_at(words, start) if start < len(words) else None
    if end is None:
        out = _HEARD_AS.sub("", text.strip())
        return whats(sounds_like(out[:1].upper() + out[1:]))
    return _tidy(text[end:])


def after_wake(text: str) -> str:
    """Keep only what was said after the last 'Vedant': 'how are you Vedant, open my resume'
    -> 'Open my resume'. Without the name in it, just tidy the start."""
    end = find_name(text)
    return strip_wake(text) if end is None else _tidy(text[end:])


def called(text: str) -> bool:
    """True when someone is calling it ("Hey Vedant", "Vedant, wake up"), not just mentioning the
    name. While it's resting, only this wakes it."""
    words = _words(text)
    for i in range(len(words)):
        if _name_at(words, i) is None:
            continue
        w = words[i].group().lower().replace("-", "")
        if _JOINED.match(w) or _SPLIT_HEAD.match(w) or _GREETED.match(w):  # "Haverdant" = "Hey Vedant" run together
            return True
        before = [m.group().lower() for m in words[max(0, i - 2):i]]
        if before and (before[-1] in _GREETINGS or (before[0] in _GREETINGS and before[-1] in _TAIL_AFTER)):
            return True  # "Hey Vedant", or heard as "Hey the Daunt"
        if re.search(r"\bwake up\b", text, re.I):
            return True
    return False


# "Vedant is a guy", "Vedant said": talking about it. "Vedant, is it raining" isn't.
_ABOUT = re.compile(r"\s*(?:['’]s\b|is\b(?! (?:it|there|my|the|this|that)\b)|(?:was|has|does|did|said|says|and|or|"
                    r"which|who|makes|works)\b)", re.I)


def addressed(text: str) -> bool:
    """True when someone is talking to it: "Hey Vedant", or a sentence that starts with the name
    ("Vedant, open Chrome"). "My name is Vedant" and "This is Vedant" used to wake it, and then it
    recorded whatever was said in the room."""
    if called(text):
        return True
    for part in re.split(r"[.!?]+", text):
        words = _words(part)
        if not words:
            continue
        first = 1 if words[0].group().lower() in _TAIL_AFTER and len(words) > 1 else 0
        end = _name_at(words, first) or (_name_at(words, 0) if first else None)
        if end is not None and not _ABOUT.match(part[end:]):
            return True
        # "What's the time, Vedant?"
        if words[0].group().lower() in _COMMANDS and re.search(r",\s*[\w-]+(?:\s[\w-]+)?\s*$", part) \
                and any(_name_at(words, i) for i in range(max(0, len(words) - 2), len(words))):
            return True
    return False


# "Can you?" is the start of a request, whatever punctuation Whisper puts after it.
OPENER = re.compile(r"(?:(?:hey|ok|okay|so|now|and|please|vedant) )*(?:(?:can|could|would|will) you(?: (?:please|just|also))?|"
                    r"i (?:want|need|would like|'d like)(?: you)? to|i want you|let's)")


def unfinished(text: str) -> bool:
    """True when it sounds like the user paused in the middle of a sentence."""
    t = text.strip()
    words = re.findall(r"[\w']+", t.lower())
    if words and OPENER.fullmatch(" ".join(words)):
        return True
    if not words or t.endswith("?"):
        return False
    if len(words) == 1 and words[0] in _NEEDS_MORE:
        return True
    return bool(re.search(r"(\.\.\.|…|,|-)$", t)) or words[-1] in _DANGLING


def fragment(text: str) -> bool:
    """True for a scrap with nothing to act on ("So, it is..."): better to ask than to guess."""
    words = re.findall(r"[\w']+", text.lower())
    return (unfinished(text) and len(words) <= 5
            and (words[-1] in _DANGLING or words[0] not in _COMMANDS or len(words) == 1))


_REPEATS = {"no", "yes", "yeah", "nah", "stop", "ha", "haha", "very", "go"}


def noise(text: str, sure: float) -> bool:
    """What Whisper writes for talk it can't follow: one word over and over ("Manu, Manu, Manu"),
    or a list of names, often the user's own project names from the hint list."""
    words = re.findall(r"[\w']+", text.lower())
    run = best = 1
    for a, b in zip(words, words[1:]):
        run = run + 1 if a == b and a not in _REPEATS else 1
        best = max(best, run)
    if best >= 4:
        return True
    chunks = [c.split() for c in re.split(r"[,.]", text) if c.strip()]
    return (sure < -0.5 and len(chunks) >= 5 and all(len(c) <= 3 for c in chunks)
            and not any(w in _COMMANDS for w in words))


def doubt(text: str, sure: float) -> str:
    """"scrambled" = ask to repeat, "unsure" = warn the AI, "" = heard fine. Whisper is told to
    expect slang, so on unclear sound it can answer with a word from that list."""
    alone = text.lower().strip(" .,!?…-")
    slang = {w.strip().lower() for w in HOTWORDS.split(",")[1:]} | {"highkey"}
    if sure < SCRAMBLED or (sure < -0.4 and alone in slang) or noise(text, sure):
        return "scrambled"
    return "unsure" if sure < UNSURE else ""


_NOT_NAMES = re.compile(r"\b(?:backups?|refs?|logs?|temp|tmp|old|copy|test|tests|new folder|archive|assets|handover)\b", re.I)


def build_hotwords(settings) -> str:
    """The user's own words first (names, sites, projects used lately), as many as fit, with the slang and apps."""
    from .tools.apps import chrome_profiles

    words = [w.strip() for w in HOTWORDS.split(",")]
    words += ["Claude", "ChatGPT", "GitHub", "Netlify", "Vercel", "portfolio"]
    words += [MASTER, "Sudarsun", "Purshottam"] + list(settings.get("extra_hotwords", []) or [])
    words += [re.sub(r"\s*\(.*?\)", "", n) for n in (settings.get("my_sites", {}) or {})]
    projects = []
    for folder in settings.get("project_folders", ["C:/Projects"]):
        try:
            projects += [(d.stat().st_mtime, d.name) for d in Path(folder).iterdir()
                         if d.is_dir() and not d.name.startswith((".", "_"))]
        except OSError:
            continue
    names = [re.sub(r"[-_]+", " ", n).title() for _, n in sorted(projects, reverse=True)]
    words += [n for n in names if not _NOT_NAMES.search(n)]
    words += list(chrome_profiles()[0].values())[:10]  # "open Chrome with the Sudarsun one"
    out, seen = [], set()
    for w in words:
        key = re.sub(r"\W", "", w.lower())
        if key and key not in seen and len(", ".join([*out, w])) <= MOST_HINTS:
            seen.add(key)
            out.append(w)
    return ", ".join(out)


SPEECH_ON = 0.5   # voice-detector probability that counts as talking
SPEECH_OFF = 0.35  # below this counts as a pause


# Wake word: there's no ready-made "Hey Vedant" model, so a small Whisper model listens for the
# name, but only while someone is talking (the voice detector decides), so a quiet room costs
# nothing. base.en measured 2026-11-30: 27/28 wake phrases, 0/64 everyday sentences and 0/20
# noise clips woke it, ~0.7 s per check on 4 threads (tiny.en: 0.3 s but missed 5/28).
WAKE_PAUSE = 0.32  # seconds of quiet that end a phrase: check it now
# In a conversation: compare the voice after this much more speech, going by the last few seconds of it.
TALK_EVERY, TALK_LOOK, TALK_GAP = 1.0, 2.4, 0.9
def without_own(heard: str, own: str) -> str:
    """What the master said, without the words of Vedant's own that were caught just before: "websites, YouTube and PDFs
    on my own. What time is it?" -> "What time is it?"."""
    said, mine = _words(heard), [w.group().lower() for w in _words(own)]
    same = lambda a, b: a == b or (min(len(a), len(b)) >= 4 and fuzz.ratio(a, b) >= 75)
    most = 0
    for begin in range(len(mine)):
        i, j = 0, begin
        while i < len(said):
            hit = next((n for n in (0, 1) if j + n < len(mine) and same(said[i].group().lower(), mine[j + n])), None)
            if hit is None or (hit and not i):
                break
            i, j = i + 1, j + hit + 1
        most = max(most, i)
    if most < 3:  # one or two may be a coincidence
        return heard
    rest = heard[said[most].start():] if most < len(said) else ""
    return rest[:1].upper() + rest[1:]


def beyond_own(heard: str, own: str) -> str:
    """The words in there that Vedant isn't saying itself."""
    mine = {w.group().lower() for w in _words(own)}
    new = lambda w: w not in mine and (w in _ONE_WORD or not any(fuzz.ratio(w, m) >= 70 for m in mine))  # "stop" isn't "step"
    return " ".join(w.group() for w in _words(heard) if new(w.group().lower()))


# While Vedant itself talks. Windows takes most of its own voice out of the microphone, but not all of it. So when what's
# left sounds a bit like the master, it lowers its voice, and only then looks properly. Measured 30 Dec 2026 on 24 real
# people with its voice 10 dB under theirs: known 75 to 79 times in 100 this way, 13 without lowering it. Its own voice
# alone was never taken for a master's in 5,775 looks, and passed MAYBE in fewer than 1 in 100.
MAYBE = 0.22
OVER_LOOK, OVER_EVERY, OVER_LAG, OVER_GIVE_UP = 1.6, 0.4, 0.24, 2.8  # seconds
# It heard "stop", but the voice didn't sound like the master's. With its own voice in there that's wrong about 1 time in 5
# (measured 30 Dec 2026), so it talks quietly for this long: said again, the voice can be heard properly.
HUSH = 2.4
WAKE_EVERY = 1.6  # while someone keeps talking, check again after this much more speech
WAKE_OVERLAP = 1.0  # each check re-hears this much of the previous one, so the name isn't cut
WAKE_MIN_WINDOW = 2.0  # a check hears at least this much (when there is that much)
WAKE_MAX_PHRASE = 20.0  # longer talk (TV, a call) keeps only the last few seconds


def workstation_locked() -> bool:
    """True while Windows is on the lock screen (so ambient audio doesn't wake Vedant)."""
    try:
        user32 = ctypes.windll.user32
        h = user32.OpenInputDesktop(0, False, 0x0001)
        if not h:
            return True
        user32.CloseDesktop(h)
        return False
    except Exception:
        return False


# Whisper always works through 30 seconds of sound, even for a 3-second sentence. Giving it only what
# was said (plus a little room) took "small" from 3.0 s to 0.8 s with the same accuracy (98.9% on 60
# noisy phrases, 28 Dec 2026). Too little room makes it repeat a word until it runs out, so there's a
# least length, a limit on how much it may write, and a full second try if it still repeats.
SHORTEST = {"small": 8.0, "wake": 10.0}  # seconds
ROOM = 2.5  # seconds after the last sound


def load_whisper(name: str, threads: int, shortest: float):
    """A Whisper model that only works through the part of the window with sound in it.
    model.shortest = None turns that off."""
    from faster_whisper import WhisperModel

    try:  # already downloaded: start without touching the internet
        model = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=threads, local_files_only=True)
    except Exception:
        log.info("downloading Whisper %s once (150-500 MB)", name)
        model = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=threads)
    whole = model.encode

    def encode(features):
        if model.shortest is None or features.ndim != 2:
            return whole(features)
        used = np.flatnonzero(np.any(features != 0, axis=0))  # the rest is padding
        n = max(int(model.shortest * 100), (int(used[-1]) + 1 if used.size else 0) + int(ROOM * 100))
        return whole(np.ascontiguousarray(features[:, :min(n + n % 2, features.shape[1])]))

    model.encode, model.shortest = encode, shortest
    return model


def repeating(text: str) -> bool:
    """"Open Open Open Open Open": Whisper got stuck."""
    words = re.findall(r"[\w']+", text.lower())
    if len(words) < 8:
        return False
    return len(set(words)) <= len(words) / 4 or bool(re.search(r"\b(.{2,40}?)(?:\W+\1\b){4,}", " ".join(words)))


def most_words(audio: np.ndarray) -> int:
    """The most Whisper may write for this much sound (in its own word pieces). Fast talk is about 6
    a second; without a limit, a stuck model writes 200 of them, up to six times over."""
    return int(min(200, 24 + 9 * audio.size / RATE))


# Parakeet's certainty is on another scale: of 379 sentences (30 Dec 2026) the ones it got right were at -0.02, 98 in
# 100 above -0.35, and noise at -1.0 or lower. Times this, UNSURE and SCRAMBLED mean the same for both.
FAST_SCALE = 2.0
_ONE_WORD = {"yes", "no", "yeah", "nah", "yep", "nope", "stop", "wait", "next", "pause", "play", "okay", "sure", "cancel", "enough", "resume", "mute"}


class Transcriber:
    """Sound to words. With fast (a folder for the model) it's Parakeet, for English; otherwise, or if that can't be
    used, Whisper."""

    def __init__(self, model_name: str = "small", language: str | None = "en", threads: int = 8,
                 hotwords: str | None = None, beam_size: int = 2, fast: Path | None = None):
        self.model_name, self.language, self.threads = model_name, language, threads
        self.hotwords = hotwords or HOTWORDS
        self._fast = self._names = None
        if fast is not None and language == "en":
            from .names import Names
            from .parakeet import Parakeet

            words = [w.strip() for w in self.hotwords.split(",")]
            words = [w for w in words if w[:1].isupper()]
            self._fast = Parakeet(fast, threads, ["Hey Vedant", "Yes Vedant", *words])
            self._names = Names(words)
        self.beam_size = max(1, int(beam_size))
        self.sure = 0.0  # how certain it was of the last thing it heard (0 = very, -1 = guessing)
        self._model = None
        self._lock = threading.RLock()

    def right_as_they_are(self, names: list[str]) -> None:
        """Other names that can be asked for (installed apps): never turned into one of the known ones."""
        if self._names is not None:
            self._names.fine |= {re.sub(r"\W", "", n.lower()) for n in names}

    @property
    def ears(self) -> str:
        return "Parakeet" if self._fast is not None else f"Whisper {self.model_name}"

    def _no_fast(self, why: Exception) -> None:
        log.warning("Parakeet can't be used (%s), so Whisper does the hearing", why)
        self._fast = None

    def load(self):
        with self._lock:
            if self._fast is not None:
                try:
                    return self._fast.load()
                except Exception as e:
                    self._no_fast(e)
            if self._model is None:
                log.info("loading Whisper %s", self.model_name)
                self._model = load_whisper(self.model_name, self.threads, SHORTEST["small"])
            return self._model

    def transcribe(self, audio: np.ndarray, named: bool = False) -> str:
        """audio: int16 or float32 mono at 16 kHz. named: it starts with "Hey Vedant" (the wake word was just heard),
        so Whisper is told those words. Left to guess, it wrote "Have it done, close the V2" and "Hevedon", and then
        got the next words wrong as well: 15.7% of words wrong on 30 quick phrases, 9.7% when told (28 Dec 2026)."""
        if audio.dtype == np.int16:
            audio = audio.astype(np.float32) / 32768.0
        if self._fast is not None:
            try:
                return self._quickly(audio, named)
            except Exception as e:
                self._no_fast(e)
        with self._lock:
            model = self.load()
            text, sure, stuck = self._hear(model, audio, temperature=0.0, named=named)
            if stuck or sure < -1.0:  # rare: have it listen again, the slow and thorough way
                log.info("listening to that again: %r", text[:60])
                short, model.shortest = model.shortest, None
                try:
                    text, sure, stuck = self._hear(model, audio, temperature=[0.0, 0.2, 0.4])
                finally:
                    model.shortest = short
                if stuck:
                    text, sure = "", 0.0
            self.sure = sure
        if text.lower().strip(" .!?,") in HALLUCINATIONS:
            return ""
        return text

    def _quickly(self, audio: np.ndarray, named: bool) -> str:
        with self._lock:
            text, sure = self._fast.hear(audio, named)
            self.sure = sure * FAST_SCALE
        if text.lower().strip(" .!?,") in _ONE_WORD and self.sure > 2 * SCRAMBLED:
            self.sure = max(self.sure, -0.3)  # one short word never scores high, right or wrong
        if named and self.sure < 2 * SCRAMBLED:  # only the name was said, and it made something up to go after it
            text, self.sure = "", 0.0
        if text.lower().strip(" .!?,") in HALLUCINATIONS:
            return ""
        return self._names.fix(_DONE.sub(r"\1 ", text) if named else text)

    def _hear(self, model, audio: np.ndarray, temperature, named: bool = False) -> tuple[str, float, bool]:
        """(the words, how sure it is, whether it got stuck repeating)."""
        hint = {"prefix": "Hey Vedant,", "initial_prompt": self.hotwords} if named else {"hotwords": self.hotwords}
        segments, _info = model.transcribe(
            audio, language=self.language, beam_size=self.beam_size, vad_filter=True, temperature=temperature,
            condition_on_previous_text=False, max_new_tokens=most_words(audio), **hint,
        )
        kept = [s for s in segments if s.no_speech_prob < 0.7]
        text = " ".join(s.text.strip() for s in kept).strip()
        sure = min((float(getattr(s, "avg_logprob", 0.0)) for s in kept), default=0.0)
        return text, sure, repeating(text)


def hearing(settings) -> Transcriber:
    """The speech-to-text chosen in the settings, told the user's own words."""
    from .settings import DATA

    return Transcriber(settings.whisper_model, settings.whisper_language, settings.whisper_threads, build_hotwords(settings),
                       beam_size=settings.get("whisper_beam_size", 2),
                       fast=DATA / "voices" / "parakeet" if settings.get("hearing", "parakeet") == "parakeet" else None)


# What the wake model believes was said just before. With only the word "Vedant" as a hint it left the
# name out of "Vedant, what's the time?" and caught 29 of 40 calls; with this it caught 40, and none of
# 100 everyday sentences. Real sound-alikes ("verdant") can still fool it (8 voices, 28 Dec 2026).
WAKE_SCENE = "People are talking. We don't know yet. Someone says: Vedant, open Chrome. Hey Vedant, stop."
HISS = 0.0005  # far too quiet to hear. In perfect silence, which noise-cancelling mics make, it gets stuck


class WakeSpotter:
    """Hears the name in a short clip with a small, fast English Whisper model."""

    def __init__(self, model_name: str = "base.en", threads: int = 4):
        self.model_name, self.threads = model_name, threads
        self._model = None

    def load(self):
        if self._model is None:
            self._model = load_whisper(self.model_name, self.threads, SHORTEST["wake"])
        return self._model

    def hear(self, audio: np.ndarray) -> str:
        if audio.dtype == np.int16:
            audio = audio.astype(np.float32) / 32768.0
        audio = audio + np.random.default_rng(0).standard_normal(audio.size).astype(np.float32) * HISS
        model = self.load()
        text = self._read(model, audio)
        if repeating(text):  # stuck on one word: listen again with the whole window
            short, model.shortest = model.shortest, None
            try:
                text = self._read(model, audio)
            finally:
                model.shortest = short
        return text

    def _read(self, model, audio: np.ndarray) -> str:
        segments, _ = model.transcribe(
            audio, language="en", beam_size=1, vad_filter=False, condition_on_previous_text=False,
            initial_prompt=WAKE_SCENE, without_timestamps=True, temperature=0.0,
            max_new_tokens=most_words(audio))
        return " ".join(s.text for s in segments if s.no_speech_prob < 0.6).strip()

    def heard_name(self, audio: np.ndarray) -> tuple[bool, str]:
        text = self.hear(audio)
        return has_name(text), text


class Listener:
    """Owns the microphone. Runs on its own thread.

    on_wake(): called when 'Hey Vedant' is heard (before recording starts).
    on_text(text): called with what was said after the wake word or hotkey.
    """

    def __init__(self, settings, transcriber: Transcriber, on_text, on_wake=None,
                 on_state=None, is_speaking=None, on_barge_in=None):
        self.s = settings
        self.stt = transcriber
        self.on_text = on_text
        self.on_wake = on_wake or (lambda: None)
        self.on_state = on_state or (lambda state: None)
        self.is_speaking = is_speaking or (lambda: False)
        self.on_barge_in = on_barge_in or (lambda: None)
        self.muted = False
        self.resting = False  # told to go to sleep: only "Hey Vedant" wakes it, not just the name
        self.wake_enabled = True
        # (sound, words or None for just the name, is it an answer) -> "" if it may go on, else why not
        self.whose = None
        self.on_stranger = lambda text: None
        # In a conversation the name isn't needed: until open_until, what the master's voice says is taken as it is.
        self.open_until = 0.0
        self.talk_voice = None  # (sound, words or None so far) -> "" if it's clearly the master, else why not
        self.on_talk = on_text
        self.on_talk_over = lambda: None
        self._talk: list[np.ndarray] | None = None  # what's being said, not known yet whether it's the master
        self._talk_lead: deque[np.ndarray] = deque(maxlen=6)
        self._talk_quiet = self._talk_seen = self._talk_hold = 0
        self._talk_own = 0  # so many samples of it were said while Vedant was still talking
        # Talking over Vedant: how much a sound is like the master (or None), whether that's fine right now, a way to
        # make Vedant talk quietly for a moment, and whether these words mean "stop".
        self.like: Callable | None = None
        self.may_cut_in: Callable[[], bool] = lambda: True
        self.soften: Callable[[bool], None] = lambda on: None
        self.is_stop: Callable[[str, np.ndarray], bool] = lambda text, sound: False
        self.saying: Callable[[], str] = lambda: ""  # Vedant's own words right now
        self.own_sound: Callable[[float, float], np.ndarray | None] = lambda seconds, ago: None  # what it just played
        self._over: deque[tuple[np.ndarray, bool]] = deque(maxlen=int(8 / (FRAME / RATE)))  # (sound, a voice in it)
        self._over_n = self._over_wait = 0  # steps since the last look; how long not to try again
        self._soft = -1  # steps since it lowered its voice, or -1
        self.stopword = None  # hears "stop" through Vedant's own voice (stopword.StopWord)
        self._stop_wait = self._hush = 0  # steps: how long not to look again; how long it still talks quietly
        self._mine = ""  # what Vedant said last
        self._last_frame = self._mic_retry = 0.0
        self.on_mic: Callable[[str], None] = lambda problem: None
        self._told: list[bool] = []  # while Vedant talks: was there a voice in the microphone
        self.capturing = False
        self.level = 0.0  # mic loudness 0..1 for the HUD
        self._frames: queue.Queue[np.ndarray] = queue.Queue(maxsize=400)
        self._pending: CaptureRequest | None = None
        self._lock = threading.Lock()
        self._spotter: WakeSpotter | None = None
        self._vad = None  # Silero voice detector: tells talking from noise far better than loudness
        self._levels: deque[float] = deque(maxlen=75)  # recent loudness, for the energy fallback
        self._noise = 150.0
        self._stream = None
        self.running = threading.Event()
        self._last_wake = 0.0
        self._last_lock_check = 0.0
        self._locked = False
        self._lead: deque[np.ndarray] = deque(maxlen=6)  # ~0.5 s before talking starts
        self._recent: deque[tuple[np.ndarray, bool]] = deque(maxlen=8)  # (sound, was Vedant talking)
        self._bare = False  # the last wake was just the name, with nothing after it
        self._phrase: list[np.ndarray] | None = None  # what's being said right now
        self._quiet = 0  # frames of quiet since the last speech in the phrase
        self._checked = 0  # frames of the phrase already checked for the name
        self._thinker = ThreadPoolExecutor(1, "hearing")
        self._early = None  # the words of what's being recorded, being worked out ahead of time

    # ----- set-up -----
    def load_wake_word(self):
        try:
            from openwakeword.vad import VAD

            from .stopword import small_model

            self._vad = VAD(str(small_model("silero_vad.onnx")))
            log.info("voice detector ready")
        except Exception as e:
            log.warning("voice detector unavailable, using loudness instead: %s", e)
        try:
            from .stopword import StopWord

            self.stopword = StopWord().load()
        except Exception as e:
            log.warning("\"stop\" is harder to hear while I talk: %s", e)
        spotter = WakeSpotter(self.s.get("wake_model", "base.en"), self.s.get("wake_threads", 4))
        spotter.load()
        self._spotter = spotter
        log.info("wake word ready: listening for 'Vedant' with Whisper %s", spotter.model_name)

    def _open_mic(self) -> None:
        self._stream = sd.InputStream(samplerate=RATE, channels=1, dtype="int16",
                                      blocksize=FRAME, callback=self._on_audio)
        self._stream.start()
        self._last_frame = time.monotonic()

    def _mic_again(self) -> None:
        """Nothing at all comes from the microphone, not even silence: the laptop slept, or a headset was unplugged."""
        now = time.monotonic()
        if self._stream is None or now - self._last_frame < MIC_GONE or now < self._mic_retry or self.is_speaking():
            return
        self._mic_retry = now + 5.0
        log.warning("the microphone went quiet %.0f s ago: opening it again", now - self._last_frame)
        old, self._stream = self._stream, None
        try:
            old.abort()
            old.close()
        except Exception:
            pass
        try:
            from .voice import SPEAKER

            SPEAKER.close()  # it would be cut off by this
            sd._terminate()  # the only way to see what's plugged in now
            sd._initialize()
            self._open_mic()
            log.info("listening again")
            self.on_mic("")
        except Exception as e:
            log.warning("no microphone: %s", e)
            self._stream = old  # try again later
            self.on_mic("I can't hear anything: no microphone. I'll keep trying.")

    def start(self):
        self._open_mic()
        self.running.set()
        threading.Thread(target=self._run, daemon=True, name="listener").start()

    def stop(self):
        self.running.clear()
        with self._lock:
            prev, self._pending = self._pending, None
        if prev is not None:
            prev.done.set()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def _on_audio(self, indata, frames, t, status):
        self._last_frame = time.monotonic()
        try:
            self._frames.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    # ----- requests from other threads -----
    def request_capture(self, callback=None, start_timeout: float | None = None, beep: bool = True,
                        anyone: bool = False, keep_sound: bool = False, answer: bool = False):
        """Record the next thing the user says (hotkey, follow-up, or a yes/no question)."""
        req = CaptureRequest(start_timeout or self.s.start_timeout_seconds,
                             callback or self.on_text, beep, anyone=anyone, keep_sound=keep_sound, answer=answer)
        if not self.running.is_set():
            req.done.set()
            return req
        with self._lock:
            prev, self._pending = self._pending, req
        if prev is not None:
            prev.done.set()
        return req

    def cancel(self, req: CaptureRequest) -> None:
        """Drop a recording that isn't needed any more (the yes/no was answered with a button),
        so the next thing the user says isn't swallowed by it."""
        req.cancelled.set()
        with self._lock:
            if self._pending is req:
                self._pending = None
                req.done.set()

    # ----- main loop -----
    def _drain(self):
        while not self._frames.empty():
            try:
                self._frames.get_nowait()
            except queue.Empty:
                break

    def _rms(self, frame: np.ndarray) -> float:
        return float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))

    def _run(self):
        while self.running.is_set():
            try:
                self._one_step()
            except Exception:  # whatever it was, it mustn't make Vedant deaf
                log.exception("listening stumbled, going on")
                self.capturing = False
                self._reset_wake()
                time.sleep(0.05)

    def _one_step(self) -> None:
        try:
            frame = self._frames.get(timeout=0.5)
        except queue.Empty:
            self._mic_again()
            return
        rms = self._rms(frame)
        self.level = min(1.0, rms / 4000)
        self._recent.append((frame, bool(self.is_speaking())))
        with self._lock:
            req, self._pending = self._pending, None
        if req:
            self._capture(req)
            return
        if self.muted or not self.wake_enabled or self._spotter is None:
            self._reset_wake()
            return
        now = time.monotonic()
        if now - self._last_lock_check >= 1.0:
            self._last_lock_check = now
            self._locked = workstation_locked()
        if self._locked:
            self._reset_wake()
            return
        speaking = self.is_speaking()
        if not speaking:  # the quiet moments (20th percentile) = the room's background level
            self._levels.append(rms)
            self._noise = float(np.percentile(self._levels, 20))
        p = self._speech_prob(frame, rms)
        if self.open_until and now > self.open_until and self._talk is None:
            self.close_talk()
            self.on_talk_over()
        self._mine = self.saying() if speaking else self._mine
        if self._stop_step(frame, speaking):
            self._reset_wake()
            return
        over = self._over_step(frame, p, speaking)
        if over is not None:
            log.info("talked over by the master")
            self.capturing = True
            self.on_barge_in()
            self._capture(CaptureRequest(self.s.start_timeout_seconds, self.on_talk, beep=False, preroll=over[0], talk=True, own=over[1], own_words=self._mine))
            return
        said = self._talk_step(frame, p, speaking)
        if said is not None:
            bare = self._says_name(said)
            if bare is None:
                self._capture(CaptureRequest(self.s.start_timeout_seconds, self.on_talk, beep=False, preroll=said, talk=True, own=self._talk_own, own_words=self._mine))
            else:  # "Hey Vedant" out of habit: the words are heard better when it knows the name is in there
                self._last_wake = time.time()
                self._called(said, bare)
            return
        phrase = self._wake_step(frame, p)
        if phrase is None or time.time() - self._last_wake < 1.5:
            return
        self._last_wake = time.time()
        why = self.whose(np.concatenate(phrase), None, False) if self.whose is not None else ""
        if why == "doubt" and not speaking:
            log.info("not sure whose voice said my name: the order after it has to settle it")
        elif why:
            log.info("someone else said my name, so I left it")
            if speaking and not has_name(self.saying()):  # or its own voice was in the way
                self._quieter()
            return
        if speaking:
            self.capturing = True
            self.on_barge_in()
        self._called(phrase, self._bare)

    def _called(self, phrase: list[np.ndarray], bare: bool) -> None:
        """The master said the name: listen to what comes after it."""
        self.resting = False
        self.on_wake()
        # Hand over the phrase too: if the command came straight after the name
        # ("Hey Vedant open my resume"), its first words are already in there.
        # If it was only the name, there's nothing in it to transcribe: listen on right away.
        self._capture(CaptureRequest(self.s.start_timeout_seconds, self.on_text, keep_audio=True,
                                     preroll=[] if bare else phrase, name_sound=phrase if bare else []))

    # ----- a conversation -----
    def stay_open(self, seconds: float) -> None:
        """For this long the master can just go on talking."""
        self.open_until = time.monotonic() + seconds if self.talk_voice is not None and seconds > 0 else 0.0

    def close_talk(self) -> None:
        self.open_until, self._talk = 0.0, None

    @property
    def in_talk(self) -> bool:
        return self.open_until > time.monotonic()

    def _talk_step(self, frame: np.ndarray, p: float, speaking: bool) -> list[np.ndarray] | None:
        """Feed one frame. Returns what's being said once it's clearly the master's voice. Only voices are compared
        here: nothing anyone else says is ever written down."""
        if speaking:  # Vedant's own voice, and its echo
            self._talk, self._talk_hold = None, 3
            self._talk_lead.clear()
            return None
        if self._talk_hold:
            self._talk_hold -= 1
            return None
        if self._talk is None:
            self._talk_lead.append(frame)
            if self.open_until and self.talk_voice is not None and p >= SPEECH_ON:
                self._talk, self._talk_quiet, self._talk_seen, self._talk_own = list(self._talk_lead), 0, len(self._talk_lead), 0
            return None
        step = FRAME / RATE
        self._talk.append(frame)
        self._talk_quiet = self._talk_quiet + 1 if p < SPEECH_OFF else 0
        n, pause = len(self._talk), self._talk_quiet == int(np.ceil(WAKE_PAUSE / step))
        if self._talk_quiet * step >= TALK_GAP:  # whoever that was has finished
            self._talk_lead.extend(self._talk[-3:])
            self._talk = None
            return None
        if not pause and (self._talk_quiet or (n - self._talk_seen) * step < TALK_EVERY):
            return None
        self._talk_seen = n
        try:
            why = self.talk_voice(np.concatenate(self._talk[-int(TALK_LOOK / step):]), None)
        except Exception as e:
            log.debug("voice check failed: %s", e)
            why = "broken"
        if not why:
            said, self._talk = self._talk, None
            return said
        keep = int((0.6 if why == "other" else 5.0) / step)  # someone else's words shouldn't come along
        if n > keep:
            self._talk = self._talk[-keep:]
            self._talk_seen, self._talk_own = len(self._talk), max(0, self._talk_own - (n - keep) * FRAME)
        return None

    def _since_they_began(self) -> list[np.ndarray]:
        """What was said over Vedant's voice: back to the last pause of half a second."""
        start, gap = len(self._over), 0
        first = max(0, start - self._soft - int(2.0 * RATE / FRAME))  # it noticed them within that
        while start > first and gap < 6:
            start -= 1
            gap = 0 if self._over[start][1] else gap + 1
        return [f for f, _ in list(self._over)[start + max(0, gap - 4):]]

    def _over_step(self, frame: np.ndarray, p: float, speaking: bool) -> tuple[list[np.ndarray], int] | None:
        """While Vedant talks: did the master start talking over it? Then (what was said so far, how many samples of it
        have Vedant's voice in them)."""
        step = FRAME / RATE
        if not speaking and self._told:
            if len(self._told) * step >= 1.5:  # how much of its own voice comes back in, for the log
                log.info("talked for %.0f s, the microphone had a voice in it for %.0f s of that", len(self._told) * step, sum(self._told) * step)
            self._told = []
        elif speaking:
            self._told.append(p >= SPEECH_ON)
        if not speaking or self.like is None or not self.open_until or not self.may_cut_in():
            if self._soft >= 0:
                self.soften(False)
                if not speaking and self.in_talk and any(v for _, v in list(self._over)[-5:]):  # it finished while they were talking
                    self._talk, self._talk_hold = self._since_they_began(), 0
                    self._talk_quiet, self._talk_seen, self._talk_own = 0, len(self._talk), len(self._talk) * FRAME
            self._over.clear()
            self._over_n, self._over_wait, self._soft = 0, 0, -1
            return None
        self._over.append((frame, p >= SPEECH_ON))
        self._over_n += 1
        self._over_wait = max(0, self._over_wait - 1)
        try:
            if self._soft < 0:
                look = list(self._over)[-int(OVER_LOOK / step):]
                if self._over_wait or self._over_n * step < OVER_EVERY or not look[-1][1] or sum(v for _, v in look) * step < 0.6:
                    return None
                self._over_n = 0
                if (self.like(np.concatenate([f for f, _ in look])) or 0.0) >= MAYBE:
                    self._soft = 0
                    log.info("sounds like the master talking over me: lowering my voice")
                    self.soften(True)
                return None
            self._soft += 1
            clean = list(self._over)[-max(1, self._soft - int(OVER_LAG / step)):]  # the sound already on its way is still loud
            voiced, quiet = sum(v for _, v in clean) * step, not any(v for _, v in clean[-int(TALK_GAP / step):])
            if self._soft * step >= OVER_LAG and voiced >= 0.8 and self._over_n * step >= OVER_EVERY / 2:
                self._over_n = 0
                if not self.talk_voice(np.concatenate([f for f, _ in clean][-int(TALK_LOOK / step):]), ""):
                    said = self._since_they_began()
                    self._over.clear()
                    self._soft = -1
                    return said, max(0, len(said) - len(clean)) * FRAME
            if (quiet and len(clean) * step >= TALK_GAP) or self._soft * step >= OVER_GIVE_UP:
                self._soft, self._over_wait = -1, int(2.0 / step)
                self.soften(False)
        except Exception as e:
            log.debug("couldn't tell who's talking over it: %s", e)
            self._soft, self._over_wait = -1, int(5.0 / step)
            self.soften(False)
        return None

    def _quieter(self) -> None:
        """Talk quietly for a moment: said again, the voice can be heard properly."""
        if not self._hush and self._soft < 0:
            log.info("lowering my voice, to hear better")
            self.soften(True)
        self._hush = int(HUSH / (FRAME / RATE))

    def _stop_step(self, frame: np.ndarray, speaking: bool) -> bool:
        """"Stop", said while Vedant talks. True when it did stop."""
        if self._hush:
            self._hush -= 1
            if (not self._hush or not speaking) and self._soft < 0:
                self._hush = 0
                self.soften(False)
        word = self.stopword
        if word is None:
            return False
        if not speaking or not self.may_cut_in():
            word.clear()
            self._stop_wait = 0
            return False
        try:
            heard = word.hear(frame)
            self._stop_wait = max(0, self._stop_wait - 1)
            if not heard or self._stop_wait:
                return False
            self._stop_wait = 4
            mine = self.own_sound(word.OWN_SECONDS, self._frames.qsize() * FRAME / RATE)
            if mine is None or word.own(mine):  # its own "step" or "laptop"
                return False
            if self.is_stop("stop", word.sound):
                log.info("told to stop")
                word.clear()
                return True
            log.info("somebody said stop, and I can't tell who")
            self._quieter()
            self._stop_wait = 8  # the same word mustn't count twice
        except Exception as e:
            log.debug("couldn't listen for stop: %s", e)
            self._stop_wait = 25
        return False

    def _says_name(self, said: list[np.ndarray]) -> bool | None:
        """In a conversation: None = without the name, True = only the name so far, False = the name and more."""
        try:
            found, heard = self._spotter.heard_name(np.concatenate(said))
        except Exception as e:
            log.debug("wake check failed: %s", e)
            return None
        return bool(self._talk_quiet) and not after_wake(heard) if found and addressed(heard) else None

    def _just_heard(self) -> list[np.ndarray]:
        """The last moment of sound before a recording starts. People answer a question the instant
        it ends, or talk as they press the button; throwing this away cut off their first word
        ("Open Google Chrome" -> "Google Chrome"). Vedant's own voice is left out, except the
        short silence after it."""
        frames, own = [], 0
        for frame, speaking in reversed(self._recent):
            own += speaking
            if own > 3:
                break
            frames.append(frame)
        self._recent.clear()
        return frames[::-1]

    def _reset_wake(self):
        self._phrase, self._quiet, self._checked = None, 0, 0
        self._lead.clear()
        self._talk = None

    def _wake_step(self, frame: np.ndarray, p: float) -> list[np.ndarray] | None:
        """Feed one frame. Returns the phrase so far when the name was just heard in it."""
        step = FRAME / RATE
        if self._phrase is None:
            self._lead.append(frame)
            if p >= SPEECH_ON:  # someone started talking
                self._phrase, self._quiet, self._checked = list(self._lead), 0, 0
            return None
        self._phrase.append(frame)
        self._quiet = self._quiet + 1 if p < SPEECH_OFF else 0
        n = len(self._phrase)
        ended = self._quiet * step >= WAKE_PAUSE
        if ended and (n - self._quiet) * step < 0.3:  # a click or a cough
            self._reset_wake()
            return None
        if not ended and (n - self._checked) * step < WAKE_EVERY:
            return None
        if n * step > WAKE_MAX_PHRASE:  # long talk: keep only the last few seconds
            keep = int(4.0 / step)
            self._checked = max(0, self._checked - (n - keep))
            self._phrase = self._phrase[-keep:]
            n = keep
        start = max(0, self._checked - int(WAKE_OVERLAP / step))
        start = min(start, max(0, n - int(WAKE_MIN_WINDOW / step)))
        phrase = self._phrase
        try:
            found, heard = self._spotter.heard_name(np.concatenate(phrase[start:]))
        except Exception as e:
            log.debug("wake check failed: %s", e)
            found, heard = False, ""
        # Someone only mentioned the name? While it's resting, or in the middle of other talk (a call,
        # a video), only "Hey Vedant" counts.
        if found and not (called(heard) if self.resting or start > 0 else addressed(heard)):
            log.info("not for me: %r", heard)
            found = False
        log.debug("wake check heard %r -> %s", heard, "WAKE" if found else "-")
        self._checked = n
        if found:
            log.info("wake word heard in %r", heard)
            self._bare = ended and not after_wake(heard)
            self._reset_wake()
            return phrase[start:]  # what was said before that isn't part of it
        if ended:
            self._reset_wake()
        if heard and self.is_speaking():
            more = beyond_own(heard, self.saying())
            if more and self.is_stop(more, np.concatenate(phrase[start:])):
                log.info("told to stop: %r", more)
                self._reset_wake()
        return None

    def _capture(self, req: CaptureRequest):
        self.capturing = True
        try:
            self._take_down(req)
        finally:
            self.capturing = False

    def _take_down(self, req: CaptureRequest):
        """Record until a pause in speech, then transcribe and hand over the text."""
        text, stranger, sound = "", "", list(req.name_sound)
        try:
            lead = [] if req.keep_audio else self._just_heard()
            if req.beep:
                from .voice import chime

                chime("start")
            self.on_state("listening")
            preroll, talk = req.preroll, req.talk
            for _round in range(2):
                audio = self._record(req.start_timeout, MIN_SPEECH if req.keep_audio and not preroll
                                     else 0.0, preroll, req.cancelled, lead, early=True, named=bool(preroll) and not talk)
                lead = []
                if audio is None:
                    break
                self.on_state("transcribing")
                clean = after_wake if preroll and not talk else strip_wake
                if req.own:
                    clean = lambda t: strip_wake(without_own(t, req.own_words))
                named = bool(preroll) and not talk  # it starts with the name
                raw = self._transcribed(audio, named)
                text = clean(raw)
                if unfinished(text):  # paused mid-sentence: keep listening, then hear it as one
                    self.on_state("listening")
                    more = self._record(PAUSE_GRACE, cancelled=req.cancelled)
                    if more is not None:
                        self.on_state("transcribing")
                        audio = np.concatenate([audio, more])
                        text = clean(self._words_in(audio, named))
                if req.keep_sound:
                    req.audio = audio
                sound.append(audio)
                if talk:
                    stranger = self.talk_voice(audio[req.own:], text) if text else ""
                elif text and self.whose is not None and not req.anyone:
                    stranger = self.whose(np.concatenate(sound), text, req.answer)
                if talk and not text and (has_name(raw) or req.own):  # "Hey Vedant", though it wasn't needed: now the request
                    # itself. Or it stopped talking for them, but its own voice was in the way of the words.
                    from .voice import chime

                    chime("start")
                    preroll, talk, req.keep_audio = [], False, True
                    self.on_state("listening")
                    continue
                if stranger or talk:
                    break
                if text or not req.keep_audio:
                    break
                preroll = []  # that was just "Hey Vedant": now listen for the request itself
                self.on_state("listening")
        except Exception as e:
            log.error("capture failed: %s", e)
        finally:
            self._reset_wake()
            self._drain()
        if req.cancelled.is_set():
            log.info("stopped listening: already answered")
            req.done.set()
            return
        if stranger:  # someone else, or a video: not even written down
            log.info("not taken as the master's voice (%s), so I left it", stranger)
            text = ""
        else:
            log.info("heard: %r (certainty %.2f)", text, getattr(self.stt, "sure", 0.0))
        self.capturing = False
        try:
            req.callback(text)
            if stranger and not req.talk:
                self.on_stranger(stranger)
        except Exception as e:
            log.error("capture callback failed: %s", e)
        finally:
            req.done.set()

    def _words_in(self, audio: np.ndarray, named: bool) -> str:
        return self.stt.transcribe(audio, named=True) if named else self.stt.transcribe(audio)

    def _transcribed(self, audio: np.ndarray, named: bool = False) -> str:
        """The words. Usually already being worked out since the start of the pause."""
        ready, self._early = self._early, None
        if ready is not None:
            try:
                return ready.result()
            except Exception as e:
                log.debug("early hearing failed: %s", e)
        return self._words_in(audio, named)

    def _speech_prob(self, frame: np.ndarray, rms: float) -> float:
        """0..1: how likely this 80 ms frame is someone talking."""
        if self._vad is not None:
            try:
                return float(self._vad.predict(frame, 640))
            except Exception:
                pass
        level = min(max(self._noise * 3.0, 350.0), 1500.0)  # fallback: loudness vs. the room
        return 1.0 if rms > level else 0.0

    def _record(self, start_timeout: float, min_speech: float = 0.0, preroll: list | None = None,
                cancelled: threading.Event | None = None,
                lead: list | None = None, early: bool = False, named: bool | None = None) -> np.ndarray | None:
        """early: start working out the words after a short pause, instead of only once it's sure they've
        finished. If they go on talking, that work is thrown away."""
        self._early = None
        # keep ~0.6 s before speech starts so the first word isn't cut
        pre = deque(lead or [], maxlen=8)
        chunks: list[np.ndarray] = list(preroll or [])
        started = bool(chunks)
        silence = 0.0
        waited = 0.0
        total = 0.0
        step = FRAME / RATE
        if self._vad is not None:
            self._vad.reset_states()
            for f in chunks[-6:]:  # let the detector hear the lead-in so it's in step
                self._vad.predict(f, 640)
        if not started and any([self._speech_prob(f, self._rms(f)) >= SPEECH_ON for f in pre]):
            started, chunks = True, list(pre)  # already talking when the recording began
        while True:
            try:
                frame = self._frames.get(timeout=1.0)
            except queue.Empty:
                return None
            if cancelled is not None and cancelled.is_set():
                return None
            rms = self._rms(frame)
            self.level = min(1.0, rms / 4000)
            total += step
            p = self._speech_prob(frame, rms)
            if not started:
                pre.append(frame)
                waited += step
                if p >= SPEECH_ON:
                    started = True
                    chunks.extend(pre)
                elif waited > start_timeout:
                    return None
                continue
            chunks.append(frame)
            silence = silence + step if p < SPEECH_OFF else 0.0
            if silence == 0.0:
                self._early = None  # still talking
            elif early and self._early is None and EARLY <= silence < self.s.silence_seconds \
                    and len(chunks) * step - silence >= max(min_speech, 0.3):
                self._early = self._thinker.submit(self._words_in, np.concatenate(chunks), bool(preroll) if named is None else named)
            if silence >= self.s.silence_seconds:
                spoken = len(chunks) * step - silence
                if spoken < min_speech and total < start_timeout:
                    # a click or the tail of "Vedant", not a request: keep waiting
                    started, chunks, silence, self._early = False, [], 0.0, None
                    pre.clear()
                    continue
                break
            if total > self.s.max_listen_seconds:
                break
        return np.concatenate(chunks) if chunks else None
