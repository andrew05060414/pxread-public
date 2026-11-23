"""SQLite access: connection helper, schema bootstrap, clock.

One truth per fact, UTC-naive timestamps everywhere (same convention as
upstream): services write ``utcnow()`` into ``created_at``/``updated_at`` and
nothing stores a timezone.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from importlib import resources
from pathlib import Path

SCHEMA_VERSION = 1


def utcnow() -> str:
    """Naive UTC timestamp, seconds precision, ISO format."""
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    applied = {
        row[0]
        for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
        if _migrations_table_exists(conn)
    } if _migrations_table_exists(conn) else set()
    if SCHEMA_VERSION in applied:
        return
    ddl = resources.files("app").joinpath("schema.sql").read_text(encoding="utf-8")
    conn.executescript(ddl)
    conn.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        (SCHEMA_VERSION, utcnow()),
    )
    conn.commit()


def _migrations_table_exists(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    return row is not None
