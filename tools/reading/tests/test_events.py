"""What the bot is told: the events, their payloads, and the two timed ones."""

import json

from conftest import PI, STUDENT1, STUDENT2, events_of, log, member_id

from reading import config, db, peaks, scheduler, scoring


def test_logging_a_paper_tells_the_bot_without_the_reflection_or_an_email(client):
    entry_id = log(client, n=1, note="Read this one slowly.")
    (event,) = events_of("paper.logged")
    assert event["v"] == 1 and event["week"] == "2026-03-02" and event["id"] == 1
    data = event["data"]
    assert data["member"] == {"id": member_id("student1@example.edu"), "name": "student1", "discord_id": None}
    assert data["paper"]["title"] == "Synthetic Paper Number 1" and data["paper"]["doi"] == "10.5555/test.0001"
    assert data["link"] == f"https://ascend3.cs.vt.edu/tools/reading/entry/{entry_id}"
    assert (data["points"], data["feet"], data["note"]) == (12, 120, "Read this one slowly.")
    assert data["climbed_past"]["name"] == "Monte Testaccio"  # 115 ft: the first paper clears it
    everything = json.dumps(events_of())
    assert "example.edu" not in everything and "nothing was measured twice" not in everything


def test_the_discord_id_travels_once_it_is_set(client):
    client.post("/settings", data={"goal": "2", "display_name": "Sam", "discord_id": "123456789012345678"}, headers=STUDENT1)
    log(client, n=1)
    assert events_of("paper.logged")[0]["data"]["member"] == {"id": 1, "name": "Sam", "discord_id": "123456789012345678"}


def test_flagging_and_tagging_are_events_of_their_own(client):
    log(client, n=1, must_read="1", tag=[str(member_id("student2@example.edu"))])
    assert [e["type"] for e in events_of()] == ["paper.logged", "mustread.flagged", "member.tagged"]
    tagged = events_of("member.tagged")[0]["data"]
    assert (tagged["by"]["name"], tagged["tagged"]["name"]) == ("student1", "student2")


def test_goal_met_carries_the_streak_and_the_landmark_just_passed(client, clock):
    """The save that meets the goal is worth 12 + 20 points: 320 ft at once."""
    # A first week at the goal: 440 ft.
    log(client, n=1)
    log(client, n=2)
    (met,) = events_of("goal.met")
    assert (met["data"]["goal"], met["data"]["papers"], met["data"]["streak_weeks"], met["data"]["feet"]) == (2, 2, 1, 440)
    assert met["data"]["climbed_past"] is None  # no landmark between 120 and 440 ft
    # Two more weeks at the goal reach 1,320 ft: past Sugarloaf Mountain (1,299 ft) on the last save.
    for week, first in (("2026-03-11T10:00", 3), ("2026-03-18T10:00", 5)):
        clock.set(week)
        log(client, n=first)
        log(client, n=first + 1)
    last = events_of("goal.met")[-1]
    assert (last["week"], last["data"]["streak_weeks"], last["data"]["feet"]) == ("2026-03-16", 3, 1320)
    sugarloaf = next(p for p in peaks.PEAKS if p.feet == 1299)
    assert last["data"]["climbed_past"] == {"name": sugarloaf.name, "feet": 1299, "where": "Earth", "url": sugarloaf.url}
    assert events_of("paper.logged")[-1]["data"]["climbed_past"] == last["data"]["climbed_past"]


def test_goal_met_is_said_once_a_week_even_after_a_void_and_a_new_paper(client):
    log(client, n=1)
    entry_id = log(client, n=2)
    client.post(f"/entry/{entry_id}/void", data={"reason": "Not a paper."}, headers=PI)
    log(client, n=3)  # meets the goal again
    assert len(events_of("goal.met")) == 1


def test_friday_morning_flags_streaks_at_risk_once(client, clock):
    log(client, STUDENT1, n=1)
    log(client, STUDENT1, n=2)   # student1 has a streak of 1
    log(client, STUDENT2, n=1)   # student2 has none
    clock.set("2026-03-13T08:59")  # Friday of the next week, a minute early
    assert scheduler.run() == 1    # only Monday's board
    assert events_of("streak.at_risk") == []
    clock.set("2026-03-13T09:00")
    assert scheduler.run() == 1
    (risk,) = events_of("streak.at_risk")
    assert risk["data"] == {
        "member": {"id": member_id("student1@example.edu"), "name": "student1", "discord_id": None},
        "goal": 2, "papers_done": 0, "papers_needed": 2, "streak_weeks": 1, "freeze_available": True,
        "week_ends_at": "2026-03-16T04:00:00+00:00",
    }
    assert scheduler.run() == 0  # the other container, or the next pass
    clock.set("2026-03-14T12:00")
    assert scheduler.run() == 0


def test_nobody_is_at_risk_once_they_met_the_goal_or_in_a_break_week(client, clock):
    log(client, n=1)
    log(client, n=2)
    clock.set("2026-03-12T10:00")
    log(client, n=3)
    log(client, n=4)
    clock.set("2026-03-13T10:00")
    scheduler.run()
    assert events_of("streak.at_risk") == []
    clock.set("2026-03-20T10:00")
    client.post("/admin/break", data={"day": "2026-03-20"}, headers=PI)
    scheduler.run()
    assert events_of("streak.at_risk") == []


def test_monday_morning_posts_last_weeks_board_once(client, clock):
    log(client, STUDENT1, n=1)
    log(client, STUDENT1, n=2)
    log(client, STUDENT2, n=1)
    clock.set("2026-03-09T07:59")
    assert scheduler.run() == 0
    clock.set("2026-03-09T08:00")
    assert scheduler.run() == 1
    (board,) = events_of("leaderboard.weekly")
    assert board["week"] == "2026-03-02"
    data = board["data"]
    assert data["lab_papers"] == 3 and data["lab_feet"] == 440 + 120 and data["unranked"] == []
    first, second = data["rows"]
    assert (first["rank"], first["member"]["name"], first["points"], first["papers"], first["goal"], first["goal_met"]) == (1, "student1", 44, 2, 2, True)
    assert (first["streak_weeks"], first["weeks_met"], first["feet"], first["peak"]["name"]) == (1, 1, 440, peaks.passed(440).name)
    assert (second["rank"], second["points"], second["goal_met"]) == (2, 12, False)
    assert scheduler.run() == 0


def test_the_times_can_be_moved(monkeypatch):
    from datetime import time

    assert config.at_risk_at() == (4, time(9, 0)) and config.weekly_at() == (0, time(8, 0))
    monkeypatch.setenv("READING_AT_RISK_AT", "Thu 17:30")
    monkeypatch.setenv("READING_WEEKLY_AT", "nonsense")
    assert config.at_risk_at() == (3, time(17, 30)) and config.weekly_at() == (0, time(8, 0))


def test_a_timed_event_with_the_same_key_is_written_once(data_dir):
    from reading import events

    with db.db() as conn:
        assert events.emit(conn, "leaderboard.weekly", {}, dedupe_key="leaderboard.weekly:2026-03-02") is True
        assert events.emit(conn, "leaderboard.weekly", {}, dedupe_key="leaderboard.weekly:2026-03-02") is False
        assert events.emit(conn, "paper.logged", {}) and events.emit(conn, "paper.logged", {})  # no key, no limit
    assert scoring.FEET_PER_POINT == 10
