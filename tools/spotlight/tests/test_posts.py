"""Posts: written from the confirmed sheet, edited, counted, rewritten, restored."""

import json

from conftest import S1, S2, drafts_of, flash, kit_form, ready_kit, sheet_form, stored

from spotlight import counts, db, jobs, llm, repo
from spotlight.auth import User

ME = {"as": "student1@example.edu"}


def test_writing_makes_a_thread_a_linkedin_post_and_a_bluesky_post(client):
    kit = ready_kit(client, S1)
    assert client.post(f"/kit/{kit}/accepted/write", data=ME, headers=S1).headers["location"].startswith(f"/kit/{kit}/accepted")
    mine = drafts_of(kit, "student1@example.edu")
    assert set(mine) == {"x", "linkedin", "bluesky"} and len(mine["x"]["posts"]) == 2
    page = client.get(f"/kit/{kit}/accepted", headers=S1).text
    assert "Mock accepted LinkedIn post" in page and "/ 280" in page and "/ 3000" in page and "/ 300" in page
    assert page.count("data-copy=") == 4  # two posts of the thread, LinkedIn, Bluesky
    assert "Read every post before you copy it." in page
    assert drafts_of(kit, "student2@example.edu") == {}  # one person's posts are not another's


def test_the_model_is_given_the_sheet_and_never_the_paper(client):
    kit = ready_kit(client, S1)
    client.post(f"/kit/{kit}/accepted/write", data={**ME, "instruction": "shorter, please"}, headers=S1)
    asked = llm.SEEN[-1]
    assert asked["kind"] == "posts" and "<paper>\nTitle: Tracing by Hand: An Invented Study" in asked["user"]
    assert "Finding: Mock finding" in asked["user"] and "has been accepted at Invented Conference 2027" in asked["user"]
    assert "<instruction>\nshorter, please\n</instruction>" in asked["user"]
    assert "Link: https://example.org/paper" in asked["user"]
    assert "ZEBRAQUARTZ" not in asked["user"] and "This sentence was invented" not in asked["user"]  # no paper text, and no quotes


def test_a_handle_is_given_to_the_model_only_if_someone_wrote_it_down(client):
    client.post("/style", data={"display_name": "Student Two", "x_handle": "@stu_two"}, headers=S2)
    kit = ready_kit(client, S1)
    client.post(f"/kit/{kit}/accepted/write", data=ME, headers=S1)
    people = llm.SEEN[-1]["user"].split("<people>")[1].split("</people>")[0]
    assert "- Student Two (Co-author); X @stu_two" in people
    assert "- Outside Person; X @outside_p" in people
    assert "- student1 (First author)\n" in people  # no handle given, so none offered


def test_the_talk_posts_need_the_talks_date_and_carry_its_time_and_place(client):
    kit = ready_kit(client, S1)
    assert "Add the talk's date" in flash(client.post(f"/kit/{kit}/talk/write", data=ME, headers=S1))
    assert "Add the talk's date first" in client.get(f"/kit/{kit}/talk", headers=S1).text

    client.post(f"/kit/{kit}/edit", data=kit_form(talk_date="2027-02-10", talk_time="09:30", talk_tz="Australia/Brisbane", talk_where="Room 204", talk_session="Session 3B"), headers=S1)
    client.post(f"/kit/{kit}/talk/write", data=ME, headers=S1)
    asked = llm.SEEN[-1]["user"]
    assert "is being presented today at Invented Conference 2027: date 2027-02-10; time 09:30 (Australia/Brisbane); place Room 204; session Session 3B." in asked
    assert "Mock talk post 1" in drafts_of(kit, "student1@example.edu", "talk")["x"]["posts"][0]
    assert drafts_of(kit, "student1@example.edu", "accepted") == {}


def test_edits_are_saved_and_a_cleared_post_is_dropped_from_the_thread(client):
    kit = ready_kit(client, S1)
    client.post(f"/kit/{kit}/accepted/write", data=ME, headers=S1)
    form = {**ME, "x": ["My own first post.", "", "A third thought."], "linkedin": "My own words.", "bluesky": "Short."}
    assert flash(client.post(f"/kit/{kit}/accepted", data=form, headers=S1)) == "Saved."
    mine = drafts_of(kit, "student1@example.edu")
    assert mine["x"]["posts"] == ["My own first post.", "A third thought."] and mine["linkedin"]["body"] == "My own words."
    assert mine["linkedin"]["edited_by"] == "student1@example.edu"
    assert flash(client.post(f"/kit/{kit}/accepted", data=form, headers=S1)) == "Nothing had changed."


def test_posts_can_be_typed_by_hand_with_no_model_at_all(client, monkeypatch):
    kit = ready_kit(client, S1)
    monkeypatch.delenv("SPOTLIGHT_LLM_BASE_URL")
    assert "No model is set up" in client.get(f"/kit/{kit}/accepted", headers=S1).text
    client.post(f"/kit/{kit}/accepted", data={**ME, "linkedin": "Typed by hand."}, headers=S1)
    assert drafts_of(kit, "student1@example.edu")["linkedin"]["generated_at"] is None


def test_a_rewrite_keeps_what_it_replaced_for_one_restore(client):
    kit = ready_kit(client, S1)
    client.post(f"/kit/{kit}/accepted/write", data=ME, headers=S1)
    client.post(f"/kit/{kit}/accepted", data={**ME, "x": ["Mine."], "linkedin": "My edit.", "bluesky": "Mine."}, headers=S1)
    client.post(f"/kit/{kit}/accepted/write", data=ME, headers=S1)
    assert drafts_of(kit, "student1@example.edu")["linkedin"]["body"].startswith("Mock accepted LinkedIn")
    assert "Restore what the last rewrite replaced" in client.get(f"/kit/{kit}/accepted", headers=S1).text

    assert "earlier posts are back" in flash(client.post(f"/kit/{kit}/accepted/restore", data=ME, headers=S1))
    assert drafts_of(kit, "student1@example.edu")["linkedin"]["body"] == "My edit."
    client.post(f"/kit/{kit}/accepted/restore", data=ME, headers=S1)  # and again puts the rewrite back
    assert drafts_of(kit, "student1@example.edu")["linkedin"]["body"].startswith("Mock accepted LinkedIn")


def test_posts_written_before_the_sheet_changed_are_flagged(client):
    kit = ready_kit(client, S1)
    client.post(f"/kit/{kit}/accepted/write", data=ME, headers=S1)
    assert "fact sheet has changed" not in client.get(f"/kit/{kit}/accepted", headers=S1).text
    client.post(f"/kit/{kit}/facts", data=sheet_form(stored(kit), finding="A corrected finding."), headers=S2)
    assert "The fact sheet has changed since these were written." in client.get(f"/kit/{kit}/accepted", headers=S1).text
    client.post(f"/kit/{kit}/accepted/write", data=ME, headers=S1)
    assert "fact sheet has changed" not in client.get(f"/kit/{kit}/accepted", headers=S1).text


def test_a_post_over_its_limit_is_asked_for_once_more_then_shown_with_its_count(client, monkeypatch):
    kit = ready_kit(client, S1)
    replies = [
        json.dumps({"x": ["a" * 300], "linkedin": "Fine.", "bluesky": "b" * 301}),
        json.dumps({"x": ["a" * 200], "linkedin": "Fine.", "bluesky": "b" * 301}),
    ]
    asked = []
    monkeypatch.setattr(llm, "chat", lambda system, user, **more: (asked.append(user), replies[len(asked) - 1])[1])
    client.post(f"/kit/{kit}/accepted/write", data=ME, headers=S1)
    assert len(asked) == 2
    assert "X post 1 is 300 characters; the limit is 280. The Bluesky post is 301 characters; the limit is 300." in asked[1]
    mine = drafts_of(kit, "student1@example.edu")
    assert mine["x"]["posts"] == ["a" * 200] and len(mine["bluesky"]["body"]) == 301  # kept, and shown as too long
    page = client.get(f"/kit/{kit}/accepted", headers=S1).text
    assert "The Bluesky post is 301 characters" in page and 'class="count is-over">301 / 300' in page


def test_a_reply_with_no_posts_in_it_fails_and_keeps_what_was_there(client, monkeypatch):
    kit = ready_kit(client, S1)
    client.post(f"/kit/{kit}/accepted/write", data=ME, headers=S1)
    for reply in ("I cannot help with that.", json.dumps({"x": [], "linkedin": "", "bluesky": None})):
        monkeypatch.setattr(llm, "chat", lambda *a, reply=reply, **k: reply)
        client.post(f"/kit/{kit}/accepted/write", data=ME, headers=S1)
        with db.db() as conn:
            assert repo.job(conn, kit, "accepted", "student1@example.edu")["status"] == "failed"
    assert drafts_of(kit, "student1@example.edu")["linkedin"]["body"].startswith("Mock accepted")
    assert "That did not work." in client.get(f"/kit/{kit}/accepted", headers=S1).text


def test_the_page_says_when_the_model_is_still_working(client):
    kit = ready_kit(client, S1)
    with db.db() as conn:
        repo.start_job(conn, kit, "accepted", "student1@example.edu", "student1@example.edu")
    page = client.get(f"/kit/{kit}/accepted", headers=S1).text
    assert "data-poll=" in page and "Writing the posts" in page and 'class="loading"' in page and "Save my edits" not in page
    assert "working on another part of this kit" in client.get(f"/kit/{kit}/facts", headers=S1).text
    assert client.get(f"/kit/{kit}/jobs.json", headers=S1).json()["working"] == 1
    assert "already being written" in flash(client.post(f"/kit/{kit}/accepted/write", data=ME, headers=S1))


def test_a_job_the_server_was_restarted_under_reads_as_failed(client, clock):
    kit = ready_kit(client, S1)
    with db.db() as conn:
        repo.start_job(conn, kit, "accepted", "student1@example.edu", "student1@example.edu")
    clock.set("2027-01-12T15:30")
    assert client.get(f"/kit/{kit}/jobs.json", headers=S1).json()["working"] == 1  # a slow model is not a dead one
    clock.set("2027-01-12T15:40")
    assert client.get(f"/kit/{kit}/jobs.json", headers=S1).json()["working"] == 0
    assert "stopped before finishing" in client.get(f"/kit/{kit}/accepted", headers=S1).text
    assert client.post(f"/kit/{kit}/accepted/write", data=ME, headers=S1).status_code == 303  # and can be run again


def test_a_run_that_was_given_up_on_cannot_land_on_top_of_what_came_after(client, clock):
    """The model answers the first run after the person ran it again and edited the result."""
    kit = ready_kit(client, S1)
    me = User("student1@example.edu", "", False)
    with db.db() as conn:
        late = jobs.write_posts(conn, repo.open_kit(conn, me, kit), me.email, "accepted", "", me)  # started, not yet answered
    clock.set("2027-01-12T15:40")
    client.post(f"/kit/{kit}/accepted/write", data=ME, headers=S1)
    client.post(f"/kit/{kit}/accepted", data={**ME, "x": ["Mine."], "linkedin": "My edit.", "bluesky": "Mine."}, headers=S1)
    late()
    mine = drafts_of(kit, "student1@example.edu")
    assert mine["linkedin"]["body"] == "My edit." and mine["x"]["posts"] == ["Mine."]
    with db.db() as conn:
        assert repo.job(conn, kit, "accepted", "student1@example.edu")["status"] == "ready"


def test_a_paper_that_is_not_public_yet_says_so_on_every_page(client, clock):
    kit = ready_kit(client, S1, public_from="2027-02-01")
    for path in ("", "/facts", "/accepted", "/card"):
        assert "Not public before 2027-02-01." in client.get(f"/kit/{kit}{path}", headers=S1).text, path
    clock.set("2027-02-01T12:00")
    assert "Not public before" not in client.get(f"/kit/{kit}/accepted", headers=S1).text


def test_the_share_image_starts_from_the_kit_and_the_viewers_style_and_is_saved_as_edited(client):
    import html
    import re

    client.post("/style", data={"card_theme": "dark", "card_accent": "green", "card_layout": "finding"}, headers=S1)
    kit = ready_kit(client, S1)

    def design(path, who=S1):
        page = client.get(path, headers=who).text
        return json.loads(html.unescape(re.search(r'data-card data-design="([^"]*)"', page).group(1))), page

    mine, page = design(f"/kit/{kit}/card")
    assert (mine["theme"], mine["accent"], mine["layout"]) == ("dark", "green", "finding")
    assert mine["headline"].startswith("Mock finding") and mine["sub"] == "Tracing by Hand: An Invented Study" and mine["footer"] == "Accepted at Invented Conference 2027"
    assert 'data-name="spotlight-%d-accepted.png"' % kit in page and "Back to my style" not in page
    lab, _ = design(f"/kit/{kit}/card?look=lab")
    assert (lab["theme"], lab["accent"], lab["layout"]) == ("light", "blue", "title")

    sent = {**mine, "headline": "<b>My own headline</b>", "size": "square", "scale": 999, "ground": "lasers", "extra": "dropped", "rule": False}
    assert client.post(f"/kit/{kit}/card", data={"moment": "accepted", "look": "mine", "design": json.dumps(sent)}, headers=S1).status_code == 303
    kept, page = design(f"/kit/{kit}/card")
    assert kept["headline"] == "<b>My own headline</b>" and "<b>My own" not in page  # kept as typed, shown as text
    assert (kept["size"], kept["scale"], kept["ground"], kept["rule"]) == ("square", 140, "plain", False) and "extra" not in kept
    assert "Back to my style" in page
    assert design(f"/kit/{kit}/card", S2)[0]["headline"] != kept["headline"]  # one person's design is theirs
    assert "could not be saved" in flash(client.post(f"/kit/{kit}/card", data={"design": "not json"}, headers=S1))
    client.post(f"/kit/{kit}/card", data={"moment": "accepted", "look": "mine", "reset": "1"}, headers=S1)
    assert design(f"/kit/{kit}/card")[0]["headline"].startswith("Mock finding")
def test_lengths_are_counted_the_way_each_platform_counts():
    assert counts.x_len("a" * 280) == 280
    assert counts.x_len("Read it: https://example.org/a/very/long/link/that/goes/on/and/on") == 9 + 23
    assert counts.x_len("ok 🎉") == 5          # an emoji counts as two on X
    assert counts.x_len("“quoted” — dash") == 15  # curly quotes and dashes count as one
    assert counts.length("bluesky", "🎉" * 3) == 3
    assert counts.hashtags("Done #CSEd #SIGCSE2027 and not#this") == 2
    assert counts.problems({"x": ["a" * 281], "linkedin": "b" * 3001, "bluesky": "c" * 300}) == [
        "X post 1 is 281 characters; the limit is 280.", "The LinkedIn post is 3001 characters; the limit is 3000.",
    ]
