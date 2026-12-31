"""SQLite schema, migrations and connections.

One file, /data/spotlight.db. The deploy runner starts a new build on a scratch
port while the old container is still serving, and both mount the same /data,
so migrations are additive only and run under a write lock: two processes
starting at once is the normal case, not an accident.

No table holds a paper's text. What is kept of a paper is its fact sheet:
a few sentences and short quotes that a person has read and confirmed.
"""

from __future__ import annotations

import os
import sqlite3
import time
from contextlib import contextmanager
from typing import Iterator

from spotlight import config

BUSY_TIMEOUT_SECONDS = 15.0
KEEP_BACKUPS = 14
BACKUP_EVERY_SECONDS = 24 * 3600

# Enum-like columns (role, moment, platform, job status) are validated in the
# app rather than with CHECK, so a new value needs no table rebuild.
MIGRATIONS = [
    """
    -- How one person writes. owner is a
    -- member's email, or 'lab' for the lab's own account. A person with no row
    -- here gets the lab's default rules and nothing else.
    CREATE TABLE style (
        owner        TEXT PRIMARY KEY,
        display_name TEXT NOT NULL DEFAULT '',
        persona      TEXT NOT NULL DEFAULT '',
        rules        TEXT NOT NULL DEFAULT '',
        samples      TEXT NOT NULL DEFAULT '[]',
        x_handle     TEXT NOT NULL DEFAULT '',
        linkedin     TEXT NOT NULL DEFAULT '',
        bluesky      TEXT NOT NULL DEFAULT '',
        website      TEXT NOT NULL DEFAULT '',
        updated_at   TEXT NOT NULL,
        updated_by   TEXT NOT NULL
    );
    -- One paper. credits is the co-authors outside the lab and how each is
    -- reached on each platform; facts is the fact sheet. facts_version goes up
    -- each time the sheet changes, so a draft knows which one it was written from.
    CREATE TABLE kit (
        id                 INTEGER PRIMARY KEY,
        title              TEXT NOT NULL,
        authors            TEXT NOT NULL DEFAULT '',
        venue              TEXT NOT NULL DEFAULT '',
        year               INTEGER,
        doi                TEXT NOT NULL DEFAULT '',
        arxiv_id           TEXT NOT NULL DEFAULT '',
        paper_url          TEXT NOT NULL DEFAULT '',
        public_from        TEXT NOT NULL DEFAULT '',
        credits            TEXT NOT NULL DEFAULT '[]',
        talk_date          TEXT NOT NULL DEFAULT '',
        talk_time          TEXT NOT NULL DEFAULT '',
        talk_tz            TEXT NOT NULL DEFAULT '',
        talk_where         TEXT NOT NULL DEFAULT '',
        talk_session       TEXT NOT NULL DEFAULT '',
        facts              TEXT NOT NULL DEFAULT '{}',
        facts_version      INTEGER NOT NULL DEFAULT 0,
        facts_confirmed_at TEXT,
        facts_confirmed_by TEXT,
        reminded_at        TEXT,
        created_by         TEXT NOT NULL,
        created_at         TEXT NOT NULL,
        updated_at         TEXT NOT NULL
    );
    -- The lab members on the paper. They, whoever made the kit, and the PI
    -- are the only people who can open it. role: first, coauthor or advisor.
    CREATE TABLE kit_author (
        kit_id INTEGER NOT NULL REFERENCES kit(id),
        email  TEXT NOT NULL,
        role   TEXT NOT NULL,
        PRIMARY KEY (kit_id, email)
    );
    CREATE INDEX kit_author_email ON kit_author(email);
    -- One post. owner is whose voice it is in (an author's email, or 'lab');
    -- moment is accepted or talk; platform is x, linkedin or bluesky. An X
    -- thread is a JSON list of posts. previous is what the last rewrite
    -- replaced, kept for one Restore.
    CREATE TABLE draft (
        kit_id        INTEGER NOT NULL REFERENCES kit(id),
        owner         TEXT NOT NULL,
        moment        TEXT NOT NULL,
        platform      TEXT NOT NULL,
        body          TEXT NOT NULL,
        previous      TEXT NOT NULL DEFAULT '',
        facts_version INTEGER NOT NULL DEFAULT 0,
        generated_at  TEXT,
        edited_at     TEXT,
        edited_by     TEXT,
        PRIMARY KEY (kit_id, owner, moment, platform)
    );
    -- A picture someone put in a kit's photo bank. The file is under
    -- /data/photos/<kit>/<id>.<kind>; kind is png, jpg or webp.
    CREATE TABLE photo (
        id          INTEGER PRIMARY KEY,
        kit_id      INTEGER NOT NULL REFERENCES kit(id),
        uploaded_by TEXT NOT NULL,
        name        TEXT NOT NULL,
        kind        TEXT NOT NULL,
        bytes       INTEGER NOT NULL,
        created_at  TEXT NOT NULL
    );

    -- What one person said happened at the conference, for their
    -- after-the-talk posts.
    CREATE TABLE recap (
        kit_id     INTEGER NOT NULL REFERENCES kit(id),
        owner      TEXT NOT NULL,
        body       TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (kit_id, owner)
    );

    -- A model run. kind: facts, accepted, talk or after; owner is '' for the
    -- first two. status: working, ready or failed.
    CREATE TABLE job (
        kit_id      INTEGER NOT NULL REFERENCES kit(id),
        kind        TEXT NOT NULL,
        owner       TEXT NOT NULL DEFAULT '',
        status      TEXT NOT NULL,
        detail      TEXT NOT NULL DEFAULT '',
        started_by  TEXT NOT NULL,
        started_at  TEXT NOT NULL,
        finished_at TEXT,
        PRIMARY KEY (kit_id, kind, owner)
    );

    -- Every reminder sent: whose kit it was, and the mailbox it went to (any
    -- +tag left off). Not tied to a kit, so deleting a kit does not erase it:
    -- it is what holds one person to a few reminders a day to another.
    CREATE TABLE reminder_log (
        email   TEXT NOT NULL,
        by      TEXT NOT NULL,
        sent_at TEXT NOT NULL
    );
    CREATE INDEX reminder_log_email ON reminder_log (email, sent_at);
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
    existing = sorted(directory.glob("spotlight-*.db"))
    if existing and time.time() - existing[-1].stat().st_mtime < BACKUP_EVERY_SECONDS:
        return False
    target = directory / f"spotlight-{time.strftime('%Y%m%d-%H%M%S')}.db"
    conn = connect()
    try:
        conn.execute("VACUUM INTO ?", (str(target),))
    except sqlite3.Error:
        return False  # the other container got there first, or the disk is full
    finally:
        conn.close()
    for old in sorted(directory.glob("spotlight-*.db"))[:-KEEP_BACKUPS]:
        old.unlink(missing_ok=True)
    return True
