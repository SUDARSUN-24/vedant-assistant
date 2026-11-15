"""Voice helpers that can be tested without a microphone or speakers."""
from __future__ import annotations

import math
import threading
from array import array

import pytest

from voice.stt import GoogleSpeechToText, SpeechError, SpeechToText, audio_level
from voice.tts import Pyttsx3Speaker, speakable


def _tone(amplitude: int, samples: int = 1024) -> bytes:
    return array("h", (int(amplitude * math.sin(i / 5)) for i in range(samples))).tobytes()


def test_audio_level_tracks_loudness():
    assert audio_level(b"") == 0.0
    assert audio_level(bytes(2048)) == 0.0
    quiet, loud = audio_level(_tone(300)), audio_level(_tone(8000))
    assert 0.0 < quiet < loud <= 1.0
    assert audio_level(_tone(32000)) == 1.0
    assert audio_level(_tone(300)[:-1]) > 0.0  # odd byte count is tolerated


def test_speakable_strips_markup():
    assert speakable("**Done.** Opening `notepad` now.") == "Done. Opening notepad now."
    assert speakable("# Title\n- see [the docs](https://example.com)") == "Title - see the docs"
    assert speakable("  \n ") == ""


def test_speaker_drops_text_queued_before_stop():
    speaker = Pyttsx3Speaker()  # never started: nothing is spoken
    speaker.speak("first")
    speaker.stop()
    speaker.speak("second")
    queued = [speaker._queue.get_nowait(), speaker._queue.get_nowait()]
    current = [text for generation, text in queued if generation == speaker._generation]
    assert current == ["second"]


def test_check_reports_a_reason_or_none():
    result = GoogleSpeechToText().check()
    assert result is None or (isinstance(result, str) and result)


def test_stt_interface_can_be_swapped():
    class Canned(SpeechToText):
        def check(self):
            return None

        def listen(self, stop, on_level):
            on_level(0.5)
            if stop.is_set():
                raise SpeechError("stopped before any speech")
            return "open notepad"

    levels: list[float] = []
    stt, stop = Canned(), threading.Event()
    assert stt.listen(stop, levels.append) == "open notepad"
    assert levels == [0.5]
    stop.set()
    with pytest.raises(SpeechError):
        stt.listen(stop, levels.append)
