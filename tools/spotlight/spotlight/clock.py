"""The tool's clock, in one place so tests can set it."""

from __future__ import annotations

from datetime import datetime, timezone


def now() -> datetime:
    return datetime.now(timezone.utc)


def stamp() -> str:
    """Now, as it is stored: UTC, to the second."""
    return now().astimezone(timezone.utc).isoformat(timespec="seconds")
