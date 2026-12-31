"""How an email leaves.

A tool cannot reach a mail relay's credentials and should not hold them, so
it does not send anything itself. It writes each message as a JSON file into
/data/outbox, and the lab's mailer on the host (mailer/ at the repo root)
picks it up within a minute. The contract is in mailer/README.md.

This tool sends one kind of message: the morning of a talk, to the lab members
on the paper. It carries the paper's title and a link, and none of the posts.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Iterable

from spotlight import clock, config


def queue_mail(to: Iterable[str], subject: str, text: str, reply_to: str | None = None) -> None:
    """Queue one plain-text message. Written under tmp/ and renamed in, so the
    mailer never reads half a file."""
    outbox = config.outbox_dir()
    (outbox / "tmp").mkdir(parents=True, exist_ok=True)
    ident = uuid.uuid4().hex
    # Named by time so the mailer sends in the order things happened.
    name = f"{time.time_ns()}-{ident[:8]}.json"
    body = {"v": 1, "id": ident, "created": clock.stamp(), "to": list(to), "subject": subject[:200], "text": text}
    if reply_to:
        body["reply_to"] = reply_to
    part = outbox / "tmp" / name
    part.write_text(json.dumps(body))
    os.replace(part, outbox / name)


def talk_today(kit, to: list[str], when: str) -> None:
    title = " ".join(kit["title"].split())
    link = config.public_url(f"/kit/{kit['id']}/talk")
    queue_mail(
        to,
        f"Today's talk: your posts for \"{title[:120]}\"",
        f"\"{title}\" is being presented today ({when}).\n\n"
        "The posts for the day of the talk are here, ready to copy. If yours have not"
        " been written yet, the same page writes them:\n"
        f"{link}\n\n"
        "You get this because you are listed as an author on this paper's kit in Spotlight, the lab's tool.\n"
        "Nothing is posted for you. Copy the text into X, LinkedIn or Bluesky yourself.\n",
        # A reply goes to whoever made the kit, if the lab mailer will take their address.
        reply_to=kit["created_by"] if kit["created_by"].endswith("@" + config.mail_domain()) else None,
    )
