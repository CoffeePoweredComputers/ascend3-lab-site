"""Who gets in: the gate's headers, the tool's roster, and the one PI."""

import pytest
from conftest import OTHER_ADMIN, OUTSIDER, PI, STUDENT1, STUDENT2, as_user, entry_form, file_entry, upload


def test_healthz_needs_nobody(client):
    assert client.get("/healthz").text == "ok"


def test_no_gate_headers_no_entry(client):
    assert client.get("/").status_code == 403
    # Dev sign-in does not exist unless COMP_DEV_USER is set.
    assert client.get("/dev/as/pi@example.edu").status_code == 404


def test_a_lab_member_not_on_the_roster_is_refused_everywhere(client):
    entry_id = file_entry(client)
    for path in ("/", "/roster", f"/e/{entry_id}", f"/e/{entry_id}/doc/1"):
        assert client.get(path, headers=OUTSIDER).status_code == 403, path
    assert client.post("/entries", data=entry_form(), headers=OUTSIDER).status_code == 403


def test_a_site_admin_who_is_not_the_pi_gets_nothing_from_being_an_admin(client):
    entry_id = file_entry(client)
    assert client.get("/", headers=OTHER_ADMIN).status_code == 403
    assert client.get(f"/e/{entry_id}", headers=OTHER_ADMIN).status_code == 403
    assert client.post(f"/e/{entry_id}/paid", headers=OTHER_ADMIN).status_code == 403

    # On the roster they are a student like any other: their own entries only.
    client.post("/roster", data={"email": "admin2@example.edu"}, headers=PI)
    assert client.get("/", headers=OTHER_ADMIN).status_code == 200
    assert client.get(f"/e/{entry_id}", headers=OTHER_ADMIN).status_code == 404
    assert client.get("/roster", headers=OTHER_ADMIN).status_code == 403
    assert client.post(f"/e/{entry_id}/paid", headers=OTHER_ADMIN).status_code == 403


def test_the_pis_email_without_the_gates_admin_role_is_not_the_pi(client):
    assert client.get("/", headers=as_user("pi@example.edu", "member")).status_code == 403


def test_with_no_pi_named_nobody_is_the_pi(client, monkeypatch):
    monkeypatch.delenv("COMP_PI_EMAIL")
    response = client.get("/", headers=PI)
    assert response.status_code == 403
    assert "COMP_PI_EMAIL" in response.text
    # A student still gets in; nobody can be paid until the PI is named.
    assert client.get("/", headers=STUDENT1).status_code == 200


def test_a_student_sees_only_what_they_filed(client):
    mine = file_entry(client, STUDENT1, participant_id="P-TEST-001")
    theirs = file_entry(client, STUDENT2, participant_id="P-TEST-002", contact="participant2@example.com")
    page = client.get("/", headers=STUDENT1).text
    assert "P-TEST-001" in page and "P-TEST-002" not in page
    assert client.get(f"/e/{mine}", headers=STUDENT1).status_code == 200
    # Someone else's entry answers exactly like one that does not exist.
    assert client.get(f"/e/{theirs}", headers=STUDENT1).status_code == 404
    assert client.get("/e/999", headers=STUDENT1).status_code == 404
    for action in ("edit", "void", "upload"):
        assert client.post(f"/e/{theirs}/{action}", data=entry_form(), headers=STUDENT1).status_code == 404, action
    # The PI sees both.
    page = client.get("/", headers=PI).text
    assert "P-TEST-001" in page and "P-TEST-002" in page


def test_a_student_cannot_download_another_students_confirmation(client):
    entry_id = file_entry(client, STUDENT2)
    client.post(f"/e/{entry_id}/paid", headers=PI)
    assert upload(client, entry_id, who=STUDENT2).status_code == 303
    assert client.get(f"/e/{entry_id}/doc/1", headers=STUDENT2).status_code == 200
    assert client.get(f"/e/{entry_id}/doc/1", headers=PI).status_code == 200
    assert client.get(f"/e/{entry_id}/doc/1", headers=STUDENT1).status_code == 404


@pytest.mark.parametrize("action", ["paid", "unpaid"])
def test_only_the_pi_marks_and_unmarks_paid(client, action):
    entry_id = file_entry(client)
    assert client.post(f"/e/{entry_id}/{action}", headers=STUDENT1).status_code == 403


def test_only_the_pi_keeps_the_roster(client):
    assert client.get("/roster", headers=STUDENT1).status_code == 403
    assert client.post("/roster", data={"email": "student3@example.edu"}, headers=STUDENT1).status_code == 403
    assert client.post("/roster/remove", data={"email": "student2@example.edu"}, headers=STUDENT1).status_code == 403
    assert client.get("/roster", headers=PI).status_code == 200


def test_the_roster_decides_at_once(client):
    newcomer = as_user("student3@example.edu")
    assert client.get("/", headers=newcomer).status_code == 403
    assert client.post("/roster", data={"email": " Student3@Example.edu "}, headers=PI).status_code == 303
    assert client.get("/", headers=newcomer).status_code == 200
    entry_id = file_entry(client, newcomer)

    assert client.post("/roster/remove", data={"email": "student3@example.edu"}, headers=PI).status_code == 303
    assert client.get("/", headers=newcomer).status_code == 403
    # What they filed is still there for the PI.
    assert client.get(f"/e/{entry_id}", headers=PI).status_code == 200


def test_the_roster_refuses_something_that_is_not_an_email(client):
    response = client.post("/roster", data={"email": "student3"}, headers=PI)
    assert response.status_code == 303 and "error=" in response.headers["location"]


def test_a_form_posted_from_another_site_is_refused(client):
    # Another origin, or a client that says nothing about where it came from.
    for change in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
        assert client.post("/entries", data=entry_form(), headers={**STUDENT1, **change}).status_code == 403
    silent = {k: v for k, v in STUDENT1.items() if k != "Sec-Fetch-Site"}
    assert client.post("/entries", data=entry_form(), headers=silent).status_code == 403
    assert client.post("/entries", data=entry_form(), headers={**silent, "Origin": "https://elsewhere.example.com"}).status_code == 403
    # An older browser with no Sec-Fetch-Site still says its origin.
    assert client.post("/entries", data=entry_form(), headers={**silent, "Origin": "https://ascend3.cs.vt.edu"}).status_code == 303


def test_pages_forbid_inline_script_and_are_never_stored(client):
    response = client.get("/", headers=STUDENT1)
    assert response.headers["content-security-policy"] == "default-src 'self'; frame-ancestors 'none'"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
