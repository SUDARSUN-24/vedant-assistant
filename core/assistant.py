"""The orchestrator: takes typed or spoken input, gets a reply, shows and speaks it.
Everything it has to tell the UI goes out through AppSignals."""
from __future__ import annotations

from PySide6.QtCore import QObject

from ai.base import AIProvider, ProviderError
from ai.prompts import build_system_prompt
from core import signals as sig
from core.conversation import Conversation
from core.settings import Settings
from core.signals import AppSignals
from core.voice_io import VoiceIO
from core.workers import run_async


class Assistant(QObject):
    def __init__(
        self,
        settings: Settings,
        provider: AIProvider,
        signals: AppSignals,
        voice: VoiceIO,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings = settings
        self.provider = provider
        self.signals = signals
        self.voice = voice
        self.conversation = Conversation(settings.history_turns)
        self.speak_replies = settings.speak_replies
        self._busy = False
        self._state = sig.IDLE
        voice.heard.connect(self._on_heard)
        voice.listen_failed.connect(self._on_listen_failed)
        voice.speech_started.connect(self._on_speech_started)
        voice.speech_finished.connect(self._on_speech_finished)

    @property
    def busy(self) -> bool:
        return self._busy

    def check_provider(self) -> None:
        """Ask the provider, off the UI thread, whether it is ready; report problems in the chat."""

        def report(problem: str | None) -> None:
            if problem:
                self.signals.system_message.emit(problem, sig.WARN)

        run_async(self, self.provider.health, report, lambda _error: None)

    def handle_text(self, text: str) -> None:
        """Entry point for anything the user typed or said."""
        text = text.strip()
        if not text or self._busy:
            return
        self.voice.stop_speaking()
        self.signals.user_message.emit(text)
        self._ask_ai(text)

    # --- voice ---------------------------------------------------------------------

    def start_listening(self) -> None:
        """Talk button pressed."""
        if self._busy or self.voice.listening:
            return
        self.voice.stop_speaking()  # barge in: the user talks over VEDANT
        if self.voice.start_listening():
            self._set_state(sig.LISTENING)

    def stop_listening(self) -> None:
        """Talk button released: the recording is transcribed next."""
        if self.voice.listening and self._state == sig.LISTENING:
            self.voice.stop_listening()
            self._set_busy(True)
            self._set_state(sig.THINKING)

    def set_speak_replies(self, enabled: bool) -> None:
        self.speak_replies = enabled
        if not enabled:
            self.voice.stop_speaking()

    def _on_heard(self, text: str) -> None:
        self._set_busy(False)
        self._set_state(sig.IDLE)
        self.handle_text(text)

    def _on_listen_failed(self, reason: str) -> None:
        self._set_busy(False)
        self._set_state(sig.IDLE)
        self.signals.system_message.emit(reason, sig.WARN)

    def _on_speech_started(self) -> None:
        if not self._busy and not self.voice.listening:
            self._set_state(sig.SPEAKING)

    def _on_speech_finished(self) -> None:
        if self._state == sig.SPEAKING:
            self._set_state(sig.IDLE)

    # --- AI round trip -------------------------------------------------------------

    def _ask_ai(self, text: str) -> None:
        system = build_system_prompt(self.settings.user_name)
        messages = self.conversation.build(system, text)
        self._set_busy(True)
        self._set_state(sig.THINKING)
        run_async(
            self,
            lambda: self.provider.chat(messages),
            lambda reply: self._on_reply(text, reply),
            self._on_failure,
        )

    def _on_reply(self, asked: str, reply: str) -> None:
        reply = str(reply).strip()
        self._set_busy(False)
        if not reply:
            self._set_state(sig.IDLE)
            self.signals.system_message.emit("The provider returned an empty reply.", sig.ERROR)
            return
        self.conversation.record(asked, reply)
        self.say(reply)

    def _on_failure(self, error: Exception) -> None:
        self._set_busy(False)
        self._set_state(sig.IDLE)
        if isinstance(error, ProviderError):
            self.signals.system_message.emit(str(error), sig.ERROR)
        else:
            self.signals.system_message.emit(
                f"Unexpected error: {type(error).__name__}: {error}", sig.ERROR
            )

    # --- output --------------------------------------------------------------------

    def say(self, text: str) -> None:
        """Show a reply and, when voice output is on, speak it."""
        self.signals.assistant_message.emit(text)
        spoken = self.speak_replies and self.voice.speak(text)
        if not spoken and self._state != sig.LISTENING:
            self._set_state(sig.IDLE)
        # When spoken, the state turns to SPEAKING as soon as the audio actually starts.

    def _set_state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            self.signals.state_changed.emit(state)

    def _set_busy(self, busy: bool) -> None:
        if busy != self._busy:
            self._busy = busy
            self.signals.busy_changed.emit(busy)
