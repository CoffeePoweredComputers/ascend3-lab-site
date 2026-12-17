"""SQLite schema, migrations and connections.

One file, /data/reading.db. The deploy runner starts a new build on a scratch
port while the old container is still serving, and both mount the same /data,
so migrations are additive only and run under a write lock: two processes
starting at once is the normal case, not an accident.

Points, streaks, freezes, ranks and altitude are not stored. They are worked
out from these rows each time (scoring.py).
"""

from __future__ import annotations

import os
import sqlite3
import time
from contextlib import contextmanager
from typing import Iterator

from reading import config

BUSY_TIMEOUT_SECONDS = 15.0
KEEP_BACKUPS = 14
BACKUP_EVERY_SECONDS = 24 * 3600

# Enum-like columns (genai, event type) are validated in the app rather than
# with CHECK, so a new value needs no table rebuild.
MIGRATIONS = [
    """
    -- Someone who pressed Join. The gate decides who may reach the tool at all.
    CREATE TABLE member (
        id           INTEGER PRIMARY KEY,
        email        TEXT NOT NULL UNIQUE,
        uid          TEXT NOT NULL DEFAULT '',
        display_name TEXT NOT NULL,
        discord_id   TEXT,
        joined_at    TEXT NOT NULL,
        active       INTEGER NOT NULL DEFAULT 1
    );
    -- A row per change. The goal for a week is the latest row at or before it.
    CREATE TABLE goal (
        member_id  INTEGER NOT NULL REFERENCES member(id),
        week_start TEXT NOT NULL,
        n          INTEGER NOT NULL,
        set_at     TEXT NOT NULL,
        PRIMARY KEY (member_id, week_start)
    );
    -- One row per paper for the whole lab. title_key is the normalised title,
    -- which is how a paper with no identifier is recognised again.
    CREATE TABLE paper (
        id          INTEGER PRIMARY KEY,
        doi         TEXT UNIQUE,
        arxiv_id    TEXT UNIQUE,
        title       TEXT NOT NULL,
        authors     TEXT NOT NULL DEFAULT '',
        year        INTEGER,
        venue       TEXT NOT NULL DEFAULT '',
        url         TEXT NOT NULL DEFAULT '',
        title_key   TEXT NOT NULL,
        meta_source TEXT NOT NULL DEFAULT 'typed',
        added_by    INTEGER NOT NULL REFERENCES member(id),
        added_at    TEXT NOT NULL
    );
    CREATE INDEX paper_title_key ON paper(title_key);
    -- One member's reflection on one paper. reflected_at is the server's clock
    -- when it was first saved and never changes: it decides the week.
    -- genai: none or used. It is shown to nobody but its author.
    CREATE TABLE entry (
        id           INTEGER PRIMARY KEY,
        member_id    INTEGER NOT NULL REFERENCES member(id),
        paper_id     INTEGER NOT NULL REFERENCES paper(id),
        note         TEXT NOT NULL DEFAULT '',
        r_claim      TEXT NOT NULL,
        r_critique   TEXT NOT NULL,
        r_use        TEXT NOT NULL,
        reflected_at TEXT NOT NULL,
        genai        TEXT NOT NULL,
        genai_note   TEXT NOT NULL DEFAULT '',
        must_read    INTEGER NOT NULL DEFAULT 0,
        must_read_at TEXT,
        void_at      TEXT,
        void_by      TEXT,
        void_reason  TEXT NOT NULL DEFAULT '',
        UNIQUE (member_id, paper_id)
    );
    CREATE INDEX entry_paper ON entry(paper_id);
    -- "This person should read it."
    CREATE TABLE tag (
        id               INTEGER PRIMARY KEY,
        entry_id         INTEGER NOT NULL REFERENCES entry(id),
        tagged_member_id INTEGER NOT NULL REFERENCES member(id),
        created_at       TEXT NOT NULL,
        UNIQUE (entry_id, tagged_member_id)
    );
    -- Weeks the PI switches off for everyone.
    CREATE TABLE lab_break (
        week_start TEXT PRIMARY KEY,
        label      TEXT NOT NULL DEFAULT '',
        set_by     TEXT NOT NULL
    );
    -- What the Discord bot reads. id is its cursor, so ids are never reused.
    -- A timed event carries a dedupe_key, so two containers emit it once.
    CREATE TABLE event (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        at         TEXT NOT NULL,
        type       TEXT NOT NULL,
        dedupe_key TEXT UNIQUE,
        payload    TEXT NOT NULL
    );
    """,
    """
    -- Papers a reader means to read. No reflection, no points, nothing for
    -- the bot: logging the paper is what counts, and takes it off this list.
    CREATE TABLE to_read (
        member_id INTEGER NOT NULL REFERENCES member(id),
        paper_id  INTEGER NOT NULL REFERENCES paper(id),
        added_at  TEXT NOT NULL,
        PRIMARY KEY (member_id, paper_id)
    );
    """,
]


def _migrate(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA user_version").fetchone()[0] >= len(MIGRATIONS):
        return
    # Take the write lock before re-reading the version: the other starting
    # process may have migrated while this one waited.
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for i in range(version, len(MIGRATIONS)):
            for statement in _statements(MIGRATIONS[i]):
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {i + 1}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _statements(script: str) -> list[str]:
    """Split a migration into statements. executescript() would commit the
    surrounding transaction, which is the lock this relies on."""
    lines = [line for line in script.splitlines() if not line.strip().startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


def connect() -> sqlite3.Connection:
    path = config.db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init() -> None:
    conn = connect()
    try:
        _migrate(conn)
    finally:
        conn.close()


def prepare() -> None:
    """At startup, before anything is written: keep everything this process
    creates, and the data folder itself, readable by its owner alone. The
    runner makes the folder with the default mode, and the server has other
    users."""
    os.umask(0o077)
    directory = config.data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass  # not ours to change; the files inside are still 0600
    init()


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    """One transaction per request. BEGIN IMMEDIATE so a writer queues for the
    lock up front instead of failing halfway through on an upgrade."""
    conn = connect()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def maybe_backup() -> bool:
    """Copy the database to /data/backups at most once a day, keeping the
    newest KEEP_BACKUPS. Same disk only: it guards against a bad edit, not
    against losing the server."""
    directory = config.backup_dir()
    directory.mkdir(parents=True, exist_ok=True)
    existing = sorted(directory.glob("reading-*.db"))
    if existing and time.time() - existing[-1].stat().st_mtime < BACKUP_EVERY_SECONDS:
        return False
    target = directory / f"reading-{time.strftime('%Y%m%d-%H%M%S')}.db"
    conn = connect()
    try:
        conn.execute("VACUUM INTO ?", (str(target),))
    except sqlite3.Error:
        return False  # the other container got there first, or the disk is full
    finally:
        conn.close()
    for old in sorted(directory.glob("reading-*.db"))[:-KEEP_BACKUPS]:
        old.unlink(missing_ok=True)
    return True
