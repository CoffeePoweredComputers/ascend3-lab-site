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
| `projects` | a team's project submission: its slides, one at a time, with the links in it and its repository's README and file list | one kind each, pick one, suggested from the jots and applied in four blind rounds |
| `genai` | one student's reflection on their AI use for one deliverable and, where they handed them in, their chats with an assistant; the kind of card is stored but hidden | questions about the reflection, and about the chats |
| `survey` | one student's written answer to one open-ended survey question, under the question and the closed-ended choices it explains; one study per question | codes, tick all that apply, written in four rounds |

The stage guides people follow are in [`briefs/`](briefs/). A study's own
version in `briefs/<kind>/` wins over the shared one.

Studies loaded as a set (one per survey question, say) can share a
**series**: `importer.ensure_dataset(..., series="...")` stores it on the
dataset. The dashboard shows a series as one card that opens into a row per
study the person can see, in natural title order.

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
them. `projects` has no Questions and no Open coding, and works in rounds
with suggested codes (below). Its stage 7 is Counts: items per code, by
project, with no themes to write.

`genai` keeps every stage, but the team reads a sample, not every card (stage
1 is called Read and jot). The importer marks the cards outside the sample
`coding_only`; open coding is dealt from the sample. Its calibration rounds
are drawn from the cards nobody read (`Study.rounds_unread`), so coders are
tested on cards they meet cold, as in the final pass, which codes every kept
card.

`survey` works in rounds (`Study.rounds = 4`, `annotate/rounds.py`). When the
team is locked the kept answers are shuffled once and cut into four quarters;
no answer joins after that. Round 1 is read and jotted, then coded together at
one meeting that writes codebook v1. Rounds 2 to 4 are each coded blind (a jot
and codes on every card), reconciled where codes differ, and followed by a
forward-only revision (add, rename or reword, merge, drop) that publishes the
next version. Nothing is coded twice. A code's key is its identity across
versions; merges and drops are kept in `code_change`. Themes counts agreed
codes over all four rounds. It loads with `import_table` from a sheet with
`pid, question, chose, answer`; `pid` is the item's source key
(`Study.id_column`), so a corrected re-download keeps the same items, and it is
never shown. `--series` groups a survey's questions.

`projects` is on the same pathway with the codes suggested (`Study.suggest`),
which changes three things. There is no meeting: the team reads and jots
everything (stage 1 is called Read), the lead asks the model once for the
codes, from everyone's jots (`assist.kinds`), looks the draft over at
`/suggest` and publishes it as v1. Every round, from 1, is then coded blind.
A round's cards are drawn when it is dealt, an equal share of the kept items
no round has yet (`rounds._draw`), so a project loaded later is coded in the
rounds still to come. And its one question is pick-one (`Study.question`):
every submission carries exactly one kind, a split is settled by picking one
of the kinds chosen, and a kind that cards carry can be merged but not
dropped. Jots are never laid side by side; a card's jots are shown together
when its round is reconciled.

Every kind has Quote (`'`): a person marks a card, or a selected passage of
it, to find again on their Quotes page. Marks are private to whoever made
them; the lead's export has them in `quotes.csv`.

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
  On the round pathway the blind codes stay recorded against the version
  dealt; an answer's agreed codes are read through later renames, merges and
  drops by code key.
- **Agreement is frozen when a deck closes.**
- **Any card can be flagged from any deck.** It goes to the lead; a card the
  lead keeps during the final pass is dealt back into it, and the pass does
  not close while a flag waits.
- **Elevation rewards work, not speed or agreement.** A person sees their own
  figure and the team total.

## Run it locally

No real data is needed. The seed script makes a synthetic `decomp` study and a
synthetic `ethics` study; add `--projects` for a `projects` one as well, and
`--genai` for a `genai` one, and `--survey` for a series of three `survey` ones
at the trailhead and a fourth, `survey-midway`, already on round 3.

```bash
cd tools/annotate
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
ANNOTATE_DATA_DIR=./data .venv/bin/python -m annotate.seed      # add --reset to start over
ANNOTATE_DATA_DIR=./data ANNOTATE_DEV_USER=lead@example.edu HOST=127.0.0.1 PORT=8080 .venv/bin/python -m annotate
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
everyone's codes with example items and jots (merge), the final codes with
their counts and example items (themes), or, where the codes are suggested,
everyone's jots item by item with readers numbered and no item text
(`assist.kinds`; one call, a catch-all code is refused, and the record with
the model that answered is `runs/suggest-<track>.json`). Hidden parts of an item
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

A project that arrives later is loaded to be coded, not read:

```bash
./add-projects.sh you@server projects.xlsx submissions.zip --coding-only "Project 3" --go
```

Its submissions are in no reading pass. Anything loaded after the lead has
ended the reading is treated the same way, with or without the flag. They are
coded in the rounds not yet dealt, so load every project before the last
round is dealt (the importer refuses after it), and before the round before
that if the project may need a code of its own: none can be added after the
last round.

**A project's AI-use dataset** (`genai`): a folder with `d1` to `d5`, each
holding `submissions.json`, `conversations.json` and `statements/<pid>.txt`,
and a consent file. Only students marked yes are loaded.

```bash
docker exec ascend-tool-annotate python -m annotate.import_genai /data/incoming/p3 \
    --consent /data/incoming/p3/consent.csv --dataset p3-genai --title "Project 3: AI use" \
    --read 120 --seed 1 --lead you@vt.edu --dry-run
```

Run it with `--dry-run` first, then without. `--read 120` marks 120 cards to
be read, the same number from each kind of card and deliverable, one card a
student; the rest are loaded to be coded only. Keep what it prints: the seed
and the counts are how you report the sample. The same command run again
changes nothing; a larger `--read` keeps the cards already in the sample.
It refuses to take a card out of the reading once someone has seen it.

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
| `annotate/rounds.py` | the round pathway: the deal, the round 1 meeting or the suggested codebook, rounds, reconcile, revise, agreed codes |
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
| `annotate/import_genai.py` | a project's AI-use reflections and chats in, consenting students only, with the reading sample |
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
