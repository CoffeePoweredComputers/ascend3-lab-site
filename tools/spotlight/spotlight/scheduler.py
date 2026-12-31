"""The talk-day reminder, and the daily backup.

The lab-tools runner has no scheduler, so the tool keeps its own: a thread
that looks every few minutes whether something is due. "Once" is settled in
the database, not in the thread: a kit's reminded_at is set in the same
transaction that queues its email, so the pre-flight container running beside
the live one, or a restart, cannot send it twice.
"""

from __future__ import annotations

import threading
import time

from spotlight import db, mail, repo

EVERY_SECONDS = 300


def run() -> int:
    """Queue every reminder that is due. Returns how many emails."""
    sent = 0
    with db.db() as conn:
        for kit in repo.due_reminders(conn):
            to = repo.recipients(conn, kit)
            repo.mark_reminded(conn, kit["id"])
            if to:
                repo.log_reminded(conn, kit, to)
                mail.talk_today(kit, to, repo.talk_when(kit))
                sent += 1
    return sent


def _loop() -> None:
    while True:
        for step in (run, db.maybe_backup):  # each on its own: a failed reminder pass must not stop backups
            try:
                step()
            except Exception as err:  # never let one bad pass end the thread
                print(f"spotlight: scheduler {step.__name__} failed: {type(err).__name__}", flush=True)
        time.sleep(EVERY_SECONDS)


def start() -> None:
    threading.Thread(target=_loop, name="spotlight-scheduler", daemon=True).start()
