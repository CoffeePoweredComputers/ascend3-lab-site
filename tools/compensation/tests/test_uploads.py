"""The participant's confirmation: what is accepted, how it is kept, how it comes back."""

import io

from conftest import PDF, PI, STUDENT1, file_entry, state_of, upload
from PIL import Image

from compensation import db, uploads


def paid_entry(client, **changes) -> int:
    entry_id = file_entry(client, **changes)
    client.post(f"/e/{entry_id}/paid", headers=PI)
    return entry_id


def image(fmt: str, exif: bool = False, size=(40, 30)) -> bytes:
    out = io.BytesIO()
    picture = Image.new("RGB", size, "navy")
    if exif:
        tags = Image.Exif()
        tags[0x010F] = "Example Phone Maker"   # Make
        tags[0x0132] = "2026:01:15 10:00:00"   # DateTime
        picture.save(out, fmt, exif=tags)
    else:
        picture.save(out, fmt)
    return out.getvalue()


def stored(data_dir, entry_id: int) -> list:
    return sorted((data_dir / "docs").glob(f"{entry_id}-*"))


def test_a_pdf_closes_the_entry_and_comes_back_only_as_a_download(client, data_dir):
    entry_id = paid_entry(client)
    assert upload(client, entry_id).status_code == 303
    assert state_of(entry_id) == "closed"

    response = client.get(f"/e/{entry_id}/doc/1", headers=STUDENT1)
    assert response.content == PDF
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == f'attachment; filename="confirmation-{entry_id}.pdf"'
    assert response.headers["content-security-policy"] == "sandbox; default-src 'none'"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_the_file_is_kept_under_a_name_of_ours(client, data_dir):
    entry_id = paid_entry(client)
    upload(client, entry_id, name="../../etc/passwd<script>.pdf")
    (path,) = stored(data_dir, entry_id)
    assert path.parent == data_dir / "docs" and path.suffix == ".pdf" and len(path.stem) == len(str(entry_id)) + 33
    with db.db() as conn:
        doc = conn.execute("SELECT * FROM document WHERE entry_id = ?", (entry_id,)).fetchone()
    # Only the last part of what they called it is remembered, and it is shown escaped.
    assert doc["original_name"] == "passwd<script>.pdf"
    page = client.get(f"/e/{entry_id}", headers=STUDENT1).text
    assert "passwd&lt;script&gt;.pdf" in page and "passwd<script>" not in page


def test_what_a_file_is_comes_from_its_bytes_not_its_name(client, data_dir):
    entry_id = paid_entry(client)
    for data, name in ((b"<html><script>alert(1)</script></html>", "confirmation.pdf"), (b"MZ\x90\x00", "confirmation.png"), (b"", "confirmation.pdf")):
        response = upload(client, entry_id, data=data, name=name)
        assert "error=" in response.headers["location"], name
    assert state_of(entry_id) == "awaiting_confirmation"
    assert stored(data_dir, entry_id) == []
    # A PNG called .pdf is a PNG.
    assert upload(client, entry_id, data=image("PNG"), name="confirmation.pdf").status_code == 303
    assert client.get(f"/e/{entry_id}/doc/1", headers=STUDENT1).headers["content-type"] == "image/png"


def test_something_that_only_starts_like_an_image_is_refused(client, data_dir):
    entry_id = paid_entry(client)
    response = upload(client, entry_id, data=b"\x89PNG\r\n\x1a\n" + b"not really a picture", name="shot.png")
    assert "could%20not%20be%20read" in response.headers["location"]
    assert stored(data_dir, entry_id) == []


def test_a_photo_loses_its_exif(client, data_dir):
    original = image("JPEG", exif=True)
    assert Image.open(io.BytesIO(original)).getexif()[0x010F] == "Example Phone Maker"
    entry_id = paid_entry(client)
    assert upload(client, entry_id, data=original, name="photo.jpg").status_code == 303
    (path,) = stored(data_dir, entry_id)
    kept = Image.open(path)
    assert kept.format == "JPEG" and kept.size == (40, 30)
    assert dict(kept.getexif()) == {}
    assert b"Example Phone Maker" not in path.read_bytes()


def test_a_huge_picture_is_scaled_down(client, data_dir):
    entry_id = paid_entry(client)
    upload(client, entry_id, data=image("PNG", size=(6000, 300)), name="wide.png")
    (path,) = stored(data_dir, entry_id)
    assert Image.open(path).size == (uploads.MAX_SIDE, 150)


def test_an_upload_over_the_limit_is_refused(client, data_dir):
    entry_id = paid_entry(client)
    too_big = b"%PDF-" + b"0" * (uploads.MAX_BYTES + 200_000)
    assert upload(client, entry_id, data=too_big).status_code == 413
    assert state_of(entry_id) == "awaiting_confirmation"
    assert stored(data_dir, entry_id) == []


def test_the_limit_is_counted_as_the_upload_arrives(client, data_dir):
    """A body sent in pieces declares no length, so there is nothing to check
    up front: the count has to happen while it streams in."""
    entry_id = paid_entry(client)
    boundary = "----made-up-boundary"

    def pieces():
        yield f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="big.pdf"\r\nContent-Type: application/pdf\r\n\r\n%PDF-'.encode()
        for _ in range(uploads.MAX_BYTES // 65536 + 8):
            yield b"0" * 65536
        yield f"\r\n--{boundary}--\r\n".encode()

    response = client.post(
        f"/e/{entry_id}/upload",
        content=pieces(),
        headers={**STUDENT1, "Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    assert "content-length" not in response.request.headers
    assert response.status_code == 413
    assert "too large" in response.text
    assert state_of(entry_id) == "awaiting_confirmation"
    assert stored(data_dir, entry_id) == []


def test_a_confirmation_is_uploaded_only_after_payment_and_only_where_one_is_needed(client, data_dir):
    pending = file_entry(client)
    assert "after%20the%20PI%20has%20marked" in upload(client, pending).headers["location"]
    assert state_of(pending) == "pending"

    amazon = paid_entry(client, participant_id="P-TEST-002", comp_type="amazon")
    assert "need%20no%20confirmation" in upload(client, amazon).headers["location"]
    assert stored(data_dir, pending) == stored(data_dir, amazon) == []


def test_the_wrong_file_can_be_replaced_and_the_old_one_is_kept(client, data_dir):
    entry_id = paid_entry(client)
    upload(client, entry_id)
    assert upload(client, entry_id, data=image("PNG"), name="the-right-one.png").status_code == 303
    assert state_of(entry_id) == "closed"
    with db.db() as conn:
        docs = conn.execute("SELECT mime, superseded_at FROM document WHERE entry_id = ? ORDER BY id", (entry_id,)).fetchall()
        actions = [r["action"] for r in conn.execute("SELECT action FROM event WHERE entry_id = ? ORDER BY id", (entry_id,))]
    assert [(d["mime"], bool(d["superseded_at"])) for d in docs] == [("application/pdf", True), ("image/png", False)]
    assert actions[-2:] == ["uploaded confirmation", "replaced confirmation"]
    assert len(stored(data_dir, entry_id)) == 2
    assert "replaced" in client.get(f"/e/{entry_id}", headers=PI).text


def test_the_pi_can_upload_for_a_student(client):
    entry_id = paid_entry(client)
    assert upload(client, entry_id, who=PI).status_code == 303
    assert state_of(entry_id) == "closed"


def test_a_document_belongs_to_its_entry(client):
    first = paid_entry(client)
    second = paid_entry(client, participant_id="P-TEST-002")
    upload(client, first)
    assert client.get(f"/e/{second}/doc/1", headers=STUDENT1).status_code == 404
    assert client.get(f"/e/{first}/doc/2", headers=STUDENT1).status_code == 404
