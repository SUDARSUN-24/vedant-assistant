"""Push-to-talk speech input. `SpeechToText` is the interface; swap the backend freely.

`GoogleSpeechToText` records from the default microphone for as long as the caller keeps
the talk button held, then sends the audio to the free Google recognizer that ships with
the SpeechRecognition library (needs internet, no key).
"""
from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from array import array
from typing import Callable

MIN_SECONDS = 0.4


class SpeechError(Exception):
    """Voice input failed. The message is written for the user."""


class SpeechToText(ABC):
    @abstractmethod
    def check(self) -> str | None:
        """Return None if voice input can work, else the reason it cannot."""

    @abstractmethod
    def listen(self, stop: threading.Event, on_level: Callable[[float], None]) -> str:
        """Record until `stop` is set, then return the transcript. Blocks. Raises SpeechError."""


def audio_level(chunk: bytes) -> float:
    """Loudness of a block of 16-bit samples as 0..1, scaled so normal speech fills the range."""
    samples = array("h")
    samples.frombytes(chunk[: len(chunk) - len(chunk) % 2])
    picked = samples[::4]
    if not picked:
        return 0.0
    rms = (sum(s * s for s in picked) / len(picked)) ** 0.5
    return min(1.0, (rms / 32768.0) ** 0.5 * 2.2)


class GoogleSpeechToText(SpeechToText):
    def __init__(self, language: str = "en-US", max_seconds: float = 30.0) -> None:
        self.language = language
        self.max_seconds = max_seconds

    def check(self) -> str | None:
        try:
            import speech_recognition  # noqa: F401
        except ImportError:
            return "the SpeechRecognition package is not installed (pip install SpeechRecognition)"
        try:
            import pyaudio
        except ImportError:
            return "the PyAudio package is not installed (pip install PyAudio)"
        audio = None
        try:
            audio = pyaudio.PyAudio()
            audio.get_default_input_device_info()
        except Exception:  # noqa: BLE001 - PortAudio raises OSError/IOError when there is no input
            return "no microphone was found (check Windows Settings > System > Sound > Input)"
        finally:
            if audio is not None:
                audio.terminate()
        return None

    def _record(self, sr, stop: threading.Event, on_level: Callable[[float], None]):
        frames: list[bytes] = []
        try:
            with sr.Microphone() as source:
                started = time.monotonic()
                while not stop.is_set() and time.monotonic() - started < self.max_seconds:
                    chunk = source.stream.read(source.CHUNK)
                    frames.append(chunk)
                    on_level(audio_level(chunk))
                rate, width, block = source.SAMPLE_RATE, source.SAMPLE_WIDTH, source.CHUNK
        except (OSError, AttributeError) as exc:
            raise SpeechError(
                f"The microphone could not be opened ({exc}). Check that it is plugged in and that "
                "Windows Settings > Privacy & security > Microphone allows desktop apps."
            ) from exc
        finally:
            on_level(0.0)
        if len(frames) * block / rate < MIN_SECONDS:
            raise SpeechError("That was too short. Hold the talk button (or F2) while you speak.")
        return sr.AudioData(b"".join(frames), rate, width)

    def listen(self, stop: threading.Event, on_level: Callable[[float], None]) -> str:
        try:
            import speech_recognition as sr
        except ImportError as exc:
            raise SpeechError("Voice input needs the SpeechRecognition package.") from exc
        audio = self._record(sr, stop, on_level)
        try:
            text = sr.Recognizer().recognize_google(audio, language=self.language)
        except sr.UnknownValueError as exc:
            raise SpeechError("I did not catch that. Please try again.") from exc
        except sr.RequestError as exc:
            raise SpeechError(
                f"The speech service could not be reached ({exc}). Voice input needs an internet connection."
            ) from exc
        text = str(text).strip()
        if not text:
            raise SpeechError("I did not catch that. Please try again.")
        return text
