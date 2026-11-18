"""The orchestrator: takes typed or spoken input, runs a command or asks the AI, then shows
and speaks the reply. Everything it has to tell the UI goes out through AppSignals."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable

from PySide6.QtCore import QObject, QTimer

from actions.registry import ActionError, ActionRegistry, ActionRequest
from ai.base import AIProvider, ProviderError
from ai.parsing import parse_reply
from ai.prompts import build_system_prompt
from core import signals as sig
from core.commands import Hint, parse_command
from core.conversation import Conversation
from core.settings import Settings
from core.signals import AppSignals
from core.timeparse import describe_when
from core.voice_io import VoiceIO
from core.workers import run_async
from memory.store import Store

REMINDER_POLL_MS = 5000


class Assistant(QObject):
    def __init__(
        self,
        settings: Settings,
        provider: AIProvider,
        signals: AppSignals,
        voice: VoiceIO,
        store: Store,
        registry: ActionRegistry,
        is_app: Callable[[str], bool] = lambda name: False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._is_app = is_app  # is this name on the app allowlist?
        self._pending: ActionRequest | None = None  # AI-requested action awaiting the user's yes/no
        self.settings = settings
        self.provider = provider
        self.signals = signals
        self.voice = voice
        self.store = store
        self.registry = registry
        self.conversation = Conversation(settings.history_turns)
        self.speak_replies = settings.speak_replies
        self._busy = False
        self._state = sig.IDLE
        voice.heard.connect(self._on_heard)
        voice.listen_failed.connect(self._on_listen_failed)
        voice.speech_started.connect(self._on_speech_started)
        voice.speech_finished.connect(self._on_speech_finished)
        self._reminder_timer = QTimer(self)
        self._reminder_timer.setInterval(REMINDER_POLL_MS)
        self._reminder_timer.timeout.connect(self.check_reminders)

    @property
    def busy(self) -> bool:
        return self._busy

    def start(self) -> None:
        """Begin background duties: provider health check and the reminder timer."""
        self.check_provider()
        self._reminder_timer.start()
        QTimer.singleShot(1500, self.check_reminders)  # reminders that came due while closed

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
        command = parse_command(text, self._is_app)
        if isinstance(command, Hint):
            self.say(command.message)
        elif isinstance(command, ActionRequest):
            # The user asked for this directly, so it needs no confirmation.
            reply = self._execute(command)
            if reply is not None:
                self.conversation.record(text, reply)
        else:
            self._ask_ai(text)

    # --- actions ---------------------------------------------------------------------

    def _execute(self, request: ActionRequest) -> str | None:
        """Validate and run an action through the registry, then say the outcome.
        Actions are quick (SQLite, starting a process), so this stays on the UI thread."""
        try:
            reply = self.registry.run(request)
        except ActionError as exc:
            reply = str(exc)
        except Exception as exc:  # noqa: BLE001 - a broken action must not take the app down
            self.signals.system_message.emit(f"That did not work: {type(exc).__name__}: {exc}", sig.ERROR)
            return None
        self.say(reply)
        return reply

    def _handle_ai_action(self, request: ActionRequest) -> None:
        """The AI asked for an action. Validate it; ask the user first unless the spec waives that."""
        try:
            spec, args = self.registry.validate(request)
        except ActionError as exc:
            self.say(str(exc))
            return
        if not spec.confirm:
            self._execute(request)
            return
        details = ", ".join(f"{key}: {value}" for key, value in args.items())
        summary = spec.name.replace("_", " ") + (f" ({details})" if details else "")
        self._pending = request
        self._set_busy(True)  # nothing else happens until the user answers
        self._set_state(sig.IDLE)
        self.say(f"Please confirm: {summary}.")
        self.signals.confirm_requested.emit(summary)

    def resolve_confirmation(self, approved: bool) -> None:
        """The user answered the confirmation prompt."""
        request, self._pending = self._pending, None
        if request is None:
            return
        self._set_busy(False)
        if approved:
            self._execute(request)
        else:
            self.say("Understood. I did nothing.")

    # --- reminders -------------------------------------------------------------------

    def check_reminders(self) -> None:
        if self._busy or self.voice.listening:
            return  # do not talk over the user; the next tick will catch it
        now = datetime.now()
        for reminder in self.store.due_reminders(now):
            self.store.mark_reminder_fired(reminder.id)
            late = now - reminder.due_at > timedelta(minutes=2)
            prefix = f"Missed reminder from {describe_when(reminder.due_at, now)}" if late else "Reminder"
            self.signals.reminder_fired.emit(reminder.text)
            self.say(f"{prefix}: {reminder.text}.")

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
            # A reply that was queued but not yet audible is dropped without a
            # speech_started/finished pair, so nothing else would end the wait for it.
            if not self._busy and self._state in (sig.THINKING, sig.SPEAKING):
                self._set_state(sig.IDLE)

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
        memories = self.store.relevant_memories(text, self.settings.max_injected_memories)
        system = build_system_prompt(
            self.settings.user_name,
            memories=[m.content for m in memories],
            actions=self.registry.describe(),
        )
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
        parsed = parse_reply(reply)
        if parsed.action is not None:
            self._handle_ai_action(parsed.action)
        else:
            self.say(parsed.text)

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
        if not spoken and not self._busy and self._state != sig.LISTENING:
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
