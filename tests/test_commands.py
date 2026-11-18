"""Command recognition, time parsing, and the productivity actions end to end."""
from __future__ import annotations

from datetime import datetime

import pytest

from actions.productivity import register_productivity
from actions.registry import ActionError, ActionRegistry, ActionRequest
from ai.prompts import build_system_prompt
from core.commands import Hint, parse_command
from core.timeparse import describe_when, parse_when
from memory.db import connect
from memory.store import Store

NOW = datetime(2026, 11, 16, 14, 0, 0)  # a Monday, 2 pm


# --- time parsing ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("in 10 minutes", datetime(2026, 11, 16, 14, 10)),
        ("in an hour", datetime(2026, 11, 16, 15, 0)),
        ("in half an hour", datetime(2026, 11, 16, 14, 30)),
        ("in 2 hours and 15 minutes", datetime(2026, 11, 16, 16, 15)),
        ("in 30 seconds", datetime(2026, 11, 16, 14, 0, 30)),
        ("at 5pm", datetime(2026, 11, 16, 17, 0)),
        ("at 5:30 p.m.", datetime(2026, 11, 16, 17, 30)),
        ("at 17:45", datetime(2026, 11, 16, 17, 45)),
        ("at 5", datetime(2026, 11, 16, 17, 0)),          # 5 am has passed, so 5 pm today
        ("at 9am", datetime(2026, 11, 17, 9, 0)),         # already past today -> tomorrow
        ("at 13:00", datetime(2026, 11, 17, 13, 0)),
        ("at noon", datetime(2026, 11, 17, 12, 0)),
        ("tomorrow at 9am", datetime(2026, 11, 17, 9, 0)),
        ("at 9 tomorrow", datetime(2026, 11, 17, 9, 0)),
        ("tomorrow", datetime(2026, 11, 17, 9, 0)),
        ("tomorrow evening at 7", datetime(2026, 11, 17, 19, 0)),
        ("tonight at 8", datetime(2026, 11, 16, 20, 0)),
        ("At 6 PM.", datetime(2026, 11, 16, 18, 0)),
        ("today at 5", datetime(2026, 11, 16, 17, 0)),    # 5 am has passed, so 5 pm, as for "at 5"
        ("at 5 today", datetime(2026, 11, 16, 17, 0)),
    ],
)
def test_parse_when(phrase, expected):
    assert parse_when(phrase, NOW) == expected


@pytest.mark.parametrize("phrase", ["", "soon", "at the cafe", "at 25:00", "at 13pm", "in zero minutes", "today", "today at 9am", "today at 1"])
def test_parse_when_rejects_what_it_does_not_understand(phrase):
    assert parse_when(phrase, NOW) is None


def test_describe_when():
    assert describe_when(datetime(2026, 11, 16, 17, 30), NOW) == "today at 17:30"
    assert describe_when(datetime(2026, 11, 17, 9, 0), NOW) == "tomorrow at 09:00"
    assert describe_when(datetime(2026, 11, 23, 9, 0), NOW) == "Mon 23 Nov at 09:00"


# --- command recognition -----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "action", "args"),
    [
        ("remember that my dog is called Rex", "remember", {"text": "my dog is called Rex"}),
        ("Remember I park on level 3.", "remember", {"text": "I park on level 3"}),
        ("Hey Vedant, please remember that the wifi code is 4411", "remember", {"text": "the wifi code is 4411"}),
        ("what do you remember about my dog?", "recall", {"query": "my dog"}),
        ("What do you remember", "recall", {}),
        ("remind me to call Sam at 5pm", "add_reminder", {"text": "call Sam", "when": "at 5pm"}),
        ("remind me to stretch in 10 minutes", "add_reminder", {"text": "stretch", "when": "in 10 minutes"}),
        ("remind me to meet Sam at the cafe at 6:30 p.m.", "add_reminder", {"text": "meet Sam at the cafe", "when": "at 6:30 p.m"}),
        ("remind me to pay rent tomorrow at 9am", "add_reminder", {"text": "pay rent", "when": "tomorrow at 9am"}),
        ("remind me in 20 minutes to check the oven", "add_reminder", {"text": "check the oven", "when": "in 20 minutes"}),
        ("note buy a whiteboard", "add_note", {"text": "buy a whiteboard"}),
        ("take a note: the meeting moved to Friday", "add_note", {"text": "the meeting moved to Friday"}),
        ("add task renew passport", "add_task", {"title": "renew passport"}),
        ("add a task to water the plants", "add_task", {"title": "water the plants"}),
        ("list tasks", "list_tasks", {}),
        ("show my tasks", "list_tasks", {}),
        ("list notes", "list_notes", {}),
        ("list reminders", "list_reminders", {}),
        ("complete task 2", "complete_task", {"number": "2"}),
        ("mark task 3 as done", "complete_task", {"number": "3"}),
    ],
)
def test_commands_are_recognised(text, action, args):
    assert parse_command(text) == ActionRequest(action, args)


@pytest.mark.parametrize(
    "text",
    ["hello there", "what is the capital of France?", "do you remember me", "notes on python", "", "tasks are boring"],
)
def test_conversation_is_left_for_the_ai(text):
    assert parse_command(text) is None


@pytest.mark.parametrize("text", ["remind me to call Sam", "remind me to call Sam at some point", "remind me about lunch"])
def test_reminder_without_a_clear_time_gets_a_hint(text):
    assert isinstance(parse_command(text), Hint)


# --- actions against a real store --------------------------------------------------


@pytest.fixture()
def registry():
    store = Store(connect(":memory:"))
    reg = ActionRegistry()
    register_productivity(reg, store)
    reg.store = store  # for assertions
    yield reg
    store.close()


def _say(registry, text):
    return registry.run(parse_command(text))


def test_remember_then_recall(registry):
    assert "remember" in _say(registry, "remember that my dog is called Rex")
    assert "my dog is called Rex" in _say(registry, "what do you remember about my dog")
    assert "nothing stored" in _say(registry, "what do you remember about submarines")
    assert "my dog is called Rex" in _say(registry, "what do you remember")


def test_notes_and_tasks(registry):
    assert _say(registry, "note buy a whiteboard") == "Noted."
    assert "buy a whiteboard" in _say(registry, "list notes")
    assert _say(registry, "list tasks") == "You have no open tasks."
    assert "Task 1 added" in _say(registry, "add task renew passport")
    _say(registry, "add task water plants")
    assert _say(registry, "list tasks") == "Open tasks:\nTask 1: renew passport\nTask 2: water plants"
    assert "marked as done" in _say(registry, "complete task 1")
    assert "already done" in _say(registry, "complete task 1")
    assert _say(registry, "list tasks") == "Open tasks:\nTask 2: water plants"
    with pytest.raises(ActionError, match="no task 9"):
        _say(registry, "complete task 9")


def test_reminders(registry):
    assert _say(registry, "list reminders") == "You have no pending reminders."
    reply = _say(registry, "remind me to call Sam in 10 minutes")
    assert reply.startswith("Reminder set for today at") or reply.startswith("Reminder set for tomorrow at")
    pending = registry.store.list_reminders()
    assert [r.text for r in pending] == ["call Sam"]
    assert 9 * 60 <= (pending[0].due_at - datetime.now()).total_seconds() <= 10 * 60 + 1
    assert "call Sam" in _say(registry, "list reminders")
    with pytest.raises(ActionError, match="could not work out the time"):
        registry.run(ActionRequest("add_reminder", {"text": "x", "when": "whenever"}))


# --- memories reach the AI ---------------------------------------------------------


def test_relevant_memories_are_injected_into_the_system_prompt(registry):
    _say(registry, "remember that my sister Asha lives in Pune")
    memories = registry.store.relevant_memories("where does my sister live?", limit=5)
    prompt = build_system_prompt("Sam", NOW, [m.content for m in memories])
    assert "my sister Asha lives in Pune" in prompt
    assert "Sam" in prompt and "Monday, 16 November 2026, 14:00" in prompt
    assert "asked you to remember" not in build_system_prompt("", NOW, [])
