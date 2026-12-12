"""Points, streaks, the monthly freeze, ranks and altitude. Pure: no database,
no clock. repo.standings() loads the rows and calls in here, so nothing
computed is ever stored and voiding an entry corrects everything at once.

The rules, in one place:

  - a paper with a reflection scores 10, the first 5 in a week;
  - +2 on a scoring paper read and written up without GenAI;
  - +20 for meeting your own weekly goal, flat for any goal size;
  - +5 to whoever recommended a paper (tagged the reader, or flagged it
    must-read) when someone else writes their own reflection on it: one credit
    per paper and reader, 15 points a week at most;
  - every point is 10 feet climbed, for good.

The most a week can score is 5*12 + 20 + 15 = 95.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import NamedTuple, Optional

from reading import peaks, weeks

PAPER, UNAIDED, GOAL_MET, RECOMMENDED = 10, 2, 20, 5
PAPERS_A_WEEK = 5
RECOMMENDED_A_WEEK = 15
GOAL_MIN, GOAL_MAX = 1, 5

# One paper is 100 to 120 ft and a met week of two is 440 ft. A semester (15
# weeks) at a goal of two comes to 6,600 ft: past McAfee Knob, Mount Rogers
# and Mount Washington, with Mount Mitchell next. Five a week is 12,000 ft, a
# little short of Mount Fuji. Everest takes a few years. The README has the
# full reasoning.
FEET_PER_POINT = 10

TITLES = [
    (0, "At the trailhead"),
    (500, "Day hiker"),
    (2_000, "Ridge walker"),
    (5_000, "Scrambler"),
    (10_000, "Mountaineer"),
    (20_000, "Alpinist"),
    (29_032, "Above Everest"),
    (71_850, "Off-world"),
]


class Read(NamedTuple):
    """One member's reflection on one paper. Voided ones are never passed in."""
    entry_id: int
    member_id: int
    paper_id: int
    at: str  # stored UTC time; they all share one format, so they sort as text
    unaided: bool


class Flag(NamedTuple):
    """A paper someone flagged as a must-read."""
    member_id: int
    paper_id: int
    at: str


class Tag(NamedTuple):
    """"This person should read it.\""""
    by: int
    tagged: int
    paper_id: int
    at: str


class Credit(NamedTuple):
    recommender: int
    reader: int
    paper_id: int
    week: str
    via: str  # 'tag' or 'mustread'
    entry_id: int  # the reader's entry


def credits(reads: list[Read], flags: list[Flag], tags: list[Tag]) -> list[Credit]:
    """Who gets the recommendation credit for each reflection, if anyone.

    A recommendation counts only if it was made before the reader wrote (times
    are kept to the second, and the same second counts as before). A tag
    naming the reader beats a must-read flag; among equals the earliest wins.
    One credit per paper and reader, because there is one entry per paper and
    reader."""
    out = []
    for r in reads:
        tagged = [t for t in tags if t.tagged == r.member_id and t.paper_id == r.paper_id and t.by != r.member_id and t.at <= r.at]
        flagged = [f for f in flags if f.paper_id == r.paper_id and f.member_id != r.member_id and f.at <= r.at]
        if tagged:
            out.append(Credit(min(tagged, key=lambda t: t.at).by, r.member_id, r.paper_id, weeks.week_of(r.at), "tag", r.entry_id))
        elif flagged:
            out.append(Credit(min(flagged, key=lambda f: f.at).member_id, r.member_id, r.paper_id, weeks.week_of(r.at), "mustread", r.entry_id))
    return out


@dataclass
class WeekScore:
    week: str
    goal: Optional[int] = None
    papers: int = 0       # every reflection that week
    scoring: int = 0      # the ones that score: the first PAPERS_A_WEEK
    unaided: int = 0      # of the scoring ones
    recommended: int = 0  # points from recommendations, after the cap
    # met, missed, frozen (missed, the freeze kept the streak), break (the PI
    # switched the week off), joined (short in the week they joined: not
    # counted against them), open (this week, not over yet)
    state: str = "open"

    @property
    def met(self) -> bool:
        return self.state == "met"

    @property
    def points(self) -> int:
        return PAPER * self.scoring + UNAIDED * self.unaided + (GOAL_MET if self.met else 0) + self.recommended


@dataclass
class Standing:
    member_id: int
    weeks: dict[str, WeekScore] = field(default_factory=dict)
    streak: int = 0
    best_streak: int = 0
    weeks_met: int = 0
    freeze: bool = True  # is this month's freeze still unspent?

    @property
    def points(self) -> int:
        return sum(w.points for w in self.weeks.values())

    @property
    def papers(self) -> int:
        return sum(w.papers for w in self.weeks.values())

    @property
    def feet(self) -> int:
        return self.points * FEET_PER_POINT


def tally(
    member_id: int,
    joined_week: str,
    goals: dict[str, int],
    reads: list[Read],
    credit_weeks: list[str],
    breaks: set[str],
    this_week: str,
) -> Standing:
    """Everything about one member, from the week they joined to this one.

    `goals` maps the week a goal starts to its size; the goal for a week is
    the latest one at or before it. `credit_weeks` has one week per
    recommendation credit this member earned."""
    standing = Standing(member_id)
    by_week: dict[str, list[Read]] = defaultdict(list)
    for r in sorted(reads, key=lambda r: (r.at, r.entry_id)):
        by_week[weeks.week_of(r.at)].append(r)
    frozen_months: set[str] = set()

    for week in weeks.span(joined_week, this_week):
        mine = by_week.get(week, [])
        scoring = mine[:PAPERS_A_WEEK]
        starts = [w for w in goals if w <= week]
        score = WeekScore(
            week,
            goal=goals[max(starts)] if starts else None,
            papers=len(mine),
            scoring=len(scoring),
            unaided=sum(r.unaided for r in scoring),
            recommended=min(RECOMMENDED_A_WEEK, RECOMMENDED * credit_weeks.count(week)),
        )
        if week in breaks:
            score.state = "break"
        elif score.goal and score.scoring >= score.goal:
            score.state = "met"
            standing.streak += 1
            standing.weeks_met += 1
            standing.best_streak = max(standing.best_streak, standing.streak)
        elif week == this_week:
            score.state = "open"
        elif week == joined_week:
            score.state = "joined"
        elif standing.streak and week[:7] not in frozen_months:
            # One freeze a month, refilled on the first Monday of the month.
            score.state = "frozen"
            frozen_months.add(week[:7])
        else:
            score.state = "missed"
            standing.streak = 0
        standing.weeks[week] = score

    standing.freeze = this_week[:7] not in frozen_months
    return standing


def ranked(points: dict[int, int]) -> tuple[list[tuple[int, int]], list[int]]:
    """([(rank, member)], [members with no points]). Ties share a rank and the
    next rank skips, as in a race: 1, 1, 3."""
    order = sorted((m for m, p in points.items() if p > 0), key=lambda m: (-points[m], m))
    out, rank = [], 0
    for i, member in enumerate(order):
        if i == 0 or points[member] != points[order[i - 1]]:
            rank = i + 1
        out.append((rank, member))
    return out, sorted(m for m, p in points.items() if p <= 0)


# ------------------------------------------------------------------ altitude


def feet(points: int) -> int:
    return points * FEET_PER_POINT


def title(altitude: int) -> str:
    return next(name for floor, name in reversed(TITLES) if altitude >= floor)


def climbed_past(feet_before: int, feet_after: int) -> Optional[dict]:
    """The highest landmark peak climbed past by one save, as the bot gets it."""
    peak = peaks.crossed(feet_before, feet_after)
    return peak_json(peak) if peak else None


def peak_json(peak: Optional[peaks.Peak]) -> Optional[dict]:
    if not peak:
        return None
    return {"name": peak.name, "feet": peak.feet, "where": peak.where or "Earth", "url": peak.url}
