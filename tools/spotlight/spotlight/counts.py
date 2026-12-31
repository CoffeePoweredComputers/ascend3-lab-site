"""How long a post is, the way each platform counts it.

static/count.js does the same sums in the browser while someone types. Keep
the two in step.
"""

from __future__ import annotations

import re

LIMITS = {"x": 280, "bluesky": 300, "linkedin": 3000}
URL_WEIGHT = 23  # X counts every link as 23, whatever its length

_URL = re.compile(r"https?://\S+")
_HASHTAG = re.compile(r"(?<!\w)#\w+")


def _x_weight(char: str) -> int:
    """X counts most Latin text as 1 and everything else, emoji included, as 2."""
    c = ord(char)
    return 1 if c <= 0x10FF or 0x2000 <= c <= 0x200D or 0x2010 <= c <= 0x201F or 0x2032 <= c <= 0x2037 else 2


def x_len(text: str) -> int:
    links = _URL.findall(text)
    return sum(_x_weight(c) for c in _URL.sub("", text)) + URL_WEIGHT * len(links)


def length(platform: str, text: str) -> int:
    return x_len(text) if platform == "x" else len(text)


def hashtags(text: str) -> int:
    return len(_HASHTAG.findall(text))


def problems(posts: dict) -> list[str]:
    """What in a set of drafts is over its platform's limit, in words the model
    can act on and a person can read."""
    out = []
    for i, post in enumerate(posts.get("x") or [], 1):
        n = x_len(post)
        if n > LIMITS["x"]:
            out.append(f"X post {i} is {n} characters; the limit is {LIMITS['x']}.")
    for platform, name in (("bluesky", "The Bluesky post"), ("linkedin", "The LinkedIn post")):
        n = len(posts.get(platform) or "")
        if n > LIMITS[platform]:
            out.append(f"{name} is {n} characters; the limit is {LIMITS[platform]}.")
    return out
