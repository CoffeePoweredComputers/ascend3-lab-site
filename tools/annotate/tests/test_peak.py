"""The dashboard's small mountain: each study's trail, drawn on the lab's peak."""

from annotate import db, importer, main, repo, seed
from annotate.auth import User

from conftest import LEAD


def rows(n, done=0):
    return [{"n": i, "no": i, "title": f"Stage {i}", "done": i < done, "locked": False, "part": 1.0 if i < done else 0.0}
            for i in range(n)]


def test_a_study_keeps_its_shape_and_another_has_its_own():
    assert main.peak(rows(9), "trail-1") == main.peak(rows(9), "trail-1")
    assert main.peak(rows(9), "trail-1")["path"] != main.peak(rows(9), "trail-2")["path"]


def test_drawing_it_leaves_the_stages_as_they_were():
    stages = rows(9, done=3)
    main.peak(stages, "trail-1")
    assert stages == rows(9, done=3)


def test_every_waypoint_is_between_the_slopes():
    for seed in range(40):
        for n in (2, 7, 9):
            drawn = main.peak(rows(n), f"trail-{seed}")
            for m in drawn["marks"]:
                assert main._edge(main.PEAK_LEFT, m["y"]) + 5 <= m["x"] <= main._edge(main.PEAK_RIGHT, m["y"]) - 5
                assert 0 < m["y"] < drawn["height"]
            ys = [m["y"] for m in drawn["marks"]]
            assert ys == sorted(ys, reverse=True)  # trailhead at the foot, summit on top


def test_the_climbed_part_follows_the_work():
    none, some, all_ = (main.peak(rows(9, done=d), "trail-1") for d in (0, 4, 9))
    assert none["climbed"] == 0 and 0 < some["climbed"] < some["length"] and all_["climbed"] == all_["length"]
    assert [m["here"] for m in some["marks"]].index(True) == 4
    assert (some["you"][0], some["you"][1]) == (some["marks"][4]["x"], some["marks"][4]["y"])
    halfway = rows(9, done=4)
    halfway[4]["part"] = 0.5
    you = main.peak(halfway, "trail-1")["you"]
    assert some["marks"][5]["y"] < you[1] < some["marks"][4]["y"]


def test_a_study_has_a_waypoint_for_each_of_its_stages(seeded):
    seed.genai()
    seed.projects()
    with db.db() as conn:
        tracks = {t["dataset_kind"]: t for t in repo.tracks_for(conn, "lead@example.edu", False)}
        marks = {kind: main.peak(main.stage_rows(conn, t, User("lead@example.edu", "")), "s")["marks"] for kind, t in tracks.items()}
    assert len(marks["genai"]) == 9 and len(marks["projects"]) == 9  # projects: four rounds where two stages were
    assert marks["genai"][1]["title"] == "Read and jot"
    assert [m["title"] for m in marks["projects"]][1::6] == ["Read", "Counts"]


def test_the_dashboard_draws_a_mountain_on_every_card(client):
    page = client.get("/", headers=LEAD).text
    assert page.count('<svg class="peak"') == page.count('class="card track"') >= 1
    assert 'class="peak__rock"' in page and "pk__name" in page and ">Export</text>" in page
    assert "style=" not in page and "data:" not in page


def test_the_ring_is_on_the_teams_stage_even_before_you_start():
    # Onboarding not done for you (not started), but the team has finished stages 1-3.
    stages = rows(9, done=4)
    stages[0] = {**stages[0], "done": False, "part": 0.0}
    here = [m["title"] for m in main.peak(stages, "trail-1")["marks"] if m["here"]]
    assert here == ["Stage 4"]
    assert [m["title"] for m in main.peak(rows(9), "trail-1")["marks"] if m["here"]] == ["Stage 0"]


def test_a_long_list_of_studies_gets_a_box_to_find_one(client, data_dir):
    page = client.get("/", headers=LEAD).text
    cards = page.count('class="card track"')
    assert ('data-find-cards="tracks"' in page) == (cards > 5)
    with db.db() as conn:
        for n in range(6):
            _, tid = importer.ensure_dataset(conn, f"extra{n}", f"Extra study {n}", "ethics")
            repo.add_roster(conn, tid, "lead@example.edu", "lead")
    page = client.get("/", headers=LEAD).text
    assert 'data-find-cards="tracks"' in page and 'data-find="extra study 0 ethics"' in page
    assert 'class="find-none" hidden' in page
