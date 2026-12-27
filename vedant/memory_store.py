"""100% local, private long-term memory backed by SQLite + FTS5 (built into Python, zero
extra RAM or cloud storage).

Stores three layers:
1. Structured personal facts & preferences (auto-learned + explicit `remember`), with
   deduplication and contradiction updates (e.g. changing favorite game updates the old entry).
2. Full conversation archive indexed with FTS5 BM25 for instant (<2 ms) semantic-style
   keyword recall across weeks of chats.
3. Rolling session summary for turns that scroll past the live chat window, so Vedant never
   loses track of what you started talking about earlier in a long conversation.

Also provides a local Privacy Shield (`redact_secrets`) to mask API keys, passwords, and
payment card numbers before any prompt leaves the laptop.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path

from rapidfuzz import fuzz

from .settings import DATA

log = logging.getLogger("vedant.memory_store")

DB_PATH = DATA / "memory.db"

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being", "am",
    "i", "me", "my", "mine", "you", "your", "we", "our", "it", "its", "they", "them",
    "this", "that", "these", "those", "here", "there", "what", "which", "who", "when",
    "where", "why", "how", "do", "does", "did", "done", "can", "could", "would", "should",
    "will", "just", "please", "pls", "hey", "hi", "hello", "ok", "okay", "yeah", "yes", "no",
    "vedant", "about", "with", "from", "into", "onto", "for", "of", "in", "on", "at", "to",
    "by", "as", "or", "and", "but", "not", "so", "if", "then", "than", "too", "very", "really",
    "tell", "say", "said", "ask", "asked", "remember", "recall", "earlier", "before", "again",
}


def _fts_query(text: str) -> str:
    """Turn free text into a safe FTS5 OR query."""
    raw = re.findall(r"[A-Za-z0-9_]+", (text or "").lower())
    terms = [w for w in raw if w not in _STOPWORDS and len(w) >= 2]
    if not terms:
        terms = [w for w in raw if len(w) >= 2]
    # Keep distinct terms, capped so huge messages don't bloat FTS5.
    uniq = list(dict.fromkeys(terms))[:12]
    if not uniq:
        return ""
    return " OR ".join(f'"{t}"' for t in uniq)


# ------------------------------------------------------------------ Local Privacy Shield
_API_KEY_PATTERNS = [
    re.compile(r"\bAIza[0-9A-Za-z_\-]{25,}\b"),
    re.compile(r"\bsk-(?:proj-|or-v1-)?[0-9A-Za-z_\-]{20,}\b"),
    re.compile(r"\bgsk_[0-9A-Za-z_\-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[0-9A-Za-z]{20,}\b"),
    re.compile(r"\bxox[baprs]-[0-9A-Za-z\-]{15,}\b"),
    re.compile(r"\bBearer\s+[0-9A-Za-z_\-\.]{20,}\b"),
]
# Also "password for Netflix is ...": saved notes are usually worded that way.
_FOR_WHAT = r"(?:\s+(?:for|to|of|on)\s+[^.,;:=\n]{1,40}?)?"
_PW_PATTERN = re.compile(
    r"(\b(?:my\s+)?(?:password|passcode|pin\s+code|secret\s+key|api\s+key)" + _FOR_WHAT
    + r"\s*(?:\bis\b|=|:)\s*)([^\s,;]{4,})",
    re.I,
)
# A bare "PIN" only counts with digits after it ("the pin is broken" is not a secret).
_PIN_PATTERN = re.compile(r"(\bpin" + _FOR_WHAT + r"\s*(?:\bis\b|=|:)\s*)(\d{4,8})\b", re.I)
_CARD_CANDIDATE = re.compile(r"(?<!\d)(?:\d[ \-]?){13,19}(?!\d)")


def _luhn_ok(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def redact_secrets(text: str) -> str:
    """Mask obvious API keys, explicit passwords, and Luhn-valid card numbers locally
    before sending text to any external AI provider."""
    if not text:
        return text
    out = text
    for pat in _API_KEY_PATTERNS:
        out = pat.sub("[REDACTED_KEY]", out)
    out = _PW_PATTERN.sub(r"\1[REDACTED_SECRET]", out)
    out = _PIN_PATTERN.sub(r"\1[REDACTED_SECRET]", out)

    def _mask_card(m: re.Match) -> str:
        raw = m.group(0)
        digits = re.sub(r"\D", "", raw)
        return "[REDACTED_CARD]" if _luhn_ok(digits) else raw

    out = _CARD_CANDIDATE.sub(_mask_card, out)
    return out


def shield(text: str, settings=None) -> str:
    """`redact_secrets`, unless the user turned "privacy_redact" off. Use it on anything from
    memory that goes to an AI provider, and before cutting the text short: half a key no
    longer looks like a key."""
    if settings is not None and not settings.get("privacy_redact", True):
        return text
    return redact_secrets(text)


# ------------------------------------------------------------------ Local Auto-Learning
_COMMAND_START = re.compile(
    r"^\s*(?:open|close|play|search|find|delete|move|set|run|start|launch|check|show|"
    r"list|tell|ask|message|text|click|type|scroll|volume|brightness|remind|timer)\b",
    re.I,
)
_EPHEMERAL = re.compile(r"\b(this|that|right now|today|tonight|error|bug|screen|page|window)\b", re.I)


def extract_facts(text: str) -> list[tuple[str, str, str]]:
    """Locally extract durable personal facts/preferences from natural speech (0 API calls).
    Returns list of (category, key_hint, fact_text)."""
    s = (text or "").strip()
    if not s or len(s) > 350 or s.endswith("?") or _COMMAND_START.match(s):
        return []
    out: list[tuple[str, str, str]] = []

    def clean(val: str) -> str:
        return re.sub(r"\s+", " ", val).strip(" .,!?;:\"'")

    # Name
    m = re.search(
        r"\b(?:my name is|call me)\s+([A-Za-z][A-Za-z '\-]{1,35}?)(?:\s+(?:and|but|so)\b|[.!?,;]|$)",
        s, re.I,
    )
    if m and m.group(1).lower() not in ("back", "later", "when", "if", "a", "the"):
        name = clean(m.group(1))
        if name:
            out.append(("profile", "user_name", f"User's name is {name}"))

    # Location
    m = re.search(
        r"\b(?:i live in|i'?m from|i am from|i'?m based in)\s+([A-Za-z][A-Za-z ,'\-]{1,45}?)(?:\s+(?:and|but|so)\b|[.!?;]|$)",
        s, re.I,
    )
    if m:
        loc = clean(m.group(1))
        if loc:
            out.append(("profile", "location", f"Lives in {loc}"))

    # Study / Work
    m = re.search(r"\b(i study(?:\s+at|\s+in)?|i work(?:\s+at|\s+as|\s+in)?)\s+([^.!?\n]{2,60})", s, re.I)
    if m:
        phrase = clean(m.group(0))
        if phrase:
            out.append(("profile", "work_study", phrase[0].upper() + phrase[1:]))

    # Favorite X is Y
    m = re.search(r"\bmy favou?rite\s+([a-z][a-z ]{1,25}?)\s+(?:is|are)\s+([^.!?\n]{2,60})", s, re.I)
    if m:
        topic = clean(m.group(1)).lower()
        val = clean(m.group(2))
        if topic and val:
            out.append(("preference", f"fav:{topic}", f"Favorite {topic} is {val}"))

    # Diet / allergies
    m = re.search(r"\b(?:i'?m|i am)\s+(vegetarian|vegan|pescatarian|lactose intolerant|gluten[- ]free)\b", s, re.I)
    if m:
        out.append(("profile", "diet", f"User is {m.group(1).lower()}"))
    m = re.search(r"\b(?:i'?m|i am)\s+allergic to\s+([^.!?\n]{2,50})", s, re.I)
    if m:
        val = clean(m.group(1))
        if val:
            out.append(("profile", f"allergy:{val.lower()[:20]}", f"Allergic to {val}"))

    # Durable likes / dislikes / preferences (skip ephemeral UI remarks)
    m = re.search(r"\b(i (?:really )?(?:love|prefer|hate|dislike)|i always use)\s+([^.!?\n]{3,60})", s, re.I)
    if m and not _EPHEMERAL.search(m.group(2)):
        phrase = clean(m.group(0))
        if phrase:
            out.append(("preference", "", phrase[0].upper() + phrase[1:]))

    # People / relationships ("my sister's name is Ploy", "my friend Tom uses LINE")
    m = re.search(
        r"\bmy\s+(mom|mum|mother|dad|father|brother|sister|friend|best friend|girlfriend|boyfriend|partner|boss)\s*"
        r"(?:'s name is|is named|is called|is)\s+([A-Za-z][A-Za-z .'-]{1,35})",
        s, re.I,
    )
    if m:
        rel = m.group(1).lower()
        who = clean(m.group(2))
        if who and who.lower() not in ("not", "very", "so", "in", "at", "here", "there"):
            out.append(("person", f"rel:{rel}:{who.lower()}", f"User's {rel} is {who}"))

    return out


_EVENT_PATTERN = re.compile(
    r"\b(?:i have|there'?s|got|my)\s+(?:an?\s+)?(?:[a-z0-9'\-]+\s+){0,3}"
    r"(exam|test|quiz|midterm|final|interview|meeting|appointment|flight|presentation|deadline|assignment|submission|demo)"
    r"([^.!?\n]{0,60}?\b(?:tomorrow|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"next week|next month|at \d{1,2}(?::\d{2})?\s*(?:am|pm)?|on \w+ \d{1,2})\b[^.!?\n]{0,30})",
    re.I,
)


def extract_events(text: str) -> list[str]:
    """Detect time-bound commitments/deadlines mentioned naturally (0 API calls), so Vedant
    can save them and proactively offer to set a reminder."""
    s = (text or "").strip()
    if not s or len(s) > 350 or s.endswith("?") or _COMMAND_START.match(s):
        return []
    found: list[str] = []
    for m in _EVENT_PATTERN.finditer(s):
        phrase = re.sub(r"\s+", " ", m.group(0)).strip(" .,!?;:\"'")
        if phrase:
            found.append(phrase[0].upper() + phrase[1:])
    return list(dict.fromkeys(found))


# ------------------------------------------------------------------ SQLite + FTS5 Store
class MemoryStore:
    def __init__(self, path: Path = DB_PATH):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._ready = False

    def _conn(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        if not self._ready:
            conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT 'general',
                    key_hint TEXT NOT NULL DEFAULT '',
                    fact TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    hits INTEGER NOT NULL DEFAULT 0
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(fact, category);
                CREATE TABLE IF NOT EXISTS exchanges (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT '',
                    user_text TEXT NOT NULL,
                    reply_text TEXT NOT NULL,
                    tools TEXT NOT NULL DEFAULT ''
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS exchanges_fts USING fts5(user_text, reply_text, tools);
                CREATE TABLE IF NOT EXISTS kv (
                    k TEXT PRIMARY KEY,
                    v TEXT NOT NULL
                );
                """
            )
            self._ready = True
        return conn

    def migrate_legacy(self, notes_path: Path | None = None, log_path: Path | None = None) -> None:
        """One-time import of existing memory.json and conversations.jsonl into SQLite."""
        with self._lock:
            with self._conn() as conn:
                if notes_path and notes_path.exists():
                    done = conn.execute("SELECT 1 FROM kv WHERE k = 'migrated_notes'").fetchone()
                    if not done:
                        try:
                            notes = json.loads(notes_path.read_text(encoding="utf-8"))
                        except (OSError, ValueError):
                            notes = []
                        for n in notes if isinstance(notes, list) else []:
                            if isinstance(n, str) and n.strip():
                                self._add_fact_conn(conn, n.strip(), "general", "")
                        conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES ('migrated_notes', '1')")
                if log_path and log_path.exists():
                    done = conn.execute("SELECT 1 FROM kv WHERE k = 'migrated_log'").fetchone()
                    if not done:
                        try:
                            lines = log_path.read_text(encoding="utf-8").splitlines()[-2000:]
                        except OSError:
                            lines = []
                        for line in lines:
                            try:
                                e = json.loads(line)
                            except ValueError:
                                continue
                            if isinstance(e, dict) and e.get("user"):
                                self._log_exchange_conn(
                                    conn,
                                    str(e.get("user", "")),
                                    str(e.get("reply", "")),
                                    str(e.get("source", "")),
                                    e.get("tools") or [],
                                    ts=str(e.get("t", "")),
                                )
                        conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES ('migrated_log', '1')")

    # ----- facts -----
    def _add_fact_conn(self, conn: sqlite3.Connection, fact: str, category: str, key_hint: str) -> str:
        fact = fact.strip()
        if not fact:
            return ""
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        # 1. Exact key_hint match -> update in place (handles preference/profile changes cleanly)
        if key_hint:
            row = conn.execute(
                "SELECT id FROM facts WHERE category = ? AND key_hint = ?", (category, key_hint)
            ).fetchone()
            if row:
                fid = row["id"]
                conn.execute("UPDATE facts SET fact = ?, updated_at = ? WHERE id = ?", (fact, now, fid))
                conn.execute("DELETE FROM facts_fts WHERE rowid = ?", (fid,))
                conn.execute("INSERT INTO facts_fts(rowid, fact, category) VALUES (?, ?, ?)", (fid, fact, category))
                return "updated"
        # 2. Fuzzy duplicate check against existing facts
        rows = conn.execute("SELECT id, fact, category FROM facts").fetchall()
        low = fact.lower()
        for r in rows:
            if r["fact"].lower() == low or fuzz.ratio(low, r["fact"].lower()) >= 88:
                fid = r["id"]
                conn.execute("UPDATE facts SET fact = ?, updated_at = ? WHERE id = ?", (fact, now, fid))
                conn.execute("DELETE FROM facts_fts WHERE rowid = ?", (fid,))
                conn.execute("INSERT INTO facts_fts(rowid, fact, category) VALUES (?, ?, ?)",
                             (fid, fact, r["category"]))
                return "updated"
        # 3. Insert new fact
        cur = conn.execute(
            "INSERT INTO facts(category, key_hint, fact, updated_at) VALUES (?, ?, ?, ?)",
            (category, key_hint, fact, now),
        )
        conn.execute("INSERT INTO facts_fts(rowid, fact, category) VALUES (?, ?, ?)",
                     (cur.lastrowid, fact, category))
        return "added"

    def add_fact(self, fact: str, category: str = "general", key_hint: str = "") -> str:
        with self._lock:
            with self._conn() as conn:
                return self._add_fact_conn(conn, fact, category, key_hint)

    def all_facts(self, limit: int = 200) -> list[str]:
        with self._lock:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT fact FROM facts ORDER BY updated_at DESC, id DESC LIMIT ?", (limit,)
                ).fetchall()
                return [r["fact"] for r in rows]

    def facts_by_category(self, category: str, limit: int = 10) -> list[str]:
        with self._lock:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT fact FROM facts WHERE category = ? ORDER BY updated_at DESC, id DESC LIMIT ?",
                    (category, limit),
                ).fetchall()
                return [r["fact"] for r in rows]

    def forget_facts(self, query: str) -> int:
        q = (query or "").strip().lower()
        with self._lock:
            with self._conn() as conn:
                if q == "everything":
                    n = conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
                    conn.execute("DELETE FROM facts")
                    conn.execute("DELETE FROM facts_fts")
                    return int(n)
                rows = conn.execute("SELECT id, fact FROM facts").fetchall()
                gone = [r["id"] for r in rows if q in r["fact"].lower()]
                for fid in gone:
                    conn.execute("DELETE FROM facts WHERE id = ?", (fid,))
                    conn.execute("DELETE FROM facts_fts WHERE rowid = ?", (fid,))
                return len(gone)

    def search_facts(self, query: str, limit: int = 8) -> list[str]:
        fts = _fts_query(query)
        with self._lock:
            with self._conn() as conn:
                if not fts:
                    return self.all_facts(limit)
                try:
                    rows = conn.execute(
                        "SELECT f.id, f.fact FROM facts_fts ft JOIN facts f ON f.id = ft.rowid "
                        "WHERE facts_fts MATCH ? ORDER BY bm25(facts_fts) LIMIT ?",
                        (fts, limit),
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []
                if rows:
                    ids = [(r["id"],) for r in rows]
                    conn.executemany("UPDATE facts SET hits = hits + 1 WHERE id = ?", ids)
                    return [r["fact"] for r in rows]
                # Fallback substring search for very short/symbol terms (e.g. "C#")
                q = (query or "").strip().lower()
                if q:
                    all_rows = conn.execute("SELECT fact FROM facts ORDER BY updated_at DESC").fetchall()
                    return [r["fact"] for r in all_rows if q in r["fact"].lower()][:limit]
                return []

    # ----- conversations -----
    def _log_exchange_conn(self, conn: sqlite3.Connection, user: str, reply: str, source: str,
                           tools: list[str] | None, ts: str = "") -> None:
        ts = ts or datetime.now().astimezone().isoformat(timespec="seconds")
        tool_str = "; ".join(tools or [])[:600]
        cur = conn.execute(
            "INSERT INTO exchanges(ts, source, user_text, reply_text, tools) VALUES (?, ?, ?, ?, ?)",
            (ts, source, user, reply, tool_str),
        )
        conn.execute(
            "INSERT INTO exchanges_fts(rowid, user_text, reply_text, tools) VALUES (?, ?, ?, ?)",
            (cur.lastrowid, user, reply, tool_str),
        )

    def log_exchange(self, user: str, reply: str, source: str = "", tools: list[str] | None = None) -> None:
        with self._lock:
            with self._conn() as conn:
                self._log_exchange_conn(conn, user, reply, source, tools)

    def search_exchanges(self, query: str = "", days: int = 90, limit: int = 10) -> list[dict]:
        since = (datetime.now().astimezone() - timedelta(days=max(1, days))).isoformat(timespec="seconds")
        fts = _fts_query(query)
        with self._lock:
            with self._conn() as conn:
                if fts:
                    try:
                        rows = conn.execute(
                            "SELECT e.ts, e.user_text, e.reply_text, e.source FROM exchanges_fts ft "
                            "JOIN exchanges e ON e.id = ft.rowid "
                            "WHERE exchanges_fts MATCH ? AND e.ts >= ? "
                            "ORDER BY bm25(exchanges_fts) LIMIT ?",
                            (fts, since, limit),
                        ).fetchall()
                        return [dict(r) for r in rows]
                    except sqlite3.OperationalError:
                        pass
                rows = conn.execute(
                    "SELECT ts, user_text, reply_text, source FROM exchanges "
                    "WHERE ts >= ? ORDER BY id DESC LIMIT ?",
                    (since, limit),
                ).fetchall()
                return [dict(r) for r in reversed(rows)]

    # ----- rolling session summary -----
    def get_session_summary(self) -> list[str]:
        with self._lock:
            with self._conn() as conn:
                row = conn.execute("SELECT v FROM kv WHERE k = 'session_summary'").fetchone()
                if not row:
                    return []
                try:
                    data = json.loads(row["v"])
                    return data if isinstance(data, list) else []
                except ValueError:
                    return []

    def append_session_summary(self, user_text: str, reply_text: str, max_items: int = 15) -> None:
        u = re.sub(r"\s+", " ", (user_text or "")).strip()[:120]
        r = re.sub(r"\s+", " ", (reply_text or "")).strip()[:120]
        if not u:
            return
        line = f"User: {u} -> Vedant: {r}" if r else f"User: {u}"
        with self._lock:
            items = self.get_session_summary()
            items.append(line)
            items = items[-max_items:]
            with self._conn() as conn:
                conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES ('session_summary', ?)",
                             (json.dumps(items, ensure_ascii=False),))

    def clear_session_summary(self) -> None:
        with self._lock:
            with self._conn() as conn:
                conn.execute("DELETE FROM kv WHERE k = 'session_summary'")

    # ----- automatic relevant-memory context for every turn -----
    def relevant_context(self, query: str, exclude_users: set[str] | None = None,
                         limit_facts: int = 5, limit_exchanges: int = 4, clean=redact_secrets) -> str:
        """Return a short, token-light memory block of past exchanges/facts relevant to
        `query`, excluding messages already present in the live conversation window.
        `clean` masks secrets, because this block is sent to an AI provider."""
        if not (query or "").strip():
            return ""
        excluded = {u.strip().lower() for u in (exclude_users or set()) if u}
        exchanges = [
            e for e in self.search_exchanges(query, days=180, limit=limit_exchanges + len(excluded))
            if e["user_text"].strip().lower() not in excluded
        ][:limit_exchanges]
        facts = self.search_facts(query, limit=limit_facts)
        lines: list[str] = []
        if facts:
            lines.append("Matching facts about user: " + "; ".join(clean(f) for f in facts))
        for e in exchanges:
            when = e["ts"][:16].replace("T", " ")
            lines.append(f"[{when}] User: {clean(e['user_text'])[:140]} | Vedant: {clean(e['reply_text'])[:140]}")
        block = "\n".join(lines)
        return block[:1000]


DEFAULT_STORE = MemoryStore(DB_PATH)
