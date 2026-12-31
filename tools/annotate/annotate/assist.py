"""The two things a model does here, each run once: propose candidate codes
for one person from their own jots, and propose a merged codebook from
everyone's personal codes.

A model call can take a minute, and a request holds the database's write lock,
so the call never happens inside one. The route records the job as 'working'
and returns; the call runs on a thread with no connection open; the result is
written in one short transaction. Pages show the job's state.
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections import Counter
from typing import Callable, Optional

from annotate import config, db, llm, merge, repo, steps, studies

MAX_CANDIDATES = 8

SYSTEM = (
    "You help a small research team do qualitative coding of student work. "
    "You propose; the people decide. Reply with one JSON object and nothing else."
)


def run(track_id: int, kind: str, roster_id: int, think: Callable[[], object], store: Callable[[object, object], str]) -> None:
    """Carry out a job the caller has already recorded with repo.start_job,
    after its transaction has committed. `think` does the slow part with no
    database; `store(conn, result)` saves it and returns the line people see."""

    def work() -> None:
        try:
            result = think()
            with db.db() as conn:
                repo.finish_job(conn, track_id, kind, roster_id, "ready", store(conn, result))
        except Exception as error:  # noqa: BLE001 - whatever went wrong, the job must not stay 'working'
            shown = str(error) if isinstance(error, (RuntimeError, repo.Refused)) else "Something went wrong."
            with db.db() as conn:
                repo.finish_job(conn, track_id, kind, roster_id, "failed", shown)

    if os.environ.get("ANNOTATE_JOBS") == "inline":  # tests
        work()
    else:
        threading.Thread(target=work, daemon=True).start()


def teller(track_id: int, kind: str, roster_id: int) -> Callable[[str], None]:
    """Puts what a running job is doing where the page waiting for it shows it."""

    def tell(line: str) -> None:
        with db.db() as conn:
            repo.note_job(conn, track_id, kind, roster_id, line)

    return tell


def keeper(track_id: int, roster_id: int) -> Callable[[dict], None]:
    """Writes the record of one person's candidate run beside the database,
    as runs/candidates-<track>-<person>.json."""

    def keep(record: dict) -> None:
        folder = config.data_dir() / "runs"
        folder.mkdir(exist_ok=True)
        (folder / f"candidates-{track_id}-{roster_id}.json").write_text(json.dumps(record, indent=1, ensure_ascii=False))

    return keep


# ------------------------------------------------------------------ candidates


def candidates(
    study: studies.Study, given: dict, tell: Optional[Callable[[str], None]] = None, keep: Optional[Callable[[dict], None]] = None
) -> tuple[list[dict], str]:
    """(candidate codes, a note when there are none). `given` is
    repo.candidate_inputs: one person's jots and the team's questions.
    Through Claude Code the codes are built in steps (steps.py): `tell` is
    given a line as each step starts, and `keep` the record of the run."""
    if not given["jots"]:
        return [], "You have no jots, so there is nothing to propose from."
    if llm.mode() == "off":
        return [], "No model is set up, so there are no candidates."
    if llm.mode() == "mock":
        return _stand_in(study, given), ""
    if llm.agentic():
        found, note, record = steps.candidates(study, given, lambda prompt: llm.json_of(llm.chat(SYSTEM, prompt)), tell)
        if keep:
            keep(record)
        return found, note
    jots = "\n".join(f"- [{j['item']}] -> {j['jot']}" for j in given["jots"])
    questions = "\n".join(f"- {q}" for q in given["questions"]) or "- (none yet)"
    parts = ", ".join(study.parts)
    reply = llm.json_of(llm.chat(SYSTEM, (
        f"{study.about}\n\nThe team's research questions:\n{questions}\n\n"
        "One team member read the items and wrote these jots (item in brackets, then the jot):\n"
        f"{jots}\n\n"
        f"Propose at most {MAX_CANDIDATES} candidate codes this person could apply to items, drawn from what "
        "their jots notice and useful for the research questions. A code names one thing that can be seen in an "
        "item. Use the person's own wording where you can. Do not invent themes their jots do not support.\n\n"
        'Reply as {"codes": [{"name": "two to five words", "definition": "one sentence saying when it applies", '
        f'"part": "one of: {parts}"}}]}}'
    )))
    out = []
    for c in reply.get("codes") or []:
        if isinstance(c, dict) and str(c.get("name") or "").strip() and str(c.get("definition") or "").strip():
            part = c.get("part") if c.get("part") in study.parts else study.parts[-1]
            out.append({"name": str(c["name"]), "definition": str(c["definition"]), "part": part})
    return out[:MAX_CANDIDATES], "" if out else "The model proposed nothing."


STOP = set(
    "the a an and or but of to in on for with is are was were be it this that they them their there here not no "
    "about what which who how why when where does do did has have had can could would should more most some any "
    "very just also than then into from by as at if so i we you he she his her its our your one two same again "
    "asks ask asking question questions student students response".split()
)


def _stand_in(study: studies.Study, given: dict) -> list[dict]:
    """For a developer's machine: the words the jots use most. Not a model."""
    words = Counter(w for j in given["jots"] for w in set(re.findall(r"[a-z]{4,}", j["jot"].lower())) if w not in STOP)
    return [
        {"name": word.capitalize(), "definition": f"Your jots mention “{word}” on {n} card(s). (Stand-in, no model.)", "part": study.parts[-1]}
        for word, n in words.most_common(MAX_CANDIDATES)
    ]


def store_candidates(track_id: int, roster_id: int) -> Callable:
    def store(conn, result) -> str:
        found, note = result
        added = repo.add_candidates(conn, track_id, roster_id, found)
        return note or f"{added} candidate code(s)."

    return store


# ---------------------------------------------------------------- suggested codes
#
# A study that reads everything first (Study.suggest): one call proposes the
# codebook's codes from everyone's jots, pooled item by item. The people then
# do all the coding; nothing the model says about an item is kept as a code.

KINDS = (8, 14)  # how many codes it is asked for
MAX_KINDS = 20  # how many are kept at most
CATCH_ALL = re.compile(
    r"\b(others?|misc|miscellaneous|uncategori[sz]ed|unclassified|assorted|various|everything else|catch[- ]?all|none of)\b",
    re.IGNORECASE,
)


def kinds_prompt(study: studies.Study, given: list[dict], complaint: str = "") -> str:
    """`given` is repo.pooled_jots: every kept item with each reader's jot."""
    _, question, mode = study.question
    lines = []
    for g in given:
        lines.append(f"[{g['n']}] {str(g['project']).replace('_', ' ')}")
        lines += [f"  Reader {who}: {text}" for who, text in g["jots"]]
    one = mode == "single"
    rules = [
        f"Between {KINDS[0]} and {KINDS[1]} codes. A code should fit several items: widen a code before leaving one item on its own.",
        (
            "Every item below must fit exactly one code. There is no catch-all: nothing named Other, Miscellaneous "
            "or the like. Where an item fits nothing, widen a code or add one."
            if one else
            "Every item below must fit at least one code. There is no catch-all: nothing named Other, Miscellaneous or the like."
        ),
        "A name is one to three plain words, a single label: no lists, no \"and\", no \"or\", no slash.",
        "A definition is one or two sentences: what belongs under the code, and the nearest code it is not.",
        "Go by what the jots say. Where two readers' jots disagree about an item, do not settle it for them.",
    ]
    shape = (
        '{"codes": [{"name": "...", "definition": "..."}], '
        + ('"kind_of": {"1": "the name of the one code item 1 fits", "2": "..."}}' if one
           else '"kind_of": {"1": ["the names of the codes item 1 fits"], "2": ["..."]}}')
    )
    return (
        f"{study.about}\n\n"
        "Each item was read by the people on the team, and each jotted what they noticed. Their jots are below, "
        "item by item. You are given only the jots, never the items.\n\n"
        f"Propose the codes for a codebook with one question, \"{question}\", answered with "
        f"{'exactly one code' if one else 'every code that applies'} for each item. The codes are for {study.suggest}.\n\n"
        + "\n".join(f"- {r}" for r in rules)
        + (f"\n\n{complaint}" if complaint else "")
        + "\n\nItems:\n" + "\n".join(lines)
        + f"\n\nReply as {shape}"
    )


def _stand_in_kinds(given: list[dict]) -> dict:
    """For a developer's machine: the words the jots use most. Not a model."""
    words = Counter(w for g in given for _, text in g["jots"] for w in set(re.findall(r"[a-z]{4,}", text.lower())) if w not in STOP)
    names = [w.capitalize() for w, _ in words.most_common(6)] or ["First kind", "Second kind"]
    if len(names) < 2:
        names.append("Second kind")
    return {"codes": [{"name": n, "definition": f"The jots mention “{n.lower()}”. (Stand-in, no model.)"} for n in names]}


def kinds(study: studies.Study, given: list[dict], keep: Optional[Callable[[dict], None]] = None) -> list[dict]:
    """The codes suggested for the codebook: [{"name", "definition"}]. Raises
    RuntimeError, with a line fit to show the lead, when there are none."""
    if not given:
        raise RuntimeError("Nobody has jotted yet, so there is nothing to suggest from.")
    if llm.mode() == "off":
        raise RuntimeError("No model is set up, so nothing can be suggested.")
    complaint, record = "", {}
    for attempt in (1, 2):
        reply = _stand_in_kinds(given) if llm.mode() == "mock" else llm.json_of(llm.chat(SYSTEM, kinds_prompt(study, given, complaint)))
        found, seen = [], set()
        for c in reply.get("codes") or []:
            if not isinstance(c, dict):
                continue
            name, definition = (" ".join(str(c.get(k) or "").split()) for k in ("name", "definition"))
            if name and definition and name.lower() not in seen:
                seen.add(name.lower())
                found.append({"name": name[:80], "definition": definition})
        placed = reply.get("kind_of") if isinstance(reply.get("kind_of"), dict) else {}
        used = {str(n).lower() for v in placed.values() for n in (v if isinstance(v, list) else [v])}
        # A code the model itself put no item under is not one the jots support.
        # Only where its placing uses the codes' own names: if it names any
        # other, the placing cannot say which codes went unused.
        unknown = sorted(used - seen)
        dropped = [c["name"] for c in found if placed and not unknown and c["name"].lower() not in used]
        found = [c for c in found if c["name"] not in dropped][:MAX_KINDS]
        catch_all = [c["name"] for c in found if CATCH_ALL.search(c["name"])]
        record = {
            "model": "stand-in" if llm.mode() == "mock" else llm.answered_by(), "attempt": attempt, "items": len(given),
            "codes": found, "kind_of": placed, "dropped_unused": dropped, "placed_under_no_code": unknown, "catch_all": catch_all,
            "unplaced": [g["n"] for g in given if placed and str(g["n"]) not in placed],
        }
        if not catch_all:
            break
        complaint = f"Your last reply had a catch-all code ({', '.join(catch_all)}). This codebook has none: place those items under real codes."
    if keep:
        keep(record)
    if record["catch_all"]:
        raise RuntimeError(f"The model kept proposing a catch-all ({', '.join(record['catch_all'])}), which this study does not use.")
    if len(found) < 2:
        raise RuntimeError("The model proposed too few codes to make a codebook.")
    return found


def kinds_keeper(track_id: int) -> Callable[[dict], None]:
    """Writes the record of the suggestion beside the database, as
    runs/suggest-<track>.json: the model, the codes and where it put each item."""

    def keep(record: dict) -> None:
        folder = config.data_dir() / "runs"
        folder.mkdir(exist_ok=True)
        (folder / f"suggest-{track_id}.json").write_text(json.dumps(record, indent=1, ensure_ascii=False))

    return keep


def store_kinds(track_id: int, by: str) -> Callable:
    def store(conn, found) -> str:
        from annotate import rounds  # the round pathway's own rules

        return f"{rounds.seed(conn, track_id, by, found)} codes suggested."

    return store


# ----------------------------------------------------------------------- merge


def proposal(study: studies.Study, given: dict, plain: bool = False) -> list[dict]:
    """Proposed codes from everyone's personal codes (repo.merge_inputs).
    Three things say two codes are alike: the cards they share, which is
    counted here; their names and definitions; and what was jotted and written
    on the cards under them. The model reads the last two with the counts
    beside them. Without a model, or with plain=True, the counts and the names
    decide alone."""
    codes, done = given["codes"], given["done"]
    if plain or llm.mode() != "live":
        return merge.by_cards(codes, done)
    shared = merge.overlaps(codes, done)
    owners = {r: chr(ord("A") + n) for n, r in enumerate(sorted({c["roster_id"] for c in codes}))}
    groups = []
    for part in study.parts:
        mine = [c for c in codes if c["part"] == part]
        if len({c["roster_id"] for c in mine}) < 2:
            continue
        lines = []
        for c in mine:
            first = min(c["items"], default=None)
            example = given["texts"].get(first, "")[:300]
            jot = "; ".join(given["jots"].get((c["roster_id"], first), []))[:200]
            lines.append(
                f"#{c['id']} | coder {owners[c['roster_id']]} | {c['name']} | {c['definition']} | on {len(c['items'])} cards"
                + (f" | example item: {example}" if example else "") + (f" | their jot on it: {jot}" if jot else "")
            )
        ids = {c["id"] for c in mine}
        pairs = "\n".join(
            f"#{a} and #{b}: on the same {s} of {e} cards" for (a, b), (s, e) in shared.items() if s and a in ids and b in ids
        ) or "(none share a card)"
        reply = llm.json_of(llm.chat(SYSTEM, (
            f"{study.about}\n\nEach coder open-coded the same items alone and built their own codes. "
            f"These are the codes about the {part}:\n" + "\n".join(lines) + "\n\n"
            f"How often two codes from different coders landed on the same cards:\n{pairs}\n\n"
            "Group codes from DIFFERENT coders that mean the same thing, judging by the definitions, the example "
            "items and jots, and the shared cards together. Similar names with different definitions are not the "
            "same code. Never put two codes from one coder in a group unless that coder's two codes both match the "
            "others. Leave a code out if nothing matches it. For each group write a name and a one-sentence "
            "definition the whole team could apply, and one short reason.\n\n"
            'Reply as {"groups": [{"name": "...", "definition": "...", "reason": "...", "ids": [1, 2]}]}'
        )))
        groups += merge.clean(reply.get("groups"), codes, part, shared)
    return groups


def store_proposal(track_id: int, total: int) -> Callable:
    def store(conn, groups) -> str:
        repo.store_merge(conn, track_id, groups)
        merged = sum(len(g["ids"]) for g in groups)
        return f"{len(groups)} proposed code(s) from {merged} of {total} personal codes. {total - merged} undecided."

    return store


# ---------------------------------------------------------------------- themes


def themes(study: studies.Study, given: dict) -> tuple[list[dict], str]:
    """(proposed themes, a note when there are none). `given` is
    repo.topic_map: the final codes with their counts and examples. A theme
    is a claim about the data, so with no model there is no stand-in: the
    team writes them."""
    if llm.mode() != "live":
        return [], "No model is set up, so there is no proposal. Build the themes by hand."
    lines = "\n".join(
        f"{c['dimension']}/{c['key']} | {c['label']} | {c['definition']} | on {c['n']} of {given['total']} items"
        + "".join(f" | e.g. {e[:250]}" for e in c["examples"])
        for c in given["codes"]
    )
    reply = llm.json_of(llm.chat(SYSTEM, (
        f"{study.about}\n\nThe team coded every item with this codebook. Each line is a code: its id, name, "
        f"definition, how many items it is on, and example items.\n{lines}\n\n"
        "Propose three to six themes. A theme groups codes that together say one thing about the data, and its "
        "statement says that thing in one or two sentences, as a claim the counts and examples support. Use each "
        "code in at most one theme. Leave a code out if it fits none.\n\n"
        'Reply as {"themes": [{"name": "...", "statement": "...", "codes": ["dimension/code", ...]}]}'
    )))
    found = merge.clean_themes(reply.get("themes"), {f"{c['dimension']}/{c['key']}" for c in given["codes"]})
    return found, "" if found else "The model proposed nothing."


def store_themes(track_id: int) -> Callable:
    def store(conn, result) -> str:
        found, note = result
        for t in found:
            theme_id = repo.save_theme(conn, track_id, None, t["name"], t["statement"])
            for code in t["codes"]:
                repo.set_code_theme(conn, track_id, *code.split("/", 1), theme_id)
        return note or f"{len(found)} theme(s) proposed. Change them as the team sees fit."

    return store
