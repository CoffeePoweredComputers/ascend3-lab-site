"""Where things live, and the few settings. Read through functions so tests can
repoint them."""

from __future__ import annotations

import os
from datetime import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent

# nginx strips this prefix before proxying, so routes are declared from "/" and
# only the links we render need it.
ROOT_PATH = os.environ.get("TOOL_ROOT_PATH", "").rstrip("/")

_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def data_dir() -> Path:
    return Path(os.environ.get("READING_DATA_DIR", "/data"))


def db_path() -> Path:
    return data_dir() / "reading.db"


def backup_dir() -> Path:
    return data_dir() / "backups"


def pi_email() -> str:
    """The one person who sets break weeks and can void an entry. From the
    tool's server-only env file; unset, nobody is the PI."""
    return os.environ.get("READING_PI_EMAIL", "").strip().lower()


def bot_token() -> str:
    """What the Discord bot sends as a Bearer token. Unset, the API is off."""
    return os.environ.get("READING_BOT_TOKEN", "").strip()


def contact_email() -> str:
    """Sent to Crossref as `mailto`, which is how its polite pool knows who is asking."""
    return os.environ.get("READING_CONTACT_EMAIL", "").strip() or pi_email()


def site_origin() -> str:
    return os.environ.get("READING_SITE_ORIGIN", "https://ascend3.cs.vt.edu").rstrip("/")


def public_url(path: str) -> str:
    """A link for the bot to post, where there is no page to be relative to."""
    return site_origin() + (ROOT_PATH or "/tools/reading") + path


def scheduler_on() -> bool:
    return os.environ.get("READING_SCHEDULER", "") != "off"


def _day_and_time(name: str, default: tuple[int, time]) -> tuple[int, time]:
    """'Fri 09:00' as (weekday with Monday 0, time), Eastern."""
    try:
        day, _, clock = os.environ.get(name, "").strip().partition(" ")
        hour, _, minute = clock.partition(":")
        return _DAYS.index(day[:3].lower()), time(int(hour), int(minute or 0))
    except ValueError:
        return default


def at_risk_at() -> tuple[int, time]:
    """When members who are short of their goal are flagged for the bot."""
    return _day_and_time("READING_AT_RISK_AT", (4, time(9, 0)))


def weekly_at() -> tuple[int, time]:
    """When the board for the week just closed is handed to the bot."""
    return _day_and_time("READING_WEEKLY_AT", (0, time(8, 0)))


def dev_admin() -> bool:
    """Developer machines only: treat the developer as a site admin."""
    return os.environ.get("READING_DEV_ADMIN", "") == "1"


def dev_user() -> str:
    """Set only on a developer's machine. The deploy runner never sets it, so in
    production identity can come from nothing but the gate's headers."""
    return os.environ.get("READING_DEV_USER", "").strip().lower()
