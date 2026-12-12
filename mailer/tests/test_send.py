"""The mailer, against a relay that is a Python object. Run from the repo root:

    python3 -m unittest discover mailer/tests

Every address here is made up, on a reserved example domain.
"""

import json
import os
import smtplib
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import send  # noqa: E402

LIVE = send.Settings(host="relay.example.edu", sender="lab@example.edu", allowed=("@example.edu",), dry=False)
DRY = send.Settings(sender="lab@example.edu", allowed=("@example.edu",), dry=True)


class FakeRelay:
    """Stands in for smtplib.SMTP. `fail` is raised by send_message."""

    opened = 0
    sent: list = []
    fail: Exception | None = None
    refuse_connection = False

    def __init__(self, host, port, timeout=None):
        if FakeRelay.refuse_connection:
            raise ConnectionRefusedError("connection refused")
        FakeRelay.opened += 1

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        pass

    def send_message(self, message):
        if FakeRelay.fail:
            raise FakeRelay.fail
        FakeRelay.sent.append(message)

    def quit(self):
        pass


def message(**changes) -> dict:
    return {"v": 1, "id": "m1", "to": ["student1@example.edu"], "subject": "Paid: entry 7", "text": "Entry 7 was paid.\n", **changes}


class MailerTest(unittest.TestCase):
    def setUp(self):
        FakeRelay.opened, FakeRelay.sent, FakeRelay.fail, FakeRelay.refuse_connection = 0, [], None, False
        patcher = mock.patch.object(send.smtplib, "SMTP", FakeRelay)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.outbox = Path(self.tmp.name) / "tool" / "outbox"
        self.outbox.mkdir(parents=True)
        self.log: list[str] = []

    def queue(self, name="m1", body=None, age_hours=0.0) -> Path:
        path = self.outbox / f"{name}.json"
        path.write_text(body if isinstance(body, str) else json.dumps(body or message()))
        if age_hours:
            then = time.time() - age_hours * 3600
            os.utime(path, (then, then))
        return path

    def drain(self, settings=LIVE) -> send.Relay:
        relay = send.Relay(settings)
        send.drain(self.outbox, settings, relay, log=self.log.append)
        return relay

    def names(self, folder="") -> list[str]:
        directory = self.outbox / folder if folder else self.outbox
        return sorted(p.name for p in directory.iterdir() if p.is_file()) if directory.is_dir() else []

    # -- the ordinary path

    def test_a_queued_message_is_sent_and_filed_under_sent(self):
        self.queue()
        self.drain()
        self.assertEqual(len(FakeRelay.sent), 1)
        mail = FakeRelay.sent[0]
        self.assertEqual(mail["To"], "student1@example.edu")
        self.assertEqual(mail["Subject"], "Paid: entry 7")
        self.assertIn("Entry 7 was paid.", mail.get_content())
        self.assertEqual(self.names(), [])
        self.assertEqual(self.names("sent"), ["m1.json"])

    def test_one_connection_serves_the_whole_pass(self):
        for n in range(3):
            self.queue(f"m{n}")
        self.drain()
        self.assertEqual((FakeRelay.opened, len(FakeRelay.sent)), (1, 3))

    def test_the_from_address_is_ours_whatever_the_file_says(self):
        self.queue(body=message(**{"from": "someone-else@example.edu"}))
        self.drain()
        self.assertEqual(FakeRelay.sent[0]["From"], "lab@example.edu")

    def test_reply_to_is_carried(self):
        self.queue(body=message(reply_to="pi@example.edu"))
        self.drain()
        self.assertEqual(FakeRelay.sent[0]["Reply-To"], "pi@example.edu")

    def test_a_dry_run_contacts_nobody(self):
        self.queue()
        self.drain(DRY)
        self.assertEqual((FakeRelay.opened, FakeRelay.sent), (0, []))
        self.assertEqual(self.names("sent"), ["m1.dry.json"])

    def test_no_smtp_host_means_a_dry_run(self):
        self.assertTrue(send.settings_from({"MAIL_FROM": "lab@example.edu"}).dry)
        self.assertFalse(send.settings_from({"SMTP_HOST": "relay.example.edu"}).dry)
        self.assertTrue(send.settings_from({"SMTP_HOST": "relay.example.edu", "MAIL_DRY_RUN": "1"}).dry)

    # -- messages that must never go out

    def test_a_recipient_outside_the_allowed_domains_is_never_sent(self):
        self.queue(body=message(to=["participant1@example.com"]))
        self.drain()
        self.assertEqual((FakeRelay.opened, FakeRelay.sent), (0, []))
        self.assertEqual(self.names("failed"), ["m1.err", "m1.json"])
        self.assertIn("outside the allowed domains", (self.outbox / "failed" / "m1.err").read_text())

    def test_one_bad_recipient_stops_the_whole_message(self):
        self.queue(body=message(to=["student1@example.edu", "participant1@example.com"]))
        self.drain()
        self.assertEqual(FakeRelay.sent, [])

    def test_malformed_messages_fail_without_stopping_the_pass(self):
        self.queue("a-not-json", body="{nope")
        self.queue("b-two-line-subject", body=message(subject="Paid\nBcc: participant1@example.com"))
        self.queue("c-address-with-a-name", body=message(to=["Student <student1@example.edu>"]))
        self.queue("d-no-text", body=message(text="  "))
        self.queue("e-wrong-version", body=message(v=2))
        self.queue("f-good")
        self.drain()
        self.assertEqual(len(FakeRelay.sent), 1)
        self.assertEqual(len([n for n in self.names("failed") if n.endswith(".json")]), 5)
        self.assertEqual(self.names("sent"), ["f-good.json"])

    def test_a_symlink_in_the_outbox_is_not_followed(self):
        elsewhere = Path(self.tmp.name) / "elsewhere.json"
        elsewhere.write_text(json.dumps(message()))
        (self.outbox / "link.json").symlink_to(elsewhere)
        self.drain()
        self.assertEqual(FakeRelay.sent, [])
        self.assertTrue(elsewhere.exists())

    def test_files_still_being_written_are_left_alone(self):
        (self.outbox / "tmp").mkdir()
        (self.outbox / "tmp" / "half.json").write_text(json.dumps(message()))
        self.drain()
        self.assertEqual(FakeRelay.sent, [])
        self.assertEqual(self.names("tmp"), ["half.json"])

    # -- the relay saying no

    def test_a_refused_recipient_goes_to_failed_at_once(self):
        self.queue()
        FakeRelay.fail = smtplib.SMTPRecipientsRefused({"student1@example.edu": (550, b"no such user")})
        self.drain()
        self.assertEqual(self.names("failed"), ["m1.err", "m1.json"])

    def test_a_deferred_message_stays_queued(self):
        self.queue()
        FakeRelay.fail = smtplib.SMTPRecipientsRefused({"student1@example.edu": (451, b"try later")})
        relay = self.drain()
        self.assertEqual(self.names(), ["m1.json"])
        self.assertEqual(relay.down, "")

    def test_an_unreachable_relay_leaves_everything_queued(self):
        self.queue("m1")
        self.queue("m2")
        FakeRelay.refuse_connection = True
        relay = self.drain()
        self.assertEqual(self.names(), ["m1.json", "m2.json"])
        self.assertIn("ConnectionRefusedError", relay.down)

    def test_a_refused_sender_address_blames_the_settings_not_the_message(self):
        self.queue()
        FakeRelay.fail = smtplib.SMTPSenderRefused(550, b"sender not allowed", "lab@example.edu")
        relay = self.drain()
        self.assertEqual(self.names(), ["m1.json"])
        self.assertIn("sender address", relay.down)

    def test_mail_the_relay_never_took_is_given_up_after_two_days(self):
        self.queue("old", age_hours=49)
        self.queue("new", age_hours=1)
        FakeRelay.refuse_connection = True
        self.drain()
        self.assertEqual(self.names(), ["new.json"])
        self.assertIn("gave up after 48 h", (self.outbox / "failed" / "old.err").read_text())

    # -- housekeeping

    def test_sent_mail_is_dropped_after_thirty_days(self):
        sent = self.outbox / "sent"
        sent.mkdir()
        for name, days in (("old.json", 31), ("recent.json", 2)):
            (sent / name).write_text("{}")
            then = time.time() - days * 86400
            os.utime(sent / name, (then, then))
        self.drain()
        self.assertEqual(self.names("sent"), ["recent.json"])

    def test_a_flood_is_paced(self):
        for n in range(send.MAX_PER_RUN + 5):
            self.queue(f"m{n:03d}")
        self.drain()
        self.assertEqual(len(FakeRelay.sent), send.MAX_PER_RUN)
        self.assertEqual(len(self.names()), 5)

    def test_sources_names_each_tools_outbox(self):
        listed = Path(self.tmp.name) / "sources.json"
        listed.write_text(json.dumps({"tools": ["compensation", "../etc"], "services": {"survey": "~/survey-data/outbox"}}))
        found = send.sources(listed)
        self.assertEqual(found[0], send.TOOLS_DATA / "compensation" / "outbox")
        self.assertEqual(found[1], Path("~/survey-data/outbox").expanduser())
        self.assertEqual(len(found), 2)

    def test_the_env_file_is_plain_key_value_lines(self):
        path = Path(self.tmp.name) / "mail.env"
        path.write_text("# relay\nSMTP_HOST=relay.example.edu\nMAIL_FROM='lab@example.edu'\n\nnot a setting\n")
        self.assertEqual(send.read_env_file(path), {"SMTP_HOST": "relay.example.edu", "MAIL_FROM": "lab@example.edu"})
        self.assertEqual(send.read_env_file(Path(self.tmp.name) / "missing.env"), {})


if __name__ == "__main__":
    unittest.main()
