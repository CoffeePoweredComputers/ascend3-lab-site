"""The round pathway where the codes are suggested (studies.Study.suggest), on
the synthetic projects study: everything is read first, the model proposes the
codebook from everyone's jots, the lead publishes it as v1, and all four rounds
are coded blind with one kind a card, each drawn when it is dealt."""

import json
import re

import pytest
from conftest import CODER1, CODER2, LEAD
from helpers import track_id

from annotate import config, db, export, import_projects, llm, repo, rounds, seed, stages, studies

PEOPLE = {"lead@example.edu": LEAD, "coder1@example.edu": CODER1, "coder2@example.edu": CODER2}
LATER = [("Project 3", 1, 2, False), ("Project 3", 2, 0, True)]
CODES = [
    {"name": "Game", "definition": "Something to play. Not a tracker of play."},
    {"name": "Tracker", "definition": "Keeps a record of something over time."},
    {"name": "Planner", "definition": "Lays out what is to be done and when."},
    {"name": "Nobody's kind", "definition": "The model puts no item under this one."},
]


def post(client, path, headers, **data) -> str:
    response = client.post(path, headers=headers, data=data)
    assert response.status_code == 303, (path, response.status_code, response.text[:300])
    return response.headers["location"]


def ok(location: str) -> str:
    assert "error=" not in location, location
    return location


@pytest.fixture()
def study(client):
    seed.projects()
    return track_id("projects-demo")


@pytest.fixture()
def model(monkeypatch):
    """A model that answers with CODES and spreads the items over the first
    three. `asked` collects the prompts; `replies` can be filled to answer
    something else first."""
    asked, replies = [], []

    def chat(system, user, **_):
        asked.append(user)
        if replies:
            return json.dumps(replies.pop(0))
        numbers = re.findall(r"^\[(\d+)\]", user, re.MULTILINE)
        return json.dumps({"codes": CODES, "kind_of": {n: CODES[int(n) % 3]["name"] for n in numbers}})

    monkeypatch.setattr(llm, "mode", lambda: "live")
    monkeypatch.setattr(llm, "chat", chat)
    chat.asked, chat.replies = asked, replies
    return chat


def read(client, track):
    """Lock the team; the two coders read and jot everything; the lead ends the reading."""
    for headers in PEOPLE.values():
        post(client, f"/t/{track}/start", headers)
    ok(post(client, f"/t/{track}/stage/0/done", LEAD, done="1"))
    with db.db() as conn:
        cards = repo.items_with_status(conn, track, ["cleared"])
    for word, headers in (("tracker", CODER1), ("game", CODER2)):
        for item in cards:
            ok(post(client, f"/t/{track}/triage/{item['token']}", headers, jot=f"a {word}, {item['token'][:4]}"))
    ok(post(client, f"/t/{track}/stage/1/done", LEAD, done="1"))


def v1(client, track):
    read(client, track)
    ok(post(client, f"/t/{track}/suggest/start", LEAD))
    ok(post(client, f"/t/{track}/suggest/publish", LEAD))


def deck_of(track, k):
    with db.db() as conn:
        return rounds.round_deck(conn, track, k)


def code_round(client, track, k, pick=lambda email, n: "tracker"):
    """Deal round k and have everyone code it: pick(email, n) is the kind for their nth card."""
    ok(post(client, f"/t/{track}/round/{k}/deal", LEAD))
    deck = deck_of(track, k)
    with db.db() as conn:
        mine = {r["email"]: repo.my_assignments(conn, deck["id"], r["id"]) for r in repo.roster(conn, track, active_only=True)}
    for email, headers in PEOPLE.items():
        for n, a in enumerate(mine[email]):
            ok(post(client, f"/b/{deck['id']}/code/{a['token']}", headers, jot=f"{email[:6]} sees {n}", **{"dim-kind": pick(email, n)}))
        ok(post(client, f"/b/{deck['id']}/submit", headers))
    ok(post(client, f"/b/{deck['id']}/close", LEAD))
    return deck["id"]


def finish_round(client, track, k):
    """Settle every split on the first kind chosen, and publish the revision as it stands."""
    deck = deck_of(track, k)
    with db.db() as conn:
        split = rounds.splits(conn, deck)
    for card in split:
        ok(post(client, f"/t/{track}/round/{k}/reconcile/{card['item']['token']}", LEAD, pick=sorted(card["split"])[0]))
    ok(post(client, f"/t/{track}/round/{k}/revise/publish", LEAD))


# -------------------------------------------------------------------- the trail


def test_the_trail_is_read_codebook_then_four_blind_rounds(client, study):
    kind = studies.get("projects")
    assert (kind.rounds, kind.no_stages, kind.question) == (4, (2, 3, 5, 6), ("kind", "What they built", "single"))
    assert kind.suggest and not kind.jots_shared and kind.noun == "submission"
    assert [s[0] for s in stages.trail(kind)] == [0, 1, 4, 9, 10, 11, 12, 7, 8]
    assert [stages.round_of(kind, n) for n in (4, 8, 9, 12, 13)] == [0, 0, 1, 4, 0]
    # The survey studies' numbers are where they were: round 2 is stage 9.
    survey = studies.get("survey")
    assert [s[0] for s in stages.trail(survey)] == [0, 1, 4, 9, 10, 11, 7, 8]
    assert [stages.round_of(survey, n) for n in (9, 11, 12)] == [2, 4, 0] and stages.round_number(survey, 2) == 9
    assert next(s for s in stages.trail(kind) if s[0] == 4)[4] == "suggest"
    assert client.get(f"/t/{study}/stage/4", headers=LEAD).headers["location"].endswith("/suggest")


def test_nothing_is_dealt_when_the_team_is_locked_or_the_tool_starts(client, study):
    read(client, study)
    with db.db() as conn:
        assert not rounds.deal(conn, study) and not rounds.dealt(conn, study)
        assert len(rounds.pool(conn, study)) == 8 and not rounds.closed_to_new(conn, study)


# ---------------------------------------------------------- the suggested codebook


def test_nothing_is_suggested_before_the_reading_ends(client, study, model):
    for headers in PEOPLE.values():
        post(client, f"/t/{study}/start", headers)
    ok(post(client, f"/t/{study}/stage/0/done", LEAD, done="1"))
    locked = client.get(f"/t/{study}/suggest", headers=LEAD).text
    assert "Locked. The lead opens this once the team has finished Read." in locked and "Suggest the codes" not in locked
    assert "error=" in post(client, f"/t/{study}/suggest/start", LEAD)
    assert not model.asked


def test_the_model_is_given_every_jot_and_its_codes_become_a_pick_one_draft(client, study, model):
    read(client, study)
    before = client.get(f"/t/{study}/suggest", headers=LEAD).text
    assert "Suggest the codes" in before and "8 submissions" in before and "Write the codes by hand" not in before
    assert "Waiting for the lead" in client.get(f"/t/{study}/suggest", headers=CODER1).text
    assert client.post(f"/t/{study}/suggest/start", headers=CODER1).status_code == 403
    ok(post(client, f"/t/{study}/suggest/start", LEAD))

    (prompt,) = model.asked
    assert prompt.count("Reader 1: a tracker, ") == prompt.count("Reader 2: a game, ") == 8
    assert "example.edu" not in prompt and "coder1" not in prompt and "C0" not in prompt
    assert "exactly one code" in prompt and "no catch-all" in prompt and "what the application is for" in prompt
    assert "[8] Project" in prompt and "[9]" not in prompt

    with db.db() as conn:
        draft = repo.draft(conn, study)
        (dim,) = repo.version_tree(conn, draft["id"])
        run = repo.job(conn, study, "suggest")
    assert (draft["n"], dim["key"], dim["name"], dim["mode"]) == (1, "kind", "What they built", "single")
    # The code the model itself put nothing under is not kept.
    assert [c["label"] for c in dim["codes"]] == ["Game", "Tracker", "Planner"]
    assert run["status"] == "ready" and run["detail"] == "3 codes suggested."
    record = json.loads((config.data_dir() / "runs" / f"suggest-{study}.json").read_text())
    assert record["items"] == 8 and record["dropped_unused"] == ["Nobody's kind"] and len(record["kind_of"]) == 8
    page = client.get(f"/t/{study}/suggest", headers=LEAD).text
    assert "3 codes in the draft" in page and "Publish codebook v1" in page and "pick one" in page
    assert "Publish codebook v1" not in client.get(f"/t/{study}/suggest", headers=CODER1).text
    # Asked once.
    assert "error=" in post(client, f"/t/{study}/suggest/start", LEAD)


def test_a_catch_all_is_asked_about_once_then_fails_the_run_which_can_be_started_again(client, study, model):
    read(client, study)
    other = {"codes": CODES[:2] + [{"name": "Other", "definition": "Whatever is left."}], "kind_of": {}}
    model.replies.extend([other, other])
    ok(post(client, f"/t/{study}/suggest/start", LEAD))
    assert len(model.asked) == 2 and "catch-all code (Other)" in model.asked[1]
    with db.db() as conn:
        run = repo.job(conn, study, "suggest")
        assert run["status"] == "failed" and "catch-all" in run["detail"] and not repo.versions(conn, study)
    page = client.get(f"/t/{study}/suggest", headers=LEAD).text
    assert "That did not work" in page and "Try again" in page and "Write the codes by hand" in page
    # The second time it answers properly.
    ok(post(client, f"/t/{study}/suggest/start", LEAD))
    with db.db() as conn:
        assert repo.job(conn, study, "suggest")["status"] == "ready" and repo.draft(conn, study)


def test_with_no_model_the_lead_writes_the_codes_by_hand(client, study):
    read(client, study)
    page = client.get(f"/t/{study}/suggest", headers=LEAD).text
    assert "No model is set up" in page and "Write the codes by hand" in page
    ok(post(client, f"/t/{study}/suggest/empty", LEAD))
    assert "error=" in post(client, f"/t/{study}/suggest/publish", LEAD)  # a pick-one question needs two codes
    ok(post(client, f"/t/{study}/suggest/add", LEAD, label="Game", definition="Something to play."))
    ok(post(client, f"/t/{study}/suggest/add", LEAD, label="Tracker", definition="Keeps a record."))
    assert ok(post(client, f"/t/{study}/suggest/publish", LEAD)).split("?")[0].endswith(f"/t/{study}/round/1")


def test_the_lead_changes_the_draft_then_v1_is_published_for_good(client, study, model):
    read(client, study)
    ok(post(client, f"/t/{study}/suggest/start", LEAD))
    assert client.post(f"/t/{study}/suggest/drop", headers=CODER2, data={"key": "planner"}).status_code == 403
    ok(post(client, f"/t/{study}/suggest/edit", LEAD, key="game", label="Board game", definition="A game on a board."))
    ok(post(client, f"/t/{study}/suggest/add", LEAD, label="Quiz", definition="Asks questions and scores the answers."))
    ok(post(client, f"/t/{study}/suggest/merge", LEAD, **{"from": "planner", "into": "tracker"}))
    ok(post(client, f"/t/{study}/suggest/drop", LEAD, key="quiz"))  # nothing carries it yet
    assert "error=" in post(client, f"/t/{study}/codebook/draft/code", LEAD, dimension="kind", key="x", label="X", definition="x", new="1")
    assert ok(post(client, f"/t/{study}/suggest/publish", LEAD)).split("?")[0].endswith(f"/t/{study}/round/1")
    with db.db() as conn:
        version = repo.latest_published(conn, study)
        (dim,) = repo.version_tree(conn, version["id"])
        assert version["n"] == 1 and "Suggested by the model" in version["note"]
        assert [(c["key"], c["label"]) for c in dim["codes"]] == [("game", "Board game"), ("tracker", "Tracker")]
        assert repo.stage_marks(conn, study) == {0, 1, 4}
        assert not conn.execute("SELECT 1 FROM code_change").fetchone()  # nothing was published before it
    for action in ("start", "empty", "add", "publish"):
        assert "error=" in post(client, f"/t/{study}/suggest/{action}", LEAD, label="Late", definition="Too late.")
    page = client.get(f"/t/{study}/suggest", headers=CODER1).text
    assert "Published as codebook v1" in page and "Next: Round 1" in page and "Rename or reword" not in page


def test_a_code_is_not_dropped_as_unused_when_the_placing_names_codes_loosely(client, study, model):
    read(client, study)
    model.replies.append({"codes": CODES, "kind_of": {"1": "Games", "2": "Tracker"}})  # "Games" is no code's name
    ok(post(client, f"/t/{study}/suggest/start", LEAD))
    with db.db() as conn:
        (dim,) = repo.version_tree(conn, repo.draft(conn, study)["id"])
    assert len(dim["codes"]) == 4
    record = json.loads((config.data_dir() / "runs" / f"suggest-{study}.json").read_text())
    assert record["placed_under_no_code"] == ["games"] and record["dropped_unused"] == []


# -------------------------------------------------------------------- the rounds


def test_the_export_holds_back_jots_until_a_cards_round_is_closed(client, study, model):
    """The lead codes too, so the export must not be a way to read the others' jots early."""
    v1(client, study)
    with db.db() as conn:
        dataset = conn.execute("SELECT dataset_id FROM track WHERE id = ?", (study,)).fetchone()["dataset_id"]
        assert "jotting" not in export.table(conn, "memos.csv", dataset)
    ok(post(client, f"/t/{study}/round/1/deal", LEAD))
    with db.db() as conn:
        assert "jotting" not in export.table(conn, "memos.csv", dataset)  # dealt, being coded
    deck = deck_of(study, 1)
    ok(post(client, f"/b/{deck['id']}/close", LEAD, force="1"))
    with db.db() as conn:
        closed = {i["token"] for i in rounds.round_items(conn, study, 1)}
        rows = [line.split(",") for line in export.table(conn, "memos.csv", dataset).splitlines()[1:]]
    jotted = {row[2] for row in rows if row[0] == "jotting"}
    assert jotted == closed and len(closed) == 2
    # A study that shares its jots after the reading exports them as before.
    assert not studies.get("survey").suggest and not studies.get("decomp").suggest


def test_each_round_is_drawn_when_it_is_dealt(client, study, model):
    assert [rounds.sizes(n, left)[0] for n, left in ((188, 4), (141, 3), (94, 2), (47, 1))] == [47, 47, 47, 47]
    v1(client, study)
    with db.db() as conn:
        assert [r["size"] for r in rounds.overview(conn, study)["rounds"]] == [2, 2, 2, 2]  # what each would draw
    waiting = client.get(f"/t/{study}/round/1", headers=LEAD).text
    assert "Round 1 · 2 submissions" in waiting and "Deal round 1 under codebook v1" in waiting and "drawn now" in waiting
    assert "error=" in post(client, f"/t/{study}/round/2/deal", LEAD)  # round 1 comes first
    assert client.get(f"/t/{study}/round/0", headers=LEAD).status_code == 404
    seen: set[int] = set()
    for k in (1, 2, 3, 4):
        code_round(client, study, k)
        with db.db() as conn:
            drawn = {i["id"] for i in rounds.round_items(conn, study, k)}
            assert len(drawn) == 2 and not drawn & seen
            assert len(rounds.pool(conn, study)) == 8 - 2 * k
            assert rounds.closed_to_new(conn, study) == (k == 4)
        seen |= drawn
        finish_round(client, study, k)
    with db.db() as conn:
        assert repo.stage_marks(conn, study) == {0, 1, 4, 9, 10, 11, 12}
        assert repo.latest_published(conn, study)["n"] == 5 and repo.is_open(conn, study, 7)
        assert len(rounds.agreed(conn, study)["items"]) == 8


def test_a_round_card_takes_one_kind_and_shows_only_your_own_jot(client, study, model):
    v1(client, study)
    ok(post(client, f"/t/{study}/round/1/deal", LEAD))
    deck = deck_of(study, 1)
    with db.db() as conn:
        me = conn.execute("SELECT id FROM roster WHERE track_id = ? AND email = 'coder1@example.edu'", (study,)).fetchone()["id"]
        card = repo.my_assignments(conn, deck["id"], me)[0]
    path = f"/b/{deck['id']}/code/{card['token']}"
    page = client.get(path, headers=CODER1).text
    assert page.count('type="radio" name="dim-kind"') == 3 and 'type="checkbox" name="dim-kind"' not in page
    # What they jotted when they read it is already in the box; the other coder's is not on the page.
    assert f"a tracker, {card['token'][:4]}" in page and "a game, " not in page
    assert "data-pages" in page or "No slides handed in." in page
    assert "error=" in post(client, path, CODER1, jot="still a tracker")  # no kind
    two = client.post(path, headers=CODER1, data={"jot": "both", "dim-kind": ["game", "tracker"]})
    assert "error=" in two.headers["location"]
    ok(post(client, path, CODER1, jot="still a tracker", **{"dim-kind": "tracker"}))
    # The reading cards can still be opened: everything was read before any round.
    assert client.get(f"/t/{study}/items/{card['token']}", headers=CODER1).status_code == 200


def test_a_split_is_settled_by_picking_one_of_the_kinds_chosen(client, study, model):
    v1(client, study)
    # On their first card coder 2 says game; everyone else, everywhere, says tracker.
    bid = code_round(client, study, 1, lambda email, n: "game" if email.startswith("coder2") and n == 0 else "tracker")
    deck = deck_of(study, 1)
    with db.db() as conn:
        (card,) = rounds.splits(conn, deck)
        assert card["split"] == {"kind/game", "kind/tracker"} and card["both"] == set()
        assert rounds.step(conn, study, 1) == "reconcile"
        assert conn.execute("SELECT COUNT(*) FROM agreement WHERE batch_id = ?", (bid,)).fetchone()[0]
    path = f"/t/{study}/round/1/reconcile/{card['item']['token']}"
    page = client.get(path, headers=LEAD).text
    assert page.count('type="radio" name="pick"') == 2 and 'name="split-' not in page and "Something to play." in page
    # At reconcile both coders' jots are on the card: its blind work is over.
    assert "coder1 sees" in page and "coder2 sees 0" in page
    assert "error=" in post(client, path, LEAD)  # nothing picked
    assert "error=" in post(client, path, LEAD, pick="kind/planner")  # nobody chose it
    assert "error=" in post(client, f"/t/{study}/round/1/revise/publish", LEAD)  # a split is unsettled
    ok(post(client, path, LEAD, pick="kind/game", why="It is played."))
    deck = deck_of(study, 1)
    with db.db() as conn:
        codes, source, k = rounds.agreed(conn, study)["items"][card["item"]["id"]]
        assert (codes, source, k) == ({("kind", "game")}, "consensus", 1) and rounds.step(conn, study, 1) == "revise"
        with pytest.raises(repo.Refused, match="one they agree on"):
            rounds.reconcile(conn, deck, card["item"]["id"], {"kind/game", "kind/tracker"}, "")
    # Before the revision is opened the pick can still be changed; once it is, it stays.
    ok(post(client, path, LEAD, pick="kind/tracker"))
    assert client.get(f"/t/{study}/round/1/revise", headers=LEAD).status_code == 200
    assert "error=" in post(client, path, LEAD, pick="kind/game")


def test_a_kind_cards_carry_is_merged_never_dropped_and_an_added_one_starts_next_round(client, study, model):
    v1(client, study)
    code_round(client, study, 1, lambda email, n: "game" if n == 0 else "tracker")
    revise = f"/t/{study}/round/1/revise"
    assert "merge a used one instead" in client.get(revise, headers=LEAD).text
    assert "error=" in post(client, f"{revise}/drop", LEAD, key="game")  # a card carries it, and keeps exactly one
    # Nor by way of a merge: game into planner, then planner dropped, would take game's cards with it.
    ok(post(client, f"{revise}/merge", LEAD, **{"from": "game", "into": "planner"}))
    assert "error=" in post(client, f"{revise}/drop", LEAD, key="planner")
    ok(post(client, f"{revise}/discard", LEAD))
    ok(post(client, f"{revise}/drop", LEAD, key="planner"))  # nothing carries this one
    ok(post(client, f"{revise}/merge", LEAD, **{"from": "game", "into": "tracker"}))
    ok(post(client, f"{revise}/add", LEAD, label="Quiz", definition="Asks questions and scores the answers."))
    ok(post(client, f"{revise}/publish", LEAD))
    with db.db() as conn:
        result = rounds.agreed(conn, study)
        assert [codes for codes, _, _ in result["items"].values()] == [{("kind", "tracker")}] * 2 and not result["uncoded"]
        # v1 was round 1's, so a code first in v2 is used from round 2.
        assert rounds.since(conn, study)[("kind", "quiz")] == 2 and rounds.since(conn, study)[("kind", "tracker")] == 1
    assert "Deal round 2 under codebook v2" in client.get(f"/t/{study}/round/2", headers=LEAD).text


# ------------------------------------------------------------- a later project


def load(tmp_path, submissions) -> dict:
    return import_projects.run(seed.project_bundle(tmp_path / "bundle", submissions), "projects-demo", "Team projects (synthetic)", "Demo term")


def test_a_project_loaded_later_joins_the_rounds_not_yet_dealt(client, study, model, tmp_path):
    v1(client, study)
    code_round(client, study, 1)
    finish_round(client, study, 1)
    report = load(tmp_path / "a", seed.SUBMISSIONS + LATER)
    assert (report["items_new"], report["new_coding_only"], report["items_kept"]) == (2, 2, 8)
    with db.db() as conn:
        assert len(rounds.pool(conn, study)) == 8  # six left of the first eight, and the two new
        assert [r["size"] for r in rounds.overview(conn, study)["rounds"]] == [2, 3, 3, 2]
        assert len(rounds.round_items(conn, study, 1)) == 2  # the round already dealt is as it was
    for k in (2, 3, 4):
        code_round(client, study, k)
        finish_round(client, study, k)
    with db.db() as conn:
        late = [r["round"] for r in conn.execute(
            "SELECT i.round FROM item i JOIN source s ON s.id = i.source_id WHERE i.track_id = ? AND s.project = 'Project_3'", (study,)
        )]
        assert len(late) == 2 and all(k >= 2 for k in late)
        assert len(rounds.agreed(conn, study)["items"]) == 10 and not rounds.pool(conn, study)
    # Every card is in a round now: nothing more can join, and loading the same again is no harm.
    with pytest.raises(repo.Refused, match="last round has been dealt"):
        load(tmp_path / "b", seed.SUBMISSIONS + LATER + [("Project 3", 3, 1, False)])
    assert load(tmp_path / "c", seed.SUBMISSIONS + LATER)["items_kept"] == 10


# ------------------------------------------------------------------- the counts


def test_the_counts_are_by_project_over_every_round(client, study, model, tmp_path):
    v1(client, study)
    load(tmp_path / "a", seed.SUBMISSIONS + LATER)
    assert "Locked." in client.get(f"/t/{study}/themes", headers=LEAD).text  # until the last round is finished
    for k in (1, 2, 3, 4):
        code_round(client, study, k, lambda email, n: "game" if n == 0 else "tracker")
        finish_round(client, study, k)
    counts = client.get(f"/t/{study}/themes", headers=CODER1).text
    assert "<h1>Counts</h1>" in counts and "10 coded" in counts and "Add a theme" not in counts
    for heading in ("Project 1 <small>of 5</small>", "Project 2 <small>of 3</small>", "Project 3 <small>of 2</small>", "All <small>of 10</small>"):
        assert heading in counts, heading
    with db.db() as conn:
        table = repo.code_counts(conn, study)
    rows = {r["key"]: r for r in table["rows"]}
    assert set(rows) == {"game", "tracker", "planner"} and rows["planner"]["n"] == 0
    # One kind a card: the kinds add up to the cards, project by project.
    assert rows["game"]["n"] == 4 and rows["game"]["n"] + rows["tracker"]["n"] == table["total"] == 10
    assert {p: rows["game"]["by"].get(p, 0) + rows["tracker"]["by"].get(p, 0) for p in table["columns"]} == table["sizes"]
    assert client.get(f"/t/{study}/themes/code/kind/game", headers=CODER1).text.count("<h2>Item ") == 4
    assert client.post(f"/t/{study}/themes/save", headers=LEAD, data={"name": "A theme"}).status_code == 404
    with db.db() as conn:
        dataset = conn.execute("SELECT dataset_id FROM track WHERE id = ?", (study,)).fetchone()["dataset_id"]
        assert {export.ROUNDS, export.HISTORY} <= set(export.files(conn, dataset))
        header, final = export.final_codes(conn, dataset)
    assert len(final) == 10
