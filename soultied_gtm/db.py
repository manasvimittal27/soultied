"""SQLite storage.

SQLite is enough here: one founder, a few thousand events a week, zero ops.
The schema mirrors the starter-pack event shape so a real Soultied webhook
could later write into the same `events` table unchanged.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id        TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    role           TEXT NOT NULL CHECK (role IN ('A', 'B')),
    country        TEXT NOT NULL,
    timezone       TEXT NOT NULL,
    source         TEXT,
    consent_email  INTEGER NOT NULL DEFAULT 0,
    consent_push   INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL,
    scenario       TEXT NOT NULL,
    run_id         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS places (
    place_id       TEXT PRIMARY KEY,
    owner_id       TEXT NOT NULL REFERENCES users(user_id),
    partner_id     TEXT REFERENCES users(user_id),
    invite_token   TEXT UNIQUE NOT NULL,
    card_frame     TEXT NOT NULL DEFAULT 'terracotta',
    card_scene     TEXT NOT NULL DEFAULT 'night',
    card_title     TEXT NOT NULL,
    card_line      TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    scenario       TEXT NOT NULL,
    run_id         TEXT NOT NULL
);

-- One row per accepted event. dedupe_key enforces rule 5 (idempotency).
CREATE TABLE IF NOT EXISTS events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    event          TEXT NOT NULL,
    at             TEXT NOT NULL,
    place_id       TEXT,
    user_id        TEXT NOT NULL,
    country        TEXT,
    timezone       TEXT,
    source         TEXT,
    channel        TEXT,
    consent_json   TEXT NOT NULL DEFAULT '{}',
    payload_json   TEXT NOT NULL DEFAULT '{}',
    scenario       TEXT NOT NULL DEFAULT 'live',
    run_id         TEXT NOT NULL DEFAULT 'live',
    dedupe_key     TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_events_place ON events(place_id, event);
CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, event);

-- Duplicates and invalid events are kept, not silently dropped, so the
-- control room can show "ignored: duplicate" as proof the rule works.
CREATE TABLE IF NOT EXISTS event_rejections (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    dedupe_key     TEXT,
    event          TEXT,
    reason         TEXT NOT NULL,
    raw_json       TEXT NOT NULL,
    logged_at      TEXT NOT NULL,
    run_id         TEXT NOT NULL DEFAULT 'live'
);

-- Phase 3: every machine decision, with a reason a human can read.
CREATE TABLE IF NOT EXISTS decisions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    at             TEXT NOT NULL,
    place_id       TEXT,
    user_id        TEXT,
    trigger        TEXT NOT NULL,
    action         TEXT NOT NULL,   -- draft | block | defer | stop | skip
    reason         TEXT NOT NULL,
    run_id         TEXT NOT NULL DEFAULT 'live'
);

-- Stage 1+: everything the machine writes waits here for the founder.
CREATE TABLE IF NOT EXISTS outbox (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    kind           TEXT NOT NULL CHECK (kind IN ('reply','post','email','nudge','ig_comment')),
    target         TEXT NOT NULL,          -- post URL, community, channel or user id
    draft          TEXT NOT NULL,          -- current text (after founder edits)
    original_draft TEXT NOT NULL,          -- what the machine wrote, kept for learning
    why            TEXT NOT NULL,          -- human-readable reason it was drafted
    brand_pass     INTEGER NOT NULL,
    brand_reasons  TEXT NOT NULL DEFAULT '[]',
    status         TEXT NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending','approved','edited','rejected','posted','skipped')),
    mode           TEXT NOT NULL DEFAULT 'dry_run',   -- live | dry_run | template
    cost_usd       REAL NOT NULL DEFAULT 0,
    cost_inr       REAL NOT NULL DEFAULT 0,
    meta_json      TEXT NOT NULL DEFAULT '{}',        -- e.g. image paths, scores
    created_at     TEXT NOT NULL,
    decided_at     TEXT,
    run_id         TEXT NOT NULL DEFAULT 'live'
);
CREATE INDEX IF NOT EXISTS idx_outbox_status ON outbox(status, kind);

-- Stage 1: people who ASKED for email. The exact consent wording is stored.
CREATE TABLE IF NOT EXISTS optins (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    email            TEXT NOT NULL,
    consent_text     TEXT NOT NULL,
    source           TEXT NOT NULL,
    given_at         TEXT NOT NULL,
    unsubscribed_at  TEXT,
    unsubscribe_token TEXT UNIQUE NOT NULL
);

-- Phase 3: drafted messages and their path through lint + approval.
CREATE TABLE IF NOT EXISTS messages (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    place_id       TEXT,
    recipient_id   TEXT NOT NULL,
    channel        TEXT NOT NULL,
    trigger        TEXT NOT NULL,
    draft          TEXT NOT NULL,
    lint_passed    INTEGER,
    lint_reasons   TEXT,
    status         TEXT NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending','approved','rejected','sent','blocked','deferred')),
    send_after     TEXT,
    created_at     TEXT NOT NULL,
    decided_at     TEXT,
    tokens_in      INTEGER DEFAULT 0,
    tokens_out     INTEGER DEFAULT 0,
    cost_usd       REAL DEFAULT 0,
    run_id         TEXT NOT NULL DEFAULT 'live'
);
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """Open a connection with sane defaults (row access by name, FKs on)."""
    db_path = Path(path) if path else config.DB_PATH
    if str(db_path) != ":memory:":
        db_path.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: FastAPI may open a request's connection on one worker thread and close it on
    # another; each request still has its own connection. timeout: wait for a writer instead of failing.
    conn = sqlite3.connect(db_path, check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(db_path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")      # pages can read while the machine writes
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    _migrate_outbox_kinds(conn)
    conn.commit()


def _migrate_outbox_kinds(conn: sqlite3.Connection) -> None:
    """Older databases were created before Instagram comments existed, and SQLite can't change a
    CHECK constraint in place. Rebuild the outbox once, keeping every row and id."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='outbox'").fetchone()
    if not row or "ig_comment" in row[0]:
        return
    create = SCHEMA[SCHEMA.index("CREATE TABLE IF NOT EXISTS outbox"):]
    create = create[:create.index(");") + 2]
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")
        conn.execute("ALTER TABLE outbox RENAME TO outbox_before_ig")
        conn.execute(create)
        cols = ", ".join(r[1] for r in conn.execute("PRAGMA table_info(outbox_before_ig)"))
        conn.execute(f"INSERT INTO outbox ({cols}) SELECT {cols} FROM outbox_before_ig")
        conn.execute("DROP TABLE outbox_before_ig")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_outbox_status ON outbox(status, kind)")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def reset_run(conn: sqlite3.Connection, run_id: str) -> None:
    """Delete one simulation run so re-runs with the same id start clean."""
    for table in ("events", "event_rejections", "decisions", "messages", "outbox", "places", "users"):
        conn.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))
    conn.commit()


@contextmanager
def session(path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect(path)
    try:
        init_db(conn)
        yield conn
    finally:
        conn.close()
