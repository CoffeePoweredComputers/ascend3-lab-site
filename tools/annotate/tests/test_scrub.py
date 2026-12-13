"""Scrubbing a projects study: pages are read once into a private cache,
boxed, and covered in place from a backed-up original, same name and size;
the written parts are masked; jots and codes are never touched."""

import json
import sqlite3
import threading
import urllib.error
import urllib.request

import pytest
from PIL import Image

from annotate import scrub


@pytest.fixture()
def places(tmp_path):
    """Three submissions: two of two pages, one of three."""
    data = tmp_path / "annotate"
    for token, n_pages in (("tokA", 2), ("tokB", 2), ("tokC", 3)):
        folder = data / "raw" / "ds" / token
        folder.mkdir(parents=True)
        for n in range(1, n_pages + 1):
            Image.new("RGB", (400, 300), "white").save(folder / f"p{n:02d}.jpg")
            Image.new("RGB", (80, 60), "white").save(folder / f"t{n:02d}.jpg")
    (data / "raw" / "ds" / ".incoming-1").mkdir()
    return scrub.Places(data, "ds")


@pytest.fixture()
def dictionary(tmp_path):
    path = tmp_path / "words"
    path.write_text("will\nmax\ngrant\nlong\nheap\nteam\ngraph\nsearch\nJane\n")
    return path


@pytest.fixture()
def names_file(tmp_path):
    path = tmp_path / "names.txt"
    path.write_text("Jane Q. Doe, jdoe7@vt.edu\nWill Grant, wg@vt.edu\nMax Faker\nAl Li  # too short to look for alone\nzeta_hacker\n")
    return path


def line(text, x=0, y=0, cell=10, height=20):
    """An OCR line with a cell per character, as the OCR gives them."""
    return {"text": text, "box": [[x, y], [x + cell * len(text), y], [x + cell * len(text), y + height], [x, y + height]],
            "chars": [[x + i * cell, y, x + (i + 1) * cell, y + height] for i in range(len(text))]}


def fake_ocr(calls):
    """Every page says "Team: Jane Doe", except tokC's middle page."""
    def engine(threads=None):
        def read(path):
            calls.append(str(path))
            text = "Max heap, nothing here" if "tokC" in str(path) and path.name == "p02.jpg" else "Team: Jane Doe"
            return {"v": scrub.OCR_VERSION, "size": [400, 300], "lines": [line(text, 20, 40)]}
        return read
    return engine


def cli(places, *args):
    scrub.main(["--data", str(places.data), "--dataset", places.dataset, *args])


# ----------------------------------------------------------------- matching


def test_pages_are_listed_and_the_work_folder_is_outside_the_data_folder(places):
    assert places.pages() == ["tokA/p01", "tokA/p02", "tokB/p01", "tokB/p02", "tokC/p01", "tokC/p02", "tokC/p03"]
    assert "raw" not in places.work.parts and places.work.parent.name == "scrub"


def test_the_names_list_gives_words_handles_and_which_words_are_ordinary(names_file, dictionary):
    names = scrub.Names.load(names_file, keep={"faker"}, dictionary=dictionary)
    assert {"jane", "doe", "will", "grant", "max"} <= names.words and "faker" not in names.words
    assert {"jdoe7@vt.edu", "jdoe7", "zeta_hacker"} <= names.handles
    assert names.common == {"will", "grant", "max"}  # "Jane" is capitalized in the list: a name, not a word
    assert not {"al", "li", "wg"} & (names.words | names.handles)


@pytest.mark.parametrize("text, covered", [
    ("By Jane Doe (jdoe7@vt.edu)", ["Jane Doe", "jdoe7@vt.edu"]),
    ("Uses a max heap; this will work", []),       # not capitalized
    ("Max heap implementation", []),               # an ordinary word, alone
    ("Will Grant built the parser", ["Will Grant"]),  # two names side by side
    ("Team: Max, Will", ["Max", "Will"]),          # a line about people
    ("Max and Jane", ["Max", "Jane"]),             # beside a name that is not a word
    ("Contact JDOE7 any time", ["JDOE7"]),          # a username in any case
    ("Janet and Doherty", []),                     # whole words only
    ("PresentedbyWill Grant", ["Will Grant"]),      # OCR lost a space
    ("MaxFaker wrote it", ["MaxFaker"]),            # and another
    ("The maximum is Max", []),                     # inside a word is not a name
    ("Team: Jane Doe, Dar Zahiri", ["Jane Doe", "Dar Zahiri"]),  # a teammate missing from the list
    ("Jane Doe built the Graph Search", ["Jane Doe"]),  # ordinary words beside a name are kept
    ("Dar Zahiri alone", []),                       # unlisted, with no listed name beside
])
def test_name_rules(text, covered, names_file, dictionary):
    names = scrub.Names.load(names_file, dictionary=dictionary)
    assert [text[a:b] for a, b in scrub.find_spans(text, names)] == covered


@pytest.mark.parametrize("text, covered", [
    ("Repo: https://github.com/jdoe/maze-solver", ["https://github.com/jdoe/maze-solver"]),
    ("github. com /jdoe/maze", ["github. com /jdoe/maze"]),  # OCR's stray spaces
    ("Slides: docs.google.com/presentation/d/1AbC/edit", ["docs.google.com/presentation/d/1AbC/edit"]),
    ("Demo:bit.ly/3xYz", ["bit.ly/3xYz"]),
    ("www.example.org", ["www.example.org"]),
    ("Run Main.java then Maze.java", []),
    ("e.g. a queue, i.e. FIFO", []),
    ("Version 2.0 is 3.5x faster", []),
])
def test_a_slide_has_every_web_address_covered_whole(text, covered):
    assert [text[a:b] for a, b in scrub.find_spans(text, None, urls=True)] == covered


def test_written_text_keeps_its_web_addresses():
    assert scrub.find_spans("See docs.google.com/presentation/d/1AbC", None) == []


def test_a_box_is_drawn_from_where_the_characters_are():
    ocr = line("Team: Jane Doe", x=100, y=50, cell=10)  # "Jane Doe" is x 160..240
    box = scrub.line_span_box(ocr, (6, 14), (400, 300))
    left, right = box["x"] * 400, (box["x"] + box["w"]) * 400
    assert 150 <= left < 160 and 240 < right <= 250  # the name and a little more, not "Team:"
    assert box["y"] * 300 < 50 and (box["y"] + box["h"]) * 300 > 70


def test_without_character_positions_a_box_is_estimated_generously():
    ocr = dict(line("Team: Jane Doe", x=100, y=50), chars=None)
    box = scrub.line_span_box(ocr, (6, 14), (400, 300))
    assert box["x"] * 400 <= 160 and (box["x"] + box["w"]) * 400 >= 240


# ---------------------------------------------------------------- pipeline


def test_a_run_reads_each_page_once_boxes_it_and_puts_it_live(places, names_file, monkeypatch):
    calls = []
    monkeypatch.setattr(scrub, "ocr_engine", fake_ocr(calls))
    cli(places, "run", str(names_file), "--jobs", "1")

    assert len(calls) == 7
    cache = places.ocr_file("tokA/p01")
    assert oct(cache.stat().st_mode & 0o777) == "0o600" and oct(places.work.stat().st_mode & 0o777) == "0o700"
    boxes = scrub.load_boxes(places)
    assert "Jane" not in places.boxes_file.read_text()  # positions only
    assert boxes["tokA/p01"]["flags"] == ["boxes", "edge"] and len(boxes["tokA/p01"]["boxes"]) == 1
    assert boxes["tokC/p02"]["flags"] == [] and boxes["tokC/p02"]["boxes"] == []  # a middle page with nothing found
    assert boxes["tokC/p03"]["flags"] == ["boxes", "edge"]

    live = places.live("tokA/p01")
    with Image.open(live) as im:
        assert im.size == (400, 300) and sum(im.getpixel((100, 50))) < 60  # covered
    with Image.open(places.live("tokA/p01", thumb=True)) as im:
        assert im.size == (80, 60)
    assert places.live("tokC/p02").read_bytes() == places.original("tokC/p02").read_bytes()
    status = json.loads(places.status_file.read_text())
    assert status["state"] == "done" and status["steps"]["live"]["covered"] == 6

    # Again: nothing is read again, and nothing live is rewritten.
    before = live.stat().st_mtime_ns
    cli(places, "run", str(names_file), "--jobs", "1")
    assert len(calls) == 7 and live.stat().st_mtime_ns == before
    assert json.loads(places.status_file.read_text())["steps"]["live"]["unchanged"] == 7


def test_a_reviewed_page_is_never_matched_again(places, names_file, monkeypatch, tmp_path):
    monkeypatch.setattr(scrub, "ocr_engine", fake_ocr([]))
    cli(places, "run", str(names_file), "--jobs", "1")
    boxes = scrub.load_boxes(places)
    boxes["tokA/p01"].update(boxes=[{"x": 0, "y": 0, "w": 0.5, "h": 0.5, "why": "hand"}], reviewed=True)
    scrub.save_boxes(places, boxes)
    other = tmp_path / "other.txt"
    other.write_text("Someone Else\n")
    cli(places, "run", str(other), "--jobs", "1")
    boxes = scrub.load_boxes(places)
    assert boxes["tokA/p01"]["boxes"] == [{"x": 0, "y": 0, "w": 0.5, "h": 0.5, "why": "hand"}]
    assert boxes["tokB/p01"]["boxes"] == []  # not reviewed, matched again against the new list


def test_the_keep_file_beside_the_names_list_is_used(places, names_file, monkeypatch):
    monkeypatch.setattr(scrub, "ocr_engine", fake_ocr([]))
    (names_file.parent / "scrub-keep.txt").write_text("jane\ndoe\n")
    cli(places, "run", str(names_file), "--jobs", "1", "--not-live")
    assert not any(e["boxes"] for e in scrub.load_boxes(places).values())
    assert places.live("tokA/p01").read_bytes() == places.original("tokA/p01").read_bytes()  # --not-live


def test_only_one_run_at_a_time(places, names_file):
    with scrub.run_lock(places):
        with pytest.raises(SystemExit, match="already going"):
            cli(places, "run", str(names_file), "--jobs", "1")


def test_a_run_without_the_names_list_stops_before_anything(places, tmp_path):
    with pytest.raises(SystemExit, match="missing or empty"):
        cli(places, "run", str(tmp_path / "nope.txt"))
    assert not places.originals.exists()


def test_removing_a_box_and_applying_again_uncovers_the_page(places):
    keys = places.pages()
    scrub.back_up(places, keys)
    boxes = {k: {"boxes": [], "reviewed": True} for k in keys}
    boxes["tokA/p01"]["boxes"] = [{"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5, "why": "hand"}]
    assert scrub.apply(places, boxes) == {"covered": 1, "as_handed_in": 6, "unchanged": 0, "missing_original": []}
    with Image.open(places.live("tokA/p01")) as im:
        assert sum(im.getpixel((200, 150))) < 60
    # A second backup does not take the covered page for the original.
    scrub.back_up(places, keys)
    with Image.open(places.original("tokA/p01")) as im:
        assert im.getpixel((200, 150)) == (255, 255, 255)
    boxes["tokA/p01"]["boxes"] = []
    assert scrub.apply(places, boxes)["as_handed_in"] == 1
    assert places.live("tokA/p01").read_bytes() == places.original("tokA/p01").read_bytes()


def test_restore_puts_every_original_back(places):
    keys = places.pages()
    scrub.back_up(places, keys)
    boxes = {k: {"boxes": [{"x": 0, "y": 0, "w": 1, "h": 1}], "reviewed": True} for k in keys}
    scrub.apply(places, boxes)
    scrub.save_boxes(places, boxes)
    assert scrub.restore(places) == 14
    assert all(places.live(k).read_bytes() == places.original(k).read_bytes() for k in keys)
    assert not any("applied" in e for e in scrub.load_boxes(places).values())


# ------------------------------------------------------------------ review


@pytest.fixture()
def server(places, names_file, monkeypatch):
    monkeypatch.setattr(scrub, "ocr_engine", fake_ocr([]))
    cli(places, "run", str(names_file), "--jobs", "1", "--not-live")
    httpd = scrub.http.server.ThreadingHTTPServer(("127.0.0.1", 0), scrub.review_handler(places))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def post(url, body):
    return json.loads(urllib.request.urlopen(urllib.request.Request(url, data=json.dumps(body).encode(), method="POST")).read())


def test_review_serves_only_known_pages(server, places):
    assert urllib.request.urlopen(server + "/img/tokA/p01").read() == places.original("tokA/p01").read_bytes()
    for bad in ("/img/../annotate.db", "/img/tokA/p09", "/img/tokA%2F..%2F..%2Fx/p01"):
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(server + bad)
    pages = json.loads(urllib.request.urlopen(server + "/api/pages").read())
    assert pages["tokA/p01"]["flags"] == ["boxes", "edge"] and "applied" not in pages["tokA/p01"]
    assert "<title>Scrub review</title>" in urllib.request.urlopen(server + "/").read().decode()


def test_a_save_on_the_review_page_goes_live_at_once(server, places):
    assert places.live("tokB/p02").read_bytes() == places.original("tokB/p02").read_bytes()
    post(server + "/api/page/tokB/p02", {"boxes": [{"x": -1, "y": 0.2, "w": 0.6, "h": 0.6, "why": "x"}], "reviewed": True})
    saved = scrub.load_boxes(places)["tokB/p02"]
    assert saved["boxes"] == [{"x": 0.0, "y": 0.2, "w": 0.6, "h": 0.6, "why": "hand"}] and saved["reviewed"]
    with Image.open(places.live("tokB/p02")) as im:
        assert sum(im.getpixel((100, 150))) < 60
    with pytest.raises(urllib.error.HTTPError):
        post(server + "/api/page/tokZ/p01", {"boxes": []})


def test_marking_a_screen_reviewed_puts_its_boxes_live(server, places):
    assert post(server + "/api/reviewed", {"keys": ["tokA/p01", "tokA/p02", "../x/p01", "tokZ/p01"]})["marked"] == 2
    boxes = scrub.load_boxes(places)
    assert boxes["tokA/p01"]["reviewed"] and boxes["tokA/p02"]["reviewed"] and not boxes["tokB/p01"]["reviewed"]
    assert places.live("tokA/p01").read_bytes() != places.original("tokA/p01").read_bytes()
    assert places.live("tokB/p01").read_bytes() == places.original("tokB/p01").read_bytes()


# -------------------------------------------------------------------- text


@pytest.fixture()
def projects(data_dir):
    """The synthetic projects study, with names written into its text parts."""
    from annotate import db, seed

    seed.projects()
    with db.db() as conn:
        first = conn.execute(
            "SELECT MIN(t.item_id) FROM item_text t JOIN item i ON i.id = t.item_id JOIN track k ON k.id = i.track_id"
            " JOIN dataset d ON d.id = k.dataset_id WHERE d.slug = 'projects-demo'").fetchone()[0]
        for part, text in (
            ("links", "https://github.com/maxfaker/maze-solver\nhttps://bit.ly/abc"),
            ("readme", "# Maze solver\nBy Max Faker and Priya Testname (pt9@vt.edu)\nUses Math.max; this will work.\nSee github.com/maxfaker"),
            ("files", "src/Maze.java\nnotes-maxfaker.txt"),
        ):
            conn.execute("INSERT OR REPLACE INTO item_text (item_id, part, text, n_words, ord, hidden) VALUES (?, ?, ?, 1, 0, 0)",
                         (first, part, text))
    return data_dir, first


def _everything_but_text(path):
    conn = sqlite3.connect(path)
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'item_text'")]
    return {t: sorted(map(repr, conn.execute(f"SELECT * FROM {t}"))) for t in tables}


def test_text_hides_links_masks_names_and_touches_nothing_else(projects, tmp_path):
    data, item = projects
    names = tmp_path / "names.txt"
    names.write_text("Max Faker, mfaker@vt.edu\nPriya Testname, pt9@vt.edu\n")
    before = _everything_but_text(data / "annotate.db")
    work = tmp_path / "work"
    text = lambda *a: scrub.main(["--data", str(data), "--dataset", "projects-demo", "--work", str(work), "text", *a])

    text(str(names), "--dry-run")
    conn = scrub.connect_db(data)
    part = lambda name: conn.execute("SELECT text, hidden FROM item_text WHERE item_id = ? AND part = ?", (item, name)).fetchone()
    assert "Max Faker" in part("readme")["text"]  # a dry run writes nothing

    text(str(names))
    assert part("readme")["text"].splitlines() == [
        "# Maze solver",
        "By [NAME] and [NAME] ([NAME])",
        "Uses Math.max; this will work.",  # lowercase words are not names
        "See github.com/[NAME]",
    ]
    assert part("links")["text"].split() == ["https://github.com/[NAME]/maze-solver", "https://bit.ly/[LINK]"]
    assert part("links")["hidden"] == 1
    assert "maxfaker" not in part("files")["text"]  # a repository owner, in any case
    assert conn.execute(
        "SELECT COUNT(*) FROM item_text t JOIN item i ON i.id = t.item_id JOIN track k ON k.id = i.track_id"
        " JOIN dataset d ON d.id = k.dataset_id WHERE d.slug = 'projects-demo' AND t.part = 'links' AND t.hidden = 0"
    ).fetchone()[0] == 0
    assert _everything_but_text(data / "annotate.db") == before
    assert list(work.glob("annotate-before-text-*.db"))

    # A keep-list run masks from the text as loaded, not from the last run.
    keep = tmp_path / "keep.txt"
    keep.write_text("testname\n")
    text(str(names), "--keep", str(keep))
    assert "[NAME] Testname" in part("readme")["text"]

    text("--restore")
    assert "Max Faker" in part("readme")["text"]
    assert "maxfaker" in part("links")["text"] and part("links")["hidden"] == 0


def test_only_first_and_last_slides_are_boxed_unless_told(places, names_file, monkeypatch):
    def engine(threads=None):
        return lambda path: {"v": scrub.OCR_VERSION, "size": [400, 300], "lines": [line("Team: Jane Doe", 20, 40)]}
    monkeypatch.setattr(scrub, "ocr_engine", engine)
    cli(places, "run", str(names_file), "--jobs", "1")
    boxes = scrub.load_boxes(places)
    assert boxes["tokC/p02"]["boxes"] == [] and "name" in boxes["tokC/p02"]["flags"]  # flagged for a look, not boxed
    assert places.live("tokC/p02").read_bytes() == places.original("tokC/p02").read_bytes()
    assert boxes["tokC/p01"]["boxes"] and boxes["tokC/p03"]["boxes"]
    cli(places, "run", str(names_file), "--jobs", "1", "--all-pages")
    assert scrub.load_boxes(places)["tokC/p02"]["boxes"]


def test_a_middle_slide_about_the_team_is_flagged_but_not_boxed(places, names_file, monkeypatch):
    def engine(threads=None):
        def read(path):
            text = "Meet the team: Jane Doe" if "tokC" in str(path) and path.name == "p02.jpg" else "Results"
            return {"v": scrub.OCR_VERSION, "size": [400, 300], "lines": [line(text, 20, 40)]}
        return read
    monkeypatch.setattr(scrub, "ocr_engine", engine)
    cli(places, "run", str(names_file), "--jobs", "1")
    entry = scrub.load_boxes(places)["tokC/p02"]
    assert entry["boxes"] == [] and entry["flags"] == ["team", "name"]
    assert places.live("tokC/p02").read_bytes() == places.original("tokC/p02").read_bytes()


def test_a_middle_slide_with_almost_no_text_is_flagged_as_a_picture():
    assert scrub.middle_signals({"lines": [line("Fig 1", 0, 0)]}, None) == ["picture"]
    assert scrub.middle_signals({"lines": [line("A queue holds the frontier of the search", 0, 0)]}, None) == []
