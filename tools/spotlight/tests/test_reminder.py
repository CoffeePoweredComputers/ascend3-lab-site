"""The email on the morning of the talk: once, on time where the talk is."""

import json
from datetime import datetime, timezone

from conftest import S1, S2, kit_form, make_kit, stored

from spotlight import db, repo, scheduler


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def outbox(data_dir) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((data_dir / "outbox").glob("*.json"))]


def talk(client, **details) -> int:
    return make_kit(client, S1, **{"talk_date": "2027-02-10", "talk_time": "09:30", "talk_tz": "Australia/Brisbane", "talk_where": "Room 204", **details})


def test_the_reminder_goes_at_seven_where_the_talk_is(client, clock):
    kit = talk(client)
    start, end = repo.remind_window(stored(kit))
    assert start == utc("2027-02-09T21:00")  # 07:00 in Brisbane is the evening before in UTC
    assert end == utc("2027-02-10T13:59:59")


def test_an_early_talk_is_reminded_two_hours_before_it(client):
    kit = talk(client, talk_time="08:00", talk_tz="America/New_York")
    assert repo.remind_window(stored(kit))[0] == utc("2027-02-10T11:00")  # 06:00 Eastern


def test_a_talk_with_no_time_is_reminded_at_seven(client):
    kit = talk(client, talk_time="", talk_tz="America/New_York")
    assert repo.remind_window(stored(kit))[0] == utc("2027-02-10T12:00")
    assert repo.remind_window(stored(make_kit(client, S1))) is None  # no talk, no reminder


def test_it_is_sent_once_to_the_lab_members_on_the_paper(client, clock, data_dir):
    kit = talk(client)
    clock.set("2027-02-09T20:55")
    assert scheduler.run() == 0 and outbox(data_dir) == []
    clock.set("2027-02-09T21:05")
    assert scheduler.run() == 1
    assert scheduler.run() == 0  # and the pre-flight container beside this one sends nothing either
    (message,) = outbox(data_dir)
    assert message["v"] == 1 and message["to"] == ["student1@example.edu", "student2@example.edu"]
    assert message["subject"] == 'Today\'s talk: your posts for "Tracing by Hand: An Invented Study"'
    assert f"/tools/spotlight/kit/{kit}/talk" in message["text"] and "09:30 Australia/Brisbane, Room 204" in message["text"]
    assert "Nothing is posted for you" in message["text"]
    assert not list((data_dir / "outbox" / "tmp").glob("*"))  # written whole, then moved in


def test_a_reminder_is_never_sent_about_yesterday(client, clock, data_dir):
    talk(client)
    clock.set("2027-02-10T14:30")  # the day is over in Brisbane
    assert scheduler.run() == 0 and outbox(data_dir) == []


def test_moving_the_talk_arms_the_reminder_again(client, clock, data_dir):
    kit = talk(client)
    clock.set("2027-02-09T22:00")
    assert scheduler.run() == 1
    client.post(f"/kit/{kit}/edit", data=kit_form(talk_date="2027-02-11", talk_time="09:30", talk_tz="Australia/Brisbane"), headers=S1)
    assert scheduler.run() == 0  # not yet: it is now tomorrow's talk
    clock.set("2027-02-10T22:00")
    assert scheduler.run() == 1 and len(outbox(data_dir)) == 2
    client.post(f"/kit/{kit}/edit", data=kit_form(talk_date="2027-02-11", talk_time="09:30", talk_tz="Australia/Brisbane", title="A New Title"), headers=S1)
    assert scheduler.run() == 0  # changing something else does not send it again


def test_an_address_the_lab_mailer_would_refuse_is_left_off(client, clock, data_dir):
    talk(client, author_email=["student1@example.edu", "visitor@elsewhere.org"], author_role=["first", "coauthor"])
    clock.set("2027-02-09T22:00")
    assert scheduler.run() == 1
    assert outbox(data_dir)[0]["to"] == ["student1@example.edu"]


def test_a_talk_needs_a_real_date_time_and_zone(client):
    for bad in ({"talk_date": "next week"}, {"talk_time": "9am"}, {"talk_tz": "Mars/Olympus"}, {"talk_date": "", "talk_time": "09:30"}):
        response = client.post("/new", data=kit_form(**{"talk_date": "2027-02-10", **bad}), headers=S1)
        assert response.status_code == 400, bad


def test_a_date_no_calendar_can_hold_is_refused_and_cannot_stop_the_reminders(client, clock, data_dir):
    assert client.post("/new", data=kit_form(talk_date="0001-01-01", talk_time="00:30", talk_tz="Pacific/Kiritimati"), headers=S1).status_code == 400
    kit = talk(client)
    with db.db() as conn:  # and one that got in some other way is skipped, not fatal
        conn.execute("INSERT INTO kit (title, talk_date, talk_time, talk_tz, created_by, created_at, updated_at) VALUES ('Odd', '0001-01-01', '00:30', 'Pacific/Kiritimati', 'x@example.edu', '', '')")
    clock.set("2027-02-09T22:00")
    assert scheduler.run() == 1 and kit


def test_nobody_is_mailed_over_and_over_by_moving_talks_or_remaking_kits(client, clock, data_dir):
    clock.set("2027-02-09T22:00")
    for _ in range(5):  # a kit made, reminded, deleted, and made again
        kit = talk(client)
        scheduler.run()
        assert client.post(f"/kit/{kit}/delete", data={"sure": "yes"}, headers=S1).headers["location"].startswith("/?ok=")
    assert len(outbox(data_dir)) == repo.REMIND_MOST
    assert "you are listed as an author" in outbox(data_dir)[0]["text"] and outbox(data_dir)[0]["reply_to"] == "student1@example.edu"
    talk(client, author_email=["student1+a@example.edu"])  # the same mailbox under another spelling
    assert scheduler.run() == 0
    make_kit(client, S2, talk_date="2027-02-10", talk_time="09:30", talk_tz="Australia/Brisbane", author_email=["student1@example.edu"])
    assert scheduler.run() == 1  # someone else's kit is not held back by it
