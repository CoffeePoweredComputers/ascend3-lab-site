"""What the Discord bot reads: rows in `event`, in order.

An event is written in the same transaction as the change that caused it, so
there is never one without the other. A timed event, or one that must happen
once, carries a dedupe key and is inserted with OR IGNORE: two containers on
the same /data, or a restart, emit it once.

Nothing is pushed anywhere. The bot runs on the same server and asks
/api/v1/events for everything after the last id it saw.

A payload never carries an email address or a word of a reflection.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Optional

from reading import config, weeks

VERSION = 1


def member_json(row) -> dict:
    return {"id": row["id"], "name": row["display_name"], "discord_id": row["discord_id"]}


def paper_json(row) -> dict:
    """From a paper row, or an entry joined to its paper (paper_id)."""
    keys = row.keys()
    return {
        "id": row["paper_id"] if "paper_id" in keys else row["id"],
        "title": row["title"],
        "authors": row["authors"],
        "year": row["year"],
        "venue": row["venue"],
        "doi": row["doi"],
        "url": row["url"] or (f"https://doi.org/{row['doi']}" if row["doi"] else ""),
    }


def link(entry_id: int) -> str:
    return config.public_url(f"/entry/{entry_id}")


def emit(conn: sqlite3.Connection, type_: str, data: dict, dedupe_key: Optional[str] = None, week: Optional[str] = None) -> bool:
    """Record an event. False if its dedupe key has been used before."""
    at = weeks.stamp()
    payload = json.dumps({"week": week or weeks.week_of(at), "data": data}, ensure_ascii=False)
    done = conn.execute(
        "INSERT OR IGNORE INTO event (at, type, dedupe_key, payload) VALUES (?, ?, ?, ?)", (at, type_, dedupe_key, payload)
    )
    return done.rowcount == 1


def envelope(row: sqlite3.Row) -> dict:
    payload = json.loads(row["payload"])
    return {"id": row["id"], "v": VERSION, "type": row["type"], "at": row["at"], "week": payload["week"], "data": payload["data"]}


def after(conn: sqlite3.Connection, cursor: int, limit: int) -> list[dict]:
    rows = conn.execute("SELECT * FROM event WHERE id > ? ORDER BY id LIMIT ?", (cursor, limit)).fetchall()
    return [envelope(r) for r in rows]


def last_id(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COALESCE(MAX(id), 0) FROM event").fetchone()[0]
