"""Starting up, and the seed script."""

import os
import stat

from conftest import PI, STUDENT1, STUDENT2, STUDENT3
from fastapi.testclient import TestClient

from reading import db, repo, seed, weeks
from reading.main import app


def mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def test_starting_up_closes_the_data_folder_to_everyone_else(data_dir):
    os.chmod(data_dir, 0o755)  # as the runner's mkdir leaves it
    before = os.umask(0o022)
    try:
        with TestClient(app) as client:  # entering runs startup, as the server does
            assert client.get("/healthz").text == "ok"
            assert mode(data_dir) == 0o700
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


def test_the_backup_is_made_once_a_day(data_dir):
    assert db.maybe_backup() is True
    assert db.maybe_backup() is False
    assert len(list((data_dir / "backups").glob("reading-*.db"))) == 1


def test_the_seed_fills_every_page_and_puts_the_clock_back(data_dir, clock, capsys):
    seed.run()
    assert weeks.now is clock  # the seed moves the clock while it writes, and returns it
    with db.db() as conn:
        all_ = repo.standings(conn)
        people = {m["email"]: all_[m["id"]] for m in repo.members(conn)}
        assert conn.execute("SELECT COUNT(*) FROM entry").fetchone()[0] == 20 + 10 + 1
        assert conn.execute("SELECT COUNT(*) FROM entry WHERE must_read = 1").fetchone()[0] > 0
        assert len(repo.credits(conn)) > 0
    assert len(people) == 3
    two = people["student2@example.edu"]
    assert two.streak >= 5 and two.feet > people["student1@example.edu"].feet > people["student3@example.edu"].feet > 0
    assert {s.state for s in people["student1@example.edu"].weeks.values()} >= {"met", "frozen"}

    seed.run()  # a second run changes nothing
    assert "Already seeded" in capsys.readouterr().out
    client = TestClient(app, follow_redirects=False)
    for who in (PI, STUDENT1, STUDENT2, STUDENT3):
        for path in ("/", "/feed", "/must-reads", "/board", "/board?period=all"):
            assert client.get(path, headers=who).status_code == 200, path
    assert client.get("/admin", headers=PI).status_code == 200
    assert "Tagged for you" in client.get("/", headers=STUDENT3).text
