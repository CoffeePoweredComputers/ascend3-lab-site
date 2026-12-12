#!/usr/bin/env python3
"""Send the mail that lab tools and services have queued.

A program queues a message by writing one JSON file into its outbox folder
(the contract is in README.md). This script makes one pass over every outbox
named in sources.json, sends what it finds through the SMTP relay, and moves
each file to sent/ or failed/ beside it. A systemd --user timer runs it once a
minute on the lab server.

It runs on the host, not in a container, so the relay's credentials never
enter a tool. Standard library only: there is no virtualenv to keep alive.

    python3 send.py                     one pass over sources.json
    python3 send.py --outbox DIR        one pass over DIR instead (repeatable)
    python3 send.py --test you@vt.edu   send one test message and stop

Settings come from ~/.config/ascend-tools/mail.env (KEY=value lines); a real
environment variable of the same name wins. With no SMTP_HOST, or with
MAIL_DRY_RUN=1, nothing is sent: messages are logged and moved to sent/ with
".dry" in the name.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import smtplib
import ssl
import stat
import sys
import time
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Mapping

HERE = Path(__file__).resolve().parent
ENV_FILE = Path.home() / ".config" / "ascend-tools" / "mail.env"
TOOLS_DATA = Path.home() / "ascend-tools-data"

MAX_BYTES = 256 * 1024          # one queued message
MAX_RECIPIENTS = 20
MAX_PER_RUN = 50                # per outbox, so a runaway tool cannot flood the relay
GIVE_UP_SECONDS = 48 * 3600     # a message the relay never took moves to failed/
KEEP_SENT_SECONDS = 30 * 24 * 3600
TIMEOUT_SECONDS = 20

# One plain address. No display names, no lists, nothing that could carry a
# second header.
ADDRESS_RE = re.compile(r"^[^@\s<>,;:\"'()\[\]\\]+@[^@\s<>,;:\"'()\[\]\\]+\.[^@\s<>,;:\"'()\[\]\\]+$")
TOOL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,31}$")


class Refused(Exception):
    """This message will never be deliverable. It goes to failed/."""


class Later(Exception):
    """The relay said to try this message again."""


class RelayDown(Exception):
    """The relay could not be reached or would not take our sign-in or sender
    address. No message is at fault, so everything stays queued."""


@dataclass(frozen=True)
class Settings:
    host: str = ""
    port: int = 587
    user: str = ""
    password: str = ""
    starttls: bool = True
    sender: str = ""
    allowed: tuple[str, ...] = ("@vt.edu",)
    dry: bool = True


def read_env_file(path: Path) -> dict[str, str]:
    """KEY=value lines; blank lines and # comments are skipped."""
    values: dict[str, str] = {}
    try:
        text = path.read_text()
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def settings_from(env: Mapping[str, str]) -> Settings:
    host = env.get("SMTP_HOST", "").strip()
    allowed = tuple(s.strip().lower() for s in env.get("MAIL_ALLOWED_RCPT", "@vt.edu").split(",") if s.strip())
    return Settings(
        host=host,
        port=int(env.get("SMTP_PORT", "587") or 587),
        user=env.get("SMTP_USER", "").strip(),
        password=env.get("SMTP_PASSWORD", ""),
        starttls=env.get("SMTP_STARTTLS", "1").strip() != "0",
        sender=env.get("MAIL_FROM", "").strip(),
        allowed=allowed,
        dry=env.get("MAIL_DRY_RUN", "").strip() == "1" or not host,
    )


# ------------------------------------------------------------------ messages


def _address(value, settings: Settings, what: str) -> str:
    if not isinstance(value, str) or not ADDRESS_RE.match(value):
        raise Refused(f"{what} is not a plain email address")
    if not value.lower().endswith(settings.allowed):
        raise Refused(f"{what} is outside the allowed domains ({', '.join(settings.allowed)})")
    return value


def compose(data, settings: Settings) -> EmailMessage:
    """A queued message as an email, or Refused. The From address is ours: a
    queued file cannot choose who the mail claims to be from."""
    if not isinstance(data, dict) or data.get("v") != 1:
        raise Refused("not a version 1 message")
    to = data.get("to")
    if not isinstance(to, list) or not 1 <= len(to) <= MAX_RECIPIENTS:
        raise Refused(f"'to' must list 1 to {MAX_RECIPIENTS} addresses")
    recipients = [_address(a, settings, "a recipient") for a in to]
    subject, text = data.get("subject"), data.get("text")
    if not isinstance(subject, str) or not subject.strip() or len(subject) > 200 or "\n" in subject or "\r" in subject:
        raise Refused("'subject' must be one line of at most 200 characters")
    if not isinstance(text, str) or not text.strip():
        raise Refused("'text' is empty")
    message = EmailMessage()
    message["From"] = settings.sender
    message["To"] = ", ".join(recipients)
    message["Subject"] = subject.strip()
    if data.get("reply_to") is not None:
        message["Reply-To"] = _address(data["reply_to"], settings, "reply_to")
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain=settings.sender.rpartition("@")[2] or None)
    message.set_content(text)
    return message


# --------------------------------------------------------------------- relay


class Relay:
    """One SMTP connection for the whole pass, opened on first use."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.down = ""  # why, once the relay has failed; nothing more is tried this pass
        self._conn = None

    def _open(self):
        s = self.settings
        try:
            if s.port == 465:
                conn = smtplib.SMTP_SSL(s.host, s.port, timeout=TIMEOUT_SECONDS, context=ssl.create_default_context())
            else:
                conn = smtplib.SMTP(s.host, s.port, timeout=TIMEOUT_SECONDS)
                if s.starttls:
                    conn.starttls(context=ssl.create_default_context())
            if s.user:
                conn.login(s.user, s.password)
            return conn
        except (smtplib.SMTPException, OSError) as err:
            raise RelayDown(_brief(err)) from err

    def send(self, message: EmailMessage) -> None:
        if self.down:
            raise RelayDown(self.down)
        try:
            if self._conn is None:
                self._conn = self._open()
            self._conn.send_message(message)
        except RelayDown as err:
            self.down = str(err)
            raise
        except smtplib.SMTPRecipientsRefused as err:
            codes = [code for code, _ in err.recipients.values()]
            if codes and all(code >= 500 for code in codes):
                raise Refused(f"the relay refused every recipient ({codes[0]})") from err
            raise Later(f"the relay deferred the recipients ({codes[0] if codes else '?'})") from err
        except smtplib.SMTPSenderRefused as err:
            # Our own From address: a settings problem, not this message's.
            self.down = f"the relay refused the sender address ({err.smtp_code})"
            raise RelayDown(self.down) from err
        except smtplib.SMTPResponseException as err:
            if err.smtp_code >= 500:
                raise Refused(f"the relay refused the message ({err.smtp_code})") from err
            raise Later(f"the relay said to retry ({err.smtp_code})") from err
        except (smtplib.SMTPException, OSError) as err:
            self._conn = None
            self.down = _brief(err)
            raise RelayDown(self.down) from err

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.quit()
            except (smtplib.SMTPException, OSError):
                pass
            self._conn = None


def _brief(err: BaseException) -> str:
    return f"{type(err).__name__}: {err}"[:200]


# -------------------------------------------------------------------- outbox


def _read(path: Path) -> bytes:
    """The file's bytes, refusing anything that is not a regular file of a
    sane size. O_NOFOLLOW: a tool cannot point us at a file outside its outbox."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise Refused("not a regular file")
        if info.st_size > MAX_BYTES:
            raise Refused(f"larger than {MAX_BYTES // 1024} KB")
        return os.read(fd, MAX_BYTES + 1)
    finally:
        os.close(fd)


def _move(path: Path, folder: Path, mark: str = "") -> Path:
    folder.mkdir(exist_ok=True)
    target = folder / f"{path.stem}{mark}.json"
    os.replace(path, target)
    os.utime(target)  # sent/ is pruned by when it was sent, not when it was queued
    return target


def _fail(path: Path, outbox: Path, reason: str, log) -> None:
    target = _move(path, outbox / "failed")
    target.with_suffix(".err").write_text(reason + "\n")
    log(f"failed {outbox.parent.name}/{path.stem}: {reason}")


def drain(outbox: Path, settings: Settings, relay: Relay, now: float | None = None, log=print) -> None:
    """One pass over one outbox."""
    now = time.time() if now is None else now
    queued = sorted(
        (e for e in os.scandir(outbox) if e.name.endswith(".json") and e.is_file(follow_symlinks=False)),
        key=lambda e: e.name,
    )
    for entry in queued[:MAX_PER_RUN]:
        path = Path(entry.path)
        try:
            message = compose(json.loads(_read(path)), settings)
        except Refused as err:
            _fail(path, outbox, str(err), log)
            continue
        except (OSError, ValueError) as err:
            _fail(path, outbox, f"unreadable: {_brief(err)}", log)
            continue
        if settings.dry:
            _move(path, outbox / "sent", ".dry")
            log(f"dry run {outbox.parent.name}/{path.stem}: {len(message['To'].split(','))} recipient(s), not sent")
            continue
        try:
            relay.send(message)
        except Refused as err:
            _fail(path, outbox, str(err), log)
        except (Later, RelayDown) as err:
            if now - entry.stat(follow_symlinks=False).st_mtime > GIVE_UP_SECONDS:
                _fail(path, outbox, f"gave up after {GIVE_UP_SECONDS // 3600} h: {err}", log)
        else:
            _move(path, outbox / "sent")
            log(f"sent {outbox.parent.name}/{path.stem}")
    sent = outbox / "sent"
    if sent.is_dir():
        for old in sent.iterdir():
            if now - old.stat().st_mtime > KEEP_SENT_SECONDS:
                old.unlink(missing_ok=True)


def sources(path: Path) -> list[Path]:
    """The outboxes sources.json names. A tool's is its /data/outbox, which on
    the host is ~/ascend-tools-data/<tool>/outbox."""
    listed = json.loads(path.read_text())
    out = [TOOLS_DATA / name / "outbox" for name in listed.get("tools", []) if TOOL_NAME_RE.match(name)]
    out += [Path(p).expanduser() for p in listed.get("services", {}).values()]
    return out


# ---------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send queued mail for ASCEND lab tools and services.")
    parser.add_argument("--outbox", action="append", type=Path, help="drain this folder instead of sources.json (repeatable)")
    parser.add_argument("--test", metavar="ADDRESS", help="send one test message to ADDRESS and stop")
    args = parser.parse_args(argv)

    env = {**read_env_file(Path(os.environ.get("MAIL_ENV_FILE", ENV_FILE))), **os.environ}
    settings = settings_from(env)
    if not settings.dry and not ADDRESS_RE.match(settings.sender):
        print("MAIL_FROM is not set to an email address; nothing sent.", file=sys.stderr)
        return 2
    relay = Relay(settings)
    try:
        if args.test:
            return _test(args.test, settings, relay)
        for outbox in args.outbox or sources(HERE / "sources.json"):
            if outbox.is_dir():
                drain(outbox, settings, relay)
    finally:
        relay.close()
    if relay.down:
        print(f"relay unavailable, mail stays queued: {relay.down}", file=sys.stderr)
        return 1
    return 0


def _test(address: str, settings: Settings, relay: Relay) -> int:
    try:
        message = compose(
            {"v": 1, "to": [address], "subject": "ASCEND mailer test", "text": "The lab mailer can send through the relay.\n"},
            settings,
        )
        if settings.dry:
            print(f"dry run: would send a test message to {address} (set SMTP_HOST and MAIL_DRY_RUN=0 to send)")
            return 0
        relay.send(message)
    except (Refused, Later, RelayDown) as err:
        print(f"not sent: {err}", file=sys.stderr)
        return 1
    print(f"sent a test message to {address} from {settings.sender}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
