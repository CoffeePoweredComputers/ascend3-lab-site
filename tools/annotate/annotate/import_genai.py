"""Load a project's AI-use dataset (a "genai" study) into the tool's data directory.

    python -m annotate.import_genai /data/incoming/p3 --consent /data/incoming/p3/consent.csv \\
        --dataset p3-genai --title "Project 3: AI use" --lead someone@vt.edu

One item is one student's work on one deliverable: their reflection on AI use
and, where they handed them in, their chats with an assistant. The folder holds
one directory per deliverable, d1 to d5, each with

    submissions.json     one record per student: pid, what they said about AI use
    conversations.json   one record per chat: pid, platform, model, status, turns
    statements/<pid>.txt the reflection, already de-identified

Only students marked yes in the consent file are loaded, whatever else is in
the folder: consent is checked here as well as upstream. Raw chat links, file
names and ids are not copied; a chat keeps its title, tool, model, how it was
handed in, whether it could be read, and its turns.

--sample N loads N items spread over the kinds of card (chats that read,
chats that did not, AI used but no chat, no AI) and the deliverables, for
trying the study out. Safe to run again: an item already loaded is left alone.

--read N picks the cards everyone reads and jots in the first stage: N of
them, spread evenly over the kinds of card and the deliverables, no student
twice. Every other card is only coded (item.coding_only), in calibration and
the final pass. Without --read every card is read. The same --seed gives the
same cards, and a larger N keeps the cards of a smaller one, so the reading
can grow; it cannot drop a card someone has read or jotted, and once the
reading is finished it cannot change at all. A card loaded after the reading
is finished is only coded. Once the final pass has been dealt nothing more
can be loaded, because the deal is made once.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional

from annotate import db, importer, repo, studies

PROJECT = "Project_3"
DELIVERABLES = {
    1: "D1 Scope",
    2: "D2 Specification",
    3: "D3 First prototype",
    4: "D4 Second prototype and tests",
    5: "D5 Final build",
}


def consenting(path: Path) -> set[str]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        return {r["pid"].strip() for r in csv.DictReader(f) if r.get("consent", "").strip().lower() == "yes"}


HEADER = re.compile(r"\AP-ID: P\d+\nAI-use statement \(cut from the submission\)\n+")
PASSAGE = re.compile(r"^\[P\d+-F(\d+)\]\n?", re.M)


PASSAGE_SPLIT = re.compile(r"(^\[P\d+-F\d+\]\n?)", re.M)


def _unstack(text: str) -> str:
    """Text cut from some files comes out one word to a line ("Gen\\n\\nAI\\n\\nwas").
    When nearly every line is a word or two, the words are run back together."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) >= 8 and sum(len(line.split()) <= 2 for line in lines) / len(lines) >= 0.9:
        return " ".join(lines) + "\n\n"
    return text


def clean_reflection(text: str) -> str:
    """The statement file without its header: the P-ID line would tell a coder
    who wrote the card and tie their cards together. A marker before each
    passage names the file it was cut from; with one passage it is dropped,
    with several it becomes "From file n" so the breaks stay visible."""
    text = HEADER.sub("", text)
    # A link in a reflection is most often to the student's own chat or
    # account (a Copilot or ChatGPT share link): it can say who they are.
    text = re.sub(r"https?://\S+", "[LINK]", text)
    text = "".join(_unstack(piece) if not PASSAGE.fullmatch(piece) else piece for piece in PASSAGE_SPLIT.split(text))
    # A line broken mid-sentence where the text was cut from a PDF or document
    # ("I continued\nto prompt it") is joined. Only a line that ends in a
    # letter, digit or comma and runs on in lower case: lists, headings and
    # paragraphs are left as they are.
    text = re.sub(r"([A-Za-z0-9,;])[ \t]*\n(?=[a-z(])", r"\1 ", text)
    if len(PASSAGE.findall(text)) > 1:
        return PASSAGE.sub(lambda m: f"From file {m.group(1)}:\n", text).strip()
    return PASSAGE.sub("", text).strip()


# Markup a chat page uses to draw a reply, caught when a chat was scraped from
# a shared link or pasted from the page: ChatGPT's layout tags, and HTML that
# carries the page's own class, data- or aria- attributes.
LAYOUT_TAGS = {"box", "row", "col", "grid", "text", "badge", "icon", "title", "card", "stack"}
FORMAT_TAGS = {"ul", "ol", "li", "strong", "em", "b", "i", "p", "br", "span", "div", "h1", "h2", "h3", "h4",
               "table", "thead", "tbody", "tr", "td", "th", "a", "hr", "blockquote", "sup", "sub", "code", "pre"}
TAG = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9-]*)([^<>]*)>")
FENCE = re.compile(r"(```.*?```)", re.S)


def is_page_markup(text: str) -> bool:
    """Whether a turn, outside its code fences, is mostly the chat page's own
    markup rather than tags the student or model wrote on purpose (code,
    or a type such as List<Integer>)."""
    tags = TAG.findall(FENCE.sub("", text))
    if len(tags) < 4:
        return False
    names = [n.lower() for _, n, _ in tags]
    page_attrs = sum(1 for _, _, a in tags if re.search(r'class="_|\bdata-[a-z-]+=|\baria-', a))
    return bool(set(names) & LAYOUT_TAGS) or page_attrs >= 3 or sum(n in FORMAT_TAGS for n in names) / len(names) > 0.8


class _Flatten(HTMLParser):
    """Page markup to plain text: blocks and rows become lines, list items get
    a dash, icons, pictures and buttons go."""

    BLOCK = {"div", "p", "br", "li", "tr", "h1", "h2", "h3", "h4", "box", "row", "col", "grid", "title", "card",
             "stack", "ul", "ol", "table", "blockquote", "pre", "hr"}
    DROP = {"svg", "path", "icon", "button", "img", "style", "script"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.hidden = 0

    # Of the dropped tags, these hold content to hide until they close.
    CONTAINERS = {"svg", "icon", "button", "style", "script"}

    def handle_starttag(self, tag, attrs):
        if tag in self.DROP:
            if tag in self.CONTAINERS:
                self.hidden += 1
            return
        if tag in self.BLOCK:
            self.out.append("\n")
        if tag == "li":
            self.out.append("- ")

    def handle_startendtag(self, tag, attrs):
        if tag not in self.DROP and tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.CONTAINERS:
            self.hidden = max(0, self.hidden - 1)
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.out.append(data)


def flatten(text: str) -> str:
    """A turn's page markup as plain text, its fenced code left as it was.
    Each line is kept as a markdown hard break, so rows stay rows."""
    parts = []
    for piece in FENCE.split(text):
        if piece.startswith("```"):
            parts.append(f"\n{piece}\n")
            continue
        parser = _Flatten()
        parser.feed(piece)
        parser.close()
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in "".join(parser.out).splitlines()]
        parts.append("  \n".join(line for line in lines if line))
    return re.sub(r"\n{3,}", "\n\n", "".join(parts)).strip()


# A run of encoded data, such as a picture pasted into a chat as text: pages of
# noise that nobody can read.
BLOB = re.compile(r"(?:data:[\w/+.-]+;base64,)?[A-Za-z0-9+/=]{400,}")


def _turn(t: dict) -> dict:
    text, notes = t.get("text") or "", []
    if is_page_markup(text):
        text = flatten(text)
        notes.append("markup from the chat page removed")
    if BLOB.search(text):
        text = BLOB.sub(lambda m: f"[encoded data removed, {max(1, len(m.group(0)) // 1024)} KB]", text)
        notes.append("encoded data removed")
    turn = {"role": t.get("role"), "text": text}
    if notes:
        turn["note"] = "; ".join(notes)
    return turn


def _chat(c: dict) -> dict:
    return {
        "title": c.get("title") or "",
        "platform": c.get("platform") or "",
        "model": c.get("model") or "",
        "source": (c.get("source") or {}).get("kind") or "",
        "status": c.get("status") or "",
        "problem": c.get("problem") or "",
        "turns": _hidden_tools([_turn(t) for t in c.get("turns") or []]),
    }


# A shared ChatGPT link hides what its tools (a connector such as GitHub, a
# search) sent back: each such turn is only this line, often many in a row.
HIDDEN_TOOL = re.compile(r"\s*the output of this plugin was redacted\.?\s*", re.I)


def _hidden_tools(turns: list[dict]) -> list[dict]:
    """Each run of "The output of this plugin was redacted." turns becomes one
    short line saying how many tool calls there were."""
    out: list[dict] = []
    for t in turns:
        if t["role"] != "user" and HIDDEN_TOOL.fullmatch(t["text"]):
            if out and out[-1].get("hidden_tools"):
                out[-1]["hidden_tools"] += 1
            else:
                out.append({"role": t["role"], "hidden_tools": 1})
            continue
        out.append(t)
    for t in out:
        if "hidden_tools" in t:
            n = t["hidden_tools"]
            t["text"] = f"*{n} tool call{'s' if n > 1 else ''}: ChatGPT hid {'their' if n > 1 else 'its'} output when the chat was shared.*"
            t["note"] = "tool output hidden"
    return out


def tools_of(statement: dict, submission: dict) -> str:
    """The tools the student named in their reflection, else the ones found in
    their submission ({"tool", "model"} records), once each, in order."""
    names = [str(t) for t in statement.get("tools_named") or []]
    if not names:
        names = [str(t.get("tool") or "") if isinstance(t, dict) else str(t) for t in submission.get("tools") or []]
    return ", ".join(dict.fromkeys(n for n in names if n))


def _distinct(chats: list[dict]) -> list[dict]:
    """A chat handed in twice for one deliverable (the same turns, word for
    word) is shown once."""
    seen, out = set(), []
    for c in chats:
        text = " ".join(t["text"] for t in c["turns"])
        key = re.sub(r"\s+", " ", text).strip() if text.strip() else id(c)
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out


def kind_of(record: dict) -> str:
    """Which kind of card this is, for spreading a sample over them."""
    if record["chats"]:
        return "chats read" if all(c["status"] == "complete" for c in record["chats"]) else "chats not all read"
    return "AI, no chat" if record["reported"].lower() == "yes" else "no AI"


def scan(folder: Path, allowed: set[str]) -> tuple[list[dict], dict]:
    records, skipped = [], defaultdict(int)
    for d, homework in DELIVERABLES.items():
        where = folder / f"d{d}"
        if not where.is_dir():
            skipped["deliverable folders missing"] += 1
            continue
        chats = defaultdict(list)
        for c in json.loads((where / "conversations.json").read_text(encoding="utf-8")):
            chats[c["pid"]].append(c)
        for s in json.loads((where / "submissions.json").read_text(encoding="utf-8")):
            pid = s["pid"]
            if pid not in allowed:
                skipped["not consenting"] += 1
                continue
            statement = s.get("ai_statement") or {}
            path = where / (statement.get("statement_file") or f"statements/{pid}.txt")
            if path.resolve().parent != (where / "statements").resolve():
                raise ValueError(f"d{d}: a statement path for {pid} points outside statements/")
            reflection = clean_reflection(path.read_text(encoding="utf-8")) if path.is_file() else ""
            if not reflection:
                skipped["no reflection"] += 1
            records.append({
                "pid": pid,
                "homework": homework,
                "reflection": reflection,
                "reported": statement.get("says_used_ai") or s.get("llm_usage") or "",
                "tools": tools_of(statement, s),
                "chats": _distinct([_chat(c) for c in sorted(chats.pop(pid, []), key=lambda c: c.get("n") or 0)]),
            })
        skipped["chats of students not loaded"] += sum(len(v) for v in chats.values())
    return records, dict(skipped)


def sample(records: list[dict], n: int, seed: int, one_each: bool = False) -> list[dict]:
    """n records, taken in turn from each kind of card and each deliverable.
    The picks come in a fixed order for a seed, so a larger n keeps the
    records of a smaller one. With one_each, no student is taken twice while
    any group still has a student not yet taken."""
    rng = random.Random(seed)
    groups = defaultdict(list)
    for r in records:
        groups[(kind_of(r), r["homework"])].append(r)
    for g in groups.values():
        rng.shuffle(g)
    # Cards with chats first: they are the ones that show how a study reads.
    first = {"chats not all read": 0, "chats read": 1, "AI, no chat": 2, "no AI": 3}
    order = sorted(groups, key=lambda k: (first.get(k[0], 9), k[1]))
    picked = []
    if one_each:
        taken: set[str] = set()
        while len(picked) < n:
            before = len(picked)
            for key in order:
                g = groups[key]
                # The last record in the group whose student is not yet taken.
                i = next((i for i in range(len(g) - 1, -1, -1) if g[i]["pid"] not in taken), None)
                if i is not None and len(picked) < n:
                    picked.append(g.pop(i))
                    taken.add(picked[-1]["pid"])
            if len(picked) == before:
                break  # every student left has been taken once
    while len(picked) < n and any(groups.values()):
        for key in order:
            if groups[key] and len(picked) < n:
                picked.append(groups[key].pop())
    return picked


def _share(records: list[dict], reading: list[dict], label) -> dict:
    """"x of y" for each group of cards, as the report shows it."""
    total, read = defaultdict(int), defaultdict(int)
    for r in records:
        total[label(r)] += 1
    for r in reading:
        read[label(r)] += 1
    return {f"read: {k}": f"{read[k]} of {total[k]}" for k in sorted(total)}


def _marks(conn, track_id: Optional[int], records: list[dict], reading: Optional[set[tuple[str, str]]]) -> tuple[list[dict], dict[int, int], bool]:
    """(records not loaded yet, {loaded item: coding_only it should now have},
    whether new items are only coded). Raises repo.Refused when the load would
    break the reading. Nothing is written."""
    if track_id is None:
        return records, {}, False
    loaded = {
        (r["hash"], r["homework"]): r for r in conn.execute(
            "SELECT i.id, i.coding_only, s.hash, s.homework,"
            " EXISTS (SELECT 1 FROM seen sn WHERE sn.item_id = i.id)"
            " OR EXISTS (SELECT 1 FROM memo m WHERE m.item_id = i.id AND m.kind = 'jotting') AS touched"
            " FROM item i JOIN source s ON s.id = i.source_id WHERE i.track_id = ? AND s.project = ?",
            (track_id, PROJECT),
        )
    }
    new = [r for r in records if (r["pid"], r["homework"]) not in loaded]
    reading_over = 1 in repo.stage_marks(conn, track_id)
    if new and repo.production(conn, track_id):
        raise repo.Refused("The final pass has been dealt, and it is dealt once. Nothing more can be loaded into this study.")
    change: dict[int, int] = {}
    if reading is not None:
        for r in records:
            item = loaded.get((r["pid"], r["homework"]))
            want = int((r["pid"], r["homework"]) not in reading)
            if item and item["coding_only"] != want:
                change[item["id"]] = want
        if change and reading_over:
            raise repo.Refused(
                f"The reading is finished, so which cards are read cannot change; this would change {len(change)}."
                " Run it again with the --read and --seed it was loaded with."
            )
        touched = {r["id"] for r in loaded.values() if r["touched"]}
        leaving = [i for i, want in change.items() if want and i in touched]
        if leaving:
            raise repo.Refused(
                f"{len(leaving)} cards someone has already read or jotted would no longer be read."
                " Keep the same --seed and a --read at least as large as before."
            )
    return new, change, reading_over


def run(folder: Path, consent: Path, dataset: str, title: str, lead: Optional[str],
        dry_run: bool = False, n_sample: int = 0, seed: int = 1, n_read: int = 0) -> dict:
    allowed = consenting(consent)
    records, skipped = scan(folder, allowed)
    if n_sample:
        records = sample(records, n_sample, seed)
    kinds = defaultdict(int)
    for r in records:
        kinds[kind_of(r)] += 1
    report = {
        "consenting_students": len(allowed),
        "items": len(records),
        "students": len({r["pid"] for r in records}),
        "chats": sum(len(r["chats"]) for r in records),
        **{f"cards: {k}": v for k, v in sorted(kinds.items())},
        **{f"skipped: {k}": v for k, v in sorted(skipped.items())},
    }
    reading = None
    if n_read:
        # A card with nothing to read (no reflection, no chat) is never in the reading.
        picked = sample([r for r in records if r["reflection"] or r["chats"]], n_read, seed, one_each=True)
        reading = {(r["pid"], r["homework"]) for r in picked}
        report["read by everyone"] = f"{len(picked)} of {len(records)}"
        report["read: students"] = f"{len({r['pid'] for r in picked})} of {report['students']}"
        report.update(_share(records, picked, kind_of))
        report.update(_share(records, picked, lambda r: r["homework"]))
    db.init()
    study = studies.get("genai")
    counts = {"new": 0, "kept": 0, "changed": 0}
    # One transaction: what is there is read, checked and changed together.
    with db.db() as conn:
        row = conn.execute(
            "SELECT t.id FROM track t JOIN dataset d ON d.id = t.dataset_id WHERE d.slug = ? AND t.slug = ?",
            (dataset, importer.TRACK),
        ).fetchone()
        new, change, reading_over = _marks(conn, row["id"] if row else None, records, reading)
        only_coded = {(r["pid"], r["homework"]) for r in new if reading_over or (reading is not None and (r["pid"], r["homework"]) not in reading)}
        report["new_coding_only"] = len(only_coded)
        report["items_re_marked"] = len(change)
        if dry_run:
            return report
        dataset_id, track_id = importer.ensure_dataset(conn, dataset, title, "genai")
        for r in records:
            source_id = importer.ensure_source(conn, dataset_id, (r["pid"], r["homework"], PROJECT))
            parts = [("reported", r["reported"], False), ("tools", r["tools"], False), ("reflection", r["reflection"], False)]
            if r["chats"]:
                parts.append(("chats", json.dumps(r["chats"], ensure_ascii=False), False))
            # Hidden: no page shows it, but the export has it for weighting the sample.
            parts.append(("kind", kind_of(r), True))
            outcome = importer.add_item(conn, track_id, source_id, dataset, study, None, parts)
            counts[outcome] += 1
            if outcome == "new" and (r["pid"], r["homework"]) in only_coded:
                conn.execute("UPDATE item SET coding_only = 1 WHERE track_id = ? AND source_id = ?", (track_id, source_id))
        conn.executemany("UPDATE item SET coding_only = ? WHERE id = ?", [(want, i) for i, want in change.items()])
        if lead:
            repo.add_roster(conn, track_id, lead, "lead")
    return {**report, **{f"items_{k}": v for k, v in counts.items()}}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--consent", type=Path, required=True, help="CSV with pid and consent columns")
    parser.add_argument("--dataset", required=True, help="short name, e.g. p3-genai")
    parser.add_argument("--title", default="", help="shown on the dashboard")
    parser.add_argument("--lead", help="email of the first lead")
    parser.add_argument("--sample", type=int, default=0, help="load only this many items, spread over the kinds of card")
    parser.add_argument("--read", type=int, default=0, metavar="N",
                        help="everyone reads only these many cards, spread over the kinds of card and the deliverables")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--dry-run", action="store_true", help="count what is there, write nothing")
    args = parser.parse_args(argv)
    try:
        report = run(args.folder, args.consent, args.dataset, args.title or args.dataset, args.lead,
                     args.dry_run, args.sample, args.seed, args.read)
    except (repo.Refused, ValueError) as refused:
        print(f"Not loaded: {refused}", file=sys.stderr)
        return 1
    for key, value in report.items():
        print(f"{key:36} {value}")
    if report.get("items_changed"):
        print("Some items differ from what was already loaded. The loaded copy was kept.", file=sys.stderr)
    if args.dry_run:
        print("Dry run: nothing was written.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
