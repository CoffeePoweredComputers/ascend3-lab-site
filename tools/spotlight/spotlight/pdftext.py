"""The words of a PDF, read once and never kept.

A paper handed to this tool is usually accepted and not yet public. Its bytes
and its text live in memory for as long as one job runs: the text goes to the
model, the model's quotes are checked against it, and both are dropped. Nothing
here writes to disk.
"""

from __future__ import annotations

import io
import subprocess
import sys
import unicodedata

MAX_BYTES = 20 * 1024 * 1024
MAX_PAGES = 80
MAX_CHARS = 240_000   # about 60,000 tokens: a long paper, well inside the model's window
MIN_CHARS = 400       # less than this and there was nothing to read
READ_SECONDS = 90     # a paper takes a second or two; a file built to hang the parser is stopped here
READ_MEMORY = 400 * 1024 * 1024
MIN_QUOTE = 12        # letters and digits; a shorter "quote" would match by accident


class Unreadable(RuntimeError):
    """The file cannot be used. The message is fit to show a person."""


def extract(data: bytes) -> str:
    """The PDF's text. The parsing is done by a second process with a time
    limit and a memory limit, so a file built to hang or bloat the parser
    costs that process and not the tool. The file goes to it over a pipe and
    the text comes back over one; neither touches the disk."""
    if len(data) > MAX_BYTES:
        raise Unreadable("That PDF is over 20 MB.")
    if not data.lstrip()[:5].startswith(b"%PDF"):
        raise Unreadable("That file is not a PDF.")
    try:
        done = subprocess.run([sys.executable, "-m", "spotlight.pdftext"], input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=READ_SECONDS)
    except subprocess.TimeoutExpired:
        raise Unreadable("That PDF took too long to read. Fill the fact sheet in by hand instead.") from None
    if done.returncode == 3:
        raise Unreadable(done.stdout.decode("utf-8", "replace").strip()[:200])
    if done.returncode != 0:
        raise Unreadable("That PDF could not be read.")
    return done.stdout.decode("utf-8", "replace")


def _extract(data: bytes) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise Unreadable("That PDF is locked with a password.")
        parts, size = [], 0
        for number, page in enumerate(reader.pages):
            if number >= MAX_PAGES or size >= MAX_CHARS:
                break
            text = page.extract_text() or ""
            parts.append(text)
            size += len(text)
    except Unreadable:
        raise
    except Exception as error:  # noqa: BLE001 - pypdf raises many kinds; none is worth a traceback to a member
        raise Unreadable("That PDF could not be read.") from error
    text = "\n".join(parts).replace("\x00", "")[:MAX_CHARS].strip()
    if len(text) < MIN_CHARS:
        raise Unreadable("No text could be read from that PDF. It may be a scan. Fill the fact sheet in by hand instead.")
    return text


def squash(text: str) -> str:
    """Letters and digits only, lower case. A PDF's line breaks, hyphenation,
    ligatures and quote marks differ from a retyped sentence; its letters do not."""
    return "".join(c for c in unicodedata.normalize("NFKC", text or "").lower() if c.isalnum())


def found(quote: str, squashed_paper: str) -> bool:
    """Is this quote in the paper, word for word?"""
    q = squash(quote)
    return len(q) >= MIN_QUOTE and q in squashed_paper


if __name__ == "__main__":  # the second process: PDF on stdin, text on stdout
    import resource

    # Set here and not by the parent before exec: the parent has other threads
    # running, and code run between fork and exec there can deadlock.
    resource.setrlimit(resource.RLIMIT_AS, (READ_MEMORY, READ_MEMORY))
    try:
        sys.stdout.buffer.write(_extract(sys.stdin.buffer.read()).encode("utf-8"))
    except Unreadable as problem:
        sys.stdout.buffer.write(str(problem).encode("utf-8"))  # exit code 3: stdout is the reason, not the text
        sys.exit(3)
