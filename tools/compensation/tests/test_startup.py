"""Starting up, the seed script, and the handshake with the lab's mailer."""

import os
import stat
import sys
from datetime import date
from pathlib import Path

from conftest import PI, STUDENT1, file_entry
from fastapi.testclient import TestClient

from compensation import db, mail, repo, seed
from compensation.main import app

# The mailer lives at the repo root and runs on the host; it is imported here
# only to check that what this tool queues is something it will send.
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "mailer"))
import send  # noqa: E402


def mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def test_starting_up_closes_the_data_folder_to_everyone_else(data_dir):
    os.chmod(data_dir, 0o755)  # as the runner's mkdir leaves it
    before = os.umask(0o022)
    try:
        with TestClient(app) as client:  # entering runs startup, as the server does
            assert client.get("/healthz").text == "ok"
            assert mode(data_dir) == 0o700
            mail.queue_mail(["student1@example.edu"], "Paid", "Entry 1 was paid.\n")
            (queued,) = (data_dir / "outbox").glob("*.json")
            assert mode(queued) == 0o600
            assert mode(data_dir / "outbox") == 0o700
    finally:
        os.umask(before)


def test_starting_twice_on_the_same_data_is_fine(data_dir):
    """The runner starts every new build beside the old one."""
    before = os.umask(0o022)
    try:
        for _ in range(2):
            with TestClient(app) as client:
                assert client.get("/healthz").text == "ok"
    finally:
        os.umask(before)
    with db.db() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)


def test_the_seed_makes_an_entry_in_every_state(data_dir, capsys):
    seed.run()
    with db.db() as conn:
        states = {r["state"]: r["n"] for r in conn.execute("SELECT state, COUNT(*) AS n FROM entry GROUP BY state")}
    assert states == {"pending": 3, "awaiting_confirmation": 1, "closed": 2, "void": 1}
    seed.run()  # a second run changes nothing
    assert "Already seeded" in capsys.readouterr().out
    client = TestClient(app, follow_redirects=False)
    assert client.get("/", headers=PI).status_code == 200
    assert client.get("/", headers=STUDENT1).status_code == 200


def test_what_this_tool_queues_the_mailer_will_send(client, data_dir):
    entry_id = file_entry(client)
    client.post(f"/e/{entry_id}/paid", headers=PI)
    client.post(f"/e/{entry_id}/unpaid", headers=PI)
    with db.db() as conn:
        mail.digest("pi@example.edu", repo.pending(conn), date(2026, 1, 15))
    outbox = data_dir / "outbox"
    assert len(list(outbox.glob("*.json"))) == 3

    log: list[str] = []
    settings = send.Settings(sender="lab@example.edu", allowed=("@example.edu",), dry=True)
    send.drain(outbox, settings, send.Relay(settings), log=log.append)
    # All three accepted, none refused: nothing is left queued or failed.
    assert list(outbox.glob("*.json")) == []
    assert not (outbox / "failed").exists()
    assert len(list((outbox / "sent").glob("*.dry.json"))) == 3
    assert all(line.startswith("dry run") for line in log)
