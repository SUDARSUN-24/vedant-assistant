"""SQLite connection and schema migrations.

The schema version lives in SQLite's `PRAGMA user_version`. To change the schema, append a
new script to MIGRATIONS; never edit one that has shipped.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

MIGRATIONS: list[str] = [
    # 1 - initial schema
    """
    CREATE TABLE memories (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        content    TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE reminders (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        text       TEXT NOT NULL,
        due_at     TEXT NOT NULL,
        fired      INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    CREATE TABLE notes (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        content    TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE tasks (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        title        TEXT NOT NULL,
        done         INTEGER NOT NULL DEFAULT 0,
        created_at   TEXT NOT NULL,
        completed_at TEXT
    );
    """,
    # 2 - the reminder timer polls for unfired reminders that are due
    "CREATE INDEX idx_reminders_pending ON reminders (fired, due_at);",
]


class DatabaseError(Exception):
    """The database could not be opened or upgraded. The message is written for the user."""


def schema_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def migrate(conn: sqlite3.Connection) -> int:
    """Apply any migrations the database has not seen yet. Returns the resulting version."""
    current = schema_version(conn)
    if current > len(MIGRATIONS):
        raise DatabaseError(
            f"The database is at schema version {current}, but this build of VEDANT only knows "
            f"version {len(MIGRATIONS)}. It was probably created by a newer version of the app."
        )
    for version in range(current + 1, len(MIGRATIONS) + 1):
        script = f"BEGIN;\n{MIGRATIONS[version - 1]}\nPRAGMA user_version = {version};\nCOMMIT;"
        try:
            conn.executescript(script)
        except sqlite3.Error as exc:
            conn.rollback()
            raise DatabaseError(f"Database migration {version} failed: {exc}") from exc
    return schema_version(conn)


def connect(path: Path | str) -> sqlite3.Connection:
    """Open (creating if needed) the database at `path` and bring its schema up to date."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(str(path))
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not open the database at {path}: {exc}") from exc
    conn.row_factory = sqlite3.Row
    try:
        migrate(conn)
    except sqlite3.Error as exc:
        # SQLite opens anything; a damaged or foreign file only fails on the first query.
        conn.close()
        raise DatabaseError(
            f"The database at {path} could not be read ({exc}). "
            "Move or delete that file to start with a fresh one."
        ) from exc
    except DatabaseError:
        conn.close()
        raise
    return conn
