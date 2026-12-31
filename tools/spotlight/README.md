# Spotlight

A lab tool that turns one accepted paper into things a person can paste: an X
thread, a LinkedIn post and a Bluesky post for the day it is accepted and for
the day of the talk, and a look back afterwards, with a photo bank for the
paper's pictures. Each lab
member's posts are written in that member's own style.

Lives at `/tools/spotlight/` behind the lab-tools gate. See `tools/README.md`
for how a tool is built and deployed.

**Nothing is ever posted from here.** There is no account to connect and no
schedule. Every output is text on a page with a Copy button, and a picture to
download.

## Who can do what

| | |
| --- | --- |
| **Any approved lab member** | makes a kit, and keeps their own style |
| **The lab members named on a kit** | open it, confirm its fact sheet, edit its details, write and edit **their own** posts and the lab account's, read each other's |
| **Whoever made a kit** | the same, and can delete it. They need not be on the paper |
| **The PI** | the one person whose email is `SPOTLIGHT_PI_EMAIL` **and** whom the gate calls a site admin. Opens every kit, and sets the lab account's style |
| Everyone else | a kit they are not on answers 404, the same as a kit that does not exist |

Being a site admin is not enough to be the PI.

## How a kit goes

1. **The paper.** A new kit takes the PDF, a description in the person's
   own words (where it was accepted, when the talk is, what it found), or
   both. One model call fills in the paper details and the fact sheet. The
   description is treated like the paper: read once, not kept. Whoever made
   the kit starts as its first author and adds the lab's other authors under
   "people and details". Details a person typed are never replaced by a later read.
   "Fill in the details by hand" gives the full form instead, which is also
   what shows when no model is set up.
1. **Details, by hand.** Title, authors, venue, a link if there is one, the lab members
   on the paper with a role each (first author, co-author, advisor), handles
   for co-authors outside the lab, and the talk when it is known. A DOI or an
   arXiv id fills the first few in (`spotlight/metadata.py`: Crossref, then
   DataCite; three fixed hosts, never a URL someone typed).
2. **Fact sheet.** The paper's PDF is read once into a short sheet: the main
   finding, who and what was studied, the method, three to five results each
   with the sentence of the paper that says so, why it matters, the funder.
   Every quote the model gives is looked for in the paper word for word and
   marked *found* or *not found*.
3. **Overview: check once, confirm once.** The kit's first page holds what was
   read: the paper, the talk and the fact sheet, in one form. A person fixes
   what is wrong and confirms. Confirming is the go-ahead for the rest: every
   set of posts that does not exist yet is written, each lab author's and the
   lab account's, for the acceptance and (with a talk date) the day of the
   talk. Posts that exist are never replaced by a confirm. The sidebar shows
   the kit as a tree of files, each with a spinner while it is being written.
4. **Posts.** One set per person per moment, written from the confirmed sheet
   and from nothing else. Each post shows its length the way its platform
   counts it. Edit, save, copy. A rewrite takes one optional instruction and
   keeps what it replaced for one Restore.
5. **After the talk.** A third set of posts: a thank-you and a look back. It
   is not written when the overview is confirmed, because nothing has happened
   yet. The person types how it went (who they met, what was asked) and the
   posts are written from that and the fact sheet; the model is told to say
   nothing about the conference that the person did not. What they typed is
   kept (`recap` table) so a rewrite still has it.
6. **Photo bank.** Pictures for the paper (a figure, the talk, the poster),
   uploaded by anyone on the kit and open to everyone on it. PNG, JPEG or
   WebP, told by the file's first bytes; 10 MB each, 30 per kit, 40 MB per
   upload. Files are under `/data/photos/<kit>/`, kept exactly as uploaded:
   nothing is stripped from them, so a phone photo keeps its location, and
   the page says so. Whoever uploaded a picture, whoever made the kit, or
   the PI can delete it. **The daily backup covers the database only, not
   the pictures.**

## The paper is not kept

An accepted paper is usually not public yet. The upload is held in memory by
one job, and parsed by a second process with a time and memory limit
(`spotlight/pdftext.py`), which it reaches over a pipe: its text goes to the model, the model's quotes are checked against
it, and both are dropped when the job ends. Nothing of it is written under
`/data`, no table has a column for it, and prompts and replies are never
logged. (While it uploads, a PDF over 1 MB passes through the container's own
temporary folder, which is not `/data` and is gone when the request ends.)

What is kept of a paper is the fact sheet a person confirmed. That is also why
a quote someone types or changes is marked *typed by hand, not checked*: there
is no paper left to check it against. `tests/test_facts.py` puts a marker word
in a paper and fails if it turns up anywhere under the data directory.

The model is VT ARC's, on campus (`https://llm-api.arc.vt.edu/api/v1`,
`GLM-5.3-thinking-high` by default). Nothing goes to any other service.

## Style

Each member has a panel (`/style`): how they write, their rules, up to three
of their own past posts to imitate, their handles. The PI has the same panel for the lab account (`/style/lab`).

**The lab's rules are where everyone starts, not a floor.**
`defaults/rules.txt` is put in each member's rules the first time they open
the panel, and they can change or remove any line. Someone who has never
opened the panel is written for with those rules and nothing else. Changing
the file changes what new members start from and what "put these back" restores;
it does not reach into anyone's saved rules.

A style applies to posts written after it is saved. A person's style is used
for that person's posts only.

Handles are never guessed. A post is given a handle only if its owner wrote it
in their panel, or, for a co-author outside the lab, if it was typed into the
kit. LinkedIn posts use names: LinkedIn does not turn pasted text into tags.

## Lengths

`spotlight/counts.py`, and the same sums in `static/count.js` for the count
that moves as someone types. Keep the two in step.

| | Limit | Counted as |
| --- | --- | --- |
| X | 280 a post | a link is 23 whatever its length; emoji and most non-Latin characters are 2 |
| Bluesky | 300 | characters |
| LinkedIn | 3,000 | characters |

A set that comes back over a limit is asked for once more, with what was too
long spelled out. If it is still over, it is kept and shown with its count
marked: a person shortens it. Nothing is refused for length.

## The reminder

On the day of the talk the lab members on the paper get one email, at 07:00 in
the conference's time zone, or two hours before the talk if that is earlier.
It has the title and a link to the talk-day posts, and none of the posts. It is
not sent once that day is over there, and moving the talk arms it again,
though one person's kits send a mailbox at most three reminders in a day,
and a mailbox gets at most six from everyone.
A reply goes to whoever made the kit.

The tool sends no mail itself. It writes a file to `/data/outbox` and the
lab's mailer sends it (`mailer/README.md`); `spotlight` is listed in
`mailer/sources.json`. Only addresses in `SPOTLIGHT_MAIL_DOMAIN` are written
to a message, because the mailer refuses a whole message over one address
outside it.

## Pages

| | |
| --- | --- |
| `/` | My kits (the PI: every kit) |
| `/new` | A new kit from a PDF or a description. `?by=hand` is the full form; `?lookup=` fills it from a DOI or arXiv id |
| `/style`, `/style/lab` | A member's style; the lab account's (PI only) |
| `/kit/<id>` | Overview: the paper, the talk and the fact sheet to check and confirm; who is on it; delete. `/kit/<id>/facts` is the same page |
| `/kit/<id>/edit` | People, outside co-authors' handles, the "not public before" date, and the rest of the details |
| `/kit/<id>/accepted`, `/kit/<id>/talk` | One person's posts for that moment. `?as=<email>` or `?as=lab` picks whose |
| `/kit/<id>/after` | One person's posts for after the talk, from what they say happened |
| `/kit/<id>/photos` | The photo bank. `/photos/<n>` is one picture; `?save=1` downloads it |
| `/kit/<id>/jobs.json` | How many model runs the kit is waiting on, for the page that polls |

No inline script or style anywhere; the CSP is `default-src 'self'`. Forms are refused unless the
browser says they came from the tool's own pages. Everything typed is shown
through Jinja's escaping and never marked safe.

## Model runs

`spotlight/jobs.py`. A call can wait minutes in ARC's queue, so it never runs
inside a request: the route records a job as working and returns, a thread
makes the call with no database connection open, and the result is stored in
one short transaction. While a page's own run is under way the page is a
loading page: what is being done, the time so far, how long is usual, and
how far the call has got (reading the PDF, waiting for ARC to start, thinking,
writing, with a running count from the stream). Runs left "working" by a
process that has gone are marked failed when the tool starts.

Confirming the fact sheet writes the confirmer's posts for both moments at
once, unless they already exist; the PI on a paper that is not theirs gets the
lab account's. The page polls `jobs.json` and reloads when the run is
done, unless someone is typing in it. Two calls at a time.

The reply is streamed (`spotlight/llm.py`). ARC's default models think before
they answer, the thinking counts against the reply's length, and ARC cuts a
reply that is not streamed at 8,000 tokens: a fact sheet ran out of room
before a word of it was written. A streamed reply has no such limit.

One call gets `SPOTLIGHT_LLM_TIMEOUT` seconds in all, a retry included. A job
still "working" after 35 minutes is taken to have died with the process and
can be run again; if the first run answers after all, its result is dropped
rather than laid over the second run's or over someone's edits.

What the model is told is in `spotlight/prompts.py`. The paper, and everything
a person typed (style, samples, instruction), is fenced in tags and named as
material to work from.

## Design

The lab site's tokens (Summit Alpine, `src/styles/global.css`) and its rules
(`CLAUDE.md` at the repo root): no gray text, 16px body and 14px secondary, no
emoji, amber text in the strong amber. Notices are plain outlined rows with
the first words in bold; nothing is a tinted box with a coloured left edge.

## Settings

In `~/.config/ascend-tools/tools/spotlight.env` on the server (ask an admin;
never commit one):

| | |
| --- | --- |
| `SPOTLIGHT_LLM_BASE_URL` | `https://llm-api.arc.vt.edu/api/v1`. Unset, the tool runs without a model: fact sheets and posts are typed by hand |
| `SPOTLIGHT_LLM_API_KEY` | an ARC API key |
| `SPOTLIGHT_LLM_MODEL` | default `GLM-5.3-thinking-high`. Plain `GLM-5.3` thinks at full effort and did not finish a fact sheet in 15 minutes; one run of this model takes one to six minutes |
| `SPOTLIGHT_LLM_TIMEOUT` | seconds for one call, default 900 |
| `SPOTLIGHT_PI_EMAIL` | the PI's sign-in address. Unset, nobody is the PI |
| `SPOTLIGHT_MAIL_DOMAIN` | default `vt.edu` |
| `SPOTLIGHT_LAB_NAME`, `SPOTLIGHT_LAB_PLACE` | default `ASCEND Lab`, `Virginia Tech`: in the lab account's voice |

## Data

`/data/spotlight.db` (SQLite): `style`, `kit`, `kit_author`, `draft`, `job`.
A copy goes to `/data/backups` once a day, the newest 14 kept, on the same
disk. Migrations are additive and run under a write lock, because the runner
starts each new build beside the old one on the same `/data`.

## Working on it

```bash
cd tools/spotlight
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest

# In a browser, as a made-up PI, with a stand-in model that never leaves the process:
SPOTLIGHT_DEV_USER=pi@example.edu SPOTLIGHT_DEV_ADMIN=1 SPOTLIGHT_PI_EMAIL=pi@example.edu \
  SPOTLIGHT_DATA_DIR=/tmp/spotlight-data SPOTLIGHT_LLM_BASE_URL=mock PORT=8080 \
  .venv/bin/python -m spotlight
```

The footer of every page then has links to become other made-up members.
`SPOTLIGHT_DEV_USER` is never set by the deploy runner, so in production
identity comes from nothing but the gate's headers.
