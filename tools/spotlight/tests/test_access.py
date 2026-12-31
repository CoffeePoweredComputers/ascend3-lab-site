"""Who can open what."""

from spotlight import db
from conftest import OTHER_ADMIN, OUTSIDER, PI, S1, S2, drafts_of, flash, kit_form, make_kit, ready_kit

KIT_PAGES = ("", "/edit", "/facts", "/accepted", "/talk", "/after", "/photos", "/jobs.json")


def test_the_lab_members_on_a_kit_and_the_pi_can_open_every_page_of_it(client):
    kit = make_kit(client, S1)
    for who in (S1, S2, PI):
        for path in KIT_PAGES:
            assert client.get(f"/kit/{kit}{path}", headers=who).status_code == 200, path


def test_nobody_else_can_tell_the_kit_exists(client):
    kit = make_kit(client, S1)
    for who in (OUTSIDER, OTHER_ADMIN):  # being a site admin is not being the PI
        for path in KIT_PAGES:
            assert client.get(f"/kit/{kit}{path}", headers=who).status_code == 404, path
            assert client.get(f"/kit/999{path}", headers=who).status_code == 404  # the same answer as a kit that is not there
        for path in ("/edit", "/facts", "/accepted", "/accepted/write", "/accepted/restore", "/delete", "/facts/read"):
            assert client.post(f"/kit/{kit}{path}", data=kit_form(), headers=who).status_code == 404, path


def test_the_home_page_lists_your_kits_and_the_pi_sees_them_all(client):
    make_kit(client, S1, title="Shared Paper")
    make_kit(client, OUTSIDER, title="Somebody Else's Paper", author_email=["outsider@example.edu"], author_role=["first"])
    assert "Shared Paper" in client.get("/", headers=S2).text
    assert "Somebody Else" not in client.get("/", headers=S2).text
    everything = client.get("/", headers=PI).text
    assert "Shared Paper" in everything and "Somebody Else" in everything


def test_whoever_made_a_kit_can_open_it_without_being_on_the_paper(client):
    kit = make_kit(client, PI)
    assert client.get(f"/kit/{kit}", headers=PI).status_code == 200
    # Not on the paper, so the PI has no posts of their own: the lab account's are shown.
    assert "Write the lab account" in client.get(f"/kit/{ready_kit(client, PI)}/accepted", headers=PI).text


def test_a_kit_needs_a_title_and_a_lab_member(client):
    assert client.post("/new", data=kit_form(title=" "), headers=S1).status_code == 400
    response = client.post("/new", data=kit_form(author_email=["", ""]), headers=S1)
    assert response.status_code == 400 and "at least one lab member" in response.text
    assert "Tracing by Hand" in response.text  # what was typed is still in the form


def test_you_can_change_your_own_posts_and_the_lab_accounts_but_nobody_elses(client):
    kit = ready_kit(client, S1)
    assert client.post(f"/kit/{kit}/accepted/write", data={"as": "student1@example.edu"}, headers=S1).status_code == 303
    before = drafts_of(kit, "student1@example.edu")["linkedin"]["body"]

    for path in ("", "/write", "/restore"):
        response = client.post(f"/kit/{kit}/accepted{path}", data={"as": "student1@example.edu", "linkedin": "Rewritten by someone else."}, headers=S2)
        assert "someone else's posts" in flash(response), path
    assert drafts_of(kit, "student1@example.edu")["linkedin"]["body"] == before
    assert "only student1 can change them" in client.get(f"/kit/{kit}/accepted?as=student1@example.edu", headers=S2).text

    assert flash(client.post(f"/kit/{kit}/accepted", data={"as": "lab", "linkedin": "From the lab."}, headers=S2)) == "Saved."
    assert drafts_of(kit, "lab")["linkedin"]["body"] == "From the lab."


def test_posts_cannot_be_written_for_someone_who_is_not_on_the_kit(client):
    kit = ready_kit(client, S1)
    response = client.post(f"/kit/{kit}/accepted/write", data={"as": "outsider@example.edu"}, headers=S1)
    assert "not on this kit" in flash(response)


def test_only_whoever_made_a_kit_or_the_pi_deletes_it_and_only_on_purpose(client):
    kit = ready_kit(client, S1)
    assert "Only the person who made a kit" in flash(client.post(f"/kit/{kit}/delete", data={"sure": "yes"}, headers=S2))
    assert "Tick the box" in flash(client.post(f"/kit/{kit}/delete", data={}, headers=S1))
    assert client.get(f"/kit/{kit}", headers=S1).status_code == 200
    assert client.post(f"/kit/{kit}/delete", data={"sure": "yes"}, headers=S1).headers["location"].startswith("/?ok=")
    assert client.get(f"/kit/{kit}", headers=S1).status_code == 404


def test_someone_with_edited_posts_stays_on_a_kit_and_untouched_ones_go_with_them(client):
    alone = kit_form(author_email=["student1@example.edu"], author_role=["first"])
    kit = ready_kit(client, S1)
    client.post(f"/kit/{kit}/accepted/write", data={"as": "student2@example.edu"}, headers=S2)
    client.post(f"/kit/{kit}/accepted", data={"as": "student2@example.edu", "linkedin": "Mine."}, headers=S2)
    response = client.post(f"/kit/{kit}/edit", data=alone, headers=S1)
    assert response.status_code == 400 and "student2@example.edu has edited posts" in response.text
    client.post(f"/kit/{kit}/accepted/write", data={"as": "student2@example.edu"}, headers=S2)  # a rewrite keeps their words for Restore
    assert client.post(f"/kit/{kit}/edit", data=alone, headers=S1).status_code == 400

    kit = ready_kit(client, S1)  # posts the model wrote and nobody touched do not hold a person on a kit
    client.post(f"/kit/{kit}/accepted/write", data={"as": "student2@example.edu"}, headers=S2)
    assert drafts_of(kit, "student2@example.edu")
    assert client.post(f"/kit/{kit}/edit", data=alone, headers=S1).status_code == 303
    assert not drafts_of(kit, "student2@example.edu") and client.get(f"/kit/{kit}", headers=S2).status_code == 404

    kit = ready_kit(client, S1)  # what they wrote about the conference holds them too
    client.post(f"/kit/{kit}/after/write", data={"as": "student2@example.edu", "story": "I met two people who run the same course."}, headers=S2)
    with db.db() as conn:
        conn.execute("DELETE FROM draft WHERE kit_id = ? AND owner = 'student2@example.edu'", (kit,))
    assert client.post(f"/kit/{kit}/edit", data=alone, headers=S1).status_code == 400


def test_a_form_from_another_site_is_refused(client):
    headers = {k: v for k, v in S1.items() if k != "Sec-Fetch-Site"}
    assert client.post("/new", data=kit_form(), headers=headers).status_code == 403
    assert client.post("/new", data=kit_form(), headers={**headers, "Origin": "https://evil.example"}).status_code == 403
    assert client.post("/new", data=kit_form(), headers={**headers, "Origin": "https://ascend3.cs.vt.edu"}).status_code == 303


def test_a_form_that_is_too_big_is_refused(client):
    assert client.post("/style", data={"persona": "x" * 300_000}, headers=S1).status_code == 413
    kit = make_kit(client, S1)
    big = b"%PDF-1.4\n" + b"0" * (21 * 1024 * 1024)
    assert client.post(f"/kit/{kit}/facts/read", files={"pdf": ("big.pdf", big, "application/pdf")}, headers=S1).status_code == 413


def test_what_someone_typed_is_shown_as_text_never_as_markup(client):
    kit = make_kit(client, S1, title='<script>alert("x")</script> & Sons', authors="<b>Bold</b> Person")
    for path in ("", "/facts", "/accepted", "/photos", "/edit"):
        page = client.get(f"/kit/{kit}{path}", headers=S1).text
        assert "<script>alert" not in page and "<b>Bold" not in page, path
        assert "&lt;script&gt;" in page, path
