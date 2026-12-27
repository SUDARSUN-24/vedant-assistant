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
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import sounddevice as sd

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
    preroll: list = field(default_factory=list)  # audio from just before (holds "Hey Vedant")
    done: threading.Event = field(default_factory=threading.Event)


# The name, the ways Whisper writes it. Measured 2026-11-30 on 8 synthetic voices (US, UK,
# Indian, Thai English): "Vedant", "Vedank", "Vadant", "Bedant", "Vidhant", and "Hey Vedant"
# run together or split wrong: "Haverdant", "Hevedant", "He-va-dant", "Haver Daunt", "the Daunt".
_NAME_WORD = re.compile(r"^(v|b|w)[eiya]{1,2}d+h?(a|aa|u|au)n+(t|th|k|d)?a?$")
_JOINED = re.compile(r"^h[aey]{1,2}(ve|va|ver|vi|v)r?d(a|aa|au)u?n+(t|th|k|d)?$")
_SPLIT_HEAD = re.compile(r"^h[aey]{1,2}(ve|va|ver|vi)r?$")
_SPLIT_TAIL = re.compile(r"^d(a|aa|au)u?n+(t|th|k)?$")
_GREETINGS = {"hey", "hi", "hello", "ok", "okay", "yo", "oi"}
# Just the end of the name ("Hey the Daunt", "The Daunt"): only after one of these, or first.
_TAIL_AFTER = {"the", "a", "da", "de", "he", "hey", "ve", "va", "ok", "okay", "yo", "hi"}
# Words Whisper should expect: the name, slang, and apps people name a lot.
HOTWORDS = ("Vedant, lowkey, highkey, no cap, fr, ngl, bussin, rizz, mid, bet, sus, slay, vibe, "
            "bro, lofi, YouTube, Spotify, Discord, VS Code, Valorant")
MIN_SPEECH = 0.45  # seconds; shorter blips before a pause don't count as a request


def _words(text: str) -> list[re.Match]:
    return list(re.finditer(r"[A-Za-z]+(?:-[A-Za-z]+)*", text))


def _name_at(words: list[re.Match], i: int) -> int | None:
    """If the name starts at words[i], the character position where it ends."""
    w = words[i].group().lower().replace("-", "")
    if _NAME_WORD.match(w) or _JOINED.match(w):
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


def _tidy(rest: str) -> str:
    rest = re.sub(r"^(?:['’]s\b)?[\s,.!?;:\-]*", "", rest).strip()
    if len(re.sub(r"\W", "", rest)) < 2:
        return ""
    return rest[:1].upper() + rest[1:]


def strip_wake(text: str) -> str:
    """'Hey Vedant, open Spotify' -> 'Open Spotify'; 'Hey Vedant.' -> ''. The name only counts
    at the start (after an optional 'hey')."""
    words = _words(text)
    start = 1 if words and words[0].group().lower() in _GREETINGS else 0
    end = _name_at(words, start) if start < len(words) else None
    if end is None:
        out = text.strip()
        return out[:1].upper() + out[1:]
    return _tidy(text[end:])


def after_wake(text: str) -> str:
    """Keep only what was said after the last 'Vedant': 'how are you Vedant, open my resume'
    -> 'Open my resume'. Without the name in it, just tidy the start."""
    end = find_name(text)
    return strip_wake(text) if end is None else _tidy(text[end:])


def build_hotwords(settings) -> str:
    """The slang list plus the user's own words: project folder names, sites, extras."""
    words = [HOTWORDS, "Vercel, Netlify, GitHub, localhost, portfolio, README"]
    for folder in settings.get("project_folders", ["C:/Projects"]):
        try:
            names = sorted(d.name for d in Path(folder).iterdir()
                           if d.is_dir() and not d.name.startswith((".", "_")))
        except OSError:
            continue
        words += [re.sub(r"[-_]+", " ", n).title() for n in names[:30]]
    words += list(settings.get("my_sites", {}) or {})
    words += list(settings.get("extra_hotwords", []) or [])
    return ", ".join(dict.fromkeys(w for w in words if w))


SPEECH_ON = 0.5   # voice-detector probability that counts as talking
SPEECH_OFF = 0.35  # below this counts as a pause


# Wake word: there's no ready-made "Hey Vedant" model, so a small Whisper model listens for the
# name, but only while someone is talking (the voice detector decides), so a quiet room costs
# nothing. base.en measured 2026-11-30: 27/28 wake phrases, 0/64 everyday sentences and 0/20
# noise clips woke it, ~0.7 s per check on 4 threads (tiny.en: 0.3 s but missed 5/28).
WAKE_PAUSE = 0.32  # seconds of quiet that end a phrase: check it now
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


class Transcriber:
    def __init__(self, model_name: str = "small", language: str | None = "en", threads: int = 8,
                 hotwords: str | None = None, beam_size: int = 2):
        self.model_name, self.language, self.threads = model_name, language, threads
        self.hotwords = hotwords or HOTWORDS
        self.beam_size = max(1, int(beam_size))
        self._model = None
        self._lock = threading.RLock()

    def load(self):
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel

                log.info("loading Whisper %s", self.model_name)
                try:  # already downloaded: start without touching the internet
                    self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8",
                                               cpu_threads=self.threads, local_files_only=True)
                except Exception:
                    log.info("downloading Whisper %s once (~250-500 MB)", self.model_name)
                    self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8",
                                               cpu_threads=self.threads)
            return self._model

    def transcribe(self, audio: np.ndarray) -> str:
        """audio: int16 or float32 mono at 16 kHz."""
        if audio.dtype == np.int16:
            audio = audio.astype(np.float32) / 32768.0
        with self._lock:
            model = self.load()
            segments, _info = model.transcribe(
                audio, language=self.language, beam_size=self.beam_size, vad_filter=True,
                condition_on_previous_text=False, hotwords=self.hotwords,
            )
            text = " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.7).strip()
        if text.lower().strip(" .!?,") in HALLUCINATIONS:
            return ""
        return text



class WakeSpotter:
    """Hears the name in a short clip with a small, fast English Whisper model."""

    def __init__(self, model_name: str = "base.en", threads: int = 4):
        self.model_name, self.threads = model_name, threads
        self._model = None

    def load(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            try:
                self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8",
                                           cpu_threads=self.threads, local_files_only=True)
            except Exception:
                log.info("downloading Whisper %s once for the wake word (~150 MB)", self.model_name)
                self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8",
                                           cpu_threads=self.threads)
        return self._model

    def hear(self, audio: np.ndarray) -> str:
        if audio.dtype == np.int16:
            audio = audio.astype(np.float32) / 32768.0
        segments, _ = self.load().transcribe(
            audio, language="en", beam_size=1, vad_filter=False, condition_on_previous_text=False,
            hotwords="Vedant", without_timestamps=True)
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
        self.wake_enabled = True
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
        self._phrase: list[np.ndarray] | None = None  # what's being said right now
        self._quiet = 0  # frames of quiet since the last speech in the phrase
        self._checked = 0  # frames of the phrase already checked for the name

    # ----- set-up -----
    def load_wake_word(self):
        try:
            from openwakeword.vad import VAD

            self._vad = VAD()
            log.info("voice detector ready")
        except Exception as e:
            log.warning("voice detector unavailable, using loudness instead: %s", e)
        spotter = WakeSpotter(self.s.get("wake_model", "base.en"), self.s.get("wake_threads", 4))
        spotter.load()
        self._spotter = spotter
        log.info("wake word ready: listening for 'Vedant' with Whisper %s", spotter.model_name)

    def start(self):
        self._stream = sd.InputStream(samplerate=RATE, channels=1, dtype="int16",
                                      blocksize=FRAME, callback=self._on_audio)
        self._stream.start()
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
        try:
            self._frames.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    # ----- requests from other threads -----
    def request_capture(self, callback=None, start_timeout: float | None = None, beep: bool = True):
        """Record the next thing the user says (hotkey, follow-up, or a yes/no question)."""
        req = CaptureRequest(start_timeout or self.s.start_timeout_seconds,
                             callback or self.on_text, beep)
        if not self.running.is_set():
            req.done.set()
            return req
        with self._lock:
            prev, self._pending = self._pending, req
        if prev is not None:
            prev.done.set()
        return req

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
                frame = self._frames.get(timeout=0.5)
            except queue.Empty:
                continue
            rms = self._rms(frame)
            self.level = min(1.0, rms / 4000)
            with self._lock:
                req, self._pending = self._pending, None
            if req:
                self._capture(req)
                continue
            if self.muted or not self.wake_enabled or self._spotter is None:
                self._reset_wake()
                continue
            now = time.monotonic()
            if now - self._last_lock_check >= 1.0:
                self._last_lock_check = now
                self._locked = workstation_locked()
            if self._locked:
                self._reset_wake()
                continue
            speaking = self.is_speaking()
            if not speaking:  # the quiet moments (20th percentile) = the room's background level
                self._levels.append(rms)
                self._noise = float(np.percentile(self._levels, 20))
            phrase = self._wake_step(frame, self._speech_prob(frame, rms))
            if phrase is None or time.time() - self._last_wake < 1.5:
                continue
            self._last_wake = time.time()
            if speaking:
                self.on_barge_in()
            self.on_wake()
            # Hand over the phrase too: if the command came straight after the name
            # ("Hey Vedant open my resume"), its first words are already in there.
            self._capture(CaptureRequest(self.s.start_timeout_seconds, self.on_text,
                                         keep_audio=True, preroll=phrase))

    def _reset_wake(self):
        self._phrase, self._quiet, self._checked = None, 0, 0
        self._lead.clear()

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
        log.debug("wake check heard %r -> %s", heard, "WAKE" if found else "-")
        self._checked = n
        if found:
            log.info("wake word heard in %r", heard)
            self._reset_wake()
            return phrase
        if ended:
            self._reset_wake()
        return None

    def _capture(self, req: CaptureRequest):
        """Record until a pause in speech, then transcribe and hand over the text."""
        text = ""
        try:
            if not req.keep_audio:
                self._drain()  # throw away anything said before the hotkey / question
            if req.beep:
                from .voice import chime

                chime("start")
                if not req.keep_audio:
                    time.sleep(0.2)
                    self._drain()  # don't record the beep
            self.on_state("listening")
            preroll = req.preroll
            for _round in range(2):
                audio = self._record(req.start_timeout, MIN_SPEECH if req.keep_audio and not preroll
                                     else 0.0, preroll)
                if audio is None:
                    break
                self.on_state("transcribing")
                heard = self.stt.transcribe(audio)
                text = after_wake(heard) if preroll else strip_wake(heard)
                if text or not req.keep_audio:
                    break
                preroll = []  # that was just "Hey Vedant": now listen for the request itself
                self.on_state("listening")
        except Exception as e:
            log.error("capture failed: %s", e)
        finally:
            self._reset_wake()
            self._drain()
        log.info("heard: %r", text)
        try:
            req.callback(text)
        except Exception as e:
            log.error("capture callback failed: %s", e)
        finally:
            req.done.set()

    def _speech_prob(self, frame: np.ndarray, rms: float) -> float:
        """0..1: how likely this 80 ms frame is someone talking."""
        if self._vad is not None:
            try:
                return float(self._vad.predict(frame, 640))
            except Exception:
                pass
        level = min(max(self._noise * 3.0, 350.0), 1500.0)  # fallback: loudness vs. the room
        return 1.0 if rms > level else 0.0

    def _record(self, start_timeout: float, min_speech: float = 0.0,
                preroll: list | None = None) -> np.ndarray | None:
        pre = deque(maxlen=8)  # keep ~0.6 s before speech starts so the first word isn't cut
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
        while True:
            try:
                frame = self._frames.get(timeout=1.0)
            except queue.Empty:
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
            if silence >= self.s.silence_seconds:
                spoken = len(chunks) * step - silence
                if spoken < min_speech and total < start_timeout:
                    # a click or the tail of "Vedant", not a request: keep waiting
                    started, chunks, silence = False, [], 0.0
                    pre.clear()
                    continue
                break
            if total > self.s.max_listen_seconds:
                break
        return np.concatenate(chunks) if chunks else None
