"""The orchestrator's safety gate: what the AI asks for versus what actually runs.
Uses a real Qt event loop (offscreen) with a scripted provider and no voice hardware."""
from __future__ import annotations

import os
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
from memory.db import connect  # noqa: E402
from memory.store import Store  # noqa: E402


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

    def __init__(self) -> None:
        self.app = QApplication.instance() or QApplication([])
        self.signals = AppSignals()
        self.store = Store(connect(":memory:"))
        self.started: list[str] = []
        self.launcher = AppLauncher({"notepad": "notepad.exe"}, launch=self.started.append)
        registry = ActionRegistry()
        register_apps(registry, self.launcher)
        register_productivity(registry, self.store)
        self.provider = Scripted()
        self.assistant = Assistant(
            Settings(), self.provider, self.signals, VoiceIO(None, None), self.store, registry,
            is_app=self.launcher.is_allowed,
        )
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
