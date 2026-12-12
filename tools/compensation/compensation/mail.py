"""The emails this tool sends, and how they leave.

A tool cannot reach a mail relay's credentials and should not hold them, so
it does not send anything itself. It writes each message as a JSON file into
/data/outbox, and the lab's mailer on the host (mailer/ at the repo root)
picks it up within a minute. The contract is in mailer/README.md.

No message ever carries how a participant is reached. Each names the entry,
the project, the participant id, the amount and the type, and links to the
entry's page, which is behind sign-in.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import date, datetime, timezone
from typing import Iterable
from zoneinfo import ZoneInfo

from compensation import config

EASTERN = ZoneInfo("America/New_York")


def queue_mail(to: Iterable[str], subject: str, text: str, reply_to: str | None = None) -> None:
    """Queue one plain-text message. Written under tmp/ and renamed in, so the
    mailer never reads half a file."""
    outbox = config.outbox_dir()
    (outbox / "tmp").mkdir(parents=True, exist_ok=True)
    ident = uuid.uuid4().hex
    # Named by time so the mailer sends in the order things happened.
    name = f"{time.time_ns()}-{ident[:8]}.json"
    body = {"v": 1, "id": ident, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"), "to": list(to), "subject": subject, "text": text}
    if reply_to:
        body["reply_to"] = reply_to
    part = outbox / "tmp" / name
    part.write_text(json.dumps(body))
    os.replace(part, outbox / name)


def failed_count() -> int:
    """Messages the mailer could not deliver. The PI is told on the home page."""
    failed = config.outbox_dir() / "failed"
    return len(list(failed.glob("*.json"))) if failed.is_dir() else 0


def money(amount_cents: int) -> str:
    return f"${amount_cents / 100:,.2f}"


def _summary(e) -> str:
    return (
        f"Project: {e['project']}\n"
        f"Participant: {e['participant_id']}\n"
        f"Amount: {money(e['amount_cents'])}\n"
        f"Type: {config.TYPES[e['comp_type']]}\n"
    )


def paid(e, state: str, by: str) -> None:
    """Tell the student who filed it that the PI has paid."""
    if e["filed_by"] == by:
        return
    link = config.public_url(f"/e/{e['id']}")
    if state == "awaiting_confirmation":
        closing = (
            "One thing is left for you: this type of payment needs the participant's"
            " confirmation that they received the funds. Ask them for it, then upload it"
            " (a PDF, PNG or JPEG) on the entry's page:\n"
            f"{link}\n"
        )
    else:
        closing = f"Nothing more is needed. The entry is closed:\n{link}\n"
    queue_mail(
        [e["filed_by"]],
        f"Paid: {e['project']}, participant {e['participant_id']} ({money(e['amount_cents'])})",
        f"Entry #{e['id']} has been marked as paid.\n\n{_summary(e)}\n{closing}",
        reply_to=config.pi_email() or None,
    )


def unpaid(e, by: str) -> None:
    """The PI took the paid mark back: the earlier email was wrong."""
    if e["filed_by"] == by:
        return
    queue_mail(
        [e["filed_by"]],
        f"Correction: entry #{e['id']} is not paid yet",
        f"Entry #{e['id']} was marked as paid and has been set back to not paid."
        " Any confirmation uploaded for it no longer counts.\n\n"
        f"{_summary(e)}\n{config.public_url('/e/' + str(e['id']))}\n",
        reply_to=config.pi_email() or None,
    )


def digest(to: str, rows, today: date) -> None:
    """The PI's daily list of everyone not yet paid, grouped by project."""
    lines, project = [], None
    for e in rows:
        if e["project"] != project:
            project = e["project"]
            lines += ["", project]
        waited = (today - datetime.fromisoformat(e["filed_at"]).astimezone(EASTERN).date()).days
        age = "today" if waited <= 0 else f"{waited} day{'s' if waited != 1 else ''}"
        lines.append(
            f"  #{e['id']}  {e['participant_id']}  {money(e['amount_cents'])}  {config.TYPES[e['comp_type']]}"
            f"  (filed by {e['filed_by'].split('@')[0]}, waiting {age})"
        )
    n = len(rows)
    total = money(sum(e["amount_cents"] for e in rows))
    queue_mail(
        [to],
        f"Compensation: {n} participant{'s' if n != 1 else ''} waiting to be paid",
        f"{n} participant{'s are' if n != 1 else ' is'} waiting to be paid, {total} in all.\n"
        + "\n".join(lines)
        + f"\n\nWhere to send each one, and the button to mark it paid:\n{config.public_url('/')}\n",
    )
