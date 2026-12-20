"""A survey study: one study per survey question, one card per student's
answer, known by its participant id. Every value here is invented."""

import csv

import pytest
from conftest import CODER1, CODER2, LEAD
from helpers import relock, tokens, track_id

from annotate import db, import_table, repo, seed, stages, studies

HEADERS = ["pid", "question", "chose", "answer"]
QUESTION = "What made the project easier or harder for you?"
ROWS = [
    ("X901", QUESTION, "K1: Agree\nK2: Rarely", "Working with [TEAMMATE_1] made it easier. Reach me at [EMAIL]."),
    ("X902", QUESTION, "", "Harder: <b>scope</b> & time, [not a tag]."),
    ("X903", QUESTION, "K1: Disagree", ""),  # no answer: not loaded
]


def write(path, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(HEADERS)
        writer.writerows(rows)
    return path


def load(path, slug="survey-test"):
    return import_table.run(path, slug, "Invented question", "survey", "T1", "lead@example.edu", series="Invented series")


@pytest.fixture()
def study(client, tmp_path):
    load(write(tmp_path / "q.csv", ROWS))
    track = track_id("survey-test")
    with db.db() as conn:
        for email, role in seed.PEOPLE:
            repo.add_roster(conn, track, email, role)
    return track


def item_rows(track):
    with db.db() as conn:
        return conn.execute(
            "SELECT i.token, s.hash FROM item i JOIN source s ON s.id = i.source_id WHERE i.track_id = ? ORDER BY s.hash", (track,)
        ).fetchall()


def test_it_loads_from_a_sheet_with_those_headers(study):
    with db.db() as conn:
        dataset = conn.execute("SELECT kind, series FROM dataset WHERE slug = 'survey-test'").fetchone()
        texts = conn.execute(
            "SELECT x.part, x.text FROM item_text x JOIN item i ON i.id = x.item_id JOIN source s ON s.id = i.source_id"
            " WHERE s.hash = 'X901' ORDER BY x.ord"
        ).fetchall()
    assert (dataset["kind"], dataset["series"]) == ("survey", "Invented series")
    assert [t["part"] for t in texts] == ["question", "chose", "answer"]  # the pid is not a part
    assert len(tokens(study, "cleared")) == 2


def test_the_pid_is_the_source_key_and_a_reimport_adds_nothing(study, tmp_path):
    assert [r["hash"] for r in item_rows(study)] == ["X901", "X902"]
    changed = [(ROWS[0][0], QUESTION, ROWS[0][2], ROWS[0][3] + " Fixed a typo."), ROWS[1]]
    report = load(write(tmp_path / "again.csv", changed))
    assert (report["items_new"], report["items_kept"], report["items_changed"]) == (0, 1, 1)
    assert [r["hash"] for r in item_rows(study)] == ["X901", "X902"]
    report = load(write(tmp_path / "more.csv", [*ROWS[:2], ("X904", QUESTION, "", "A new answer here.")]))
    assert report["items_new"] == 1 and len(item_rows(study)) == 3


def test_a_row_with_an_answer_and_no_pid_is_refused(tmp_path, data_dir):
    with pytest.raises(ValueError):
        load(write(tmp_path / "q.csv", [("", QUESTION, "", "An answer with no id.")]))


def test_stages_two_and_three_are_off_the_trail(client, study):
    assert studies.get("survey").no_stages == (2, 3)
    page = client.get(f"/t/{study}/stage/0", headers=LEAD).text
    assert page.count('class="wp ') == len(stages.STAGES) - 2
    assert '<span class="wp__title">Read and jot</span>' in page
    for title in ("Questions", "Open coding"):
        assert f'<span class="wp__title">{title}</span>' not in page
    for path in ("questions", "open"):
        assert client.get(f"/t/{study}/{path}", headers=LEAD).status_code == 404


def test_the_card_shows_question_choices_and_answer_and_never_the_pid(client, study):
    relock(study)
    by_pid = {r["hash"]: r["token"] for r in item_rows(study)}
    page = client.get(f"/t/{study}/triage/{by_pid['X901']}", headers=CODER1).text
    assert QUESTION in page
    assert '<li class="survey__chip"><b>K1</b>Agree</li>' in page and "<b>K2</b>Rarely" in page
    assert '<span class="survey__tag">[TEAMMATE_1]</span>' in page and '<span class="survey__tag">[EMAIL]</span>' in page
    other = client.get(f"/t/{study}/triage/{by_pid['X902']}", headers=CODER1).text
    assert "&lt;b&gt;scope&lt;/b&gt; &amp; time, [not a tag]." in other and "<b>scope</b>" not in other
    assert "survey__chose" not in other  # nothing chosen, no chips
    for text in (page, other):
        assert "X901" not in text and "X902" not in text


def test_the_final_pass_defaults_to_everything_coded_twice(client, study):
    assert studies.get("survey").final_overlap == 100
    assert all(s.final_overlap == 20 for k, s in studies.STUDIES.items() if k != "survey")
    relock(study, done=(1, 4, 5))
    assert 'name="overlap" type="number" min="0" max="100" value="100"' in client.get(f"/t/{study}/production", headers=LEAD).text
    demo = track_id("demo")
    relock(demo, done=(1, 2, 3, 4, 5))
    assert 'name="overlap" type="number" min="0" max="100" value="20"' in client.get(f"/t/{demo}/production", headers=LEAD).text


def test_the_seed_makes_a_series_of_survey_studies(client):
    assert seed.survey() and not seed.survey()
    with db.db() as conn:
        rows = conn.execute("SELECT kind, series FROM dataset WHERE slug LIKE 'survey-demo-%'").fetchall()
    assert len(rows) == 3 and {(r["kind"], r["series"]) for r in rows} == {("survey", seed.SURVEY_SERIES)}
    page = client.get(f"/t/{track_id('survey-demo-q1')}/stage/0", headers=CODER2)
    assert page.status_code == 200
