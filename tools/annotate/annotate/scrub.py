"""Black out names and other identifiers on a projects study's slides, and
mask them in its written parts, on the server's host, without touching
anyone's jots or codes.

A projects item's pages are files: raw/<dataset>/<token>/pNN.jpg and its
thumbnail tNN.jpg. Jots, codes and everything else are rows keyed by the
item, never by a page's bytes. So a page overwritten by a blacked-out copy of
the same name and size changes nothing a coder has written. Pages are
covered, never removed: an item's page count stays as it is.

    python -m annotate.scrub start NAMES.txt   # the whole pipeline, in the background
    python -m annotate.scrub status            # how far it has got (counts only)
    python -m annotate.scrub review            # the flagged pages in a grid; each save goes live
    python -m annotate.scrub restore           # put every original page back

`start` runs `run` as a user service that outlives the terminal. `run` backs
up every page once, reads every page once with OCR into a private cache,
boxes what matches on each submission's first and last slide (middle
slides hold the work, not who made it; --all-pages boxes them too), puts
the boxes live, hides and masks the links and README text, and flags pages
for review: any page with a box, and each first and last slide. Every step picks up where it stopped, and
a run again does only what is new. Matching works from the cache in seconds,
so a longer names list or a keep-list needs no new OCR. A page marked
reviewed is never matched again.

NAMES.txt has a line per person: their name, and any emails or usernames,
separated by commas. A keep file (default: scrub-keep.txt beside it) lists
words never to take for a name, one per line.

What is matched, on slides and in text: emails, VT ID numbers, @handles,
GitHub owners, listed emails and usernames in any case, and listed name
words where capitalized. A name word that is also an ordinary English word
(Will, Max, Long) counts only beside another name, on a line with a name
that is not a word, or on a line that says team, by, members and the like.
On slides every web address is covered whole.

The work folder (originals, OCR cache, boxes.json) lives beside the data
folder, not in it, so the app's container never sees it, and only its owner
can read it. boxes.json holds positions only. The OCR cache holds the text
read, and stays in the work folder.
"""

from __future__ import annotations

import argparse
import fcntl
import functools
import hashlib
import http.server
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterable, Optional

from PIL import Image, ImageDraw

PAGE = re.compile(r"p(\d{2})\.jpg")
KEY = re.compile(r"[A-Za-z0-9_-]+/p\d{2}")
OCR_VERSION = 1
DICTIONARY = Path("/usr/share/dict/words")
TOOL = Path(__file__).resolve().parent.parent

# Identifiers that need no list. VT ID numbers are nine digits starting 90.
PATTERNS = [
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    re.compile(r"\b90\d{7}\b"),
    re.compile(r"(?<=github\.com/)[\w.-]+", re.I),  # the owner
    re.compile(r"(?<![\w.])@[A-Za-z][\w-]{2,}"),
]

# A web address on a slide, as OCR reads one: a scheme or www, or a site
# ending in a common top-level domain, with stray spaces around the dots and
# slashes, and whatever path follows. Covered whole on a slide: any link
# leads to who made the thing it points at.
TLDS = "com|org|net|io|ly|edu|gov|co|me|app|dev|wiki|link|ai|us|site|page|gl|gle|sh|xyz|info|tech"
URL = re.compile(
    r"(?:https?\s?:\s?/\s?/\s?|www\s?\.\s?)[^\s,;)\]>\"']+(?:\s?/\s?[^\s,;)\]>\"']+)*"
    r"|\b[a-z0-9][\w-]*(?:\s?\.\s?[\w-]+)*\s?\.\s?(?:" + TLDS + r")\b(?:\s?/\s?[^\s,;)\]>\"']*)*",
    re.I,
)

# Words that say a line is about people, so a name that is also a word
# counts there: "Team: Max, Will". Found inside other letters too, since OCR
# often loses the spaces ("PresentedbyWill"); short ones only as words, or
# glued to a capital.
CONTEXT = re.compile(r"(?i:team|group|members|presented|presenter|author|contributor|credits|contact)"
                     r"|(?i:\b(?:by|names?|students?)\b)|by(?=[A-Z])")


# ------------------------------------------------------------------ places


def default_data() -> Path:
    return Path(os.environ.get("ANNOTATE_DATA_DIR") or Path.home() / "ascend-tools-data" / "annotate")


class Places:
    def __init__(self, data: Path, dataset: str, work: Optional[Path] = None):
        self.data, self.dataset = data, dataset
        self.raw = data / "raw" / dataset
        self.work = work or data.parent / "scrub" / dataset
        self.originals = self.work / "originals"
        self.ocr = self.work / "ocr"
        self.boxes_file = self.work / "boxes.json"
        self.status_file = self.work / "status.json"
        self.log_file = self.work / "run.log"

    def pages(self) -> list[str]:
        """Every page as "<token>/pNN", in a stable order."""
        if not self.raw.is_dir():
            raise SystemExit(f"No such dataset folder: {self.raw}")
        keys = []
        for folder in sorted(p for p in self.raw.iterdir() if p.is_dir() and not p.name.startswith(".")):
            for page in sorted(folder.iterdir()):
                if PAGE.fullmatch(page.name):
                    keys.append(f"{folder.name}/{page.stem}")
        return keys

    def original(self, key: str, thumb: bool = False) -> Path:
        token, page = key.split("/")
        return self.originals / token / ((("t" + page[1:]) if thumb else page) + ".jpg")

    def live(self, key: str, thumb: bool = False) -> Path:
        token, page = key.split("/")
        return self.raw / token / ((("t" + page[1:]) if thumb else page) + ".jpg")

    def ocr_file(self, key: str) -> Path:
        token, page = key.split("/")
        return self.ocr / token / f"{page}.json"

    def has_db(self) -> bool:
        return (self.data / "annotate.db").exists()


def _live(places: Places, key: str, thumb: bool = False) -> Path:
    return places.live(key, thumb)


def _private(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    return folder


def _write_private(target: Path, text: str) -> None:
    _private(target.parent)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, target)


def back_up(places: Places, keys: Iterable[str]) -> int:
    """Copy each page and thumbnail to the originals, once. A copy that is
    already there is never replaced: after `apply` the live file is no longer
    the original."""
    _private(places.work)
    _private(places.originals)
    made = 0
    for key in keys:
        for thumb in (False, True):
            source, target = places.live(key, thumb), places.original(key, thumb)
            if target.exists() or not source.exists():
                continue
            _private(target.parent)
            shutil.copy2(source, target)
            target.chmod(0o600)
            made += 1
    return made


def load_boxes(places: Places) -> dict:
    if places.boxes_file.exists():
        return json.loads(places.boxes_file.read_text())
    return {}


def save_boxes(places: Places, boxes: dict) -> None:
    _write_private(places.boxes_file, json.dumps(boxes, indent=1, sort_keys=True))


@contextmanager
def boxes_locked(places: Places):
    """One writer of boxes.json at a time: a run and the review page."""
    _private(places.work)
    with open(places.work / "boxes.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


# ---------------------------------------------------------------- matching


def read_terms(path: Path) -> tuple[set[str], set[str]]:
    """(name words, handles), lowercased, three characters or more. A handle
    is an email, its local part, or a field with a digit, '_' or '.' in it: a
    username. Every word of a name is a name word, as is a one-word field of
    letters only (a preferred name)."""
    words: set[str] = set()
    handles: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0]
        for part in line.split(","):
            part = part.strip()
            if not part:
                continue
            if "@" in part:
                handles.update({part.lower(), part.split("@", 1)[0].lower()})
            elif " " not in part and re.search(r"[\d_.]", part):
                handles.add(part.lower())
            else:
                words.update(w.lower() for w in re.findall(r"[^\W\d_][\w'-]*", part))
    keep = lambda s: {t for t in s if len(t) >= 3}
    return keep(words), keep(handles)


def read_keep(path: Optional[Path]) -> set[str]:
    if not path or not path.exists():
        return set()
    return {w.split("#", 1)[0].strip().lower() for w in path.read_text(encoding="utf-8").splitlines()} - {""}


@functools.lru_cache(maxsize=2)
def ordinary_words(path: Path = DICTIONARY) -> frozenset[str]:
    """Lowercase entries of the system word list: ordinary words, not names
    (the list writes names capitalized)."""
    if not path.exists():
        return frozenset()
    return frozenset(w for w in path.read_text(encoding="utf-8", errors="ignore").split() if w.isalpha() and w.islower())


@functools.lru_cache(maxsize=8)
def _terms_pattern(terms: tuple[str, ...]) -> Optional[re.Pattern]:
    """Every term at every position, longest first so a full email wins over
    its local part: one pass over a line instead of one per term. Where a
    word may start and end is checked after (name_spans)."""
    if not terms:
        return None
    return re.compile(r"(?=(" + "|".join(map(re.escape, terms)) + r"))")


def _word(c: str) -> bool:
    return c.isalnum() or c == "_"


def _starts_word(text: str, a: int, glued: bool) -> bool:
    """A word starts at `a`: after a non-word character, or, with `glued`, at
    a capital after a lowercase letter, where OCR lost a space ("byWill")."""
    return a == 0 or not _word(text[a - 1]) or (glued and text[a].isupper() and text[a - 1].islower())


def _ends_word(text: str, b: int, glued: bool) -> bool:
    return b == len(text) or not _word(text[b]) or (glued and text[b].isupper() and text[b - 1].islower())


class Names:
    """What to look for. `common` are the name words that are also ordinary
    words. An email's local part that is an ordinary word is treated as a
    name word, so `max@vt.edu` does not take every "max"."""

    def __init__(self, words: Iterable[str] = (), handles: Iterable[str] = (), common: Iterable[str] = ()):
        self.handles = frozenset(handles)
        self.words = frozenset(words)
        self.common = frozenset(common) & self.words
        self.ordinary = frozenset()  # the word list it was loaded with
        self.pattern = _terms_pattern(tuple(sorted(self.words | self.handles, key=len, reverse=True)))

    @classmethod
    def load(cls, path: Path, keep: Iterable[str] = (), dictionary: Path = DICTIONARY) -> "Names":
        words, handles = read_terms(path)
        keep = {k.lower() for k in keep}
        ordinary = ordinary_words(dictionary)
        wordlike = {h for h in handles if h in ordinary}
        words = (words | wordlike) - keep
        handles = handles - wordlike - keep
        names = cls(words, handles, words & ordinary)
        names.ordinary = ordinary
        return names

    def with_handles(self, more: Iterable[str]) -> "Names":
        names = Names(self.words, self.handles | {h for h in more if len(h) >= 3}, self.common)
        names.ordinary = self.ordinary
        return names


# Two or three capitalized words: a name, if it stands beside a listed one.
NEIGHBOUR = re.compile(r"\b[A-Z][a-z'-]+(?:\s+[A-Z][a-z'-]+){1,2}\b")


def name_spans(text: str, names: Optional[Names]) -> list[tuple[int, int]]:
    if names is None or names.pattern is None:
        return []
    strong, weak = [], []
    for m in names.pattern.finditer(text.lower()):
        a, b, term = m.start(1), m.end(1), m[1]
        if term in names.handles:
            if _starts_word(text, a, False) and _ends_word(text, b, False):
                strong.append((a, b))
        elif text[a].isupper() and _starts_word(text, a, True) and _ends_word(text, b, True):
            (weak if term in names.common else strong).append((a, b))
    if weak and not strong and not CONTEXT.search(text):
        def beside(a, b):
            first, second = sorted((a, b))
            return not text[first[1]:second[0]].strip()
        weak = [w for w in weak if any(o != w and beside(w, o) for o in weak)]
    found = strong + weak
    if found:
        # On a line with a listed name, the other names on it are most likely
        # teammates, listed or not: "Team: Jane Doe, Dar Zahiri". Not where
        # every word is an ordinary one ("the Graph Search").
        ordinary = ordinary_words()
        for m in NEIGHBOUR.finditer(text):
            overlaps = any(a < m.end() and m.start() < b for a, b in found)
            if not overlaps and not all(w.lower() in ordinary | names.ordinary for w in m[0].split()):
                found.append((m.start(), m.end()))
    return found


def find_spans(text: str, names: Optional[Names] = None, urls: bool = False) -> list[tuple[int, int]]:
    """Character spans of `text` to cover: names by the rules above, the
    patterns, and with `urls` every web address. Spans that overlap or have
    only spaces between them are merged, so a full name is one span."""
    spans = name_spans(text, names)
    for pattern in PATTERNS + ([URL] if urls else []):
        for m in pattern.finditer(text):
            spans.append((m.start(), m.end()))
    spans.sort()
    merged: list[tuple[int, int]] = []
    for a, b in spans:
        if merged and (a <= merged[-1][1] or not text[merged[-1][1]:a].strip()):
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def _box(x0: float, y0: float, x1: float, y1: float, size) -> dict:
    width, height = size
    x0, x1 = max(0.0, x0 / width), min(1.0, x1 / width)
    y0, y1 = max(0.0, y0 / height), min(1.0, y1 / height)
    return {"x": round(x0, 4), "y": round(y0, 4), "w": round(x1 - x0, 4), "h": round(y1 - y0, 4), "why": "auto"}


def span_box(line_box, n_chars: int, span: tuple[int, int], size) -> dict:
    """The part of an OCR line's box a span takes, assuming even character
    widths, padded by a character and a half each side to make up for it.
    Only used when the OCR gave no character positions."""
    xs = [p[0] for p in line_box]
    ys = [p[1] for p in line_box]
    left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
    char = (right - left) / max(n_chars, 1)
    a, b = span
    pad = (bottom - top) * 0.15
    return _box(max(left, left + a * char - char * 1.5), top - pad, min(right, left + b * char + char * 1.5), bottom + pad, size)


def line_span_box(line: dict, span: tuple[int, int], size) -> dict:
    """The box for a span of an OCR line, from where the OCR placed each
    character, padded a little: a box a little too big costs nothing, a
    letter left showing can."""
    text, chars = line["text"], line.get("chars")
    ys = [p[1] for p in line["box"]]
    top, bottom = min(ys), max(ys)
    if chars and len(chars) == len(text):
        picked = [chars[i] for i in range(*span) if text[i].strip()]
        if picked:
            left, right = min(c[0] for c in picked), max(c[2] for c in picked)
            pad = max((right - left) / len(picked) * 0.8, (bottom - top) * 0.4)
            vpad = (bottom - top) * 0.15
            return _box(left - pad, top - vpad, right + pad, bottom + vpad, size)
    return span_box(line["box"], len(text), span, size)


def match_page(ocr: dict, names: Optional[Names]) -> list[dict]:
    size = ocr["size"]
    return [line_span_box(line, span, size) for line in ocr["lines"] for span in find_spans(line["text"], names, urls=True)]


# --------------------------------------------------------------------- OCR


def ocr_engine(threads: Optional[int] = None):
    """A function from an image path to what the OCR read: the page size and
    each line's text, box and character boxes. With `threads`, the OCR uses
    at most that many cores."""
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        raise SystemExit("OCR is not installed. Run:  .venv/bin/pip install rapidocr_onnxruntime")
    # Given as global settings: RapidOCR copies the global ones over each
    # model's own, so a per-model setting would be lost.
    limits = {"intra_op_num_threads": threads, "inter_op_num_threads": 1} if threads else {}
    engine = RapidOCR(**limits)

    def read(path: Path) -> dict:
        with Image.open(path) as image:
            size = list(image.size)
        result, _ = engine(str(path), return_word_box=True)
        lines = []
        for r in result or []:
            text = str(r[1])
            lines.append({"text": text, "box": [[float(p[0]), float(p[1])] for p in r[0]], "chars": _char_boxes(r, text)})
        return {"v": OCR_VERSION, "size": size, "lines": lines}

    return read


def _char_boxes(r, text: str) -> Optional[list[list[float]]]:
    """Each character's box, if the OCR gave one per character of the text."""
    try:
        if len(r) < 5 or not r[3] or len(r[3]) != len(text) or "".join(map(str, r[4])) != text:
            return None
        return [[float(min(p[0] for p in c)), float(min(p[1] for p in c)),
                 float(max(p[0] for p in c)), float(max(p[1] for p in c))] for c in r[3]]
    except (TypeError, ValueError, IndexError):
        return None


def read_ocr(places: Places, key: str) -> Optional[dict]:
    path = places.ocr_file(key)
    if not path.exists():
        return None
    try:
        ocr = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None
    return ocr if ocr.get("v") == OCR_VERSION else None


def write_ocr(places: Places, key: str, ocr: dict) -> None:
    _private(places.ocr)
    _write_private(places.ocr_file(key), json.dumps(ocr))


_worker: dict = {}


def _start_worker(threads: int) -> None:
    _worker["read"] = ocr_engine(threads)


def _ocr_in_worker(key: str, path: Path) -> tuple[str, dict]:
    return key, _worker["read"](path)


def ocr_pages(places: Places, todo: list[str], jobs: int, threads: int, done) -> None:
    """OCR every page in `todo` from its original, calling done(key, ocr) as
    each finishes, in several processes at once when jobs > 1."""
    if jobs <= 1:
        read = ocr_engine(threads)
        for key in todo:
            done(key, read(places.original(key)))
        return
    from concurrent.futures import ProcessPoolExecutor, as_completed

    with ProcessPoolExecutor(max_workers=jobs, initializer=_start_worker, initargs=(threads,)) as pool:
        futures = [pool.submit(_ocr_in_worker, key, places.original(key)) for key in todo]
        try:
            for future in as_completed(futures):
                done(*future.result())
        except BaseException:
            for f in futures:
                f.cancel()
            raise


def edge_pages(keys: Iterable[str]) -> set[str]:
    """Each submission's first and last page: where team names usually are."""
    by_token: dict[str, list[str]] = {}
    for key in keys:
        by_token.setdefault(key.split("/")[0], []).append(key)
    return {k for pages in by_token.values() for k in (min(pages), max(pages))}


# A middle slide about the people rather than the work.
TEAM_SLIDE = re.compile(
    r"our\s*team|meet\s*(?:the|our)\s*team|team\s*members|about\s*us|who\s*we\s*are|contributors|group\s*members"
    r"|team\s*roles|division\s*of\s*(?:labou?r|work)|acknowledg",
    re.I,
)


def middle_signals(ocr: Optional[dict], names: Optional[Names]) -> list[str]:
    """Why a middle slide, which gets no automatic boxes, is worth a look:
    a team heading, a listed name, an email or handle, a link, or so little
    text it is likely a picture (a team photo, say)."""
    if not ocr:
        return []
    lines = [line["text"] for line in ocr["lines"]]
    text = "\n".join(lines)
    signals = []
    if TEAM_SLIDE.search(text):
        signals.append("team")
    if any(name_spans(t, names) for t in lines):
        signals.append("name")
    if any(p.search(t) for t in lines for p in PATTERNS):
        signals.append("email")
    if any(URL.search(t) for t in lines):
        signals.append("link")
    if len(re.sub(r"\s", "", text)) < 15:
        signals.append("picture")
    return signals


def match_all(places: Places, names: Optional[Names], keys: list[str], all_pages: bool = False) -> dict:
    """Automatic boxes for every page not yet reviewed, from the OCR cache:
    each submission's first and last page only, unless `all_pages`. Middle
    slides hold the work, not who made it, and a match there is almost
    always an ordinary word. Boxes drawn by hand are kept. Flags say why a
    page is up for review: boxes, a first or last slide, or a middle slide
    that may be about the people (middle_signals)."""
    report = {"pages": len(keys), "with_boxes": 0, "boxes": 0, "flagged": 0, "changed": 0, "middle_flagged": 0}
    edges = edge_pages(keys)
    with boxes_locked(places):
        boxes = load_boxes(places)
        for key in keys:
            entry = boxes.get(key) or {"boxes": [], "reviewed": False}
            if not entry.get("reviewed"):
                ocr = read_ocr(places, key)
                hand = [b for b in entry.get("boxes", []) if b.get("why") != "auto"]
                new = hand + (match_page(ocr, names) if ocr and (all_pages or key in edges) else [])
                report["changed"] += new != entry.get("boxes")
                entry["boxes"] = new
            entry["reviewed"] = bool(entry.get("reviewed"))
            entry["flags"] = (["boxes"] if entry["boxes"] else []) + (["edge"] if key in edges else [])
            if key not in edges and not all_pages:
                signals = middle_signals(read_ocr(places, key), names)
                entry["flags"] += signals
                report["middle_flagged"] += bool(signals)
            boxes[key] = entry
            report["with_boxes"] += bool(entry["boxes"])
            report["boxes"] += len(entry["boxes"])
            report["flagged"] += bool(entry["flags"])
        save_boxes(places, boxes)
    return report


# ------------------------------------------------------------------- apply


def burn(original: Path, boxes: list[dict]) -> Image.Image:
    with Image.open(original) as source:
        image = source.convert("RGB")
    draw = ImageDraw.Draw(image)
    width, height = image.size
    for b in boxes:
        draw.rectangle(
            (round(b["x"] * width), round(b["y"] * height),
             round((b["x"] + b["w"]) * width), round((b["y"] + b["h"]) * height)),
            fill="black",
        )
    # A new image from the pixels alone, as the app makes its own copies.
    clean = Image.new("RGB", image.size)
    clean.paste(image)
    return clean


def _write_jpeg(image: Image.Image, target: Path) -> None:
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".scrub-", suffix=".jpg")
    os.close(fd)
    image.save(tmp, "JPEG", quality=85)
    os.chmod(tmp, 0o600)
    os.replace(tmp, target)


def signature(boxes: list[dict]) -> str:
    return hashlib.sha1(json.dumps([[b["x"], b["y"], b["w"], b["h"]] for b in boxes]).encode()).hexdigest()[:16]


def apply(places: Places, boxes: dict, dry_run: bool = False) -> dict:
    """Make each live page in `boxes` what its boxes say, from its original:
    covered where it has boxes, the original where it has none (so removing
    a box and applying again uncovers it). Same name, same size, same
    thumbnail size. A page already live as its boxes say is left alone; the
    entry records what was put live, so the caller saves `boxes`."""
    report = {"covered": 0, "as_handed_in": 0, "unchanged": 0, "missing_original": []}
    for key, entry in sorted(boxes.items()):
        original = places.original(key)
        if not original.exists():
            report["missing_original"].append(key)
            continue
        live, thumb_original, thumb_live = places.live(key), places.original(key, True), places.live(key, True)
        sig = signature(entry.get("boxes", []))
        if entry.get("applied") == sig and live.exists():
            report["unchanged"] += 1
            continue
        report["covered" if entry.get("boxes") else "as_handed_in"] += 1
        if dry_run:
            continue
        if entry.get("boxes"):
            page = burn(original, entry["boxes"])
            _write_jpeg(page, live)
            if thumb_original.exists():
                with Image.open(thumb_original) as t:
                    size = t.size
                _write_jpeg(page.resize(size, Image.LANCZOS), thumb_live)
        else:
            for source, target in ((original, live), (thumb_original, thumb_live)):
                if source.exists() and (not target.exists() or target.read_bytes() != source.read_bytes()):
                    shutil.copyfile(source, target)
                    target.chmod(0o600)
        entry["applied"] = sig
    return report


def restore(places: Places) -> int:
    n = 0
    with boxes_locked(places):
        for original in places.originals.glob("*/*.jpg"):
            target = places.raw / original.parent.name / original.name
            if target.parent.is_dir():
                shutil.copyfile(original, target)
                target.chmod(0o600)
                n += 1
        boxes = load_boxes(places)
        for entry in boxes.values():
            entry.pop("applied", None)
        if boxes:
            save_boxes(places, boxes)
    return n


# -------------------------------------------------------------------- text
#
# A projects item's written parts are rows in item_text: links, readme, files,
# concepts. Links are hidden with the app's own flag (a hidden part is never
# put on a page; the export still has it). The rest are rewritten with every
# identifier as [NAME]. Each part's text as loaded is kept once, in the work
# folder, and every run masks from that, so a run again with a longer list or
# a keep-list replaces the last one. Jots and codes are other tables.

MASK = "[NAME]"
GITHUB_OWNER = re.compile(r"github\.com/([\w.-]+)", re.I)


def connect_db(data: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(data / "annotate.db", timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def text_rows(conn: sqlite3.Connection, dataset: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT t.item_id, t.part, t.text, t.hidden FROM item_text t JOIN item i ON i.id = t.item_id"
        " JOIN track k ON k.id = i.track_id JOIN dataset d ON d.id = k.dataset_id WHERE d.slug = ?"
        " ORDER BY t.item_id, t.part",
        (dataset,),
    ).fetchall()


def mask_text(text: str, names: Optional[Names], seen: Optional[dict] = None) -> tuple[str, int]:
    """The text with each identifier as [NAME], line by line so lines stay
    lines, and how many were masked. `seen` counts what was masked."""
    out, n = [], 0
    for line in text.split("\n"):
        spans = find_spans(line, names)
        n += len(spans)
        for a, b in reversed(spans):
            if seen is not None:
                seen[line[a:b]] = seen.get(line[a:b], 0) + 1
            line = line[:a] + MASK + line[b:]
        out.append(line)
    return "\n".join(out), n


def mask_links(text: str, names: Optional[Names], seen: Optional[dict] = None) -> tuple[str, int]:
    """Links as stored, scrubbed: a GitHub link keeps its repository's name
    with the owner masked; any other link keeps only its site, since opening
    a document shows who owns it. Names anywhere are masked as in text."""
    out, n = [], 0
    for url in text.split():
        m = re.match(r"(https?://)?([^/\s]+)(/.*)?$", url)
        if m and m[3] and m[3] != "/" and not re.fullmatch(r"(www\.)?github\.com", m[2], re.I):
            url, n = f"{m[1] or ''}{m[2]}/[LINK]", n + 1
        masked, k = mask_text(url, names, seen)
        out.append(masked)
        n += k
    return "\n".join(out), n


def scrub_text(places: Places, data: Path, dataset: str, names: Names, dry_run: bool) -> dict:
    originals_file = places.work / "text-originals.json"
    originals = json.loads(originals_file.read_text()) if originals_file.exists() else {}
    with closing(connect_db(data)) as conn:
        rows = text_rows(conn, dataset)
        for r in rows:  # first sight of a part: keep it as loaded
            originals.setdefault(f"{r['item_id']}/{r['part']}", r["text"])
        owners = {m.lower() for r in rows if r["part"] == "links" for m in GITHUB_OWNER.findall(originals[f"{r['item_id']}/links"])}
        names = names.with_handles(owners)
        report = {"links_hidden": 0, "parts_changed": 0, "names_masked": 0}
        updates, seen, to_hide = [], {}, []
        for r in rows:
            original = originals[f"{r['item_id']}/{r['part']}"]
            if r["part"] == "links":
                report["links_hidden"] += 1
                if not r["hidden"]:
                    to_hide.append((r["item_id"],))
                text, n = mask_links(original, names, seen)
            else:
                text, n = mask_text(original, names, seen)
            if n:
                report["parts_changed"] += 1
                report["names_masked"] += n
            if text != r["text"]:
                updates.append((text, len(text.split()), r["item_id"], r["part"]))
        # For the person running this, not for the terminal: what was taken
        # for a name, most often first, to find a word that is not one.
        report_file = places.work / "text-report.txt"
        _write_private(report_file, "".join(f"{c:5d}  {s}\n" for s, c in sorted(seen.items(), key=lambda x: (-x[1], x[0]))))
        report["report"] = str(report_file)
        if dry_run or not (updates or to_hide):
            return report
        _write_private(originals_file, json.dumps(originals))
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup, n = places.work / f"annotate-before-text-{stamp}.db", 1
        while backup.exists():
            backup, n = places.work / f"annotate-before-text-{stamp}~{n}.db", n + 1
        conn.execute("VACUUM INTO ?", (str(backup),))
        backup.chmod(0o600)
        report["backup"] = str(backup)
        conn.execute("BEGIN IMMEDIATE")
        conn.executemany("UPDATE item_text SET hidden = 1 WHERE item_id = ? AND part = 'links'", to_hide)
        conn.executemany("UPDATE item_text SET text = ?, n_words = ? WHERE item_id = ? AND part = ?", updates)
        conn.execute("COMMIT")
    return report


def restore_text(places: Places, data: Path, dataset: str) -> int:
    originals_file = places.work / "text-originals.json"
    if not originals_file.exists():
        return 0
    originals = json.loads(originals_file.read_text())
    with closing(connect_db(data)) as conn:
        rows = text_rows(conn, dataset)
        conn.execute("BEGIN IMMEDIATE")
        n = 0
        for r in rows:
            original = originals.get(f"{r['item_id']}/{r['part']}")
            if original is None:
                continue
            conn.execute(
                "UPDATE item_text SET text = ?, n_words = ?, hidden = 0 WHERE item_id = ? AND part = ?",
                (original, len(original.split()), r["item_id"], r["part"]),
            )
            n += 1
        conn.execute("COMMIT")
    return n


# ----------------------------------------------------------------- release
#
# A reload with add-projects.sh holds each new submission for a lead (the
# importer's --hold-for-scrub), so no coder sees a slide before it is scrubbed.
# Release lets in every held submission whose pages are all reviewed. The
# review page runs it on every save, and a run runs it at its end.

HELD_FOR_SCRUB = "Held until its slides are scrubbed: annotate.scrub review."


def release(places: Places, data: Path, dataset: str) -> dict:
    report = {"released": 0, "waiting": 0, "pages_to_review": 0}
    with closing(connect_db(data)) as conn:
        held = conn.execute(
            "SELECT i.id, i.token FROM item i JOIN item_state st ON st.item_id = i.id JOIN track k ON k.id = i.track_id"
            " JOIN dataset d ON d.id = k.dataset_id WHERE d.slug = ? AND st.status = 'pii_hold' AND st.note = ?",
            (dataset, HELD_FOR_SCRUB),
        ).fetchall()
    if not held:
        return report
    ready = []
    with boxes_locked(places):
        boxes = load_boxes(places)
        pages = places.pages()
        for item in held:
            keys = [k for k in pages if k.split("/")[0] == item["token"]]
            todo = [k for k in keys if not boxes.get(k, {}).get("reviewed")]
            if todo:
                report["waiting"] += 1
                report["pages_to_review"] += len(todo)
                continue
            if apply(places, {k: boxes[k] for k in keys})["missing_original"]:
                raise SystemExit(f"Pages of a held submission have no backed-up original. Run the pipeline again first.")
            ready.append(item["id"])
        save_boxes(places, boxes)
    with closing(connect_db(data)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.executemany(
            "UPDATE item_state SET status = 'cleared', note = '', rev = rev + 1, updated_by = 'scrub release',"
            " updated_at = ? WHERE item_id = ? AND status = 'pii_hold'",
            [(time.strftime("%Y-%m-%dT%H:%M:%S"), i) for i in ready],
        )
        conn.execute("COMMIT")
    report["released"] = len(ready)
    return report


# --------------------------------------------------------------------- run


class Status:
    """status.json and run.log: the step, how far, and counts. Never any
    text that was read or matched, so anyone may be shown it."""

    def __init__(self, places: Places):
        self.places = places
        self.state = {"state": "running", "pid": os.getpid(), "started": _now(), "steps": {}}
        self._written = 0.0
        self._t0 = time.time()

    def step(self, name: str, total: int = 0) -> None:
        self.state.update(step=name, done=0, total=total, eta_minutes=None)
        self._t0 = time.time()
        self.log(f"{name}: {total} to do" if total else name)
        self.write()

    def tick(self, n: int = 1) -> None:
        self.state["done"] += n
        done, total = self.state["done"], self.state["total"]
        if done and total:
            self.state["eta_minutes"] = round((time.time() - self._t0) / done * (total - done) / 60, 1)
        if done % 100 == 0 or done == total:
            self.log(f"  {done}/{total}")
        if time.time() - self._written > 2 or done == total:
            self.write()

    def result(self, name: str, report: dict) -> None:
        self.state["steps"][name] = {k: v for k, v in report.items() if not isinstance(v, (list, dict))}
        self.log(f"{name}: " + ", ".join(f"{k} {v}" for k, v in self.state["steps"][name].items()))
        self.write()

    def finish(self, state: str, error: str = "") -> None:
        self.state.update(state=state, finished=_now(), error=error)
        self.log(f"{state}{': ' + error if error else ''}")
        self.write()

    def write(self) -> None:
        self.state["updated"] = _now()
        _write_private(self.places.status_file, json.dumps(self.state, indent=1))
        self._written = time.time()

    def log(self, line: str) -> None:
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {line}"
        print(line, flush=True)
        _private(self.places.work)
        with open(self.places.log_file, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        self.places.log_file.chmod(0o600)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


@contextmanager
def run_lock(places: Places):
    _private(places.work)
    with open(places.work / "run.lock", "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("A scrub run is already going for this dataset. See: python -m annotate.scrub status")
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def run(places: Places, names_path: Optional[Path], keep_path: Optional[Path] = None, jobs: int = 6, threads: int = 2,
        ocr: bool = True, go_live: bool = True, text: bool = True, all_pages: bool = False) -> dict:
    """The whole pipeline. Safe to stop and run again at any point."""
    with run_lock(places):
        status = Status(places)
        try:
            status.step("check")
            if names_path is not None and (not names_path.is_file() or not names_path.read_text(encoding="utf-8").strip()):
                raise SystemExit(f"The names list is missing or empty: {names_path}")
            if ocr and names_path is None:
                raise SystemExit("A run needs the names list.")
            if keep_path is None and names_path is not None:
                keep_path = names_path.parent / "scrub-keep.txt"
            names = Names.load(names_path, read_keep(keep_path)) if names_path else Names()
            keys = places.pages()
            made = back_up(places, keys)
            missing = sum(1 for k in keys if not places.original(k).exists())
            if missing:
                raise SystemExit(f"{missing} pages have no backed-up original.")
            if shutil.disk_usage(places.work).free < 1 << 30:
                raise SystemExit("Less than 1 GB free beside the work folder.")
            status.result("check", {"pages": len(keys), "newly_backed_up": made, "keep_words": len(read_keep(keep_path))})

            if ocr:
                todo = [k for k in keys if read_ocr(places, k) is None]
                status.step("ocr", len(todo))

                def done(key: str, result: dict) -> None:
                    write_ocr(places, key, result)
                    status.tick()

                ocr_pages(places, todo, jobs, threads, done)
                status.result("ocr", {"read": len(todo), "from_cache": len(keys) - len(todo)})

            status.step("match", len(keys))
            status.result("match", match_all(places, names, keys, all_pages))

            if go_live:
                status.step("live")
                with boxes_locked(places):
                    boxes = load_boxes(places)
                    report = apply(places, boxes)
                    save_boxes(places, boxes)
                status.result("live", report)

            if text and places.has_db():
                status.step("text")
                status.result("text", scrub_text(places, places.data, places.dataset, names, dry_run=False))

            if places.has_db():
                status.result("release", release(places, places.data, places.dataset))
            status.finish("done")
            return status.state
        except BaseException as e:
            status.finish("stopped" if isinstance(e, KeyboardInterrupt) else "failed", str(e) or type(e).__name__)
            raise


def unit_name(places: Places) -> str:
    return f"scrub-{re.sub(r'[^A-Za-z0-9_-]', '-', places.dataset)}"


def start(places: Places, run_args: list[str]) -> None:
    """`run` as a user service: it outlives the terminal and the SSH session,
    at low priority so the site keeps its share of the machine."""
    unit = unit_name(places)
    if subprocess.run(["systemctl", "--user", "is-active", "--quiet", unit]).returncode == 0:
        raise SystemExit(f"A run is already going ({unit}). See: python -m annotate.scrub status")
    command = [
        "systemd-run", "--user", "--collect", "--quiet", f"--unit={unit}", "--nice=10", f"--working-directory={TOOL}",
        sys.executable, "-m", "annotate.scrub", "--data", str(places.data.resolve()), "--dataset", places.dataset,
        "--work", str(places.work.resolve()), "run", *run_args,
    ]
    subprocess.run(command, check=True)
    print(f"Started {unit}. It goes on if you log out.")
    print("  progress:  python -m annotate.scrub status")
    print(f"  stop:      systemctl --user stop {unit}   (a run again carries on where it stopped)")


def show_status(places: Places) -> None:
    if places.status_file.exists():
        s = json.loads(places.status_file.read_text())
        line = f"{s.get('state')}: {s.get('step')}"
        if s.get("state") == "running" and s.get("total"):
            line += f" {s['done']}/{s['total']}"
            if s.get("eta_minutes") is not None:
                line += f", about {s['eta_minutes']} min left"
        print(line + f"  (updated {s.get('updated')})")
        if s.get("error"):
            print(f"error: {s['error']}")
        for name, report in s.get("steps", {}).items():
            print(f"  {name:8} " + ", ".join(f"{k} {v}" for k, v in report.items()))
    else:
        print("No run yet.")
    boxes = load_boxes(places)
    if boxes:
        flagged = [e for e in boxes.values() if e.get("flags")]
        print(f"pages {len(boxes)}, with boxes {sum(1 for e in boxes.values() if e.get('boxes'))}, "
              f"flagged {len(flagged)}, reviewed {sum(1 for e in boxes.values() if e.get('reviewed'))}, "
              f"flagged left to review {sum(1 for e in flagged if not e.get('reviewed'))}")


# ------------------------------------------------------------------ review


REVIEW_PAGE = Path(__file__).resolve().parent / "scrub_review.html"


def _clean_boxes(raw) -> list[dict]:
    clean = []
    for b in raw if isinstance(raw, list) else []:
        x, y, w, h = (min(1.0, max(0.0, float(b[k]))) for k in "xywh")
        if w > 0 and h > 0:
            clean.append({"x": x, "y": y, "w": w, "h": h, "why": "auto" if b.get("why") == "auto" else "hand"})
    return clean


def review_handler(places: Places):
    """The review page's server. Every save is put live at once."""

    def after_save() -> dict:
        return release(places, places.data, places.dataset) if places.has_db() else {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal quiet
            pass

        def _send(self, code: int, body: bytes, kind: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/":
                return self._send(200, REVIEW_PAGE.read_bytes(), "text/html; charset=utf-8")
            if self.path == "/api/pages":
                pages = {k: {"boxes": e.get("boxes", []), "reviewed": bool(e.get("reviewed")), "flags": e.get("flags", [])}
                         for k, e in load_boxes(places).items()}
                return self._send(200, json.dumps(pages).encode())
            if self.path.startswith("/img/"):
                key = self.path[5:]
                if KEY.fullmatch(key) and key in load_boxes(places):
                    path = places.original(key)
                    if path.exists():
                        return self._send(200, path.read_bytes(), "image/jpeg")
            self._send(404, b"Not found", "text/plain")

        def do_POST(self):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            except ValueError:
                return self._send(400, b"Bad JSON", "text/plain")
            if self.path.startswith("/api/page/"):
                key = self.path[len("/api/page/"):]
                with boxes_locked(places):
                    boxes = load_boxes(places)
                    if not KEY.fullmatch(key) or key not in boxes:
                        return self._send(404, b"No such page", "text/plain")
                    entry = boxes[key]
                    entry["boxes"] = _clean_boxes(body.get("boxes"))
                    entry["reviewed"] = bool(body.get("reviewed"))
                    apply(places, {key: entry})
                    save_boxes(places, boxes)
                return self._send(200, json.dumps(after_save()).encode())
            if self.path == "/api/reviewed":
                keys = [k for k in body.get("keys", []) if isinstance(k, str) and KEY.fullmatch(k)]
                with boxes_locked(places):
                    boxes = load_boxes(places)
                    keys = [k for k in keys if k in boxes]
                    for k in keys:
                        boxes[k]["reviewed"] = True
                    apply(places, {k: boxes[k] for k in keys})
                    save_boxes(places, boxes)
                return self._send(200, json.dumps({"marked": len(keys), **after_save()}).encode())
            self._send(404, b"Not found", "text/plain")

    return Handler


# --------------------------------------------------------------------- CLI


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m annotate.scrub", description=__doc__.split("\n\n")[0])
    parser.add_argument("--data", type=Path, default=default_data(), help="the app's data folder (default %(default)s)")
    parser.add_argument("--dataset", default="projects-f26")
    parser.add_argument("--work", type=Path, help="where originals, the OCR cache and boxes.json are kept (default: beside the data folder)")
    sub = parser.add_subparsers(dest="command", required=True)

    def pipeline_options(p):
        p.add_argument("names", type=Path, nargs="?")
        p.add_argument("--keep", type=Path, help="words never to take for a name (default: scrub-keep.txt beside NAMES)")
        p.add_argument("--jobs", type=int, default=6, help="pages read at once, each in its own process (default %(default)s)")
        p.add_argument("--threads", type=int, default=2, help="cores each process may use (default %(default)s)")
        p.add_argument("--not-live", action="store_true", help="propose boxes but leave the live pages as they are")
        p.add_argument("--no-text", action="store_true", help="leave the links and README text as they are")
        p.add_argument("--all-pages", action="store_true", help="box matches on middle slides too, not only each submission's first and last")

    pipeline_options(sub.add_parser("run", help="the whole pipeline, here and now"))
    pipeline_options(sub.add_parser("start", help="the whole pipeline as a background service that outlives the terminal"))
    sub.add_parser("status", help="how far a run has got, and how much is left to review")
    p = sub.add_parser("propose", help="back up, OCR and propose boxes, without putting anything live")
    p.add_argument("names", type=Path, nargs="?")
    p.add_argument("--keep", type=Path)
    p.add_argument("--no-ocr", action="store_true", help="no OCR: every page starts with no boxes")
    p.add_argument("--jobs", type=int, default=6)
    p.add_argument("--threads", type=int, default=2)
    r = sub.add_parser("review", help="check the flagged pages in a browser; each save goes live")
    r.add_argument("--port", type=int, default=8765)
    a = sub.add_parser("apply", help="put the boxes live")
    a.add_argument("--dry-run", action="store_true")
    sub.add_parser("restore", help="put every original page back")
    sub.add_parser("release", help="let in held new submissions whose pages are all reviewed")
    t = sub.add_parser("text", help="hide links and mask names in the README, file list and other written parts")
    t.add_argument("names", type=Path, nargs="?")
    t.add_argument("--keep", type=Path, help="words never to take for a name (default: scrub-keep.txt beside NAMES)")
    t.add_argument("--dry-run", action="store_true")
    t.add_argument("--restore", action="store_true", help="put every written part back as loaded, links shown")
    args = parser.parse_args(argv)
    places = Places(args.data, args.dataset, args.work)

    if args.command in ("run", "start"):
        if not args.names:
            parser.error(f"{args.command} needs NAMES.txt")
        if args.command == "start":
            run_args = [str(args.names.resolve()), "--jobs", str(args.jobs), "--threads", str(args.threads)]
            run_args += (["--keep", str(args.keep.resolve())] if args.keep else [])
            run_args += (["--not-live"] if args.not_live else []) + (["--no-text"] if args.no_text else [])
            run_args += ["--all-pages"] if args.all_pages else []
            return start(places, run_args)
        run(places, args.names, args.keep, args.jobs, args.threads, go_live=not args.not_live, text=not args.no_text,
            all_pages=args.all_pages)

    elif args.command == "status":
        show_status(places)

    elif args.command == "propose":
        if not args.no_ocr and not args.names:
            parser.error("propose needs NAMES.txt, or --no-ocr")
        run(places, args.names, args.keep, args.jobs, args.threads, ocr=not args.no_ocr, go_live=False, text=False)

    elif args.command == "review":
        if not load_boxes(places):
            raise SystemExit("Nothing to review yet: run the pipeline first.")
        server = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), review_handler(places))
        print(f"Review at http://127.0.0.1:{args.port}/   (Ctrl-C to stop). Every save goes live.")
        print(f"From another machine: ssh -L {args.port}:127.0.0.1:{args.port} <this server>, then open that address.")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

    elif args.command == "apply":
        with boxes_locked(places):
            boxes = load_boxes(places)
            report = apply(places, boxes, args.dry_run)
            if not args.dry_run:
                save_boxes(places, boxes)
        missing = sorted(set(places.pages()) - set(boxes))
        verb = "Would cover" if args.dry_run else "Covered"
        print(f"{verb} {report['covered']} pages; {report['as_handed_in']} as handed in; {report['unchanged']} already live as they should be.")
        if missing:
            print(f"{len(missing)} pages have no entry yet (loaded since the last run). Run the pipeline again.")
        if report["missing_original"]:
            print(f"Skipped {len(report['missing_original'])} pages with no backed-up original.")

    elif args.command == "restore":
        print(f"Restored {restore(places)} files.")

    elif args.command == "release":
        report = release(places, args.data, args.dataset)
        print(f"Released {report['released']} submissions.")
        if report["waiting"]:
            print(f"{report['waiting']} still held: {report['pages_to_review']} of their pages are not marked reviewed.")

    elif args.command == "text":
        if args.restore:
            print(f"Restored {restore_text(places, args.data, args.dataset)} written parts.")
            return
        if not args.names:
            parser.error("text needs NAMES.txt")
        keep = read_keep(args.keep or args.names.parent / "scrub-keep.txt")
        report = scrub_text(places, args.data, args.dataset, Names.load(args.names, keep), args.dry_run)
        verb = "Would hide" if args.dry_run else "Hid"
        print(f"{verb} the links of {report['links_hidden']} items; "
              f"{report['names_masked']} names in {report['parts_changed']} written parts "
              f"{'would be ' if args.dry_run else ''}masked as {MASK}.")
        print(f"What was taken for a name, with counts: {report['report']} (read it yourself; add any word that is not a name to the keep file)")
        if "backup" in report:
            print(f"The database as it was: {report['backup']}")


if __name__ == "__main__":
    main(sys.argv[1:])
