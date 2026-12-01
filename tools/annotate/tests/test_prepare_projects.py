"""Turning what teams handed in into a bundle: which file is whose, the links
a file carries, and what must never leave the developer's machine."""

import io
import json
import shutil
import zipfile

import pytest
from PIL import Image

from annotate import import_projects, prepare_projects as prepare

# Made up: nothing here is a real submitter, id or upload.
CANVAS_ID, UPLOAD_ID, NAME = "111111", "22222222", "Ada Lovelace"


def pdf(pages: int, link: str = "") -> bytes:
    """A small PDF with that many pages, and optionally one link annotation."""
    out = io.BytesIO()
    sheets = [Image.new("RGB", (640, 360), (240, 240, 240 - 20 * n)) for n in range(pages)]
    sheets[0].save(out, "PDF", save_all=True, append_images=sheets[1:])
    data = out.getvalue()
    return data + (f"\n% /A << /S /URI /URI ({link}) >>\n".encode() if link else b"")


def pptx(link: str) -> bytes:
    """Not a real deck: only the part of one that holds a slide's links."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("ppt/slides/_rels/slide1.xml.rels", f'<Relationships><Relationship Target="{link}" TargetMode="External"/></Relationships>')
    return out.getvalue()


@pytest.fixture()
def handed_in(tmp_path):
    """A spreadsheet and a zip in the shape the course gives them."""
    sheet = tmp_path / "projects.csv"
    sheet.write_text(
        "Project Number,Project,Concepts Covered,Submission (link),Project Type,Notes,Links Inside Submission,Original File Name\n"
        f'1,Project 1," Class design,   testing",deck.pdf,,,,group1_{CANVAS_ID}_{UPLOAD_ID}_deck.pdf\n'
        f'12,Project 1,Class design,Link submission (.html),,,https://example.org/a ; https://github.com/someone/thing.git,group12_LATE_{CANVAS_ID}_link.html\n'
        f'3,Project 2,Generics,two files,,,,"group3_{CANVAS_ID}_{UPLOAD_ID}_b.pdf"\n'
        f'7,Project 2,Generics,Link submission (.html),,,https://www.canva.com/design/abc/edit,group7_{CANVAS_ID}_link.html\n',
        encoding="utf-8",
    )
    files = tmp_path / "files.zip"
    with zipfile.ZipFile(files, "w") as archive:
        archive.writestr(f"Deliverables/Project 1/group1_{CANVAS_ID}_{UPLOAD_ID}_deck.pdf", pdf(3, "https://github.com/team/repo"))
        archive.writestr(f"Deliverables/Project 1/group12_LATE_{CANVAS_ID}_link.html", f"<title>{NAME}</title>")
        archive.writestr(f"Deliverables/Project 2/group3_{CANVAS_ID}_22222224_b.pdf", pdf(1))
        archive.writestr(f"Deliverables/Project 2/group3_{CANVAS_ID}_22222223_a.pdf", pdf(2))
        archive.writestr(f"Deliverables/Project 2/group7_{CANVAS_ID}_link.html", f"<title>{NAME}</title>")
    return sheet, files


def test_rows_are_keyed_by_project_and_team(handed_in):
    rows = prepare.rows_of(handed_in[0])
    assert [r["key"] for r in rows] == ["p1-g001", "p1-g012", "p2-g003", "p2-g007"]
    assert rows[0]["concepts"] == "Class design, testing"
    assert rows[1]["links"] == ["https://example.org/a", "https://github.com/someone/thing.git"]


def test_files_are_matched_by_folder_and_team_and_link_pages_are_never_opened(handed_in):
    files = prepare.files_of(handed_in[1])
    assert sorted(files) == ["p1-g001", "p2-g003"]  # the .html pages are not among them
    # A team's files in the order they were uploaded, whatever order the zip lists them in.
    assert [len(read()) for _, read in files["p2-g003"]] == [len(pdf(2)), len(pdf(1))]


def test_links_are_read_from_slides_and_pdfs():
    assert prepare.links_in(pdf(1, "https://github.com/a/b"), ".pdf") == ["https://github.com/a/b"]
    assert prepare.links_in(pptx("https://example.org/x?a=1&amp;b=2"), ".pptx") == ["https://example.org/x?a=1&b=2"]
    assert prepare.links_in(b"not a zip", ".pptx") == []
    assert prepare.clean_links(["https://a.example/x).", "javascript:alert(1)", "https://a.example/x", "ftp://a.example"]) == ["https://a.example/x"]


def test_a_repository_is_recognised_and_slides_behind_a_link_are_told_apart():
    assert prepare.repo_of(["https://example.org", "https://github.com/someone/thing.git", "https://github.com/x/y"]) == "https://github.com/someone/thing"
    assert prepare.repo_of(["https://github.com/someone/thing/tree/main/src"]) == "https://github.com/someone/thing"
    assert prepare.repo_of(["https://github.com/someone"]) is None
    assert prepare.deck_behind("https://docs.google.com/presentation/d/abc-1_2/edit") == "https://docs.google.com/presentation/d/abc-1_2/export/pdf"
    assert prepare.deck_behind("https://www.canva.com/design/abc/edit") == ""  # by hand only
    assert prepare.deck_behind("https://github.com/someone/thing") is None


@pytest.mark.skipif(not (shutil.which("pdftoppm") and shutil.which("soffice")), reason="needs LibreOffice and poppler, as a developer's machine has")
def test_a_bundle_holds_pages_and_nothing_that_names_a_student(handed_in, tmp_path, data_dir):
    out = tmp_path / "out"
    report = prepare.prepare(*handed_in, out, online=False)
    assert (report["rows"], report["ready"], report["pages"]) == (4, 3, 6)
    assert report["held"] == ["p2-g007: slides to export by hand: https://www.canva.com/design/abc/edit"]
    manifest = json.loads((out / "bundle" / "manifest.json").read_text())
    by_key = {e["key"]: e for e in manifest["items"]}
    assert by_key["p1-g001"]["pages"] == 3 and by_key["p1-g001"]["links"] == ["https://github.com/team/repo"]
    assert by_key["p2-g003"]["pages"] == 3  # both files, one after the other
    assert by_key["p1-g012"]["pages"] == 0 and len(by_key["p1-g012"]["links"]) == 2  # a link submission with no slides to fetch
    assert sorted(p.name for p in (out / "bundle" / "items" / "p1-g001").iterdir()) == ["p01.jpg", "p02.jpg", "p03.jpg", "t01.jpg", "t02.jpg", "t03.jpg"]
    assert not (out / "bundle" / "items" / "p2-g007").exists()
    # Nothing in what is sent to the server says who handed it in.
    sent = "".join(str(p.relative_to(out)) for p in (out / "bundle").rglob("*")) + (out / "bundle" / "manifest.json").read_text()
    for secret in (CANVAS_ID, UPLOAD_ID, NAME, "LATE", "deck.pdf"):
        assert secret not in sent, secret

    # A second run converts nothing again, and an export made by hand releases the one held back.
    (out / "overrides" / "p2-g007.pdf").write_bytes(pdf(2))
    again = prepare.prepare(*handed_in, out, online=False)
    assert (again["ready"], again["held"], again["from_overrides"]) == (4, [], 1)

    # And the importer takes what this made.
    loaded = import_projects.run(out / "bundle", "from-prepare", "x", "Term")
    assert (loaded["items_new"], loaded["held_back"]) == (4, 0)
