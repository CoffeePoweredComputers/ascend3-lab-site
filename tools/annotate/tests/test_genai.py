"""The genai study: the importer, consent, and how a card with chats is shown."""

import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from annotate import db, import_genai, repo, seed
from tests.conftest import LEAD


def _write(root, d, submissions, conversations, statements):
    where = root / f"d{d}"
    (where / "statements").mkdir(parents=True)
    (where / "submissions.json").write_text(json.dumps(submissions))
    (where / "conversations.json").write_text(json.dumps(conversations))
    for pid, text in statements.items():
        (where / "statements" / f"{pid}.txt").write_text(text)


@pytest.fixture()
def folder(tmp_path):
    """Two deliverables, three students; P003 did not consent."""
    root = tmp_path / "broad"
    sub = lambda pid, used, tools: {"pid": pid, "llm_usage": used, "tools": [{"tool": t, "model": ""} for t in tools],
                                    "ai_statement": {"says_used_ai": used, "tools_named": [], "statement_file": f"statements/{pid}.txt"}}
    chat = {"pid": "P001", "n": 1, "platform": "ChatGPT", "model": "gpt-6", "status": "complete", "problem": "", "title": "Help",
            "source": {"kind": "shared_link", "url": "[LINK]"}, "log_file": "x", "turns": [
                {"n": 1, "role": "user", "text": "why does `a != b` fail"}, {"n": 2, "role": "assistant", "text": "<script>x</script> Use `equals`."}]}
    _write(root, 1, [sub("P001", "Yes", ["ChatGPT", "ChatGPT"]), sub("P002", "No", []), sub("P003", "Yes", [])],
           [chat, {**chat, "pid": "P003"}], {"P001": "I used it.", "P002": "No AI.", "P003": "Secret."})
    _write(root, 2, [sub("P001", "Yes", [])], [], {"P001": "Used it, no log."})
    for d in (3, 4, 5):
        (root / f"d{d}").mkdir()
        (root / f"d{d}" / "submissions.json").write_text("[]")
        (root / f"d{d}" / "conversations.json").write_text("[]")
    (tmp_path / "consent.csv").write_text("pid,consent\nP001,yes\nP002,yes\nP003,no\n")
    return root


def test_only_consenting_students_are_loaded(folder, data_dir):
    report = import_genai.run(folder, folder.parent / "consent.csv", "g", "G", None)
    assert report["items"] == 3 and report["students"] == 2
    assert report["skipped: not consenting"] == 1
    assert report["skipped: chats of students not loaded"] == 1
    with db.db() as conn:
        texts = " ".join(r["text"] for r in conn.execute("SELECT text FROM item_text"))
        hashes = {r["hash"] for r in conn.execute("SELECT hash FROM source")}
    assert "Secret." not in texts and hashes == {"P001", "P002"}
    assert "[LINK]" not in texts and "log_file" not in texts  # raw link fields are not copied


def test_tools_named_once_and_kinds_of_card(folder, data_dir):
    records, _ = import_genai.scan(folder, {"P001", "P002"})
    assert records[0]["tools"] == "ChatGPT"
    assert sorted(import_genai.kind_of(r) for r in records) == ["AI, no chat", "chats read", "no AI"]


def test_a_card_shows_chats_escaped_and_without_ligature_tricks(data_dir):
    seed.run()
    seed.genai()
    client = TestClient(__import__("annotate.main", fromlist=["app"]).app, follow_redirects=False)
    with db.db() as conn:
        track = conn.execute("SELECT t.id FROM track t JOIN dataset d ON d.id = t.dataset_id WHERE d.slug = 'genai-demo'").fetchone()["id"]
        tokens = [r["token"] for r in conn.execute("SELECT token FROM item WHERE track_id = ?", (track,))]
    pages = [client.get(f"/t/{track}/triage/{t}", headers=LEAD) for t in tokens]
    assert all(p.status_code == 200 for p in pages)
    html = "".join(p.text for p in pages)
    assert "turn turn--student" in html and "could not be read" in html and ">incomplete<" in html
    assert "No chat handed in." in html and "did not report using AI" in html
    assert "&lt;b&gt;Keep it small" in html and "<b>Keep it small" not in html
    assert 'name="jot_chats"' in html and 'name="jot_reflection"' in html


def test_a_card_head_carries_the_deliverable_and_back_and_next(data_dir):
    seed.run()
    seed.genai()
    client = TestClient(__import__("annotate.main", fromlist=["app"]).app, follow_redirects=False)
    with db.db() as conn:
        track = conn.execute("SELECT t.id FROM track t JOIN dataset d ON d.id = t.dataset_id WHERE d.slug = 'genai-demo'").fetchone()["id"]
        token = conn.execute("SELECT i.token FROM item i JOIN source s ON s.id = i.source_id WHERE i.track_id = ? AND s.homework LIKE 'D4 %'", (track,)).fetchone()["token"]
    html = client.get(f"/t/{track}/triage/{token}", headers=LEAD).text
    head = html.split('<header class="deck__head">', 1)[1].split("</header>", 1)[0]
    # "D4 Second prototype…" is split into its number and its stage, kept together on a line.
    assert '<span class="deck__num">D4</span>&nbsp;Second prototype' in head
    assert 'class="deck__nav"' in head and 'data-key="ArrowRight"' in head
    # Back and Next are only in the head now, not also in the buttons column.
    assert html.count('class="deck__nav"') == 1


def test_the_stylesheet_has_no_data_uris(data_dir):
    """The CSP is default-src 'self': a data: image in the CSS is blocked and logs an error."""
    client = TestClient(__import__("annotate.main", fromlist=["app"]).app, follow_redirects=False)
    css = client.get("/static/app.css").text
    assert "url(\"data:" not in css and "url('data:" not in css and "url(data:" not in css
    assert client.get("/static/topo.svg").status_code == 200


def test_chats_popout_follows_the_card_rules(data_dir):
    from tests.conftest import OUTSIDER
    seed.run()
    seed.genai()
    client = TestClient(__import__("annotate.main", fromlist=["app"]).app, follow_redirects=False)
    with db.db() as conn:
        genai = conn.execute("SELECT t.id FROM track t JOIN dataset d ON d.id = t.dataset_id WHERE d.slug = 'genai-demo'").fetchone()["id"]
        other = conn.execute("SELECT t.id FROM track t JOIN dataset d ON d.id = t.dataset_id WHERE d.slug = 'demo'").fetchone()["id"]
        token = conn.execute("SELECT i.token FROM item i JOIN item_text t ON t.item_id = i.id WHERE i.track_id = ? AND t.part = 'chats'", (genai,)).fetchone()["token"]
        other_token = conn.execute("SELECT token FROM item WHERE track_id = ?", (other,)).fetchone()["token"]
    page = client.get(f"/t/{genai}/chats/{token}", headers=LEAD)
    assert page.status_code == 200 and "turn turn--" in page.text and "data-popout" in page.text
    assert client.get(f"/t/{genai}/chats/{token}", headers=OUTSIDER).status_code == 403
    assert client.get(f"/t/{other}/chats/{other_token}", headers=LEAD).status_code == 404
    assert client.get(f"/t/{genai}/chats/{other_token}", headers=LEAD).status_code == 404


# The reading sample (--read): synthetic cards only.

KINDS = ("chats read", "chats not all read", "AI, no chat", "no AI")


@pytest.fixture()
def cohort(tmp_path):
    """30 students and 5 deliverables, every student on every one: 150 cards,
    each kind of card in every deliverable."""
    root = tmp_path / "cohort"
    pids = [f"P{n:03d}" for n in range(1, 31)]
    for d in range(1, 6):
        submissions, conversations = [], []
        for n, pid in enumerate(pids):
            kind = KINDS[(n + d) % 4]
            used = "No" if kind == "no AI" else "Yes"
            submissions.append({"pid": pid, "llm_usage": used, "tools": [],
                                "ai_statement": {"says_used_ai": used, "tools_named": [], "statement_file": f"statements/{pid}.txt"}})
            if kind.startswith("chats"):
                conversations.append({"pid": pid, "n": 1, "platform": "ChatGPT", "model": "", "title": f"Chat {d}",
                                      "status": "complete" if kind == "chats read" else "incomplete", "problem": "",
                                      "turns": [{"n": 1, "role": "user", "text": f"question {pid} {d}"}]})
        _write(root, d, submissions, conversations, {pid: f"Reflection of {pid} on D{d}." for pid in pids})
    (tmp_path / "cohort.csv").write_text("pid,consent\n" + "".join(f"{p},yes\n" for p in pids))
    return root


def _load(cohort, **kw):
    return import_genai.run(cohort, cohort.parent / "cohort.csv", "g", "G", None, **kw)


def _cards() -> list:
    """Every loaded card: its student, deliverable, kind and whether it is only coded."""
    with db.db() as conn:
        return conn.execute(
            "SELECT i.id, s.hash AS pid, s.homework, x.text AS kind, x.hidden, i.coding_only FROM item i"
            " JOIN source s ON s.id = i.source_id JOIN item_text x ON x.item_id = i.id AND x.part = 'kind'"
        ).fetchall()


def _read() -> set:
    return {(c["pid"], c["homework"]) for c in _cards() if not c["coding_only"]}


def test_read_marks_a_sample_over_kinds_and_deliverables_one_card_a_student(cohort, data_dir):
    report = _load(cohort, n_read=20)
    assert report["read by everyone"] == "20 of 150" and report["read: students"] == "20 of 30"
    assert report["read: no AI"] == "5 of 37" and report["read: D3 First prototype"] == "4 of 30"
    assert report["new_coding_only"] == 130
    read = [c for c in _cards() if not c["coding_only"]]
    assert len(_cards()) == 150 and len(read) == 20
    # One card from each of the 20 kinds-by-deliverables, no student twice.
    assert len({(c["kind"], c["homework"]) for c in read}) == 20
    assert len({c["pid"] for c in read}) == 20


def test_the_same_seed_gives_the_same_sample_and_a_larger_one_keeps_it(cohort):
    records, _ = import_genai.scan(cohort, {f"P{n:03d}" for n in range(1, 31)})
    key = lambda rs: [(r["pid"], r["homework"]) for r in rs]
    twenty = key(import_genai.sample(records, 20, 1, one_each=True))
    assert twenty == key(import_genai.sample(records, 20, 1, one_each=True))
    assert twenty != key(import_genai.sample(records, 20, 2, one_each=True))
    for n in (30, 60, 150):
        larger = key(import_genai.sample(records, n, 1, one_each=True))
        assert larger[:20] == twenty and len(set(larger)) == n
    # Past one card a student, the rest are taken as they come.
    assert len({pid for pid, _ in key(import_genai.sample(records, 60, 1, one_each=True))}) == 30
    # Without one_each a student can come up twice; the default is unchanged.
    plain = key(import_genai.sample(records, 40, 1))
    assert plain[:20] == key(import_genai.sample(records, 20, 1))


def test_without_read_every_card_is_read(cohort, data_dir):
    report = _load(cohort)
    assert "read by everyone" not in report and report["new_coding_only"] == 0
    assert len(_read()) == 150
    # Loading again with --read 0 leaves every card as it was.
    assert _load(cohort)["items_kept"] == 150 and len(_read()) == 150


def test_the_sample_can_grow_but_not_lose_a_card_someone_read(cohort, data_dir):
    _load(cohort, n_read=20)
    twenty = _read()
    report = _load(cohort, n_read=30)
    assert report["items_re_marked"] == 10 and report["items_kept"] == 150
    thirty = _read()
    assert twenty < thirty and len(thirty) == 30
    # The same command again changes nothing.
    assert _load(cohort, n_read=30)["items_re_marked"] == 0 and _read() == thirty

    late = next(c["id"] for c in _cards() if (c["pid"], c["homework"]) in thirty - twenty)
    with db.db() as conn:
        track = conn.execute("SELECT id FROM track").fetchone()["id"]
        reader = conn.execute(
            "INSERT INTO roster (track_id, email, coder_code, role) VALUES (?, 'r@example.edu', 'C1', 'coder')", (track,)
        ).lastrowid
        conn.execute("INSERT INTO seen (item_id, roster_id, at) VALUES (?, ?, 'now')", (late, reader))
    # A card someone has been past cannot leave the reading, dry run or not.
    for dry in (True, False):
        with pytest.raises(repo.Refused):
            _load(cohort, n_read=20, dry_run=dry)
    assert _read() == thirty
    assert import_genai.main([str(cohort), "--consent", str(cohort.parent / "cohort.csv"), "--dataset", "g", "--read", "20"]) == 1

    with db.db() as conn:
        conn.execute("INSERT INTO stage_done (track_id, stage, done_by, done_at) VALUES (?, 1, 'test', 'now')", (track,))
    # Once the reading is finished it cannot change at all, though the same command still runs.
    with pytest.raises(repo.Refused):
        _load(cohort, n_read=40)
    assert _load(cohort, n_read=30)["items_re_marked"] == 0 and _read() == thirty


def test_a_card_loaded_late_is_only_coded_and_none_after_the_final_pass_is_dealt(cohort, data_dir):
    _load(cohort, n_sample=100)
    with db.db() as conn:
        track = conn.execute("SELECT id FROM track").fetchone()["id"]
        conn.execute("INSERT INTO stage_done (track_id, stage, done_by, done_at) VALUES (?, 1, 'test', 'now')", (track,))
    report = _load(cohort, n_sample=120)
    assert report["items_new"] == 20 and report["new_coding_only"] == 20 and len(_read()) == 100
    with db.db() as conn:
        conn.execute("INSERT INTO batch (track_id, kind, round_no, title, created_by, created_at)"
                     " VALUES (?, 'production', 1, 'Final', 'test', 'now')", (track,))
    with pytest.raises(repo.Refused):
        _load(cohort)
    assert _load(cohort, n_sample=120)["items_kept"] == 120  # nothing new: still fine


def test_the_kind_is_stored_hidden_and_the_export_says_which_cards_were_read(cohort, data_dir):
    from annotate import export

    _load(cohort, n_read=20)
    cards = _cards()
    assert all(c["hidden"] == 1 and c["kind"] in KINDS for c in cards)
    with db.db() as conn:
        dataset = conn.execute("SELECT id FROM dataset WHERE slug = 'g'").fetchone()["id"]
        items = list(csv.DictReader(io.StringIO(export.table(conn, "items.csv", dataset))))
        texts = list(csv.DictReader(io.StringIO(export.table(conn, "texts.csv", dataset))))
    assert len(items) == 150 and sum(r["coding_only"] == "0" for r in items) == 20
    assert sum(r["part"] == "kind" and r["hidden"] == "1" for r in texts) == 150
