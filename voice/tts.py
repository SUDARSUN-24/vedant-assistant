"""Spoken replies. `Speaker` is the interface; `Pyttsx3Speaker` is the offline SAPI5 backend.

pyttsx3 (and the COM voice behind it) must be created and used on one thread, so the
speaker owns a dedicated thread and is fed through a queue. Callbacks fire on that thread;
the caller is expected to hand over thread-safe callables (Qt signal emitters).
"""
from __future__ import annotations

import queue
import re
import threading
import time
from abc import ABC, abstractmethod
from typing import Callable

_MARKUP = re.compile(r"[*_#`>|~]+")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")


def speakable(text: str) -> str:
    """Strip markdown-ish symbols a model may emit, so they are not read aloud."""
    text = _LINK.sub(r"\1", text)
    text = _MARKUP.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


class Speaker(ABC):
    """Text-to-speech backend. All methods return immediately."""

    def __init__(self) -> None:
        self.on_ready: Callable[[bool, str], None] = lambda ok, reason: None
        self.on_started: Callable[[], None] = lambda: None
        self.on_finished: Callable[[], None] = lambda: None

    @abstractmethod
    def start(self) -> None:
        """Initialise in the background, then call on_ready(ok, reason)."""

    @abstractmethod
    def speak(self, text: str) -> None:
        """Queue text. on_started / on_finished fire around each utterance."""

    @abstractmethod
    def stop(self) -> None:
        """Cut off the current utterance and drop anything queued."""

    @abstractmethod
    def shutdown(self) -> None:
        """Stop and release the engine."""


class Pyttsx3Speaker(Speaker):
    def __init__(self, rate: int = 185, voice_name: str = "") -> None:
        super().__init__()
        self.rate = rate
        self.voice_name = voice_name.strip().lower()
        self._queue: queue.Queue[tuple[int, str] | None] = queue.Queue()
        self._generation = 0  # bumped by stop(); older utterances are abandoned
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="vedant-tts", daemon=True)
            self._thread.start()

    def speak(self, text: str) -> None:
        text = speakable(text)
        if text:
            self._queue.put((self._generation, text))

    def stop(self) -> None:
        self._generation += 1

    def shutdown(self) -> None:
        self.stop()
        self._queue.put(None)

    # --- speaker thread ------------------------------------------------------------

    def _create_engine(self, finished: threading.Event):
        import pythoncom  # part of pywin32, which pyttsx3 depends on

        pythoncom.CoInitialize()
        import pyttsx3

        engine = pyttsx3.init()
        engine.setProperty("rate", self.rate)
        if self.voice_name:
            for voice in engine.getProperty("voices"):
                if self.voice_name in (voice.name or "").lower():
                    engine.setProperty("voice", voice.id)
                    break
        engine.connect("finished-utterance", lambda name=None, completed=True: finished.set())
        engine.startLoop(False)  # we pump the engine ourselves so stop() stays responsive
        return engine

    def _run(self) -> None:
        finished = threading.Event()
        try:
            engine = self._create_engine(finished)
        except Exception as exc:  # noqa: BLE001 - missing library, no audio device, no SAPI voice...
            self.on_ready(False, f"{type(exc).__name__}: {exc}")
            return
        self.on_ready(True, "")
        while True:
            try:
                item = self._queue.get(timeout=0.05)
            except queue.Empty:
                engine.iterate()  # keep COM events flowing while idle
                continue
            if item is None:
                break
            generation, text = item
            if generation != self._generation:
                continue
            self.on_started()
            interrupted = False
            try:
                interrupted = self._say(engine, finished, generation, text)
            except Exception:  # noqa: BLE001 - one bad utterance must not kill the speaker
                pass
            self.on_finished()
            if interrupted:
                # SAPI's purge emits one more end-of-stream event about 0.4 s later. Consume
                # it now, or it would be mistaken for the end of the next utterance.
                self._pump(engine, 0.7)
        try:
            engine.endLoop()
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _pump(engine, seconds: float) -> None:
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            engine.iterate()
            time.sleep(0.02)

    def _say(self, engine, finished: threading.Event, generation: int, text: str) -> bool:
        """Speak one utterance. Returns True if it was cut off by stop()."""
        finished.clear()
        engine.say(text)
        deadline = time.monotonic() + 180
        stopping = False
        while not finished.is_set() and time.monotonic() < deadline:
            if generation != self._generation and not stopping:
                engine.stop()
                stopping = True
            engine.iterate()
            time.sleep(0.02)
        return stopping
