"""What is emailed, to whom, and the PI's daily list."""

import json
from datetime import datetime, timezone

from conftest import CONTACT, PI, STUDENT1, STUDENT2, file_entry, outbox, upload

from compensation import db, digest


def at(year, month, day, hour, minute=0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


# In winter Eastern is UTC-5: 13:00 UTC is 8:00 in Blacksburg.
EIGHT = at(2026, 1, 15, 13)


# ------------------------------------------------------------------ notices


def test_the_student_is_told_when_the_pi_pays(client, data_dir):
    entry_id = file_entry(client, comp_type="amazon", amount="25")
    assert outbox(data_dir) == []  # filing emails nobody; the daily list covers it
    client.post(f"/e/{entry_id}/paid", headers=PI)
    (message,) = outbox(data_dir)
    assert message["v"] == 1 and message["to"] == ["student1@example.edu"]
    assert message["reply_to"] == "pi@example.edu"
    assert message["subject"] == "Paid: Think-aloud study (synthetic), participant P-TEST-001 ($25.00)"
    assert f"Entry #{entry_id} has been marked as paid." in message["text"]
    assert f"https://ascend3.cs.vt.edu/tools/compensation/e/{entry_id}" in message["text"]
    assert "Nothing more is needed" in message["text"] and "upload" not in message["text"]


def test_a_payment_that_needs_confirming_says_so(client, data_dir):
    entry_id = file_entry(client, comp_type="zelle")
    client.post(f"/e/{entry_id}/paid", headers=PI)
    (message,) = outbox(data_dir)
    assert "confirmation that they received the funds" in message["text"]
    assert "upload it" in message["text"]


def test_the_pi_is_not_emailed_about_their_own_entry(client, data_dir):
    entry_id = file_entry(client, PI)
    client.post(f"/e/{entry_id}/paid", headers=PI)
    client.post(f"/e/{entry_id}/unpaid", headers=PI)
    assert outbox(data_dir) == []


def test_taking_paid_back_sends_a_correction(client, data_dir):
    entry_id = file_entry(client)
    client.post(f"/e/{entry_id}/paid", headers=PI)
    client.post(f"/e/{entry_id}/unpaid", headers=PI)
    paid, correction = outbox(data_dir)
    assert correction["to"] == ["student1@example.edu"]
    assert correction["subject"] == f"Correction: entry #{entry_id} is not paid yet"


def test_a_refused_action_emails_nobody(client, data_dir):
    entry_id = file_entry(client)
    client.post(f"/e/{entry_id}/paid", headers=STUDENT1)   # not the PI
    client.post(f"/e/{entry_id}/unpaid", headers=PI)       # not paid
    assert outbox(data_dir) == []


def test_messages_are_whole_files_named_in_order(client, data_dir):
    for n in range(3):
        client.post(f"/e/{file_entry(client, participant_id=f'P-TEST-00{n}')}/paid", headers=PI)
    names = sorted(p.name for p in (data_dir / "outbox").glob("*.json"))
    assert len(names) == 3
    assert [json.loads((data_dir / "outbox" / n).read_text())["subject"].split("participant ")[1][:10] for n in names] == ["P-TEST-000", "P-TEST-001", "P-TEST-002"]
    assert list((data_dir / "outbox" / "tmp").iterdir()) == []


def test_how_a_participant_is_reached_is_in_no_email(client, data_dir):
    first = file_entry(client, STUDENT1, participant_id="P-TEST-001", contact=CONTACT)
    second = file_entry(client, STUDENT2, participant_id="P-TEST-002", contact="555-0142", comp_type="visa")
    file_entry(client, STUDENT2, participant_id="P-TEST-003", contact="participant3@example.com")
    client.post(f"/e/{first}/paid", headers=PI)
    client.post(f"/e/{second}/paid", headers=PI)
    upload(client, second, who=STUDENT2)
    client.post(f"/e/{first}/unpaid", headers=PI)
    assert digest.run(EIGHT)

    files = list((data_dir / "outbox").glob("*.json"))
    assert len(files) == 4
    for path in files:
        text = path.read_text()
        for contact in (CONTACT, "555-0142", "participant3@example.com", "example.com"):
            assert contact not in text, (path.name, contact)


def test_the_pi_is_shown_mail_that_could_not_be_delivered(client, data_dir):
    assert "could not be delivered" not in client.get("/", headers=PI).text
    failed = data_dir / "outbox" / "failed"
    failed.mkdir(parents=True)
    (failed / "1.json").write_text("{}")
    (failed / "1.err").write_text("the relay refused every recipient (550)\n")
    assert "1 email notification could not be delivered" in client.get("/", headers=PI).text
    assert "could not be delivered" not in client.get("/", headers=STUDENT1).text


# --------------------------------------------------------------- daily list


def test_the_daily_list_names_everyone_not_yet_paid(client, data_dir):
    file_entry(client, STUDENT1, participant_id="P-TEST-001", amount="25", comp_type="amazon")
    file_entry(client, STUDENT2, participant_id="P-TEST-002", amount="40", comp_type="zelle", new_project="Interview study (synthetic)")
    paid = file_entry(client, STUDENT1, participant_id="P-TEST-003")
    void = file_entry(client, STUDENT1, participant_id="P-TEST-004")
    client.post(f"/e/{paid}/paid", headers=PI)
    client.post(f"/e/{void}/void", data={"reason": "Filed twice."}, headers=STUDENT1)

    assert digest.run(EIGHT) is True
    message = outbox(data_dir)[-1]
    assert message["to"] == ["pi@example.edu"]
    assert message["subject"] == "Compensation: 2 participants waiting to be paid"
    text = message["text"]
    assert "2 participants are waiting to be paid, $65.00 in all." in text
    assert "P-TEST-001  $25.00  Amazon gift card  (filed by student1" in text
    assert "P-TEST-002  $40.00  Zelle  (filed by student2" in text
    assert text.index("Interview study (synthetic)") < text.index("Think-aloud study (synthetic)")
    assert "P-TEST-003" not in text and "P-TEST-004" not in text
    assert "https://ascend3.cs.vt.edu/tools/compensation/" in text


def test_the_daily_list_goes_out_once_a_day(client, data_dir):
    file_entry(client)
    assert digest.run(EIGHT) is True
    # The other container, a restart, the next look five minutes later.
    assert digest.run(EIGHT) is False
    assert digest.run(at(2026, 1, 15, 20)) is False
    assert len(outbox(data_dir)) == 1
    # Still unpaid the next morning: it is listed again.
    assert digest.run(at(2026, 1, 16, 13)) is True
    assert len(outbox(data_dir)) == 2


def test_the_daily_list_says_how_long_each_has_waited(client, data_dir):
    for n, filed in enumerate(("2026-01-15T14:00:00+00:00", "2026-01-14T14:00:00+00:00", "2026-01-05T14:00:00+00:00"), start=1):
        entry_id = file_entry(client, participant_id=f"P-TEST-00{n}")
        with db.db() as conn:
            conn.execute("UPDATE entry SET filed_at = ? WHERE id = ?", (filed, entry_id))
    assert digest.run(at(2026, 1, 15, 20)) is True
    text = outbox(data_dir)[-1]["text"]
    assert "P-TEST-001" in text and "waiting today)" in text
    assert "waiting 1 day)" in text and "waiting 10 days)" in text


def test_the_daily_list_waits_for_eight_eastern_summer_and_winter(client, data_dir):
    file_entry(client)
    assert digest.run(at(2026, 1, 15, 12, 59)) is False   # 7:59 EST
    assert digest.run(at(2026, 1, 15, 13, 0)) is True     # 8:00 EST
    assert digest.run(at(2026, 7, 15, 11, 59)) is False   # 7:59 EDT
    assert digest.run(at(2026, 7, 15, 12, 0)) is True     # 8:00 EDT
    # The mornings the clocks change.
    assert digest.run(at(2026, 3, 8, 11, 59)) is False    # 7:59 EDT, the first day of it
    assert digest.run(at(2026, 3, 8, 12, 0)) is True
    assert digest.run(at(2026, 11, 1, 12, 59)) is False   # 7:59 EST, the first day of it
    assert digest.run(at(2026, 11, 1, 13, 0)) is True


def test_the_hour_can_be_moved(client, data_dir, monkeypatch):
    file_entry(client)
    monkeypatch.setenv("COMP_DIGEST_AT", "16:30")
    assert digest.run(at(2026, 1, 15, 21, 29)) is False
    assert digest.run(at(2026, 1, 15, 21, 30)) is True


def test_a_day_with_nobody_waiting_sends_nothing(client, data_dir):
    entry_id = file_entry(client, STUDENT1, comp_type="amazon")
    client.post(f"/e/{entry_id}/paid", headers=PI)
    before = len(outbox(data_dir))
    assert digest.run(EIGHT) is False
    assert len(outbox(data_dir)) == before
    # The day is settled all the same: someone filing at noon is on tomorrow's list.
    file_entry(client, participant_id="P-TEST-002")
    assert digest.run(at(2026, 1, 15, 17)) is False
    with db.db() as conn:
        assert conn.execute("SELECT n FROM digest_run WHERE day = '2026-01-15'").fetchone()["n"] == 0


def test_with_no_pi_named_there_is_nobody_to_send_it_to(client, data_dir, monkeypatch):
    file_entry(client)
    monkeypatch.delenv("COMP_PI_EMAIL")
    assert digest.run(EIGHT) is False
    with db.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM digest_run").fetchone()[0] == 0
