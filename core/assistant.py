"""The orchestrator: takes user input, gets a reply, reports everything through signals."""
from __future__ import annotations

from PySide6.QtCore import QObject

from ai.base import USER, AIProvider, Message, ProviderError
from core import signals as sig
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
        self._busy = False

    @property
    def busy(self) -> bool:
        return self._busy

    def handle_text(self, text: str) -> None:
        """Entry point for anything the user typed (or, later, said)."""
        text = text.strip()
        if not text or self._busy:
            return
        self.signals.user_message.emit(text)
        self._ask_ai(text)

    # --- AI round trip -------------------------------------------------------------

    def _ask_ai(self, text: str) -> None:
        messages = [Message(USER, text)]
        self._set_busy(True)
        self.signals.state_changed.emit(sig.THINKING)
        run_async(self, lambda: self.provider.chat(messages), self._on_reply, self._on_failure)

    def _on_reply(self, reply: str) -> None:
        self._finish()
        self.signals.assistant_message.emit(str(reply).strip() or "(empty reply)")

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
