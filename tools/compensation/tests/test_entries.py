"""An entry's life: filed, changed, voided, paid, set back."""

import pytest
from conftest import CONTACT, PI, STUDENT1, STUDENT2, entry_form, file_entry, state_of, upload

from compensation import db


def row(entry_id: int):
    with db.db() as conn:
        return conn.execute("SELECT e.*, p.name AS project FROM entry e JOIN project p ON p.id = e.project_id WHERE e.id = ?", (entry_id,)).fetchone()


def actions(entry_id: int) -> list[str]:
    with db.db() as conn:
        return [r["action"] for r in conn.execute("SELECT action FROM event WHERE entry_id = ? ORDER BY id", (entry_id,))]


# ------------------------------------------------------------------- filing


def test_filing_makes_a_pending_entry_and_the_project(client):
    entry_id = file_entry(client, amount="$1,250.50")
    e = row(entry_id)
    assert (e["state"], e["project"], e["participant_id"], e["amount_cents"]) == ("pending", "Think-aloud study (synthetic)", "P-TEST-001", 125050)
    assert (e["comp_type"], e["contact"], e["filed_by"]) == ("zelle", CONTACT, "student1@example.edu")
    assert actions(entry_id) == ["filed"]


def test_a_project_is_made_once_whatever_the_capitals(client):
    first = file_entry(client, new_project="Pilot (synthetic)")
    second = file_entry(client, STUDENT2, new_project="  pilot (SYNTHETIC) ", participant_id="P-TEST-002")
    assert row(first)["project_id"] == row(second)["project_id"]
    # And can then be picked from the list by anyone.
    third = file_entry(client, STUDENT2, new_project="", project_id=str(row(first)["project_id"]), participant_id="P-TEST-003")
    assert row(third)["project"] == "Pilot (synthetic)"


@pytest.mark.parametrize(
    "change, says",
    [
        ({"amount": "twenty"}, "Amount must be a number"),
        ({"amount": "0"}, "Amount must be more than 0"),
        ({"amount": "-5"}, "Amount must be more than 0"),
        ({"amount": "25.005"}, "two decimal places"),
        ({"amount": "20000"}, "at most 10,000"),
        ({"participant_id": "  "}, "Participant ID is required"),
        ({"contact": ""}, "Where to send it is required"),
        ({"contact": "x" * 201}, "at most 200 characters"),
        ({"comp_type": "cash"}, "Choose how the participant is to be paid"),
        ({"new_project": ""}, "Choose a project, or name a new one"),
    ],
)
def test_a_bad_entry_is_refused_with_what_was_typed_still_in_the_form(client, change, says):
    response = client.post("/entries", data=entry_form(**change), headers=STUDENT1)
    assert response.status_code == 400
    assert says in response.text
    assert 'value="P-TEST-001"' in response.text or "participant_id" in change
    with db.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM entry").fetchone()[0] == 0
        # A refusal leaves no project behind either.
        assert conn.execute("SELECT COUNT(*) FROM project").fetchone()[0] == 0


def test_the_same_participant_twice_needs_a_deliberate_second_go(client):
    first = file_entry(client)
    response = client.post("/entries", data=entry_form(participant_id="p-test-001"), headers=STUDENT2)
    assert response.status_code == 400
    assert f"already has entry #{first}" in response.text and 'name="anyway"' in response.text
    second = file_entry(client, STUDENT2, anyway="1")
    assert second != first and state_of(second) == "pending"


def test_a_voided_entry_does_not_count_as_a_duplicate(client):
    first = file_entry(client)
    client.post(f"/e/{first}/void", data={"reason": "Filed for the wrong participant."}, headers=STUDENT1)
    assert state_of(file_entry(client)) == "pending"


def test_how_a_participant_is_reached_never_rides_in_a_redirect(client):
    response = client.post("/entries", data=entry_form(), headers=STUDENT1)
    assert CONTACT not in response.headers["location"]
    entry_id = int(response.headers["location"].split("/e/")[1].split("?")[0])
    for path, data in ((f"/e/{entry_id}/edit", entry_form(amount="30")), (f"/e/{entry_id}/edit", entry_form(amount="nope"))):
        assert CONTACT not in client.post(path, data=data, headers={**STUDENT1, "Referer": f"http://testserver/e/{entry_id}"}).headers["location"]


# ------------------------------------------------------- changing and voiding


def test_the_filer_can_change_an_entry_until_it_is_paid(client):
    entry_id = file_entry(client)
    assert client.post(f"/e/{entry_id}/edit", data=entry_form(amount="30", comp_type="visa"), headers=STUDENT1).status_code == 303
    e = row(entry_id)
    assert (e["amount_cents"], e["comp_type"]) == (3000, "visa")
    assert actions(entry_id) == ["filed", "edited"]

    client.post(f"/e/{entry_id}/paid", headers=PI)
    response = client.post(f"/e/{entry_id}/edit", data=entry_form(amount="99"), headers=STUDENT1)
    assert "error=" in response.headers["location"]
    assert row(entry_id)["amount_cents"] == 3000


def test_the_history_says_which_fields_changed_not_what_they_hold(client):
    entry_id = file_entry(client)
    client.post(f"/e/{entry_id}/edit", data=entry_form(contact="participant2@example.com"), headers=STUDENT1)
    with db.db() as conn:
        detail = conn.execute("SELECT detail FROM event WHERE entry_id = ? AND action = 'edited'", (entry_id,)).fetchone()["detail"]
    assert "contact" in detail and "participant2" not in detail and CONTACT not in detail


def test_voiding_takes_a_reason_and_only_before_payment(client):
    entry_id = file_entry(client)
    assert "error=" in client.post(f"/e/{entry_id}/void", data={"reason": " "}, headers=STUDENT1).headers["location"]
    assert state_of(entry_id) == "pending"
    client.post(f"/e/{entry_id}/void", data={"reason": "Filed twice."}, headers=STUDENT1)
    assert state_of(entry_id) == "void"
    # Nothing more can happen to it.
    for action in ("paid", "unpaid"):
        assert "error=" in client.post(f"/e/{entry_id}/{action}", headers=PI).headers["location"], action
    assert state_of(entry_id) == "void"

    paid = file_entry(client, participant_id="P-TEST-002")
    client.post(f"/e/{paid}/paid", headers=PI)
    assert "error=" in client.post(f"/e/{paid}/void", data={"reason": "Too late."}, headers=STUDENT1).headers["location"]
    assert state_of(paid) == "awaiting_confirmation"


# ---------------------------------------------------------------------- paid


def test_an_amazon_card_is_finished_when_paid(client):
    entry_id = file_entry(client, comp_type="amazon")
    assert client.post(f"/e/{entry_id}/paid", headers=PI).status_code == 303
    assert state_of(entry_id) == "closed"
    assert row(entry_id)["paid_at"]


@pytest.mark.parametrize("comp_type", ["visa", "zelle"])
def test_any_other_type_then_waits_for_the_participants_confirmation(client, comp_type):
    entry_id = file_entry(client, comp_type=comp_type)
    client.post(f"/e/{entry_id}/paid", headers=PI)
    assert state_of(entry_id) == "awaiting_confirmation"
    assert upload(client, entry_id).status_code == 303
    assert state_of(entry_id) == "closed"
    assert actions(entry_id) == ["filed", "paid", "uploaded confirmation"]


def test_marking_paid_from_the_list_returns_to_the_list(client):
    entry_id = file_entry(client)
    assert client.post(f"/e/{entry_id}/paid", data={"back": "list"}, headers=PI).headers["location"].startswith("/?ok=")
    other = file_entry(client, participant_id="P-TEST-002")
    assert client.post(f"/e/{other}/paid", headers=PI).headers["location"].startswith(f"/e/{other}?ok=")


def test_an_entry_is_paid_once(client):
    entry_id = file_entry(client)
    client.post(f"/e/{entry_id}/paid", headers=PI)
    assert "error=" in client.post(f"/e/{entry_id}/paid", headers=PI).headers["location"]
    assert actions(entry_id).count("paid") == 1


def test_the_pi_can_take_paid_back(client):
    entry_id = file_entry(client)
    client.post(f"/e/{entry_id}/paid", headers=PI)
    upload(client, entry_id)
    assert state_of(entry_id) == "closed"

    assert client.post(f"/e/{entry_id}/unpaid", headers=PI).status_code == 303
    e = row(entry_id)
    assert (e["state"], e["paid_at"]) == ("pending", None)
    with db.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM document WHERE entry_id = ? AND superseded_at IS NULL", (entry_id,)).fetchone()[0] == 0

    # It can be changed again, and paying it again asks for a new confirmation.
    assert client.post(f"/e/{entry_id}/edit", data=entry_form(amount="40"), headers=STUDENT1).status_code == 303
    client.post(f"/e/{entry_id}/paid", headers=PI)
    assert state_of(entry_id) == "awaiting_confirmation"
    assert actions(entry_id) == ["filed", "paid", "uploaded confirmation", "unpaid", "edited", "paid"]


def test_only_a_paid_entry_can_be_set_back(client):
    entry_id = file_entry(client)
    assert "error=" in client.post(f"/e/{entry_id}/unpaid", headers=PI).headers["location"]


# --------------------------------------------------------------------- pages


def test_the_pi_sees_where_to_send_each_payment(client):
    file_entry(client)
    assert CONTACT in client.get("/", headers=PI).text


def test_the_pages_render_in_every_state(client):
    pending = file_entry(client, participant_id="P-TEST-001")
    waiting = file_entry(client, participant_id="P-TEST-002")
    closed = file_entry(client, participant_id="P-TEST-003", comp_type="amazon")
    confirmed = file_entry(client, participant_id="P-TEST-004")
    void = file_entry(client, participant_id="P-TEST-005")
    for entry_id in (waiting, closed, confirmed):
        client.post(f"/e/{entry_id}/paid", headers=PI)
    upload(client, confirmed)
    client.post(f"/e/{void}/void", data={"reason": "Filed twice."}, headers=STUDENT1)

    for who in (STUDENT1, PI):
        assert client.get("/", headers=who).status_code == 200
        for entry_id in (pending, waiting, closed, confirmed, void):
            assert client.get(f"/e/{entry_id}", headers=who).status_code == 200, entry_id
    assert client.get("/roster", headers=PI).status_code == 200
    assert "Mark paid" in client.get(f"/e/{pending}", headers=PI).text
    assert "Mark paid" not in client.get(f"/e/{pending}", headers=STUDENT1).text
    assert "Upload the participant" in client.get(f"/e/{waiting}", headers=STUDENT1).text


def test_what_people_type_is_escaped(client):
    entry_id = file_entry(client, new_project="<script>alert(1)</script>", participant_id="<b>P-TEST-001</b>", contact="<img src=x>@example.com")
    for path in ("/", f"/e/{entry_id}"):
        text = client.get(path, headers=PI).text
        assert "<script>alert(1)</script>" not in text and "<b>P-TEST-001</b>" not in text and "<img src=x>" not in text
        assert "&lt;script&gt;" in text
