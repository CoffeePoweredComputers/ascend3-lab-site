# Reading goals

A lab tool for reading papers together. Each reader picks a weekly goal, logs
each paper with a short reflection, and climbs: every point is ten feet of
elevation, measured against real mountains. The lab sees a feed of what was
read, a must-read list, and a leaderboard. A Discord bot on the same server
reads what happens from a small API.

Lives at `/tools/reading/` behind the lab-tools gate. See `tools/README.md`
for how a tool is built and deployed.

## Who can do what

| | |
| --- | --- |
| **A reader** | any approved lab member who pressed Join and picked a goal. Logs papers, reads everyone's reflections, flags must-reads, tags labmates |
| **The PI** | the one person whose email is `READING_PI_EMAIL` **and** whom the gate calls a site admin. Reads everything without joining, sets break weeks, voids an entry, sets a reader inactive, exports. Joins like anyone else to appear on the board |
| A lab member who has not joined | sees the Join page and nothing else |

Being a site admin is not enough to be the PI.

## The rules

All of the arithmetic is in `reading/scoring.py`, which touches no database.
Nothing computed is stored: points, streaks, ranks and altitude are worked out
from the rows each time, so voiding an entry corrects everything at once.

| What | Points | Limit |
| --- | --- | --- |
| A paper with a reflection | 10 | the first 5 a week score; later ones are still in the feed |
| Read and written up without GenAI | +2 | on those same 5 |
| Meeting your weekly goal | +20 | once a week, the same for any goal size |
| Someone reads a paper you tagged them on, or flagged must-read | +5 to you | one credit per paper and reader; 15 a week |

The most a week can score is 95.

- **Week.** Monday to Sunday, Eastern. A reflection belongs to the week it was
  first saved in, by the server's clock; editing it later does not move it.
- **Goal.** 1 to 5 papers a week, the reader's own choice. The first goal
  applies to the week of joining. A change starts the next Monday.
- **Streak.** Consecutive weeks the goal was met. The week someone joins is
  never held against them. "Weeks met" and "best streak" never go down.
- **Freeze.** One a month, never more. A missed week with a streak going
  spends it and the streak stays. It refills with the first Monday of the
  next month. There is nothing to earn.
- **Break weeks.** The PI switches a week off for everyone: no goal, no goal
  bonus, no streak change. Papers still score.
- **Reflection.** Three prompts, all required, 60 words between them, 4,000
  characters at most. A word-for-word copy of one of your earlier ones is
  refused. Nothing grades the text; the whole lab can read it.
- **GenAI.** Every reflection answers "Did you use GenAI on this paper?". The
  answer is shown to its author only. The PI sees one number: the share of
  the lab's reflections answered "no".
- **Recommendations.** A must-read flag or a tag earns nothing by itself. The
  credit arrives when the other person writes their own reflection, and only
  if the flag or tag was there first. A tag naming the reader beats a flag;
  otherwise the earliest wins. Up to 3 tags a paper; a tag stays once made.
- **One entry per reader per paper.** A paper is recognised by its DOI, its
  arXiv id, or failing both its title.

## The climb

Lifetime points become feet: **1 point is 10 feet** (`FEET_PER_POINT`). The
mountains are `reading/peaks.py`, a copy of the annotation bench's list (each
tool's image is built from its own folder, so it cannot be imported). When
that list changes in `tools/annotate/`, copy it again.

Why ten. The annotation bench gives 25 ft for a coded card and 50 for a memo,
so one paper at 100 to 120 ft is two or three memos, which is about right for
the work. More to the point, it puts a semester where the list is interesting:

| Reading for 15 weeks | Points | Feet | Climbs past |
| --- | --- | --- | --- |
| Goal of 1, met | 480 | 4,800 | McAfee Knob, Old Rag, Sharp Top, Ben Nevis, Doom Mons (Titan) |
| Goal of 2, met | 660 | 6,600 | Mount Rogers, Mount Washington; Mount Mitchell is next |
| Goal of 5, met | 1,200 | 12,000 | Mount Olympus, Caloris Montes (Mercury); Mount Fuji is next |
| The most possible | 1,425 | 14,250 | Mount Fuji, Mauna Kea, Pikes Peak |

At 5 ft a point a steady semester (goal of 2) would end at 3,300 ft, just past
McAfee Knob; at 25 it would end at 16,500 ft and Everest would fall within a
year. At ten, Everest (29,032 ft) is a few years of steady
reading for one person, and a lab of eight passes it together in a semester.
Below 5,000 ft there is a named peak every few dozen feet, so nearly every
paper passes something. The **landmarks** (Virginia's peaks, the famous ones,
everything off Earth) are the ones worth a moment.

Altitude shows in four places:

- **My week**: altitude, the last peak passed, the next one and how far. The
  sidebar draws the trail from the last landmark to the next four, with you
  and your labmates on it.
- **After saving a reflection**: a "You climbed past ..." banner when the
  save crossed a landmark.
- **The leaderboard**: each reader's altitude and current peak beside their
  points.
- **The lab, together**: everyone's feet added up, on the leaderboard and in
  the sidebar.

The landmark just crossed also goes to the bot, as `climbed_past` in
`paper.logged` and `goal.met`.

## Pages

| | |
| --- | --- |
| `/` | My week: the goal, streak, freeze, altitude, papers tagged for you, your to-read list, this week's papers, the latest from the lab. Before joining: the Join page |
| `/log` | Paste a DOI, arXiv id or link and press Look up, or type the details. Then the reflection, the GenAI question, must-read and tags. `?paper=<id>` starts from a paper the lab already has. "Save to my list" puts the paper on your to-read list instead, with no reflection and no points; "Mark as read" on My week brings it back here |
| `/entry/<id>` | A paper and one reader's reflection. Its author can change it; the PI can void or restore it |
| `/feed` | Every reflection, newest first. `?show=mustreads` or `tagged` |
| `/must-reads` | Flagged papers, the ones you have not read first |
| `/board` | The leaderboard. `?period=week` (default, resets every Monday) or `all` |
| `/settings` | Goal, display name, Discord user id |
| `/admin` | PI only: readers and their last 8 weeks, break weeks, the CSV export, bot status |

No inline script or style anywhere; the CSP is `default-src 'self'`. Forms
are refused unless the browser says they came from the tool's own pages.

## Looking a paper up

`reading/metadata.py`, with the bib checker's rules: Crossref first; on a 404,
`doi.org/ra/<prefix>` says who registered the DOI, and DataCite is asked if it
was DataCite. An arXiv id is looked up at DataCite as `10.48550/arXiv.<id>`.
One retry on a 429. Any failure leaves the form to be typed.

What someone pastes is only searched for a DOI or arXiv id by pattern. The
tool never fetches a URL a reader typed; it calls those three hosts only.

## The bot

The bot runs on ascend3 and calls the tool's loopback port, which is past
nginx and the gate:

```
http://127.0.0.1:<port>/api/v1/...        Authorization: Bearer <READING_BOT_TOKEN>
```

`<port>` is `tools.reading.port` in `~/.local/state/ascend-tools/status.json`;
the runner keeps a tool's port once assigned. With no token set the API
answers 503. A wrong or missing token is 401. Everything is a GET.

| Route | Returns |
| --- | --- |
| `/api/v1/events?after=<id>&limit=100` | `{ "events": [...], "next": <id> }`. Store `next` and send it back as `after`. At most 500 at a time |
| `/api/v1/leaderboard?period=week\|all` | the board now: `week`, `lab_papers`, `lab_feet`, `lab_peak`, `rows`, `unranked` |
| `/api/v1/members` | each reader: goal, papers this week, points, streak, freeze, feet, peak, next peak |
| `/api/v1/members/<id>` | one reader, plus `tagged`: papers waiting for them |
| `/api/v1/mustreads` | flagged papers with who flagged them and how many have read each |

Nothing is pushed. There are no webhooks.

### Events

```json
{ "id": 412, "v": 1, "type": "paper.logged", "at": "2026-12-11T15:04:05+00:00", "week": "2026-12-07", "data": {} }
```

`member` is `{ "id", "name", "discord_id" }` (`discord_id` may be null).
`paper` is `{ "id", "title", "authors", "year", "venue", "doi", "url" }`.
`link` is the entry's page. `climbed_past` is null or
`{ "name", "feet", "where", "url" }`.

| Type | When | `data` |
| --- | --- | --- |
| `paper.logged` | a reflection is saved | `entry_id`, `member`, `paper`, `note`, `link`, `points` (gained by this save), `feet` (altitude now), `climbed_past` |
| `mustread.flagged` | an entry is flagged, once per entry | `entry_id`, `member`, `paper`, `note`, `link` |
| `member.tagged` | one per tagged person | `entry_id`, `by`, `tagged`, `paper`, `note`, `link` |
| `recommendation.read` | a tagged or must-read paper is read by someone else | `recommender`, `reader`, `paper`, `points` (5, or 0 past the weekly 15), `via` (`tag` or `mustread`) |
| `goal.met` | the reflection that reaches the goal is saved, once a week per reader | `member`, `goal`, `papers`, `streak_weeks`, `feet`, `climbed_past` |
| `streak.at_risk` | from Friday 09:00 Eastern: readers with a streak who are short. Once a week per reader. Not in a break week | `member`, `goal`, `papers_done`, `papers_needed`, `streak_weeks`, `freeze_available`, `week_ends_at` |
| `leaderboard.weekly` | from Monday 08:00 Eastern, for the week just closed | `lab_papers`, `lab_feet`, `lab_peak`, `rows` (each: `rank`, `member`, `points`, `papers`, `goal`, `goal_met`, `streak_weeks`, `weeks_met`, `feet`, `peak`), `unranked` |

No payload carries an email address, a word of a reflection, or a GenAI
answer. Nothing is emitted when a streak ends.

An event is written in the same transaction as the change that caused it. The
timed ones, and the once-only ones, carry a key and are inserted with
`OR IGNORE`, so the pre-flight container running beside the live one cannot
emit them twice.

## What it keeps, and where

Everything is under `/data` (`~/ascend-tools-data/reading/` on the server),
which the tool closes to everyone but its owner at startup:

| | |
| --- | --- |
| `reading.db` | readers, goals, papers, entries, tags, to-read lists, break weeks, events |
| `backups/` | a daily copy of the database, the newest 14 |

The backups are on the same disk. They guard against a bad edit, not against
losing the server.

## Settings

`~/.config/ascend-tools/tools/reading.env` on the server, `chmod 600`:

| | |
| --- | --- |
| `READING_PI_EMAIL` | **required.** The PI's VT email. Unset, nobody can void, set a break or export |
| `READING_BOT_TOKEN` | what the bot sends. Unset, the API is off. `openssl rand -hex 32` |
| `READING_CONTACT_EMAIL` | sent to Crossref as `mailto`. Defaults to the PI's |
| `READING_AT_RISK_AT` | when `streak.at_risk` is due, Eastern. Default `Fri 09:00` |
| `READING_WEEKLY_AT` | when `leaderboard.weekly` is due, Eastern. Default `Mon 08:00` |
| `READING_SITE_ORIGIN` | for links in events. Default `https://ascend3.cs.vt.edu` |

The file is read only when the container starts. After changing it:
`node tools/_lib/deploy.mjs --force reading`.

## First deploy

1. Write `reading.env` with `READING_PI_EMAIL` and `READING_BOT_TOKEN`.
2. Merge. Then, because the env file was not there for the first start or was
   changed since: `node tools/_lib/deploy.mjs --force reading`.
3. Give the bot the token and the port from `status.json`.

## On your own machine

```bash
cd tools/reading
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
READING_DATA_DIR=./data .venv/bin/python -m reading.seed
READING_DATA_DIR=./data READING_PI_EMAIL=pi@example.edu READING_DEV_USER=pi@example.edu READING_DEV_ADMIN=1 \
  READING_BOT_TOKEN=dev PORT=8080 .venv/bin/python -m reading
```

`READING_DEV_USER` stands in for the gate. A bar at the foot of each page
switches between the PI, three seeded readers and a newcomer who has not
joined. The deploy runner never sets it, so it does not exist in production.
The seed is all made up; `--reset` starts it over.

To see what the bot would see:

```bash
curl -H 'Authorization: Bearer dev' 'http://127.0.0.1:8080/api/v1/events?after=0'
```

## Tests

```bash
cd tools/reading && .venv/bin/python -m pytest
```

Everyone in the tests and the seed is invented, on reserved example domains,
and every paper is invented under the `10.5555` DOI prefix.
`tests/test_fixtures.py` fails if any other address or DOI appears. Nothing
in the tests touches the network: the registries are played by a dictionary.
