"""The rules and the queries. Pages (main.py) and jobs (jobs.py) call these;
nothing here knows about HTTP or about the model.

A rule that says no raises Refused with a sentence fit to show the person.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from spotlight import clock, config, metadata, pdftext
from spotlight.auth import User
from spotlight.prompts import PLATFORMS, ROLES

LAB = config.LAB
MAX_SAMPLES = 3
MAX_AUTHORS = 12
MAX_CREDITS = 12
MAX_RESULTS = 6
MAX_THREAD = 8
DEFAULT_TZ = "America/New_York"
# Two model calls at their longest (spotlight/llm.py), and some. A job still
# 'working' past this is taken to have died with the process, and may be run again.
JOB_DEADLINE = timedelta(minutes=35)

_EMAIL = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$")
_X = re.compile(r"^[A-Za-z0-9_]{1,15}$")
_BLUESKY = re.compile(r"^[a-z0-9][a-z0-9.-]{1,250}[a-z0-9]$")
_LINKEDIN = re.compile(r"^https://([a-z]{2,3}\.)?linkedin\.com/[A-Za-z0-9_\-./%]{1,200}$")
_URL = re.compile(r"^https?://[^\s<>\"'`]{3,300}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class Refused(Exception):
    """A rule said no. The message is shown to the person."""


class NotFound(Exception):
    """No such kit, or not one this person may open. The two look the same."""


def text(value, limit: int) -> str:
    """What someone typed, as it is stored: no control characters, trimmed, capped."""
    return _CONTROL.sub("", str(value or "")).replace("\r\n", "\n").strip()[:limit]


def line(value, limit: int) -> str:
    return " ".join(text(value, limit * 2).split())[:limit]


# ------------------------------------------------------------------ handles


def x_handle(value) -> str:
    raw = line(value, 100).rstrip("/")
    raw = raw.rsplit("/", 1)[-1] if raw.startswith("http") else raw
    raw = raw.lstrip("@")
    if raw and not _X.match(raw):
        raise Refused("An X handle is up to 15 letters, digits or underscores, such as @ascendlab.")
    return raw


def bluesky_handle(value) -> str:
    raw = line(value, 300).rstrip("/").lower()
    raw = raw.rsplit("/", 1)[-1] if raw.startswith("http") else raw
    raw = raw.lstrip("@")
    if raw and not (_BLUESKY.match(raw) and "." in raw):
        raise Refused("A Bluesky handle looks like name.bsky.social.")
    return raw


def linkedin_url(value) -> str:
    raw = line(value, 300)
    if raw and not _LINKEDIN.match(raw):
        raise Refused("A LinkedIn link starts with https://www.linkedin.com/ (your profile's address).")
    return raw


def web_url(value, what: str = "link") -> str:
    raw = line(value, 300)
    if raw and not _URL.match(raw):
        raise Refused(f"That {what} is not a web address. It starts with https://.")
    return raw


def email_of(value) -> str:
    raw = line(value, 200).lower()
    if raw and (not _EMAIL.match(raw) or raw == LAB):
        raise Refused(f"\"{raw}\" is not an email address.")
    return raw


def name_from(email: str) -> str:
    """A name to fall back on for someone who has not set one: the part of
    their address before the @."""
    return email.split("@")[0]


# -------------------------------------------------------------------- style


def style(conn: sqlite3.Connection, owner: str) -> dict:
    """How one person (or the lab account) writes. Someone who has never opened
    the panel gets the lab's default rules and nothing else."""
    row = conn.execute("SELECT * FROM style WHERE owner = ?", (owner,)).fetchone()
    if not row:
        return {
            "owner": owner, "saved": False, "display_name": "", "persona": "", "rules": config.default_rules(),
            "samples": [""] * MAX_SAMPLES, "x_handle": "", "linkedin": "", "bluesky": "", "website": "",
        }
    out = dict(row)
    try:
        samples = [str(s) for s in json.loads(out["samples"])][:MAX_SAMPLES]
    except (ValueError, TypeError):
        samples = []
    out.update(saved=True, samples=samples + [""] * (MAX_SAMPLES - len(samples)))
    return out


def save_style(conn: sqlite3.Connection, owner: str, form, by: str) -> None:
    samples = [s for s in (text(v, 3000) for v in form.getlist("sample")[:MAX_SAMPLES]) if s]
    values = (
        line(form.get("display_name"), 80),
        text(form.get("persona"), 1500),
        "\n".join(line(r, 300) for r in text(form.get("rules"), 3000).splitlines() if r.strip())[:3000],
        json.dumps(samples),
        x_handle(form.get("x_handle")),
        linkedin_url(form.get("linkedin")),
        bluesky_handle(form.get("bluesky")),
        web_url(form.get("website"), "website"),
        clock.stamp(),
        by,
    )
    conn.execute(
        "INSERT INTO style (owner, display_name, persona, rules, samples, x_handle, linkedin, bluesky, website,"
        " updated_at, updated_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (owner) DO UPDATE SET display_name = excluded.display_name, persona = excluded.persona,"
        " rules = excluded.rules, samples = excluded.samples, x_handle = excluded.x_handle, linkedin = excluded.linkedin,"
        " bluesky = excluded.bluesky, website = excluded.website, updated_at = excluded.updated_at,"
        " updated_by = excluded.updated_by",
        (owner, *values),
    )


def reset_rules(conn: sqlite3.Connection, owner: str, by: str) -> None:
    """Put the lab's default rules back, and leave everything else as it is."""
    if conn.execute("SELECT 1 FROM style WHERE owner = ?", (owner,)).fetchone():
        conn.execute("UPDATE style SET rules = ?, updated_at = ?, updated_by = ? WHERE owner = ?", (config.default_rules(), clock.stamp(), by, owner))


def name_of(conn: sqlite3.Connection, owner: str) -> str:
    if owner == LAB:
        return config.lab_name()
    row = conn.execute("SELECT display_name FROM style WHERE owner = ?", (owner,)).fetchone()
    return (row["display_name"] if row else "") or name_from(owner)


# --------------------------------------------------------------------- kits


def _date(value, what: str) -> str:
    raw = line(value, 20)
    if not raw:
        return ""
    try:
        if not _DATE.match(raw):
            raise ValueError
        if not 2000 <= datetime.strptime(raw, "%Y-%m-%d").year <= 2100:
            raise ValueError
    except ValueError:
        raise Refused(f"The {what} is a date such as 2027-03-18.") from None
    return raw


def _zone(value) -> str:
    raw = line(value, 60) or DEFAULT_TZ
    try:
        ZoneInfo(raw)
    except (KeyError, ValueError, OSError):
        raise Refused(f"\"{raw}\" is not a time zone. Pick one from the list, such as America/New_York.") from None
    return raw


def _details(form) -> dict:
    title = line(form.get("title"), 300)
    if not title:
        raise Refused("A kit needs the paper's title.")
    year = line(form.get("year"), 4)
    if year and not (year.isdigit() and 1900 <= int(year) <= 2100):
        raise Refused("The year is four digits.")
    talk_time = line(form.get("talk_time"), 5)
    if talk_time and not _TIME.match(talk_time):
        raise Refused("The talk's time is on a 24-hour clock, such as 14:30.")
    talk_date = _date(form.get("talk_date"), "talk's date")
    if talk_time and not talk_date:
        raise Refused("A talk with a time needs a date.")
    credits = []
    for name, x, bsky in list(zip(form.getlist("credit_name"), form.getlist("credit_x"), form.getlist("credit_bluesky")))[:MAX_CREDITS]:
        name = line(name, 80)
        if name:
            credits.append({"name": name, "x": x_handle(x), "bluesky": bluesky_handle(bsky)})
    return {
        "title": title,
        "authors": line(form.get("authors"), 600),
        "venue": line(form.get("venue"), 200),
        "year": int(year) if year else None,
        "doi": metadata.clean_doi(line(form.get("doi"), 200)),
        "arxiv_id": metadata.clean_arxiv(line(form.get("arxiv_id"), 40)),
        "paper_url": web_url(form.get("paper_url"), "paper link"),
        "public_from": _date(form.get("public_from"), "\"not public before\" date"),
        "credits": json.dumps(credits),
        "talk_date": talk_date,
        "talk_time": talk_time,
        "talk_tz": _zone(form.get("talk_tz")) if talk_date else "",
        "talk_where": line(form.get("talk_where"), 120),
        "talk_session": line(form.get("talk_session"), 160),
    }


def _authors(form) -> list[tuple[str, str]]:
    seen, out = set(), []
    for email, role in list(zip(form.getlist("author_email"), form.getlist("author_role")))[:MAX_AUTHORS]:
        email = email_of(email)
        if not email or email in seen:
            continue
        seen.add(email)
        out.append((email, role if role in ROLES else "coauthor"))
    if not out:
        raise Refused("Name at least one lab member on the paper, by email.")
    return out


def _set_authors(conn: sqlite3.Connection, kit_id: int, people: list[tuple[str, str]]) -> None:
    conn.execute("DELETE FROM kit_author WHERE kit_id = ?", (kit_id,))
    conn.executemany("INSERT INTO kit_author (kit_id, email, role) VALUES (?, ?, ?)", [(kit_id, e, r) for e, r in people])


def create_kit(conn: sqlite3.Connection, user: User, form) -> int:
    details, people, now = _details(form), _authors(form), clock.stamp()
    columns = ", ".join(details)
    cursor = conn.execute(
        f"INSERT INTO kit ({columns}, created_by, created_at, updated_at) VALUES ({', '.join('?' * len(details))}, ?, ?, ?)",
        (*details.values(), user.email, now, now),
    )
    _set_authors(conn, cursor.lastrowid, people)
    return cursor.lastrowid


def save_paper(conn: sqlite3.Connection, kit: dict, form) -> None:
    """The paper and the talk, as the overview carries them. People, outside
    co-authors' handles and the "not public before" date are on their own page."""
    title = line(form.get("title"), 300)
    if not title:
        raise Refused("A kit needs the paper's title.")
    year = line(form.get("year"), 4)
    if year and not (year.isdigit() and 1900 <= int(year) <= 2100):
        raise Refused("The year is four digits.")
    talk_time = line(form.get("talk_time"), 5)
    if talk_time and not _TIME.match(talk_time):
        raise Refused("The talk's time is on a 24-hour clock, such as 14:30.")
    talk_date = _date(form.get("talk_date"), "talk's date")
    if talk_time and not talk_date:
        raise Refused("A talk with a time needs a date.")
    new = {
        "title": title, "authors": line(form.get("authors"), 600), "venue": line(form.get("venue"), 200), "year": int(year) if year else None,
        "paper_url": web_url(form.get("paper_url"), "paper link"), "talk_date": talk_date, "talk_time": talk_time,
        "talk_tz": _zone(form.get("talk_tz")) if talk_date else "", "talk_where": line(form.get("talk_where"), 120),
    }
    moved = (new["talk_date"], new["talk_time"], new["talk_tz"]) != (kit["talk_date"], kit["talk_time"], kit["talk_tz"])
    conn.execute(
        f"UPDATE kit SET {', '.join(f'{k} = ?' for k in new)}, updated_at = ?{', reminded_at = NULL' if moved else ''} WHERE id = ?",
        (*new.values(), clock.stamp(), kit["id"]),
    )


UNTITLED = "Untitled paper"  # a kit made from a PDF or a description, until the model has read its title
NOTES = 6000
MIN_NOTES = 40


def create_quick(conn: sqlite3.Connection, user: User) -> int:
    """A kit with nothing in it yet but the person who made it. Its details
    are read from the paper."""
    now = clock.stamp()
    cursor = conn.execute(
        "INSERT INTO kit (title, credits, created_by, created_at, updated_at) VALUES (?, '[]', ?, ?, ?)", (UNTITLED, user.email, now, now),
    )
    _set_authors(conn, cursor.lastrowid, [(user.email, "first")])
    return cursor.lastrowid


def read_details(reply) -> dict:
    """The paper details a model gave, each checked the way a typed one is.
    One that does not pass is dropped, not refused: a person fills it in."""
    reply = reply if isinstance(reply, dict) else {}
    out = {}
    for name, limit in (("title", 300), ("authors", 600), ("venue", 200), ("talk_where", 120), ("talk_session", 160)):
        out[name] = line(reply.get(name) if isinstance(reply.get(name), str) else "", limit)
    year = str(reply.get("year") or "").strip()
    out["year"] = int(year) if year.isdigit() and 1900 <= int(year) <= 2100 else None
    for name, check in (("paper_url", web_url), ("talk_date", lambda v: _date(v, "date")), ("talk_tz", lambda v: _zone(v) if line(v, 60) else "")):
        try:
            out[name] = check(reply.get(name) if isinstance(reply.get(name), str) else "")
        except Refused:
            out[name] = ""
    time_given = line(reply.get("talk_time") if isinstance(reply.get("talk_time"), str) else "", 5)
    out["talk_time"] = time_given if _TIME.match(time_given) and out["talk_date"] else ""
    if not out["talk_date"]:
        out["talk_tz"] = ""
    elif not out["talk_tz"]:
        out["talk_tz"] = DEFAULT_TZ
    return out


def fill_details(conn: sqlite3.Connection, kit_id: int, details: dict) -> list[str]:
    """Put what the model read into the details nobody has filled in. What a
    person typed is never replaced. Returns the names of what was filled."""
    row = conn.execute("SELECT * FROM kit WHERE id = ?", (kit_id,)).fetchone()
    if not row:
        return []
    fresh = {k: v for k, v in details.items() if v and (not row[k] or (k == "title" and row[k] == UNTITLED))}
    if row["talk_date"]:  # a talk someone set is theirs, whole
        fresh = {k: v for k, v in fresh.items() if not k.startswith("talk_")}
    if fresh:
        conn.execute(f"UPDATE kit SET {', '.join(f'{k} = ?' for k in fresh)}, updated_at = ? WHERE id = ?", (*fresh.values(), clock.stamp(), kit_id))
    return sorted(fresh)


def update_kit(conn: sqlite3.Connection, kit: dict, form) -> None:
    details, people = _details(form), _authors(form)
    # Drafts belong to the people on the paper. Taking someone off it must not
    # quietly throw their work away. What keeps a person on it: a post someone
    # edited, a post with an earlier text kept for Restore (a rewrite clears the
    # edit mark, and what it replaced may be their own words), or what they
    # wrote about how the conference went. Posts nobody touched since the model first wrote them
    # (confirming the overview writes everyone's) go with the person.
    gone = {a["email"] for a in authors(conn, kit["id"])} - {e for e, _ in people}
    for email in gone:
        held = conn.execute(
            "SELECT 1 FROM draft WHERE kit_id = ? AND owner = ? AND (edited_by IS NOT NULL OR COALESCE(previous, '') != '')"
            " UNION ALL SELECT 1 FROM recap WHERE kit_id = ? AND owner = ?",
            (kit["id"], email, kit["id"], email),
        ).fetchone()
        if held:
            raise Refused(f"{email} has edited posts in this kit. They stay on it.")
    for email in gone:
        for table in ("draft", "job"):
            conn.execute(f"DELETE FROM {table} WHERE kit_id = ? AND owner = ?", (kit["id"], email))
    moved = (details["talk_date"], details["talk_time"], details["talk_tz"]) != (kit["talk_date"], kit["talk_time"], kit["talk_tz"])
    assignments = ", ".join(f"{column} = ?" for column in details)
    conn.execute(
        f"UPDATE kit SET {assignments}, updated_at = ?{', reminded_at = NULL' if moved else ''} WHERE id = ?",
        (*details.values(), clock.stamp(), kit["id"]),
    )
    _set_authors(conn, kit["id"], people)


def _view(row: sqlite3.Row) -> dict:
    kit = dict(row)
    try:
        kit["credit_list"] = [c for c in json.loads(kit["credits"]) if isinstance(c, dict)]
    except (ValueError, TypeError):
        kit["credit_list"] = []
    kit["sheet"] = sheet(kit)
    kit["confirmed"] = bool(kit["facts_confirmed_at"])
    return kit


def authors(conn: sqlite3.Connection, kit_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT a.email, a.role, s.display_name, s.x_handle, s.bluesky, s.linkedin, s.website FROM kit_author a"
        " LEFT JOIN style s ON s.owner = a.email WHERE a.kit_id = ?"
        " ORDER BY CASE a.role WHEN 'first' THEN 0 WHEN 'coauthor' THEN 1 ELSE 2 END, a.email",
        (kit_id,),
    ).fetchall()
    return [{**dict(r), "name": r["display_name"] or name_from(r["email"]), "role_name": ROLES[r["role"]]} for r in rows]


def open_kit(conn: sqlite3.Connection, user: User, kit_id: int) -> dict:
    """The kit, for someone allowed to open it: a lab member named on it,
    whoever made it, or the PI."""
    row = conn.execute("SELECT * FROM kit WHERE id = ?", (kit_id,)).fetchone()
    if not row:
        raise NotFound
    named = conn.execute("SELECT 1 FROM kit_author WHERE kit_id = ? AND email = ?", (kit_id, user.email)).fetchone()
    if not (user.pi or named or row["created_by"] == user.email):
        raise NotFound
    kit = _view(row)
    kit["mine"] = bool(named)
    return kit


def kits_for(conn: sqlite3.Connection, user: User) -> list[dict]:
    if user.pi:
        rows = conn.execute("SELECT * FROM kit ORDER BY updated_at DESC").fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM kit WHERE created_by = ? OR id IN (SELECT kit_id FROM kit_author WHERE email = ?) ORDER BY updated_at DESC",
            (user.email, user.email),
        ).fetchall()
    out = []
    for row in rows:
        kit = _view(row)
        kit["people"] = authors(conn, kit["id"])
        kit["written"] = {
            r["moment"] for r in conn.execute("SELECT DISTINCT moment FROM draft WHERE kit_id = ?", (kit["id"],)).fetchall()
        }
        out.append(kit)
    return out


def delete_kit(conn: sqlite3.Connection, user: User, kit: dict) -> None:
    if not (user.pi or kit["created_by"] == user.email):
        raise Refused("Only the person who made a kit, or the PI, can delete it.")
    for table in ("draft", "job", "photo", "recap", "kit_author"):
        conn.execute(f"DELETE FROM {table} WHERE kit_id = ?", (kit["id"],))
    conn.execute("DELETE FROM kit WHERE id = ?", (kit["id"],))


def voices(conn: sqlite3.Connection, kit: dict) -> list[dict]:
    """Whose posts a kit holds: each lab author's, and the lab account's."""
    out = [{"key": a["email"], "name": a["name"], "role": a["role"], "role_name": a["role_name"]} for a in authors(conn, kit["id"])]
    out.append({"key": LAB, "name": config.lab_name(), "role": LAB, "role_name": "Lab account"})
    return out


def voice(conn: sqlite3.Connection, kit: dict, key: str) -> dict:
    for v in voices(conn, kit):
        if v["key"] == key:
            return v
    raise Refused("That person is not on this kit.")


def may_edit(user: User, key: str) -> bool:
    """Your own posts, and the lab account's. Everyone else's are read-only."""
    return key in (LAB, user.email)


def people(conn: sqlite3.Connection, kit: dict) -> list[dict]:
    """Everyone a post may name, and the handles each has given: the lab's
    authors from their own style panels, outside co-authors from the kit."""
    out = [{"name": a["name"], "role": a["role_name"], "x": a["x_handle"] or "", "bluesky": a["bluesky"] or ""} for a in authors(conn, kit["id"])]
    out += [{"name": c.get("name", ""), "role": "", "x": c.get("x", ""), "bluesky": c.get("bluesky", "")} for c in kit["credit_list"]]
    return out


# --------------------------------------------------------------- fact sheet

CHECKS = {"found": "Quote found in the paper", "missing": "Quote not found in the paper", "typed": "Typed by hand, not checked"}


def sheet(kit: dict) -> dict:
    try:
        raw = json.loads(kit["facts"])
    except (ValueError, TypeError):
        raw = {}
    raw = raw if isinstance(raw, dict) else {}
    results = [
        {"text": str(r.get("text", "")), "quote": str(r.get("quote", "")), "check": r.get("check") if r.get("check") in CHECKS else ""}
        for r in raw.get("results", []) if isinstance(r, dict)
    ][:MAX_RESULTS]
    return {
        "finding": str(raw.get("finding", "")), "studied": str(raw.get("studied", "")), "method": str(raw.get("method", "")),
        "results": results, "matters": str(raw.get("matters", "")), "funder": str(raw.get("funder", "")),
    }


def read_sheet(reply: dict, paper: str) -> dict:
    """A model's fact sheet, cut to size, with every quote looked for in the
    paper it was read from."""
    squashed = pdftext.squash(paper)
    results = []
    for r in reply.get("results") or []:
        if not isinstance(r, dict):
            continue
        said, quote = line(r.get("text"), 500), line(r.get("quote"), 700)
        if said:
            results.append({"text": said, "quote": quote, "check": ("found" if pdftext.found(quote, squashed) else "missing") if quote else ""})
    out = {
        "finding": line(reply.get("finding"), 500), "studied": line(reply.get("studied"), 500), "method": line(reply.get("method"), 500),
        "results": results[:MAX_RESULTS], "matters": line(reply.get("matters"), 700), "funder": line(reply.get("funder"), 300),
    }
    if not out["finding"]:
        raise RuntimeError("The model did not find the paper's main result. Fill the fact sheet in by hand.")
    return out


def store_read_sheet(conn: sqlite3.Connection, kit_id: int, value: dict) -> None:
    """A sheet the model wrote. Nobody has confirmed it yet."""
    conn.execute(
        "UPDATE kit SET facts = ?, facts_version = facts_version + 1, facts_confirmed_at = NULL, facts_confirmed_by = NULL, updated_at = ? WHERE id = ?",
        (json.dumps(value), clock.stamp(), kit_id),
    )


def save_sheet(conn: sqlite3.Connection, kit: dict, form, user: User) -> None:
    """A person saving the sheet is a person vouching for it."""
    old = kit["sheet"]
    checked = {pdftext.squash(r["quote"]): r["check"] for r in old["results"] if r["quote"] and r["check"] in ("found", "missing")}
    results = []
    for said, quote in list(zip(form.getlist("result_text"), form.getlist("result_quote")))[:MAX_RESULTS]:
        said, quote = line(said, 500), line(quote, 700)
        if said:
            # A quote left as the model gave it keeps its mark. One that was typed
            # or changed cannot be checked: the paper is no longer here.
            results.append({"text": said, "quote": quote, "check": checked.get(pdftext.squash(quote), "typed") if quote else ""})
    new = {
        "finding": line(form.get("finding"), 500), "studied": line(form.get("studied"), 500), "method": line(form.get("method"), 500),
        "results": results, "matters": line(form.get("matters"), 700), "funder": line(form.get("funder"), 300),
    }
    if not new["finding"]:
        raise Refused("The fact sheet needs the main finding, in one sentence.")
    conn.execute(
        "UPDATE kit SET facts = ?, facts_version = facts_version + ?, facts_confirmed_at = ?, facts_confirmed_by = ?, updated_at = ? WHERE id = ?",
        (json.dumps(new), 0 if new == old else 1, clock.stamp(), user.email, clock.stamp(), kit["id"]),
    )


# ------------------------------------------------------------------- drafts


def _posts(row: dict) -> list[str]:
    try:
        value = json.loads(row["body"])
    except (ValueError, TypeError):
        return []
    return [str(p) for p in value] if isinstance(value, list) else []


def drafts(conn: sqlite3.Connection, kit: dict, key: str, moment: str) -> dict:
    """One person's posts for one moment, by platform. An X thread comes as a
    list of posts. 'stale' means the fact sheet has changed since it was written."""
    out = {}
    for row in conn.execute("SELECT * FROM draft WHERE kit_id = ? AND owner = ? AND moment = ?", (kit["id"], key, moment)).fetchall():
        d = dict(row)
        d["stale"] = bool(d["generated_at"]) and d["facts_version"] < kit["facts_version"]
        if d["platform"] == "x":
            d["posts"] = _posts(d)
        out[d["platform"]] = d
    return out


def _body(platform: str, value) -> str:
    if platform == "x":
        return json.dumps([p for p in (text(v, 1200) for v in list(value)[:MAX_THREAD]) if p])
    return text(value, 6000)


def _empty(platform: str, body: str) -> bool:
    return body in ("", "[]")


def store_written(conn: sqlite3.Connection, kit_id: int, key: str, moment: str, posts: dict, facts_version: int) -> None:
    """What the model wrote takes the draft's place. What was there is kept for one Restore."""
    now = clock.stamp()
    for platform in PLATFORMS:
        body = _body(platform, posts.get(platform) or ([] if platform == "x" else ""))
        if _empty(platform, body):
            continue
        conn.execute(
            "INSERT INTO draft (kit_id, owner, moment, platform, body, facts_version, generated_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (kit_id, owner, moment, platform) DO UPDATE SET previous = draft.body, body = excluded.body,"
            " facts_version = excluded.facts_version, generated_at = excluded.generated_at, edited_at = NULL, edited_by = NULL",
            (kit_id, key, moment, platform, body, facts_version, now),
        )


def save_drafts(conn: sqlite3.Connection, kit: dict, key: str, moment: str, form, user: User) -> int:
    """Someone's own edits. Returns how many posts changed."""
    existing, changed, now = drafts(conn, kit, key, moment), 0, clock.stamp()
    for platform in PLATFORMS:
        body = _body(platform, form.getlist("x") if platform == "x" else form.get(platform))
        old = existing.get(platform)
        if old:
            if body == old["body"]:
                continue
            conn.execute(
                "UPDATE draft SET body = ?, edited_at = ?, edited_by = ? WHERE kit_id = ? AND owner = ? AND moment = ? AND platform = ?",
                (body, now, user.email, kit["id"], key, moment, platform),
            )
        elif not _empty(platform, body):
            conn.execute(
                "INSERT INTO draft (kit_id, owner, moment, platform, body, facts_version, edited_at, edited_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (kit["id"], key, moment, platform, body, kit["facts_version"], now, user.email),
            )
        else:
            continue
        changed += 1
    return changed


def restore(conn: sqlite3.Connection, kit_id: int, key: str, moment: str) -> int:
    """Swap each post with the one it replaced. Doing it twice puts things back."""
    return conn.execute(
        "UPDATE draft SET body = previous, previous = body, edited_at = NULL, edited_by = NULL"
        " WHERE kit_id = ? AND owner = ? AND moment = ? AND previous != ''",
        (kit_id, key, moment),
    ).rowcount


# --------------------------------------------------------------------- jobs


def job(conn: sqlite3.Connection, kit_id: int, kind: str, key: str = "") -> Optional[dict]:
    """A model run, or None if it was never started. One left 'working' past
    the deadline (the process was restarted under it) reads as failed."""
    row = conn.execute("SELECT * FROM job WHERE kit_id = ? AND kind = ? AND owner = ?", (kit_id, kind, key)).fetchone()
    if not row:
        return None
    row = dict(row)
    if row["status"] == "working" and datetime.fromisoformat(row["started_at"]) + JOB_DEADLINE < clock.now():
        row.update(status="failed", detail="It stopped before finishing. Try again.")
    row["elapsed"] = max(0, int((clock.now() - datetime.fromisoformat(row["started_at"])).total_seconds())) if row["status"] == "working" else 0
    return row


def start_job(conn: sqlite3.Connection, kit_id: int, kind: str, key: str, by: str) -> str:
    """Record a run as working. Returns the run's mark, which whoever does the
    work hands back to finish it."""
    existing = job(conn, kit_id, kind, key)
    if existing and existing["status"] == "working":
        raise Refused("That is already being written. It can take a few minutes when ARC is busy.")
    run = clock.stamp()
    conn.execute(
        "INSERT OR REPLACE INTO job (kit_id, kind, owner, status, started_by, started_at) VALUES (?, ?, ?, 'working', ?, ?)",
        (kit_id, kind, key, by, run),
    )
    return run


def is_run(conn: sqlite3.Connection, kit_id: int, kind: str, key: str, run: str) -> bool:
    """Whether this run is still the one on record. It is not once the job was
    given up on and run again, or the kit was deleted: a late result is then
    dropped, so it cannot land on top of the newer one or of someone's edits."""
    row = conn.execute("SELECT started_at FROM job WHERE kit_id = ? AND kind = ? AND owner = ?", (kit_id, kind, key)).fetchone()
    return bool(row) and row["started_at"] == run


def finish_job(conn: sqlite3.Connection, kit_id: int, kind: str, key: str, run: str, status: str, detail: str) -> None:
    conn.execute(
        "UPDATE job SET status = ?, detail = ?, finished_at = ? WHERE kit_id = ? AND kind = ? AND owner = ? AND started_at = ?",
        (status, detail[:500], clock.stamp(), kit_id, kind, key, run),
    )


# --------------------------------------------------------------- photo bank

PHOTO_KINDS = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
MAX_PHOTO = 10 * 1024 * 1024
MAX_PHOTOS = 30


def photo_kind(data: bytes) -> str:
    """What a file is, from its first bytes, never from its name or what the
    browser called it. Empty for anything that is not a PNG, JPEG or WebP."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return ""


def photo_dir(kit_id: int):
    return config.data_dir() / "photos" / str(int(kit_id))


def photo_path(row: dict):
    # Built from two numbers and one of three fixed endings: nothing a person typed.
    return photo_dir(row["kit_id"]) / f"{int(row['id'])}.{row['kind'] if row['kind'] in PHOTO_KINDS else 'bin'}"


def photos(conn: sqlite3.Connection, kit_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM photo WHERE kit_id = ? ORDER BY id DESC", (kit_id,)).fetchall()]


def photo(conn: sqlite3.Connection, kit_id: int, photo_id: int) -> Optional[dict]:
    row = conn.execute("SELECT * FROM photo WHERE kit_id = ? AND id = ?", (kit_id, photo_id)).fetchone()
    return dict(row) if row else None


def add_photos(conn: sqlite3.Connection, kit: dict, user: User, files: list[tuple[str, bytes]]) -> int:
    """Put pictures in a kit's bank. All of them or none: each is checked
    before the first is kept."""
    if not files:
        raise Refused("Choose at least one picture.")
    have = conn.execute("SELECT COUNT(*) FROM photo WHERE kit_id = ?", (kit["id"],)).fetchone()[0]
    if have + len(files) > MAX_PHOTOS:
        raise Refused(f"A kit holds {MAX_PHOTOS} pictures. This one has {have}.")
    kinds = []
    for name, data in files:
        shown = line(name, 120) or "picture"
        if len(data) > MAX_PHOTO:
            raise Refused(f"{shown} is over 10 MB.")
        kind = photo_kind(data)
        if not kind:
            raise Refused(f"{shown} is not a PNG, JPEG or WebP picture. A photo from an iPhone may be HEIC: export it as JPEG first.")
        kinds.append((shown, kind))
    photo_dir(kit["id"]).mkdir(parents=True, exist_ok=True)
    written = []
    try:
        for (shown, kind), (_, data) in zip(kinds, files):
            cursor = conn.execute(
                "INSERT INTO photo (kit_id, uploaded_by, name, kind, bytes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (kit["id"], user.email, shown, kind, len(data), clock.stamp()),
            )
            path = photo_path({"kit_id": kit["id"], "id": cursor.lastrowid, "kind": kind})
            written.append(path)
            path.write_bytes(data)
    except BaseException:  # the rows go with the transaction; the files must go too
        for path in written:
            path.unlink(missing_ok=True)
        raise
    return len(files)


def may_delete_photo(user: User, kit: dict, row: dict) -> bool:
    return user.pi or user.email in (row["uploaded_by"], kit["created_by"])


def delete_photo(conn: sqlite3.Connection, user: User, kit: dict, photo_id: int) -> None:
    row = photo(conn, kit["id"], photo_id)
    if not row:
        raise Refused("That picture is not in this kit.")
    if not may_delete_photo(user, kit, row):
        raise Refused("Only whoever uploaded a picture, whoever made the kit, or the PI can delete it.")
    conn.execute("DELETE FROM photo WHERE id = ?", (row["id"],))
    photo_path(row).unlink(missing_ok=True)


# ------------------------------------------------------- how the talk went

RECAP = 1500


def recap(conn: sqlite3.Connection, kit_id: int, owner: str) -> str:
    row = conn.execute("SELECT body FROM recap WHERE kit_id = ? AND owner = ?", (kit_id, owner)).fetchone()
    return row["body"] if row else ""


def save_recap(conn: sqlite3.Connection, kit_id: int, owner: str, value) -> None:
    body = text(value, RECAP)
    if body:
        conn.execute(
            "INSERT INTO recap (kit_id, owner, body, updated_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (kit_id, owner) DO UPDATE SET body = excluded.body, updated_at = excluded.updated_at",
            (kit_id, owner, body, clock.stamp()),
        )
    else:
        conn.execute("DELETE FROM recap WHERE kit_id = ? AND owner = ?", (kit_id, owner))


def fail_orphans(conn: sqlite3.Connection) -> None:
    """At startup: a run still 'working' belonged to a process that is gone.
    Say so now, not at the deadline half an hour on. (If the old process is
    in fact still finishing it, its result is stored all the same.)"""
    conn.execute(
        "UPDATE job SET status = 'failed', detail = 'The tool restarted while this was running. Try again.', finished_at = ? WHERE status = 'working'",
        (clock.stamp(),),
    )


def working(conn: sqlite3.Connection, kit_id: int) -> list[dict]:
    rows = conn.execute("SELECT kind, owner FROM job WHERE kit_id = ? AND status = 'working'", (kit_id,)).fetchall()
    return [j for j in (job(conn, kit_id, r["kind"], r["owner"]) for r in rows) if j and j["status"] == "working"]


# ---------------------------------------------------------------- reminders

REMIND_AT = time(7, 0)
REMIND_BEFORE = timedelta(hours=2)
REMIND_CEILING = 6  # reminders one mailbox gets in a day, from everyone
REMIND_MOST = 3  # reminders one mailbox gets in a day from one person's kits


def talk_when(kit: dict) -> str:
    """The talk's time and place, as a person would say it."""
    parts = [kit["talk_date"]]
    if kit["talk_time"]:
        parts.append(f"{kit['talk_time']} {kit['talk_tz']}".strip())
    if kit["talk_where"]:
        parts.append(kit["talk_where"])
    return ", ".join(p for p in parts if p)


def remind_window(kit: dict) -> Optional[tuple[datetime, datetime]]:
    """When the reminder may go out: from 07:00 where the talk is, or two hours
    before it if that is earlier, until the end of that day there. After that
    it would be about yesterday, and is not sent."""
    if not kit["talk_date"]:
        return None
    try:
        zone = ZoneInfo(kit["talk_tz"] or DEFAULT_TZ)
        day = datetime.strptime(kit["talk_date"], "%Y-%m-%d").date()
    except (KeyError, ValueError, OSError):
        return None
    try:
        start = datetime.combine(day, REMIND_AT, zone)
        if kit["talk_time"]:
            hour, minute = (int(n) for n in kit["talk_time"].split(":"))
            start = min(start, datetime.combine(day, time(hour, minute), zone) - REMIND_BEFORE)
        end = datetime.combine(day, time(23, 59, 59), zone)
        return start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    except (ValueError, OverflowError):  # one kit's odd date must not stop everyone's reminders
        return None


def due_reminders(conn: sqlite3.Connection) -> list[dict]:
    now, out = clock.now(), []
    for row in conn.execute("SELECT * FROM kit WHERE talk_date != '' AND reminded_at IS NULL").fetchall():
        try:
            window = remind_window(dict(row))
            if window and window[0] <= now <= window[1]:
                out.append(_view(row))
        except Exception:  # noqa: BLE001 - skip the one kit, keep the rest
            continue
    return out


def recipients(conn: sqlite3.Connection, kit: dict) -> list[str]:
    """The lab members on the paper whose address the lab mailer will take.
    One address outside its domain and it refuses the whole message."""
    suffix = "@" + config.mail_domain()
    since = (clock.now() - timedelta(days=1)).isoformat()
    out, seen = [], set()
    for email in sorted(a["email"] for a in authors(conn, kit["id"]) if a["email"].endswith(suffix))[:20]:
        # Moving a talk arms its reminder again, and a kit can be deleted and
        # made again. Neither may be a way to mail someone over and over. The
        # count is per kit creator, so one person's kits cannot use up the
        # reminders another person's kits would send.
        box = mailbox(email)
        sent = conn.execute(
            "SELECT COUNT(*) FROM reminder_log WHERE email = ? AND by = ? AND sent_at > ?", (box, kit["created_by"], since),
        ).fetchone()[0]
        # And a ceiling whoever's kits they are: the people on a kit can move
        # its talk too, so the creator is not always who armed the reminder.
        in_all = conn.execute("SELECT COUNT(*) FROM reminder_log WHERE email = ? AND sent_at > ?", (box, since)).fetchone()[0]
        if box not in seen and sent < REMIND_MOST and in_all < REMIND_CEILING:
            seen.add(box)
            out.append(email)
    return out


def mailbox(email: str) -> str:
    """The mailbox an address delivers to: name+anything@ is name@."""
    name, _, domain = email.partition("@")
    return f"{name.split('+')[0]}@{domain}"


def log_reminded(conn: sqlite3.Connection, kit: dict, to: list[str]) -> None:
    conn.execute("DELETE FROM reminder_log WHERE sent_at < ?", ((clock.now() - timedelta(days=7)).isoformat(),))
    conn.executemany(
        "INSERT INTO reminder_log (email, by, sent_at) VALUES (?, ?, ?)",
        [(mailbox(email), kit["created_by"], clock.now().isoformat()) for email in to],
    )


def mark_reminded(conn: sqlite3.Connection, kit_id: int) -> None:
    conn.execute("UPDATE kit SET reminded_at = ? WHERE id = ?", (clock.stamp(), kit_id))
