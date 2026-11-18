"""The orchestrator's safety gate: what the AI asks for versus what actually runs.
Uses a real Qt event loop (offscreen) with a scripted provider and no voice hardware."""
from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from actions.apps import AppLauncher, register_apps  # noqa: E402
from actions.productivity import register_productivity  # noqa: E402
from actions.registry import ActionRegistry  # noqa: E402
from ai.base import AIProvider, ProviderError  # noqa: E402
from core.assistant import Assistant  # noqa: E402
from core.settings import Settings  # noqa: E402
from core.signals import AppSignals  # noqa: E402
from core.voice_io import VoiceIO  # noqa: E402
from core.workers import run_async  # noqa: E402
from memory.db import connect  # noqa: E402
from memory.store import Store  # noqa: E402
from voice.tts import Speaker  # noqa: E402


class Scripted(AIProvider):
    name = "scripted"

    def __init__(self) -> None:
        self.replies: list[str] = []
        self.calls: list[list] = []

    def chat(self, messages):
        self.calls.append(list(messages))
        if not self.replies:
            raise ProviderError("the model is offline")
        return self.replies.pop(0)


class Rig:
    """An Assistant wired to in-memory parts, recording everything it tells the UI."""

    def __init__(self, speaker: Speaker | None = None) -> None:
        self.app = QApplication.instance() or QApplication([])
        self.speaker = speaker
        self.signals = AppSignals()
        self.store = Store(connect(":memory:"))
        self.started: list[str] = []
        self.launcher = AppLauncher({"notepad": "notepad.exe"}, launch=self.started.append)
        registry = ActionRegistry()
        register_apps(registry, self.launcher)
        register_productivity(registry, self.store)
        self.provider = Scripted()
        self.voice = VoiceIO(None, speaker)
        self.assistant = Assistant(
            Settings(), self.provider, self.signals, self.voice, self.store, registry,
            is_app=self.launcher.is_allowed,
        )
        if speaker is not None:
            self.voice.start()  # the speaker reports ready; voice input stays off
        self.said: list[str] = []
        self.errors: list[str] = []
        self.confirmations: list[str] = []
        self.signals.assistant_message.connect(self.said.append)
        self.signals.system_message.connect(lambda text, _level: self.errors.append(text))
        self.signals.confirm_requested.connect(self.confirmations.append)

    def send(self, text: str, ai_reply: str | None = None) -> None:
        if ai_reply is not None:
            self.provider.replies.append(ai_reply)
        before = len(self.said) + len(self.errors)
        self.assistant.handle_text(text)
        deadline = time.monotonic() + 5
        while len(self.said) + len(self.errors) == before and time.monotonic() < deadline:
            QCoreApplication.processEvents()
            time.sleep(0.005)


@pytest.fixture()
def rig():
    r = Rig()
    yield r
    r.store.close()


def test_plain_conversation(rig):
    rig.send("hello", "Good evening.")
    assert rig.said == ["Good evening."]
    assert not rig.assistant.busy


def test_provider_failure_is_reported_not_raised(rig):
    rig.send("hello")
    assert rig.errors == ["the model is offline"]
    assert rig.said == [] and not rig.assistant.busy


def test_typed_command_runs_without_the_ai_or_a_prompt(rig):
    rig.send("add task renew passport")
    assert rig.said == ["Task 1 added: renew passport."]
    assert rig.provider.calls == [] and rig.confirmations == []


def test_typed_open_command_uses_the_allowlist(rig):
    rig.send("open notepad")
    assert rig.said == ["Opening notepad."] and len(rig.started) == 1
    assert rig.provider.calls == []


def test_ai_may_open_an_allowlisted_app_without_confirmation(rig):
    rig.send("could you bring up my text editor", '{"action": "open_app", "args": {"name": "notepad"}}')
    assert rig.said == ["Opening notepad."]
    assert len(rig.started) == 1 and rig.confirmations == []


def test_ai_cannot_open_anything_else(rig):
    rig.send("open the registry editor", '{"action": "open_app", "args": {"name": "regedit"}}')
    assert rig.started == [] and rig.confirmations == []
    assert "not on my list of approved apps" in rig.said[0]


def test_ai_cannot_invent_actions(rig):
    rig.send("wipe the disk", '{"action": "run_shell", "args": {"command": "format C:"}}')
    assert rig.said == ['"run_shell" is not an action I can perform.']
    assert rig.started == [] and rig.confirmations == []


def test_other_ai_actions_wait_for_the_user_and_run_only_if_allowed(rig):
    rig.send("jot down that the demo is on Friday", '{"action": "add_note", "args": {"text": "the demo is on Friday"}}')
    assert rig.confirmations == ["add note (text: the demo is on Friday)"]
    assert rig.store.list_notes() == []          # nothing has happened yet
    assert rig.assistant.busy                    # and nothing else can, until the user answers
    rig.assistant.handle_text("add task sneak past the prompt")
    assert rig.store.list_tasks() == []

    rig.assistant.resolve_confirmation(True)
    assert [n.content for n in rig.store.list_notes()] == ["the demo is on Friday"]
    assert rig.said[-1] == "Noted." and not rig.assistant.busy


def test_declined_ai_action_does_nothing(rig):
    rig.send("keep my pin in mind, it is 1234", '{"action": "remember", "args": {"text": "the pin is 1234"}}')
    assert len(rig.confirmations) == 1
    rig.assistant.resolve_confirmation(False)
    assert rig.store.list_memories() == []
    assert rig.said[-1] == "Understood. I did nothing." and not rig.assistant.busy
    rig.assistant.resolve_confirmation(True)     # a stray second answer changes nothing
    assert rig.store.list_memories() == []


# --- visualizer state around spoken replies ----------------------------------------------


class SilentSpeaker(Speaker):
    """Reports ready and accepts text, but never starts an utterance: what the real speaker
    does with text that stop() overtook before it became audible."""

    def __init__(self) -> None:
        super().__init__()
        self.queued: list[str] = []

    def start(self) -> None:
        self.on_ready(True, "")

    def speak(self, text: str) -> None:
        self.queued.append(text)

    def stop(self) -> None:
        self.queued.clear()

    def shutdown(self) -> None:
        pass


@pytest.fixture()
def spoken_rig():
    r = Rig(speaker=SilentSpeaker())
    r.states: list[str] = []
    r.signals.state_changed.connect(r.states.append)
    yield r
    r.store.close()


def test_reply_with_nothing_speakable_does_not_leave_the_visualizer_thinking(spoken_rig):
    spoken_rig.send("hello", "**")
    assert spoken_rig.said == ["**"] and spoken_rig.speaker.queued == []
    assert spoken_rig.states == ["thinking", "idle"]


def test_switching_voice_off_before_the_audio_starts_returns_to_idle(spoken_rig):
    spoken_rig.send("hello", "Good evening.")
    assert spoken_rig.speaker.queued == ["Good evening."]
    assert spoken_rig.states == ["thinking"]          # waiting for the audio to start
    spoken_rig.assistant.set_speak_replies(False)     # ...which now never will
    assert spoken_rig.states == ["thinking", "idle"]


# --- background work ---------------------------------------------------------------------


def test_background_work_never_blocks_exit_and_reports_on_the_ui_thread(rig):
    seen: list[tuple[str, bool]] = []
    main_thread = threading.current_thread()

    def work() -> str:
        seen.append(("worker", threading.current_thread().daemon))
        return "done"

    run_async(rig.assistant, work, lambda value: seen.append((value, threading.current_thread() is main_thread)),
              lambda error: seen.append(("error", False)))
    deadline = time.monotonic() + 5
    while len(seen) < 2 and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.005)
    # daemon thread: closing the window mid-request ends the process instead of waiting for it
    assert seen == [("worker", True), ("done", True)]


def test_memories_and_actions_reach_the_model(rig):
    rig.send("remember that my sister Asha lives in Pune")
    rig.send("where does my sister live?", "In Pune.")
    system = rig.provider.calls[0][0].content
    assert "my sister Asha lives in Pune" in system
    assert "open_app" in system and "notepad" in system
    # the earlier command is part of the history the model sees
    assert [m.content for m in rig.provider.calls[0][1:3]] == [
        "remember that my sister Asha lives in Pune",
        "I will remember that my sister Asha lives in Pune.",
    ]
