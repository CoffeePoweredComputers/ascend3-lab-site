"""A projects study: each card is a team's slides, the trail has no questions
or open coding, and everything is read and jotted before any coding. How its
codebook is suggested and its rounds run is in test_suggest.py."""

import json

import pytest
from conftest import CODER1, CODER2, LEAD, OUTSIDER
from helpers import roster_ids, tokens, track_id

from annotate import db, import_projects, repo, seed, stages, studies

PEOPLE = {"lead@example.edu": LEAD, "coder1@example.edu": CODER1, "coder2@example.edu": CODER2}
LATER = [("Project 3", 1, 2, False), ("Project 3", 2, 0, True)]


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


def test_the_trail_has_nine_stops_and_no_questions_or_open_coding(client, study):
    page = client.get(f"/t/{study}/stage/0", headers=LEAD).text
    assert page.count('class="wp ') == 9
    for title in ("Onboarding", "Read", "Codebook", "Round 1", "Round 2", "Round 3", "Round 4", "Counts", "Export"):
        assert f'<span class="wp__title">{title}</span>' in page
    for title in ("Questions", "Open coding", "Calibration", "Production", "Themes", "Clean and read"):
        assert f'<span class="wp__title">{title}</span>' not in page
    # Numbered as they come on this trail, with no gap where the stages left out would be.
    lock_team(client, study)
    assert "Stage 1 of 8 · Read" in client.get("/", headers=CODER1).text
    assert '<p class="eyebrow">Stage 1</p>' in client.get(f"/t/{study}/triage", headers=CODER1).text


def test_the_stages_it_leaves_out_are_not_found_and_cannot_be_worked(client, study):
    lock_team(client, study)
    for path in ("questions", "open", "codes", "batches", "production", "meeting", "guide/2", "guide/3", "guide/5", "guide/6"):
        assert client.get(f"/t/{study}/{path}", headers=LEAD).status_code == 404, path
    # /stage/2 sends you on to the page, which is not found.
    assert client.get(f"/t/{study}/stage/2", headers=LEAD).headers["location"].endswith("/questions")
    for path, data in (
        ("memos", {"kind": "rq", "body": "A question?"}),
        ("open/generate", {}),
        ("batches", {"kind": "starter", "n_items": "2"}),
        ("codebook/draft/new", {}),
        ("stage/2/done", {"done": "1"}),
        ("stage/3/done", {"done": "1"}),
        ("stage/5/done", {"done": "1"}),
        ("stage/6/done", {"done": "1"}),
    ):
        assert "error=" in post(client, f"/t/{study}/{path}", LEAD, **data), path
    with db.db() as conn:
        assert repo.stage_marks(conn, study) == {0}
        assert not conn.execute("SELECT 1 FROM memo WHERE track_id = ? AND kind = 'rq'", (study,)).fetchone()
        assert not conn.execute("SELECT 1 FROM batch WHERE track_id = ?", (study,)).fetchone()
        assert not conn.execute("SELECT 1 FROM job WHERE track_id = ?", (study,)).fetchone()
        assert not conn.execute("SELECT 1 FROM codebook_version WHERE track_id = ?", (study,)).fetchone()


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
    assert 'name="jot"' in page and "yours alone until its round is closed" in page
    assert "Class design" in page  # the concepts the project covered


def test_a_submission_that_is_only_a_repository_opens_on_it(client, study):
    lock_team(client, study)
    with db.db() as conn:
        token = conn.execute("SELECT token FROM item WHERE track_id = ? AND n_pages = 0", (study,)).fetchone()["token"]
    page = client.get(f"/t/{study}/triage/{token}", headers=CODER1).text
    assert "No slides handed in." in page and "data-pages" not in page
    assert '<details class="fold repo" open>' in page
    assert "src/Main.java" in page and "Run Main." in page


def test_only_a_web_address_becomes_a_link(client, study, tmp_path):
    """What a team typed is never trusted to be a link."""
    lock_team(client, study)
    with db.db() as conn:
        item = conn.execute("SELECT id, token FROM item WHERE track_id = ? AND n_pages = 0", (study,)).fetchone()
        conn.execute(
            "UPDATE item_text SET text = ? WHERE item_id = ? AND part = 'links'",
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


def test_jots_stay_their_authors_after_the_reading(client, study):
    """Every round is coded blind, so nobody's jots are laid side by side:
    a card's jots are shown together only when its round is reconciled."""
    to_codebook(client, study)
    assert client.get(f"/t/{study}/jots", headers=CODER2).status_code == 404
    assert f'href="/t/{study}/jots"' not in client.get(f"/t/{study}/codebook", headers=CODER1).text
    with db.db() as conn:
        with pytest.raises(repo.Refused, match="round is closed"):
            repo.team_jots(conn, study)
        # The model's view of them is all of them: eight cards, two readers each
        # (the lead read none), by number and never by name.
        pooled = repo.pooled_jots(conn, study)
    assert len(pooled) == 8 and all([who for who, _ in g["jots"]] == [1, 2] for g in pooled)
    assert [g["n"] for g in pooled] == list(range(1, 9)) and {g["project"] for g in pooled} == {"Project_1", "Project_2"}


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
    with db.db() as conn:
        # Nobody jotted them, so the model is not given them; they wait for a round.
        assert len(repo.pooled_jots(conn, study)) == 8
        assert conn.execute("SELECT COUNT(*) FROM item WHERE track_id = ? AND coding_only = 1 AND round = 0", (study,)).fetchone()[0] == 2
