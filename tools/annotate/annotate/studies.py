"""What differs between kinds of study.

The trail, the card decks, batches, agreement and the export are the same for
every study. This file holds the rest: what an item is made of, which of its
parts a codebook question can be about, why an item can be excluded, and, for
studies that arrive as a spreadsheet, which column is which part.

A dataset's `kind` column picks one of these. Stage guides live beside it, in
briefs/<kind>/, falling back to briefs/ for the stages that read the same for
every study.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Column:
    """One spreadsheet column that becomes a written part of an item."""

    part: str
    header: str  # the column's header starts with this, ignoring case
    hidden: bool = False  # stored and exported, never shown on a page


@dataclass(frozen=True)
class Study:
    kind: str
    track_title: str
    # What a codebook dimension can be a question about.
    parts: tuple[str, ...]
    has_image: bool
    # The written parts that decide "low content". Empty means all of them.
    main_parts: tuple[str, ...]
    # Why an item can be excluded: (value, what the button says). The choice
    # is written into the item's note, so exclusions can be reported.
    exclude_reasons: tuple[tuple[str, str], ...]
    task: str = ""
    columns: tuple[Column, ...] = ()
    # One sentence telling the model what an item is.
    about: str = ""
    # Every card read must carry a jot; a card cannot be passed without one.
    jot_required: bool = False
    # A card takes one jot per source instead of one for the whole card, each
    # under its source. With jot_required, every source the student handed in
    # needs its own jot. "diagram" is the photo; the rest are written parts.
    jot_parts: tuple[str, ...] = ()
    # An item is a deck of page images (item.n_pages of them), shown one at a
    # time, instead of written parts shown as text.
    pages: bool = False
    # Stage numbers (stages.STAGES) this kind of study does not go through.
    # They are off its trail, their pages are not found, and the stages after
    # them open without them.
    no_stages: tuple[int, ...] = ()
    # This kind's own name for a stage: ((stage number, title), ...).
    stage_titles: tuple[tuple[int, str], ...] = ()
    # After the final pass the team writes themes over the codes. Without
    # this, that stage is only the count of items under each code.
    themes: bool = True
    # Calibration rounds are drawn from the cards nobody read, while there are
    # any: the codebook is tried on cards its writers have not seen.
    rounds_unread: bool = False
    # The share of the final pass, in percent, that two people code: what the
    # lead's deal form starts at.
    final_overlap: int = 20
    # The round pathway, with this many rounds (0: not on it). The kept items
    # are shuffled once and cut into this many equal parts when the lead locks
    # the team. Round 1 is read and jotted, then coded together at one meeting
    # that writes codebook v1. Each later round is coded blind with a jot on
    # every card, reconciled where codes differ, and followed by a forward-only
    # revision of the codebook. Its stages 2, 3, 5 and 6 must be in no_stages:
    # the rounds take their place (stages.trail).
    rounds: int = 0
    # The round pathway's one codebook dimension: (key, name, "single" or
    # "multi"). Single-choice means every item carries exactly one code.
    question: tuple[str, str, str] = ("codes", "Codes", "multi")
    # What the model is asked to propose codes for, from everyone's jots, on a
    # study that reads everything first. With this the round pathway has no
    # meeting: the lead publishes the suggested codebook as v1, every round
    # from 1 is coded blind, and a round's cards are drawn when it is dealt
    # (an equal share of what is left), so items loaded later join the rounds
    # still to come. Empty: round 1 is the meeting that writes v1 by hand.
    suggest: str = ""
    # A spreadsheet column holding an anonymous id for the row (import_table.py).
    # It is the item's source key, never a part, so it is never shown. Empty:
    # the row is known by a hash of everything in it.
    id_column: str = ""

    @property
    def jots_shared(self) -> bool:
        """With no open coding there is no merge to bring the jots together,
        so everyone's jots are shown side by side once the reading is done.
        Not where the codes are suggested: there every round is blind, and a
        jot is seen by the others only once its card's round is closed."""
        return 3 in self.no_stages and not self.suggest

    @property
    def noun(self) -> str:
        """What one item is called on the pages that count them: "answer",
        "submission". The track's title without its plural."""
        return self.track_title.lower().removesuffix("s")

    def jots_needed(self, item) -> tuple[str, ...]:
        """The sources on this card that take a jot: a missing diagram or a
        blank written part has nothing to jot on."""
        written = {t["part"] for t in item["texts"] if str(t["text"]).strip()}
        return tuple(p for p in self.jot_parts if (item["raw_path"] if p == "diagram" else p in written))


STUDIES = {
    "decomp": Study(
        kind="decomp",
        track_title="Submissions",
        parts=("diagram", "approach", "challenges"),
        has_image=True,
        main_parts=(),
        exclude_reasons=(
            ("off_task", "Not an attempt at the task"),
            ("unreadable", "Unreadable"),
            ("identifying", "Identifying, cannot be cropped"),
        ),
        about="Each item is a student's diagram breaking a programming problem into steps, with their written approach and challenges. Only the written parts are given here.",
        jot_required=True,
        jot_parts=("diagram", "approach", "challenges"),
    ),
    "ethics": Study(
        kind="ethics",
        track_title="Questions",
        parts=("question",),
        has_image=False,
        main_parts=("question",),
        exclude_reasons=(
            ("off_task", "Not about the assignment"),
            ("empty", "Blank or a test entry"),
        ),
        task="ethics_questions",
        jot_required=True,
        columns=(
            Column("topic", "topic"),
            Column("question", "your question"),
            # What the student said they used. Coders judge the question
            # without it, so the two can be compared afterwards.
            Column("lens", "which lens", hidden=True),
        ),
        about="Each item is a question about ethics in computing written by a second-semester programming student, with the topic they gave it.",
    ),
    # A team's project submission: its slides as page images, and where there
    # is a repository, its README and file list. The team reads and jots,
    # writes one codebook straight from the jots, checks it in one blind
    # round, then codes everything. Loaded by annotate/import_projects.py.
    "projects": Study(
        kind="projects",
        track_title="Submissions",
        parts=("project",),
        has_image=False,
        main_parts=(),
        exclude_reasons=(
            ("off_task", "Not a project submission"),
            ("unreadable", "Nothing to read"),
        ),
        about="Each item is a student team's project submission: presentation slides and, where there is one, the repository's README and file list.",
        jot_required=True,
        pages=True,
        no_stages=(2, 3, 5, 6),
        stage_titles=((1, "Read"), (7, "Counts")),
        themes=False,
        rounds=4,
        question=("kind", "What they built", "single"),
        suggest=(
            "the kind of application each team built: what the application is for, "
            "not its features, its interface or how well it was made"
        ),
    ),
    # One student's work on one deliverable of a project where AI use was
    # allowed: what they wrote about their AI use (the reflection) and, where
    # they handed them in, their chats with an assistant. "chats" is a JSON
    # list of conversations (see import_genai.py); it is missing when the
    # student handed in none. "reported" and "tools" are what the student said
    # they used, shown at the top of the card, never jotted or coded on.
    # Loaded by annotate/import_genai.py.
    "genai": Study(
        kind="genai",
        track_title="Deliverables",
        parts=("reflection", "chats"),
        has_image=False,
        main_parts=("reflection",),
        exclude_reasons=(
            ("identifying", "Identifying information left in"),
            ("off_task", "Not about AI use"),
            ("unreadable", "Nothing readable"),
        ),
        about="Each item is one programming student's reflection on their use of generative AI for one deliverable of a team project and, where they handed them in, their chats with an AI assistant.",
        jot_required=True,
        jot_parts=("reflection", "chats"),
        stage_titles=((1, "Read and jot"),),
        rounds_unread=True,
    ),
    # One student's written answer to one open-ended survey question, with
    # the question and the closed-ended choices the answer explains. One study
    # per question, coded in four rounds of a quarter each (Study.rounds).
    # Loaded by annotate/import_table.py.
    "survey": Study(
        kind="survey",
        track_title="Answers",
        parts=("answer",),
        has_image=False,
        main_parts=("answer",),
        exclude_reasons=(
            ("empty", "Not an answer"),
            ("identifying", "Identifying information left in"),
            ("off_task", "Answers a different question"),
        ),
        columns=(
            Column("question", "question"),
            Column("chose", "chose"),
            Column("answer", "answer"),
        ),
        id_column="pid",
        about="Each item is one student's written answer to one open-ended question on an end-of-semester survey about open-ended team programming projects, shown with the question and the closed-ended choices the answer explains.",
        jot_required=True,
        no_stages=(2, 3, 5, 6),
        stage_titles=((1, "Round 1: read and jot"), (4, "Round 1: codebook")),
        themes=True,
        rounds=4,
    ),
}


def get(kind: str) -> Study:
    return STUDIES[kind]


# Where each part comes in its study's order, so codebook questions and codes
# are listed diagram first, then approach, then challenges, not alphabetically.
PART_RANK = {part: i for study in STUDIES.values() for i, part in enumerate(study.parts)}


def by_part(rows: list) -> list:
    """Rows already in their SQL order, put in part order; within a part they
    keep the order they came in."""
    return sorted(rows, key=lambda r: PART_RANK.get(r["part"], len(PART_RANK)))
