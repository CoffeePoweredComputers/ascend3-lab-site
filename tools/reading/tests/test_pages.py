"""Every page renders, and the climb shows in the four places it should."""

from conftest import NEWCOMER, PI, STUDENT1, STUDENT2, log, paper_form

from reading import main, peaks

NAME = 'class="board__name">'  # a row of the board, not a dot on the sidebar's trail


def test_every_page_renders_for_a_reader_and_for_the_pi(client):
    entry_id = log(client, STUDENT1, n=1, must_read="1")
    for who in (STUDENT1, STUDENT2):
        for path in ("/", "/log", "/log?paper=1", "/feed", "/feed?show=mustreads", "/feed?show=tagged", "/must-reads",
                     "/board", "/board?period=all", "/board?period=nonsense", "/settings", f"/entry/{entry_id}"):
            response = client.get(path, headers=who)
            assert response.status_code == 200, (path, response.text[-400:])
    for path in ("/", "/feed", "/must-reads", "/board", "/admin", f"/entry/{entry_id}"):
        assert client.get(path, headers=PI).status_code == 200, path
    assert client.get("/entry/999", headers=STUDENT1).status_code == 404
    assert client.get("/static/app.css").status_code == 200
    assert client.get("/static/theme.js").status_code == 200
    assert client.get("/static/trail.js").status_code == 200
    # The contour lines are a file: the CSP would refuse them as a data: URI.
    assert client.get("/static/topo.svg").headers["content-type"].startswith("image/svg+xml")
    assert "url(\"data:" not in client.get("/static/app.css").text


def test_my_week_shows_altitude_the_last_peak_the_next_and_how_far(client):
    log(client, n=1)
    page = client.get("/", headers=STUDENT1).text
    passed, ahead = peaks.passed(120), peaks.ahead(120)
    assert "▲ 120 ft" in page
    assert f">{passed.name}</a>" in page and f">{ahead.name}</a>" in page
    assert f"{ahead.feet - 120:,} ft to" in page
    assert "1 of 2 papers" in page and "freeze ready" in page and "0-week streak" in page
    log(client, n=2)
    page = client.get("/", headers=STUDENT1).text
    assert "Goal met" in page and "1-week streak" in page and "▲ 440 ft" in page


def test_saving_a_reflection_that_crosses_a_landmark_is_a_moment(client):
    done = client.post("/log", data=paper_form(1), headers=STUDENT1)
    where = done.headers["location"]
    assert "past=115" in where and "%2B12%20pts" in where and "%2B120%20ft" in where
    page = client.get(where, headers=STUDENT1).text
    assert "You climbed past" in page and "Monte Testaccio" in page
    # Nobody else gets the moment from the same link, and a made-up height gets nothing.
    assert "You climbed past" not in client.get(where, headers=STUDENT2).text
    entry = where.split("?")[0]
    assert "You climbed past" not in client.get(entry + "?past=29032", headers=STUDENT1).text
    assert "You climbed past" not in client.get(entry + "?past=116", headers=STUDENT1).text
    # The second paper crosses no landmark: no moment.
    assert "past=" not in client.post("/log", data=paper_form(2), headers=STUDENT1).headers["location"]


def test_the_board_has_each_persons_altitude_and_peak_and_the_labs_together(client):
    log(client, STUDENT1, n=1)
    log(client, STUDENT1, n=2)
    log(client, STUDENT2, n=1)
    page = client.get("/board", headers=STUDENT1).text
    assert "▲ 440 ft" in page and "▲ 120 ft" in page       # each person
    assert "▲ 560 ft" in page and "The lab, together" in page  # everyone's added up
    assert f">{peaks.passed(440).name}</a>" in page and f">{peaks.passed(560).name}</a>" in page
    assert "3 papers read by the lab this week" in page
    assert page.index(NAME + "student1") < page.index(NAME + "student2")
    assert 'class="is-me"' in page
    # Someone with nothing this week is listed, without a rank.
    client.post("/join", data={"goal": "1"}, headers=NEWCOMER)
    page = client.get("/board", headers=STUDENT1).text
    assert "Not yet this week" in page and page.index("Not yet this week") < page.index(NAME + "newcomer")
    assert "Still at the trailhead" in client.get("/board?period=all", headers=STUDENT1).text


def test_the_weekly_board_starts_again_on_monday_and_altitude_does_not(client, clock):
    log(client, n=1)
    clock.set("2026-03-09T10:00")
    week = client.get("/board", headers=STUDENT1).text
    assert week.index("Not yet this week") < week.index(NAME + "student1") and "▲ 120 ft" in week
    ever = client.get("/board?period=all", headers=STUDENT1).text
    assert ever.index(NAME + "student1") < ever.index("Still at the trailhead") < ever.index(NAME + "student2")


def test_the_trail_runs_from_the_last_landmark_to_the_next_ones():
    t = main.trail(0, "x")
    assert [r["title"] for r in t["rows"]][:2] == ["Trailhead", "Monte Testaccio"] and len(t["rows"]) == 5
    assert t["climbed"] == 0 and not any(r["done"] for r in t["rows"][1:])
    # 3,300 ft is between Old Rag Mountain (3,284) and Table Mountain (3,558).
    t = main.trail(3300, "x", [{"who": "near", "n": 0, "feet": 3400}, {"who": "below", "n": 1, "feet": 3000}, {"who": "far", "n": 2, "feet": 90000}])
    assert [r["title"] for r in t["rows"]][:2] == ["Old Rag Mountain", "Table Mountain"]
    assert [r["done"] for r in t["rows"]] == [True, False, False, False, False]
    assert 0 < t["climbed"] < t["length"] / 4
    (mate,) = t["mates"]  # only labmates on this stretch are drawn
    assert mate["who"] == "near" and t["climbed"] / t["length"] < mate["at"] < 0.25
    # Above the last mountain on the list the whole trail is climbed.
    top = main.trail(10**6, "x")
    assert top["climbed"] == top["length"] and all(r["done"] for r in top["rows"])
    # Seeded: the same stretch draws the same path.
    assert main.trail(3300, "x")["path"] == main.trail(3310, "x")["path"]
