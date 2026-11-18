"""SQLite schema, migrations and store CRUD, including persistence across a restart."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

import pytest

from memory.db import MIGRATIONS, DatabaseError, connect, migrate, schema_version
from memory.store import Store, keywords


@pytest.fixture()
def store():
    s = Store(connect(":memory:"))
    yield s
    s.close()


# --- schema and migrations -----------------------------------------------------------


def test_fresh_database_gets_the_full_schema(tmp_path):
    conn = connect(tmp_path / "nested" / "vedant.db")
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"memories", "reminders", "notes", "tasks"} <= tables
    assert schema_version(conn) == len(MIGRATIONS)
    conn.close()


def test_migrate_upgrades_an_old_database_and_keeps_its_data():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(f"BEGIN;{MIGRATIONS[0]}PRAGMA user_version = 1;COMMIT;")
    conn.execute("INSERT INTO memories (content, created_at) VALUES ('old fact', '2026-01-01T00:00:00')")
    conn.commit()
    assert migrate(conn) == len(MIGRATIONS)
    assert migrate(conn) == len(MIGRATIONS)  # running again is a no-op
    assert [m.content for m in Store(conn).list_memories()] == ["old fact"]
    indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert "idx_reminders_pending" in indexes


def test_database_from_a_newer_app_is_refused():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    with pytest.raises(DatabaseError, match="newer version"):
        migrate(conn)


def test_damaged_database_file_is_a_database_error(tmp_path):
    path = tmp_path / "vedant.db"
    path.write_bytes(b"this is not a sqlite database, " * 40)
    with pytest.raises(DatabaseError, match="could not be read"):  # main.py falls back to in-memory on this
        connect(path)
    path.unlink()  # the failed attempt must not keep the file locked


def test_everything_survives_a_restart(tmp_path):
    path = tmp_path / "vedant.db"
    first = Store(connect(path))
    first.add_memory("my dog is called Rex")
    first.add_note("ideas for the garden")
    first.add_task("renew passport")
    first.add_reminder("call Sam", datetime(2030, 1, 1, 9, 0))
    first.close()

    second = Store(connect(path))  # a new process would do exactly this
    assert [m.content for m in second.list_memories()] == ["my dog is called Rex"]
    assert [n.content for n in second.list_notes()] == ["ideas for the garden"]
    assert [t.title for t in second.list_tasks()] == ["renew passport"]
    reminder = second.list_reminders()[0]
    assert (reminder.text, reminder.due_at, reminder.fired) == ("call Sam", datetime(2030, 1, 1, 9, 0), False)
    second.close()


# --- memories ----------------------------------------------------------------------


def test_memory_crud(store):
    memory = store.add_memory("  I take my coffee black  ")
    assert memory.content == "I take my coffee black"
    assert isinstance(memory.created_at, datetime)
    assert store.get_memory(memory.id) == memory
    assert store.update_memory(memory.id, "I take my coffee with milk")
    assert store.get_memory(memory.id).content == "I take my coffee with milk"
    assert store.delete_memory(memory.id)
    assert store.get_memory(memory.id) is None
    assert not store.delete_memory(memory.id)


def test_duplicate_memory_is_not_stored_twice(store):
    first = store.add_memory("My birthday is in May")
    again = store.add_memory("my birthday is in may")
    assert again.id == first.id
    assert len(store.list_memories()) == 1


def test_keywords_drop_stopwords_and_plurals():
    assert keywords("What do you remember about my dogs?") == ["dog"]
    assert keywords("the of and a") == []


def test_search_ranks_by_keyword_hits(store):
    store.add_memory("My dog Rex likes long walks")
    store.add_memory("My sister lives in Pune")
    store.add_memory("Rex is a labrador and my best dog")
    assert [m.content for m in store.search_memories("sister")] == ["My sister lives in Pune"]
    hits = store.search_memories("tell me about my dog Rex and the labrador")
    assert hits[0].content == "Rex is a labrador and my best dog"  # three hits beats two
    assert len(hits) == 2
    assert store.search_memories("quantum physics") == []
    assert store.search_memories("") == []


def test_search_treats_like_wildcards_literally(store):
    store.add_memory("discount is 100% on mondays")
    store.add_memory("the file is called my_notes")
    assert store.search_memories("100%")[0].content.startswith("discount")
    assert store.search_memories("50%") == []
    assert store.search_memories("my_notes")[0].content.endswith("my_notes")
    assert store.search_memories("myxnotes") == []


def test_relevant_memories_fills_with_recent_ones(store):
    for fact in ("I live in Pune", "my car is red", "I work as a designer", "I like jazz"):
        store.add_memory(fact)
    chosen = [m.content for m in store.relevant_memories("what colour is my car", limit=3)]
    assert chosen[0] == "my car is red"
    assert chosen[1:] == ["I like jazz", "I work as a designer"]
    assert store.relevant_memories("anything", limit=0) == []


# --- reminders ---------------------------------------------------------------------


def test_reminder_lifecycle(store):
    now = datetime(2026, 11, 16, 12, 0, 0)
    past = store.add_reminder("stand up", now - timedelta(minutes=1))
    exact = store.add_reminder("drink water", now)
    future = store.add_reminder("call Sam", now + timedelta(hours=1))
    assert [r.id for r in store.due_reminders(now)] == [past.id, exact.id]
    assert store.mark_reminder_fired(past.id)
    assert [r.id for r in store.due_reminders(now)] == [exact.id]
    assert [r.id for r in store.list_reminders()] == [exact.id, future.id]
    assert len(store.list_reminders(include_fired=True)) == 3
    assert store.get_reminder(past.id).fired is True
    assert store.delete_reminder(future.id)
    assert store.get_reminder(future.id) is None


# --- notes -------------------------------------------------------------------------


def test_note_crud(store):
    first = store.add_note("buy a whiteboard")
    second = store.add_note("book title: Dune")
    assert [n.id for n in store.list_notes()] == [second.id, first.id]  # newest first
    assert store.update_note(first.id, "buy two whiteboards")
    assert store.get_note(first.id).content == "buy two whiteboards"
    assert store.delete_note(second.id)
    assert [n.id for n in store.list_notes()] == [first.id]
    assert not store.update_note(999, "nope")


# --- tasks -------------------------------------------------------------------------


def test_task_crud(store):
    a = store.add_task("renew passport")
    b = store.add_task("water plants")
    assert [t.title for t in store.list_tasks()] == ["renew passport", "water plants"]
    assert store.complete_task(a.id)
    assert not store.complete_task(a.id)  # already done
    assert not store.complete_task(999)
    done = store.get_task(a.id)
    assert done.done and isinstance(done.completed_at, datetime)
    assert [t.id for t in store.list_tasks()] == [b.id]
    assert [t.id for t in store.list_tasks(include_done=True)] == [a.id, b.id]
    assert store.delete_task(b.id)
    assert store.list_tasks() == []
