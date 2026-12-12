"""Must-reads, tags, and the one flat credit for a recommendation that was read."""

from conftest import STUDENT1, STUDENT2, STUDENT3, events_of, log, member_id, paper_form, standing


def join3(client):
    assert client.post("/join", data={"goal": "2"}, headers=STUDENT3).status_code == 303


def test_a_must_read_someone_else_reads_is_five_points_to_whoever_flagged_it(client):
    log(client, STUDENT1, n=1, must_read="1")
    assert standing("student1@example.edu").points == 12  # flagging earns nothing by itself
    page = client.get("/must-reads", headers=STUDENT2).text
    assert "Synthetic Paper Number 1" in page and "Log my read" in page
    log(client, STUDENT2, n=1)
    assert standing("student1@example.edu").points == 12 + 5
    assert standing("student2@example.edu").points == 12  # the reader gets no bonus
    (event,) = events_of("recommendation.read")
    assert (event["data"]["via"], event["data"]["points"], event["data"]["recommender"]["name"]) == ("mustread", 5, "student1")
    assert "Log my read" not in client.get("/must-reads", headers=STUDENT2).text


def test_a_tag_is_five_points_too_and_shows_on_the_tagged_readers_front_page(client):
    log(client, STUDENT1, n=1, tag=[str(member_id("student2@example.edu"))])
    front = client.get("/", headers=STUDENT2).text
    assert "Tagged for you" in front and "student1 thinks you should read it" in front
    assert "Synthetic Paper Number 1" in client.get("/feed?show=tagged", headers=STUDENT2).text
    assert "Synthetic Paper Number 1" not in client.get("/feed?show=tagged", headers=STUDENT1).text
    log(client, STUDENT2, n=1)
    assert standing("student1@example.edu").points == 12 + 5
    assert events_of("recommendation.read")[0]["data"]["via"] == "tag"
    assert "Tagged for you" not in client.get("/", headers=STUDENT2).text


def test_one_credit_per_paper_and_reader_even_when_tagged_and_flagged(client):
    log(client, STUDENT1, n=1, must_read="1", tag=[str(member_id("student2@example.edu"))])
    log(client, STUDENT2, n=1)
    assert standing("student1@example.edu").points == 12 + 5


def test_recommendation_credit_stops_at_fifteen_a_week(client):
    join3(client)
    for n in (1, 2):
        log(client, STUDENT1, n=n, must_read="1")
    for who in (STUDENT2, STUDENT3):
        for n in (1, 2):
            log(client, who, n=n)
    assert standing("student1@example.edu").points == 2 * 12 + 20 + 15  # four credits, three count
    assert [e["data"]["points"] for e in events_of("recommendation.read")] == [5, 5, 5, 0]


def test_flagging_after_someone_has_read_it_earns_nothing(client, clock):
    entry_id = log(client, STUDENT1, n=1)
    log(client, STUDENT2, n=1)
    clock.set("2026-03-04T10:05")
    assert client.post(f"/entry/{entry_id}/edit", data=paper_form(1, must_read="1"), headers=STUDENT1).status_code == 303
    assert standing("student1@example.edu").points == 12
    assert len(events_of("mustread.flagged")) == 1


def test_up_to_three_tags_never_yourself_and_they_stay(client):
    join3(client)
    client.post("/join", data={"goal": "1"}, headers={**STUDENT3, "X-Tool-User": "student4@example.edu"})
    client.post("/join", data={"goal": "1"}, headers={**STUDENT3, "X-Tool-User": "student5@example.edu"})
    ids = [str(member_id(f"student{k}@example.edu")) for k in (1, 2, 3, 4, 5)]
    too_many = client.post("/log", data=paper_form(1, tag=ids[1:]), headers=STUDENT1)
    assert too_many.status_code == 400 and "Tag up to 3" in too_many.text
    entry_id = log(client, STUDENT1, n=1, tag=[ids[0], ids[1]])  # yourself is dropped
    assert [e["data"]["tagged"]["name"] for e in events_of("member.tagged")] == ["student2"]
    # Adding two more later is fine; a fourth is not; and leaving one unticked does not remove it.
    assert client.post(f"/entry/{entry_id}/edit", data=paper_form(1, tag=[ids[2], ids[3]]), headers=STUDENT1).status_code == 303
    assert client.post(f"/entry/{entry_id}/edit", data=paper_form(1, tag=[ids[4]]), headers=STUDENT1).status_code == 400
    assert len(events_of("member.tagged")) == 3
    page = client.get(f"/entry/{entry_id}", headers=STUDENT2).text
    assert all(f"for student{k}" in page for k in (2, 3, 4))


def test_must_reads_list_who_flagged_and_how_many_read(client):
    log(client, STUDENT1, n=1, must_read="1", note="Start here.")
    log(client, STUDENT2, n=1, must_read="1")
    log(client, STUDENT1, n=2)
    page = client.get("/must-reads", headers=STUDENT1).text
    assert "2 readers" in page and "Start here." in page and "Synthetic Paper Number 2" not in page
    assert "Synthetic Paper Number 2" not in client.get("/feed?show=mustreads", headers=STUDENT1).text
