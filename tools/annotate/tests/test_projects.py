"""A projects study: each card is a team's slides, the trail has no questions
or open coding, the codebook is written straight from everyone's jots, and a
later project is loaded to be coded without being read."""

import json

import pytest
from conftest import CODER1, CODER2, LEAD, OUTSIDER
from helpers import batch_tokens, new_batch, roster_ids, tokens, track_id

from annotate import db, import_projects, repo, seed, stages, studies

PEOPLE = {"lead@example.edu": LEAD, "coder1@example.edu": CODER1, "coder2@example.edu": CODER2}
LATER = [("Project 3", 1, 2, False), ("Project 3", 2, 1, True)]


@pytest.fixture()
def study(client):
    """The synthetic projects study, with everyone at the trailhead."""
    seed.projects()
    return track_id("projects-demo")


def post(client, path, headers, **data) -> str:
    response = client.post(path, headers=headers, data=data)
    assert response.status_code == 303, (path, response.status_code)
    return response.headers["location"]


def lock_team(client, track) -> None:
    for headers in PEOPLE.values():
        post(client, f"/t/{track}/start", headers)
    assert "error=" not in post(client, f"/t/{track}/stage/0/done", LEAD, done="1")


def read_all(client, track, headers, word="tracker") -> None:
    for token in tokens(track, "cleared"):
        with db.db() as conn:
            if repo.item_by_token(conn, token)["coding_only"]:
                continue
        assert "error=" not in post(client, f"/t/{track}/triage/{token}", headers, jot=f"a {word}, {token[:4]}")


def publish(client, track) -> None:
    """One question, pick one, three codes."""
    draft = f"/t/{track}/codebook/draft"
    assert "error=" not in post(client, f"{draft}/new", CODER1)
    assert "error=" not in post(client, f"{draft}/dimension", CODER1, key="type", name="What they built", mode="single", new="1")
    for key, label in (("game", "Game"), ("tracker", "Tracker"), ("other", "Other")):
        assert "error=" not in post(client, f"{draft}/code", CODER2, dimension="type", key=key, label=label, definition=f"It is a {label}.", new="1")
    assert "error=" not in post(client, f"{draft}/publish", CODER2, note="From the jots.")


def to_codebook(client, track) -> None:
    lock_team(client, track)
    for headers in (CODER1, CODER2):
        read_all(client, track, headers)
    assert "error=" not in post(client, f"/t/{track}/stage/1/done", LEAD, done="1")


def load(tmp_path, submissions, **options) -> dict:
    return import_projects.run(seed.project_bundle(tmp_path / "bundle", submissions), "projects-demo", "Team projects (synthetic)", "Demo term", **options)


# ------------------------------------------------------------------ the pathway


def test_the_two_live_kinds_keep_every_stage(client):
    """Nothing about leaving stages out reaches a study that leaves none out."""
    seed.projects()
    for name in ("demo", "ethics-demo"):
        track = track_id(name)
        with db.db() as conn:
            assert repo.team_stages(conn, track) == repo.TEAM_STAGES
            assert repo.left_out(conn, track) == ()
        page = client.get(f"/t/{track}/codebook", headers=LEAD).text
        assert page.count('class="wp ') == len(stages.STAGES) == 9
    assert studies.get("decomp").no_stages == studies.get("ethics").no_stages == ()


def test_the_default_seed_still_makes_two_studies(client):
    assert client.get("/", headers=LEAD).text.count('class="card track"') == 2


def test_the_trail_has_seven_stops_and_no_questions_or_open_coding(client, study):
    page = client.get(f"/t/{study}/stage/0", headers=LEAD).text
    assert page.count('class="wp ') == 7
    for title in ("Onboarding", "Read", "Codebook", "Calibration", "Production", "Counts", "Export"):
        assert f'<span class="wp__title">{title}</span>' in page
    for title in ("Questions", "Open coding", "Themes", "Clean and read"):
        assert f'<span class="wp__title">{title}</span>' not in page
    # Numbered as they come on this trail, with no gap where the two stages would be.
    lock_team(client, study)
    assert "Stage 1 of 6 · Read" in client.get("/", headers=CODER1).text
    assert '<p class="eyebrow">Stage 1</p>' in client.get(f"/t/{study}/triage", headers=CODER1).text


def test_the_stages_it_leaves_out_are_not_found_and_cannot_be_worked(client, study):
    lock_team(client, study)
    for path in ("questions", "open", "codes", "guide/2", "guide/3"):
        assert client.get(f"/t/{study}/{path}", headers=LEAD).status_code == 404, path
    # /stage/2 sends you on to the page, which is not found.
    assert client.get(f"/t/{study}/stage/2", headers=LEAD).headers["location"].endswith("/questions")
    for path, data in (
        ("memos", {"kind": "rq", "body": "A question?"}),
        ("open/generate", {}),
        ("batches", {"kind": "starter", "n_items": "2"}),
        ("stage/2/done", {"done": "1"}),
        ("stage/3/done", {"done": "1"}),
    ):
        assert "error=" in post(client, f"/t/{study}/{path}", LEAD, **data), path
    with db.db() as conn:
        assert repo.stage_marks(conn, study) == {0}
        assert not conn.execute("SELECT 1 FROM memo WHERE track_id = ? AND kind = 'rq'", (study,)).fetchone()
        assert not conn.execute("SELECT 1 FROM batch WHERE track_id = ?", (study,)).fetchone()
        assert not conn.execute("SELECT 1 FROM job WHERE track_id = ?", (study,)).fetchone()


def test_the_codebook_opens_straight_after_the_reading(client, study):
    lock_team(client, study)
    assert "error=" in post(client, f"/t/{study}/codebook/draft/new", CODER1)  # the reading is not finished
    for headers in (CODER1, CODER2):
        read_all(client, study, headers)
    post(client, f"/t/{study}/stage/1/done", LEAD, done="1")
    publish(client, study)
    with db.db() as conn:
        assert repo.stage_marks(conn, study) == {0, 1}  # nothing stands in for the stages left out
        assert repo.latest_published(conn, study)["n"] == 1
        assert not repo.questions_closed(conn, study)


def test_a_card_cannot_be_passed_without_a_jot(client, study):
    lock_team(client, study)
    token = tokens(study, "cleared")[0]
    assert "error=" in post(client, f"/t/{study}/triage/{token}", CODER1, jot="")
    assert "error=" not in post(client, f"/t/{study}/triage/{token}", CODER1, jot="a card game")


# ---------------------------------------------------------------------- the card


def with_slides(track, n=1):
    with db.db() as conn:
        return [r["token"] for r in conn.execute("SELECT token FROM item WHERE track_id = ? AND n_pages >= ? ORDER BY id", (track, n))]


def test_a_page_and_its_thumbnail_are_served_to_the_team_only(client, study):
    lock_team(client, study)
    token = with_slides(study, 3)[0]
    page = client.get(f"/img/{token}/1", headers=CODER1)
    thumb = client.get(f"/img/{token}/1?thumb=1", headers=CODER1)
    assert page.status_code == thumb.status_code == 200
    assert page.headers["content-type"] == thumb.headers["content-type"] == "image/jpeg"
    assert page.content[:3] == thumb.content[:3] == b"\xff\xd8\xff" and len(thumb.content) < len(page.content)
    for n in (0, 4, 99):
        assert client.get(f"/img/{token}/{n}", headers=CODER1).status_code == 404, n
    assert client.get(f"/img/{token}/1", headers=OUTSIDER).status_code == 403
    assert client.get(f"/img/{token}", headers=CODER1).status_code == 404  # it has no photo
    assert client.get(f"/img/{tokens(track_id('demo'), 'cleared', drawn=True)[0]}/1", headers=CODER1).status_code == 404


def test_a_flagged_cards_pages_are_the_leads(client, study):
    lock_team(client, study)
    token = with_slides(study)[0]
    post(client, f"/t/{study}/triage/{token}", CODER1, exclude="off_task")
    assert client.get(f"/img/{token}/1", headers=CODER2).status_code == 403
    assert client.get(f"/img/{token}/1", headers=LEAD).status_code == 200


def test_the_reading_card_shows_one_slide_over_a_strip_of_them(client, study):
    lock_team(client, study)
    token = with_slides(study, 3)[0]
    page = client.get(f"/t/{study}/triage/{token}", headers=CODER1).text
    assert page.count("data-pages") == 1 and 'data-count="3"' in page
    assert f'src="/img/{token}/1"' in page
    assert page.count("?thumb=1") == 3
    # One key each: the slide keys, the jot, the flag, the card's own Back and Forward.
    for key in (",", ".", "+", "j", "x", "Enter"):
        assert page.count(f'data-key="{key}"') == 1, key
    assert 'name="jot"' in page and "private until the lead ends the reading" in page
    assert "Class design" in page  # the concepts the project covered


def test_a_submission_that_is_only_a_repository_is_not_loaded(client, study, tmp_path):
    report = load(tmp_path, seed.SUBMISSIONS + [("Project 3", 7, 0, True)])
    assert (report["items_new"], report["no_slides_skipped"]) == (0, 1)
    with db.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM item WHERE track_id = ? AND n_pages = 0", (study,)).fetchone()[0] == 0


def test_links_are_loaded_hidden_and_are_on_no_card(client, study):
    lock_team(client, study)
    with db.db() as conn:
        item = conn.execute(
            "SELECT i.id, i.token FROM item i JOIN item_text t ON t.item_id = i.id AND t.part = 'links'"
            " WHERE i.track_id = ? LIMIT 1", (study,)).fetchone()
        assert conn.execute("SELECT COUNT(*) FROM item_text t JOIN item i ON i.id = t.item_id"
                            " WHERE i.track_id = ? AND t.part = 'links' AND t.hidden = 0", (study,)).fetchone()[0] == 0
        links = conn.execute("SELECT text FROM item_text WHERE item_id = ? AND part = 'links'", (item["id"],)).fetchone()[0]
    page = client.get(f"/t/{study}/triage/{item['token']}", headers=CODER1).text
    assert links.split()[0] not in page and 'class="links"' not in page


def test_only_a_web_address_becomes_a_link(client, study, tmp_path):
    """What a team typed is never trusted to be a link."""
    lock_team(client, study)
    with db.db() as conn:
        item = conn.execute(
            "SELECT i.id, i.token FROM item i JOIN item_text t ON t.item_id = i.id AND t.part = 'links'"
            " WHERE i.track_id = ? LIMIT 1", (study,)).fetchone()
        # Links are loaded hidden; one shown again (scrub text --restore) is still escaped.
        conn.execute(
            "UPDATE item_text SET hidden = 0, text = ? WHERE item_id = ? AND part = 'links'",
            ('https://example.org/ok\njavascript:alert(1)\n"><script>alert(2)</script>\nhttps://example.org/a"onmouseover="x', item["id"]),
        )
        conn.execute("UPDATE item_text SET text = ? WHERE item_id = ? AND part = 'readme'", ("<img src=x onerror=alert(3)>", item["id"]))
    page = client.get(f"/t/{study}/triage/{item['token']}", headers=CODER1).text
    assert '<a href="https://example.org/ok" target="_blank" rel="noopener noreferrer">example.org/ok</a>' in page
    assert 'href="javascript:' not in page and "<script>alert(2)" not in page and "<img src=x" not in page
    assert 'onmouseover="x' not in page
    assert "javascript:alert(1)" in page  # shown, as text


def test_the_team_a_submission_came_from_is_on_no_page(client, study):
    to_codebook(client, study)
    with db.db() as conn:
        conn.execute("UPDATE source SET hash = 'team-key-' || id WHERE dataset_id = (SELECT dataset_id FROM track WHERE id = ?)", (study,))
    token = with_slides(study)[0]
    for path in (f"/t/{study}/triage", f"/t/{study}/triage/{token}", f"/t/{study}/items", f"/t/{study}/items/{token}", f"/t/{study}/jots", f"/t/{study}/codebook"):
        assert "team-key-" not in client.get(path, headers=CODER1).text, path


# -------------------------------------------------------------- jots to codebook


def test_jots_are_shared_once_the_lead_ends_the_reading(client, study):
    lock_team(client, study)
    read_all(client, study, CODER1, "tracker")
    read_all(client, study, CODER2, "game")
    # Still the reading: the page is behind the codebook's lock, and nobody's jots are on it.
    before = client.get(f"/t/{study}/jots", headers=CODER2).text
    assert "Locked." in before and "a tracker" not in before
    with db.db() as conn:
        with pytest.raises(repo.Refused):
            repo.team_jots(conn, study)
    post(client, f"/t/{study}/stage/1/done", LEAD, done="1")
    after = client.get(f"/t/{study}/jots", headers=CODER2).text
    assert after.count("a tracker, ") == after.count("a game, ") == 8
    assert "<th>coder1</th>" in after and "<th>coder2</th>" in after
    assert f'href="/t/{study}/jots"' in client.get(f"/t/{study}/codebook", headers=CODER1).text


def test_a_study_with_open_coding_has_no_jots_page(client):
    for name in ("demo", "ethics-demo"):
        track = track_id(name)
        assert client.get(f"/t/{track}/jots", headers=LEAD).status_code == 404
        assert f"/t/{track}/jots" not in client.get(f"/t/{track}/codebook", headers=LEAD).text
        with db.db() as conn:
            with pytest.raises(repo.Refused):
                repo.team_jots(conn, track)


# ------------------------------------------------------------- a later project


def test_loading_is_safe_to_run_again(client, study, tmp_path):
    with db.db() as conn:
        before = {r["token"] for r in conn.execute("SELECT token FROM item WHERE track_id = ?", (study,))}
    again = load(tmp_path, seed.SUBMISSIONS)
    assert (again["items_new"], again["items_kept"], again["items_changed"]) == (0, 8, 0)
    # A different term does not make it a different submission.
    assert import_projects.run(tmp_path / "bundle", "projects-demo", "x", "Another term")["items_kept"] == 8
    with db.db() as conn:
        assert {r["token"] for r in conn.execute("SELECT token FROM item WHERE track_id = ?", (study,))} == before


def test_a_dry_run_writes_nothing(client, study, tmp_path):
    from annotate import config

    copies = sorted(config.backup_dir().glob("pre-import-*.db"))  # the seed's own load made one
    report = load(tmp_path, seed.SUBMISSIONS + LATER, dry_run=True)
    assert (report["items_new"], report["items_kept"]) == (2, 8)
    with db.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM item WHERE track_id = ?", (study,)).fetchone()[0] == 8
    assert sorted(config.backup_dir().glob("pre-import-*.db")) == copies
    assert not list((config.raw_dir() / "projects-demo").glob(".incoming-*"))
    # A real load copies the database first, whatever else was loaded that second.
    load(tmp_path, seed.SUBMISSIONS + LATER)
    assert len(list(config.backup_dir().glob("pre-import-*.db"))) == len(copies) + 1


def test_changed_and_held_back_submissions_are_reported_and_left_alone(client, study, tmp_path):
    bundle = seed.project_bundle(tmp_path / "bundle", seed.SUBMISSIONS + LATER)
    manifest = json.loads((bundle / "manifest.json").read_text())
    manifest["items"][0]["concepts"] = "Something else"
    manifest["items"][-1]["held"] = "slides to export by hand"
    (bundle / "manifest.json").write_text(json.dumps(manifest))
    report = import_projects.run(bundle, "projects-demo", "x", "Demo term")
    assert (report["items_new"], report["items_kept"], report["items_changed"], report["held_back"]) == (1, 7, 1, 1)
    assert report["changed"] == ["p1-g001"] and report["held"] == ["p3-g002: slides to export by hand"]
    with db.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM item WHERE track_id = ?", (study,)).fetchone()[0] == 9
        assert not conn.execute("SELECT 1 FROM item_text WHERE text = 'Something else'").fetchone()


def test_a_bad_bundle_is_refused_before_anything_is_written(client, study, tmp_path):
    bundle = seed.project_bundle(tmp_path / "bundle", seed.SUBMISSIONS + LATER)
    (bundle / "items" / "p3-g001" / "p02.jpg").write_bytes(b"not a picture")
    with pytest.raises(ValueError, match="p02.jpg"):
        import_projects.run(bundle, "projects-demo", "x", "Demo term")
    bundle = seed.project_bundle(tmp_path / "again", seed.SUBMISSIONS + LATER)
    manifest = json.loads((bundle / "manifest.json").read_text())
    manifest["items"][-1]["links"] = ["javascript:alert(1)"]
    (bundle / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="web address"):
        import_projects.run(bundle, "projects-demo", "x", "Demo term")
    with db.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM item WHERE track_id = ?", (study,)).fetchone()[0] == 8


def test_a_load_that_fails_leaves_no_pages_behind(client, study, tmp_path, monkeypatch):
    from annotate import config, importer

    real, calls = importer.add_item, []

    def fails_on_the_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("the disk filled up")
        return real(*args, **kwargs)

    monkeypatch.setattr(importer, "add_item", fails_on_the_second)
    home = config.raw_dir() / "projects-demo"
    before = sorted(p.name for p in home.iterdir())
    with pytest.raises(RuntimeError):
        load(tmp_path, seed.SUBMISSIONS + LATER)
    assert sorted(p.name for p in home.iterdir()) == before
    with db.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM item WHERE track_id = ?", (study,)).fetchone()[0] == 8


def test_a_later_project_is_coded_but_not_read(client, study, tmp_path):
    """Project 3 arrives while the reading is going on, and again after it."""
    lock_team(client, study)
    read_all(client, study, CODER1)
    first = load(tmp_path / "a", seed.SUBMISSIONS + LATER[:1], coding_only=("Project 3",))
    assert (first["items_new"], first["new_coding_only"]) == (1, 1)
    # The reading does not grow: nothing new to read, the same total, no new chip.
    listing = client.get(f"/t/{study}/triage", headers=CODER1).text
    assert "All read" in listing and listing.count('class="chip ') == 8
    assert '<span class="wp__meta">8/8</span>' in listing
    me = roster_ids(study, "coder1@example.edu")[0]
    with db.db() as conn:
        assert repo.next_unseen(conn, study, int(me)) is None
    assert client.get(f"/t/{study}/items", headers=CODER1).text.count('class="chip ') == 8

    read_all(client, study, CODER2)
    post(client, f"/t/{study}/stage/1/done", LEAD, done="1")
    # After the reading is finished a load is coding-only without being told.
    second = load(tmp_path / "b", seed.SUBMISSIONS + LATER)
    assert (second["items_new"], second["new_coding_only"], second["items_kept"]) == (1, 1, 9)
    assert client.get(f"/t/{study}/jots", headers=CODER1).text.count("<tr>") == 1 + 8  # the heading row, then the cards read

    publish(client, study)
    post(client, f"/t/{study}/stage/4/done", LEAD, done="1")
    # A calibration round draws only what was read: all eight, and there is no ninth.
    assert "8 unused" in client.get(f"/t/{study}/batches", headers=LEAD).text
    assert "error=" in post(client, f"/t/{study}/batches", LEAD, kind="calibration", n_items="9", coder=roster_ids(study, "coder1@example.edu", "coder2@example.edu"))
    batch = new_batch(client, LEAD, study, "calibration", roster_ids(study, "coder1@example.edu", "coder2@example.edu"), 4)
    with db.db() as conn:
        assert not conn.execute(
            "SELECT 1 FROM assignment a JOIN item i ON i.id = a.item_id WHERE a.batch_id = ? AND i.coding_only = 1", (batch,)
        ).fetchone()
    for headers in (CODER1, CODER2):
        for token in batch_tokens(batch):
            # The coding card is the same card: the slides, and the codes beside them.
            card = client.get(f"/b/{batch}/code/{token}", headers=headers).text
            assert 'name="dim-type"' in card and ("data-pages" in card or "No slides handed in." in card)
            post(client, f"/b/{batch}/code/{token}", headers, **{"dim-type": "tracker"})
        post(client, f"/b/{batch}/submit", headers)
    post(client, f"/b/{batch}/close", LEAD)
    assert "error=" not in post(client, f"/t/{study}/stage/5/done", LEAD, done="1")

    # The final pass takes everything kept, the later project with it.
    assert "error=" not in post(client, f"/t/{study}/batches", LEAD, kind="production", overlap="0")
    with db.db() as conn:
        deck = repo.production(conn, study)
        dealt = {r["token"]: (r["email"], r["coding_only"]) for r in conn.execute(
            "SELECT i.token, i.coding_only, r.email FROM assignment a JOIN item i ON i.id = a.item_id JOIN roster r ON r.id = a.roster_id WHERE a.batch_id = ?",
            (deck["id"],),
        )}
    assert len(dealt) == 10 and sum(only for _, only in dealt.values()) == 2
    # Dealt once: nothing more can be loaded.
    with pytest.raises(repo.Refused, match="dealt"):
        load(tmp_path / "c", seed.SUBMISSIONS + LATER + [("Project 3", 3, 1, False)])
    assert load(tmp_path / "d", seed.SUBMISSIONS + LATER)["items_kept"] == 10  # nothing new is not refused

    for token, (email, only) in dealt.items():
        post(client, f"/b/{deck['id']}/code/{token}", PEOPLE[email], **{"dim-type": "game" if only else "tracker"})
    post(client, f"/b/{deck['id']}/close", LEAD, force="1")
    closed = client.get(f"/t/{study}/production", headers=LEAD).text
    assert "10 coded" in closed
    assert "error=" not in post(client, f"/t/{study}/stage/6/done", LEAD, done="1")
    assert "Next: Counts" in client.get(f"/t/{study}/production", headers=LEAD).text

    # Counts, by project. No themes to write, and none can be.
    counts = client.get(f"/t/{study}/themes", headers=CODER1).text
    assert "<h1>Counts</h1>" in counts and "Add a theme" not in counts and "Topic map" not in counts
    for heading in ("Project 1 <small>of 5</small>", "Project 2 <small>of 3</small>", "Project 3 <small>of 2</small>", "All <small>of 10</small>"):
        assert heading in counts, heading
    with db.db() as conn:
        rows = {r["key"]: r for r in repo.code_counts(conn, study)["rows"]}
    assert rows["tracker"]["by"] == {"Project_1": 5, "Project_2": 3} and rows["game"]["by"] == {"Project_3": 2}
    assert rows["other"]["n"] == 0
    assert client.post(f"/t/{study}/themes/save", headers=LEAD, data={"name": "A theme"}).status_code == 404
    assert client.post(f"/t/{study}/themes/propose", headers=LEAD).status_code == 404
    assert client.get(f"/t/{study}/themes/code/type/game", headers=CODER1).text.count("<h2>Item ") == 2


def test_with_hold_for_scrub_new_submissions_wait_until_their_pages_are_reviewed(client, study, tmp_path):
    from annotate import config, scrub

    report = load(tmp_path, seed.SUBMISSIONS + LATER, hold_for_scrub=True)
    assert report["items_new"] == 2
    with db.db() as conn:
        held = conn.execute(
            "SELECT i.token FROM item i JOIN item_state st ON st.item_id = i.id WHERE i.track_id = ? AND st.status = 'pii_hold'"
            " AND st.note = ?", (study, scrub.HELD_FOR_SCRUB)).fetchall()
        assert len(held) == 2
        # The ones already there are not held again.
        assert conn.execute("SELECT COUNT(*) FROM item_state st JOIN item i ON i.id = st.item_id"
                            " WHERE i.track_id = ? AND st.status = 'cleared'", (study,)).fetchone()[0] == 8
    page_url = lambda token: f"/img/{token}/1"
    assert client.get(page_url(held[0]["token"]), headers=CODER1).status_code == 403

    data = config.data_dir()
    places = scrub.Places(data, "projects-demo", tmp_path / "work")
    scrub.main(["--data", str(data), "--dataset", "projects-demo", "--work", str(places.work), "propose", "--no-ocr"])
    assert scrub.release(places, data, "projects-demo") == {"released": 0, "waiting": 2, "pages_to_review": 3}

    boxes = scrub.load_boxes(places)
    for key in boxes:
        boxes[key]["reviewed"] = key.split("/")[0] in {h["token"] for h in held}
    first = f"{held[0]['token']}/p01"
    boxes[first]["boxes"] = [{"x": 0, "y": 0, "w": 1, "h": 1, "why": "hand"}]
    scrub.save_boxes(places, boxes)
    assert scrub.release(places, data, "projects-demo")["released"] == 2
    with db.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM item_state st JOIN item i ON i.id = st.item_id"
                            " WHERE i.track_id = ? AND st.status = 'pii_hold'", (study,)).fetchone()[0] == 0
    served = client.get(page_url(held[0]["token"]), headers=CODER1)
    assert served.status_code == 200 and served.content == scrub._live(places, first).read_bytes()
    assert served.content != places.original(first).read_bytes()  # the covered page, not the original
