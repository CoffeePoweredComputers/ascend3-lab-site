"""Look a paper up by DOI or arXiv id, so nobody types a title.

The rules are the bib checker's (src/lib/bibcheck/verify.ts), on the server
because the tool's CSP forbids the browser from calling anyone else:

  - Crossref first. On a 404, ask doi.org which agency registered the prefix,
    and go to DataCite if it says so.
  - An arXiv id is DataCite's 10.48550/arXiv.<id>, without the version.
  - One retry on a 429. Any failure at all returns None, and the form is
    filled in by hand: a lookup never stands between a member and a log.

What a member pastes is only searched for a DOI or an arXiv id by pattern.
The tool never fetches a URL someone typed; it calls three fixed hosts.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Optional
from urllib.parse import quote

from reading import config

TIMEOUT_SECONDS = 6
RETRY_AFTER_CAP_SECONDS = 3

_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.I)
_ARXIV = re.compile(r"(?:arxiv\.org/(?:abs|pdf)/|arxiv:\s*)(\d{4}\.\d{4,5})(?:v\d+)?", re.I)
_ARXIV_BARE = re.compile(r"^(\d{4}\.\d{4,5})(?:v\d+)?$")
_ARXIV_DOI = re.compile(r"^10\.48550/arxiv\.(\d{4}\.\d{4,5})(?:v\d+)?$", re.I)


def clean_doi(text: str) -> str:
    """A DOI as it is stored: lower case, no resolver in front, or ''."""
    found = _DOI.search(text or "")
    return found.group(1).rstrip(".,;)]}").lower() if found else ""


def clean_arxiv(text: str) -> str:
    text = (text or "").strip()
    found = _ARXIV_BARE.match(text) or _ARXIV.search(text) or _ARXIV_DOI.match(clean_doi(text))
    return found.group(1) if found else ""


def identify(text: str) -> Optional[tuple[str, str]]:
    """('arxiv', id) or ('doi', doi) found in what was pasted, or None."""
    arxiv = clean_arxiv(text)
    if arxiv:
        return "arxiv", arxiv
    doi = clean_doi(text)
    return ("doi", doi) if doi else None


def _get(url: str) -> tuple[int, Optional[dict]]:
    """(status, body). Status 0 is anything that went wrong on the way."""
    request = urllib.request.Request(url, headers={"User-Agent": "reading-goals/1 (lab tool)", "Accept": "application/json"})
    for attempt in (0, 1):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            if err.code == 429 and attempt == 0:
                try:
                    wait = float(err.headers.get("Retry-After", "1"))
                except ValueError:
                    wait = 1.0
                time.sleep(min(max(wait, 0), RETRY_AFTER_CAP_SECONDS))
                continue
            return err.code, None
        except (OSError, ValueError):
            return 0, None
    return 429, None


def _names(people: list, given: str, family: str) -> str:
    out = []
    for p in people or []:
        if not isinstance(p, dict):
            continue
        name = " ".join(x for x in (p.get(given), p.get(family)) if x) or p.get("name") or ""
        if name:
            out.append(str(name))
    return ", ".join(out[:8]) + (" et al." if len(out) > 8 else "")


def _first(value) -> str:
    return str(value[0]) if isinstance(value, list) and value else ""


def _crossref(doi: str) -> tuple[int, Optional[dict]]:
    mailto = config.contact_email()
    status, body = _get(f"https://api.crossref.org/works/{quote(doi, safe='')}" + (f"?mailto={quote(mailto)}" if mailto else ""))
    message = (body or {}).get("message") if status == 200 else None
    if not isinstance(message, dict) or not _first(message.get("title")):
        return status, None
    try:
        year = int(message["issued"]["date-parts"][0][0])
    except (KeyError, IndexError, TypeError, ValueError):
        year = None
    return status, {
        "title": _first(message.get("title")),
        "authors": _names(message.get("author"), "given", "family"),
        "year": year,
        "venue": _first(message.get("container-title")),
        "meta_source": "crossref",
    }


def _datacite(doi: str) -> Optional[dict]:
    status, body = _get(f"https://api.datacite.org/dois/{quote(doi, safe='')}")
    try:
        attributes = body["data"]["attributes"] if status == 200 else None
        title = attributes["titles"][0]["title"]
    except (KeyError, IndexError, TypeError):
        return None
    year = attributes.get("publicationYear")
    container = attributes.get("container") or {}
    publisher = attributes.get("publisher")
    return {
        "title": str(title),
        "authors": _names(attributes.get("creators"), "givenName", "familyName"),
        "year": int(year) if str(year).isdigit() else None,
        "venue": str(container.get("title") or (publisher.get("name") if isinstance(publisher, dict) else publisher) or ""),
        "meta_source": "datacite",
    }


def lookup(text: str) -> Optional[dict]:
    """The paper's details, or None if nothing was recognised or found. Always
    carries the identifier that was recognised, so it is kept either way."""
    found = identify(text)
    if not found:
        return None
    kind, ident = found
    if kind == "arxiv":
        record = _datacite(f"10.48550/arXiv.{ident}")
        if record:
            record.update(arxiv_id=ident, doi="", url=f"https://arxiv.org/abs/{ident}", venue="arXiv")
        return record
    status, record = _crossref(ident)
    if record is None and status == 404:
        # Not Crossref's. Ask doi.org who, if anyone, registered the prefix.
        ra_status, ra = _get(f"https://doi.org/ra/{quote(ident.split('/')[0], safe='')}")
        agency = ra[0].get("RA") if ra_status == 200 and isinstance(ra, list) and ra and isinstance(ra[0], dict) else None
        if agency == "DataCite":
            record = _datacite(ident)
    if record:
        record.update(doi=ident, arxiv_id="", url=f"https://doi.org/{ident}")
    return record
