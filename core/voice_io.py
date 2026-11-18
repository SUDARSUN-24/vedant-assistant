"""Bridges the voice backends to Qt: capture runs in a worker, TTS on its own thread,
and everything comes back to the UI thread as signals."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal

from core.workers import run_async
from voice.stt import SpeechError, SpeechToText
from voice.tts import Speaker, speakable


class VoiceIO(QObject):
    heard = Signal(str)             # transcript of what the user said
    listen_failed = Signal(str)     # why nothing was heard
    level = Signal(float)           # live microphone level, 0..1
    speech_started = Signal()
    speech_finished = Signal()
    mic_status = Signal(bool, str)  # (available, reason if not)
    tts_status = Signal(bool, str)

    def __init__(self, stt: SpeechToText | None, speaker: Speaker | None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._stt = stt
        self._speaker = speaker
        self._stop_listening: threading.Event | None = None
        self.mic_ready = False
        self.tts_ready = False
        self.mic_status.connect(self._remember_mic)
        self.tts_status.connect(self._remember_tts)

    def start(self) -> None:
        """Probe the microphone and start the speaker, both off the UI thread."""
        if self._stt is None:
            self.mic_status.emit(False, "voice input is disabled")
        else:
            run_async(
                self,
                self._stt.check,
                lambda problem: self.mic_status.emit(problem is None, problem or ""),
                lambda error: self.mic_status.emit(False, str(error)),
            )
        if self._speaker is None:
            self.tts_status.emit(False, "spoken replies are disabled")
        else:
            self._speaker.on_ready = self.tts_status.emit
            self._speaker.on_started = self.speech_started.emit
            self._speaker.on_finished = self.speech_finished.emit
            self._speaker.start()

    def _remember_mic(self, ok: bool, _reason: str) -> None:
        self.mic_ready = ok

    def _remember_tts(self, ok: bool, _reason: str) -> None:
        self.tts_ready = ok

    # --- listening -----------------------------------------------------------------

    @property
    def listening(self) -> bool:
        return self._stop_listening is not None

    def start_listening(self) -> bool:
        if self._stt is None or not self.mic_ready or self.listening:
            return False
        stop = threading.Event()
        self._stop_listening = stop
        stt = self._stt
        run_async(self, lambda: stt.listen(stop, self.level.emit), self._on_heard, self._on_listen_error)
        return True

    def stop_listening(self) -> None:
        """Release the talk button: recording ends and transcription begins."""
        if self._stop_listening is not None:
            self._stop_listening.set()

    def _on_heard(self, text: str) -> None:
        self._stop_listening = None
        self.heard.emit(text)

    def _on_listen_error(self, error: Exception) -> None:
        self._stop_listening = None
        if isinstance(error, SpeechError):
            self.listen_failed.emit(str(error))
        else:
            self.listen_failed.emit(f"Voice input failed: {type(error).__name__}: {error}")

    # --- speaking ------------------------------------------------------------------

    def speak(self, text: str) -> bool:
        """Queue `text` for speech. False means nothing will be said, so no speech_started
        or speech_finished will follow (no speaker, or the text is only symbols)."""
        if self._speaker is None or not self.tts_ready or not speakable(text):
            return False
        self._speaker.speak(text)
        return True

    def stop_speaking(self) -> None:
        if self._speaker is not None:
            self._speaker.stop()

    def shutdown(self) -> None:
        self.stop_listening()
        if self._speaker is not None:
            self._speaker.shutdown()
