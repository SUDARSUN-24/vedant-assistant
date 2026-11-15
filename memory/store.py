"""CRUD for memories, reminders, notes and tasks. Use from one thread (the UI thread)."""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime

# Words too common to be useful when matching memories by keyword.
STOPWORDS = frozenset(
    "a about all also am an and any are as at be been but by can could did do does for from had "
    "has have how i if in into is it its just know like me my of on or our remember should so some "
    "tell than that the their them then there these they this to was we were what when where which "
    "who why will with would you your".split()
)


@dataclass(frozen=True)
class Memory:
    id: int
    content: str
    created_at: datetime


@dataclass(frozen=True)
class Reminder:
    id: int
    text: str
    due_at: datetime
    fired: bool
    created_at: datetime


@dataclass(frozen=True)
class Note:
    id: int
    content: str
    created_at: datetime


@dataclass(frozen=True)
class Task:
    id: int
    title: str
    done: bool
    created_at: datetime
    completed_at: datetime | None


def _stamp(moment: datetime | None = None) -> str:
    return (moment or datetime.now()).isoformat(timespec="seconds")


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def keywords(text: str) -> list[str]:
    """Distinct meaningful words of a query, lowercased, with a plural 's' trimmed."""
    found: list[str] = []
    for word in re.findall(r"[a-z0-9']+", text.lower()):
        word = word.strip("'")
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        if len(word) >= 3 and word not in STOPWORDS and word not in found:
            found.append(word)
    return found


class Store:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def close(self) -> None:
        self._conn.close()

    def _insert(self, sql: str, params: tuple) -> int:
        with self._conn:
            return int(self._conn.execute(sql, params).lastrowid)

    def _change(self, sql: str, params: tuple) -> bool:
        with self._conn:
            return self._conn.execute(sql, params).rowcount > 0

    # --- memories ------------------------------------------------------------------

    @staticmethod
    def _memory(row: sqlite3.Row) -> Memory:
        return Memory(row["id"], row["content"], _time(row["created_at"]))

    def add_memory(self, content: str) -> Memory:
        """Store a fact. Saving the same text again returns the existing memory."""
        content = content.strip()
        row = self._conn.execute(
            "SELECT * FROM memories WHERE lower(content) = lower(?)", (content,)
        ).fetchone()
        if row:
            return self._memory(row)
        new_id = self._insert("INSERT INTO memories (content, created_at) VALUES (?, ?)", (content, _stamp()))
        return self.get_memory(new_id)

    def get_memory(self, memory_id: int) -> Memory | None:
        row = self._conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        return self._memory(row) if row else None

    def list_memories(self, limit: int = 50) -> list[Memory]:
        """Newest first."""
        rows = self._conn.execute("SELECT * FROM memories ORDER BY id DESC LIMIT ?", (limit,))
        return [self._memory(r) for r in rows]

    def update_memory(self, memory_id: int, content: str) -> bool:
        return self._change("UPDATE memories SET content = ? WHERE id = ?", (content.strip(), memory_id))

    def delete_memory(self, memory_id: int) -> bool:
        return self._change("DELETE FROM memories WHERE id = ?", (memory_id,))

    def search_memories(self, query: str, limit: int = 5) -> list[Memory]:
        """Keyword match: memories containing the most query words first, newest breaking ties."""
        words = keywords(query)
        if not words:
            return []
        clause = " OR ".join("lower(content) LIKE ? ESCAPE '\\'" for _ in words)
        patterns = [
            "%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" for w in words
        ]
        rows = self._conn.execute(f"SELECT * FROM memories WHERE {clause}", patterns).fetchall()  # noqa: S608
        scored = [(sum(w in row["content"].lower() for w in words), row["id"], row) for row in rows]
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [self._memory(row) for _, _, row in scored[:limit]]

    def relevant_memories(self, query: str, limit: int = 5) -> list[Memory]:
        """What to show the AI: keyword matches first, then the newest memories as filler."""
        chosen = self.search_memories(query, limit)
        seen = {m.id for m in chosen}
        for memory in self.list_memories(limit):
            if len(chosen) >= limit:
                break
            if memory.id not in seen:
                chosen.append(memory)
        return chosen

    # --- reminders -----------------------------------------------------------------

    @staticmethod
    def _reminder(row: sqlite3.Row) -> Reminder:
        return Reminder(row["id"], row["text"], _time(row["due_at"]), bool(row["fired"]), _time(row["created_at"]))

    def add_reminder(self, text: str, due_at: datetime) -> Reminder:
        new_id = self._insert(
            "INSERT INTO reminders (text, due_at, created_at) VALUES (?, ?, ?)",
            (text.strip(), _stamp(due_at), _stamp()),
        )
        return self.get_reminder(new_id)

    def get_reminder(self, reminder_id: int) -> Reminder | None:
        row = self._conn.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
        return self._reminder(row) if row else None

    def list_reminders(self, include_fired: bool = False) -> list[Reminder]:
        """Soonest first."""
        where = "" if include_fired else "WHERE fired = 0"
        rows = self._conn.execute(f"SELECT * FROM reminders {where} ORDER BY due_at, id")  # noqa: S608
        return [self._reminder(r) for r in rows]

    def due_reminders(self, now: datetime | None = None) -> list[Reminder]:
        """Unfired reminders whose time has come (ISO timestamps sort correctly as text)."""
        rows = self._conn.execute(
            "SELECT * FROM reminders WHERE fired = 0 AND due_at <= ? ORDER BY due_at, id", (_stamp(now),)
        )
        return [self._reminder(r) for r in rows]

    def mark_reminder_fired(self, reminder_id: int) -> bool:
        return self._change("UPDATE reminders SET fired = 1 WHERE id = ?", (reminder_id,))

    def delete_reminder(self, reminder_id: int) -> bool:
        return self._change("DELETE FROM reminders WHERE id = ?", (reminder_id,))

    # --- notes ---------------------------------------------------------------------

    @staticmethod
    def _note(row: sqlite3.Row) -> Note:
        return Note(row["id"], row["content"], _time(row["created_at"]))

    def add_note(self, content: str) -> Note:
        new_id = self._insert("INSERT INTO notes (content, created_at) VALUES (?, ?)", (content.strip(), _stamp()))
        return self.get_note(new_id)

    def get_note(self, note_id: int) -> Note | None:
        row = self._conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        return self._note(row) if row else None

    def list_notes(self, limit: int = 50) -> list[Note]:
        """Newest first."""
        rows = self._conn.execute("SELECT * FROM notes ORDER BY id DESC LIMIT ?", (limit,))
        return [self._note(r) for r in rows]

    def update_note(self, note_id: int, content: str) -> bool:
        return self._change("UPDATE notes SET content = ? WHERE id = ?", (content.strip(), note_id))

    def delete_note(self, note_id: int) -> bool:
        return self._change("DELETE FROM notes WHERE id = ?", (note_id,))

    # --- tasks ---------------------------------------------------------------------

    @staticmethod
    def _task(row: sqlite3.Row) -> Task:
        return Task(row["id"], row["title"], bool(row["done"]), _time(row["created_at"]), _time(row["completed_at"]))

    def add_task(self, title: str) -> Task:
        new_id = self._insert("INSERT INTO tasks (title, created_at) VALUES (?, ?)", (title.strip(), _stamp()))
        return self.get_task(new_id)

    def get_task(self, task_id: int) -> Task | None:
        row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._task(row) if row else None

    def list_tasks(self, include_done: bool = False) -> list[Task]:
        """Oldest first, so the list reads in the order tasks were added."""
        where = "" if include_done else "WHERE done = 0"
        rows = self._conn.execute(f"SELECT * FROM tasks {where} ORDER BY id")  # noqa: S608
        return [self._task(r) for r in rows]

    def complete_task(self, task_id: int) -> bool:
        return self._change(
            "UPDATE tasks SET done = 1, completed_at = ? WHERE id = ? AND done = 0", (_stamp(), task_id)
        )

    def delete_task(self, task_id: int) -> bool:
        return self._change("DELETE FROM tasks WHERE id = ?", (task_id,))
