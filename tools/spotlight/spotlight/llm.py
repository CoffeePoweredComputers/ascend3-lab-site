"""One call to a chat model over an OpenAI-compatible endpoint: VT ARC's.

Set in the tool's environment (on the server, its secrets file):

    SPOTLIGHT_LLM_BASE_URL   https://llm-api.arc.vt.edu/api/v1
    SPOTLIGHT_LLM_API_KEY
    SPOTLIGHT_LLM_MODEL      default GLM-5.3-thinking-high
    SPOTLIGHT_LLM_TIMEOUT    seconds for one call, default 900

The reply is streamed. ARC's default models think before they answer, the
thinking counts against the reply's length, and a reply that is not streamed
is cut at 8,000 tokens there: a paper's fact sheet ran out of room before a
word of it was written. A streamed reply has no such limit.

With no base URL the tool works without a model: a fact sheet is typed by
hand and nothing is drafted. SPOTLIGHT_LLM_BASE_URL=mock is a stand-in for a
developer's machine and the tests that never leaves the process.

Nothing here logs a prompt or a reply. A prompt holds an unpublished paper.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

# Not plain GLM-5.3, which thinks at ARC's highest effort: on one 2-page paper
# it had not finished a fact sheet in 15 minutes, where this one took a minute.
DEFAULT_MODEL = "GLM-5.3-thinking-high"
MAX_TOKENS = 32000  # thinking and answer together; the longest paper taken plus this fits ARC's 128k context
RETRY_WAIT = 30.0   # seconds; what ARC asks for after a 429 or a 503

# How far a call has got, told to whoever is listening on this thread: the job
# runner sets `listener.tell` so the loading page can say more than "working".
# Stages: queued (sent, nothing back yet), thinking, writing; the count is the
# characters of reasoning or of answer so far.
listener = threading.local()


def tell(stage: str, count: int = 0) -> None:
    heard = getattr(listener, "tell", None)
    if heard:
        heard(stage, count)


# What the mock was asked, newest last, for tests to read.
SEEN: list[dict] = []


def mode() -> str:
    """'off', 'mock' or 'live'."""
    base = os.environ.get("SPOTLIGHT_LLM_BASE_URL", "").strip()
    return "off" if not base else "mock" if base == "mock" else "live"


def chat(system: str, user: str, kind: str = "", temperature: float = 0.2, max_tokens: int = MAX_TOKENS) -> str:
    """The model's reply as text. Raises RuntimeError with a message fit to
    show a person. One more try if the server is busy, failing or out of
    reach; the timeout covers both tries."""
    if mode() == "off":
        raise RuntimeError("No model is set up for this tool yet.")
    if mode() == "mock":
        SEEN.append({"kind": kind, "system": system, "user": user})
        return _mock(kind, user)
    base = os.environ["SPOTLIGHT_LLM_BASE_URL"].rstrip("/")
    body = json.dumps({
        "model": os.environ.get("SPOTLIGHT_LLM_MODEL", "").strip() or DEFAULT_MODEL,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
    }).encode()
    request = urllib.request.Request(
        f"{base}/chat/completions", data=body, method="POST",
        headers={
            "Content-Type": "application/json", "Accept": "text/event-stream",
            "Authorization": f"Bearer {os.environ.get('SPOTLIGHT_LLM_API_KEY', '')}",
        },
    )
    deadline = time.monotonic() + float(os.environ.get("SPOTLIGHT_LLM_TIMEOUT", "900"))
    for attempt in (1, 2):
        try:
            return _streamed(request, deadline)
        except urllib.error.HTTPError as error:
            busy = error.code == 429 or error.code >= 500
            if attempt == 1 and busy and deadline - time.monotonic() > RETRY_WAIT:
                time.sleep(RETRY_WAIT)
                continue
            raise RuntimeError(f"The model's server answered {error.code}.") from error
        except TimeoutError as error:
            raise RuntimeError("The model took too long to answer. Try again.") from error
        except OSError as error:
            if attempt == 1:
                continue
            raise RuntimeError("The model's server could not be reached.") from error
    raise RuntimeError("The model's server could not be reached.")


def _streamed(request: urllib.request.Request, deadline: float) -> str:
    """The answer in one streamed reply: the 'content' of each event, joined.
    A reasoning model's thinking arrives in events of its own and is passed
    over, as are the token counts."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError
    parts, finish, thought, written = [], None, 0, 0
    tell("queued")
    with urllib.request.urlopen(request, timeout=left) as response:
        for raw in response:
            if time.monotonic() > deadline:
                raise TimeoutError
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                event = json.loads(data)
                if event.get("error"):
                    raise RuntimeError("The model's server stopped part way through. Try again.")
                for choice in event.get("choices") or []:
                    delta = choice.get("delta") or {}
                    parts.append(delta.get("content") or "")
                    finish = choice.get("finish_reason") or finish
                    thought += len(delta.get("reasoning") or delta.get("reasoning_content") or "")
                    written += len(parts[-1])
                    if written:
                        tell("writing", written)
                    elif thought:
                        tell("thinking", thought)
            except (ValueError, AttributeError, TypeError) as error:
                raise RuntimeError("The model's reply was not in the expected shape.") from error
    if finish == "length":
        raise RuntimeError("The model ran out of room before finishing its reply.")
    if finish is None:
        raise RuntimeError("The model's reply was cut off. Try again.")
    return "".join(parts)


_THINKING = re.compile(r"<think>.*?</think>", re.S | re.I)


def json_of(text: str) -> dict:
    """The JSON object in a reply, whatever the model wrapped around it."""
    text = _THINKING.sub("", text or "")
    start, end = text.find("{"), text.rfind("}")
    try:
        value = json.loads(text[start:end + 1])
    except ValueError as error:
        raise RuntimeError("The model's reply was not readable.") from error
    if not isinstance(value, dict):
        raise RuntimeError("The model's reply was not readable.")
    return value


def _between(text: str, tag: str) -> str:
    found = re.search(rf"<{tag}>\n?(.*?)\n?</{tag}>", text, re.S)
    return found.group(1).strip() if found else ""


def _line(text: str, label: str) -> str:
    found = re.search(rf"^{re.escape(label)}: (.*)$", text, re.M)
    return found.group(1).strip() if found else ""


def _mock(kind: str, user: str) -> str:
    """Canned replies, built from what was asked so pages have something real
    to show: the quotes in a mock fact sheet are sentences of the paper, plus
    one that is not, so both marks appear."""
    title = _line(user, "Title") or "the paper"
    if kind == "facts":
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", " ".join((_between(user, "paper") or _between(user, "notes")).split())) if len(s.strip()) >= 40]
        results = [{"text": f"Result {i + 1}, in the mock model's words.", "quote": s[:300]} for i, s in enumerate(sentences[:2])]
        results.append({"text": "A result the mock model made up.", "quote": "This sentence was invented by the mock model and is not in the paper."})
        source = _between(user, "paper") or _between(user, "notes")
        notes = _between(user, "notes")
        if title == "the paper":
            title = (source.strip().splitlines() or ["A mock title"])[0][:120]
        return json.dumps({
            "details": {
                "title": title, "authors": "Mock Author, Second Mock", "venue": "Mock Venue 2027", "year": "2027", "paper_url": "not a link",
                "talk_date": "2027-03-18" if "talk" in notes.lower() else "", "talk_time": "14:30" if "talk" in notes.lower() else "",
                "talk_tz": "Europe/Amsterdam" if "talk" in notes.lower() else "", "talk_where": "Room 5" if "talk" in notes.lower() else "",
            },
            "finding": f"Mock finding for {title}.",
            "studied": "Mock: who and what was studied.",
            "method": "Mock: how it was studied.",
            "results": results,
            "matters": "Mock: why it matters.",
            "funder": "",
        })
    if kind == "news":
        return json.dumps({"title": f"Paper accepted: {title}"[:80], "description": f"Mock news item about {title}."})
    voice = _between(user, "voice")[:60]
    moment = "talk" if "presented today" in _between(user, "moment") else "accepted"
    return json.dumps({
        "x": [f"Mock {moment} post 1 about {title}. ({voice})"[:270], "Mock post 2: what we found."],
        "linkedin": f"Mock {moment} LinkedIn post about {title}.\n\n({voice})",
        "bluesky": f"Mock {moment} Bluesky post about {title}."[:290],
    })
