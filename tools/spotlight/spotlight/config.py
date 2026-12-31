"""Where things live, and the few settings. Read through functions so tests can
repoint them."""

from __future__ import annotations

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent

# nginx strips this prefix before proxying, so routes are declared from "/" and
# only the links we render need it.
ROOT_PATH = os.environ.get("TOOL_ROOT_PATH", "").rstrip("/")

# The lab account's drafts and style are kept under this name where a member's
# are kept under their email. It can never be an email.
LAB = "lab"


def data_dir() -> Path:
    return Path(os.environ.get("SPOTLIGHT_DATA_DIR", "/data"))


def db_path() -> Path:
    return data_dir() / "spotlight.db"


def backup_dir() -> Path:
    return data_dir() / "backups"


def outbox_dir() -> Path:
    """Where the lab mailer picks messages up (mailer/README.md)."""
    return data_dir() / "outbox"


def pi_email() -> str:
    """The one person who can open every kit and sets the lab account's style.
    From the tool's server-only env file; unset, nobody is the PI."""
    return os.environ.get("SPOTLIGHT_PI_EMAIL", "").strip().lower()


def contact_email() -> str:
    """Sent to Crossref as `mailto`, which is how its polite pool knows who is asking."""
    return os.environ.get("SPOTLIGHT_CONTACT_EMAIL", "").strip() or pi_email()


def lab_name() -> str:
    return os.environ.get("SPOTLIGHT_LAB_NAME", "").strip() or "ASCEND Lab"


def lab_place() -> str:
    return os.environ.get("SPOTLIGHT_LAB_PLACE", "").strip() or "Virginia Tech"


def mail_domain() -> str:
    """The lab mailer refuses a whole message if one recipient is outside this
    domain, so a reminder is only addressed to people inside it."""
    return os.environ.get("SPOTLIGHT_MAIL_DOMAIN", "").strip().lower() or "vt.edu"


def site_origin() -> str:
    return os.environ.get("SPOTLIGHT_SITE_ORIGIN", "https://ascend3.cs.vt.edu").rstrip("/")


def public_url(path: str) -> str:
    """A link for an email, where there is no page to be relative to."""
    return site_origin() + (ROOT_PATH or "/tools/spotlight") + path


def scheduler_on() -> bool:
    return os.environ.get("SPOTLIGHT_SCHEDULER", "") != "off"


def jobs_inline() -> bool:
    """Tests run a model job inside the request instead of on a thread."""
    return os.environ.get("SPOTLIGHT_JOBS", "") == "inline"


def default_rules() -> str:
    """The lab's rules, as they are first put in everyone's style panel. A
    member can change or remove any of them there."""
    try:
        lines = (APP_DIR / "defaults" / "rules.txt").read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    return "\n".join(line.strip() for line in lines if line.strip())


def dev_admin() -> bool:
    """Developer machines only: treat the developer as a site admin."""
    return os.environ.get("SPOTLIGHT_DEV_ADMIN", "") == "1"


def dev_user() -> str:
    """Set only on a developer's machine. The deploy runner never sets it, so in
    production identity can come from nothing but the gate's headers."""
    return os.environ.get("SPOTLIGHT_DEV_USER", "").strip().lower()
