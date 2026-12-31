"""The three things a model does here: read a paper into a fact sheet, write
one person's posts for one moment, and write the site's news item.

A model call can take minutes when ARC is busy, and a request holds the
database's write lock, so the call never happens inside one. The route records
the job as 'working', gathers what the model needs, and returns; the call runs
on a thread with no connection open; the result is written in one short
transaction. Pages show the job's state.

Each function here is called inside the request's transaction and returns the
thing to run once that transaction has committed.
"""

from __future__ import annotations

import re
import threading
from urllib.parse import urlsplit
from typing import Callable

from spotlight import clock, config, counts, db, llm, pdftext, prompts, repo
from spotlight.auth import User

# ARC is shared. Two calls at a time from this tool is plenty.
_slots = threading.BoundedSemaphore(2)


# How far each run under way has got, for the loading page. Held in memory:
# it is worth nothing once the process that was doing the work is gone.
PROGRESS: dict[tuple[int, str, str], dict] = {}


def progress(kit_id: int, kind: str, key: str) -> dict:
    return dict(PROGRESS.get((kit_id, kind, key)) or {"stage": "waiting", "count": 0})


def _launch(kit_id: int, kind: str, key: str, run: str, think: Callable[[], object], store: Callable[[object, object], str]) -> Callable[[], None]:
    def work() -> None:
        mine = (kit_id, kind, key)
        PROGRESS[mine] = {"stage": "waiting", "count": 0}  # for one of this tool's two places in line
        llm.listener.tell = lambda stage, count=0: PROGRESS.__setitem__(mine, {"stage": stage, "count": count})
        try:
            with _slots:
                result = think()
            with db.db() as conn:
                if repo.is_run(conn, kit_id, kind, key, run):  # else it was run again meanwhile, and that run's result stands
                    repo.finish_job(conn, kit_id, kind, key, run, "ready", store(conn, result))
        except Exception as error:  # noqa: BLE001 - whatever went wrong, the job must not stay 'working'
            shown = str(error) if isinstance(error, (RuntimeError, repo.Refused)) else "Something went wrong. Try again."
            with db.db() as conn:
                repo.finish_job(conn, kit_id, kind, key, run, "failed", shown)
        finally:
            llm.listener.tell = None
            PROGRESS.pop(mine, None)

    def start() -> None:
        if config.jobs_inline():  # tests
            work()
        else:
            threading.Thread(target=work, name=f"spotlight-{kind}", daemon=True).start()

    return start


def _untagged(text: str) -> str:
    """Text that cannot close the block it is fenced in, or open another."""
    while True:  # until none is left: taking one out can put another together
        cut = re.sub(r"<\s*/?\s*(paper|notes)\b[^>]*>", "", text, flags=re.I)
        if cut == text:
            return cut
        text = cut


def _day_is_in(date: str, notes: str) -> bool:
    """Did the person give this day? Its day of the month has to be a number
    in what they typed. "Next Thursday" does not pass, and is typed in by hand."""
    return bool(date) and bool(re.search(rf"(?<!\d)0?{int(date[8:10])}(?:st|nd|rd|th)?(?!\d)", notes))


LINK_HOSTS = ("doi.org", "arxiv.org", "dl.acm.org")
_LINK = re.compile(r"https://[^\s<>\"')\]]+")


def _link_is_from(link: str, paper: str, notes: str) -> bool:
    """A link the person typed, whole, or one the paper prints to a place
    papers live. Not any address a PDF happens to contain."""
    given = lambda text: {found.rstrip(".,;") for found in _LINK.findall(text)}  # noqa: E731
    host = re.sub(r"^www\.", "", urlsplit(link).hostname or "")
    return bool(link) and (link in given(notes) or (link in given(paper) and host in LINK_HOSTS))


def read_paper(conn, kit: dict, data: bytes, user: User, notes: str = "") -> Callable[[], None]:
    """Read a PDF, or a person's own description of the paper, or both, into
    the kit's fact sheet and into the paper details nobody has filled in. The
    bytes, the text and the description are held by this job alone and are
    gone when it ends."""
    notes = repo.text(notes, repo.NOTES)
    if not data and len(notes) < repo.MIN_NOTES:
        raise repo.Refused("Choose the paper's PDF, or describe the paper in a few sentences.")
    run = repo.start_job(conn, kit["id"], "facts", "", user.email)
    about = {"title": "" if kit["title"] == repo.UNTITLED else kit["title"], "venue": kit["venue"]}
    today = clock.now().date().isoformat()

    def think() -> tuple[dict, dict]:
        llm.tell("pdf")
        paper = pdftext.extract(data) if data else ""
        system, asked = prompts.facts(about, _untagged(paper), _untagged(notes), today)
        reply = llm.json_of(llm.chat(system, asked, kind="facts", temperature=0.1))
        # A quote is looked for in the paper; with no paper, in the description.
        details = repo.read_details(reply.get("details"))
        # Where a detail may come from is held to here, not left to the prompt:
        # a paper's text could try to talk the model into a talk or a link.
        if not _day_is_in(details["talk_date"], notes):  # a talk is only ever what the person said
            details.update(talk_date="", talk_time="", talk_tz="", talk_where="", talk_session="")
        if not _link_is_from(details["paper_url"], paper, notes):
            details["paper_url"] = ""
        return repo.read_sheet(reply, paper or notes), details

    def store(conn, read: tuple[dict, dict]) -> str:
        sheet, details = read
        repo.store_read_sheet(conn, kit["id"], sheet)
        filled = repo.fill_details(conn, kit["id"], details)
        quotes = [r for r in sheet["results"] if r["quote"]]
        found = sum(r["check"] == "found" for r in quotes)
        source = "the paper" if data else "your description"
        said = f"Read. {found} of {len(quotes)} quotes were found in {source}. Check the sheet and confirm it."
        return said + (" The paper details were filled in too: check them under Paper details." if filled else "")

    return _launch(kit["id"], "facts", "", run, think, store)


def _clean_posts(reply: dict) -> dict:
    thread = reply.get("x")
    thread = [thread] if isinstance(thread, str) else thread if isinstance(thread, list) else []
    posts = {
        "x": [p for p in (repo.text(t, 1200) for t in thread[:repo.MAX_THREAD] if isinstance(t, str)) if p],
        "linkedin": repo.text(reply.get("linkedin") if isinstance(reply.get("linkedin"), str) else "", 6000),
        "bluesky": repo.text(reply.get("bluesky") if isinstance(reply.get("bluesky"), str) else "", 1200),
    }
    if not (posts["x"] or posts["linkedin"] or posts["bluesky"]):
        raise RuntimeError("The model's reply had no posts in it. Try again.")
    return posts


def write_posts(conn, kit: dict, key: str, moment: str, instruction: str, user: User) -> Callable[[], None]:
    """Write one person's X thread, LinkedIn post and Bluesky post for one
    moment, from the confirmed fact sheet and that person's style."""
    if not kit["confirmed"]:
        raise repo.Refused("Confirm the fact sheet first. Posts are written from it.")
    if moment == "talk" and not kit["talk_date"]:
        raise repo.Refused("Add the talk's date to the kit first.")
    who = repo.voice(conn, kit, key)
    style, named, version = repo.style(conn, key), repo.people(conn, kit), kit["facts_version"]
    instruction = repo.line(instruction, 300)
    run = repo.start_job(conn, kit["id"], moment, key, user.email)

    def ask(fix: str = "") -> dict:
        system, asked = prompts.posts(kit, kit["sheet"], moment, who["name"], who["role"], style, named, instruction, fix)
        return _clean_posts(llm.json_of(llm.chat(system, asked, kind="posts", temperature=0.6)))

    def think() -> dict:
        posts = ask()
        over = counts.problems(posts)
        if over:  # once more, told what was too long; whatever comes back is shown with its count
            llm.tell("again")
            posts = ask(" ".join(over))
        return posts

    def store(conn, posts: dict) -> str:
        repo.store_written(conn, kit["id"], key, moment, posts, version)
        over = counts.problems(posts)
        return "Written. " + (" ".join(over) + " Shorten it before posting." if over else "Read every post before you copy it.")

    return _launch(kit["id"], moment, key, run, think, store)


def write_news(conn, kit: dict, user: User) -> Callable[[], None]:
    if not kit["confirmed"]:
        raise repo.Refused("Confirm the fact sheet first. The news item is written from it.")
    style, named, version = repo.style(conn, repo.LAB), repo.people(conn, kit), kit["facts_version"]
    run = repo.start_job(conn, kit["id"], "news", "", user.email)

    def think() -> dict:
        system, asked = prompts.news(kit, kit["sheet"], style, named)
        reply = llm.json_of(llm.chat(system, asked, kind="news", temperature=0.4))
        if not (isinstance(reply.get("title"), str) and isinstance(reply.get("description"), str) and reply["title"].strip()):
            raise RuntimeError("The model's reply had no news item in it. Try again.")
        return reply

    def store(conn, reply: dict) -> str:
        repo.store_news(conn, kit["id"], reply["title"], reply["description"], version)
        return "Written. Read it before you copy it."

    return _launch(kit["id"], "news", "", run, think, store)
