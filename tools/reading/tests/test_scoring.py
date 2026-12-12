"""The arithmetic, with no database: points, caps, the goal, the streak, the
monthly freeze, break weeks, credits, ranks and altitude."""

from datetime import date, timedelta

from reading import peaks, scoring, weeks
from reading.scoring import Flag, Read, Tag

W1, W2, W3, W4, W5, W6 = "2026-03-02", "2026-03-09", "2026-03-16", "2026-03-23", "2026-03-30", "2026-04-06"


def reads(counts: dict, unaided: bool = True, member: int = 1) -> list[Read]:
    """{week: how many} as reflections, an hour apart on the Wednesday."""
    out = []
    for week, n in counts.items():
        wednesday = date.fromisoformat(week) + timedelta(days=2)
        for k in range(n):
            out.append(Read(len(out) + 1, member, 100 + len(out), f"{wednesday}T{12 + k:02d}:00:00+00:00", unaided))
    return out


def tally(counts: dict, goal: int = 2, this: str = W6, breaks=(), credit_weeks=(), goals=None, unaided=True):
    return scoring.tally(1, W1, goals or {W1: goal}, reads(counts, unaided), list(credit_weeks), set(breaks), this)


def test_a_paper_is_ten_points_and_two_more_without_genai():
    assert tally({W1: 1}, this=W1).points == 12
    assert tally({W1: 1}, this=W1, unaided=False).points == 10


def test_meeting_the_goal_is_twenty_flat_whatever_its_size():
    assert tally({W1: 2}, goal=2, this=W1).points == 2 * 12 + 20
    assert tally({W1: 5}, goal=5, this=W1).points == 5 * 12 + 20
    assert tally({W1: 1}, goal=1, this=W1).points == 12 + 20


def test_only_the_first_five_papers_of_a_week_score():
    s = tally({W1: 7}, this=W1)
    assert s.weeks[W1].papers == 7 and s.weeks[W1].scoring == 5
    assert s.points == 5 * 12 + 20
    assert s.papers == 7


def test_the_most_a_week_can_score_is_95():
    s = tally({W1: 9}, goal=5, this=W1, credit_weeks=[W1] * 6)
    assert s.points == 95


def test_recommendation_points_stop_at_fifteen_a_week():
    assert tally({}, this=W2, credit_weeks=[W1, W1, W1, W1, W2]).points == 15 + 5


def test_a_streak_counts_consecutive_met_weeks():
    s = tally({W1: 2, W2: 2, W3: 3}, this=W4)
    assert (s.streak, s.best_streak, s.weeks_met) == (3, 3, 3)
    assert s.weeks[W4].state == "open"  # this week is not a miss yet


def test_one_freeze_a_month_keeps_the_streak_through_a_missed_week():
    s = tally({W1: 2, W2: 0, W3: 2}, this=W4)
    assert [s.weeks[w].state for w in (W1, W2, W3)] == ["met", "frozen", "met"]
    assert s.streak == 2 and s.freeze is False  # spent for March
    assert s.weeks[W2].points == 0


def test_a_second_miss_in_the_same_month_ends_the_streak():
    s = tally({W1: 2, W2: 0, W3: 0, W4: 2}, this=W4)
    assert [s.weeks[w].state for w in (W2, W3)] == ["frozen", "missed"]
    assert s.streak == 1 and s.best_streak == 1 and s.weeks_met == 2


def test_the_freeze_refills_when_a_new_month_starts():
    # W5 is the week of Monday March 30, W6 of Monday April 6.
    s = tally({W1: 2, W2: 0, W3: 2, W4: 2, W5: 2, W6: 0}, this="2026-04-13")
    assert s.weeks[W2].state == "frozen" and s.weeks[W6].state == "frozen"
    assert s.streak == 4
    assert s.freeze is False  # April's is spent now
    assert tally({W1: 2, W2: 0, W3: 2}, this=W6).freeze is True  # March's was spent, April's is not


def test_a_freeze_is_never_more_than_one():
    # Months with no miss do not bank a second freeze.
    s = tally({W1: 2, W2: 2, W3: 2, W4: 2, W5: 2}, this="2026-04-27", goals={W1: 2})
    assert [s.weeks[w].state for w in ("2026-04-06", "2026-04-13", "2026-04-20")] == ["frozen", "missed", "missed"]


def test_a_miss_with_no_streak_spends_no_freeze():
    s = tally({W1: 2, W2: 0, W3: 0}, goal=3, this=W4)
    assert [s.weeks[w].state for w in (W2, W3)] == ["missed", "missed"]
    assert s.freeze is True


def test_the_week_someone_joins_is_not_held_against_them():
    s = tally({W1: 0, W2: 2}, this=W3)
    assert s.weeks[W1].state == "joined"
    assert s.streak == 1


def test_a_break_week_has_no_goal_bonus_and_leaves_the_streak_alone():
    s = tally({W1: 2, W2: 3, W3: 2}, this=W4, breaks=[W2])
    assert s.weeks[W2].state == "break"
    assert s.weeks[W2].points == 3 * 12  # papers still score
    assert s.streak == 2 and s.freeze is True
    assert tally({W1: 2, W2: 0, W3: 2}, this=W4, breaks=[W2]).streak == 2


def test_a_goal_change_applies_from_its_own_week_on():
    s = tally({W1: 2, W2: 2, W3: 2}, this=W3, goals={W1: 2, W3: 4})
    assert [s.weeks[w].goal for w in (W1, W2, W3)] == [2, 2, 4]
    assert s.weeks[W2].met and not s.weeks[W3].met


def test_a_tag_naming_the_reader_earns_the_credit():
    flags = [Flag(2, 500, "2026-03-03T10:00:00+00:00")]
    tags = [Tag(3, 1, 500, "2026-03-03T11:00:00+00:00")]
    read = Read(9, 1, 500, "2026-03-04T10:00:00+00:00", True)
    (credit,) = scoring.credits([read], flags, tags)
    assert (credit.recommender, credit.reader, credit.via, credit.week) == (3, 1, "tag", W1)
    # With no tag for this reader, the earliest must-read flag gets it.
    later_flag = Flag(4, 500, "2026-03-03T12:00:00+00:00")
    (credit,) = scoring.credits([read], [later_flag, *flags], [])
    assert (credit.recommender, credit.via) == (2, "mustread")


def test_no_credit_for_recommending_after_the_fact_or_to_yourself():
    read = Read(9, 1, 500, "2026-03-04T10:00:00+00:00", True)
    assert scoring.credits([read], [Flag(2, 500, "2026-03-05T10:00:00+00:00")], []) == []
    assert scoring.credits([read], [Flag(1, 500, "2026-03-03T10:00:00+00:00")], []) == []
    assert scoring.credits([read], [], [Tag(2, 3, 500, "2026-03-03T10:00:00+00:00")]) == []  # tagged someone else
    assert scoring.credits([read], [Flag(2, 501, "2026-03-03T10:00:00+00:00")], []) == []    # another paper


def test_ties_share_a_rank_and_nobody_at_zero_is_ranked():
    ranks, rest = scoring.ranked({1: 44, 2: 60, 3: 44, 4: 0, 5: 12})
    assert ranks == [(1, 2), (2, 1), (2, 3), (4, 5)]
    assert rest == [4]


def test_every_point_is_ten_feet():
    s = tally({W1: 2}, this=W1)
    assert s.points == 44 and s.feet == 440 == scoring.feet(44)


def test_a_semester_of_steady_reading_reaches_peaks_worth_naming():
    """What the conversion factor is for: 15 weeks at a goal of two."""
    term = weeks.span(W1, weeks.shift(W1, 14))
    s = scoring.tally(1, W1, {W1: 2}, reads({w: 2 for w in term}), [], set(), term[-1])
    assert s.feet == 15 * 440 == 6600
    assert peaks.passed(s.feet).feet > 6000  # past Mount Washington, on the way to Mount Mitchell
    named = [p.name for p in peaks.PEAKS if p.landmark and p.feet <= s.feet]
    assert {"McAfee Knob", "Mount Rogers", "Mount Washington"} <= set(named)


def test_climbing_past_a_landmark_is_reported_once_it_is_crossed():
    knob = next(p for p in peaks.PEAKS if p.name == "McAfee Knob")
    assert scoring.climbed_past(knob.feet - 10, knob.feet - 1) is None
    crossed = scoring.climbed_past(knob.feet - 10, knob.feet + 10)
    assert crossed["name"] == "McAfee Knob" and crossed["feet"] == knob.feet and crossed["url"].startswith("https://en.wikipedia.org/wiki/")
    assert scoring.climbed_past(0, 0) is None


def test_titles_follow_altitude():
    assert scoring.title(0) == "At the trailhead"
    assert scoring.title(6600) == "Scrambler"
    assert scoring.title(30000) == "Above Everest"
