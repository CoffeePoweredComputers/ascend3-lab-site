"""Point the tool at a throwaway data directory before any app module loads.

Everyone here is made up. People are @example.edu, and papers are invented
titles under the 10.5555 DOI prefix, which is reserved for examples.
test_fixtures.py fails if a real address creeps in.
"""

import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ["READING_DATA_DIR"] = tempfile.mkdtemp(prefix="reading-tests-")
os.environ["READING_PI_EMAIL"] = "pi@example.edu"
os.environ["READING_SCHEDULER"] = "off"  # timed events are run by hand, at a chosen time
for name in ("READING_DEV_USER", "READING_BOT_TOKEN", "TOOL_ROOT_PATH", "READING_AT_RISK_AT", "READING_WEEKLY_AT"):
    os.environ.pop(name, None)

TOKEN = "test-token-not-a-secret"


class Clock:
    """The tool's clock. Times are given as the lab reads them: Eastern."""

    def __init__(self):
        self.set("2026-03-04T10:00")  # a Wednesday; its week starts Monday 2026-03-02

    def set(self, eastern: str) -> None:
        from reading import weeks

        self.now = datetime.fromisoformat(eastern).replace(tzinfo=weeks.EASTERN)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture()
def clock(monkeypatch):
    from reading import weeks

    c = Clock()
    monkeypatch.setattr(weeks, "now", c)
    return c


@pytest.fixture()
def data_dir(tmp_path, monkeypatch, clock):
    """A fresh, migrated data directory for one test."""
    monkeypatch.setenv("READING_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("READING_PI_EMAIL", "pi@example.edu")
    monkeypatch.setenv("READING_BOT_TOKEN", TOKEN)
    from reading import db

    db.init()
    return tmp_path


@pytest.fixture()
def client(data_dir):
    """The app, with two readers who joined this week with a goal of 2."""
    from fastapi.testclient import TestClient

    from reading.main import app

    c = TestClient(app, follow_redirects=False)
    for who in (STUDENT1, STUDENT2):
        assert c.post("/join", data={"goal": "2"}, headers=who).status_code == 303
    return c


def as_user(email: str, role: str = "member") -> dict:
    """The headers nginx sets from the gate's answer, on a request a browser
    made from one of the tool's own pages."""
    return {"X-Tool-User": email, "X-Tool-Uid": "uid-" + email, "X-Tool-Role": role, "Sec-Fetch-Site": "same-origin"}


PI = as_user("pi@example.edu", "admin")
STUDENT1 = as_user("student1@example.edu")
STUDENT2 = as_user("student2@example.edu")
STUDENT3 = as_user("student3@example.edu")
NEWCOMER = as_user("newcomer@example.edu")              # a lab member who has not joined
OTHER_ADMIN = as_user("admin2@example.edu", "admin")    # a site admin who is not the PI
BOT = {"Authorization": "Bearer " + TOKEN}

WORDS = (
    "It argues that beginners who trace their programs by hand find more of their own mistakes and backs this with an invented "
    "classroom comparison across two made up sections of one course over a single term"
)


def paper_form(n: int = 1, **changes) -> dict:
    """An invented paper and a reflection long enough to count. Different n,
    different paper and different words."""
    return {
        "title": f"Synthetic Paper Number {n}",
        "authors": "A. Placeholder, B. Example",
        "year": "2024",
        "venue": "Invented Conference",
        "doi": f"10.5555/test.{n:04d}",
        "r_claim": f"{WORDS} (paper {n}).",
        "r_critique": "The sample is small and nothing was measured twice, so I would not lean on the size of the effect.",
        "r_use": "I could try the same tracing sheet in my own pilot before building anything larger.",
        "genai": "none",
        **changes,
    }


def log(client, who=None, n: int = 1, **changes) -> int:
    """Log a paper and return the entry's id."""
    response = client.post("/log", data=paper_form(n, **changes), headers=who or STUDENT1)
    assert response.status_code == 303, response.text
    return int(response.headers["location"].split("/entry/")[1].split("?")[0])


def member_id(email: str) -> int:
    from reading import db

    with db.db() as conn:
        return conn.execute("SELECT id FROM member WHERE email = ?", (email,)).fetchone()["id"]


def standing(email: str):
    from reading import db, repo

    with db.db() as conn:
        return repo.standings(conn)[member_id_in(conn, email)]


def member_id_in(conn, email: str) -> int:
    return conn.execute("SELECT id FROM member WHERE email = ?", (email,)).fetchone()["id"]


def events_of(type_: str = "") -> list[dict]:
    from reading import db, events

    with db.db() as conn:
        return [e for e in events.after(conn, 0, 1000) if not type_ or e["type"] == type_]
