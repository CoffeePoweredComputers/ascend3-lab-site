"""Who is asking, and what they may do here.

The nginx gate in front of every lab tool admits any approved lab member and
sets X-Tool-User / X-Tool-Uid / X-Tool-Role, overwriting whatever the client
sent. That is lab membership, and it is all this tool asks for: any lab
member may look, and becomes a reader by pressing Join.

The PI is the one person whose email is READING_PI_EMAIL (from the tool's
server-only env file) AND whom the gate calls a site admin. The gate's admin
role alone is not enough: any site admin holds it.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Optional

from fastapi import HTTPException, Request

from reading import config

DEV_COOKIE = "reading_dev"


@dataclass
class User:
    email: str
    uid: str
    pi: bool = False
    member: Optional[sqlite3.Row] = None  # their row once they have joined

    @property
    def id(self) -> Optional[int]:
        return self.member["id"] if self.member else None


def normalize_email(value: str) -> str:
    return value.strip().lower()


def _identity(request: Request) -> tuple[str, str, bool]:
    """(email, uid, site admin) from the gate, or from the dev switch."""
    email = normalize_email(request.headers.get("X-Tool-User", ""))
    if email:
        return email, request.headers.get("X-Tool-Uid", ""), request.headers.get("X-Tool-Role", "") == "admin"
    if config.dev_user():
        chosen = normalize_email(request.cookies.get(DEV_COOKIE, ""))
        # The developer is the admin; the people they switch to are not.
        return chosen or config.dev_user(), "", config.dev_admin() and chosen in ("", config.dev_user())
    raise HTTPException(403, "No sign-in reached this tool. Open it from the Lab tools page.")


def require(conn: sqlite3.Connection, request: Request, pi: bool = False, joined: bool = False) -> User:
    """The lab member asking. With pi=True, only the PI; with joined=True, only
    someone who has joined and has not been set inactive, or the PI, who can
    read everything without being a reader."""
    email, uid, admin = _identity(request)
    is_pi = admin and bool(config.pi_email()) and email == config.pi_email()
    if pi and not is_pi:
        if admin and not config.pi_email():
            raise HTTPException(403, "This tool is not set up yet: READING_PI_EMAIL is not set on the server. The tool's README has the steps.")
        raise HTTPException(403, "Only the PI can do that.")
    row = conn.execute("SELECT * FROM member WHERE email = ?", (email,)).fetchone()
    if row and uid and not row["uid"]:
        conn.execute("UPDATE member SET uid = ? WHERE id = ?", (uid, row["id"]))
    if row and not row["active"]:
        row = None
    if joined and not row and not is_pi:
        raise HTTPException(403, "Join first: pick a weekly goal on the front page.")
    return User(email, uid, is_pi, row)
