"""The round pathway (Study.rounds), on a survey study: the deal, round 1's
read and jot and its codebook meeting, then rounds 2 to 4 coded blind,
reconciled and revised. Every value here is invented."""

import csv
import io

import pytest
from conftest import CODER1, CODER2, LEAD, OUTSIDER
from helpers import track_id

from annotate import db, export, import_table, repo, rounds, seed, stages, studies

PEOPLE = {"lead@example.edu": LEAD, "coder1@example.edu": CODER1, "coder2@example.edu": CODER2}
ANSWERS = [f"Invented answer number {n} about deadlines and teammates." for n in range(1, 11)]  # 10: 3/3/2/2


def post(client, path, headers, **data) -> str:
    response = client.post(path, headers=headers, data=data)
    assert response.status_code == 303, (path, response.status_code, response.text[:300])
    return response.headers["location"]


def ok(location: str) -> str:
    assert "error=" not in location, location
    return location


@pytest.fixture()
def study(client, tmp_path):
    path = tmp_path / "q.csv"
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["pid", "question", "chose", "answer"])
        writer.writerows([f"Z{n:02d}", "An invented question?", "", a] for n, a in enumerate(ANSWERS, start=1))
    import_table.run(path, "rounds-test", "Invented question", "survey", "T1", "lead@example.edu", series="Invented")
    track = track_id("rounds-test")
    with db.db() as conn:
        for email, role in seed.PEOPLE:
            repo.add_roster(conn, track, email, role)
    return track


def lock(client, track):
    for headers in PEOPLE.values():
        post(client, f"/t/{track}/start", headers)
    ok(post(client, f"/t/{track}/stage/0/done", LEAD, done="1"))


def cards(track, k):
    with db.db() as conn:
        return rounds.round_items(conn, track, k)


def read_round_one(client, track):
    for headers in PEOPLE.values():
        for item in cards(track, 1):
            ok(post(client, f"/t/{track}/triage/{item['token']}", headers, jot=f"jot by {headers['X-Tool-User'][:6]} on {item['token'][:4]}"))
    ok(post(client, f"/t/{track}/stage/1/done", LEAD, done="1"))


def meet(client, track):
    """Start the meeting, make two codes on the first card, tick on the rest, publish."""
    assert client.get(f"/t/{track}/meeting", headers=LEAD).status_code == 200
    first, *rest = cards(track, 1)
    ok(post(client, f"/t/{track}/meeting/{first['token']}", LEAD, new_name="Deadlines", new_definition="Time ran out.", action="add"))
    ok(post(client, f"/t/{track}/meeting/{first['token']}", LEAD, code="deadlines", new_name="Teammates", new_definition="People got in the way."))
    for item in rest:
        ok(post(client, f"/t/{track}/meeting/{item['token']}", LEAD, code="teammates"))
    ok(post(client, f"/t/{track}/meeting/publish", LEAD))


def code_round(client, track, k, picks):
    """Everyone codes round k: picks(email, n) -> list of code keys for card n."""
    with db.db() as conn:
        deck = rounds.round_deck(conn, track, k)
        people = {r["email"]: r["id"] for r in repo.roster(conn, track, active_only=True)}
        mine = {e: repo.my_assignments(conn, deck["id"], rid) for e, rid in people.items()}
    for email, headers in PEOPLE.items():
        for n, a in enumerate(mine[email]):
            client.post(f"/b/{deck['id']}/code/{a['token']}", headers=headers,
                        data={"jot": f"{email[:6]} sees {n}", "dim-codes": picks(email, n)})
        ok(post(client, f"/b/{deck['id']}/submit", headers))
    return deck["id"]


def to_round(client, track, k):
    """Walk the study until round k has been dealt."""
    lock(client, track)
    read_round_one(client, track)
    meet(client, track)
    for r in range(2, k + 1):
        ok(post(client, f"/t/{track}/round/{r}/deal", LEAD))
        if r < k:
            code_round(client, track, r, lambda e, n: ["teammates"])
            ok(post(client, f"/b/{deck_id(track, r)}/close", LEAD))
            ok(post(client, f"/t/{track}/round/{r}/revise/publish", LEAD))


def deck_id(track, k):
    with db.db() as conn:
        return rounds.round_deck(conn, track, k)["id"]


# ---------------------------------------------------------------------- the deal


def test_the_trail_has_the_rounds(client, study):
    study_def = studies.get("survey")
    assert study_def.rounds == 4 and study_def.no_stages == (2, 3, 5, 6)
    walk = stages.trail(study_def)
    assert [s[0] for s in walk] == [0, 1, 4, 9, 10, 11, 7, 8]
    page = client.get(f"/t/{study}/stage/0", headers=LEAD).text
    assert page.count('class="wp ') == 8
    for title in ("Round 1: read and jot", "Round 1: codebook", "Round 2", "Round 3", "Round 4"):
        assert f'<span class="wp__title">{title}</span>' in page
    for path in ("questions", "open", "calibration", "production"):
        assert client.get(f"/t/{study}/{path}", headers=LEAD).status_code == 404


def test_sizes():
    assert rounds.sizes(89, 4) == [23, 22, 22, 22]
    assert rounds.sizes(10, 4) == [3, 3, 2, 2]
    assert rounds.sizes(3, 4) == [1, 1, 1, 0]


def test_the_deal_is_four_random_quarters_made_once(client, study):
    with db.db() as conn:
        assert not rounds.dealt(conn, study)
    lock(client, study)
    with db.db() as conn:
        rows = conn.execute("SELECT id, round, coding_only FROM item WHERE track_id = ? ORDER BY id", (study,)).fetchall()
        assert sorted(sum(1 for r in rows if r["round"] == k) for k in (1, 2, 3, 4)) == [2, 2, 3, 3]
        assert [len(rounds.round_items(conn, study, k)) for k in (1, 2, 3, 4)] == [3, 3, 2, 2]
        assert all(r["coding_only"] == int(r["round"] > 1) for r in rows)
        before = {r["id"]: r["round"] for r in rows}
        assert not rounds.deal(conn, study)  # once
    client.get(f"/t/{study}/stage/0", headers=LEAD)
    with db.db() as conn:
        assert {r["id"]: r["round"] for r in conn.execute("SELECT id, round FROM item WHERE track_id = ?", (study,))} == before


def test_excluding_an_answer_makes_its_round_smaller(client, study):
    lock(client, study)
    victim = cards(study, 2)[0]
    with db.db() as conn:
        conn.execute("UPDATE item_state SET status = 'excluded' WHERE item_id = ?", (victim["id"],))
        assert [len(rounds.round_items(conn, study, k)) for k in (1, 2, 3, 4)] == [3, 2, 2, 2]
        assert conn.execute("SELECT round FROM item WHERE id = ?", (victim["id"],)).fetchone()["round"] == 2


def test_a_live_study_locked_with_nothing_done_is_dealt_on_its_first_visit(client, study):
    """The state of the studies that were live before this: team locked,
    stage 0 done, nobody has read, nothing dealt."""
    for email in PEOPLE:
        with db.db() as conn:
            repo.start(conn, conn.execute("SELECT dataset_id FROM track WHERE id = ?", (study,)).fetchone()[0], email)
    with db.db() as conn:
        conn.execute("INSERT INTO stage_done (track_id, stage, done_by, done_at) VALUES (?, 0, 'test', '2026-01-01')", (study,))
        assert not rounds.dealt(conn, study)
    page = client.get(f"/t/{study}/triage", headers=CODER1)
    assert page.status_code in (200, 303)
    with db.db() as conn:
        assert rounds.dealt(conn, study)
    # And round 1 reads as usual from there.
    first = cards(study, 1)[0]
    ok(post(client, f"/t/{study}/triage/{first['token']}", CODER1, jot="a first jot"))


def test_the_live_studies_are_dealt_at_startup(client, study):
    for email in PEOPLE:
        with db.db() as conn:
            repo.start(conn, conn.execute("SELECT dataset_id FROM track WHERE id = ?", (study,)).fetchone()[0], email)
    with db.db() as conn:
        conn.execute("INSERT INTO stage_done (track_id, stage, done_by, done_at) VALUES (?, 0, 'test', '2026-01-01')", (study,))
    from fastapi.testclient import TestClient

    from annotate.main import app

    with TestClient(app):  # runs the lifespan
        pass
    with db.db() as conn:
        assert rounds.dealt(conn, study)


def test_no_new_answer_joins_after_the_deal(client, study, tmp_path):
    lock(client, study)
    path = tmp_path / "more.csv"
    with open(path, "w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows([["pid", "question", "chose", "answer"], ["Z99", "An invented question?", "", "A late answer."]])
    with pytest.raises(ValueError):
        import_table.run(path, "rounds-test", "Invented question", "survey", "T1", "lead@example.edu", series="Invented")


# ------------------------------------------------------------------- round 1


def test_round_one_reads_only_the_first_quarter_and_jots_stay_private(client, study):
    lock(client, study)
    first = {i["token"] for i in cards(study, 1)}
    later = cards(study, 2)[0]
    assert client.get(f"/t/{study}/triage/{later['token']}", headers=CODER1).status_code in (403, 404, 303)
    token = sorted(first)[0]
    ok(post(client, f"/t/{study}/triage/{token}", CODER1, jot="Only mine for now"))
    assert "Only mine for now" not in client.get(f"/t/{study}/triage/{token}", headers=CODER2).text
    assert "Only mine for now" not in client.get(f"/t/{study}/meeting", headers=LEAD).text
    assert "error=" in client.get(f"/t/{study}/meeting/{token}", headers=LEAD).headers["location"]  # stage 4 not open yet


def test_the_meeting_writes_v1_with_the_round_one_answers(client, study):
    lock(client, study)
    read_round_one(client, study)
    one = cards(study, 1)
    # A coder can watch but not record.
    assert client.get(f"/t/{study}/meeting", headers=CODER1).status_code == 200
    with db.db() as conn:
        assert not rounds.meeting(conn, study)  # the lead starts it
    client.get(f"/t/{study}/meeting", headers=LEAD)
    page = client.get(f"/t/{study}/meeting/{one[0]['token']}", headers=CODER1).text
    assert "jot by coder1" in page and "jot by coder2" in page and "jot by lead@e" in page
    assert client.post(f"/t/{study}/meeting/{one[0]['token']}", headers=CODER1, data={"new_name": "X", "new_definition": "Y"}).status_code == 403

    ok(post(client, f"/t/{study}/meeting/{one[0]['token']}", LEAD, new_name="Deadlines", new_definition="Time ran out.", action="add"))
    with db.db() as conn:
        code = repo.version_tree(conn, rounds.meeting(conn, study)["version_id"])[0]["codes"][0]
        assert code["key"] == "deadlines" and "Invented answer" in code["example"]
    # Record the first card, then stop: the meeting resumes at the next one.
    after = ok(post(client, f"/t/{study}/meeting/{one[0]['token']}", LEAD, code="deadlines"))
    assert after.endswith(f"/meeting/{one[1]['token']}?ok=Recorded.")
    assert f"/meeting/{one[1]['token']}" in client.get(f"/t/{study}/meeting", headers=LEAD).text
    # "None of these" is a record too.
    ok(post(client, f"/t/{study}/meeting/{one[1]['token']}", LEAD))
    assert "error=" in post(client, f"/t/{study}/meeting/publish", LEAD)  # one card left
    ok(post(client, f"/t/{study}/meeting/{one[2]['token']}", LEAD, code="deadlines"))
    # A rename shows on the cards already ticked.
    ok(post(client, f"/t/{study}/meeting/reword", LEAD, key="deadlines", label="Running out of time", definition="Time ran out before the work did."))
    assert "Running out of time" in client.get(f"/t/{study}/meeting/{one[0]['token']}", headers=LEAD).text
    ok(post(client, f"/t/{study}/meeting/publish", LEAD))
    with db.db() as conn:
        v1 = repo.latest_published(conn, study)
        assert v1["n"] == 1 and 4 in repo.stage_marks(conn, study)
        result = rounds.agreed(conn, study)["items"]
        assert {i: (codes, source, k) for i, (codes, source, k) in result.items()} == {
            one[0]["id"]: ({("codes", "deadlines")}, "meeting", 1),
            one[1]["id"]: (set(), "meeting", 1),
            one[2]["id"]: ({("codes", "deadlines")}, "meeting", 1),
        }
    assert "Published as codebook v1" in client.get(f"/t/{study}/meeting", headers=CODER2).text
    # The generic draft editor is not this pathway's.
    assert "error=" in post(client, f"/t/{study}/codebook/draft/new", LEAD)


def test_round_two_waits_for_v1(client, study):
    lock(client, study)
    read_round_one(client, study)
    assert client.post(f"/t/{study}/round/2/deal", headers=LEAD).headers["location"].count("error=") == 1
    with db.db() as conn:
        assert not rounds.round_deck(conn, study, 2)


# --------------------------------------------------------------- rounds 2 to 4


def test_a_round_card_takes_a_jot_and_codes_blind(client, study):
    to_round(client, study, 2)
    bid = deck_id(study, 2)
    with db.db() as conn:
        deck = repo.batch(conn, bid)
        assert deck["version_n"] == 1 and deck["kind"] == "round"
        lead_id = conn.execute("SELECT id FROM roster WHERE track_id = ? AND email = 'lead@example.edu'", (study,)).fetchone()["id"]
        token = repo.my_assignments(conn, bid, lead_id)[0]["token"]
    page = client.get(f"/b/{bid}/code/{token}", headers=CODER1).text
    assert 'name="jot"' in page and 'name="dim-codes"' in page and "Save and forward" in page
    # A jot is required with the codes.
    assert "error=" in post(client, f"/b/{bid}/code/{token}", CODER1, **{"dim-codes": "deadlines"})
    ok(post(client, f"/b/{bid}/code/{token}", CODER1, jot="A secret jot", **{"dim-codes": "deadlines"}))
    for headers in (LEAD, CODER2):
        assert "A secret jot" not in client.get(f"/b/{bid}/code/{token}", headers=headers).text
        assert "A secret jot" not in client.get(f"/t/{study}/round/2", headers=headers).text
    assert client.get(f"/t/{study}/round/2/reconcile/{token}", headers=LEAD).status_code == 403
    assert client.get(f"/b/{bid}/review", headers=LEAD).status_code == 403
    assert "A secret jot" not in client.get(f"/t/{study}/memos", headers=LEAD).text


def test_closing_freezes_agreement_and_reconcile_shows_only_the_splits(client, study):
    to_round(client, study, 2)
    # Coder 2 differs on the first card only.
    bid = code_round(client, study, 2, lambda e, n: ["deadlines"] if e.startswith("coder2") and n == 0 else ["teammates"])
    ok(post(client, f"/b/{bid}/close", LEAD))
    with db.db() as conn:
        deck = rounds.round_deck(conn, study, 2)
        split = rounds.splits(conn, deck)
        assert len(split) == 1 and split[0]["split"] == {"codes/deadlines", "codes/teammates"} and split[0]["both"] == set()
        frozen = conn.execute("SELECT COUNT(*) FROM agreement WHERE batch_id = ?", (bid,)).fetchone()[0]
        assert frozen
        assert rounds.step(conn, study, 2) == "reconcile"
    token = split[0]["item"]["token"]
    page = client.get(f"/t/{study}/round/2/reconcile/{token}", headers=CODER1).text
    assert "coder2 sees 0" in page and "Record and forward" not in page
    alike = next(i for i in cards(study, 2) if i["token"] != token)
    assert client.get(f"/t/{study}/round/2/reconcile/{alike['token']}", headers=LEAD).status_code == 404
    assert client.post(f"/t/{study}/round/2/reconcile/{token}", headers=CODER1, data={}).status_code == 403
    assert "error=" in post(client, f"/t/{study}/round/2/reconcile/{token}", LEAD, **{"split-codes/deadlines": "on"})  # one unsaid
    ok(post(client, f"/t/{study}/round/2/reconcile/{token}", LEAD, why="Both are named.", **{"split-codes/deadlines": "on", "split-codes/teammates": "on"}))
    with db.db() as conn:
        assert rounds.step(conn, study, 2) == "revise"
        codes, source, k = rounds.agreed(conn, study)["items"][split[0]["item"]["id"]]
        assert codes == {("codes", "deadlines"), ("codes", "teammates")} and source == "consensus" and k == 2
        assert rounds.splits(conn, deck)[0]["why"] == "Both are named."
        assert rounds.agreed(conn, study)["items"][alike["id"]][1] == "agreed"


def test_revise_is_forward_only(client, study):
    to_round(client, study, 2)
    bid = code_round(client, study, 2, lambda e, n: ["deadlines", "teammates"] if n == 0 else ["teammates"])
    ok(post(client, f"/b/{bid}/close", LEAD))
    assert client.get(f"/t/{study}/round/2/revise", headers=LEAD).status_code == 200
    base = f"/t/{study}/round/2/revise"
    ok(post(client, f"{base}/add", LEAD, label="Tools", definition="Tools got in the way."))
    ok(post(client, f"{base}/add", LEAD, label="Scope", definition="Too big."))
    ok(post(client, f"{base}/edit", LEAD, key="deadlines", label="Time", definition="Time ran out."))
    ok(post(client, f"{base}/merge", LEAD, **{"from": "teammates", "into": "deadlines"}))
    assert client.post(f"{base}/add", headers=CODER1, data={"label": "Nope", "definition": "No."}).status_code == 403
    with db.db() as conn:
        before = conn.execute("SELECT COUNT(*) FROM assignment WHERE batch_id = ?", (bid,)).fetchone()[0]
    ok(post(client, f"{base}/publish", LEAD))
    with db.db() as conn:
        v2 = repo.latest_published(conn, study)
        assert v2["n"] == 2 and "merged Teammates into Time" in v2["note"] and "added Tools" in v2["note"]
        assert 9 in repo.stage_marks(conn, study)
        # Nothing went back into any deck.
        assert conn.execute("SELECT COUNT(*) FROM assignment WHERE batch_id = ?", (bid,)).fetchone()[0] == before
        result = rounds.agreed(conn, study)["items"]
        # Every answer that carried Teammates now carries the merged code.
        assert all(("codes", "teammates") not in codes for codes, _, _ in result.values())
        r1_first = rounds.round_items(conn, study, 1)[0]["id"]
        assert result[r1_first][0] == {("codes", "deadlines")}
        first = rounds.since(conn, study)
        assert first[("codes", "deadlines")] == 1 and first[("codes", "tools")] == 3
        # Round 3 is pinned to v2.
    ok(post(client, f"/t/{study}/round/3/deal", LEAD))
    with db.db() as conn:
        assert rounds.round_deck(conn, study, 3)["version_n"] == 2
    page = client.get(f"/t/{study}/round/2/revise", headers=LEAD).text
    assert "Published" in page


def test_drop_takes_a_code_off_the_answers_carrying_it(client, study):
    to_round(client, study, 2)
    bid = code_round(client, study, 2, lambda e, n: ["teammates"])
    ok(post(client, f"/b/{bid}/close", LEAD))
    ok(post(client, f"/t/{study}/round/2/revise/drop", LEAD, key="teammates"))
    ok(post(client, f"/t/{study}/round/2/revise/publish", LEAD))
    with db.db() as conn:
        result = rounds.agreed(conn, study)["items"]
        assert all(("codes", "teammates") not in codes for codes, _, _ in result.values())
        # The blind codes as they were ticked are kept.
        assert conn.execute(
            "SELECT COUNT(*) FROM annotation an JOIN code c ON c.id = an.code_id WHERE c.key = 'teammates'"
        ).fetchone()[0] > 0
        assert "dropped Teammates" in repo.latest_published(conn, study)["note"]


def test_round_three_cannot_be_dealt_before_the_revision_is_published(client, study):
    to_round(client, study, 2)
    bid = code_round(client, study, 2, lambda e, n: ["teammates"])
    ok(post(client, f"/b/{bid}/close", LEAD))
    assert "error=" in post(client, f"/t/{study}/round/3/deal", LEAD)


def test_the_final_revision_after_round_four_and_themes(client, study):
    to_round(client, study, 4)
    bid = code_round(client, study, 4, lambda e, n: ["teammates"])
    ok(post(client, f"/b/{bid}/close", LEAD))
    assert "Final revision" in client.get(f"/t/{study}/round/4/revise", headers=LEAD).text
    assert "error=" in post(client, f"/t/{study}/round/4/revise/add", LEAD, label="Late", definition="Too late to use.")
    ok(post(client, f"/t/{study}/round/4/revise/edit", LEAD, key="teammates", label="Team", definition="People."))
    assert "final%20codebook" in post(client, f"/t/{study}/round/4/revise/publish", LEAD)
    with db.db() as conn:
        assert {9, 10, 11} <= repo.stage_marks(conn, study) and repo.is_open(conn, study, 7)
        assert repo.latest_published(conn, study)["n"] == 4
        tm = rounds.topic_map(conn, study)
    team = next(c for c in tm["codes"] if c["key"] == "teammates")
    assert team["label"] == "Team" and team["n"] == 3 + 3 + 2 + 2 and tm["total"] == 10
    page = client.get(f"/t/{study}/themes", headers=LEAD).text
    assert "Team" in page and "since Round" not in page
    # The team writes the themes; the model is not asked.
    ok(post(client, f"/t/{study}/themes/save", CODER1, name="People", statement="Teammates come up most."))
    assert client.post(f"/t/{study}/themes/propose", headers=LEAD).status_code == 404
    listing = client.get(f"/t/{study}/themes/code/codes/teammates", headers=CODER2)
    assert listing.status_code == 200 and "Invented answer" in listing.text


def test_themes_say_since_round_n_for_a_code_added_later(client, study):
    to_round(client, study, 2)
    bid = code_round(client, study, 2, lambda e, n: ["teammates"])
    ok(post(client, f"/b/{bid}/close", LEAD))
    ok(post(client, f"/t/{study}/round/2/revise/add", LEAD, label="Tools", definition="Tools got in the way."))
    ok(post(client, f"/t/{study}/round/2/revise/publish", LEAD))
    ok(post(client, f"/t/{study}/round/3/deal", LEAD))
    code_round(client, study, 3, lambda e, n: ["tools"])
    ok(post(client, f"/b/{deck_id(study, 3)}/close", LEAD))
    ok(post(client, f"/t/{study}/round/3/revise/publish", LEAD))
    ok(post(client, f"/t/{study}/round/4/deal", LEAD))
    code_round(client, study, 4, lambda e, n: ["tools"])
    ok(post(client, f"/b/{deck_id(study, 4)}/close", LEAD))
    ok(post(client, f"/t/{study}/round/4/revise/publish", LEAD))
    page = client.get(f"/t/{study}/themes", headers=LEAD).text
    assert "since Round 3" in page
    with db.db() as conn:
        tools = next(c for c in rounds.topic_map(conn, study)["codes"] if c["key"] == "tools")
        assert tools["n"] == 4 and tools["since"] == 3


def test_the_export_carries_rounds_codes_and_history(client, study):
    to_round(client, study, 2)
    bid = code_round(client, study, 2, lambda e, n: ["deadlines"] if e.startswith("coder2") and n == 0 else ["teammates"])
    ok(post(client, f"/b/{bid}/close", LEAD))
    with db.db() as conn:
        token = rounds.splits(conn, rounds.round_deck(conn, study, 2))[0]["item"]["token"]
    ok(post(client, f"/t/{study}/round/2/reconcile/{token}", LEAD, why="Named.", **{"split-codes/deadlines": "off", "split-codes/teammates": "on"}))
    ok(post(client, f"/t/{study}/round/2/revise/edit", LEAD, key="teammates", label="Team", definition="People."))
    ok(post(client, f"/t/{study}/round/2/revise/publish", LEAD))
    demo = track_id()
    with db.db() as conn:
        dataset = conn.execute("SELECT dataset_id FROM track WHERE id = ?", (study,)).fetchone()[0]
        names = export.files(conn, dataset)
        files = {name: export.table(conn, name, dataset) for name in names}
        assert export.files(conn, conn.execute("SELECT dataset_id FROM track WHERE id = ?", (demo,)).fetchone()[0]) == export.FILES
    assert "rounds.csv" in names and "code_history.csv" in names and "quotes.csv" in names
    assert files["final_codes.csv"].count("\n") == 1  # held back until the final codebook
    rows = list(csv.DictReader(io.StringIO(files["rounds.csv"])))
    assert len(rows) == 6  # rounds 1 and 2 are settled
    assert {r["round"] for r in rows} == {"1", "2"}
    split = next(r for r in rows if r["token"] == token)
    assert split["agreed_codes"] == "teammates" and split["source"] == "consensus" and split["why"] == "Named."
    with db.db() as conn:
        code = {r["email"]: r["coder_code"] for r in repo.roster(conn, study)}
    assert f"{code['coder2@example.edu']}: deadlines" in split["blind_codes"]
    assert f"{code['coder1@example.edu']}: teammates" in split["blind_codes"]
    assert "sees 0" in split["jots"]
    assert all(r["coded_under"] == ("1" if r["round"] in ("1", "2") else "") for r in rows)
    history = list(csv.DictReader(io.StringIO(files["code_history.csv"])))
    assert any(h["version"] == "2" and h["change"] == "renamed" and h["label"] == "Team" for h in history)
    assert all(r["hash"].startswith("Z") for r in rows) and {r["round"] for r in rows} == {"1", "2"}


def test_a_card_flagged_in_a_round_waits_for_the_lead_and_comes_back(client, study):
    to_round(client, study, 2)
    bid = deck_id(study, 2)
    token = cards(study, 2)[0]["token"]
    ok(post(client, f"/b/{bid}/code/{token}", CODER1, exclude="identifying", note="A name is left in."))
    with db.db() as conn:
        assert rounds.waiting_flags(conn, study, 2) == 1
        assert not conn.execute("SELECT 1 FROM assignment a JOIN item i ON i.id = a.item_id WHERE a.batch_id = ? AND i.token = ?", (bid, token)).fetchone()
    assert "error=" in post(client, f"/b/{bid}/close", LEAD, force="1")
    # The lead keeps it: it is back on everyone's deck in that round.
    ok(post(client, f"/t/{study}/triage/{token}", LEAD))
    with db.db() as conn:
        assert rounds.waiting_flags(conn, study, 2) == 0
        assert conn.execute("SELECT COUNT(*) FROM assignment a JOIN item i ON i.id = a.item_id WHERE a.batch_id = ? AND i.token = ?", (bid, token)).fetchone()[0] == 3


def test_reconcile_shows_what_everyone_ticked_beside_the_split(client, study):
    to_round(client, study, 2)
    bid = code_round(client, study, 2, lambda e, n: ["deadlines", "teammates"] if e.startswith("coder2") and n == 0 else ["teammates"])
    ok(post(client, f"/b/{bid}/close", LEAD))
    with db.db() as conn:
        (card,) = rounds.splits(conn, rounds.round_deck(conn, study, 2))
    assert card["both"] == {"codes/teammates"}
    page = client.get(f"/t/{study}/round/2/reconcile/{card['item']['token']}", headers=LEAD)
    assert page.status_code == 200 and "ticked: Teammates" in page.text
