"""Made-up entries for looking at the tool on a developer's machine.

    COMP_DATA_DIR=./data python -m compensation.seed [--reset]

Two students on the roster, two projects, and an entry in every state. Every
person, participant and address here is invented, on reserved example
domains: nothing real belongs anywhere near this file.
"""

from __future__ import annotations

import shutil
import sys

from compensation import config, db, repo, uploads
from compensation.auth import User

PI = User("pi@example.edu", "", pi=True)
STUDENT1 = User("student1@example.edu", "")
STUDENT2 = User("student2@example.edu", "")

# A one-page PDF that says nothing, to stand in for a confirmation.
_PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"


def _file(conn, who: User, project: str, participant: str, amount: str, comp_type: str, contact: str) -> int:
    return repo.file_entry(
        conn,
        who,
        {"new_project": project, "participant_id": participant, "amount": amount, "comp_type": comp_type, "contact": contact, "anyway": "1"},
    )


def run() -> None:
    db.init()
    with db.db() as conn:
        if conn.execute("SELECT 1 FROM entry").fetchone():
            print("Already seeded. Run with --reset to start over.")
            return
        for student in (STUDENT1, STUDENT2):
            repo.add_roster(conn, student.email)

        # Waiting to be paid, one of each type.
        _file(conn, STUDENT1, "Think-aloud study (synthetic)", "P-TEST-001", "25", "amazon", "participant1@example.com")
        _file(conn, STUDENT1, "Think-aloud study (synthetic)", "P-TEST-002", "25", "visa", "participant2@example.com")
        _file(conn, STUDENT2, "Interview study (synthetic)", "P-TEST-101", "40", "zelle", "555-0101")

        # Paid, and closed by that: an Amazon card needs no confirmation.
        done = _file(conn, STUDENT2, "Interview study (synthetic)", "P-TEST-102", "40", "amazon", "participant3@example.com")
        repo.mark_paid(conn, PI, repo.entry(conn, PI, done))

        # Paid, waiting for the participant's confirmation.
        waiting = _file(conn, STUDENT1, "Think-aloud study (synthetic)", "P-TEST-003", "25", "zelle", "555-0102")
        repo.mark_paid(conn, PI, repo.entry(conn, PI, waiting))

        # Paid and confirmed.
        confirmed = _file(conn, STUDENT1, "Think-aloud study (synthetic)", "P-TEST-004", "25", "visa", "participant4@example.com")
        repo.mark_paid(conn, PI, repo.entry(conn, PI, confirmed))
        stored_name, mime, size = uploads.store(confirmed, _PDF)
        repo.attach(conn, STUDENT1, repo.entry(conn, PI, confirmed), stored_name, "confirmation.pdf", mime, size)

        # Filed by mistake.
        mistake = _file(conn, STUDENT2, "Interview study (synthetic)", "P-TEST-103", "40", "visa", "participant5@example.com")
        repo.void(conn, STUDENT2, repo.entry(conn, PI, mistake), "Filed twice.")
    print(f"Seeded {config.db_path()}. Sign in as pi@example.edu, student1@example.edu or student2@example.edu.")


if __name__ == "__main__":
    if "--reset" in sys.argv[1:]:
        directory = config.data_dir()
        for name in ("compensation.db", "compensation.db-wal", "compensation.db-shm"):
            (directory / name).unlink(missing_ok=True)
        for folder in ("docs", "outbox"):
            shutil.rmtree(directory / folder, ignore_errors=True)
    run()
