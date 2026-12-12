"""Who gets in: the gate's headers, joining, and the one PI."""

from conftest import NEWCOMER, OTHER_ADMIN, PI, STUDENT1, STUDENT2, as_user, log, paper_form

READER_PAGES = ("/log", "/feed", "/must-reads", "/board", "/settings")


def test_healthz_needs_nobody(client):
    assert client.get("/healthz").text == "ok"


def test_no_gate_headers_no_entry(client):
    assert client.get("/").status_code == 403
    # Dev sign-in does not exist unless READING_DEV_USER is set.
    assert client.get("/dev/as/pi@example.edu").status_code == 404


def test_a_lab_member_who_has_not_joined_sees_only_the_join_page(client):
    entry_id = log(client)
    response = client.get("/", headers=NEWCOMER)
    assert response.status_code == 200 and "Your weekly goal" in response.text
    for path in (*READER_PAGES, f"/entry/{entry_id}", "/admin"):
        assert client.get(path, headers=NEWCOMER).status_code == 403, path
    assert client.post("/log", data=paper_form(2), headers=NEWCOMER).status_code == 403


def test_joining_opens_everything_but_admin(client):
    assert client.post("/join", data={"goal": "3", "display_name": "New Reader"}, headers=NEWCOMER).status_code == 303
    for path in ("/", *READER_PAGES):
        assert client.get(path, headers=NEWCOMER).status_code == 200, path
    assert client.get("/admin", headers=NEWCOMER).status_code == 403
    assert "New Reader" in client.get("/board", headers=STUDENT1).text
    # Twice is refused, not an error page.
    again = client.post("/join", data={"goal": "3"}, headers=NEWCOMER)
    assert again.status_code == 303 and "error=" in again.headers["location"]


def test_a_goal_is_one_to_five(client):
    for goal in ("0", "6", "", "many"):
        response = client.post("/join", data={"goal": goal}, headers=NEWCOMER)
        assert response.status_code == 303 and "error=" in response.headers["location"], goal


def test_the_pi_reads_everything_without_joining_but_logs_nothing(client):
    entry_id = log(client)
    for path in ("/feed", "/must-reads", "/board", "/admin", f"/entry/{entry_id}"):
        assert client.get(path, headers=PI).status_code == 200, path
    assert client.get("/log", headers=PI).status_code == 403
    assert client.post("/log", data=paper_form(2), headers=PI).status_code == 403
    assert client.get("/settings", headers=PI).status_code == 403


def test_a_site_admin_who_is_not_the_pi_gets_nothing_from_being_an_admin(client):
    entry_id = log(client)
    assert client.get("/admin", headers=OTHER_ADMIN).status_code == 403
    assert client.get("/admin/export.csv", headers=OTHER_ADMIN).status_code == 403
    assert client.post(f"/entry/{entry_id}/void", data={"reason": "x"}, headers=OTHER_ADMIN).status_code == 403
    assert client.post("/admin/break", data={"day": "2026-03-04"}, headers=OTHER_ADMIN).status_code == 403


def test_the_pis_email_without_the_gates_admin_role_is_not_the_pi(client):
    assert client.get("/admin", headers=as_user("pi@example.edu", "member")).status_code == 403


def test_with_no_pi_named_nobody_is_the_pi(client, monkeypatch):
    monkeypatch.delenv("READING_PI_EMAIL")
    response = client.get("/admin", headers=PI)
    assert response.status_code == 403 and "READING_PI_EMAIL" in response.text
    assert client.get("/", headers=STUDENT1).status_code == 200


def test_only_the_author_changes_an_entry_and_only_the_pi_voids_it(client):
    entry_id = log(client, STUDENT1)
    changed = client.post(f"/entry/{entry_id}/edit", data=paper_form(1, note="mine now"), headers=STUDENT2)
    assert changed.status_code == 400 and "Only its author" in changed.text
    assert client.post(f"/entry/{entry_id}/void", data={"reason": "x"}, headers=STUDENT1).status_code == 403
    assert client.post(f"/entry/{entry_id}/restore", headers=STUDENT1).status_code == 403


def test_someone_set_inactive_is_back_at_the_join_page(client):
    from conftest import member_id

    log(client, STUDENT2)
    assert client.post("/admin/member", data={"id": member_id("student2@example.edu"), "active": "0"}, headers=PI).status_code == 303
    assert client.get("/feed", headers=STUDENT2).status_code == 403
    assert "student2" not in client.get("/board", headers=STUDENT1).text
    assert "Synthetic Paper Number 1" in client.get("/feed", headers=STUDENT1).text  # what they wrote stays
    # Joining again brings them back, with their history.
    assert client.post("/join", data={"goal": "1"}, headers=STUDENT2).status_code == 303
    assert "student2" in client.get("/board", headers=STUDENT1).text


def test_a_form_posted_from_another_site_is_refused(client):
    for change in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
        assert client.post("/log", data=paper_form(), headers={**STUDENT1, **change}).status_code == 403
    silent = {k: v for k, v in STUDENT1.items() if k != "Sec-Fetch-Site"}
    assert client.post("/log", data=paper_form(), headers=silent).status_code == 403
    assert client.post("/log", data=paper_form(), headers={**silent, "Origin": "https://elsewhere.example.com"}).status_code == 403
    # An older browser with no Sec-Fetch-Site still says its origin.
    assert client.post("/log", data=paper_form(), headers={**silent, "Origin": "https://ascend3.cs.vt.edu"}).status_code == 303


def test_pages_forbid_inline_script_and_are_never_stored(client):
    response = client.get("/", headers=STUDENT1)
    assert response.headers["content-security-policy"] == "default-src 'self'; frame-ancestors 'none'"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "<script>" not in response.text and "style=" not in response.text


def test_what_someone_types_is_escaped(client):
    entry_id = log(client, n=7, title="<script>alert(1)</script>", note="<img src=x onerror=alert(1)>")
    for path in (f"/entry/{entry_id}", "/feed", "/"):
        text = client.get(path, headers=STUDENT2).text
        assert "<script>alert(1)" not in text and "<img src=x" not in text, path
        assert "&lt;script&gt;alert(1)" in text, path
