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

# How a participant can be paid. Adding one is a line here. A type listed in
# NO_CONFIRMATION is finished when the PI marks it paid; every other type then
# waits for the participant's confirmation to be uploaded.
TYPES = {"amazon": "Amazon gift card", "visa": "Visa gift card", "zelle": "Zelle"}
NO_CONFIRMATION = frozenset({"amazon"})


def data_dir() -> Path:
    return Path(os.environ.get("COMP_DATA_DIR", "/data"))


def db_path() -> Path:
    return data_dir() / "compensation.db"


def docs_dir() -> Path:
    return data_dir() / "docs"


def outbox_dir() -> Path:
    """Mail waiting for the host's sender (mailer/ at the repo root)."""
    return data_dir() / "outbox"


def backup_dir() -> Path:
    return data_dir() / "backups"


def pi_email() -> str:
    """The one person who pays and runs the roster. From the tool's server-only
    env file; unset, nobody is the PI."""
    return os.environ.get("COMP_PI_EMAIL", "").strip().lower()


def digest_at() -> time:
    """The Eastern time of day after which the daily list goes to the PI."""
    try:
        hour, _, minute = os.environ.get("COMP_DIGEST_AT", "08:00").partition(":")
        return time(int(hour), int(minute or 0))
    except ValueError:
        return time(8, 0)


def site_origin() -> str:
    return os.environ.get("COMP_SITE_ORIGIN", "https://ascend3.cs.vt.edu").rstrip("/")


def public_url(path: str) -> str:
    """A link for an email, where there is no page to be relative to."""
    return site_origin() + (ROOT_PATH or "/tools/compensation") + path


def scheduler_on() -> bool:
    return os.environ.get("COMP_SCHEDULER", "") != "off"


def dev_admin() -> bool:
    """Developer machines only: treat the developer as a site admin."""
    return os.environ.get("COMP_DEV_ADMIN", "") == "1"


def dev_user() -> str:
    """Set only on a developer's machine. The deploy runner never sets it, so in
    production identity can come from nothing but the gate's headers."""
    return os.environ.get("COMP_DEV_USER", "").strip().lower()
