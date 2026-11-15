"""Memory, reminder, note and task actions, backed by the SQLite store."""
from __future__ import annotations

from datetime import datetime

from actions.registry import ActionError, ActionRegistry, ActionSpec, Param
from core.timeparse import describe_when, parse_when
from memory.store import Store

TIME_HELP = 'Try "in 10 minutes", "at 5pm", "at 17:30" or "tomorrow at 9am".'


def _numbered(items: list[str]) -> str:
    return "\n".join(f"{i}. {item}" for i, item in enumerate(items, 1))


class Productivity:
    def __init__(self, store: Store) -> None:
        self.store = store

    # --- memory --------------------------------------------------------------------

    def remember(self, text: str) -> str:
        self.store.add_memory(text)
        return f"I will remember that {text.rstrip('.')}."

    def recall(self, query: str = "") -> str:
        if query:
            found = self.store.search_memories(query, limit=8)
            if not found:
                return f"I have nothing stored about {query}."
            return f"Here is what I remember about {query}:\n" + _numbered([m.content for m in found])
        found = self.store.list_memories(limit=10)
        if not found:
            return "I have no memories stored yet. Say: remember that, followed by a fact."
        return "Here is what I remember:\n" + _numbered([m.content for m in found])

    # --- reminders -----------------------------------------------------------------

    def add_reminder(self, text: str, when: str) -> str:
        due = parse_when(when)
        if due is None:
            raise ActionError(f'I could not work out the time "{when}". {TIME_HELP}')
        self.store.add_reminder(text, due)
        return f"Reminder set for {describe_when(due)}: {text}."

    def list_reminders(self) -> str:
        pending = self.store.list_reminders()
        if not pending:
            return "You have no pending reminders."
        now = datetime.now()
        return "Pending reminders:\n" + _numbered([f"{r.text} ({describe_when(r.due_at, now)})" for r in pending])

    # --- notes ---------------------------------------------------------------------

    def add_note(self, text: str) -> str:
        self.store.add_note(text)
        return "Noted."

    def list_notes(self) -> str:
        notes = self.store.list_notes(limit=10)
        if not notes:
            return "You have no notes yet."
        return "Your latest notes:\n" + _numbered([n.content for n in notes])

    # --- tasks ---------------------------------------------------------------------

    def add_task(self, title: str) -> str:
        task = self.store.add_task(title)
        return f"Task {task.id} added: {task.title}."

    def list_tasks(self) -> str:
        tasks = self.store.list_tasks()
        if not tasks:
            return "You have no open tasks."
        return "Open tasks:\n" + "\n".join(f"Task {t.id}: {t.title}" for t in tasks)

    def complete_task(self, number: int) -> str:
        task = self.store.get_task(number)
        if task is None:
            raise ActionError(f"There is no task {number}. Say: list tasks, to see the numbers.")
        if task.done:
            return f"Task {number} was already done: {task.title}."
        self.store.complete_task(number)
        return f"Task {number} marked as done: {task.title}."


def register_productivity(registry: ActionRegistry, store: Store) -> Productivity:
    actions = Productivity(store)
    text = Param("text", description="what to store")
    for spec in (
        ActionSpec("remember", "Save a fact about the user to long-term memory.", actions.remember, (text,)),
        ActionSpec(
            "recall",
            "Look up saved memories by keyword.",
            actions.recall,
            (Param("query", required=False, description="keywords; omit for everything"),),
        ),
        ActionSpec(
            "add_reminder",
            "Set a reminder.",
            actions.add_reminder,
            (text, Param("when", description='a time such as "in 10 minutes", "at 5pm", "tomorrow at 9am"')),
        ),
        ActionSpec("list_reminders", "Show pending reminders.", actions.list_reminders),
        ActionSpec("add_note", "Save a note.", actions.add_note, (text,)),
        ActionSpec("list_notes", "Show recent notes.", actions.list_notes),
        ActionSpec("add_task", "Add a to-do task.", actions.add_task, (Param("title", description="the task"),)),
        ActionSpec("list_tasks", "Show open tasks.", actions.list_tasks),
        ActionSpec(
            "complete_task",
            "Mark a task as done.",
            actions.complete_task,
            (Param("number", int, description="the task number from list_tasks"),),
        ),
    ):
        registry.register(spec)
    return actions
