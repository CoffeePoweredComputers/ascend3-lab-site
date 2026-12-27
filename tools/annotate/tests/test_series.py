"""Studies loaded as a series share one card on the dashboard."""

import re

import pytest
from conftest import as_user

from annotate import db, importer

LEAD = as_user("series-lead@example.edu")
CODER = as_user("series-coder@example.edu")


def add(slug: str, title: str, series: str = "") -> int:
    with db.db() as conn:
        _, track = importer.ensure_dataset(conn, slug, title, "decomp", series=series)
    return track


def join(track: int, email: str, role: str, code: str) -> None:
    with db.db() as conn:
        conn.execute(
            "INSERT INTO roster (track_id, email, coder_code, role) VALUES (?, ?, ?, ?)", (track, email, code, role)
        )


@pytest.fixture()
def client(data_dir):
    from fastapi.testclient import TestClient

    from annotate.main import app

    return TestClient(app, follow_redirects=False)


def test_the_migration_applies_to_an_existing_database(data_dir):
    with db.db() as conn:
        conn.execute("INSERT INTO dataset (slug, title) VALUES ('older', 'Older study')")
    conn = db.connect()
    try:
        # Back to just before the series migration (later ones undone too).
        series = next(i for i, m in enumerate(db.MIGRATIONS) if "ADD COLUMN series" in m)
        conn.execute(f"PRAGMA user_version = {series}")
        conn.execute("ALTER TABLE dataset DROP COLUMN series")
        conn.execute("ALTER TABLE mcode DROP COLUMN agreed")
        conn.execute("DROP TABLE quote")
        conn.execute("DROP TABLE code_change")
        conn.execute("DROP INDEX item_round")
        conn.execute("ALTER TABLE item DROP COLUMN round")
        conn.execute("ALTER TABLE assignment DROP COLUMN why")
        db._migrate(conn)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
        assert conn.execute("SELECT series FROM dataset WHERE slug = 'older'").fetchone()["series"] == ""
    finally:
        conn.close()


def test_ensure_dataset_stores_and_updates_the_series(data_dir):
    first = add("pq-1", "Pretend question 1", "Pretend survey")
    with db.db() as conn:
        assert conn.execute("SELECT series FROM dataset WHERE slug = 'pq-1'").fetchone()["series"] == "Pretend survey"
        assert importer.ensure_dataset(conn, "pq-1", "Pretend question 1", series="Renamed survey")[1] == first
        assert conn.execute("SELECT series FROM dataset WHERE slug = 'pq-1'").fetchone()["series"] == "Renamed survey"
        # No series given: the stored one stays.
        importer.ensure_dataset(conn, "pq-1", "Pretend question 1")
        assert conn.execute("SELECT series FROM dataset WHERE slug = 'pq-1'").fetchone()["series"] == "Renamed survey"
        importer.ensure_dataset(conn, "loose", "Loose study")
        assert conn.execute("SELECT series FROM dataset WHERE slug = 'loose'").fetchone()["series"] == ""


def series_card(html: str) -> str:
    match = re.search(r'<details class="card series".*?</details>', html, re.S)
    assert match, "no series card"
    return match.group(0)


def test_a_series_is_one_card_with_a_row_per_study(client):
    q11, q8, q2 = (add(f"pq-{n}", f"Pretend Q{n}", "Pretend survey") for n in (11, 8, 2))
    loose = add("loose", "Loose study")
    for i, track in enumerate((q11, q8, q2, loose)):
        join(track, "series-lead@example.edu", "lead", f"L{i}")
    html = client.get("/", headers=LEAD).text
    card = series_card(html)
    assert html.count('<details class="card series"') == 1
    assert "Pretend survey" in card and "3 studies" in card
    assert card.count('class="series__row"') == 3
    # Natural order: Q2, Q8, Q11.
    assert [int(n) for n in re.findall(r"Pretend Q(\d+)</a>", card)] == [2, 8, 11]
    for track in (q2, q8, q11):
        assert f"/t/{track}/" in card
    # The loose study keeps its own hike card, outside the series.
    assert "Loose study" not in card
    assert html.count('class="card track"') == 1 and f"/t/{loose}/" in html


def test_a_coder_sees_only_the_rows_they_are_on(client):
    q1, q2, q3 = (add(f"pq-{n}", f"Pretend Q{n}", "Pretend survey") for n in (1, 2, 3))
    other = add("other", "Other series study", "Other survey")
    for i, track in enumerate((q1, q2, q3, other)):
        join(track, "series-lead@example.edu", "lead", f"L{i}")
    join(q2, "series-coder@example.edu", "coder", "C1")
    html = client.get("/", headers=CODER).text
    card = series_card(html)
    assert card.count('class="series__row"') == 1 and "1 study" in card
    assert "Pretend Q2" in card and "Pretend Q1" not in html and "Pretend Q3" not in html
    # A series with no study they can open does not appear.
    assert "Other survey" not in html


def finish(track: int, email: str) -> None:
    """Every stage of the study marked done, and this person past the trailhead."""
    from annotate import stages

    with db.db() as conn:
        dataset = conn.execute("SELECT dataset_id FROM track WHERE id = ?", (track,)).fetchone()[0]
        conn.execute("INSERT INTO started (dataset_id, email, at) VALUES (?, ?, '2026-01-01')", (dataset, email))
        conn.executemany(
            "INSERT OR IGNORE INTO stage_done (track_id, stage, done_by, done_at) VALUES (?, ?, 'test', '2026-01-01')",
            [(track, s[0]) for s in stages.STAGES],
        )


def drawing(card: str) -> str:
    match = re.search(r'<svg class="massif".*?</svg>', card, re.S)
    assert match, "no drawing on the series card"
    return match.group(0)


@pytest.mark.parametrize("n", [1, 3, 24])
def test_the_series_card_draws_a_ridge_per_study(client, n):
    for i in range(n):
        join(add(f"pq-{i}", f"Pretend Q{i}", "Pretend survey"), "series-lead@example.edu", "lead", f"L{i}")
    card = series_card(client.get("/", headers=LEAD).text)
    svg = drawing(card)
    assert svg.count('<g class="rg ') == n
    assert svg.count("<title>") == n
    for i in range(n):
        assert f"<title>Pretend Q{i}: not started</title>" in svg
    assert card.count('class="series__row"') == n
    assert f"{n} not started" in re.sub(r"</?b>", "", card)
    # The ridges close up as the count grows, so 24 still fits a banner.
    assert int(re.search(r'height="(\d+)"', svg).group(1)) <= 220


def test_the_drawing_is_the_same_on_every_request(client):
    for i in range(10):
        join(add(f"pq-{i}", f"Pretend Q{i}", "Pretend survey"), "series-lead@example.edu", "lead", f"L{i}")
    first, second = (drawing(series_card(client.get("/", headers=LEAD).text)) for _ in range(2))
    assert first == second


def test_a_finished_study_reads_finished(client):
    done, fresh = add("pq-1", "Pretend Q1", "Pretend survey"), add("pq-2", "Pretend Q2", "Pretend survey")
    loose = add("loose", "Loose study")
    for i, track in enumerate((done, fresh, loose)):
        join(track, "series-lead@example.edu", "lead", f"L{i}")
    finish(done, "series-lead@example.edu")
    finish(loose, "series-lead@example.edu")
    html = client.get("/", headers=LEAD).text
    card = series_card(html)
    rows = re.findall(r'<li class="series__row".*?</li>', card, re.S)
    assert "Finished · lead" in rows[0] and "Not started" not in rows[0]
    assert "Not started · lead" in rows[1]
    plain = re.sub(r"</?b>", "", card)
    assert "1 finished" in plain and "1 not started" in plain and "under way" not in plain
    svg = drawing(card)
    assert "<title>Pretend Q1: finished</title>" in svg and svg.count('class="rg rg--done"') == 1
    assert svg.count('class="rg__flag"') == 1
    # The ordinary hike card says so too, and offers no Continue.
    hike = re.search(r'<div class="card track".*?</svg>', html, re.S).group(0)
    assert "Finished · lead" in hike and "Not started" not in hike and "Continue" not in hike


def test_one_study_of_a_series_is_one_ridge_and_one_row(client):
    q1, q2, q3 = (add(f"pq-{n}", f"Pretend Q{n}", "Pretend survey") for n in (1, 2, 3))
    for i, track in enumerate((q1, q2, q3)):
        join(track, "series-lead@example.edu", "lead", f"L{i}")
    join(q2, "series-coder@example.edu", "coder", "C1")
    card = series_card(client.get("/", headers=CODER).text)
    svg = drawing(card)
    assert svg.count('<g class="rg ') == 1 and card.count('class="series__row"') == 1
    assert "Pretend Q2" in svg and "Pretend Q1" not in svg and "Pretend Q3" not in svg


def test_a_study_with_no_series_keeps_its_hike_card(client):
    from annotate import main

    loose = add("loose", "Loose study")
    join(loose, "series-lead@example.edu", "lead", "L0")
    html = client.get("/", headers=LEAD).text
    assert "<details" not in html and 'class="massif"' not in html and "rg__ground" not in html
    assert html.count('class="card track"') == 1 and html.count('<svg class="peak"') == 1
    # Its mountain is the one peak() draws for it, unchanged by the series work.
    with db.db() as conn:
        track = conn.execute(
            "SELECT t.*, d.title AS dataset_title, d.kind AS dataset_kind FROM track t JOIN dataset d ON d.id = t.dataset_id"
            " WHERE t.id = ?", (loose,)
        ).fetchone()
        from annotate.auth import User

        drawn = main.peak(main.stage_rows(conn, track, User("series-lead@example.edu", "")), f"trail-{loose}")
    assert f'd="{drawn["path"]}"' in html
