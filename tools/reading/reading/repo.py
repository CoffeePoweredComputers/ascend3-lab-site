"""Queries and writes. The rules about who may do what to which entry live
here; the arithmetic lives in scoring.py."""

from __future__ import annotations

import re
import sqlite3
from typing import Optional

from reading import events, metadata, peaks, scoring, weeks
from reading.auth import User
from reading.scoring import GOAL_MAX, GOAL_MIN

MIN_WORDS = 60
MAX_REFLECTION_CHARS = 4000
MAX_TAGS = 3
FEED_LIMIT = 100
GRID_WEEKS = 8

PROMPTS = {
    "r_claim": "What does the paper claim, and what is the evidence?",
    "r_critique": "What do you not buy, or what is missing?",
    "r_use": "What does it change for your own work?",
}

# An entry with its paper and who wrote it.
_ENTRY = """
    SELECT e.*, p.doi, p.arxiv_id, p.title, p.authors, p.year, p.venue, p.url,
           m.display_name, m.discord_id
    FROM entry e JOIN paper p ON p.id = e.paper_id JOIN member m ON m.id = e.member_id
"""


class Refused(Exception):
    """A rule said no. The message is shown to the person who asked."""


def _text(form, key: str, limit: int) -> str:
    """A one-line field: whitespace collapsed, refused if over its limit."""
    value = " ".join(str(form.get(key) or "").split())
    if len(value) > limit:
        raise Refused(f"One of the short fields is too long: {limit} characters at most.")
    return value


def _many(form, key: str) -> list[str]:
    if hasattr(form, "getlist"):
        return [str(v) for v in form.getlist(key)]
    value = form.get(key) or []
    return [str(v) for v in value] if isinstance(value, (list, tuple)) else [str(value)]


# ------------------------------------------------------------------- members


def members(conn: sqlite3.Connection, everyone: bool = False) -> list[sqlite3.Row]:
    return conn.execute(f"SELECT * FROM member {'' if everyone else 'WHERE active = 1'} ORDER BY display_name COLLATE NOCASE, id").fetchall()


def member(conn: sqlite3.Connection, member_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM member WHERE id = ?", (member_id,)).fetchone()


def _goal_size(value) -> int:
    try:
        n = int(str(value))
    except ValueError:
        n = 0
    if not GOAL_MIN <= n <= GOAL_MAX:
        raise Refused(f"A goal is {GOAL_MIN} to {GOAL_MAX} papers a week.")
    return n


def _name(value: str, email: str) -> str:
    name = " ".join((value or "").split()) or email.split("@")[0]
    if len(name) > 40:
        raise Refused("A display name is 40 characters at most.")
    return name


def join(conn: sqlite3.Connection, user: User, form) -> int:
    """Become a reader: a goal, starting this week. Someone the PI set inactive
    comes back the same way, with their history."""
    n = _goal_size(form.get("goal"))
    row = conn.execute("SELECT * FROM member WHERE email = ?", (user.email,)).fetchone()
    if row and row["active"]:
        raise Refused("You have already joined.")
    if row:
        conn.execute("UPDATE member SET active = 1 WHERE id = ?", (row["id"],))
        member_id = row["id"]
    else:
        member_id = conn.execute(
            "INSERT INTO member (email, uid, display_name, joined_at) VALUES (?, ?, ?, ?)",
            (user.email, user.uid, _name(str(form.get("display_name") or ""), user.email), weeks.stamp()),
        ).lastrowid
    conn.execute(
        "INSERT OR REPLACE INTO goal (member_id, week_start, n, set_at) VALUES (?, ?, ?, ?)",
        (member_id, weeks.this_week(), n, weeks.stamp()),
    )
    return member_id


def goal_for(conn: sqlite3.Connection, member_id: int, week: str) -> Optional[int]:
    row = conn.execute(
        "SELECT n FROM goal WHERE member_id = ? AND week_start <= ? ORDER BY week_start DESC LIMIT 1", (member_id, week)
    ).fetchone()
    return row["n"] if row else None


def save_settings(conn: sqlite3.Connection, user: User, form) -> None:
    me = user.member
    discord = "".join(str(form.get("discord_id") or "").split())
    if discord and not re.fullmatch(r"\d{15,22}", discord):
        raise Refused("A Discord user id is a long number. In Discord: Settings, Advanced, Developer Mode, then right-click your name and Copy User ID.")
    conn.execute(
        "UPDATE member SET display_name = ?, discord_id = ? WHERE id = ?",
        (_name(str(form.get("display_name") or ""), user.email), discord or None, me["id"]),
    )
    n = _goal_size(form.get("goal"))
    next_week = weeks.shift(weeks.this_week(), 1)
    if n != goal_for(conn, me["id"], next_week):
        # From next Monday: a goal cannot be lowered on Sunday to rescue the week.
        conn.execute(
            "INSERT OR REPLACE INTO goal (member_id, week_start, n, set_at) VALUES (?, ?, ?, ?)",
            (me["id"], next_week, n, weeks.stamp()),
        )


def set_active(conn: sqlite3.Connection, member_id: int, active: bool) -> None:
    conn.execute("UPDATE member SET active = ? WHERE id = ?", (1 if active else 0, member_id))


# ----------------------------------------------------------------- standings


def _reads(conn: sqlite3.Connection) -> list[scoring.Read]:
    rows = conn.execute("SELECT id, member_id, paper_id, reflected_at, genai FROM entry WHERE void_at IS NULL")
    return [scoring.Read(r["id"], r["member_id"], r["paper_id"], r["reflected_at"], r["genai"] == "none") for r in rows]


def credits(conn: sqlite3.Connection) -> list[scoring.Credit]:
    """Every recommendation credit there is, worked out from the rows."""
    flags = [
        scoring.Flag(r["member_id"], r["paper_id"], r["must_read_at"])
        for r in conn.execute("SELECT member_id, paper_id, must_read_at FROM entry WHERE must_read = 1 AND void_at IS NULL")
    ]
    tags = [
        scoring.Tag(r["member_id"], r["tagged_member_id"], r["paper_id"], r["created_at"])
        for r in conn.execute(
            "SELECT e.member_id, t.tagged_member_id, e.paper_id, t.created_at FROM tag t JOIN entry e ON e.id = t.entry_id WHERE e.void_at IS NULL"
        )
    ]
    return scoring.credits(_reads(conn), flags, tags)


def standings(conn: sqlite3.Connection) -> dict[int, scoring.Standing]:
    """Everyone's points, streak and altitude as of now, inactive members too."""
    reads, earned = _reads(conn), credits(conn)
    breaks = {r["week_start"] for r in conn.execute("SELECT week_start FROM lab_break")}
    goals: dict[int, dict[str, int]] = {}
    for r in conn.execute("SELECT member_id, week_start, n FROM goal"):
        goals.setdefault(r["member_id"], {})[r["week_start"]] = r["n"]
    this = weeks.this_week()
    return {
        m["id"]: scoring.tally(
            m["id"],
            weeks.week_of(m["joined_at"]),
            goals.get(m["id"], {}),
            [r for r in reads if r.member_id == m["id"]],
            [c.week for c in earned if c.recommender == m["id"]],
            breaks,
            this,
        )
        for m in members(conn, everyone=True)
    }


def board(conn: sqlite3.Connection, period: str = "week", week: Optional[str] = None, all_: Optional[dict] = None) -> dict:
    """The leaderboard: for one week (this one unless told), or for all time.
    The page, the API and the Monday event all get this shape."""
    all_ = all_ or standings(conn)
    week = week or weeks.this_week()
    people = {m["id"]: m for m in members(conn)}

    def row(member_id: int, rank: Optional[int]) -> dict:
        s = all_[member_id]
        score = s.weeks.get(week) or scoring.WeekScore(week)
        return {
            "rank": rank,
            "member": events.member_json(people[member_id]),
            "points": score.points if period == "week" else s.points,
            "papers": score.papers if period == "week" else s.papers,
            "goal": score.goal,
            "goal_met": score.met,
            "streak_weeks": s.streak,
            "weeks_met": s.weeks_met,
            "feet": s.feet,
            "peak": scoring.peak_json(peaks.passed(s.feet)),
        }

    points = {i: (all_[i].weeks[week].points if week in all_[i].weeks else 0) if period == "week" else all_[i].points for i in people}
    ranks, rest = scoring.ranked(points)
    rest.sort(key=lambda i: people[i]["display_name"].lower())
    lab_feet = sum(s.feet for s in all_.values())
    return {
        "period": period,
        "week": week,
        "lab_papers": sum(s.weeks[week].papers for s in all_.values() if week in s.weeks),
        "lab_feet": lab_feet,
        "lab_peak": scoring.peak_json(peaks.passed(lab_feet)),
        "rows": [row(i, rank) for rank, i in ranks],
        "unranked": [row(i, None) for i in rest],
    }


# -------------------------------------------------------------------- papers


def title_key(title: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", title.lower()).split())


def paper(conn: sqlite3.Connection, paper_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM paper WHERE id = ?", (paper_id,)).fetchone()


def find_paper(conn: sqlite3.Connection, doi: str = "", arxiv_id: str = "", title: str = "") -> Optional[sqlite3.Row]:
    """The lab's row for this paper, if someone has logged it already."""
    if doi:
        row = conn.execute("SELECT * FROM paper WHERE doi = ?", (doi,)).fetchone()
        if row:
            return row
    if arxiv_id:
        row = conn.execute("SELECT * FROM paper WHERE arxiv_id = ?", (arxiv_id,)).fetchone()
        if row:
            return row
    key = title_key(title)
    return conn.execute("SELECT * FROM paper WHERE title_key = ? ORDER BY id LIMIT 1", (key,)).fetchone() if key else None


def _paper(conn: sqlite3.Connection, me: sqlite3.Row, form) -> int:
    """The paper a log form is about: the lab's row for it, or a new one."""
    chosen = str(form.get("paper_id") or "")
    if chosen.isdigit() and paper(conn, int(chosen)):
        return int(chosen)
    title = _text(form, "title", 300)
    if not title:
        raise Refused("A paper needs a title.")
    doi, arxiv_id = metadata.clean_doi(str(form.get("doi") or "")), metadata.clean_arxiv(str(form.get("arxiv_id") or ""))
    found = find_paper(conn, doi, arxiv_id, title)
    if found:
        return found["id"]
    year = str(form.get("year") or "").strip()
    if year and not (year.isdigit() and 1800 <= int(year) <= 2200):
        raise Refused("The year is four digits, or left blank.")
    url = _text(form, "url", 500)
    if url and not re.match(r"https?://", url):
        raise Refused("A link starts with https://.")
    source = str(form.get("meta_source") or "")
    return conn.execute(
        "INSERT INTO paper (doi, arxiv_id, title, authors, year, venue, url, title_key, meta_source, added_by, added_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            doi or None, arxiv_id or None, title, _text(form, "authors", 500), int(year) if year else None,
            _text(form, "venue", 200), url, title_key(title), source if source in ("crossref", "datacite") else "typed",
            me["id"], weeks.stamp(),
        ),
    ).lastrowid


# ------------------------------------------------------------------- to read


def save_to_read(conn: sqlite3.Connection, user: User, form) -> int:
    """Put a paper on your own list before reading it. Earns nothing."""
    me = user.member
    paper_id = _paper(conn, me, form)
    if conn.execute("SELECT 1 FROM entry WHERE member_id = ? AND paper_id = ?", (me["id"], paper_id)).fetchone():
        raise Refused("You have already logged this paper.")
    conn.execute("INSERT OR IGNORE INTO to_read (member_id, paper_id, added_at) VALUES (?, ?, ?)", (me["id"], paper_id, weeks.stamp()))
    return paper_id


def to_read(conn: sqlite3.Connection, me_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT p.*, q.added_at AS listed_at FROM to_read q JOIN paper p ON p.id = q.paper_id"
        " WHERE q.member_id = ? ORDER BY q.added_at DESC, p.id DESC",
        (me_id,),
    ).fetchall()


def drop_to_read(conn: sqlite3.Connection, me_id: int, paper_id: int) -> None:
    conn.execute("DELETE FROM to_read WHERE member_id = ? AND paper_id = ?", (me_id, paper_id))


# ------------------------------------------------------------------- entries


def _reflection(conn: sqlite3.Connection, member_id: int, form, editing: Optional[int] = None) -> dict:
    """The three answers and the GenAI question, checked. Nothing grades the
    text: the lab can read it, and that is the check."""
    parts = {key: str(form.get(key) or "").strip() for key in PROMPTS}
    if not all(parts.values()):
        raise Refused("All three reflection prompts need an answer.")
    words = sum(len(p.split()) for p in parts.values())
    if words < MIN_WORDS:
        raise Refused(f"The reflection is {words} words. It needs {MIN_WORDS} across the three prompts.")
    if sum(len(p) for p in parts.values()) > MAX_REFLECTION_CHARS:
        raise Refused(f"The reflection is over {MAX_REFLECTION_CHARS:,} characters. Trim it a little.")
    genai = str(form.get("genai") or "")
    if genai not in ("none", "used"):
        raise Refused("Answer the GenAI question: either answer is fine.")

    def squash(*texts: str) -> str:
        return " ".join(" ".join(texts).lower().split())

    mine = squash(*parts.values())
    for old in conn.execute("SELECT id, r_claim, r_critique, r_use FROM entry WHERE member_id = ?", (member_id,)):
        if old["id"] != editing and squash(old["r_claim"], old["r_critique"], old["r_use"]) == mine:
            raise Refused("That is word for word one of your earlier reflections. Write this paper its own.")
    return {**parts, "note": _text(form, "note", 500), "genai": genai, "genai_note": _text(form, "genai_note", 500) if genai == "used" else ""}


def _tagged(conn: sqlite3.Connection, me_id: int, form, already: frozenset = frozenset()) -> list[int]:
    """The members newly ticked on a form: active, not yourself, 3 a paper."""
    active = {m["id"] for m in members(conn)}
    chosen = sorted({int(v) for v in _many(form, "tag") if v.isdigit()} & active - {me_id} - already)
    if len(chosen) + len(already) > MAX_TAGS:
        raise Refused(f"Tag up to {MAX_TAGS} people on a paper.")
    return chosen


def entry(conn: sqlite3.Connection, user: User, entry_id: int) -> sqlite3.Row:
    """One entry. A voided one exists only for its author and the PI."""
    row = conn.execute(_ENTRY + " WHERE e.id = ?", (entry_id,)).fetchone()
    if not row or (row["void_at"] and not user.pi and row["member_id"] != user.id):
        raise LookupError("No such entry.")
    return row


def tags_on(conn: sqlite3.Connection, entry_ids: list[int]) -> dict[int, list[sqlite3.Row]]:
    """{entry: the members tagged on it}."""
    out: dict[int, list[sqlite3.Row]] = {}
    if entry_ids:
        marks = ",".join("?" * len(entry_ids))
        for r in conn.execute(
            f"SELECT t.entry_id, m.id, m.display_name, m.discord_id FROM tag t JOIN member m ON m.id = t.tagged_member_id"
            f" WHERE t.entry_id IN ({marks}) ORDER BY t.id",
            entry_ids,
        ):
            out.setdefault(r["entry_id"], []).append(r)
    return out


def log(conn: sqlite3.Connection, user: User, form) -> dict:
    """Log a paper with its reflection. Returns what it earned, for the page:
    {entry_id, points, feet, crossed (a Peak or None), goal_met}."""
    me = user.member
    paper_id = _paper(conn, me, form)
    if conn.execute("SELECT 1 FROM entry WHERE member_id = ? AND paper_id = ?", (me["id"], paper_id)).fetchone():
        raise Refused("You have already logged this paper. One entry per paper.")
    fields = _reflection(conn, me["id"], form)
    tagged = _tagged(conn, me["id"], form)
    flagged = bool(form.get("must_read"))

    before = standings(conn)
    at = weeks.stamp()
    entry_id = conn.execute(
        "INSERT INTO entry (member_id, paper_id, note, r_claim, r_critique, r_use, reflected_at, genai, genai_note, must_read, must_read_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            me["id"], paper_id, fields["note"], fields["r_claim"], fields["r_critique"], fields["r_use"], at,
            fields["genai"], fields["genai_note"], 1 if flagged else 0, at if flagged else None,
        ),
    ).lastrowid
    drop_to_read(conn, me["id"], paper_id)
    after = standings(conn)

    row = entry(conn, user, entry_id)
    mine_before, mine_after = before[me["id"]], after[me["id"]]
    crossed = peaks.crossed(mine_before.feet, mine_after.feet)
    climbed = scoring.peak_json(crossed)
    week = weeks.week_of(at)
    gained = mine_after.points - mine_before.points
    base = {"entry_id": entry_id, "member": events.member_json(me), "paper": events.paper_json(row), "note": fields["note"], "link": events.link(entry_id)}
    events.emit(conn, "paper.logged", {**base, "points": gained, "feet": mine_after.feet, "climbed_past": climbed})

    # Whoever recommended it, if anyone did before this was written.
    credit = next((c for c in credits(conn) if c.entry_id == entry_id), None)
    if credit:
        events.emit(conn, "recommendation.read", {
            "recommender": events.member_json(member(conn, credit.recommender)),
            "reader": events.member_json(me),
            "paper": events.paper_json(row),
            # 0 once the recommender's 15 points for the week are used up.
            "points": after[credit.recommender].points - before[credit.recommender].points,
            "via": credit.via,
        })

    goal_met = mine_after.weeks[week].met and not mine_before.weeks[week].met
    if goal_met:
        score = mine_after.weeks[week]
        events.emit(conn, "goal.met", {
            "member": events.member_json(me), "goal": score.goal, "papers": score.scoring,
            "streak_weeks": mine_after.streak, "feet": mine_after.feet, "climbed_past": climbed,
        }, dedupe_key=f"goal.met:{week}:{me['id']}")

    _announce(conn, row, me, flagged, tagged)
    return {"entry_id": entry_id, "points": gained, "feet": mine_after.feet, "crossed": crossed, "goal_met": goal_met}


def _announce(conn: sqlite3.Connection, row: sqlite3.Row, me: sqlite3.Row, flagged: bool, tagged: list[int]) -> None:
    """Record new tags, and tell the bot about them and a must-read flag."""
    base = {"entry_id": row["id"], "paper": events.paper_json(row), "note": row["note"], "link": events.link(row["id"])}
    if flagged:
        # Once per entry, however often the flag is taken off and put back.
        events.emit(conn, "mustread.flagged", {**base, "member": events.member_json(me)}, dedupe_key=f"mustread.flagged:{row['id']}")
    for member_id in tagged:
        conn.execute("INSERT INTO tag (entry_id, tagged_member_id, created_at) VALUES (?, ?, ?)", (row["id"], member_id, weeks.stamp()))
        events.emit(conn, "member.tagged", {**base, "by": events.member_json(me), "tagged": events.member_json(member(conn, member_id))})


def edit(conn: sqlite3.Connection, user: User, row: sqlite3.Row, form) -> None:
    """The author changes their reflection, flags it, or tags more people.
    When it was written does not change, so neither does its week."""
    if row["member_id"] != user.id:
        raise Refused("Only its author can change an entry.")
    if row["void_at"]:
        raise Refused("This entry was voided. It cannot be changed.")
    fields = _reflection(conn, user.id, form, editing=row["id"])
    already = frozenset(t["id"] for t in tags_on(conn, [row["id"]]).get(row["id"], []))
    tagged = _tagged(conn, user.id, form, already)
    flagged = bool(form.get("must_read"))
    conn.execute(
        "UPDATE entry SET note = ?, r_claim = ?, r_critique = ?, r_use = ?, genai = ?, genai_note = ?, must_read = ?, must_read_at = ? WHERE id = ?",
        (
            fields["note"], fields["r_claim"], fields["r_critique"], fields["r_use"], fields["genai"], fields["genai_note"],
            1 if flagged else 0, (row["must_read_at"] if row["must_read"] else weeks.stamp()) if flagged else None, row["id"],
        ),
    )
    _announce(conn, entry(conn, user, row["id"]), user.member, flagged and not row["must_read"], tagged)


def void(conn: sqlite3.Connection, user: User, row: sqlite3.Row, reason: str) -> None:
    """The PI takes an entry out of the count. Everything worked out from it
    (points, the goal, the streak, altitude, credits) follows by itself."""
    reason = " ".join((reason or "").split())
    if not reason:
        raise Refused("Say why, in a few words. The author sees the reason.")
    conn.execute("UPDATE entry SET void_at = ?, void_by = ?, void_reason = ? WHERE id = ?", (weeks.stamp(), user.email, reason[:300], row["id"]))


def restore(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    conn.execute("UPDATE entry SET void_at = NULL, void_by = NULL, void_reason = '' WHERE id = ?", (row["id"],))


# --------------------------------------------------------------------- lists


def feed(conn: sqlite3.Connection, me_id: Optional[int], which: str = "all", limit: int = FEED_LIMIT) -> list[sqlite3.Row]:
    """The lab's reflections, newest first. which: all, mustreads, or tagged (me)."""
    where, args = "e.void_at IS NULL", []
    if which == "mustreads":
        where += " AND e.must_read = 1"
    elif which == "tagged":
        where += " AND EXISTS (SELECT 1 FROM tag t WHERE t.entry_id = e.id AND t.tagged_member_id = ?)"
        args.append(me_id or 0)
    return conn.execute(_ENTRY + f" WHERE {where} ORDER BY e.reflected_at DESC, e.id DESC LIMIT ?", (*args, limit)).fetchall()


def my_week(conn: sqlite3.Connection, me_id: int) -> list[sqlite3.Row]:
    this = weeks.this_week()
    rows = conn.execute(_ENTRY + " WHERE e.member_id = ? AND e.void_at IS NULL ORDER BY e.reflected_at, e.id", (me_id,)).fetchall()
    return [r for r in rows if weeks.week_of(r["reflected_at"]) == this]


def readers(conn: sqlite3.Connection, paper_id: int) -> list[sqlite3.Row]:
    return conn.execute(_ENTRY + " WHERE e.paper_id = ? AND e.void_at IS NULL ORDER BY e.reflected_at, e.id", (paper_id,)).fetchall()


def must_reads(conn: sqlite3.Connection, me_id: Optional[int]) -> list[dict]:
    """Flagged papers: who flagged each, how many have read it, and whether
    you have. The ones you have not read come first."""
    out: dict[int, dict] = {}
    for r in conn.execute(_ENTRY + " WHERE e.void_at IS NULL AND e.paper_id IN (SELECT paper_id FROM entry WHERE must_read = 1 AND void_at IS NULL) ORDER BY e.reflected_at, e.id"):
        item = out.setdefault(r["paper_id"], {"paper": events.paper_json(r), "flagged_by": [], "readers": 0, "mine": None, "latest": ""})
        item["readers"] += 1
        if r["must_read"]:
            item["flagged_by"].append({"name": r["display_name"], "entry_id": r["id"], "note": r["note"]})
            item["latest"] = max(item["latest"], r["must_read_at"])
        if r["member_id"] == me_id:
            item["mine"] = r["id"]
    newest = sorted(out.values(), key=lambda i: i["latest"], reverse=True)
    return sorted(newest, key=lambda i: i["mine"] is not None)  # stable: unread first, newest first within each


def tagged_for(conn: sqlite3.Connection, me_id: int) -> list[sqlite3.Row]:
    """Papers someone tagged you on that you have not logged yet."""
    return conn.execute(
        _ENTRY + " JOIN tag t ON t.entry_id = e.id WHERE t.tagged_member_id = ? AND e.void_at IS NULL"
        " AND NOT EXISTS (SELECT 1 FROM entry x WHERE x.member_id = ? AND x.paper_id = e.paper_id) ORDER BY t.id DESC",
        (me_id, me_id),
    ).fetchall()


# --------------------------------------------------------------------- admin


def breaks(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM lab_break ORDER BY week_start DESC").fetchall()


def add_break(conn: sqlite3.Connection, user: User, day: str, label: str) -> str:
    """Switch a week off for everyone. Any day of the week names it."""
    week = weeks.week_of_day(day)
    if not week:
        raise Refused("Pick a date in the week to switch off.")
    conn.execute("INSERT OR REPLACE INTO lab_break (week_start, label, set_by) VALUES (?, ?, ?)", (week, " ".join(label.split())[:80], user.email))
    return week


def remove_break(conn: sqlite3.Connection, week: str) -> None:
    conn.execute("DELETE FROM lab_break WHERE week_start = ?", (week,))


def grid(conn: sqlite3.Connection, all_: dict) -> dict:
    """For the PI: every member with their goal and the last weeks' outcomes."""
    span = weeks.span(weeks.shift(weeks.this_week(), 1 - GRID_WEEKS), weeks.this_week())
    return {
        "weeks": span,
        "rows": [
            {"member": m, "standing": all_[m["id"]], "cells": [all_[m["id"]].weeks.get(w) for w in span]}
            for m in members(conn, everyone=True)
        ],
    }


def unaided_share(conn: sqlite3.Connection) -> Optional[int]:
    """The share of the lab's reflections answered "no GenAI", as a whole
    percentage. The one number about that answer anyone but its author sees."""
    row = conn.execute("SELECT COUNT(*) AS n, SUM(genai = 'none') AS none FROM entry WHERE void_at IS NULL").fetchone()
    return round(100 * row["none"] / row["n"]) if row["n"] else None


def export_rows(conn: sqlite3.Connection) -> list[list]:
    """Every entry, for a spreadsheet. No GenAI answer and no reflection text."""
    head = ["entry", "member", "week", "reflected_at", "title", "authors", "year", "venue", "doi", "must_read", "void"]
    rows = conn.execute(_ENTRY + " ORDER BY e.reflected_at, e.id").fetchall()
    return [head] + [
        [r["id"], r["display_name"], weeks.week_of(r["reflected_at"]), r["reflected_at"], r["title"], r["authors"], r["year"] or "",
         r["venue"], r["doi"] or "", r["must_read"], 1 if r["void_at"] else 0]
        for r in rows
    ]
