"""Once a day, the PI is emailed everyone who has not been paid.

The lab-tools runner has no scheduler, so the tool keeps its own: a thread
that looks every few minutes whether today's list is due. "Once" is settled
in the database, not in the thread. On every deploy the runner starts the new
build beside the old one, on the same /data, and either may restart at any
time; whichever takes the write lock first records the day, and the other
finds it done.

A day with nobody waiting sends nothing. A day the tool was down all day is
skipped rather than sent the next morning: by then the next list is due.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

from compensation import config, db, mail, repo
from compensation.mail import EASTERN

EVERY_SECONDS = 300


def run(now: datetime | None = None) -> bool:
    """Send today's list if it is due and not yet dealt with. True if sent."""
    local = (now or datetime.now(EASTERN)).astimezone(EASTERN)
    to = config.pi_email()
    if not to or local.time() < config.digest_at():
        return False
    day = local.date().isoformat()
    with db.db() as conn:
        if conn.execute("SELECT 1 FROM digest_run WHERE day = ?", (day,)).fetchone():
            return False
        rows = repo.pending(conn)
        conn.execute("INSERT INTO digest_run (day, at, n) VALUES (?, ?, ?)", (day, repo.now(), len(rows)))
        if rows:
            # Queued while the lock is held: if this cannot be written, the day
            # is not recorded and the next look tries again.
            mail.digest(to, rows, local.date())
    return bool(rows)


def _loop() -> None:
    while True:
        try:
            run()
            db.maybe_backup()
        except Exception as err:  # never let one bad pass end the thread
            print(f"compensation: daily list failed: {type(err).__name__}: {err}", flush=True)
        time.sleep(EVERY_SECONDS)


def start() -> None:
    threading.Thread(target=_loop, name="daily-list", daemon=True).start()
