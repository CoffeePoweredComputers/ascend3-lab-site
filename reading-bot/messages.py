"""Turning reading-tool API answers into Discord message text.

Pure functions, no Discord and no network, so they can be tested alone.
Discord caps a message at 2,000 characters; every function here stays under
LIMIT and cuts lists rather than overflowing.
"""

from __future__ import annotations

from typing import Optional

LIMIT = 1900


def who(member: dict) -> str:
    """A mention when the person has linked Discord, else their name in bold."""
    return f"<@{member['discord_id']}>" if member.get("discord_id") else f"**{member['name']}**"


def paper_link(paper: dict, fallback: str) -> str:
    title = (paper.get("title") or "a paper").replace("]", ")").replace("[", "(")
    return f"[{title}](<{paper.get('url') or fallback}>)"


def _peak(peak: Optional[dict]) -> str:
    return f" · past {peak['name']}" if peak else ""


def tagged(event: dict) -> str:
    """The channel post for a member.tagged event."""
    d = event["data"]
    line = f"📚 {who(d['tagged'])}, **{d['by']['name']}** thinks you should read {paper_link(d['paper'], d['link'])}"
    if d.get("note"):
        line += f"\n> {d['note'][:300]}"
    line += f"\n[Their reflection](<{d['link']}>)"
    if not d["tagged"].get("discord_id"):
        line += "\n-# Add your Discord ID in the reading tracker's Settings to be pinged."
    return line[:LIMIT]


def board(answer: dict) -> str:
    title = "This week" if answer["period"] == "week" else "All time"
    lines = [f"🏆 **Reading leaderboard: {title}**", f"Lab: {answer['lab_papers']} papers this week · {answer['lab_feet']:,} ft climbed{_peak(answer.get('lab_peak'))}", ""]
    for r in answer["rows"]:
        goal = f" · goal {'✅' if r['goal_met'] else r['goal'] or '–'}" if answer["period"] == "week" else ""
        lines.append(f"**{r['rank']}.** {r['member']['name']}: {r['points']} pts · {r['papers']} papers{goal} · 🔥{r['streak_weeks']}")
    if answer["unranked"]:
        lines.append("")
        lines.append("Not yet: " + ", ".join(r["member"]["name"] for r in answer["unranked"]))
    return _fit(lines)


def stats(m: dict) -> str:
    goal = f"{m['papers_this_week']}/{m['goal']} this week" + (" ✅" if m["goal_met"] else "") if m.get("goal") else "no goal set"
    nxt = m.get("next_peak")
    lines = [
        f"⛰️ **{m['name']}**: {m['feet']:,} ft{_peak(m.get('peak'))}",
        f"{goal} · 🔥 {m['streak_weeks']}-week streak · {m['weeks_met']} weeks met · {m['points']} pts",
    ]
    if nxt:
        lines.append(f"Next up: {nxt['name']} ({nxt['feet'] - m['feet']:,} ft to go)")
    if m.get("freeze_available"):
        lines.append("🧊 Streak freeze available")
    return _fit(lines)


def waiting(m: dict) -> str:
    items = m.get("tagged") or []
    if not items:
        return f"Nothing waiting for **{m['name']}**. 📭"
    lines = [f"📬 **Tagged for {m['name']}**"]
    lines += [f"• {paper_link(t['paper'], t['link'])}, from {t['by']['name']}" for t in items]
    return _fit(lines)


def mustreads(answer: dict) -> str:
    items = answer["mustreads"]
    if not items:
        return "No must-reads flagged yet."
    lines = ["⭐ **Lab must-reads**"]
    lines += [f"• {paper_link(i['paper'], i['link'])}, flagged by {', '.join(i['flagged_by'])} · {i['readers']} read" for i in items]
    return _fit(lines)


def find_member(members: list[dict], discord_id: int) -> Optional[dict]:
    return next((m for m in members if m.get("discord_id") and str(m["discord_id"]) == str(discord_id)), None)


NOT_LINKED = "I don't know who that is in the reading tracker. Add your Discord ID on its Settings page: <https://ascend3.cs.vt.edu/tools/reading/settings>"


def _fit(lines: list[str]) -> str:
    out = ""
    for i, line in enumerate(lines):
        if len(out) + len(line) + 1 > LIMIT - 20:
            return out + f"…and {len(lines) - i} more"
        out += line + "\n"
    return out.rstrip()
