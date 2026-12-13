"""The genai study's flow: the team reads a sample, calibration rounds come
from the cards nobody read, every kept card is coded, and a card can be
flagged from any deck and come back when the lead keeps it."""

import pytest
from conftest import CODER1, CODER2, LEAD
from helpers import batch_tokens, new_batch, relock, roster_ids, track_id

from annotate import db, repo, seed, studies

PEOPLE = {"lead@example.edu": LEAD, "coder1@example.edu": CODER1, "coder2@example.edu": CODER2}


@pytest.fixture()
def study(client):
    """The synthetic genai study: 4 of its 10 cards read, the other 6 only
    coded, a one-question codebook published, and calibration open."""
    seed.genai()
    track = track_id("genai-demo")
    with db.db() as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM item WHERE track_id = ? ORDER BY id", (track,))]
        conn.executemany("UPDATE item SET coding_only = 1 WHERE id = ?", [(i,) for i in ids[4:]])
        repo.new_draft(conn, track, "test")
        repo.save_dimension(conn, track, "use", "How they used it", "single", "reflection", studies.get("genai").parts)
        for key in ("debug", "write", "none"):
            repo.save_code(conn, track, "use", key, {"label": key.title(), "definition": f"They {key}."})
        repo.publish(conn, track, "One question.")
    relock(track, done=(1, 2, 3, 4))
    return track


def post(client, path, headers, **data) -> str:
    response = client.post(path, headers=headers, data=data)
    assert response.status_code == 303, (path, response.status_code)
    return response.headers["location"]


def coding_only(token: str) -> int:
    with db.db() as conn:
        return repo.item_by_token(conn, token)["coding_only"]


def status(token: str) -> str:
    with db.db() as conn:
        return repo.item_by_token(conn, token)["status"]


def mine(batch: str, email: str) -> list[dict]:
    with db.db() as conn:
        me = conn.execute("SELECT r.id FROM roster r JOIN batch b ON b.track_id = r.track_id WHERE b.id = ? AND r.email = ?", (batch, email)).fetchone()
        return repo.my_assignments(conn, int(batch), me["id"])


def final_pass(client, track, overlap: int = 0) -> str:
    """The final pass dealt to the whole team."""
    relock(track, done=(1, 2, 3, 4, 5))
    location = post(client, f"/t/{track}/batches", LEAD, kind="production", overlap=str(overlap))
    assert "error=" not in location, location
    with db.db() as conn:
        return str(repo.production(conn, track)["id"])


def code_all(client, batch, email) -> None:
    for a in mine(batch, email):
        assert "error=" not in post(client, f"/b/{batch}/code/{a['token']}", PEOPLE[email], **{"dim-use": "debug"})


def test_the_stage_is_called_read_and_jot(client, study):
    page = client.get(f"/t/{study}/triage", headers=CODER1).text
    assert "Read and jot" in page


def test_only_the_sample_is_read(client, study):
    read = []
    with db.db() as conn:
        me = conn.execute("SELECT id FROM roster WHERE track_id = ? AND email = 'coder1@example.edu'", (study,)).fetchone()["id"]
        while card := repo.next_unseen(conn, study, me):
            read.append(card["token"])
            repo.mark_seen(conn, card["id"], me)
    assert len(read) == 4 and not any(coding_only(t) for t in read)
    assert "4/4" in client.get(f"/t/{study}/triage", headers=CODER1).text


def test_open_coding_is_dealt_from_the_cards_that_were_read(client, study):
    page = client.get(f"/t/{study}/open", headers=LEAD).text
    assert "4 kept" in page and "calibration rounds need cards" not in page  # rounds come from the unread cards
    batch = new_batch(client, LEAD, study, "starter", [], n_items=4)
    dealt = batch_tokens(batch)
    assert len(dealt) == 4 and not any(coding_only(t) for t in dealt)


def test_a_round_is_drawn_from_the_cards_nobody_read(client, study):
    coders = roster_ids(study, "coder1@example.edu", "coder2@example.edu")
    assert "6 unused cleared items" in client.get(f"/t/{study}/batches", headers=LEAD).text
    first = new_batch(client, LEAD, study, "calibration", coders, n_items=6)
    assert all(coding_only(t) for t in batch_tokens(first))
    # Every unread card used: the next round falls back on the read ones.
    second = new_batch(client, LEAD, study, "calibration", coders, n_items=2)
    assert not any(coding_only(t) for t in batch_tokens(second))


def test_a_card_can_be_flagged_from_its_deck(client, study):
    coders = roster_ids(study, "coder1@example.edu", "coder2@example.edu")
    batch = new_batch(client, LEAD, study, "calibration", coders, n_items=3)
    first, second = (a["token"] for a in mine(batch, "coder1@example.edu")[:2])
    page = client.get(f"/b/{batch}/code/{first}", headers=CODER1).text
    assert "Flag for the lead" in page and 'name="exclude" value="identifying"' in page
    assert "reasons" in post(client, f"/b/{batch}/code/{first}", CODER1, exclude="nonsense")
    location = post(client, f"/b/{batch}/code/{first}", CODER1, exclude="identifying", note="a name in the chat")
    assert f"/b/{batch}/code/{second}" in location and "Sent%20to%20the%20lead" in location
    assert status(first) == "pii_hold"
    # Out of the round for both coders, with the reason and note for the lead.
    assert first not in batch_tokens(batch)
    with db.db() as conn:
        assert repo.item_by_token(conn, first)["note"] == "Identifying information left in. a name in the chat"
    assert first in client.get(f"/t/{study}/triage?status=pii_hold", headers=LEAD).text


def test_a_flagged_card_the_lead_keeps_goes_back_into_the_final_pass(client, study):
    batch = final_pass(client, study)
    code_all(client, batch, "coder1@example.edu")
    assert "error=" not in post(client, f"/b/{batch}/submit", CODER1)
    flagged = mine(batch, "coder2@example.edu")[0]["token"]
    post(client, f"/b/{batch}/code/{flagged}", CODER2, exclude="off_task")
    with db.db() as conn:
        assert repo.triage_counts(conn, study, reading=True)["pii_hold"] == 1  # an unread card waits too
    assert "Kept" in post(client, f"/t/{study}/triage/{flagged}", LEAD, action="next")
    assert status(flagged) == "cleared"
    # coder1 had nothing left, so it is theirs, and their submit is undone.
    assert flagged in [a["token"] for a in mine(batch, "coder1@example.edu")]
    assert flagged not in [a["token"] for a in mine(batch, "coder2@example.edu")]
    page = client.get(f"/t/{study}/production", headers=CODER1).text
    assert "Submitted" not in page
    code_all(client, batch, "coder1@example.edu")
    with db.db() as conn:
        assert conn.execute("SELECT id FROM item WHERE token = ?", (flagged,)).fetchone()["id"] in repo.final_codes(conn, study)["items"]


def test_the_final_pass_does_not_close_while_a_flag_is_waiting(client, study):
    batch = final_pass(client, study)
    flagged = mine(batch, "coder1@example.edu")[0]["token"]
    post(client, f"/b/{batch}/code/{flagged}", CODER1, exclude="unreadable")
    assert "flagged" in post(client, f"/b/{batch}/close", LEAD, force="1")
    post(client, f"/t/{study}/triage/{flagged}", LEAD, exclude="unreadable")
    assert status(flagged) == "excluded"
    assert "error=" not in post(client, f"/b/{batch}/close", LEAD, force="1")


def test_the_lead_is_told_of_a_flag_on_stage_pages(client, study):
    batch = final_pass(client, study)
    notice = "1 flagged card waiting for you"
    assert notice not in client.get(f"/t/{study}/production", headers=LEAD).text
    post(client, f"/b/{batch}/code/{mine(batch, 'coder1@example.edu')[0]['token']}", CODER1, exclude="unreadable")
    page = client.get(f"/t/{study}/production", headers=LEAD).text
    assert notice in page and f"/t/{study}/triage?status=pii_hold" in page
    assert notice not in client.get(f"/t/{study}/production", headers=CODER1).text
    assert notice not in client.get(f"/t/{study}/triage", headers=LEAD).text


@pytest.mark.parametrize("overlap", [0, 100])
def test_someone_taken_off_mid_pass_hands_on_their_cards(client, study, overlap):
    batch = final_pass(client, study, overlap)
    kept = mine(batch, "coder2@example.edu")[0]["token"]
    post(client, f"/b/{batch}/code/{kept}", CODER2, **{"dim-use": "write"})
    undone = [a["token"] for a in mine(batch, "coder2@example.edu") if not a["done_at"]]
    assert undone
    code_all(client, batch, "coder1@example.edu")
    assert "error=" not in post(client, f"/b/{batch}/submit", CODER1)
    with db.db() as conn:
        before = conn.execute("SELECT COUNT(*) FROM assignment WHERE batch_id = ?", (batch,)).fetchone()[0]
    (coder2,) = roster_ids(study, "coder2@example.edu")
    assert "error=" not in post(client, f"/t/{study}/roster", LEAD, roster_id=coder2, role="coder")
    # Their coded card stays theirs; the rest are someone else's now.
    assert [a["token"] for a in mine(batch, "coder2@example.edu")] == [kept]
    with db.db() as conn:
        holders = {t: conn.execute(
            "SELECT COUNT(*) FROM assignment a JOIN item i ON i.id = a.item_id WHERE a.batch_id = ? AND i.token = ?", (batch, t)
        ).fetchone()[0] for t in undone}
        after = conn.execute("SELECT COUNT(*) FROM assignment WHERE batch_id = ?", (batch,)).fetchone()[0]
    assert set(holders.values()) == {1}
    if overlap:
        # Every card was doubled: the other person still holds each, so none is dealt again.
        assert after == before - len(undone)
    else:
        assert after == before
        # coder1 had nothing left, so they took some and must submit again.
        assert "Submitted" not in client.get(f"/t/{study}/production", headers=CODER1).text
