# Participant compensation

A lab tool for paying study participants. A graduate student reports a
participant who is owed something; the PI pays and marks it paid; for a
payment that needs it, the student uploads the participant's confirmation
that the funds arrived. The PI is emailed once a day with everyone not yet
paid, and the student is emailed when their entry is paid.

Lives at `/tools/compensation/` behind the lab-tools gate. See
`tools/README.md` for how a tool is built and deployed.

## Who can do what

| | |
| --- | --- |
| **The PI** | the one person whose email is `COMP_PI_EMAIL` **and** whom the gate calls a site admin. Sees every entry and where to send each payment, marks paid, keeps the roster |
| **A student** | anyone the PI has put on the Roster page. Files entries and sees only their own |
| Everyone else | refused, lab member or not, site admin or not |

Being a site admin is not enough to be the PI. Any admin can make more admins
on `/admin`, and none of them should see how participants are reached.

Being on the roster is not enough to get in. The gate admits approved lab
members only, so a student must be approved on `/admin` as well.

## An entry

Project, participant ID, amount, how it is paid, and where to send it. A
student can pick a project or start a new one by typing its name.

```
pending ── PI marks paid ──> closed                  Amazon gift card
pending ── PI marks paid ──> awaiting confirmation   Visa gift card, Zelle
awaiting confirmation ── confirmation uploaded ──> closed
```

- Until it is paid, whoever filed it (or the PI) can change it or void it.
- Once paid, nothing about it changes. To fix one, the PI opens it and uses
  "Marked paid by mistake?", which puts it back to pending and emails the
  student a correction.
- The confirmation is a PDF, PNG or JPEG up to 10 MB. Uploading again on a
  closed entry replaces it; the earlier file is kept and marked replaced.
- Filing the same participant twice in one project asks for a tick first.

The payment types are a list in `compensation/config.py`. Only the ones in
`NO_CONFIRMATION` close when paid.

## What it keeps, and where

Everything is under `/data` (`~/ascend-tools-data/compensation/` on the
server), which the tool closes to everyone but its owner at startup:

| | |
| --- | --- |
| `compensation.db` | the roster, projects, entries, and each entry's history |
| `docs/` | uploaded confirmations, under names the tool makes up |
| `outbox/` | email waiting for the lab mailer (`mailer/README.md`) |
| `backups/` | a daily copy of the database, the newest 14 |

**This database links study participant IDs to how each person is reached,
and keeps that link for good.** It stays on the server: not in git, not in
Firestore, and not in any email. Emails name the entry, the project, the
participant ID, the amount and the type, and link to the entry's page.

The backups are on the same disk. They guard against a bad edit, not against
losing the server; nothing copies this folder anywhere else.

Uploads are checked by their first bytes, not their name. Images are redrawn
from their pixels, which drops EXIF. A file comes back only as a download,
never opened in the page.

## The daily list

A thread in the tool checks every five minutes. After 8:00 Eastern, if today's
list has not been dealt with, it emails the PI everyone still pending. Once a
day is settled in the database, so two containers or a restart cannot send it
twice. A day with nobody waiting sends nothing.

## Settings

`~/.config/ascend-tools/tools/compensation.env` on the server, `chmod 600`:

| | |
| --- | --- |
| `COMP_PI_EMAIL` | **required.** The PI's VT email. Unset, nobody can pay or keep the roster |
| `COMP_DIGEST_AT` | when the daily list is due, Eastern, `HH:MM`. Default `08:00` |
| `COMP_SITE_ORIGIN` | for links in email. Default `https://ascend3.cs.vt.edu` |

The file is read only when the container starts. After changing it:
`node tools/_lib/deploy.mjs --force compensation`.

## First deploy

1. Set up the lab mailer if it is not already (`mailer/README.md`). Without it
   the tool works and its email waits in `outbox/`.
2. Write `compensation.env` with `COMP_PI_EMAIL`.
3. Merge. Then, because the env file was not there for the first start or was
   changed since: `node tools/_lib/deploy.mjs --force compensation`.
4. Open the tool as the PI and add students on the Roster page.

## On your own machine

```bash
cd tools/compensation
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
COMP_DATA_DIR=./data .venv/bin/python -m compensation.seed
COMP_DATA_DIR=./data COMP_PI_EMAIL=pi@example.edu COMP_DEV_USER=pi@example.edu COMP_DEV_ADMIN=1 \
  PORT=8080 .venv/bin/python -m compensation
```

`COMP_DEV_USER` stands in for the gate. A bar at the foot of each page
switches between the PI, two students and an outsider. The deploy runner
never sets it, so it does not exist in production. The seed is all made up;
`--reset` starts it over.

Email is written to `./data/outbox/`. To see the mailer take it, without
sending anything:

```bash
python3 ../../mailer/send.py --outbox ./data/outbox
```

## Tests

```bash
cd tools/compensation && .venv/bin/python -m pytest
```

Everyone in the tests is invented, on reserved example domains, and
`tests/test_fixtures.py` fails if any other address appears. Do not paste a
real participant, student or address into a test, even to reproduce a bug.
