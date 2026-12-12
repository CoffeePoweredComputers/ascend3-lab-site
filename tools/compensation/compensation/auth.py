"""Who is asking, and what they may do here.

The nginx gate in front of every lab tool admits any approved lab member and
sets X-Tool-User / X-Tool-Uid / X-Tool-Role, overwriting whatever the client
sent. That is lab membership. This tool is narrower:

  - a student is someone on the tool's own roster, which the PI keeps;
  - the PI is the one person whose email is COMP_PI_EMAIL (from the tool's
    server-only env file) AND whom the gate calls a site admin.

The gate's admin role alone is not enough to be the PI. Any site admin holds
it, and an admin can make more admins from /admin; none of them should see
how participants are reached or mark a payment made.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from fastapi import HTTPException, Request

from compensation import config

DEV_COOKIE = "compensation_dev"


@dataclass
class User:
    email: str
    uid: str
    pi: bool = False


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


def require(conn: sqlite3.Connection, request: Request, pi: bool = False) -> User:
    """The person asking, if they are the PI or on the roster. With pi=True,
    only the PI."""
    email, uid, admin = _identity(request)
    is_pi = admin and bool(config.pi_email()) and email == config.pi_email()
    row = conn.execute("SELECT * FROM roster WHERE email = ? AND active = 1", (email,)).fetchone()
    if not is_pi and not row:
        if admin and not config.pi_email():
            raise HTTPException(403, "This tool is not set up yet: COMP_PI_EMAIL is not set on the server. The tool's README has the steps.")
        raise HTTPException(403, "You are not on the roster for this tool. Ask the PI to add you.")
    if pi and not is_pi:
        raise HTTPException(403, "Only the PI can do that.")
    if row and uid and not row["uid"]:
        conn.execute("UPDATE roster SET uid = ? WHERE email = ?", (uid, email))
    return User(email, uid, is_pi)
