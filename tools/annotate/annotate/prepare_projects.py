"""Turn a course's project submissions into a bundle the tool can load.

Runs on a developer's machine, not on the server: it needs LibreOffice
(soffice), poppler (pdftoppm) and git.

    python -m annotate.prepare_projects projects.xlsx submissions.zip --out data/incoming/projects

Teams hand a project in as a PowerPoint, a PDF, or a link to slides or to a
repository. Whatever came in, each submission leaves here as the same thing:
its slides as page images, the links found in it, and its repository's README
and file list. annotate/import_projects.py loads the result.

It reads two things. The spreadsheet lists the submissions: one row each, with
the columns "Project Number" (the team), "Project", "Concepts Covered" and
"Links Inside Submission". The zip (or folder) holds the files, in a folder
per project, each file named group<N>_... for its team.

What it writes, under --out:

    bundle/     manifest.json and items/<key>/p01.jpg, t01.jpg, ... (what is sent to the server)
    work/       conversions and downloads kept between runs, so a second run only does what is new
    overrides/  put <key>.pdf here for a submission that has to be exported by hand

Nothing in the bundle carries a file's original name, which holds the
submitter's id. A link submission is a small web page with the submitter's
name in it; those pages are never opened, because the spreadsheet already
lists their links. A submission whose slides could not be fetched is held
back, listed at the end, and loaded once its export is in overrides/.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Optional

from annotate import tabular

PROJECT = re.compile(r"Project\s*(\d+)", re.IGNORECASE)
GROUP_FILE = re.compile(r"^group(\d+)_", re.IGNORECASE)
URL = re.compile(r"https?://[^\s<>\"']+")
LINK = re.compile(r"^https?://[^\s<>\"']{1,1500}$")  # what import_projects accepts
OFFICE = (".pptx", ".ppt", ".odp", ".docx", ".doc")  # converted to PDF by LibreOffice first
PAGE_SIDE, THUMB_SIDE = 1600, 320
MAX_PAGES, MAX_LINKS, MAX_README, MAX_FILES = 99, 15, 12000, 300
NO_REPO = "This repository could not be opened: it is private or has been removed."

Reader = Callable[[], bytes]


def key_of(project: int, group: int) -> str:
    return f"p{project}-g{group:03d}"


# ------------------------------------------------------------------ the inputs


def rows_of(sheet: Path) -> list[dict]:
    """One dict per submission in the spreadsheet: key, project, group, concepts, links."""
    out, seen = [], set()
    for n, row in enumerate(tabular.read(sheet), start=2):
        found = PROJECT.search(row.get("Project", ""))
        group = row.get("Project Number", "")
        if not found or not group.isdigit():
            raise ValueError(f"{sheet.name}, row {n}: needs a Project such as 'Project 1' and a whole Project Number.")
        key = key_of(int(found[1]), int(group))
        if key in seen:
            raise ValueError(f"{sheet.name}, row {n}: project {found[1]}, team {group} is listed twice.")
        seen.add(key)
        out.append({
            "key": key, "project": f"Project {int(found[1])}", "group": int(group),
            "concepts": re.sub(r"\s+", " ", row.get("Concepts Covered", "")).strip(),
            "links": clean_links(URL.findall(row.get("Links Inside Submission", ""))),
        })
    return out


def files_of(source: Path) -> dict[str, list[tuple[str, Reader]]]:
    """{key: [(file suffix, how to read it), ...]} for the slides and documents
    handed in, in the order they were. Read from a zip without unpacking it,
    or from a folder. Link pages (.html) are left alone."""
    found: dict[str, list[tuple[str, str, Reader]]] = {}

    def take(folder: str, name: str, read: Reader) -> None:
        project, group = PROJECT.search(folder), GROUP_FILE.match(name)
        suffix = Path(name).suffix.lower()
        if project and group and (suffix == ".pdf" or suffix in OFFICE):
            found.setdefault(key_of(int(project[1]), int(group[1])), []).append((name, suffix, read))

    if source.is_dir():
        for path in sorted(source.rglob("*")):
            if path.is_file():
                take(path.parent.name, path.name, path.read_bytes)
    else:
        archive = zipfile.ZipFile(source)
        for info in archive.infolist():
            if not info.is_dir():
                parts = info.filename.split("/")
                take(parts[-2] if len(parts) > 1 else "", parts[-1], lambda info=info: archive.read(info))
    # A file's name starts group<N>_<submitter>_<upload number>_, so name
    # order is the order the team's files were uploaded in.
    return {key: [(suffix, read) for _, suffix, read in sorted(files, key=lambda f: f[0])] for key, files in found.items()}


def clean_links(urls: list[str]) -> list[str]:
    """Web addresses only, without the punctuation a sentence leaves on the
    end of one, each once, in the order found."""
    out: list[str] = []
    for url in urls:
        url = html.unescape(url).rstrip(".,;:)]}>'\"")
        if LINK.fullmatch(url) and url not in out:
            out.append(url)
    return out


# --------------------------------------------------------------- pages and links


def run(command: list[str], timeout: int, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, timeout=timeout, **kwargs)


def to_pdf(data: bytes, suffix: str, scratch: Path) -> Optional[bytes]:
    """A slide file as a PDF, by LibreOffice. Its own profile folder, so it
    does not collide with a LibreOffice the developer has open."""
    source = scratch / f"in{suffix}"
    source.write_bytes(data)
    profile = (scratch / "profile").resolve().as_uri()
    done = run(
        ["soffice", f"-env:UserInstallation={profile}", "--headless", "--convert-to", "pdf", "--outdir", str(scratch), str(source)],
        timeout=300,
    )
    made = scratch / "in.pdf"
    return made.read_bytes() if done.returncode == 0 and made.is_file() else None


def links_in(data: bytes, suffix: str) -> list[str]:
    """The web links a file carries: a PowerPoint's slide links, a PDF's link annotations."""
    if suffix == ".pdf":
        return clean_links([u.decode("latin-1") for u in re.findall(rb"/URI\s*\((https?://[^)\s]+)\)", data)])
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return []
    urls: list[str] = []
    for name in sorted(n for n in archive.namelist() if re.fullmatch(r"ppt/slides/_rels/slide\d+\.xml\.rels", n)):
        urls += re.findall(r'Target="(https?://[^"]+)"', archive.read(name).decode("utf-8", "replace"))
    return clean_links(urls)


def pages_of(data: bytes, suffix: str, cache: Path) -> Optional[dict]:
    """A file's pages as JPEGs and thumbnails, kept in `cache` under the
    file's own fingerprint so the same file is never converted twice.
    {"dir": folder, "pages": n, "links": [...]}, or None when it cannot be read."""
    folder = cache / hashlib.sha256(data).hexdigest()[:32]
    record = folder / "done.json"
    if record.is_file():
        return {"dir": folder, **json.loads(record.read_text(encoding="utf-8"))}
    with tempfile.TemporaryDirectory() as scratch_name:
        scratch = Path(scratch_name)
        pdf = data if suffix == ".pdf" else to_pdf(data, suffix, scratch)
        if not pdf or not pdf.startswith(b"%PDF"):
            return None
        (scratch / "deck.pdf").write_bytes(pdf)
        for prefix, side in (("p", PAGE_SIDE), ("t", THUMB_SIDE)):
            made = run(
                ["pdftoppm", "-jpeg", "-jpegopt", "quality=82", "-scale-to", str(side), "-l", str(MAX_PAGES),
                 str(scratch / "deck.pdf"), str(scratch / prefix)],
                timeout=300,
            )
            if made.returncode != 0:
                return None
        # pdftoppm numbers its files p-1.jpg or p-01.jpg, by how many pages there are.
        numbered = sorted(scratch.glob("p-*.jpg"), key=lambda p: int(p.stem.split("-")[1]))
        if not numbered:
            return None
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        for n, page in enumerate(numbered, start=1):
            thumb = page.with_name("t" + page.name[1:])
            shutil.copyfile(page, folder / f"p{n:02d}.jpg")
            shutil.copyfile(thumb, folder / f"t{n:02d}.jpg")
        # A link in the slides survives the trip through LibreOffice, so the
        # original is asked first and the PDF made from it second.
        links = clean_links(links_in(data, suffix) + (links_in(pdf, ".pdf") if suffix != ".pdf" else []))
        record.write_text(json.dumps({"pages": len(numbered), "links": links}), encoding="utf-8")
    return {"dir": folder, "pages": len(numbered), "links": links}


# ------------------------------------------------------------ slides behind a link


def fetch(url: str) -> Optional[bytes]:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return response.read(200 * 1024 * 1024)
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def deck_behind(url: str) -> Optional[str]:
    """For a link to slides kept somewhere else: the address to try to
    download them from, or "" when they can only be exported by hand. None
    for a link that is not to slides."""
    slides = re.search(r"docs\.google\.com/presentation/d/([\w-]+)", url)
    if slides:
        return f"https://docs.google.com/presentation/d/{slides[1]}/export/pdf"
    drive = re.search(r"drive\.google\.com/file/d/([\w-]+)", url)
    if drive:
        return f"https://drive.google.com/uc?export=download&id={drive[1]}"
    if re.search(r"drive\.google\.com/drive/folders/|canva\.com/|canva\.link/", url):
        return ""
    return None


def fetched_deck(url: str, work: Path) -> Optional[tuple[bytes, str]]:
    """The slides behind a link, if they can be had without signing in: (the file, its suffix)."""
    behind = deck_behind(url)
    if not behind:
        return None
    kept = work / "fetched" / hashlib.sha256(behind.encode()).hexdigest()[:32]
    data = kept.read_bytes() if kept.is_file() else fetch(behind)
    if not data:
        return None
    suffix = ".pdf" if data.startswith(b"%PDF") else ".pptx" if data.startswith(b"PK") else ""
    if not suffix:
        return None  # a sign-in page, not the slides
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_bytes(data)
    return data, suffix


# ------------------------------------------------------------------ repositories


def repo_of(links: list[str]) -> Optional[str]:
    """The first GitHub repository among the links, as its plain address."""
    for url in links:
        found = re.match(r"https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)", url)
        if found and found[1].lower() not in ("orgs", "topics", "features", "settings", "marketplace"):
            return f"https://github.com/{found[1]}/{found[2].removesuffix('.git')}"
    return None


def snapshot(url: str, work: Path) -> Optional[dict]:
    """A repository's README and file list: {"readme": text, "files": text}.
    Only the newest commit is fetched and nothing is checked out. None when it
    cannot be opened without signing in."""
    kept = work / "repos" / (hashlib.sha256(url.encode()).hexdigest()[:32] + ".json")
    if kept.is_file():
        return json.loads(kept.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as scratch:
        quiet = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true"}
        cloned = run(["git", "clone", "--quiet", "--depth", "1", "--no-checkout", url, scratch], timeout=180, env=quiet)
        if cloned.returncode != 0:
            return None
        listed = run(["git", "-C", scratch, "ls-tree", "-r", "--name-only", "HEAD"], timeout=60)
        names = listed.stdout.decode("utf-8", "replace").splitlines() if listed.returncode == 0 else []
        readme = ""
        # The README at the top of the repository, or failing that the first one anywhere.
        candidates = sorted((n for n in names if re.fullmatch(r"readme(\.\w+)?", n.rsplit("/", 1)[-1], re.IGNORECASE)), key=lambda n: (n.count("/"), n))
        if candidates:
            shown = run(["git", "-C", scratch, "show", f"HEAD:{candidates[0]}"], timeout=60)
            if shown.returncode == 0:
                readme = shown.stdout.decode("utf-8", "replace").replace("\x00", "").strip()
    if len(readme) > MAX_README:
        readme = readme[:MAX_README].rstrip() + "\n[cut here]"
    files = "\n".join(names[:MAX_FILES]) + (f"\n… and {len(names) - MAX_FILES} more" if len(names) > MAX_FILES else "")
    result = {"readme": readme, "files": files}
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text(json.dumps(result), encoding="utf-8")
    return result


# ------------------------------------------------------------------------ the run


def prepare(sheet: Path, source: Path, out: Path, overrides: Optional[Path] = None, online: bool = True) -> dict:
    """Build out/bundle from the spreadsheet and the files. Returns the report.
    With online off, nothing is fetched: no slides behind links, no repositories."""
    for tool in ("soffice", "pdftoppm") + (("git",) if online else ()):
        if not shutil.which(tool):
            raise SystemExit(f"{tool} is not installed here. This runs on a developer's machine, not on the server.")
    work, bundle = out / "work", out / "bundle"
    overrides = overrides or out / "overrides"
    overrides.mkdir(parents=True, exist_ok=True)
    rows, files = rows_of(sheet), files_of(source)
    report: dict = {
        "rows": len(rows), "ready": 0, "pages": 0, "held": [], "no_repo": [], "unmatched_files": sorted(set(files) - {r["key"] for r in rows}),
        "from_files": 0, "from_overrides": 0, "from_links": 0, "repo_only": 0, "repos": 0,
    }
    entries = []
    shutil.rmtree(bundle, ignore_errors=True)
    for row in rows:
        entry = {**row, "pages": 0, "readme": "", "files": "", "held": ""}
        decks: list[dict] = []
        broken = False
        # What the team uploaded, then anything exported by hand for them.
        handed = list(files.get(row["key"], []))
        by_hand = [(p.suffix.lower(), p.read_bytes) for p in sorted(overrides.glob(f"{row['key']}*")) if p.suffix.lower() == ".pdf" or p.suffix.lower() in OFFICE]
        for suffix, read in handed + by_hand:
            made = pages_of(read(), suffix, work / "pages")
            broken = broken or not made
            if made:
                decks.append(made)
        how = "from_overrides" if by_hand else "from_files"
        waiting = [u for u in row["links"] if deck_behind(u) is not None]
        if not decks and online:
            for url in waiting:
                got = fetched_deck(url, work)
                made = got and pages_of(got[0], got[1], work / "pages")
                if made:
                    decks.append(made)
                    how = "from_links"
        links = clean_links(row["links"] + [u for d in decks for u in d["links"]])[:MAX_LINKS]
        entry["links"] = links
        repo = repo_of(links)
        if repo and online:
            taken = snapshot(repo, work)
            if taken:
                report["repos"] += 1
                entry.update(taken)
            else:
                report["no_repo"].append(f"{row['key']}: {repo}")
                entry["readme"] = NO_REPO

        if broken and not decks:
            entry["held"] = "a file that was handed in could not be converted"
        elif not decks and waiting:
            entry["held"] = "slides to export by hand: " + waiting[0]
        elif not decks and not links:
            entry["held"] = "nothing was found for this row"
        if entry["held"]:
            report["held"].append(f"{row['key']}: {entry['held']}")
        else:
            # The pages of every file, one after another.
            target, n = bundle / "items" / row["key"], 0
            target.mkdir(parents=True)
            for deck in decks:
                for page in range(1, deck["pages"] + 1):
                    if n == MAX_PAGES:
                        break
                    n += 1
                    for kind in ("p", "t"):
                        shutil.copy2(deck["dir"] / f"{kind}{page:02d}.jpg", target / f"{kind}{n:02d}.jpg")
            entry["pages"] = n
            report["ready"] += 1
            report["pages"] += n
            report[how if n else "repo_only"] += 1
        entries.append(entry)
    bundle.mkdir(parents=True, exist_ok=True)
    (bundle / "manifest.json").write_text(json.dumps({"version": 1, "items": entries}, indent=1, ensure_ascii=False), encoding="utf-8")
    return report


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("sheet", type=Path, help="the spreadsheet listing the submissions (.xlsx or .csv)")
    parser.add_argument("files", type=Path, help="the zip or folder of what was handed in")
    parser.add_argument("--out", type=Path, required=True, help="where bundle/, work/ and overrides/ go")
    parser.add_argument("--overrides", type=Path, help="folder of exports made by hand, named <key>.pdf (default: OUT/overrides)")
    parser.add_argument("--offline", action="store_true", help="fetch nothing: no slides behind links, no repositories")
    args = parser.parse_args(argv)
    report = prepare(args.sheet, args.files, args.out, args.overrides, online=not args.offline)
    for key, value in report.items():
        if not isinstance(value, list):
            print(f"{key:20} {value}")
    for name, title in (("held", "Held back, not in the bundle"), ("no_repo", "Repository could not be opened"), ("unmatched_files", "Files with no row in the spreadsheet")):
        if report[name]:
            print(f"\n{title}:")
            for line in report[name]:
                print(f"  {line}")
    if report["held"]:
        print(f"\nFor each one held back, export its slides as a PDF into {args.overrides or args.out / 'overrides'} named <key>.pdf, and run this again.")
    print(f"\nBundle: {args.out / 'bundle'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
