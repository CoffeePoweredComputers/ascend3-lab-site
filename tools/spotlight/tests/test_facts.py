"""The paper is read once into a fact sheet, and is not kept."""

from conftest import PAPER, S1, S2, SENTINEL, flash, make_kit, make_pdf, sheet_form, stored

from spotlight import db, pdftext, repo


def test_reading_a_pdf_fills_the_sheet_and_marks_each_quote(client):
    kit = make_kit(client, S1, pdf=make_pdf())
    k = stored(kit)
    assert k["sheet"]["finding"].startswith("Mock finding") and not k["confirmed"]
    assert [r["check"] for r in k["sheet"]["results"]] == ["found", "found", "missing"]
    with db.db() as conn:
        run = repo.job(conn, kit, "facts")
    assert run["status"] == "ready" and "2 of 3 quotes were found" in run["detail"]
    page = client.get(f"/kit/{kit}/facts", headers=S1).text
    assert "Quote found in the paper" in page and "Quote not found in the paper" in page and "Not confirmed yet" in page


def test_nothing_of_the_paper_is_left_on_disk(client, data_dir):
    make_kit(client, S1, pdf=make_pdf())
    assert SENTINEL in pdftext.extract(make_pdf())  # the word really is in the paper that was read
    kept = [path for path in data_dir.rglob("*") if path.is_file() and SENTINEL.encode() in path.read_bytes()]
    assert kept == []
    assert not list(data_dir.rglob("*.pdf"))


def test_saving_the_sheet_is_confirming_it(client):
    kit = make_kit(client, S1, pdf=make_pdf())
    assert "Confirm the fact sheet first" in flash(client.post(f"/kit/{kit}/accepted/write", data={"as": "student1@example.edu"}, headers=S1))
    assert client.post(f"/kit/{kit}/facts", data=sheet_form(stored(kit)), headers=S2).status_code == 303
    k = stored(kit)
    assert k["confirmed"] and k["facts_confirmed_by"] == "student2@example.edu"
    assert k["facts_version"] == 1  # confirming what the model wrote is not a change
    assert "Confirmed by student2@example.edu" in client.get(f"/kit/{kit}/facts", headers=S1).text


def test_a_quote_someone_changes_can_no_longer_be_called_checked(client):
    kit = make_kit(client, S1, pdf=make_pdf())
    k = stored(kit)
    quotes = [r["quote"] for r in k["sheet"]["results"]]
    quotes[1] = "A sentence I typed myself."
    client.post(f"/kit/{kit}/facts", data=sheet_form(k, result_quote=quotes, finding="A finding I rewrote."), headers=S1)
    k = stored(kit)
    assert [r["check"] for r in k["sheet"]["results"]] == ["found", "typed", "missing"]
    assert k["facts_version"] == 2 and k["sheet"]["finding"] == "A finding I rewrote."


def test_the_sheet_can_be_filled_in_by_hand_and_needs_a_finding(client):
    kit = make_kit(client, S1)
    form = {"finding": "", "result_text": ["One result."], "result_quote": [""]}
    assert "needs the main finding" in flash(client.post(f"/kit/{kit}/facts", data=form, headers=S1))
    client.post(f"/kit/{kit}/facts", data={**form, "finding": "Typed by a person."}, headers=S1)
    k = stored(kit)
    assert k["confirmed"] and k["sheet"]["results"] == [{"text": "One result.", "quote": "", "check": ""}]


def test_reading_again_replaces_the_sheet_and_it_has_to_be_confirmed_again(client):
    kit = make_kit(client, S1, pdf=make_pdf())
    client.post(f"/kit/{kit}/facts", data=sheet_form(stored(kit), finding="Mine."), headers=S1)
    assert client.post(f"/kit/{kit}/facts/read", files={"pdf": ("paper.pdf", make_pdf(), "application/pdf")}, headers=S1).status_code == 303
    k = stored(kit)
    assert not k["confirmed"] and k["sheet"]["finding"].startswith("Mock finding") and k["facts_version"] == 3


def test_a_file_that_cannot_be_read_says_why_and_changes_nothing(client):
    kit = make_kit(client, S1, pdf=make_pdf())
    for data, why in ((b"not a pdf at all", "not a PDF"), (make_pdf(["Too short."]), "No text could be read"), (b"%PDF-1.4\ngarbage", "could not be read")):
        client.post(f"/kit/{kit}/facts/read", files={"pdf": ("paper.pdf", data, "application/pdf")}, headers=S1)
        with db.db() as conn:
            run = repo.job(conn, kit, "facts")
        assert run["status"] == "failed" and why in run["detail"], why
        assert why in client.get(f"/kit/{kit}/facts", headers=S1).text
    assert stored(kit)["sheet"]["finding"].startswith("Mock finding")
    assert "Choose the paper's PDF, or describe" in flash(client.post(f"/kit/{kit}/facts/read", data={}, headers=S1))


def test_without_a_model_the_pdf_is_not_read_and_the_page_says_so(client, monkeypatch):
    monkeypatch.delenv("SPOTLIGHT_LLM_BASE_URL")
    kit = make_kit(client, S1, pdf=make_pdf())
    assert stored(kit)["sheet"]["finding"] == ""
    page = client.get(f"/kit/{kit}/facts", headers=S1).text
    assert "No model is set up" in page and 'type="file"' not in page
    assert "No model is set up" in flash(client.post(f"/kit/{kit}/facts/read", files={"pdf": ("p.pdf", make_pdf(), "application/pdf")}, headers=S1))


def test_a_quote_is_found_whatever_the_pdf_did_to_its_spacing():
    paper = pdftext.squash("Students who traced their pro-\ngrams  by hand ﬁxed “twice” as many mistakes.")
    assert pdftext.found("students who traced their programs by hand fixed \"twice\" as many mistakes", paper)
    assert not pdftext.found("students who traced their programs found three times as many", paper)
    assert not pdftext.found("by hand", paper)  # too short to mean anything
    assert not pdftext.found("", paper)


def test_a_model_that_finds_no_result_fails_rather_than_storing_an_empty_sheet():
    try:
        repo.read_sheet({"finding": "", "results": [{"text": "x", "quote": "y"}]}, " ".join(PAPER))
    except RuntimeError as error:
        assert "by hand" in str(error)
    else:
        raise AssertionError("an empty finding was accepted")
