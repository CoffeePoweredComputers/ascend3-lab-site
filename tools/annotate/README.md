# Annotation bench

A lab tool for coding a qualitative dataset as a team: read and jot, ask
questions, build your own codes on the same cards as everyone else, merge them
into one codebook, code blind, measure agreement, resolve, repeat. Served at `/tools/annotate/` behind the lab-tools gate (see
[`../README.md`](../README.md)).

It is laid out as a hike. The sidebar is a trail of stages from trailhead to
summit, the work is done one card at a time with a key for every action, and
people gain elevation for work done, measured against real mountains (`annotate/peaks.py`).

## Studies

Several studies run side by side, each with its own roster, codebook and
export. A study has a **kind**, defined in
[`annotate/studies.py`](annotate/studies.py), which says what an item is made
of, what a codebook question can be about, why an item can be excluded and,
for spreadsheet data, which column is which part.

| Kind | An item is | Coded as |
| --- | --- | --- |
| `decomp` | a student's diagram photo with their written approach and challenges | questions about the diagram, and about the reflection |
| `ethics` | a student's topic and ethics question; the lens they ticked is stored but hidden | questions about the question |
| `projects` | a team's project submission: its slides, one at a time, with the links in it and its repository's README and file list | questions about the project |

The stage guides people follow are in [`briefs/`](briefs/). A study's own
version in `briefs/<kind>/` wins over the shared one.

## How access works

The gate admits any approved lab member. Each study has its own **roster**, and
every route checks it. A lab member who is not on a roster gets a refusal page.

- **coder**: everything in the analysis: read and jot, code, edit and publish
  the codebook, take part in the merge, record consensus.
- **lead**: a coder who also runs things: the roster, opening each stage,
  dealing and closing decks, running the merge, the export.
- **site admin** (an admin on the site's `/admin` page): a lead on every
  study, on its roster or not. This is how a study gets its first people: the
  admin opens it and adds them on the Roster page, and can make anyone else
  the lead. An admin who is not on a roster is not part of that team: they
  are dealt no cards and cannot jot or code until they add themselves.

## How the work goes

The team moves together. A stage is locked until the lead has finished the one
before it.

0. **Onboarding.** Everyone presses Start. The lead then locks the team:
   nobody joins after that, and in a study with photos the cleaning is divided
   evenly among the people on it. Taking someone off the roster passes their
   uncleaned photos to the others.

1. **Clean and read.** In a study with photos, the team first cleans them:
   each photo is turned and cropped once, by the person it was dealt to, and
   everyone after sees the crop. Then each person reads every item and jots. Anyone can
   flag an item; the lead keeps or excludes it. People start at different
   points in the order.
2. **Questions.** Each person shares a research question. Anyone can reword
   one or set it aside; a change is a new row, so every earlier wording is
   kept. The lead opening the next stage closes the set for good.
3. **Open coding.** Each person presses Generate once: a model proposes
   candidate codes from their own jots and the team's questions, and their
   jotting closes. The lead deals the same cards to everyone. Each person ticks
   their own codes and candidates on each card and adds new ones with a
   definition; the card a code is made on is its example. The lead closes.
4. **Codebook.** The lead runs the merge once. It groups everyone's codes by
   the cards they share, their names and definitions, and what was jotted
   under them, and proposes one code per group. The team meets: each personal
   code goes into a proposed code, becomes its own, or is dropped. The result
   is written to the codebook draft, which anyone edits and publishes.
5. **Calibration.** Blind rounds on fresh cards, agreement, consensus, a new
   codebook version, repeat. The page lists the codes whose agreement was weak
   in the last round. There is no bar to clear: the lead decides when to move
   on, but the latest version must have been through a round.
6. **Production.** The final pass. Every kept item is coded with the final
   codebook; most by one person, a share (20% by default) by two, and nobody
   is told which. Agreement on the doubled items is frozen at the close.
   Items two people coded differently are settled by consensus.
7. **Themes.** The topic map (items per code, with examples), and the themes
   the team writes over the codes. The lead can ask the model for a first
   proposal, once.
8. **Export.**

A kind of study can leave stages out (`Study.no_stages`). They are off its
trail, their pages are not found, and the stages after them open without
them. `projects` has no Questions and no Open coding: the team reads and jots
(stage 1 is called Read), and when the lead ends the reading everyone's jots
are shown side by side on the Codebook page, where the team writes the draft
directly. One blind round, then the final pass. Its stage 7 is Counts: items
per code, by project, with no themes to write and no model.

## What it guarantees

- **Raw data is never in git or in the image.** It is copied into `/data` on
  the server by an importer. `.dockerignore` and the repo's `.gitignore` both
  exclude `data/`.
- **Photos are never served as files.** Each is rotated, cropped to the triage
  rectangle, resized and re-encoded from pixels, which drops EXIF. The slides
  of a `projects` item are made into plain images before they are loaded
  (`annotate/prepare_projects.py`) and are sent as stored.
- **Coding is blind.** While a deck is open, `repo.visible_annotations`
  returns only the caller's own codes, for leads too. Personal codes and jots
  are read together only by the merge, after open coding closes. The export
  leaves open decks out.
- **A model run happens once**, off the request: the page shows working, ready
  or failed, and only a failed run can be started again.
- **Hidden parts stay hidden.** A written part marked hidden (the ethics lens)
  is never loaded for a page; only the export reads it.
- **Coders never see who.** Pages do not carry the student hash or submission
  id; items are addressed by a random token in a shuffled order. **This does
  not hold for `projects`:** teams put their names on their slides and in
  their repositories, and those are shown as handed in. The tool itself still
  prints no team number and no submitter id.
- **Published codebook versions do not change**, and a deck is pinned to one.
- **Agreement is frozen when a deck closes.**
- **Elevation rewards work, not speed or agreement.** A person sees their own
  figure and the team total.

## Run it locally

No real data is needed. The seed script makes a synthetic `decomp` study and a
synthetic `ethics` study; add `--projects` for a `projects` one as well.

```bash
cd tools/annotate
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
ANNOTATE_DATA_DIR=./data .venv/bin/python -m annotate.seed      # add --reset to start over
ANNOTATE_DATA_DIR=./data ANNOTATE_DEV_USER=lead@example.edu PORT=8080 .venv/bin/python -m annotate
```

Open <http://127.0.0.1:8080/>. `ANNOTATE_DEV_USER` stands in for the gate's
headers; the bar at the bottom of the page switches between the seeded lead,
two coders and an outsider. Add `ANNOTATE_DEV_ADMIN=1` to be a site admin as
yourself. The deploy runner never sets these variables, so neither exists in
production.

Tests:

```bash
.venv/bin/python -m pytest
```

As the server runs it (see step 5 of [`../README.md`](../README.md)):

```bash
docker build -t annotate -f tools/annotate/Containerfile tools/annotate
mkdir -p /tmp/annotate-data
docker run --rm -p 127.0.0.1:8080:8080 -e PORT=8080 -e HOME=/tmp \
  -e TOOL_ROOT_PATH=/tools/annotate -v /tmp/annotate-data:/data \
  --user "$(id -u):$(id -g)" --cap-drop ALL --memory 512m annotate
```

Without the gate in front there are no identity headers, so every page but
`/healthz` answers 403. That is the intended behaviour.

## The model

Any OpenAI-compatible chat endpoint, set in the tool's secrets file on the
server (`~/.config/ascend-tools/tools/annotate.env`):

```
ANNOTATE_LLM_BASE_URL=https://.../v1
ANNOTATE_LLM_API_KEY=...
ANNOTATE_LLM_MODEL=...
```

or Claude Code, which is in the image and is run once per call with every
tool switched off:

```
ANNOTATE_LLM_BASE_URL=claude-code
ANNOTATE_LLM_MODEL=opus
ANTHROPIC_API_KEY=...          # or CLAUDE_CODE_OAUTH_TOKEN=..., from `claude setup-token`
```

Through Claude Code a person's candidate codes are built in steps
([`annotate/steps.py`](annotate/steps.py)), each a separate call that sees no
other call's reply: draft the codes from the jots and the team's questions,
two coders apply the draft to half the items, revise from where they
disagreed, two more coders apply the result to every item. It takes several
minutes; the page says which step it is on. The whole run (drafts, what each
coder did, agreement, what changed) is written to
`runs/candidates-<track>-<person>.json` in the tool's data directory. Over an
endpoint the candidates still come from one call.

To swap the model, change those settings. To swap how Claude Code is
called, it is one function, `_claude` in [`annotate/llm.py`](annotate/llm.py).
To swap the procedure, it is `steps.candidates`, which is handed a function
from a prompt to a reply and knows nothing else about the model.

It is sent one person's jots with the items they are about (candidates),
everyone's codes with example items and jots (merge), or the final codes with
their counts and example items (themes). Hidden parts of an item
are never sent. With no base URL the tool works without a model: no
candidates, and the merge groups by shared cards and names alone. Locally,
`ANNOTATE_LLM_BASE_URL=mock` is a stand-in that never leaves the process.

## Load a dataset

Once, on the server, after the tool's first deploy. Copy the data into the
tool's data directory, import, then delete the copy. Both importers take
`--dry-run`, can put a `--lead` on the roster (optional: a site admin can open
the study and add people without it),
start photos uncleaned and text in the data, and can be run again: what is already there is left
alone with its triage and codes, and only new items are added.

**A folder of diagrams** (`decomp`):

```bash
rsync -a Decomp_Anon/ ascend3:~/ascend-tools-data/annotate/incoming/decomp/
docker exec ascend-tool-annotate python -m annotate.importer /data/incoming/decomp \
    --dataset decomp --title "Decomposition diagrams" --lead you@vt.edu
```

It expects `manifest.csv`, `comments.jsonl` and
`by_project/Homework<NN>_<project>/<hash>/vt_<project>_<id>_diagram.jpeg`.

**A spreadsheet of form responses** (`ethics`), `.xlsx` or `.csv`:

```bash
docker exec ascend-tool-annotate python -m annotate.import_table /data/incoming/responses.xlsx \
    --dataset ethics-w6 --kind ethics --title "CS2114 ethics questions, week 6" \
    --occasion Week06 --lead you@vt.edu
```

Columns are found by their header text, so a reordered sheet still loads, and a
later download of the same form adds only the new responses.

**Project submissions** (`projects`), in two steps, because slides have to be
turned into page images and the server has nothing that can do it. On a
machine with LibreOffice, poppler and git:

```bash
ANNOTATE_DATASET=projects ANNOTATE_TITLE="Course projects" ANNOTATE_TERM="Fall" \
    ./add-projects.sh you@server projects.xlsx submissions.zip          # shows what would be loaded
    ./add-projects.sh you@server projects.xlsx submissions.zip --go     # loads it
```

That runs `annotate.prepare_projects` here (the spreadsheet has a row per
submission; the zip has a folder per project with files named `group<N>_...`),
copies the bundle to the server and runs `annotate.import_projects` there. A
submission is known by its project and team, so a later download of the same
sheet adds only what is new. Slides behind a link that needs signing in are
held back and listed; export each as `<key>.pdf` into
`data/incoming/<dataset>/overrides/` and run it again.

A submission with no slides (only a repository link) is not loaded, and links
are loaded hidden. Each new submission is held for a lead until its slides
are reviewed: after loading, the script runs the scrub pipeline
(`annotate.scrub run`) on the server, which needs the names list at
`~/ascend-tools-data/scrub-names.txt` (or `SCRUB_NAMES`) and refuses to load
without it. Then review the new pages (below); each submission is let in
once all its pages are reviewed.

A project that arrives after the codebook is written is loaded to be coded,
not read:

```bash
./add-projects.sh you@server projects.xlsx submissions.zip --coding-only "Project 3" --go
```

Its submissions are in no reading pass and no calibration round, and are
dealt in the final pass. Anything loaded after the lead has ended the reading
is treated the same way. Load every project before the final pass is dealt:
the deal is made once, and the importer refuses after it.

### Black out names on a projects study's slides

`annotate.scrub` covers identifiers on the slides in place, on the server's
host, and masks them in the links, README and file list. A page is
overwritten by a copy of the same name and size and an item keeps its page
count, so jots, codes and every other row are untouched: they are keyed by
the item, not by a page's bytes.

Run it in your own terminal: the pages and names are not for anyone else's
eyes, a model's included.

```bash
cd tools/annotate
.venv/bin/pip install rapidocr_onnxruntime                     # once; OCR, not needed by the app
.venv/bin/python -m annotate.scrub start ~/ascend-tools-data/scrub-names.txt
.venv/bin/python -m annotate.scrub status                      # step, counts, minutes left
.venv/bin/python -m annotate.scrub review                      # http://127.0.0.1:8765
```

`start` runs the pipeline (`run`) as a user service, at low priority, so it
goes on after you log out. It backs up every page once, reads every page once
with OCR into a private cache, covers what it finds on the live pages, hides
the links and masks the README and file list (`[NAME]`), and flags pages for
review: every page with a box, and each submission's first and last slide.
Only first and last slides are boxed automatically (`--all-pages` boxes the
middle ones too): middle slides hold the work, and a match there is almost
always an ordinary word.
It picks up where it stopped, and a run again does only what is new; matching
works from the cache in seconds, so a longer names list or a keep-list needs
no new OCR. `systemctl --user stop scrub-<dataset>` stops it.

`names.txt` has a line per person: their name, then any emails or usernames,
comma-separated. `scrub-keep.txt` beside it lists words never to take for a
name. Matched: emails, VT ID numbers, `@handles`, GitHub owners and listed
usernames in any case; listed name words only where capitalized, also where
OCR lost a space (`byWill`). A name that is also an English word (Will, Max,
Long) counts only beside another name, on a line with a name that is not a
word, or on a line about people (team, by, members). On slides every web
address is covered whole. `text-report.txt` in the work folder lists what
the text step masked; read it yourself.

The review page shows the flagged pages in a grid, boxes drawn on. Enter
marks a screen reviewed; click a slide to fix it. Every save goes live at
once, and a reviewed page is never matched again. OCR reads typed text only:
handwriting and names in images are found by the review.

Everything is kept in `~/ascend-tools-data/scrub/<dataset>/`, outside the
folder the container sees: the originals, the OCR cache, `boxes.json`
(positions only), the text as loaded, and a database backup before each text
change. `restore` puts every original page back; `text --restore` the text.

Submissions loaded later by `add-projects.sh` are held from coders; the
script runs the pipeline, and the review page lets each one in once all its
pages are reviewed.

## Add a kind of study

1. Add a `Study` to `annotate/studies.py`.
2. Write its guides in `briefs/<kind>/` for the stages that are about the data:
   onboarding, clean and read, questions, codebook, export.
3. If it is not a spreadsheet, write an importer that calls
   `importer.ensure_dataset`, `ensure_source` and `add_item`.

## Layout

| | |
| --- | --- |
| `annotate/main.py` | routes |
| `annotate/repo.py` | every query, and the blindness and immutability rules |
| `annotate/studies.py` | what differs between kinds of study |
| `annotate/auth.py` | identity from the gate, roster check |
| `annotate/stats.py` | agreement statistics, pure functions |
| `annotate/agreement.py` | builds the item x coder tables for a deck |
| `annotate/llm.py` | one call to a chat model |
| `annotate/assist.py` | the model jobs: candidate codes, merge proposal, theme proposal |
| `annotate/steps.py` | candidate codes built in steps: draft, two coders, revise, two coders |
| `annotate/merge.py` | grouping personal codes, pure functions |
| `annotate/images.py` | rotate, crop, strip, cache |
| `annotate/importer.py`, `import_table.py`, `tabular.py` | real data in |
| `annotate/prepare_projects.py`, `import_projects.py`, `add-projects.sh` | project submissions in: converted on a developer's machine, loaded on the server |
| `annotate/seed.py` | synthetic data in |
| `annotate/export.py` | CSVs out |
| `annotate/db.py` | schema, additive migrations, daily backup to `/data/backups` |
| `briefs/` | the stage guides, markdown |
| `static/deck.js`, `crop.js`, `theme.js` | keys, the trail marker and turning slides, the crop box, light and dark |

The statistics use the same formulas as the wiki's `KappaCalculator`, and the
tests assert its presets, so the tool and the lesson agree.

## Not built yet

A model check that definitions are applied consistently, sending diagram
photos to the model, structured diagram transcription, and video or
transcript-segment items.
