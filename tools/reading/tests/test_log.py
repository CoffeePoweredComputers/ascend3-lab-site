"""Logging a paper, the reflection's rules, goals, and what a void undoes."""

from conftest import PI, STUDENT1, STUDENT2, events_of, log, paper_form, standing

from reading import db


def refused(client, who=STUDENT1, **changes) -> str:
    response = client.post("/log", data=paper_form(**changes), headers=who)
    assert response.status_code == 400, response.status_code
    return response.text


def test_a_logged_paper_scores_and_climbs(client):
    entry_id = log(client)
    s = standing("student1@example.edu")
    assert (s.points, s.feet, s.papers) == (12, 120, 1)
    page = client.get(f"/entry/{entry_id}", headers=STUDENT2).text
    assert "Synthetic Paper Number 1" in page and "nothing was measured twice" in page  # the lab reads reflections


def test_the_reflection_needs_all_three_answers_and_sixty_words(client):
    assert "All three" in refused(client, r_use="  ")
    assert "needs 60" in refused(client, r_claim="Too short to count.")
    assert "over 4,000" in refused(client, r_claim="word " * 900)
    assert "GenAI question" in refused(client, genai="")
    assert standing("student1@example.edu").points == 0


def test_a_refused_form_comes_back_with_what_was_written(client):
    text = refused(client, r_claim="A sentence I do not want to type twice.", genai="")
    assert "A sentence I do not want to type twice." in text
    assert 'value="Synthetic Paper Number 1"' in text


def test_one_entry_per_member_per_paper_however_it_is_named(client):
    log(client, n=1)
    assert "already logged" in refused(client, n=1)
    # The same DOI pasted as a link, under a different title.
    assert "already logged" in refused(client, n=1, title="Another Name", doi="https://doi.org/10.5555/TEST.0001")
    # No identifier at all: the title is what matches, whatever its case and punctuation.
    log(client, n=2, doi="", title="A Paper With No Identifier")
    assert "already logged" in refused(client, n=3, doi="", title="a paper, with no identifier!")
    # A labmate logging it is the same paper, not a second one.
    log(client, STUDENT2, n=1)
    with db.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM paper").fetchone()[0] == 2


def test_the_same_reflection_word_for_word_is_refused(client):
    log(client, n=1)
    same = paper_form(1)
    assert "word for word" in refused(client, n=2, r_claim=same["r_claim"])


def test_the_genai_answer_is_two_points_and_only_its_author_sees_it(client):
    entry_id = log(client, n=1, genai="used", genai_note="asked for a summary")
    assert standing("student1@example.edu").points == 10
    assert "asked for a summary" in client.get(f"/entry/{entry_id}", headers=STUDENT1).text
    for who in (STUDENT2, PI):
        text = client.get(f"/entry/{entry_id}", headers=who).text
        assert "asked for a summary" not in text and "Your GenAI answer" not in text
    assert "asked for a summary" not in client.get("/feed", headers=STUDENT2).text
    assert "asked for a summary" not in client.get("/admin/export.csv", headers=PI).text


def test_meeting_the_goal_adds_twenty_once(client):
    log(client, n=1)
    done = client.post("/log", data=paper_form(2), headers=STUDENT1)
    assert "weekly%20goal%20met" in done.headers["location"]
    assert standing("student1@example.edu").points == 2 * 12 + 20
    log(client, n=3)
    s = standing("student1@example.edu")
    assert s.points == 3 * 12 + 20 and s.streak == 1
    assert len(events_of("goal.met")) == 1


def test_the_week_is_when_the_reflection_was_written_and_editing_keeps_it(client, clock):
    entry_id = log(client, n=1)
    clock.set("2026-03-10T09:00")  # the next week
    changed = client.post(f"/entry/{entry_id}/edit", data=paper_form(1, r_use="On second thought it changes nothing for my own work at all."), headers=STUDENT1)
    assert changed.status_code == 303
    s = standing("student1@example.edu")
    assert s.weeks["2026-03-02"].papers == 1 and s.weeks["2026-03-09"].papers == 0
    assert "On second thought" in client.get(f"/entry/{entry_id}", headers=STUDENT2).text


def test_a_new_goal_starts_next_monday(client, clock):
    assert client.post("/settings", data={"goal": "1", "display_name": "Sam"}, headers=STUDENT1).status_code == 303
    log(client, n=1)
    assert standing("student1@example.edu").weeks["2026-03-02"].met is False  # still 2 this week
    assert "Sam" in client.get("/board", headers=STUDENT2).text
    clock.set("2026-03-10T09:00")
    log(client, n=2)
    assert standing("student1@example.edu").weeks["2026-03-09"].met is True


def test_settings_refuse_a_bad_discord_id(client):
    bad = client.post("/settings", data={"goal": "2", "display_name": "Sam", "discord_id": "sam#1234"}, headers=STUDENT1)
    assert "error=" in bad.headers["location"]
    good = client.post("/settings", data={"goal": "2", "display_name": "Sam", "discord_id": "123456789012345678"}, headers=STUDENT1)
    assert "ok=" in good.headers["location"]


def test_a_void_takes_back_everything_it_earned_and_a_restore_returns_it(client):
    log(client, n=1)
    entry_id = log(client, n=2)
    assert standing("student1@example.edu").points == 44
    assert "error=" in client.post(f"/entry/{entry_id}/void", data={"reason": " "}, headers=PI).headers["location"]
    assert client.post(f"/entry/{entry_id}/void", data={"reason": "Copied from the abstract."}, headers=PI).status_code == 303
    s = standing("student1@example.edu")
    assert (s.points, s.feet, s.streak) == (12, 120, 0)
    # Its author and the PI still see it, with the reason. Nobody else does.
    assert "Copied from the abstract." in client.get(f"/entry/{entry_id}", headers=STUDENT1).text
    assert client.get(f"/entry/{entry_id}", headers=STUDENT2).status_code == 404
    assert "Synthetic Paper Number 2" not in client.get("/feed", headers=STUDENT2).text
    assert client.post(f"/entry/{entry_id}/edit", data=paper_form(2), headers=STUDENT1).status_code == 400
    assert client.post(f"/entry/{entry_id}/restore", headers=PI).status_code == 303
    assert standing("student1@example.edu").points == 44


def test_a_break_week_is_set_by_any_day_in_it(client):
    assert client.post("/admin/break", data={"day": "2026-03-06", "label": "Spring break"}, headers=PI).status_code == 303
    log(client, n=1)
    log(client, n=2)
    s = standing("student1@example.edu")
    assert s.weeks["2026-03-02"].state == "break" and s.points == 24
    assert "Break week" in client.get("/", headers=STUDENT1).text
    assert events_of("goal.met") == []
    assert client.post("/admin/break/remove", data={"week": "2026-03-02"}, headers=PI).status_code == 303
    assert standing("student1@example.edu").points == 44


def test_the_export_has_every_entry_and_no_formulas(client):
    log(client, n=1, title="=HYPERLINK(1)")
    text = client.get("/admin/export.csv", headers=PI).text
    assert "'=HYPERLINK(1)" in text and "student1" in text


def test_a_paper_can_be_saved_before_reading_and_scores_only_when_logged(client):
    # No reflection at all: the list takes the paper alone.
    form = {k: v for k, v in paper_form(1).items() if not k.startswith("r_") and k != "genai"}
    assert client.post("/to-read", data=form, headers=STUDENT1).status_code == 303
    assert client.post("/to-read", data=form, headers=STUDENT1).status_code == 303  # twice is once
    home = client.get("/", headers=STUDENT1).text
    assert "To read" in home and home.count("Synthetic Paper Number 1") == 1
    with db.db() as conn:
        paper_id = conn.execute("SELECT paper_id FROM to_read").fetchone()[0]
    # Marking it read opens the log form, which no longer offers to save it.
    assert "Save to my list" not in client.get(f"/log?paper={paper_id}", headers=STUDENT1).text
    assert "Save to my list" in client.get(f"/log?paper={paper_id}", headers=STUDENT2).text
    assert "To read" not in client.get("/", headers=STUDENT2).text  # the list is yours alone
    assert standing("student1@example.edu").points == 0 and events_of() == []

    log(client, n=1)  # reading it takes it off the list
    assert "To read" not in client.get("/", headers=STUDENT1).text
    assert standing("student1@example.edu").points == 12
    assert client.post("/to-read", data=form, headers=STUDENT1).status_code == 400  # already logged


def test_a_saved_paper_can_be_removed_and_needs_a_title(client):
    assert client.post("/to-read", data={"title": "  "}, headers=STUDENT1).status_code == 400
    assert client.post("/to-read", data={"title": "A Paper With No Identifier"}, headers=STUDENT1).status_code == 303
    with db.db() as conn:
        paper_id = conn.execute("SELECT paper_id FROM to_read").fetchone()[0]
    client.post("/to-read/remove", data={"paper_id": paper_id}, headers=STUDENT2)  # not theirs to remove
    assert "To read" in client.get("/", headers=STUDENT1).text
    client.post("/to-read/remove", data={"paper_id": paper_id}, headers=STUDENT1)
    assert "To read" not in client.get("/", headers=STUDENT1).text
