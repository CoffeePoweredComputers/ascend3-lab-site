"""Load a bundle of project submissions into the tool's data directory.

A bundle is what annotate/prepare_projects.py makes on a developer's machine:
manifest.json and, for each submission, its slides as page images. Run this
where the data is, inside the container on the server:

    docker exec ascend-tool-annotate python -m annotate.import_projects /data/incoming/projects \\
        --dataset projects --title "Course projects" --term "Fall" --dry-run

One item is one team's submission for one project. Safe to run again: an item
that already exists keeps its jots, its codes and its token, and only new
submissions are added. That is how a later project is loaded:

    ... --coding-only "Project 3"

puts that project's submissions in the final pass only: nobody is asked to
read and jot them, and no calibration round draws them. A submission loaded
after the reading has been finished is treated the same way. Once the final
pass has been dealt nothing more can be loaded, because the deal is made once.

A submission with no slides (only a repository link) is not loaded: the study
is of the slides. Links are loaded hidden: a repository or a shared document
shows who made it. With --hold-for-scrub, as add-projects.sh loads, each new
submission is held for a lead until annotate.scrub has covered the names on
its slides and released it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Optional

from annotate import config, db, importer, repo, studies
from annotate.scrub import HELD_FOR_SCRUB

KIND = "projects"
KEY = re.compile(r"^p\d{1,2}-g\d{3}$")
LINK = re.compile(r"^https?://[^\s<>\"']{1,1500}$")
MAX_PAGES = 99  # pages are named p01.jpg to p99.jpg
MAX_TEXT = 20000
JPEG = b"\xff\xd8\xff"
# The written parts of an item, in the order they are stored.
PARTS = ("concepts", "links", "readme", "files")


def read_bundle(bundle: Path) -> list[dict]:
    """The manifest's submissions, checked from top to bottom before anything
    is written: a bad entry found halfway through a load would roll the
    database back but leave page images behind in /data."""
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    entries = manifest.get("items")
    if not isinstance(entries, list):
        raise ValueError("manifest.json has no list of items.")
    seen = set()
    for n, e in enumerate(entries, start=1):
        where = f"manifest.json, item {n}"
        if not isinstance(e, dict) or not isinstance(e.get("key"), str) or not KEY.fullmatch(e["key"]):
            raise ValueError(f"{where}: the key must look like p1-g012.")
        where = f"manifest.json, {e['key']}"
        if e["key"] in seen:
            raise ValueError(f"{where}: listed twice.")
        seen.add(e["key"])
        if not isinstance(e.get("project"), str) or not re.fullmatch(r"[A-Za-z0-9 ]{1,40}", e["project"]):
            raise ValueError(f"{where}: the project must be a plain name such as Project 1.")
        if not isinstance(e.get("group"), int) or isinstance(e["group"], bool) or e["group"] < 0:
            raise ValueError(f"{where}: the group must be a number.")
        if e.get("held"):
            continue  # not loaded, so its pages are not looked at
        pages = e.get("pages")
        if not isinstance(pages, int) or isinstance(pages, bool) or not 0 <= pages <= MAX_PAGES:
            raise ValueError(f"{where}: pages must be a number from 0 to {MAX_PAGES}.")
        for path in page_files(bundle, e):
            if not path.is_file() or path.read_bytes()[:3] != JPEG:
                raise ValueError(f"{where}: {path.name} is missing or is not a JPEG.")
        links = e.get("links", [])
        if not isinstance(links, list) or not all(isinstance(u, str) and LINK.fullmatch(u) for u in links):
            raise ValueError(f"{where}: every link must be a web address.")
        for part in ("concepts", "readme", "files"):
            if not isinstance(e.get(part, ""), str) or len(e.get(part, "")) > MAX_TEXT:
                raise ValueError(f"{where}: {part} must be text of at most {MAX_TEXT} characters.")
        if not pages and not e.get("readme") and not e.get("files") and not links:
            raise ValueError(f"{where}: nothing to show. Mark it held, or give it pages, a repo or a link.")
    return entries


def page_files(bundle: Path, entry: dict) -> list[Path]:
    """Every page of a submission and its thumbnail, in order."""
    folder = bundle / "items" / entry["key"]
    return [folder / f"{kind}{n:02d}.jpg" for n in range(1, entry["pages"] + 1) for kind in ("p", "t")]


def texts(entry: dict) -> list[importer.Part]:
    """The item's written parts. Empty ones are left out."""
    written = {
        "concepts": entry.get("concepts", "").strip(),
        "links": "\n".join(entry.get("links", [])),
        "readme": entry.get("readme", "").strip(),
        "files": entry.get("files", "").strip(),
    }
    return [(part, written[part], False) for part in PARTS if written[part]]


def stored_texts(entry: dict) -> list[importer.Part]:
    """The parts as they are put in the database: links hidden. The
    fingerprint is taken from texts(), so it is the same as before."""
    return [(part, text, part in ("links", "readme", "files")) for part, text, _ in texts(entry)]


def digest(bundle: Path, entry: dict) -> str:
    """One fingerprint for a submission's pages and written parts, so a later
    run can tell whether what is in the bundle is what was loaded."""
    h = hashlib.sha256()
    for path in page_files(bundle, entry):
        h.update(path.read_bytes())
    h.update(json.dumps(texts(entry), ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()


def source_key(entry: dict, term: str) -> importer.Key:
    """(hash, homework, project) as the source table calls them: the team,
    when it was collected, and which project. Only the export shows the team."""
    return (f"group{entry['group']}", term, entry["project"].replace(" ", "_"))


def run(bundle: Path, dataset: str, title: str, term: str, coding_only: tuple[str, ...] = (), dry_run: bool = False,
        hold_for_scrub: bool = False) -> dict:
    entries = read_bundle(bundle)
    no_slides = [e for e in entries if not e.get("held") and not e.get("pages")]
    loading = [e for e in entries if not e.get("held") and e.get("pages")]
    report: dict = {
        "in_bundle": len(entries),
        "held_back": len(entries) - len(loading) - len(no_slides),
        "no_slides_skipped": len(no_slides),
        "items_new": 0, "items_kept": 0, "items_changed": 0, "new_coding_only": 0,
        "held": [f"{e['key']}: {e['held']}" for e in entries if e.get("held")],
        "changed": [],
    }
    prints = {e["key"]: digest(bundle, e) for e in loading}
    db.init()

    # What is there already. Nothing is written in this block.
    with db.db() as conn:
        row = conn.execute(
            "SELECT d.id AS dataset_id, d.kind, t.id AS track_id FROM dataset d JOIN track t ON t.dataset_id = d.id"
            " WHERE d.slug = ? AND t.slug = ?",
            (dataset, importer.TRACK),
        ).fetchone()
        if row and row["kind"] != KIND:
            raise ValueError(f"The dataset {dataset} is a {row['kind']} study, not a {KIND} one.")
        # A submission is known by its team and project alone, so a run with
        # a different --term cannot load everything a second time.
        stored: dict[tuple[str, str], Optional[str]] = {}
        reading_over = False
        if row:
            for r in conn.execute(
                "SELECT s.hash, s.project, i.sha256 FROM item i JOIN source s ON s.id = i.source_id WHERE i.track_id = ?",
                (row["track_id"],),
            ):
                stored[(r["hash"], r["project"])] = r["sha256"]
            reading_over = 1 in repo.stage_marks(conn, row["track_id"])
            dealt = repo.production(conn, row["track_id"])
        else:
            dealt = None

    new = []
    for e in loading:
        team, _, project = source_key(e, term)
        key = (team, project)
        if key not in stored:
            new.append(e)
        elif stored[key] == prints[e["key"]]:
            report["items_kept"] += 1
        else:
            report["items_changed"] += 1
            report["changed"].append(e["key"])
    # Loaded only to be coded: a project named so, or anything that arrives
    # after the reading has been finished.
    only_coded = {e["key"] for e in new if reading_over or e["project"] in coding_only}
    report["items_new"], report["new_coding_only"] = len(new), len(only_coded)
    if new and dealt:
        raise repo.Refused(
            "The final pass has been dealt, and it is dealt once. Nothing more can be loaded into this study."
        )
    if dry_run or not new:
        return report

    # A copy of the database as it stands, outside the daily rotation.
    config.backup_dir().mkdir(parents=True, exist_ok=True)
    copy = config.backup_dir() / f"pre-import-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.db"
    for n in range(2, 100):
        if not copy.exists():
            break
        copy = copy.with_name(f"{copy.stem.split('~')[0]}~{n}.db")
    conn = db.connect()
    try:
        conn.execute("VACUUM INTO ?", (str(copy),))
    finally:
        conn.close()

    # Pages are copied beside where they will live, then each folder is
    # renamed to its item's token inside the one short transaction below, so
    # the write lock is not held while files are copied.
    home = config.raw_dir() / dataset
    staging = home / f".incoming-{os.getpid()}"
    placed: list[Path] = []
    try:
        for e in new:
            folder = staging / e["key"]
            folder.mkdir(parents=True, mode=0o700)
            for path in page_files(bundle, e):
                shutil.copyfile(path, folder / path.name)
                (folder / path.name).chmod(0o600)
        study = studies.get(KIND)
        with db.db() as conn:
            dataset_id, track_id = importer.ensure_dataset(conn, dataset, title, KIND)
            if repo.production(conn, track_id):
                raise repo.Refused("The final pass was dealt while this was loading. Nothing was added.")
            for e in new:
                source_id = importer.ensure_source(conn, dataset_id, source_key(e, term))
                if importer.add_item(conn, track_id, source_id, dataset, study, None, stored_texts(e)) != "new":
                    raise RuntimeError(f"{e['key']} appeared in the database while this was loading.")
                item = conn.execute("SELECT id, token FROM item WHERE track_id = ? AND source_id = ?", (track_id, source_id)).fetchone()
                conn.execute(
                    "UPDATE item SET n_pages = ?, sha256 = ?, coding_only = ? WHERE id = ?",
                    (e["pages"], prints[e["key"]], int(e["key"] in only_coded), item["id"]),
                )
                if hold_for_scrub:
                    conn.execute(
                        "UPDATE item_state SET status = 'pii_hold', note = ?, updated_by = 'import', updated_at = ?"
                        " WHERE item_id = ?",
                        (HELD_FOR_SCRUB, repo.now(), item["id"]),
                    )
                target = home / item["token"]
                os.rename(staging / e["key"], target)
                placed.append(target)
    except BaseException:
        # The database has rolled back; take the pages back out as well.
        for folder in placed:
            shutil.rmtree(folder, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return report


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("bundle", type=Path, help="the folder holding manifest.json")
    parser.add_argument("--dataset", required=True, help="short name, e.g. projects")
    parser.add_argument("--title", default="", help="shown on the dashboard")
    parser.add_argument("--term", default="", help="when it was collected, shown beside the project on a card")
    parser.add_argument("--coding-only", action="append", default=[], metavar="PROJECT",
                        help='a project whose submissions are only coded, e.g. "Project 3"; may be given more than once')
    parser.add_argument("--dry-run", action="store_true", help="count what would be loaded, write nothing")
    parser.add_argument("--hold-for-scrub", action="store_true",
                        help="hold each new submission for a lead until annotate.scrub releases it")
    args = parser.parse_args(argv)
    try:
        report = run(args.bundle, args.dataset, args.title or args.dataset, args.term, tuple(args.coding_only), args.dry_run,
                     args.hold_for_scrub)
    except (repo.Refused, ValueError) as refused:
        print(f"Not loaded: {refused}", file=sys.stderr)
        return 1
    for key, value in report.items():
        if not isinstance(value, list):
            print(f"{key:30} {value}")
    for line in report["held"]:
        print(f"held back   {line}")
    for key in report["changed"]:
        print(f"changed     {key}: differs from what was loaded. What was loaded is kept.", file=sys.stderr)
    if args.dry_run:
        print("Dry run: nothing was written.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
