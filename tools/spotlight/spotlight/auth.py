"""Who is asking.

The nginx gate in front of every lab tool admits any approved lab member and
sets X-Tool-User / X-Tool-Uid / X-Tool-Role, overwriting whatever the client
sent. That is lab membership, and it is all it takes to make a kit and to
keep a style. Which kits a member can open is decided kit by kit (repo.open_kit).

The PI is the one person whose email is SPOTLIGHT_PI_EMAIL (from the tool's
server-only env file) AND whom the gate calls a site admin. The gate's admin
role alone is not enough: any site admin holds it.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, Request

from spotlight import config

DEV_COOKIE = "spotlight_dev"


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


def require(request: Request, pi: bool = False) -> User:
    """The lab member asking. With pi=True, only the PI."""
    email, uid, admin = _identity(request)
    if email == config.LAB:
        raise HTTPException(403, "That is not a member's address.")
    is_pi = admin and bool(config.pi_email()) and email == config.pi_email()
    if pi and not is_pi:
        if admin and not config.pi_email():
            raise HTTPException(403, "This tool is not set up yet: SPOTLIGHT_PI_EMAIL is not set on the server. The tool's README has the steps.")
        raise HTTPException(403, "Only the PI can do that.")
    return User(email, uid, is_pi)
