"""Nothing real in the tests or the seed.

This repository is public. Every address written into a test or the seed
script has to be on a domain reserved for examples, so a real one pasted in
while debugging fails here instead of being committed. Papers are invented
too: every DOI is under 10.5555, the prefix set aside for examples.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
RESERVED = {"example.edu", "example.com"}
DOI = re.compile(r"\b10\.\d{4,9}/")
# test_metadata.py is about telling one registry from another, so it names the
# arXiv prefix; it never names a real paper.
ALLOWED_DOI_PREFIXES = {"10.5555/", "10.48550/"}


def _files() -> list[Path]:
    return [*sorted((ROOT / "tests").glob("*.py")), ROOT / "reading" / "seed.py"]


def test_every_address_in_tests_and_seed_is_made_up():
    files = _files()
    assert len(files) > 3
    real = [
        f"{path.name}: {found.group(0)}"
        for path in files
        for found in ADDRESS.finditer(path.read_text())
        if found.group(1).lower() not in RESERVED
    ]
    assert real == []


def test_every_doi_in_tests_and_seed_is_under_the_example_prefix():
    real = [
        f"{path.name}: {found.group(0)}"
        for path in _files()
        if path.name != "test_fixtures.py"
        for found in DOI.finditer(path.read_text())
        if found.group(0) not in ALLOWED_DOI_PREFIXES
    ]
    assert real == []
