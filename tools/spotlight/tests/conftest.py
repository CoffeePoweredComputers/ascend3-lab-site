"""Point the tool at a throwaway data directory before any app module loads.

Everyone here is made up. People are @example.edu, and papers are invented
titles under the 10.5555 DOI prefix, which is reserved for examples. The model
is the mock in spotlight/llm.py, and jobs run inside the request.
"""

import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ["SPOTLIGHT_DATA_DIR"] = tempfile.mkdtemp(prefix="spotlight-tests-")
os.environ["SPOTLIGHT_PI_EMAIL"] = "pi@example.edu"
os.environ["SPOTLIGHT_SCHEDULER"] = "off"   # reminders are run by hand, at a chosen time
os.environ["SPOTLIGHT_JOBS"] = "inline"
os.environ["SPOTLIGHT_LLM_BASE_URL"] = "mock"
os.environ["SPOTLIGHT_MAIL_DOMAIN"] = "example.edu"
for name in ("SPOTLIGHT_DEV_USER", "TOOL_ROOT_PATH", "SPOTLIGHT_LLM_API_KEY"):
    os.environ.pop(name, None)

# A word that is in the paper and in none of the sentences the mock model quotes.
# If it turns up anywhere under the data directory, the paper's text was kept.
SENTINEL = "ZEBRAQUARTZ"
PAPER = [
    "Tracing by Hand: An Invented Study of How Novices Find Their Own Bugs.",
    "Students who traced their programs by hand found twice as many of their own mistakes as students who did not.",
    "We compared two made-up sections of one introductory course over a single term, with 212 students in all.",
    f"The effect was largest for loops, a result we call the {SENTINEL} effect for want of a better name.",
    "This work was supported by an invented grant from the Example Science Foundation, award 0000000.",
    "Limitations include a single institution and a single term, so the size of the effect should be read with care.",
]


class Clock:
    """The tool's clock, set in UTC."""

    def __init__(self):
        self.set("2027-01-12T15:00")

    def set(self, utc: str) -> None:
        self.now = datetime.fromisoformat(utc).replace(tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture()
def clock(monkeypatch):
    from spotlight import clock as tool_clock

    c = Clock()
    monkeypatch.setattr(tool_clock, "now", c)
    return c


@pytest.fixture()
def data_dir(tmp_path, monkeypatch, clock):
    """A fresh, migrated data directory for one test."""
    monkeypatch.setenv("SPOTLIGHT_DATA_DIR", str(tmp_path))
    from spotlight import db, llm

    db.init()
    llm.SEEN.clear()
    return tmp_path


@pytest.fixture()
def client(data_dir):
    from fastapi.testclient import TestClient

    from spotlight.main import app

    return TestClient(app, follow_redirects=False)


def as_user(email: str, role: str = "member") -> dict:
    """The headers nginx sets from the gate's answer, on a request a browser
    made from one of the tool's own pages."""
    return {"X-Tool-User": email, "X-Tool-Uid": "uid-" + email, "X-Tool-Role": role, "Sec-Fetch-Site": "same-origin"}


PI = as_user("pi@example.edu", "admin")
S1 = as_user("student1@example.edu")
S2 = as_user("student2@example.edu")
OUTSIDER = as_user("outsider@example.edu")              # a lab member who is on no kit
OTHER_ADMIN = as_user("admin2@example.edu", "admin")    # a site admin who is not the PI


def make_pdf(lines=PAPER) -> bytes:
    """A real one-page PDF with these lines of text, small enough to read here."""
    def escaped(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    stream = ("BT /F1 10 Tf 40 750 Td 14 TL\n" + "\n".join(f"({escaped(line)}) Tj T*" for line in lines) + "\nET").encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += str(number).encode() + b" 0 obj\n" + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 " + str(len(objects) + 1).encode() + b"\n0000000000 65535 f \n"
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += b"trailer\n<< /Size " + str(len(objects) + 1).encode() + b" /Root 1 0 R >>\nstartxref\n" + str(xref).encode() + b"\n%%EOF\n"
    return out


def kit_form(**changes) -> dict:
    """An invented paper with two lab members on it."""
    form = {
        "title": "Tracing by Hand: An Invented Study",
        "authors": "Student One, Student Two, Outside Person, Pat Investigator",
        "venue": "Invented Conference 2027",
        "year": "2027",
        "doi": "10.5555/test.0001",
        "paper_url": "https://example.org/paper",
        "author_email": ["student1@example.edu", "student2@example.edu"],
        "author_role": ["first", "coauthor"],
        "credit_name": ["Outside Person"],
        "credit_x": ["@outside_p"],
        "credit_bluesky": [""],
    }
    form.update(changes)
    return form


def kit_id_of(response) -> int:
    assert response.status_code == 303, response.text
    return int(re.search(r"/kit/(\d+)", response.headers["location"]).group(1))


def make_kit(client, who=S1, pdf=None, **changes) -> int:
    files = {"pdf": ("paper.pdf", pdf, "application/pdf")} if pdf else None
    return kit_id_of(client.post("/new", data=kit_form(**changes), files=files, headers=who))


def sheet_form(kit: dict, **changes) -> dict:
    """The fact sheet page's form, as the page shows it for this kit."""
    sheet = kit["sheet"]
    form = {
        "finding": sheet["finding"], "studied": sheet["studied"], "method": sheet["method"], "matters": sheet["matters"], "funder": sheet["funder"],
        "result_text": [r["text"] for r in sheet["results"]], "result_quote": [r["quote"] for r in sheet["results"]],
    }
    form.update(changes)
    return form


def stored(kit_id: int) -> dict:
    """The kit as the PI would open it."""
    from spotlight import db, repo
    from spotlight.auth import User

    with db.db() as conn:
        return repo.open_kit(conn, User("pi@example.edu", "", True), kit_id)


def ready_kit(client, who=S1, **changes) -> int:
    """A kit whose paper has been read and whose fact sheet is confirmed."""
    kit_id = make_kit(client, who, pdf=make_pdf(), **changes)
    model = os.environ.pop("SPOTLIGHT_LLM_BASE_URL")  # off for the confirming, so no posts are written by it
    try:
        assert client.post(f"/kit/{kit_id}/facts", data=sheet_form(stored(kit_id)), headers=who).status_code == 303
    finally:
        os.environ["SPOTLIGHT_LLM_BASE_URL"] = model
    assert stored(kit_id)["confirmed"]
    return kit_id


def drafts_of(kit_id: int, key: str, moment: str = "accepted") -> dict:
    from spotlight import db, repo

    kit = stored(kit_id)  # first, and on its own: a transaction holds the write lock
    with db.db() as conn:
        return repo.drafts(conn, kit, key, moment)


def flash(response) -> str:
    """What the page the person is sent to will say."""
    from urllib.parse import parse_qs, urlsplit

    query = parse_qs(urlsplit(response.headers["location"]).query)
    return (query.get("error") or query.get("ok") or [""])[0]
