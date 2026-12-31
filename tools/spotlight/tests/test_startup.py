"""Starting up."""

import os
import stat

from fastapi.testclient import TestClient

from spotlight import db
from spotlight.main import app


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
    assert len(list((data_dir / "backups").glob("spotlight-*.db"))) == 1


def test_the_page_answers_someone_the_gate_did_not_send(client):
    """The runner's pre-flight asks for / with no sign-in. Any HTTP answer will do."""
    assert client.get("/").status_code == 403


def test_pages_forbid_inline_script_and_are_not_stored(client):
    headers = client.get("/healthz").headers
    assert headers["content-security-policy"].startswith("default-src 'self'")
    assert headers["cache-control"] == "no-store"
