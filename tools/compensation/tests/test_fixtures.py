"""Nothing real in the tests or the seed.

This tool's database links study participants to how they are reached, and
this repository is public. Every address written into a test or the seed
script has to be on a domain reserved for examples, so a real one pasted in
while debugging fails here instead of being committed.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
RESERVED = {"example.edu", "example.com"}


def test_every_address_in_tests_and_seed_is_made_up():
    files = [*sorted((ROOT / "tests").glob("*.py")), ROOT / "compensation" / "seed.py"]
    assert len(files) > 3
    real = [
        f"{path.name}: {found.group(0)}"
        for path in files
        for found in ADDRESS.finditer(path.read_text())
        if found.group(1).lower() not in RESERVED
    ]
    assert real == []
