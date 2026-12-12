"""/api/v1: what the Discord bot asks for.

The bot runs on the same server and calls the tool's loopback port
(`tools.reading.port` in ~/.local/state/ascend-tools/status.json), which is
past nginx and the gate. So these routes take no notice of the X-Tool-*
headers and ask for a token instead: Authorization: Bearer READING_BOT_TOKEN.
With no token set on the server, the API is off (503).

Read only. No email address and no reflection text is ever in an answer.
"""

from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, HTTPException, Request

from reading import config, db, events, peaks, repo, scoring, weeks

MAX_EVENTS = 500


def token(request: Request) -> None:
    expected = config.bot_token()
    if not expected:
        raise HTTPException(503, "The bot API is off: READING_BOT_TOKEN is not set on the server.")
    given = request.headers.get("authorization", "")
    if not given.lower().startswith("bearer ") or not hmac.compare_digest(given[7:].strip().encode(), expected.encode()):
        raise HTTPException(401, "A valid bearer token is required.")


router = APIRouter(prefix="/api/v1", dependencies=[Depends(token)])


def _member(conn, m, all_) -> dict:
    s = all_[m["id"]]
    score = s.weeks.get(weeks.this_week())
    return {
        **events.member_json(m),
        "goal": score.goal if score else None,
        "papers_this_week": score.scoring if score else 0,
        "goal_met": bool(score and score.met),
        "points": s.points,
        "streak_weeks": s.streak,
        "weeks_met": s.weeks_met,
        "freeze_available": s.freeze,
        "feet": s.feet,
        "peak": scoring.peak_json(peaks.passed(s.feet)),
        "next_peak": scoring.peak_json(peaks.ahead(s.feet)),
    }


@router.get("/events")
def list_events(after: int = 0, limit: int = 100):
    limit = min(max(limit, 1), MAX_EVENTS)
    with db.db() as conn:
        found = events.after(conn, after, limit)
    # `next` is the cursor to send back: unchanged when there was nothing new.
    return {"events": found, "next": found[-1]["id"] if found else after}


@router.get("/leaderboard")
def leaderboard(period: str = "week"):
    if period not in ("week", "all"):
        raise HTTPException(400, "period is week or all.")
    with db.db() as conn:
        return repo.board(conn, period)


@router.get("/members")
def list_members():
    with db.db() as conn:
        all_ = repo.standings(conn)
        return {"members": [_member(conn, m, all_) for m in repo.members(conn)]}


@router.get("/members/{member_id}")
def one_member(member_id: int):
    with db.db() as conn:
        m = repo.member(conn, member_id)
        if not m or not m["active"]:
            raise HTTPException(404, "No such member.")
        waiting = [
            {"paper": events.paper_json(r), "by": {"id": r["member_id"], "name": r["display_name"], "discord_id": r["discord_id"]}, "link": events.link(r["id"])}
            for r in repo.tagged_for(conn, member_id)
        ]
        return {**_member(conn, m, repo.standings(conn)), "tagged": waiting}


@router.get("/mustreads")
def must_reads():
    with db.db() as conn:
        found = repo.must_reads(conn, None)
    return {"mustreads": [
        {"paper": i["paper"], "flagged_by": [f["name"] for f in i["flagged_by"]], "readers": i["readers"], "link": events.link(i["flagged_by"][0]["entry_id"])}
        for i in found
    ]}
