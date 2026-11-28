"""SQLite connection helper (stdlib sqlite3, WAL, foreign keys on).

One connection per request / worker thread; short transactions. All SQL in the code base
is parameterised: only fixed column names and placeholders are ever interpolated.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Iterable

from app.config import settings

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

TABLES: tuple[str, ...] = (
    "audit_log", "chat_messages", "chat_sessions", "agent_steps", "agent_runs", "discharge_summaries",
    "reminders", "followup_tasks", "reviews", "interventions", "intervention_plans", "risk_drivers",
    "risk_assessments", "encounters", "patients", "departments", "users", "app_meta",
)

_path_override: Path | None = None


class Connection(sqlite3.Connection):
    """sqlite3 connection with a small per-connection cache (for example the staff directory)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.cache: dict[str, Any] = {}


def configure(path: Path | str | None) -> None:
    """Point the application at another database file (used by tests)."""
    global _path_override
    _path_override = Path(path) if path is not None else None


def database_path() -> Path:
    return _path_override or settings.database_path


def connect(path: Path | str | None = None) -> Connection:
    target = Path(path) if path is not None else database_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: FastAPI may run a dependency and its endpoint on different
    # worker threads of the pool. A connection is still only used by one request at a time.
    conn = sqlite3.connect(str(target), timeout=30.0, factory=Connection, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.commit()


def reset(conn: sqlite3.Connection) -> None:
    """Drop every application table and recreate the schema."""
    conn.execute("PRAGMA foreign_keys = OFF")
    for table in TABLES:                       # fixed identifiers, never user input
        conn.execute(f"DROP TABLE IF EXISTS {table}")
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")
    init_schema(conn)


def is_seeded(conn: sqlite3.Connection) -> bool:
    try:
        row = conn.execute("SELECT value FROM app_meta WHERE key = 'seeded_at'").fetchone()
        return row is not None
    except sqlite3.OperationalError:
        return False


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    try:
        row = conn.execute("SELECT value FROM app_meta WHERE key = ?", (key,)).fetchone()
    except sqlite3.OperationalError:
        return None
    return row["value"] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO app_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def placeholders(values: Iterable[Any]) -> str:
    """'?,?,?' for an IN clause."""
    return ",".join("?" for _ in values)
