"""SQLite schema, migrations and connections.

One file, /data/compensation.db. The deploy runner starts a new build on a
scratch port while the old container is still serving, and both mount the same
/data, so migrations are additive only and run under a write lock: two
processes starting at once is the normal case, not an accident.

This database links study participant ids to how each person is reached. It
stays on the server: never in git, never in Firestore, never in an email.
"""

from __future__ import annotations

import os
import sqlite3
import time
from contextlib import contextmanager
from typing import Iterator

from compensation import config

BUSY_TIMEOUT_SECONDS = 15.0
KEEP_BACKUPS = 14
BACKUP_EVERY_SECONDS = 24 * 3600

# Enum-like columns (state, comp_type, action) are validated in the app rather
# than with CHECK, so a new payment type needs no table rebuild.
MIGRATIONS = [
    """
    -- Who may file entries. The PI is not listed here: the PI is whoever
    -- COMP_PI_EMAIL names.
    CREATE TABLE roster (
        email    TEXT PRIMARY KEY,
        uid      TEXT NOT NULL DEFAULT '',
        active   INTEGER NOT NULL DEFAULT 1,
        added_at TEXT NOT NULL
    );
    CREATE TABLE project (
        id         INTEGER PRIMARY KEY,
        name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    -- One participant owed one payment.
    -- state: pending -> awaiting_confirmation -> closed, or void.
    -- contact: where the PI sends it (an email address, a Zelle handle).
    CREATE TABLE entry (
        id             INTEGER PRIMARY KEY,
        project_id     INTEGER NOT NULL REFERENCES project(id),
        participant_id TEXT NOT NULL,
        amount_cents   INTEGER NOT NULL,
        comp_type      TEXT NOT NULL,
        contact        TEXT NOT NULL,
        filed_by       TEXT NOT NULL,
        filed_at       TEXT NOT NULL,
        state          TEXT NOT NULL DEFAULT 'pending',
        paid_at        TEXT,
        void_reason    TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX entry_state ON entry(state);
    CREATE INDEX entry_filed_by ON entry(filed_by);
    -- The participant's confirmation that the funds arrived. A replaced or
    -- withdrawn one keeps its row and its file, with superseded_at set.
    CREATE TABLE document (
        id            INTEGER PRIMARY KEY,
        entry_id      INTEGER NOT NULL REFERENCES entry(id),
        stored_name   TEXT NOT NULL UNIQUE,
        original_name TEXT NOT NULL,
        mime          TEXT NOT NULL,
        size          INTEGER NOT NULL,
        uploaded_by   TEXT NOT NULL,
        uploaded_at   TEXT NOT NULL,
        superseded_at TEXT
    );
    CREATE INDEX document_entry ON document(entry_id);
    -- What happened to an entry, in order. Only ever added to.
    CREATE TABLE event (
        id       INTEGER PRIMARY KEY,
        entry_id INTEGER NOT NULL REFERENCES entry(id),
        at       TEXT NOT NULL,
        actor    TEXT NOT NULL,
        action   TEXT NOT NULL,
        detail   TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX event_entry ON event(entry_id);
    -- One row per Eastern day the daily list was dealt with, so two
    -- containers and any number of restarts send it once.
    CREATE TABLE digest_run (
        day TEXT PRIMARY KEY,
        at  TEXT NOT NULL,
        n   INTEGER NOT NULL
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
    existing = sorted(directory.glob("compensation-*.db"))
    if existing and time.time() - existing[-1].stat().st_mtime < BACKUP_EVERY_SECONDS:
        return False
    target = directory / f"compensation-{time.strftime('%Y%m%d-%H%M%S')}.db"
    conn = connect()
    try:
        conn.execute("VACUUM INTO ?", (str(target),))
    except sqlite3.Error:
        return False  # the other container got there first, or the disk is full
    finally:
        conn.close()
    for old in sorted(directory.glob("compensation-*.db"))[:-KEEP_BACKUPS]:
        old.unlink(missing_ok=True)
    return True
