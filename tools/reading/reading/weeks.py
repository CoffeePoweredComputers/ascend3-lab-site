"""The lab's week: Monday 00:00 to Sunday 23:59, Eastern. A week is named by
its Monday's date, "2026-12-07". Everything that asks what time it is asks
now(), so a test can set the clock."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")


def now() -> datetime:
    return datetime.now(timezone.utc)


def stamp() -> str:
    """The time now, as it is stored: UTC, to the second."""
    return now().astimezone(timezone.utc).isoformat(timespec="seconds")


def week_of(when: datetime | str) -> str:
    """The week a moment falls in. A stored time is UTC; the week is Eastern."""
    if isinstance(when, str):
        when = datetime.fromisoformat(when)
    local = when.astimezone(EASTERN).date()
    return (local - timedelta(days=local.weekday())).isoformat()


def this_week() -> str:
    return week_of(now())


def shift(week: str, by: int) -> str:
    return (date.fromisoformat(week) + timedelta(weeks=by)).isoformat()


def span(first: str, last: str) -> list[str]:
    """Every week from one to the other, both included."""
    out, week = [], first
    while week <= last:
        out.append(week)
        week = shift(week, 1)
    return out


def week_of_day(text: str) -> str:
    """The week a calendar date ("2026-12-09") is in, or '' if it is not a date."""
    try:
        day = date.fromisoformat(str(text).strip())
    except ValueError:
        return ""
    return (day - timedelta(days=day.weekday())).isoformat()


def label(week: str) -> str:
    """'Dec 7 – 13' or 'Dec 28 – Jan 3'."""
    start = date.fromisoformat(week)
    end = start + timedelta(days=6)
    last = f"{end.day}" if end.month == start.month else f"{end:%b} {end.day}"
    return f"{start:%b} {start.day} – {last}"


def ends_at(week: str) -> str:
    """The first moment of the next week, as a UTC time."""
    monday = date.fromisoformat(shift(week, 1))
    return datetime(monday.year, monday.month, monday.day, tzinfo=EASTERN).astimezone(timezone.utc).isoformat(timespec="seconds")
