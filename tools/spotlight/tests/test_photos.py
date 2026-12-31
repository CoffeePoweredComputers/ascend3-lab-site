"""The photo bank: pictures for a paper, uploaded by the people on it."""

from conftest import OUTSIDER, PI, S1, S2, flash, kit_form, make_kit, ready_kit
from spotlight import config, db, repo

PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 64
JPG = b"\xff\xd8\xff\xe0" + b"j" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"w" * 64


def upload(client, kit, who, *files):
    return client.post(f"/kit/{kit}/photos", files=[("photo", f) for f in files], headers=who)


def bank(kit):
    with db.db() as conn:
        return repo.photos(conn, kit)


def both(client):
    return make_kit(client, S1, author_email=["student1@example.edu", "student2@example.edu"], author_role=["first", "coauthor"])


def test_anyone_on_the_paper_adds_pictures_and_everyone_on_it_gets_them_back(client, data_dir):
    kit = both(client)
    assert upload(client, kit, S1, ("talk.png", PNG, "image/png"), ("poster.jpeg", JPG, "image/jpeg")).status_code == 303
    assert upload(client, kit, S2, ("figure.webp", WEBP, "image/webp")).status_code == 303
    rows = bank(kit)
    assert [(r["name"], r["kind"], r["uploaded_by"]) for r in rows] == [
        ("figure.webp", "webp", "student2@example.edu"), ("poster.jpeg", "jpg", "student1@example.edu"), ("talk.png", "png", "student1@example.edu"),
    ]
    assert sorted(p.name for p in (data_dir / "photos" / str(kit)).iterdir()) == sorted(f"{r['id']}.{r['kind']}" for r in rows)
    page = client.get(f"/kit/{kit}/photos", headers=S2).text
    assert "talk.png" in page and "3 of 30" in page and "photos/ (3)" in page
    shown = client.get(f"/kit/{kit}/photos/{rows[2]['id']}", headers=S2)
    assert shown.content == PNG and shown.headers["content-type"] == "image/png" and shown.headers["x-content-type-options"] == "nosniff"
    saved = client.get(f"/kit/{kit}/photos/{rows[1]['id']}?save=1", headers=PI)
    assert saved.content == JPG and saved.headers["content-disposition"] == 'attachment; filename="poster.jpeg"'


def test_a_file_is_what_its_first_bytes_say_whatever_it_is_called(client, data_dir):
    kit = both(client)
    said = flash(upload(client, kit, S1, ("fine.png", PNG, "image/png"), ("page.png", b"<html><script>alert(1)</script>", "image/png")))
    assert "page.png is not a PNG, JPEG or WebP" in said
    assert not bank(kit) and not list((data_dir / "photos" / str(kit)).glob("*"))  # all or none: the good one is not kept either
    assert "is not a PNG" in flash(upload(client, kit, S1, ("drawing.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml")))
    upload(client, kit, S1, ('../../evil"\r\nX: y.png', PNG, "text/html"))
    row = bank(kit)[0]
    shown = client.get(f"/kit/{kit}/photos/{row['id']}?save=1", headers=S1)
    assert shown.headers["content-type"] == "image/png" and "\r" not in shown.headers["content-disposition"]
    assert shown.headers["content-disposition"].count('"') == 2 and "/" not in shown.headers["content-disposition"]
    assert repo.photo_path(row).parent == data_dir / "photos" / str(kit)


def test_a_kit_holds_so_many_pictures_of_so_many_bytes(client, monkeypatch):
    kit = both(client)
    monkeypatch.setattr(repo, "MAX_PHOTOS", 2)
    monkeypatch.setattr(repo, "MAX_PHOTO", 100)
    assert "is over 10 MB" in flash(upload(client, kit, S1, ("big.png", PNG + b"x" * 100, "image/png")))
    upload(client, kit, S1, ("a.png", PNG, "image/png"), ("b.png", PNG, "image/png"))
    assert "This one has 2" in flash(upload(client, kit, S1, ("c.png", PNG, "image/png")))
    assert len(bank(kit)) == 2


def test_only_people_on_the_kit_see_its_pictures_and_only_some_delete_them(client):
    kit = both(client)
    other = make_kit(client, S2, title="Another Paper", author_email=["student2@example.edu"], author_role=["first"])
    upload(client, kit, S2, ("mine.png", PNG, "image/png"))
    upload(client, other, S2, ("theirs.png", PNG, "image/png"))
    mine, theirs = bank(kit)[0]["id"], bank(other)[0]["id"]
    assert client.get(f"/kit/{kit}/photos/{mine}", headers=OUTSIDER).status_code in (403, 404)
    assert client.get(f"/kit/{other}/photos/{theirs}", headers=S1).status_code == 404   # not on that paper
    assert client.get(f"/kit/{kit}/photos/{theirs}", headers=S1).status_code == 404     # nor through a kit they are on
    assert upload(client, other, S1, ("x.png", PNG, "image/png")).status_code == 404
    assert "not in this kit" in flash(client.post(f"/kit/{kit}/photos/{theirs}/delete", headers=S1))
    assert len(bank(other)) == 1

    upload(client, kit, S1, ("first.png", PNG, "image/png"))
    firsts = bank(kit)[0]["id"]
    assert "Only whoever uploaded" in flash(client.post(f"/kit/{kit}/photos/{firsts}/delete", headers=S2))  # a co-author, not the uploader or the maker
    assert len(bank(kit)) == 2
    assert client.post(f"/kit/{kit}/photos/{mine}/delete", headers=S1).status_code == 303     # whoever made the kit
    assert client.post(f"/kit/{kit}/photos/{firsts}/delete", headers=PI).status_code == 303   # the PI
    assert not bank(kit)


def test_deleting_a_picture_or_the_kit_takes_the_files_too(client, data_dir):
    kit = both(client)
    upload(client, kit, S1, ("a.png", PNG, "image/png"), ("b.png", PNG, "image/png"))
    folder = data_dir / "photos" / str(kit)
    client.post(f"/kit/{kit}/photos/{bank(kit)[0]['id']}/delete", headers=S1)
    assert len(list(folder.iterdir())) == 1
    client.post(f"/kit/{kit}/delete", data={"sure": "yes"}, headers=S1)
    assert not folder.exists() and not bank(kit)
