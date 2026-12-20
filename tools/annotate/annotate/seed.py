"""A small synthetic dataset, so the tool can be developed and demoed with no
real student data anywhere near it.

    ANNOTATE_DATA_DIR=./data python -m annotate.seed [--reset]

Two studies. "demo": twelve submissions, each a drawn "diagram" (a few
sideways, one with a stand-in for something identifying, one missing) with an
approach and a challenges reflection. "ethics-demo": fourteen invented ethics
questions with a topic and a hidden lens. Each has a lead, two coders and a
published codebook, and stands at calibration. Running it again changes nothing; --reset deletes the data
directory first.

With --projects there is a third, "projects-demo": eight invented team
project submissions, each a few drawn slides (one is only a repository), with
the same three people on it and the team at the trailhead.

With --genai, "genai-demo": seven invented reflections on AI use, with chats
that read, one that only partly did, one that did not, and students who
handed in no chat or used no AI. The team is on the reading.

With --survey, a series of three invented survey-question studies,
"survey-demo-q1" to "q3", one answer per student per question, with the same
three people on each and the team at the trailhead; and "survey-midway", a
fourth with sixteen answers already part-way: codebook v2 published, round 3
dealt, the lead's cards coded and the two coders' still to do.
"""

from __future__ import annotations

import csv
import io
import json
import random
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

from annotate import config, db, import_projects, import_table, importer, repo, studies

PEOPLE = (("lead@example.edu", "lead"), ("coder1@example.edu", "coder"), ("coder2@example.edu", "coder"))
HOMEWORKS = (("Homework05", "text_stats"), ("Homework06", "grade_report"))
STEPS = ("split", "count", "average", "longest", "report", "clean", "filter", "total")
APPROACH = (
    "I listed the outputs first and worked backwards to what each step needed as input.",
    "I started by writing the steps in order and then drew boxes around them.",
    "I thought about which parts could be reused and made those their own step.",
)
CHALLENGES = (
    "Deciding what counts as one step was hard. I kept wanting to write the code.",
    "It was hard to describe a loop without writing the loop.",
    "Fine.",
    "Connecting the boxes was confusing because I was not sure what the arrows should mean.",
)

# (key, name, single or multi, what it is about, codes)
CODEBOOK = [
    ("relation", "Relation type", "single", "diagram", [
        ("sequence", "Sequencing", "Arrows give the order steps run in."),
        ("dataflow", "Data flow", "Arrows show one step's output feeding another's input."),
        ("unclear", "Unclear", "No diagram, no arrows, or their meaning cannot be told."),
    ]),
    ("issues", "Issues", "multi", "diagram", [
        ("vague", "Vague language", "A description too underspecified to implement."),
        ("code-on-paper", "Code on paper", "The description is code or near-code, not intent."),
        ("no-io", "Missing input or output", "A step with no stated input or output."),
    ]),
    ("challenge", "Challenge named", "multi", "challenges", [
        ("granularity", "Step granularity", "Deciding what should be one step."),
        ("abstraction", "Abstraction", "Describing without writing code."),
        ("relations", "Relations", "Deciding how steps connect."),
    ]),
]


# Invented, in the shape of the real form: topic, question, the lens ticked.
QUESTIONS = [
    ("AI writing code", "If an assistant writes most of my program, who answers for the bugs in it?", "Duty: what do I owe the users and what do they expect from me?"),
    ("ai code", "Is it honest to hand in code I could not have written myself?", "Character: What does this action say about me?"),
    ("Face recognition", "Can a person consent to being scanned in a public place?", "Duty: what do I owe the users and what do they expect from me?"),
    ("faces", "Who is harmed when a face match is wrong, and who pays for it?", "Outcomes: What is the sum of my actions?"),
    ("Jobs", "Should a company replace a team with a model if the product gets better?", "Outcomes: What is the sum of my actions?"),
    ("AI taking jobs", "Do I owe anything to the people my software puts out of work?", "Moral distance: many hands"),
    ("Feeds and attention", "Is it wrong to design a feed to be hard to put down?", "Character: What does this action say about me?"),
    ("attention", "How many small nudges add up to manipulation?", "Outcomes: What is the sum of my actions?, Moral distance: many hands"),
    ("Self-driving cars", "Whose safety should the car put first?", "None, or not sure"),
    ("Environment", "Does the energy a model uses outweigh what it is used for?", "Outcomes: What is the sum of my actions?"),
    ("AI", "How do we regulate ai", "None, or not sure"),
    ("Academic integrity", "Is using a chatbot for homework different from asking a friend? Where is the line?", "Character: What does this action say about me?"),
    ("Data", "If I only store the data and someone else misuses it, is that on me?", "Moral distance: many hands"),
    ("Ai", "Ai", "None, or not sure"),
]
ETHICS_CODEBOOK = [
    ("topic", "Topic area", "single", "question", [
        ("ai-code", "AI writing code", "Authorship, honesty or responsibility when a model writes the code."),
        ("faces", "Faces and surveillance", "Recognition, scanning, consent to being identified."),
        ("work", "Jobs", "Software replacing or changing people's work."),
        ("attention", "Feeds and attention", "Design that shapes what people look at and for how long."),
        ("other", "Other", "A clear topic that is none of the above."),
        ("unclear", "Unclear", "No topic can be told from the response."),
    ]),
]


def draw_diagram(rng: random.Random, sideways: bool, identifying: bool) -> bytes:
    image = Image.new("RGB", (900, 1200), (247, 246, 240))
    pen = ImageDraw.Draw(image)
    previous = None
    for i, name in enumerate(rng.sample(STEPS, rng.randint(3, 5))):
        x, y = 120 + rng.randint(-40, 260), 90 + i * 210
        pen.rectangle((x, y, x + 380, y + 140), outline=(70, 60, 140), width=4)
        pen.text((x + 16, y + 14), name, fill=(40, 40, 40))
        pen.text((x + 16, y + 52), "I: list of words", fill=(90, 90, 90))
        pen.text((x + 16, y + 84), "O: a number", fill=(90, 90, 90))
        if previous:
            pen.line((previous[0] + 190, previous[1] + 140, x + 190, y), fill=(200, 80, 70), width=4)
        previous = (x, y)
    if identifying:
        # Stands in for a face reflected in a screen: the thing triage is for.
        pen.ellipse((690, 40, 860, 240), fill=(205, 170, 150))
        pen.text((725, 130), "FACE", fill=(90, 40, 40))
    if sideways:
        image = image.transpose(Image.Transpose.ROTATE_90)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=80)
    return out.getvalue()


def run() -> bool:
    """Returns False if the demo dataset was already there."""
    db.init()
    rng = random.Random(7)
    with db.db() as conn:
        if conn.execute("SELECT 1 FROM dataset WHERE slug = 'demo'").fetchone():
            return False
        dataset_id, track_id = importer.ensure_dataset(conn, "demo", "Demo study (synthetic)", "decomp")
        decomp = studies.get("decomp")
        with tempfile.TemporaryDirectory() as scratch:
            n = 0
            for student in range(6):
                for homework, project in HOMEWORKS:
                    key = (f"demo{student:08x}", homework, project)
                    source_id = importer.ensure_source(conn, dataset_id, key, str(900000 + n))
                    photo = None
                    if n != 10:  # one student handed in no diagram
                        photo = Path(scratch) / f"{n}.jpg"
                        photo.write_bytes(draw_diagram(rng, sideways=n in (3, 8), identifying=n == 5))
                    parts = [("approach", rng.choice(APPROACH), False), ("challenges", rng.choice(CHALLENGES), False)]
                    importer.add_item(conn, track_id, source_id, "demo", decomp, photo, parts)
                    n += 1
        # Leave the awkward ones for triage; clear the rest so there is
        # something to read and code straight away.
        conn.execute(
            "UPDATE item_state SET status = 'cleared', updated_by = 'seed' WHERE item_id IN"
            " (SELECT i.id FROM item i JOIN source s ON s.id = i.source_id"
            "  WHERE i.track_id = ? AND s.submission_id NOT IN ('900003', '900005', '900008'))",
            (track_id,),
        )
        _team_and_codebook(conn, track_id, decomp, CODEBOOK)

        ethics = studies.get("ethics")
        dataset_id, track_id = importer.ensure_dataset(conn, "ethics-demo", "Ethics questions (synthetic)", "ethics")
        for n, (topic, question, lens) in enumerate(QUESTIONS):
            source_id = importer.ensure_source(conn, dataset_id, (f"resp{n:08x}", "Week06", ethics.task))
            parts = [("topic", topic, False), ("question", question, False), ("lens", lens, True)]
            importer.add_item(conn, track_id, source_id, "ethics-demo", ethics, None, parts)
        _team_and_codebook(conn, track_id, ethics, ETHICS_CODEBOOK)
    return True


BUILT = ("a card game", "a budget tracker", "a playlist manager", "a pet shelter log", "a quiz app", "a recipe box")
# (project, team, slides, has a repository): what the synthetic projects study holds.
SUBMISSIONS = [
    ("Project 1", 1, 3, False), ("Project 1", 2, 4, True), ("Project 1", 3, 0, True), ("Project 1", 4, 3, False),
    ("Project 1", 5, 2, False), ("Project 2", 1, 3, True), ("Project 2", 2, 3, False), ("Project 2", 4, 2, False),
]


def draw_slide(title: str, line: str, size: tuple[int, int]) -> bytes:
    image = Image.new("RGB", (1600, 900), (250, 249, 245))
    pen = ImageDraw.Draw(image)
    pen.rectangle((0, 0, 1600, 150), fill=(70, 60, 140))
    pen.text((60, 60), title, fill=(255, 255, 255))
    pen.text((60, 240), line, fill=(40, 40, 40))
    image.thumbnail(size)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=80)
    return out.getvalue()


def project_bundle(folder: Path, submissions) -> Path:
    """A bundle in the shape annotate/prepare_projects.py makes, drawn here:
    manifest.json and each submission's slides and thumbnails."""
    entries = []
    for project, team, slides, has_repo in submissions:
        number = int(project.split()[-1])
        key = f"p{number}-g{team:03d}"
        built = BUILT[(number * 3 + team) % len(BUILT)]
        for n in range(1, slides + 1):
            where = folder / "items" / key
            where.mkdir(parents=True, exist_ok=True)
            title = f"We built {built}" if n == 1 else f"Slide {n}"
            (where / f"p{n:02d}.jpg").write_bytes(draw_slide(title, f"{project}, slide {n} of {slides}", (1600, 1600)))
            (where / f"t{n:02d}.jpg").write_bytes(draw_slide(title, "", (320, 320)))
        entries.append({
            "key": key, "project": project, "group": team, "pages": slides, "held": "",
            "concepts": "Class design, handling bad input, testing" if number == 1 else "Generics, a linked chain",
            "links": [f"https://example.org/demo/{key}"] if has_repo else [],
            "readme": f"# {built.title()}\n\nRun Main. Tests are in the test folder." if has_repo else "",
            "files": "README.md\nsrc/Main.java\nsrc/Model.java\ntest/ModelTest.java" if has_repo else "",
        })
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "manifest.json").write_text(json.dumps({"version": 1, "items": entries}), encoding="utf-8")
    return folder


def projects() -> bool:
    """The synthetic projects study. Returns False if it was already there."""
    db.init()
    with db.db() as conn:
        if conn.execute("SELECT 1 FROM dataset WHERE slug = 'projects-demo'").fetchone():
            return False
    with tempfile.TemporaryDirectory() as scratch:
        import_projects.run(project_bundle(Path(scratch), SUBMISSIONS), "projects-demo", "Team projects (synthetic)", "Demo term")
    with db.db() as conn:
        track_id = conn.execute(
            "SELECT t.id FROM track t JOIN dataset d ON d.id = t.dataset_id WHERE d.slug = 'projects-demo'"
        ).fetchone()["id"]
        for email, role in PEOPLE:
            repo.add_roster(conn, track_id, email, role)
    return True


CODE_ANSWER = """You're getting `NullPointerException` because `current.next` is read after `current` has
already become `null` on the last pass. Check `current` itself in the loop condition:

```java
public boolean contains(T item) {
    Node<T> current = head;
    while (current != null) {
        if (current.data.equals(item)) {
            return true;
        }
        current = current.next;
    }
    return false;
}
```

Two things to test:

1. an empty list (`head == null`)
2. the item in the **last** node"""

PLAN_ANSWER = """## A plan for the scope document

| Section | What to write |
| --- | --- |
| Problem | Who has it and why it matters |
| Users | Two or three kinds of user |
| Must have | The three features you will build first |

### Choosing *exceeds* goals

Pick one stretch feature per person, such as saving the board to a file. <b>Keep it small.</b>"""

# (deliverable, reported, tools, reflection, chats): an invented card of each kind.
GENAI = [
    ("D3 First prototype", "Yes", "ChatGPT",
     "I used ChatGPT when my contains method kept crashing. It explained the null check and I rewrote the loop myself. I tested it after with an empty list.",
     [{"title": "Linked list contains crashes", "platform": "ChatGPT", "model": "gpt-6", "source": "shared_link", "status": "complete", "problem": "",
       "turns": [{"role": "user", "text": "my contains method throws a null pointer on the last node, here is the loop\n\n    while (current.next != null)"},
                 {"role": "assistant", "text": CODE_ANSWER},
                 {"role": "user", "text": "ok that worked, why does the empty list case matter"},
                 {"role": "assistant", "text": "With an empty list `head` is `null`, so the loop body never runs and the method returns `false` straight away, which is right."}]}]),
    ("D2 Specification", "Yes", "Claude, Gemini",
     "Claude helped me word the user stories. I tried Gemini for the UML but it did not understand our classes so I drew it by hand.",
     [{"title": "User stories for a game", "platform": "Claude", "model": "", "source": "pasted", "status": "complete", "problem": "",
       "turns": [{"role": "user", "text": "turn these into user stories: save game, undo, two players"},
                 {"role": "assistant", "text": "- As a player, I want to **save** the game so I can finish it later.\n- As a player, I want to **undo** my last move.\n- As two players, we want to take turns on one screen."}]},
      {"title": "", "platform": "Gemini", "model": "3.8 Flash", "source": "image", "status": "partial", "problem": "only the student's side could be read from the screenshot",
       "turns": [{"role": "user", "text": "draw a uml diagram for a Board, Piece and Player class"}]}]),
    ("D1 Scope", "Yes", "Claude",
     "I asked Claude to help me understand what an exceeds goal was supposed to be.",
     [{"title": "", "platform": "Claude", "model": "", "source": "shared_link", "status": "unreadable",
       "problem": "login required (the chat was shared only inside the student's account)", "turns": []}]),
    ("D4 Second prototype and tests", "Yes", "Copilot",
     "I used Copilot in the editor to fill in some of the test methods. I did not save the chats because it was autocomplete.",
     []),
    ("D5 Final build", "No", "",
     "We did not use AI for the final build. Most of the work was fixing bugs our tests found and we did that as a team.",
     []),
    ("D1 Scope", "Yes", "ChatGPT",
     "ChatGPT gave me a table for planning the scope doc. I changed most of it because our project is smaller.",
     [{"title": "Scope document plan", "platform": "ChatGPT", "model": "gpt-6-thinking", "source": "shared_link", "status": "complete", "problem": "",
       "turns": [{"role": "user", "text": "how should i plan a scope doc for a java project, we have to say what exceeds means"},
                 {"role": "assistant", "text": PLAN_ANSWER}]}]),
    ("D2 Specification", "No", "", "No AI.", []),
]


# Cards that stress the page the way the real chats do: long agent runs,
# wide tables, long unbroken lines, nested lists, several reflection passages,
# a chat that starts with the assistant, emoji and non-Latin scripts. All invented.
def _agent_reply(n: int) -> str:
    """A long assistant turn in the shapes models write: headings, bold,
    lists, a table, a java fence, unfenced indented code, a rule, a quote."""
    steps = "\n".join(f"{k}. **Step {k}.** Read `Board.java` again and check the {w} before moving on."
                      for k, w in enumerate(("constructor", "bounds check", "undo stack", "save format", "tests"), 1))
    body = "\n".join(f"        board.place(piece{k}, {k}, {k + 1});" for k in range(8))
    rows = "\n".join(f"| `test{k}` | {'pass' if k % 3 else 'fail'} | {k * 7} ms | moved a piece off the edge on row {k} |" for k in range(6))
    para = ("The agent opened the file, ran the tests, and changed only the lines it needed to. "
            "It kept the public methods the same so the rest of the team's code still compiles. ") * (2 + (n % 5) * 3)
    return f"""## Pass {n}: what I changed

{para}

### Plan

{steps}

---

### Code

```java
public void undo() {{
    if (history.isEmpty()) {{
        throw new IllegalStateException("nothing to undo on turn " + turn);
    }}
    Move last = history.pop();
    grid[last.row()][last.col()] = null;
    turn--;
}}
```

The old version, as it was in the file:

    public void undo() {{
        Move last = history.pop();
{body}
    }}

| Test | Result | Time | Note |
| --- | --- | --- | --- |
{rows}

> Running `./gradlew test` again: {5 - n % 3} of 6 pass.

- **Done:** undo, bounds
  - checked against the spec
    - and the two edge cases in the brief
- **Next:** save format"""


def _agent_chat() -> dict:
    turns = [{"role": "user", "text": "fix the failing tests in Board and dont change the public methods"}]
    for n in range(1, 40):
        if n % 9 == 0:
            turns.append({"role": "user", "text": "keep going, but explain the undo change in plain words first"})
        elif n % 4 == 0:
            turns.append({"role": "assistant", "text": f"Running tests ({n})..."})
        else:
            turns.append({"role": "assistant", "text": _agent_reply(n)})
    return {"title": "Agent session in the editor: fix Board tests, keep the public API, then write the save format",
            "platform": "Claude Code", "model": "agent mode, long context preview build 2026-11", "source": "pasted",
            "status": "complete", "problem": "", "turns": turns}


WIDE_TABLE = "| " + " | ".join(f"Column {k}" for k in range(1, 15)) + " |\n|" + " --- |" * 14 + "\n" + "\n".join(
    "| " + " | ".join(f"row {r} value {k}" for k in range(1, 15)) + " |" for r in range(1, 5))
LONG_URL = "https://docs.example.org/" + "/".join(f"segment-{k}-of-a-very-long-path" for k in range(12)) + "?query=" + "x" * 120
NESTED = """Here is how the classes fit:

- **Game**
  - holds a `Board`
    - which holds `Piece[][]`
      - each `Piece` knows its `Player`
  - holds two `Player`s
1. Start with `Board`
   1. write the constructor
   2. then `place`
2. Then `Game`"""
REFLECTION_PASSAGES = "\n\n".join(
    f"From file {k}:\n" + " ".join(
        f"In part {k} we used the assistant to {verb}, and then checked what it said against the slides and our tests."
        for verb in ("explain an error", "sketch a class diagram", "write a first test", "suggest names", "review a loop", "shorten a method"))
    for k in range(1, 5))

GENAI += [
    ("D3 First prototype", "Yes", "Claude Code, ChatGPT",
     "We let an agent run in the editor to fix our failing tests. It went on for a long time and I mostly read what it did.",
     [_agent_chat(),
      {"title": "", "platform": "ChatGPT", "model": "", "source": "private_link", "status": "partial",
       "problem": "the link needed a login; only the first page of the chat was saved", "turns": [
           {"role": "user", "text": "what does IllegalStateException mean"},
           {"role": "assistant", "text": "It means a method was called when the object was not ready for it."}]}]),
    ("D2 Specification", "Yes", "ChatGPT",
     REFLECTION_PASSAGES,
     [{"title": "Comparing designs", "platform": "ChatGPT", "model": "gpt-6", "source": "shared_link", "status": "complete", "problem": "",
       "turns": [{"role": "user", "text": "compare our three designs in one table, every column we discussed"},
                 {"role": "assistant", "text": WIDE_TABLE},
                 {"role": "user", "text": f"the guide is at {LONG_URL}"},
                 {"role": "assistant", "text": NESTED + "\n\n" + "averyveryverylongidentifierwithoutanybreaks" * 6},
                 {"role": "user", "text": "ok"},
                 {"role": "assistant", "text": "Good luck with the specification."}]}]),
    ("D4 Second prototype and tests", "Yes", "Gemini, DeepSeek",
     "I asked in my first language when I got stuck, then in English. 我用它来解释错误信息。Я проверял ответы сам. 🙂",
     [{"title": "Explicación del error 🐞 — エラーの説明", "platform": "Gemini", "model": "3.8 Pro", "source": "shared_link", "status": "complete", "problem": "",
       "turns": [{"role": "assistant", "text": "Hi! 👋 How can I help with your code today?"},
                 {"role": "user", "text": "为什么我的测试失败了？ assertEquals(3, board.count())"},
                 {"role": "assistant", "text": "**原因：** `count()` 在放置之前被调用。\n\n- Проверьте порядок вызовов.\n- 確認してください ✅", "note": "markup from the chat page removed"},
                 {"role": "user", "text": "شكرا 🙏"}]},
      {"title": "", "platform": "DeepSeek", "model": "", "source": "pasted", "status": "complete", "problem": "",
       "turns": [{"role": "user", "text": "short question"}, {"role": "assistant", "text": "Short answer."}]},
      {"title": "", "platform": "", "model": "", "source": "image", "status": "complete", "problem": "",
       "turns": [{"role": "user", "text": "screenshot of a question about loops"}]}]),
]


def genai() -> bool:
    """The synthetic genai study, with its team already on the reading. Returns
    False if it was already there."""
    db.init()
    study = studies.get("genai")
    with db.db() as conn:
        if conn.execute("SELECT 1 FROM dataset WHERE slug = 'genai-demo'").fetchone():
            return False
        dataset_id, track_id = importer.ensure_dataset(conn, "genai-demo", "AI use in a team project (synthetic)", "genai")
        for n, (homework, reported, tools, reflection, chats) in enumerate(GENAI):
            source_id = importer.ensure_source(conn, dataset_id, (f"S{n:03d}", homework, "Project_3"))
            parts = [("reported", reported, False), ("tools", tools, False), ("reflection", reflection, False)]
            if chats:
                parts.append(("chats", json.dumps(chats), False))
            importer.add_item(conn, track_id, source_id, "genai-demo", study, None, parts)
        for email, role in PEOPLE:
            repo.add_roster(conn, track_id, email, role)
            repo.start(conn, dataset_id, email)
        conn.execute("INSERT INTO stage_done (track_id, stage, done_by, done_at) VALUES (?, 0, 'seed', ?)", (track_id, repo.now()))
    return True


# Invented. (question, [(pid, chose, answer)]): pid is an anonymous code,
# chose is one "<label>: <choice>" line per closed-ended answer.
SURVEY_SERIES = "End-of-semester survey (synthetic)"
SURVEY = [
    ("Why did you answer the two questions above the way you did?", [
        ("P01", "A1: Agree\nA2: Somewhat agree", "Picking our own idea meant we cared whether it worked. The first week went on arguing about scope with [TEAMMATE_1]."),
        ("P02", "A1: Disagree\nA2: Neutral", "I would rather have had a spec. We spent too long deciding what to build."),
        ("P03", "A1: Agree", "It felt like a real project. I could put it on my resume."),
        ("P04", "A1: Neutral\nA2: Disagree", "No strong feeling. The grading was clear either way."),
        ("P05", "", "n/a"),
        ("P06", "A1: Somewhat agree\nA2: Agree", "We learned more because nobody told us the answer. [STAFF_1] helped when we were stuck."),
    ]),
    ("What would you change about how the project was run?", [
        ("P01", "", "Earlier check-ins so a team cannot drift for two weeks."),
        ("P02", "", "Give example project ideas for teams that cannot agree."),
        ("P03", "", "Nothing, it was fine."),
        ("P04", "", "Let us pick our own teammates. Email me at [EMAIL] if you want details."),
        ("P06", "", "More time for testing at the end."),
    ]),
    ("Describe one thing your team did well.", [
        ("P01", "B1: Weekly", "We split the work by feature and reviewed each other's code."),
        ("P02", "B1: Rarely", "Our presentation. [TEAM_ID_2] practised it twice."),
        ("P03", "B1: Weekly", "We kept a shared task list and actually used it."),
        ("P05", "B1: Never", "Honestly not much."),
    ]),
]


def survey() -> bool:
    """The synthetic survey series. Returns False if it was already there."""
    db.init()
    with db.db() as conn:
        if conn.execute("SELECT 1 FROM dataset WHERE slug = 'survey-demo-q1'").fetchone():
            return False
    with tempfile.TemporaryDirectory() as scratch:
        for n, (question, answers) in enumerate(SURVEY, start=1):
            path = Path(scratch) / f"q{n}.csv"
            with open(path, "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["pid", "question", "chose", "answer"])
                writer.writerows([pid, question, chose, answer] for pid, chose, answer in answers)
            slug = f"survey-demo-q{n}"
            import_table.run(path, slug, f"Question {n} (synthetic)", "survey", "Demo term", None, series=SURVEY_SERIES)
            with db.db() as conn:
                track_id = conn.execute(
                    "SELECT t.id FROM track t JOIN dataset d ON d.id = t.dataset_id WHERE d.slug = ?", (slug,)
                ).fetchone()["id"]
                for email, role in PEOPLE:
                    repo.add_roster(conn, track_id, email, role)
    return True


# Invented answers for the part-way study, and the codes the seed gives them.
MIDWAY_QUESTION = "What got in the way of finishing the project on time?"
MIDWAY = [
    ("M01", "We started late because nobody wanted to pick the idea.", ("scope",)),
    ("M02", "Merging everyone's code the night before took hours.", ("tools",)),
    ("M03", "One teammate stopped answering messages in week three.", ("team",)),
    ("M04", "We kept adding features instead of finishing the first ones.", ("scope",)),
    ("M05", "Other courses had exams the same week.", ("time",)),
    ("M06", "Our tests broke every time someone renamed a file.", ("tools",)),
    ("M07", "Nothing really, we finished early.", ()),
    ("M08", "We did not agree on who owned which part.", ("team",)),
    ("M09", "The idea was too big for four weeks.", ("scope", "time")),
    ("M10", "I had a job on weekends.", ("time",)),
    ("M11", "Git conflicts, and nobody knew how to fix them.", ("tools", "team")),
    ("M12", "Meetings ran long and decided little.", ("team",)),
    ("M13", "We underestimated how long the report would take.", ("time",)),
    ("M14", "Changing the database halfway through.", ("scope", "tools")),
    ("M15", "Two of us were sick in the last week.", ("time",)),
    ("M16", "Waiting on feedback before we could move on.", ("time",)),
]
MIDWAY_CODES = {
    "scope": ("Scope", "The size or shape of the idea made it slow: too big, unsettled, or growing."),
    "team": ("Teamwork", "How the team worked together: silence, ownership, meetings."),
    "time": ("Outside time", "Time taken by other courses, work or illness."),
    "tools": ("Tooling", "Version control, tests, builds and other tools got in the way. Added after round 2."),
}


def survey_midway() -> bool:
    """A survey study already on round 3, for walking the later screens.
    Returns False if it was already there."""
    from annotate import agreement, rounds

    db.init()
    with db.db() as conn:
        if conn.execute("SELECT 1 FROM dataset WHERE slug = 'survey-midway'").fetchone():
            return False
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "midway.csv"
        with open(path, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["pid", "question", "chose", "answer"])
            writer.writerows([pid, MIDWAY_QUESTION, "", answer] for pid, answer, _ in MIDWAY)
        import_table.run(path, "survey-midway", "Question 4 (synthetic, part-way)", "survey", "Demo term", None, series=SURVEY_SERIES)
    codes_of = {answer: codes for _, answer, codes in MIDWAY}
    with db.db() as conn:
        track = conn.execute(
            "SELECT t.* FROM track t JOIN dataset d ON d.id = t.dataset_id WHERE d.slug = 'survey-midway'"
        ).fetchone()
        tid = track["id"]
        people = []
        for email, role in PEOPLE:
            repo.add_roster(conn, tid, email, role)
            repo.start(conn, track["dataset_id"], email)
            people.append(conn.execute("SELECT * FROM roster WHERE track_id = ? AND email = ?", (tid, email)).fetchone())
        repo.set_stage_done(conn, tid, 0, True, "seed")  # deals the four rounds

        def answer_of(item):
            return next(t["text"] for t in item["texts"] if t["part"] == "answer")

        # Round 1: everyone read and jotted, then the meeting wrote v1.
        for item in rounds.round_items(conn, tid, 1):
            for p in people:
                repo.mark_seen(conn, item["id"], p["id"])
                repo.set_jotting(conn, tid, p["id"], item["id"], f"{p['coder_code']}: " + answer_of(item)[:40])
        repo.set_stage_done(conn, tid, 1, True, "seed")
        rounds.open_meeting(conn, tid, "seed")
        for item in rounds.round_items(conn, tid, 1):
            wanted = [c for c in codes_of[answer_of(item)] if c != "tools"]
            batch = rounds.meeting(conn, tid)
            have = {c["key"] for c in repo.version_tree(conn, batch["version_id"])[0]["codes"]}
            for key in wanted:
                if key not in have:
                    label, definition = MIDWAY_CODES[key]
                    repo.save_code(conn, tid, "codes", key, {"label": label, "definition": definition}, new=True)
            rounds.meeting_record(conn, tid, item, wanted)
        if len(repo.version_tree(conn, rounds.meeting(conn, tid)["version_id"])[0]["codes"]) < 2:
            for key in ("scope", "team", "time"):
                label, definition = MIDWAY_CODES[key]
                if key not in {c["key"] for c in repo.version_tree(conn, rounds.meeting(conn, tid)["version_id"])[0]["codes"]}:
                    repo.save_code(conn, tid, "codes", key, {"label": label, "definition": definition}, new=True)
        rounds.publish_meeting(conn, tid, "seed")

        # Round 2: coded blind, the lead's split from the others' on one card,
        # settled, then v2 adds Tooling.
        deck_id = rounds.deal_round(conn, tid, 2, "seed")
        deck = repo.batch(conn, deck_id)
        v1 = {c["key"] for c in repo.version_tree(conn, deck["version_id"])[0]["codes"]}
        for n, p in enumerate(people):
            for i, a in enumerate(repo.my_assignments(conn, deck_id, p["id"])):
                keys = [c for c in codes_of[answer_of(a)] if c in v1]
                if n == 0 and i == 0:
                    keys = sorted(v1 - set(keys))[:1]  # the lead saw it differently
                repo.set_jotting(conn, tid, p["id"], a["id"], f"{p['coder_code']}: " + answer_of(a)[:40])
                repo.save_codes(conn, deck, a["assignment_id"], {"codes": keys})
            repo.submit(conn, deck_id, p["id"])
        agreement.snapshot(conn, deck)  # as closing does in the app
        repo.close_batch(conn, deck, force=False)
        deck = rounds.round_deck(conn, tid, 2)
        for card in rounds.splits(conn, deck):
            rounds.reconcile(conn, deck, card["item"]["id"], {c for c in card["split"] if c.split("/")[1] in codes_of[answer_of(card["item"])]}, "Seeded: the answer names it.")
        rounds.revision_draft(conn, tid, 2, "seed")
        rounds.add(conn, tid, *MIDWAY_CODES["tools"])
        rounds.publish_revision(conn, tid, 2, "seed")

        # Round 3: dealt under v2; the lead has coded, the others have not.
        deck_id = rounds.deal_round(conn, tid, 3, "seed")
        deck = repo.batch(conn, deck_id)
        v2 = {c["label"]: c["key"] for c in repo.version_tree(conn, deck["version_id"])[0]["codes"]}
        for a in repo.my_assignments(conn, deck_id, people[0]["id"]):
            keys = [v2[MIDWAY_CODES[c][0]] for c in codes_of[answer_of(a)] if MIDWAY_CODES[c][0] in v2]
            repo.set_jotting(conn, tid, people[0]["id"], a["id"], "lead: " + answer_of(a)[:40])
            repo.save_codes(conn, deck, a["assignment_id"], {"codes": keys})
        repo.submit(conn, deck_id, people[0]["id"])
    return True


def _team_and_codebook(conn, track_id: int, study: studies.Study, codebook) -> None:
    for email, role in PEOPLE:
        repo.add_roster(conn, track_id, email, role)
    repo.new_draft(conn, track_id, "seed")
    for dim_key, name, mode, part, codes in codebook:
        repo.save_dimension(conn, track_id, dim_key, name, mode, part, study.parts)
        for key, label, definition in codes:
            repo.save_code(conn, track_id, dim_key, key, {"label": label, "definition": definition})
    repo.publish(conn, track_id, "Seed codebook for the demo dataset.")
    # The demo team has a codebook, so it stands at calibration with every
    # earlier stage open.
    conn.executemany(
        "INSERT INTO stage_done (track_id, stage, done_by, done_at) VALUES (?, ?, 'seed', ?)",
        [(track_id, n, repo.now()) for n in (0, 1, 2, 3, 4)],
    )


def reset() -> None:
    """Developer machines only: start from an empty data directory."""
    directory = config.data_dir().resolve()
    if directory == Path("/data") or not config.dev_user() and not str(directory).startswith(str(config.APP_DIR)):
        raise SystemExit(f"Refusing to delete {directory}: --reset is for a local data directory.")
    shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    if "--reset" in sys.argv:
        reset()
    print("Seeded the demo dataset." if run() else "The demo dataset is already there.")
    if "--projects" in sys.argv:
        print("Seeded the projects study." if projects() else "The projects study is already there.")
    if "--genai" in sys.argv:
        print("Seeded the genai study." if genai() else "The genai study is already there.")
    if "--survey" in sys.argv:
        print("Seeded the survey studies." if survey() else "The survey studies are already there.")
        print("Seeded the part-way survey study." if survey_midway() else "The part-way survey study is already there.")
