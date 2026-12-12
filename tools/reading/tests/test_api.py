"""/api/v1: the bot's token, its cursor, and what it is and is not told."""

import json

from conftest import BOT, STUDENT1, STUDENT2, log, member_id


def test_the_api_needs_the_token_and_ignores_the_gate(client, monkeypatch):
    assert client.get("/api/v1/events").status_code == 401
    assert client.get("/api/v1/events", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/v1/events", headers={"Authorization": "Basic " + BOT["Authorization"][7:]}).status_code == 401
    # Being a signed-in member, or the PI, is not a token.
    assert client.get("/api/v1/events", headers=STUDENT1).status_code == 401
    response = client.get("/api/v1/events", headers=BOT)  # no gate headers at all
    assert response.status_code == 200 and response.json() == {"events": [], "next": 0}
    assert client.get("/api/v1/events", headers=BOT).headers["content-type"].startswith("application/json")
    # With no token set on the server the API is off, whatever is sent.
    monkeypatch.delenv("READING_BOT_TOKEN")
    off = client.get("/api/v1/events", headers=BOT)
    assert off.status_code == 503 and "READING_BOT_TOKEN" in off.json()["error"]
    assert client.get("/api/v1/events", headers={"Authorization": "Bearer "}).status_code == 503


def test_the_bot_reads_events_with_a_cursor(client):
    for n in (1, 2, 3):
        log(client, n=n)
    first = client.get("/api/v1/events?limit=2", headers=BOT).json()
    assert [e["id"] for e in first["events"]] == [1, 2] and first["next"] == 2
    rest = client.get(f"/api/v1/events?after={first['next']}", headers=BOT).json()
    assert [e["type"] for e in rest["events"]] == ["goal.met", "paper.logged"]
    # Nothing new: the cursor comes back as it was sent.
    assert client.get(f"/api/v1/events?after={rest['next']}", headers=BOT).json() == {"events": [], "next": rest["next"]}
    assert client.get("/api/v1/events?after=nope", headers=BOT).status_code == 422


def test_the_leaderboard_for_the_bot(client):
    log(client, STUDENT1, n=1)
    week = client.get("/api/v1/leaderboard", headers=BOT).json()
    assert (week["period"], week["week"], week["lab_papers"], week["lab_feet"]) == ("week", "2026-03-02", 1, 120)
    assert [r["member"]["name"] for r in week["rows"]] == ["student1"]
    assert [r["member"]["name"] for r in week["unranked"]] == ["student2"] and week["unranked"][0]["rank"] is None
    assert client.get("/api/v1/leaderboard?period=all", headers=BOT).json()["rows"][0]["points"] == 12
    assert client.get("/api/v1/leaderboard?period=4w", headers=BOT).status_code == 400


def test_members_and_one_member_with_what_is_waiting_for_them(client):
    entry_id = log(client, STUDENT1, n=1, tag=[str(member_id("student2@example.edu"))])
    people = client.get("/api/v1/members", headers=BOT).json()["members"]
    one = next(p for p in people if p["name"] == "student1")
    assert (one["goal"], one["papers_this_week"], one["goal_met"], one["points"], one["feet"]) == (2, 1, False, 12, 120)
    assert (one["streak_weeks"], one["freeze_available"], one["peak"]["name"]) == (0, True, "Monte Testaccio")
    assert one["next_peak"]["feet"] > 120

    two = client.get(f"/api/v1/members/{member_id('student2@example.edu')}", headers=BOT).json()
    (waiting,) = two["tagged"]
    assert waiting["paper"]["title"] == "Synthetic Paper Number 1" and waiting["by"]["name"] == "student1"
    assert waiting["link"].endswith(f"/tools/reading/entry/{entry_id}")
    assert client.get("/api/v1/members/999", headers=BOT).status_code == 404


def test_must_reads_for_the_bot(client):
    log(client, STUDENT1, n=1, must_read="1")
    log(client, STUDENT2, n=1)
    (item,) = client.get("/api/v1/mustreads", headers=BOT).json()["mustreads"]
    assert (item["paper"]["doi"], item["flagged_by"], item["readers"]) == ("10.5555/test.0001", ["student1"], 2)


def test_no_answer_carries_an_email_a_reflection_or_the_genai_answer(client):
    log(client, STUDENT1, n=1, must_read="1", genai="used", genai_note="asked for a summary", tag=[str(member_id("student2@example.edu"))])
    log(client, STUDENT2, n=1)
    paths = ("/api/v1/events", "/api/v1/leaderboard", "/api/v1/leaderboard?period=all", "/api/v1/members", "/api/v1/members/1", "/api/v1/mustreads")
    everything = json.dumps([client.get(p, headers=BOT).json() for p in paths])
    for secret in ("example.edu", "nothing was measured twice", "asked for a summary", "genai"):
        assert secret not in everything, secret
