"""Quote: a card, or a passage on it, that one person marks to find again.
Private to whoever made it. Every value here is invented."""

import csv
import io

from conftest import CODER1, CODER2, LEAD, OUTSIDER
from helpers import relock, tokens, track_id

from annotate import db, export, repo

JSON = {"Accept": "application/json"}


def mark(client, track, token, headers, passage=""):
    response = client.post(f"/t/{track}/quote/{token}", headers={**headers, **JSON}, data={"passage": passage})
    assert response.status_code == 200, response.text[:200]
    return response.json()


def test_no_passage_marks_the_card_and_again_takes_it_off(client):
    demo = track_id()
    token = tokens(demo, "cleared")[0]
    assert mark(client, demo, token, CODER1) == {"on": True, "quotes": [""]}
    assert mark(client, demo, token, CODER1) == {"on": False, "quotes": []}


def test_a_passage_is_saved_and_several_stay(client):
    demo = track_id()
    token = tokens(demo, "cleared")[0]
    mark(client, demo, token, CODER1, "  the first   passage ")
    data = mark(client, demo, token, CODER1, "a second one")
    assert data == {"on": True, "quotes": ["the first passage", "a second one"]}
    assert mark(client, demo, token, CODER1, "a second one")["quotes"] == ["the first passage"]  # the same passage again takes it off
    mark(client, demo, token, CODER1, "x" * 5000)
    with db.db() as conn:
        assert max(len(q["passage"]) for q in conn.execute("SELECT passage FROM quote")) == repo.QUOTE_MAX
    assert mark(client, demo, token, CODER1)["on"] is False  # nothing selected on a marked card: all of mine off


def test_marks_are_private_to_their_maker(client):
    demo = track_id()
    token = tokens(demo, "cleared")[0]
    mark(client, demo, token, CODER1, "only coder one's passage")
    for headers in (CODER2, LEAD):
        assert "only coder one's passage" not in client.get(f"/t/{demo}/quotes", headers=headers).text
        assert "only coder one's passage" not in client.get(f"/t/{demo}/items/{token}", headers=headers).text
        assert "only coder one's passage" not in client.get(f"/t/{demo}/triage/{token}", headers=headers).text
    # Someone else marking the same card leaves coder one's marks alone.
    assert mark(client, demo, token, CODER2) == {"on": True, "quotes": [""]}
    assert mark(client, demo, token, CODER1)["on"] is False
    assert mark(client, demo, token, CODER2, "")["on"] is False
    assert client.post(f"/t/{demo}/quote/{token}", headers=OUTSIDER, data={}).status_code == 403


def test_the_quotes_page_lists_mine_and_the_card_shows_them(client):
    demo = track_id()
    token = tokens(demo, "cleared")[0]
    relock(demo, done=(1,))
    page = client.get(f"/t/{demo}/triage/{token}", headers=CODER1).text
    assert 'data-key="\'"' in page and ">Quote<" in page
    mark(client, demo, token, CODER1, "a passage worth keeping")
    page = client.get(f"/t/{demo}/triage/{token}", headers=CODER1).text
    assert ">Quoted<" in page and "Your quotes" in page and "a passage worth keeping" in page
    listing = client.get(f"/t/{demo}/quotes", headers=CODER1).text
    assert "a passage worth keeping" in listing and f"/t/{demo}/items/{token}" in listing
    assert "/quotes" in client.get(f"/t/{demo}/memos", headers=CODER1).text  # in the sidebar


def test_without_script_it_goes_back_to_the_card(client):
    demo = track_id()
    token = tokens(demo, "cleared")[0]
    response = client.post(f"/t/{demo}/quote/{token}", headers={**CODER1, "Referer": f"http://testserver/t/{demo}/items/{token}"}, data={})
    assert response.status_code == 303 and response.headers["location"] == f"/t/{demo}/items/{token}"
    elsewhere = client.post(f"/t/{demo}/quote/{token}", headers={**CODER1, "Referer": "http://evil.example/x"}, data={})
    assert elsewhere.headers["location"] == f"/t/{demo}/quotes"


def test_a_passage_with_html_is_shown_as_text(client):
    demo = track_id()
    token = tokens(demo, "cleared")[0]
    mark(client, demo, token, CODER1, "<script>alert(1)</script> & <b>bold</b>")
    for path in (f"/t/{demo}/quotes", f"/t/{demo}/items/{token}"):
        page = client.get(path, headers=CODER1).text
        assert "<script>alert(1)</script>" not in page and "<b>bold</b>" not in page
        assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; &lt;b&gt;bold&lt;/b&gt;" in page


def test_the_export_has_the_quotes(client):
    demo = track_id()
    token = tokens(demo, "cleared")[0]
    mark(client, demo, token, CODER1, "=SUM(A1)")
    mark(client, demo, tokens(demo, "cleared")[1], CODER2)
    with db.db() as conn:
        dataset = conn.execute("SELECT dataset_id FROM track WHERE id = ?", (demo,)).fetchone()[0]
        code = {r["email"]: r["coder_code"] for r in repo.roster(conn, demo)}
        rows = list(csv.DictReader(io.StringIO(export.table(conn, "quotes.csv", dataset))))
    assert [(r["token"], r["coder"], r["passage"]) for r in rows] == [
        (token, code["coder1@example.edu"], "'=SUM(A1)"),
        (tokens(demo, "cleared")[1], code["coder2@example.edu"], ""),
    ]
    assert all(r["created_at"] and r["hash"] for r in rows)


# ------------------------------------------------------------- prayer flags


def test_a_quoted_card_shows_its_owner_the_prayer_flags_and_nobody_else(client):
    demo = track_id()
    token = tokens(demo, "cleared")[0]
    relock(demo, done=(1,))
    shown = 'class="prayer" data-quote-flags viewBox="0 0 166 28" role="img" aria-label="You quoted this card" >'
    page = client.get(f"/t/{demo}/triage/{token}", headers=CODER1).text
    assert 'aria-label="You quoted this card" hidden' in page and shown not in page  # unquoted: none shown
    mark(client, demo, token, CODER1)
    for path in (f"/t/{demo}/triage/{token}", f"/t/{demo}/items/{token}"):
        assert shown in client.get(path, headers=CODER1).text
        other = client.get(path, headers=CODER2).text
        assert shown not in other and 'aria-label="You quoted this card" hidden' in other
