"""The two timed events, and the daily backup.

The lab-tools runner has no scheduler, so the tool keeps its own: a thread
that looks every few minutes whether something is due. "Once" is settled in
the database, not in the thread: each timed event has a dedupe key, so the
pre-flight container running beside the live one, or a restart, cannot emit
it twice.

  - streak.at_risk: from Friday 09:00 Eastern, one per member who has a streak
    and is still short of this week's goal. Not in a break week.
  - leaderboard.weekly: from Monday 08:00 Eastern, the board for the week that
    just closed.

Nothing is emitted when a streak ends: pointing at a broken streak makes
people read less, not more.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

from reading import config, db, events, repo, weeks

EVERY_SECONDS = 300


def _due(local: datetime, at: tuple) -> bool:
    """Has this week reached the given (weekday, time)?"""
    day, clock = at
    return (local.weekday(), local.time()) >= (day, clock)


def run() -> int:
    """Emit whatever is due and not yet emitted. Returns how many events."""
    local = weeks.now().astimezone(weeks.EASTERN)
    week = weeks.this_week()
    emitted = 0
    with db.db() as conn:
        people = repo.members(conn)
        if not people:
            return 0
        all_ = repo.standings(conn)

        if _due(local, config.at_risk_at()):
            for m in people:
                s = all_[m["id"]]
                score = s.weeks.get(week)
                if not score or score.state != "open" or not score.goal or not s.streak:
                    continue
                emitted += events.emit(conn, "streak.at_risk", {
                    "member": events.member_json(m),
                    "goal": score.goal,
                    "papers_done": score.scoring,
                    "papers_needed": score.goal - score.scoring,
                    "streak_weeks": s.streak,
                    "freeze_available": s.freeze,
                    "week_ends_at": weeks.ends_at(week),
                }, dedupe_key=f"streak.at_risk:{week}:{m['id']}")

        if _due(local, config.weekly_at()):
            closed = weeks.shift(week, -1)
            board = repo.board(conn, "week", closed, all_)
            board.pop("period")
            board.pop("week")
            emitted += events.emit(conn, "leaderboard.weekly", board, dedupe_key=f"leaderboard.weekly:{closed}", week=closed)
    return emitted


def _loop() -> None:
    while True:
        try:
            run()
            db.maybe_backup()
        except Exception as err:  # never let one bad pass end the thread
            print(f"reading: scheduler pass failed: {type(err).__name__}: {err}", flush=True)
        time.sleep(EVERY_SECONDS)


def start() -> None:
    threading.Thread(target=_loop, name="reading-scheduler", daemon=True).start()
