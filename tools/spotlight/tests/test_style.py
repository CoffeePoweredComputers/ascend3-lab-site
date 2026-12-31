"""Each person's own style, and the lab's rules as where everyone starts."""

from conftest import PI, S1, S2, ready_kit

from spotlight import config, db, llm, repo


def style_of(owner: str) -> dict:
    with db.db() as conn:
        return repo.style(conn, owner)


def style_form(**changes) -> dict:
    form = {"display_name": "Student One", "persona": "PERSONA-ONE: dry and plain.", "rules": "No exclamation marks.\nOne hashtag.", "sample": ["An old post of mine.", "", ""], "card_theme": "dark", "card_accent": "amber", "card_layout": "finding"}
    form.update(changes)
    return form


def test_everyone_starts_from_the_labs_rules(client):
    assert config.default_rules().count("\n") == 2  # the three rules the lab chose
    assert style_of("student1@example.edu")["rules"] == config.default_rules()
    assert style_of("student1@example.edu")["saved"] is False
    page = client.get("/style", headers=S1).text
    assert "Two hashtags at most" in page and "My style" in page


def test_a_member_can_change_or_remove_the_labs_rules_and_put_them_back(client):
    assert client.post("/style", data=style_form(), headers=S1).status_code == 303
    mine = style_of("student1@example.edu")
    assert mine["rules"] == "No exclamation marks.\nOne hashtag." and mine["saved"]
    assert mine["samples"] == ["An old post of mine.", "", ""]
    assert (mine["card_theme"], mine["card_accent"], mine["card_layout"]) == ("dark", "amber", "finding")
    assert style_of("student2@example.edu")["rules"] == config.default_rules()  # nobody else's changed

    assert client.post("/style/reset", headers=S1).status_code == 303
    mine = style_of("student1@example.edu")
    assert mine["rules"] == config.default_rules() and mine["persona"].startswith("PERSONA-ONE")


def test_handles_are_tidied_and_a_bad_one_is_refused_with_the_form_kept(client):
    client.post("/style", data=style_form(x_handle="https://x.com/Student_One", bluesky="@Student.bsky.social", linkedin="https://www.linkedin.com/in/student-one/"), headers=S1)
    mine = style_of("student1@example.edu")
    assert (mine["x_handle"], mine["bluesky"]) == ("Student_One", "student.bsky.social")

    response = client.post("/style", data=style_form(x_handle="not a handle!", persona="Kept on the page."), headers=S1)
    assert response.status_code == 400 and "An X handle is" in response.text and "Kept on the page." in response.text
    assert client.post("/style", data=style_form(linkedin="https://evil.example/in/me"), headers=S1).status_code == 400
    assert client.post("/style", data=style_form(website="javascript:alert(1)"), headers=S1).status_code == 400
    assert style_of("student1@example.edu")["x_handle"] == "Student_One"


def test_a_look_that_is_not_on_offer_falls_back_to_the_first(client):
    client.post("/style", data=style_form(card_theme="neon", card_accent="#ff00ff", card_layout="sideways"), headers=S1)
    mine = style_of("student1@example.edu")
    assert (mine["card_theme"], mine["card_accent"], mine["card_layout"]) == ("light", "blue", "title")


def test_only_the_pi_sets_the_lab_accounts_style(client):
    assert client.get("/style/lab", headers=S1).status_code == 403
    assert client.post("/style/lab", data=style_form(), headers=S1).status_code == 403
    assert client.post("/style/lab", data=style_form(persona="PERSONA-LAB"), headers=PI).status_code == 303
    assert style_of("lab")["persona"] == "PERSONA-LAB"
    assert "Lab account style" in client.get("/style/lab", headers=PI).text


def test_each_persons_posts_are_written_in_their_own_style(client):
    client.post("/style", data=style_form(), headers=S1)
    client.post("/style/lab", data=style_form(persona="PERSONA-LAB", rules="Lab rule."), headers=PI)
    kit = ready_kit(client, S1)

    client.post(f"/kit/{kit}/accepted/write", data={"as": "student1@example.edu"}, headers=S1)
    asked = llm.SEEN[-1]["user"]
    assert "PERSONA-ONE" in asked and "- No exclamation marks." in asked and "An old post of mine." in asked
    assert "Student One, the first author" in asked
    assert "Two hashtags at most" not in asked  # they removed that rule, so it is gone

    client.post(f"/kit/{kit}/accepted/write", data={"as": "student2@example.edu"}, headers=S2)
    asked = llm.SEEN[-1]["user"]
    assert "PERSONA-ONE" not in asked and "Two hashtags at most" in asked  # never opened the panel: the lab's rules
    assert "student2, a co-author" in asked

    client.post(f"/kit/{kit}/accepted/write", data={"as": "lab"}, headers=S2)
    asked = llm.SEEN[-1]["user"]
    assert "PERSONA-LAB" in asked and "- Lab rule." in asked and "PERSONA-ONE" not in asked
    assert "Written as the account of the ASCEND Lab" in asked
