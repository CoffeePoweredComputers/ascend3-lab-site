"""The lab's week: Monday to Sunday, Eastern."""

from datetime import datetime, timezone

from reading import weeks


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def test_a_week_is_named_by_its_monday():
    assert weeks.week_of(utc("2026-03-04T15:00")) == "2026-03-02"
    assert weeks.week_of("2026-03-04T15:00:00+00:00") == "2026-03-02"


def test_the_week_turns_at_midnight_eastern_not_utc():
    # Sunday 23:30 Eastern is already Monday in UTC.
    assert weeks.week_of(utc("2026-03-02T04:30")) == "2026-02-23"
    assert weeks.week_of(utc("2026-03-02T05:00")) == "2026-03-02"


def test_the_week_the_clocks_change_is_still_one_week():
    # Clocks go forward on Sunday 2026-03-08: midnight Eastern moves from 05:00 to 04:00 UTC.
    assert weeks.week_of(utc("2026-03-09T03:59")) == "2026-03-02"
    assert weeks.week_of(utc("2026-03-09T04:00")) == "2026-03-09"
    assert weeks.ends_at("2026-03-02") == "2026-03-09T04:00:00+00:00"
    assert weeks.ends_at("2026-02-23") == "2026-03-02T05:00:00+00:00"


def test_shift_span_and_label():
    assert weeks.shift("2026-03-02", 1) == "2026-03-09"
    assert weeks.shift("2026-03-02", -1) == "2026-02-23"
    assert weeks.span("2026-02-23", "2026-03-09") == ["2026-02-23", "2026-03-02", "2026-03-09"]
    assert weeks.label("2026-03-02") == "Mar 2 – 8"
    assert weeks.label("2026-12-28") == "Dec 28 – Jan 3"


def test_any_day_names_its_week():
    assert weeks.week_of_day("2026-03-05") == "2026-03-02"
    assert weeks.week_of_day(" 2026-03-08 ") == "2026-03-02"
    assert weeks.week_of_day("soon") == ""
