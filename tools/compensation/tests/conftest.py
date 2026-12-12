"""Point the tool at a throwaway data directory before any app module loads.

Everyone here is made up. People are @example.edu, the ways participants are
reached are @example.com addresses or 555-01xx numbers, and participant ids
are P-TEST-nnn. test_fixtures.py fails if anything else creeps in.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ["COMP_DATA_DIR"] = tempfile.mkdtemp(prefix="compensation-tests-")
os.environ["COMP_PI_EMAIL"] = "pi@example.edu"
os.environ["COMP_SCHEDULER"] = "off"  # the daily list is run by hand, with a chosen time
os.environ.pop("COMP_DEV_USER", None)
os.environ.pop("TOOL_ROOT_PATH", None)


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    """A fresh, migrated data directory for one test."""
    monkeypatch.setenv("COMP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("COMP_PI_EMAIL", "pi@example.edu")
    from compensation import db

    db.init()
    return tmp_path


@pytest.fixture()
def client(data_dir):
    """The app, with two students on the roster."""
    from fastapi.testclient import TestClient

    from compensation import db, repo
    from compensation.main import app

    with db.db() as conn:
        repo.add_roster(conn, "student1@example.edu")
        repo.add_roster(conn, "student2@example.edu")
    return TestClient(app, follow_redirects=False)


def as_user(email: str, role: str = "member") -> dict:
    """The headers nginx sets from the gate's answer, on a request a browser
    made from one of the tool's own pages."""
    return {"X-Tool-User": email, "X-Tool-Uid": "uid-" + email, "X-Tool-Role": role, "Sec-Fetch-Site": "same-origin"}


PI = as_user("pi@example.edu", "admin")
STUDENT1 = as_user("student1@example.edu")
STUDENT2 = as_user("student2@example.edu")
OUTSIDER = as_user("outsider@example.edu")        # a lab member, not on the roster
OTHER_ADMIN = as_user("admin2@example.edu", "admin")  # a site admin who is not the PI

CONTACT = "participant1@example.com"


def entry_form(**changes) -> dict:
    return {
        "new_project": "Think-aloud study (synthetic)",
        "participant_id": "P-TEST-001",
        "amount": "25",
        "comp_type": "zelle",
        "contact": CONTACT,
        **changes,
    }


def file_entry(client, who=None, **changes) -> int:
    """File an entry and return its id."""
    response = client.post("/entries", data=entry_form(**changes), headers=who or STUDENT1)
    assert response.status_code == 303, response.text
    return int(response.headers["location"].split("/e/")[1].split("?")[0])


def state_of(entry_id: int) -> str:
    from compensation import db

    with db.db() as conn:
        return conn.execute("SELECT state FROM entry WHERE id = ?", (entry_id,)).fetchone()["state"]


def outbox(data_dir: Path) -> list[dict]:
    """Every message queued for the mailer, oldest first."""
    return [json.loads(p.read_text()) for p in sorted((data_dir / "outbox").glob("*.json"))]


PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"


def upload(client, entry_id: int, data: bytes = PDF, name: str = "confirmation.pdf", who=None):
    return client.post(f"/e/{entry_id}/upload", files={"file": (name, data, "application/octet-stream")}, headers=who or STUDENT1)
