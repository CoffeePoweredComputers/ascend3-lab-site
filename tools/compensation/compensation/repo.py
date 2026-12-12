"""Every query, and every rule about what may happen to an entry.

An entry is one participant owed one payment:

    pending ── PI marks paid ──> closed                  (Amazon gift card)
    pending ── PI marks paid ──> awaiting_confirmation   (every other type)
    awaiting_confirmation ── confirmation uploaded ──> closed
    pending ── voided ──> void
    awaiting_confirmation, closed ── PI unmarks paid ──> pending

A rule that says no raises Refused with a sentence for the person.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException

from compensation import config
from compensation.auth import User, normalize_email

STATES = ("pending", "awaiting_confirmation", "closed", "void")
MAX_DOLLARS = 10_000
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class Refused(Exception):
    """A rule said no. The message is shown to the person."""


class Duplicate(Refused):
    """This participant already has an entry in this project."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def line(value, what: str, limit: int) -> str:
    text = str(value or "").strip()
    if not text:
        raise Refused(f"{what} is required.")
    if len(text) > limit or "\n" in text or "\r" in text:
        raise Refused(f"{what} must be one line of at most {limit} characters.")
    return text


def cents(value) -> int:
    text = str(value or "").strip().lstrip("$").replace(",", "")
    try:
        amount = Decimal(text)
    except InvalidOperation:
        raise Refused("Amount must be a number, like 25 or 25.00.") from None
    if not amount.is_finite() or amount <= 0 or amount > MAX_DOLLARS or amount != amount.quantize(Decimal("0.01")):
        raise Refused(f"Amount must be more than 0, at most {MAX_DOLLARS:,}, with no more than two decimal places.")
    return int(amount * 100)


def needs_confirmation(comp_type: str) -> bool:
    return comp_type not in config.NO_CONFIRMATION


def _log(conn: sqlite3.Connection, entry_id: int, user: User, action: str, detail: dict | None = None) -> None:
    conn.execute(
        "INSERT INTO event (entry_id, at, actor, action, detail) VALUES (?, ?, ?, ?, ?)",
        (entry_id, now(), user.email, action, json.dumps(detail) if detail else ""),
    )


# -------------------------------------------------------------------- roster


def roster(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM roster WHERE active = 1 ORDER BY email").fetchall()


def add_roster(conn: sqlite3.Connection, email: str) -> str:
    email = normalize_email(email)
    if not EMAIL_RE.match(email) or len(email) > 120:
        raise Refused("Enter the person's VT email address.")
    conn.execute(
        "INSERT INTO roster (email, added_at) VALUES (?, ?) ON CONFLICT(email) DO UPDATE SET active = 1",
        (email, now()),
    )
    return email


def remove_roster(conn: sqlite3.Connection, email: str) -> None:
    """They can no longer open the tool. What they filed stays, for the PI."""
    conn.execute("UPDATE roster SET active = 0 WHERE email = ?", (normalize_email(email),))


# ------------------------------------------------------------------ projects


def projects(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM project ORDER BY name COLLATE NOCASE").fetchall()


def _project(conn: sqlite3.Connection, user: User, form) -> int:
    """The chosen project's id. A typed name wins over the list, and makes the
    project if it is new: anyone who can file may start one."""
    typed = str(form.get("new_project") or "").strip()
    if typed:
        name = line(typed, "Project name", 80)
        found = conn.execute("SELECT id FROM project WHERE name = ?", (name,)).fetchone()
        if found:
            return found["id"]
        return conn.execute(
            "INSERT INTO project (name, created_by, created_at) VALUES (?, ?, ?)", (name, user.email, now())
        ).lastrowid
    try:
        project_id = int(form.get("project_id") or 0)
    except ValueError:
        project_id = 0
    if not conn.execute("SELECT 1 FROM project WHERE id = ?", (project_id,)).fetchone():
        raise Refused("Choose a project, or name a new one.")
    return project_id


# ------------------------------------------------------------------- entries


def _fields(conn: sqlite3.Connection, user: User, form) -> dict:
    comp_type = str(form.get("comp_type") or "")
    if comp_type not in config.TYPES:
        raise Refused("Choose how the participant is to be paid.")
    fields = {
        "participant_id": line(form.get("participant_id"), "Participant ID", 64),
        "amount_cents": cents(form.get("amount")),
        "comp_type": comp_type,
        "contact": line(form.get("contact"), "Where to send it", 200),
    }
    # Last, so a refusal above has not already made a new project.
    fields["project_id"] = _project(conn, user, form)
    return fields


def file_entry(conn: sqlite3.Connection, user: User, form) -> int:
    f = _fields(conn, user, form)
    twin = conn.execute(
        "SELECT id FROM entry WHERE project_id = ? AND participant_id = ? COLLATE NOCASE AND state != 'void' ORDER BY id",
        (f["project_id"], f["participant_id"]),
    ).fetchone()
    if twin and form.get("anyway") != "1":
        raise Duplicate(
            f"Participant {f['participant_id']} already has entry #{twin['id']} in this project."
            " If this is a second payment, tick “File anyway” below and file again."
        )
    entry_id = conn.execute(
        "INSERT INTO entry (project_id, participant_id, amount_cents, comp_type, contact, filed_by, filed_at)"
        " VALUES (:project_id, :participant_id, :amount_cents, :comp_type, :contact, :filed_by, :filed_at)",
        {**f, "filed_by": user.email, "filed_at": now()},
    ).lastrowid
    _log(conn, entry_id, user, "filed")
    return entry_id


_ENTRY = (
    "SELECT e.*, p.name AS project,"
    " (SELECT COUNT(*) FROM document d WHERE d.entry_id = e.id AND d.superseded_at IS NULL) AS has_document"
    " FROM entry e JOIN project p ON p.id = e.project_id"
)


def entry(conn: sqlite3.Connection, user: User, entry_id: int) -> sqlite3.Row:
    """An entry this person may see: their own, or any for the PI. The same
    answer whether it exists or belongs to someone else."""
    row = conn.execute(_ENTRY + " WHERE e.id = ?", (entry_id,)).fetchone()
    if not row or not (user.pi or row["filed_by"] == user.email):
        raise HTTPException(404, "There is no such entry.")
    return row


def entries(conn: sqlite3.Connection, user: User) -> dict[str, list[sqlite3.Row]]:
    """Entries by state: everyone's for the PI, a student's own otherwise.
    Waiting ones oldest first; finished ones newest first."""
    rows = conn.execute(
        _ENTRY + " WHERE (? OR e.filed_by = ?) ORDER BY e.filed_at, e.id", (int(user.pi), user.email)
    ).fetchall()
    groups = {state: [r for r in rows if r["state"] == state] for state in STATES}
    for state in ("closed", "void"):
        groups[state].reverse()
    return groups


def pending(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Everyone not yet paid, for the PI's daily list."""
    return conn.execute(
        _ENTRY + " WHERE e.state = 'pending' ORDER BY p.name COLLATE NOCASE, e.filed_at, e.id"
    ).fetchall()


def edit(conn: sqlite3.Connection, user: User, e: sqlite3.Row, form) -> None:
    if e["state"] != "pending":
        raise Refused("An entry can be changed only before it is paid. Ask the PI to unmark it first.")
    f = _fields(conn, user, form)
    changed = sorted(k for k, v in f.items() if e[k] != v)
    if not changed:
        return
    conn.execute(
        "UPDATE entry SET project_id = :project_id, participant_id = :participant_id, amount_cents = :amount_cents,"
        " comp_type = :comp_type, contact = :contact WHERE id = :id",
        {**f, "id": e["id"]},
    )
    # Which fields, not their values: the history is not a second copy of the contact.
    _log(conn, e["id"], user, "edited", {"changed": changed})


def void(conn: sqlite3.Connection, user: User, e: sqlite3.Row, reason) -> None:
    if e["state"] != "pending":
        raise Refused("Only an entry that has not been paid can be voided.")
    reason = line(reason, "A reason", 300)
    conn.execute("UPDATE entry SET state = 'void', void_reason = ? WHERE id = ?", (reason, e["id"]))
    _log(conn, e["id"], user, "voided", {"reason": reason})


def mark_paid(conn: sqlite3.Connection, user: User, e: sqlite3.Row) -> str:
    """The PI sent the money. Returns the state the entry is now in."""
    if e["state"] != "pending":
        raise Refused(f"Entry #{e['id']} is not waiting to be paid.")
    state = "awaiting_confirmation" if needs_confirmation(e["comp_type"]) else "closed"
    conn.execute("UPDATE entry SET state = ?, paid_at = ? WHERE id = ?", (state, now(), e["id"]))
    _log(conn, e["id"], user, "paid")
    return state


def unmark_paid(conn: sqlite3.Connection, user: User, e: sqlite3.Row) -> None:
    """Marked paid by mistake, or something about it has to change. Back to
    pending; a confirmation already uploaded no longer counts."""
    if e["state"] not in ("awaiting_confirmation", "closed"):
        raise Refused(f"Entry #{e['id']} is not marked as paid.")
    conn.execute("UPDATE entry SET state = 'pending', paid_at = NULL WHERE id = ?", (e["id"],))
    conn.execute("UPDATE document SET superseded_at = ? WHERE entry_id = ? AND superseded_at IS NULL", (now(), e["id"]))
    _log(conn, e["id"], user, "unpaid")


# ----------------------------------------------------------------- documents


def check_upload(e: sqlite3.Row) -> None:
    if not needs_confirmation(e["comp_type"]):
        raise Refused(f"{config.TYPES[e['comp_type']]} entries need no confirmation.")
    if e["state"] not in ("awaiting_confirmation", "closed"):
        raise Refused("The confirmation is uploaded after the PI has marked the entry paid.")


def attach(conn: sqlite3.Connection, user: User, e: sqlite3.Row, stored_name: str, original_name: str, mime: str, size: int) -> None:
    """Record an uploaded confirmation and close the entry. One on a closed
    entry replaces the last."""
    check_upload(e)
    replaced = conn.execute(
        "UPDATE document SET superseded_at = ? WHERE entry_id = ? AND superseded_at IS NULL", (now(), e["id"])
    ).rowcount
    conn.execute(
        "INSERT INTO document (entry_id, stored_name, original_name, mime, size, uploaded_by, uploaded_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (e["id"], stored_name, original_name, mime, size, user.email, now()),
    )
    conn.execute("UPDATE entry SET state = 'closed' WHERE id = ?", (e["id"],))
    _log(conn, e["id"], user, "replaced confirmation" if replaced else "uploaded confirmation")


def documents(conn: sqlite3.Connection, entry_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM document WHERE entry_id = ? ORDER BY id DESC", (entry_id,)).fetchall()


def document(conn: sqlite3.Connection, entry_id: int, document_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM document WHERE id = ? AND entry_id = ?", (document_id, entry_id)).fetchone()
    if not row:
        raise HTTPException(404, "There is no such document.")
    return row


def events(conn: sqlite3.Connection, entry_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM event WHERE entry_id = ? ORDER BY id", (entry_id,)).fetchall()
