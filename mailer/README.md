# Lab mailer

Email for lab tools and services. A program that wants to send mail writes a
small JSON file into its own **outbox** folder. One script on the server,
`send.py`, run once a minute, sends what it finds through the SMTP relay.

Nothing that queues mail holds the relay's credentials or needs a mail
library, and it works the same from Python, Node, or a shell script.

It is built this way because of what a lab tool is. A tool's image is built
from its own folder alone, so tools cannot share a library; and a tool's
container cannot reach other tools or anything on the server's loopback, so
there is no mail service it could call. It can write to `/data`.

## Queue a message

Write the file under `outbox/tmp/`, then rename it into `outbox/`. The rename
is what makes it whole: the sender never reads `tmp/`.

```json
{
  "v": 1,
  "id": "3f0c…",
  "created": "2026-12-03T14:00:00+00:00",
  "to": ["someone@vt.edu"],
  "subject": "One line, at most 200 characters",
  "text": "Plain text.\n",
  "reply_to": "optional@vt.edu"
}
```

`v`, `to`, `subject` and `text` are required. Name the file so that names sort
in the order to send (a timestamp first), and end it `.json`.

In Python, all of it:

```python
def queue_mail(outbox, to, subject, text, reply_to=None):
    (outbox / "tmp").mkdir(parents=True, exist_ok=True)
    name = f"{time.time_ns()}-{uuid.uuid4().hex[:8]}.json"
    body = {"v": 1, "to": list(to), "subject": subject, "text": text}
    if reply_to:
        body["reply_to"] = reply_to
    (outbox / "tmp" / name).write_text(json.dumps(body))
    os.replace(outbox / "tmp" / name, outbox / name)
```

`tools/compensation/compensation/mail.py` is a working copy. Copy the
function; it is too small to share.

For a lab tool the outbox is `/data/outbox`, which the server sees as
`~/ascend-tools-data/<tool>/outbox`.

## What the sender does with it

| Outcome | Where the file goes |
| --- | --- |
| Sent | `outbox/sent/`, deleted after 30 days |
| The relay is unreachable, refuses our sign-in or our From address, or says "try later" | stays queued and is tried again every minute; after 48 hours, `outbox/failed/` |
| The relay refuses the message or every recipient | `outbox/failed/` at once |
| Not valid (see below) | `outbox/failed/` at once, without contacting the relay |

Each file in `failed/` has a `.err` file beside it with the reason. A tool can
count `failed/*.json` to tell someone their notifications are not arriving;
the compensation tool shows that to the PI.

Delivery is at least once. If the server dies between the relay accepting a
message and the file being moved, it is sent again on the next pass.

## What it will not send

- **A recipient outside `MAIL_ALLOWED_RCPT`** (`@vt.edu`). One address outside
  it and the whole message is refused. A tool that keeps other people's
  addresses cannot email them by mistake.
- **Anything but a plain address**: no display names, no lists in one string,
  no line breaks in the subject.
- **A From address of the tool's choosing.** From is always `MAIL_FROM`.
- HTML, attachments, a file over 256 KB, more than 20 recipients, or more
  than 50 messages from one outbox in one pass (the rest go next minute).
- Anything that is not a regular file. A symlink in an outbox is ignored.

## Giving a tool or service mail

Add it to `sources.json`, by pull request:

```json
{
  "tools": ["compensation"],
  "services": { "survey": "~/survey-data/outbox" }
}
```

A name under `tools` means `~/ascend-tools-data/<name>/outbox`. A service
gives its outbox's path. The sender runs as the deploy user, so that user
must be able to read and move the files (a tool's already are its own).

## Settings

`~/.config/ascend-tools/mail.env` on the server, `chmod 600`, never committed:

```
SMTP_HOST=
SMTP_PORT=587
SMTP_USER=
SMTP_PASSWORD=
SMTP_STARTTLS=1
MAIL_FROM=
MAIL_ALLOWED_RCPT=@vt.edu
MAIL_DRY_RUN=1
```

- Port 465 means TLS from the first byte; any other port uses STARTTLS unless
  `SMTP_STARTTLS=0`. Leave `SMTP_USER` empty for a relay that admits the
  server by its address.
- `MAIL_FROM` should be a mailbox someone reads. A message the relay accepts
  and later bounces comes back there, and nowhere else.
- With no `SMTP_HOST`, or with `MAIL_DRY_RUN=1`, nothing is sent: each message
  is logged and moved to `sent/` with `.dry` in its name.

## One-time setup on the server

1. Ask CS techstaff for the relay's host, port, whether it wants a sign-in,
   and which From address it accepts from `ascend3`. Check it can be reached:
   `nc -vz <host> <port>`.
2. Write `~/.config/ascend-tools/mail.env` as above, keeping `MAIL_DRY_RUN=1`.
3. Install the timer. It needs lingering, which the survey and transcript-drop
   services also need; `loginctl show-user $USER -p Linger` should say `yes`.

   ```bash
   cp ~/ascend3-lab-site/mailer/deploy/ascend-mailer.* ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now ascend-mailer.timer
   ```

4. `python3 ~/ascend3-lab-site/mailer/send.py --test you@vt.edu`. It says what
   it would do. Set `MAIL_DRY_RUN=0` and run it again; the message should arrive.

The script runs from the checkout, so a merge to master updates it. Nothing
restarts.

## Day to day

```bash
systemctl --user list-timers ascend-mailer.timer   # is it running
journalctl --user -u ascend-mailer -n 50           # what it did
ls ~/ascend-tools-data/*/outbox/failed/            # what never went
python3 mailer/send.py --outbox DIR                # one pass over one folder
```

A pass that cannot reach the relay exits 1 and leaves the mail queued, so the
unit shows as failed until a pass gets through. Nothing else tells anyone the
relay is down.

## Tests

```bash
python3 -m unittest discover mailer/tests
```

Standard library only, against a relay that is a Python object.
