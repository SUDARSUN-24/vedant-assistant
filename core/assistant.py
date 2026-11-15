"""The orchestrator: takes user input, gets a reply, reports everything through signals."""
from __future__ import annotations

from PySide6.QtCore import QObject

from ai.base import AIProvider, ProviderError
from ai.prompts import build_system_prompt
from core import signals as sig
from core.conversation import Conversation
from core.settings import Settings
from core.signals import AppSignals
from core.workers import run_async


class Assistant(QObject):
    def __init__(
        self,
        settings: Settings,
        provider: AIProvider,
        signals: AppSignals,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings = settings
        self.provider = provider
        self.signals = signals
        self.conversation = Conversation(settings.history_turns)
        self._busy = False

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
        """Entry point for anything the user typed (or, later, said)."""
        text = text.strip()
        if not text or self._busy:
            return
        self.signals.user_message.emit(text)
        self._ask_ai(text)

    # --- AI round trip -------------------------------------------------------------

    def _ask_ai(self, text: str) -> None:
        system = build_system_prompt(self.settings.user_name)
        messages = self.conversation.build(system, text)
        self._set_busy(True)
        self.signals.state_changed.emit(sig.THINKING)
        run_async(
            self,
            lambda: self.provider.chat(messages),
            lambda reply: self._on_reply(text, reply),
            self._on_failure,
        )

    def _on_reply(self, asked: str, reply: str) -> None:
        reply = str(reply).strip()
        self._finish()
        if not reply:
            self.signals.system_message.emit("The provider returned an empty reply.", sig.ERROR)
            return
        self.conversation.record(asked, reply)
        self.signals.assistant_message.emit(reply)

    def _on_failure(self, error: Exception) -> None:
        self._finish()
        if isinstance(error, ProviderError):
            self.signals.system_message.emit(str(error), sig.ERROR)
        else:
            self.signals.system_message.emit(
                f"Unexpected error: {type(error).__name__}: {error}", sig.ERROR
            )

    def _finish(self) -> None:
        self._set_busy(False)
        self.signals.state_changed.emit(sig.IDLE)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.signals.busy_changed.emit(busy)
