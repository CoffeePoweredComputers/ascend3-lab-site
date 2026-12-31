"""The stages a team works through, together.

A stage is locked until the lead has finished every stage before it (see
repo.is_open), so nobody runs ahead of the team. Each has a guide, written in
briefs/, shown on the page where the work happens.
"""

from __future__ import annotations

import re

from annotate import config

# (number, brief file stem, title, key, page where the work happens)
STAGES = [
    (0, "00-onboarding", "Onboarding", "onboarding", "stage/0"),
    # Cleaning and first reading are one pass: every item is opened once, so
    # that is when it is checked and when first impressions are jotted.
    (1, "01-clean-and-read", "Clean and read", "triage", "triage"),
    (2, "02-ask-a-question", "Questions", "questions", "questions"),
    (3, "03-open-coding", "Open coding", "starter", "open"),
    (4, "04-codebook", "Codebook", "codebook", "codebook"),
    (5, "05-calibration", "Calibration", "calibration", "batches"),
    # The final pass: every kept item coded with the final codebook.
    (6, "06-production", "Production", "production", "production"),
    (7, "07-themes", "Themes", "themes", "themes"),
    (8, "08-export", "Export", "export", "export"),
]

# The round pathway (studies.Study.rounds). With a meeting, round 1 is two
# stages of the usual list: 1 (read and jot) and 4 (the codebook meeting, at
# /meeting), and the blind rounds start at 2. Where the codes are suggested
# (Study.suggest), stage 4 is the suggested codebook (at /suggest) and the
# blind rounds start at 1. The blind rounds are stages 9 on, each finished by
# publishing the codebook revision that follows it. They come after stage 4
# and before Themes.
ROUND_STEM = "09-rounds"
FIRST_ROUND_STAGE = 9


def first_round(study) -> int:
    """The first round that is coded blind: 1 where the codes are suggested,
    2 where round 1 is the meeting."""
    return 1 if study.suggest else 2


def round_number(study, k: int) -> int:
    """The stage number of blind round k."""
    return FIRST_ROUND_STAGE + k - first_round(study)


def round_stage(study, k: int) -> tuple:
    return (round_number(study, k), ROUND_STEM, f"Round {k}", f"round{k}", f"round/{k}")


def round_of(study, n: int) -> int:
    """The blind round a stage number is; 0 for any other stage."""
    if not study or not study.rounds or n < FIRST_ROUND_STAGE:
        return 0
    k = n - FIRST_ROUND_STAGE + first_round(study)
    return k if k <= study.rounds else 0


def trail(study) -> list[tuple]:
    """A kind of study's stages, in the order they are walked: STAGES without
    the ones it leaves out, and on the round pathway the rounds before Themes."""
    out = [s for s in STAGES if s[0] not in study.no_stages]
    if study.rounds:
        codebook = "suggest" if study.suggest else "meeting"
        out = [(n, stem, title, key, codebook if n == 4 else path) for n, stem, title, key, path in out]
        at = next((i for i, s in enumerate(out) if s[0] > 6), len(out))
        out[at:at] = [round_stage(study, k) for k in range(first_round(study), study.rounds + 1)]
    return out


def find(study, n: int):
    """Stage `n` of this kind of study, or None when it is not on its trail."""
    return next((s for s in trail(study) if s[0] == n), None)


def brief(stage: int, kind: str) -> str:
    """The stage's guide as markdown, shipped in the repo. A study's own
    version in briefs/<kind>/ wins over the shared one in briefs/."""
    stem = ROUND_STEM if stage >= FIRST_ROUND_STAGE else next(s[1] for s in STAGES if s[0] == stage)
    own = config.APP_DIR / "briefs" / kind / f"{stem}.md"
    shared = config.APP_DIR / "briefs" / f"{stem}.md"
    return (own if own.exists() else shared).read_text(encoding="utf-8")


def prompt(kind: str, project: str) -> str:
    """The task a project's students were given, as markdown, from
    briefs/<kind>/prompts/<project>.md. Empty when there is none. The project
    name comes from imported data, so only a plain name is looked up."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", project or ""):
        return ""
    path = config.APP_DIR / "briefs" / kind / "prompts" / f"{project}.md"
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def sections(text: str) -> tuple[str, list[tuple[str, str]]]:
    """A guide split at its "## " headings: (what comes before the first one,
    [(heading, body), ...]). The onboarding page lays these out as cards."""
    intro, *rest = ("\n" + text).split("\n## ")
    return intro.strip(), [tuple(part.split("\n", 1)) if "\n" in part else (part, "") for part in rest]
