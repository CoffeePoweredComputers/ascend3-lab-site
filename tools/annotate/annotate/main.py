"""Routes. Every one starts by asking auth.require who is calling and whether
they are on the track's roster; the queries live in repo.py.

nginx strips /tools/annotate before proxying, so paths here start at "/" and
links are rendered with the prefix (the `root` template variable).
"""

from __future__ import annotations

import json
import random
import re
from contextlib import asynccontextmanager
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markdown_it import MarkdownIt
from markupsafe import Markup, escape

from annotate import agreement, assist, auth, config, db, export, images, llm, peaks, repo, rounds, stages, stats, studies


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    # A round study whose team was locked before this version is dealt now
    # (and on its first visit, for anything this misses).
    with db.db() as conn:
        for t in conn.execute("SELECT t.id, d.kind FROM track t JOIN dataset d ON d.id = t.dataset_id").fetchall():
            if getattr(studies.STUDIES.get(t["kind"]), "rounds", 0):
                rounds.deal(conn, t["id"])
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=config.APP_DIR / "static"), name="static")
# Production gets the site's fonts from the site itself, at /fonts on the same
# origin. A developer's machine has no site in front, so serve them from the repo.
_site_fonts = config.APP_DIR.parent.parent / "public" / "fonts"
if config.dev_user() and _site_fonts.is_dir():
    app.mount("/fonts", StaticFiles(directory=_site_fonts), name="fonts")
templates = Jinja2Templates(directory=config.APP_DIR / "templates")
# Briefs are files in this repository, so their markdown is trusted. Raw HTML
# in them is still off, and nothing a user types is ever rendered as markdown.
# The one other markdown is imported chat turns (chat_view below), with raw
# HTML and images off.
markdown = MarkdownIt("commonmark", {"html": False}).enable("table")
# People are shown to their team by the name part of their email.
templates.env.filters["who"] = lambda email: str(email).split("@")[0]
# map('extract', table): each key's value in a table, the key itself where it has none.
templates.env.filters["extract"] = lambda key, table: table.get(key, key)
templates.env.globals.update(passed=peaks.passed, ahead=peaks.ahead)


def task_prompt(kind: str, project: str) -> dict | None:
    """The prompt a submission answered, rendered in two pieces: `lead`, the
    problem and what was asked for, always shown at the top of a card, and
    `rest`, the examples and reflection questions, kept in a fold."""
    text = stages.prompt(kind, project)
    if not text:
        return None
    lead, cut, rest = text.partition("\n**Example")
    return {"lead": Markup(markdown.render(lead)), "rest": Markup(markdown.render(cut.lstrip("\n") + rest)) if cut else Markup("")}


templates.env.globals["task_prompt"] = task_prompt

# A chat's turns are markdown written by a model or pasted by a student. Raw
# HTML stays text, and images are not fetched: a picture in a chat would be a
# request to somebody else's server every time a card is opened.
chat_markdown = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")

# Math in a model's reply: $$...$$ and \[...\] are display math, \(...\) and
# $...$ inline. There is no TeX engine here (no script, nothing fetched): the
# source is shown with its delimiters removed and common commands turned into
# Unicode, sup and sub. Everything taken from the text is escaped; the only
# markup is our own tags. Code spans and code blocks are parsed before these
# rules ever see them, so math in code stays as written. An inline $...$ must
# not have a space just inside either dollar, nor a digit right after the
# closing one, so "$5 and $10" stays text.
_TEX_SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ",
    "eta": "η", "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν",
    "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ",
    "chi": "χ", "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ",
    "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "times": "×", "cdot": "·", "div": "÷", "pm": "±", "mp": "∓", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥",
    "ne": "≠", "neq": "≠", "approx": "≈", "equiv": "≡", "sim": "∼", "propto": "∝", "infty": "∞", "sum": "∑",
    "prod": "∏", "int": "∫", "partial": "∂", "nabla": "∇", "to": "→", "rightarrow": "→", "leftarrow": "←",
    "gets": "←", "Rightarrow": "⇒", "Leftarrow": "⇐", "leftrightarrow": "↔", "Leftrightarrow": "⇔",
    "implies": "⟹", "iff": "⟺", "mapsto": "↦", "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆",
    "supset": "⊃", "cup": "∪", "cap": "∩", "emptyset": "∅", "varnothing": "∅", "forall": "∀", "exists": "∃",
    "neg": "¬", "land": "∧", "wedge": "∧", "lor": "∨", "vee": "∨", "oplus": "⊕", "circ": "∘", "ldots": "…",
    "dots": "…", "cdots": "⋯", "lfloor": "⌊", "rfloor": "⌋", "lceil": "⌈", "rceil": "⌉", "langle": "⟨",
    "rangle": "⟩", "mid": "∣", "prime": "′", "ell": "ℓ", "degree": "°", "lt": "<", "gt": ">",
    ",": " ", ";": " ", ":": " ", " ": " ", "quad": " ", "qquad": "  ", "!": "", "left": "", "right": "",
    "displaystyle": "", "limits": "",
}
_TEX_WORDS = {"log", "ln", "exp", "sin", "cos", "tan", "max", "min", "lim", "det", "gcd", "mod", "arg", "sup", "inf"}
_TEX_ARG = {"text", "textbf", "textit", "mathrm", "mathbf", "mathit", "mathsf", "mathtt", "operatorname", "boldsymbol", "mathcal"}
_TEX_BB = {"R": "ℝ", "N": "ℕ", "Z": "ℤ", "Q": "ℚ", "C": "ℂ"}


def _tex_arg(s: str, i: int) -> tuple[str, int]:
    """One argument at s[i:]: a {group}'s inside, a \\command, or a character."""
    while i < len(s) and s[i] == " ":
        i += 1
    if i >= len(s):
        return "", i
    if s[i] == "{":
        depth, j = 0, i
        while j < len(s):
            if s[j] == "\\":
                j += 2
                continue
            depth += {"{": 1, "}": -1}.get(s[j], 0)
            if depth == 0:
                return s[i + 1 : j], j + 1
            j += 1
        return s[i + 1 :], len(s)
    if s[i] == "\\" and i + 1 < len(s):
        m = re.match(r"\\([A-Za-z]+|.)", s[i:], re.S)
        return m.group(0), i + len(m.group(0))
    return s[i], i + 1


def _tex_wrap(arg: str) -> str:
    """A fraction's or root's argument, bracketed when it is more than one thing."""
    out = _tex(arg)
    return out if len(re.sub(r"\s", "", arg)) <= 1 or re.fullmatch(r"\s*\\[A-Za-z]+\s*", arg) else f"({out})"


def _tex(s: str) -> str:
    """TeX source as escaped HTML, legible without a TeX engine."""
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            m = re.match(r"\\([A-Za-z]+|.)", s[i:], re.S)
            name, i = m.group(1), i + len(m.group(0))
            if name in _TEX_SYMBOLS:
                out.append(escape(_TEX_SYMBOLS[name]))
            elif name in _TEX_WORDS:
                out.append(name)
            elif name in _TEX_ARG:
                arg, i = _tex_arg(s, i)
                out.append(escape(arg) if name.startswith("text") else _tex(arg))
            elif name == "mathbb":
                arg, i = _tex_arg(s, i)
                out.append(escape(_TEX_BB.get(arg.strip(), arg)))
            elif name in ("frac", "dfrac", "tfrac"):
                top, i = _tex_arg(s, i)
                bottom, i = _tex_arg(s, i)
                out.append(f"{_tex_wrap(top)}/{_tex_wrap(bottom)}")
            elif name == "sqrt":
                arg, i = _tex_arg(s, i)
                out.append("√" + _tex_wrap(arg))
            elif name in ("begin", "end"):
                _, i = _tex_arg(s, i)
            elif name == "\\":
                out.append("<br>")
            elif not name.isalpha():
                out.append(escape(name))  # \{ \} \$ \% \& \_ \#
            else:
                out.append(escape("\\" + name))
        elif c in "^_":
            arg, i = _tex_arg(s, i + 1)
            tag = "sup" if c == "^" else "sub"
            out.append(f"<{tag}>{_tex(arg)}</{tag}>")
        elif c == "{":
            arg, i = _tex_arg(s, i)
            out.append(_tex(arg))
        elif c == "&":
            out.append(" ")
            i += 1
        else:
            out.append(escape(c))
            i += 1
    return "".join(out)


def _math_html(source: str, display: bool, tag: str) -> str:
    kind = "display" if display else "inline"
    return f'<{tag} class="math math--{kind}" title="{escape(source.strip())}">{_tex(source.strip())}</{tag}>'


def _looks_like_math(tex: str) -> bool:
    return not re.search(r"['\"`]|(?:^|\s)--?[a-zA-Z]|\|\s*\w|[;&]\s*$", tex)


def _math_inline(state, silent: bool) -> bool:
    s, pos, end = state.src, state.pos, state.posMax
    if s.startswith(("\\(", "\\["), pos):
        close = "\\)" if s[pos + 1] == "(" else "\\]"
        stop = s.find(close, pos + 2, end)
        start, after = pos + 2, stop + 2
    elif s.startswith("$$", pos):
        close = "$$"
        stop = s.find(close, pos + 2, end)
        start, after = pos + 2, stop + 2
    elif s.startswith("$", pos):
        close, start, stop = "$", pos + 1, -1
        if start < end and not s[start].isspace():
            j = start
            while (j := s.find("$", j, end)) != -1:
                if j > start and not s[j - 1].isspace() and s[j - 1] != "\\" and not (j + 1 < end and s[j + 1].isdigit()):
                    stop = j
                    break
                j += 1
        after = stop + 1
    else:
        return False
    if stop == -1 or not s[start:stop].strip():
        return False
    # Shell commands escape brackets too: find . \( -name 'a' -o -name 'b' \).
    # Quotes or a command-line flag mean it is not math.
    if not _looks_like_math(s[start:stop]):
        return False
    if not silent:
        token = state.push("math_inline", "span", 0)
        token.content, token.info = s[start:stop], "inline" if close == "$" or close == "\\)" else "display"
    state.pos = after
    return True


def _math_block(state, startLine: int, endLine: int, silent: bool) -> bool:
    """A $$ or \\[ at the start of a line, closed at the end of the same line or a later one."""
    if state.sCount[startLine] - state.blkIndent >= 4:
        return False
    begin = state.bMarks[startLine] + state.tShift[startLine]
    first = state.src[begin : state.eMarks[startLine]]
    if not first.startswith(("$$", "\\[")):
        return False
    close = "$$" if first[0] == "$" else "\\]"
    first = first[2:]
    for line in range(startLine, endLine):
        text = first if line == startLine else state.src[state.bMarks[line] + state.tShift[line] : state.eMarks[line]]
        at = text.find(close)
        if at != -1:
            if text[at + len(close) :].strip():
                return False  # more text after it on the line: inline math in a paragraph
            break
        if line > startLine and state.isEmpty(line):
            return False
    else:
        return False
    body = state.getLines(startLine, line + 1, state.sCount[startLine], False).strip()[2:]
    body = body[: body.find(close)]
    if not body.strip():
        return False
    if silent:
        return True
    token = state.push("math_block", "div", 0)
    token.content, token.map = body, [startLine, line + 1]
    state.line = line + 1
    return True


chat_markdown.inline.ruler.before("escape", "math_inline", _math_inline)
chat_markdown.block.ruler.before("fence", "math_block", _math_block, {"alt": ["paragraph", "reference", "blockquote", "list"]})
chat_markdown.add_render_rule("math_inline", lambda self, tokens, idx, options, env: _math_html(tokens[idx].content, tokens[idx].info == "display", "span"))
chat_markdown.add_render_rule("math_block", lambda self, tokens, idx, options, env: _math_html(tokens[idx].content, True, "div") + "\n")


def chat_view(text: str) -> list[dict]:
    """The "chats" part of a genai item (a JSON list of conversations, see
    import_genai.py), with each turn's markdown rendered for the page."""
    try:
        chats = json.loads(text or "[]")
    except ValueError:
        return []
    for chat in chats:
        turns = chat.get("turns", [])
        for n, turn in enumerate(turns):
            turn["html"] = Markup(chat_markdown.render(str(turn.get("text", ""))))
            # How many assistant turns run on from here, on the first of a run:
            # with only the student's turns shown, a run is one line.
            if turn.get("role") != "user" and (n == 0 or turns[n - 1].get("role") != turn.get("role")):
                turn["run"] = next((k for k, t in enumerate(turns[n:]) if t.get("role") != turn.get("role")), len(turns) - n)
    return chats


templates.env.globals["chat_view"] = chat_view


def page(request: Request, name: str, status_code: int = 200, **context) -> Response:
    """Render a template. On a track's pages this also builds the sidebar (the
    stages, with progress) and, for the stage named by `at`, its guide."""
    context.update(root=config.ROOT_PATH, dev=config.dev_user(), band=stats.band)
    track, user = context.get("track"), context.get("user")
    if track and user:
        context["study"] = study = studies.get(track["dataset_kind"])
        if any(n in study.no_stages and key == context.get("at") for n, _, _, key, _ in stages.STAGES):
            raise HTTPException(404, "This study does not have that stage.")
        with db.db() as conn:
            context["nav"] = stage_rows(conn, track, user)
            mates = team_positions(conn, track, user.email)
            if context.get("me"):
                context["climb"] = repo.trail_stats(conn, track["id"], context["me"])
                # A card on screen can be marked by its reader (Quote), for themselves alone.
                item = context.get("item")
                if item and context["me"]["id"] and isinstance(item, dict) and item.get("track_id") == track["id"]:
                    context["quote_item"] = item
                    context["my_quotes"] = repo.my_quotes(conn, context["me"]["id"], item["id"])
                if context["me"]["role"] == "lead":
                    context["flagged"] = repo.triage_counts(conn, track["id"])["pii_hold"]
        context["trail"] = trail(context["nav"], f"trail-{track['id']}", mates)
        stage = next((s for s in context["nav"] if s["key"] == context.get("at")), None)
        context["stage"] = stage
        if stage:
            context["guide"] = Markup(markdown.render(stages.brief(stage["n"], track["dataset_kind"])))
            # The waypoints either side, skipping ones this person cannot open.
            lead = context.get("me") and context["me"]["role"] == "lead"
            walk = [s for s in context["nav"] if s is stage or s["key"] != "export" or lead]
            here = walk.index(stage)
            context["stage_prev"] = walk[here - 1] if here else None
            context["stage_next"] = walk[here + 1] if here + 1 < len(walk) else None
    return templates.TemplateResponse(request, name, context, status_code=status_code)


def go(path: str, error: str = "", ok: str = "") -> RedirectResponse:
    path, _, fragment = path.partition("#")
    url = config.ROOT_PATH + path
    if error or ok:
        url += ("&" if "?" in url else "?") + ("error=" + quote(error) if error else "ok=" + quote(ok))
    return RedirectResponse(url + ("#" + fragment if fragment else ""), status_code=303)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    # The gate's cookie is SameSite=Lax, and every *.vt.edu host counts as the
    # same site. Browsers say where a request came from; a form posted from
    # any other origin is refused.
    if request.method not in ("GET", "HEAD") and request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        return PlainTextResponse("Cross-site request refused.", status_code=403)
    response = await call_next(request)
    # The tool shares an origin with the wiki and every other lab tool, so a
    # script injected here would run with the member's session. No inline
    # script or style is allowed at all.
    response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    # Pages are never stored. Scripts and styles are checked with the server
    # each time, so a new version of the tool is not mixed with old ones.
    response.headers["Cache-Control"] = "no-cache" if request.url.path.startswith("/static/") else "no-store"
    return response


@app.exception_handler(HTTPException)
async def refused_page(request: Request, exc: HTTPException):
    return page(request, "refused.html", status_code=exc.status_code, message=exc.detail)


@app.exception_handler(repo.Refused)
async def refused_action(request: Request, exc: repo.Refused):
    """A rule said no to a form. Send them back where they were, with the reason.
    The transaction has already rolled back."""
    back = urlsplit(request.headers.get("referer", "")).path
    prefix = config.ROOT_PATH + "/"
    path = back[len(config.ROOT_PATH):] if back.startswith(prefix) and not back.startswith("//") else "/"
    return go(path, error=str(exc))


TRAIL_WIDTH, TRAIL_ROW = 240, 62


def _cubic(p0, c0, c1, p1, t):
    u = 1 - t
    return tuple(u * u * u * a + 3 * u * u * t * b + 3 * u * t * t * c + t * t * t * d for a, b, c, d in zip(p0, c0, c1, p1))


def passing(conn, track_id: int, me, before: int) -> str:
    """" · past Mount Fuji" when the work just saved climbed past a landmark."""
    peak = peaks.crossed(before, repo.feet(conn, track_id, me["id"], me["email"]))
    if not peak:
        return ""
    return f" · past {peak.name}" + (f" on {peak.where}" if peak.where else "")


def gain(rows: list[dict]) -> float:
    """How far along the trail a person is: every finished stage, plus how
    far into the one the team is on."""
    here = next((s for s in rows if not s["done"]), rows[-1])
    return min(here["no"] + here["part"], len(rows) - 1)


def team_positions(conn, track, me_email: str) -> list[dict]:
    """Where everyone else on the team is, for the trail. A number each, no
    more: what they have done, never what they wrote."""
    out = []
    for n, r in enumerate(repo.roster(conn, track["id"], active_only=True)):
        if r["email"] == me_email:
            continue
        out.append({"who": r["email"].split("@")[0], "n": n % 6, "gain": gain(stage_rows(conn, track, auth.User(r["email"], "")))})
    return out


def trail(rows: list[dict], seed: str, mates: list[dict] = ()) -> dict:
    """The sidebar's trail, drawn the way the main site draws its own
    (Navigation.astro): waypoints alternate sides at a random distance from the
    edge, and the path between them wanders through two drift points instead
    of running straight. Seeded by the study, so it has its own shape and
    keeps it from one page to the next. Trailhead at the bottom, summit on top.
    """
    rng = random.Random(seed)
    height = TRAIL_ROW * len(rows) + 12
    for s in rows:
        s["x"] = rng.randint(24, 86) if s["no"] % 2 == 0 else rng.randint(154, 216)
        s["y"] = height - 34 - s["no"] * TRAIL_ROW

    path = f"M {rows[0]['x']} {rows[0]['y']}"
    reach = [0.0]  # path length from the trailhead to each waypoint
    for a, b in zip(rows, rows[1:]):
        stops = [(a["x"], a["y"])]
        for k in (1, 2):
            x = a["x"] + (b["x"] - a["x"]) * k / 3 + rng.uniform(-38, 38)
            stops.append((min(max(x, 14), TRAIL_WIDTH - 14), a["y"] + (b["y"] - a["y"]) * k / 3))
        stops.append((b["x"], b["y"]))
        length = 0.0
        for p0, p1 in zip(stops, stops[1:]):
            # Control points share their end's x, so the line always leaves and
            # arrives vertically: it bends, it never kinks.
            mid = (p0[1] + p1[1]) / 2
            jitter = rng.uniform(-0.12, 0.12) * (p1[1] - p0[1])
            c0, c1 = (p0[0], mid + jitter), (p1[0], mid - jitter)
            path += f" C {c0[0]:.1f} {c0[1]:.1f}, {c1[0]:.1f} {c1[1]:.1f}, {p1[0]:.1f} {p1[1]:.1f}"
            samples = [_cubic(p0, c0, c1, p1, i / 24) for i in range(25)]
            length += sum(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 for (x0, y0), (x1, y1) in zip(samples, samples[1:]))
        reach.append(reach[-1] + length)

    def along(how_far: float) -> float:
        whole, part = int(how_far), how_far - int(how_far)
        return reach[whole] + part * (reach[min(whole + 1, len(reach) - 1)] - reach[whole])

    here = next((s for s in rows if not s["done"]), rows[-1])
    mine = gain(rows)
    return {
        "height": height, "path": path, "here": here["n"], "gain": round(mine, 3),
        "length": round(reach[-1], 1), "climbed": round(along(mine), 1),
        # Teammates, as a share of the path each, so the script can place them.
        "mates": [{**m, "at": round(along(m["gain"]) / reach[-1], 4)} for m in mates],
    }


# The dashboard's small mountain, one on each card: the lab logo's (the "A" in
# Navigation.astro and favicon.svg), as drawn there.
PEAK_D = ("M79.026 131.622h14.115a2.283 2.283 121.312 0 0 2.027-3.333L64.563 69.183a6.83 6.83 31.312 0 0-6.065-3.69"
          " 8.56 8.56 150.78 0 0-7.278 4.072L39.862 87.98A11.55 11.55 135.28 0 1 36 91.804l-.73.441a25.3 25.3 133.708 0 0-9.158 9.58"
          "l-14.433 26.561a2.254 2.254 59.14 0 0 1.99 3.33l22.426-.094h12.049z"
          "m-11.975-28.996-8.63-8.598a2.96 2.96 24.826 0 0-1.84-.852l-6.734-.56a1.616 1.616 62.067 0 1-1.274-2.403l8.98-15.95"
          "a1.498 1.498 1.582 0 1 2.648.073l9.932 20.17a.41.41 138.309 0 1-.59.526l-2.639-1.703a.59.59 144.689 0 0-.893.633"
          "l1.95 8.154a.542.542 150.72 0 1-.91.51")
# Its two slopes as (y, x) corners in the logo's own units, top to bottom.
PEAK_LEFT = [(65.5, 58.5), (69.6, 51.2), (88.0, 39.9), (91.8, 36.0), (101.8, 26.1), (128.4, 11.7), (131.7, 11.7)]
PEAK_RIGHT = [(65.5, 58.5), (69.2, 64.6), (128.3, 95.2), (131.7, 95.2)]
PEAK_X0, PEAK_Y0, PEAK_SCALE, PEAK_PAD = 11.4, 65.5, 2.3, 4
PEAK_H = round(66.2 * PEAK_SCALE + 2 * PEAK_PAD)


def _edge(corners, y):
    """A slope's x at height y (both in pixels of the small drawing)."""
    ly = (y - PEAK_PAD) / PEAK_SCALE + PEAK_Y0
    for (y0, x0), (y1, x1) in zip(corners, corners[1:]):
        if ly <= y1:
            lx = x0 + (x1 - x0) * (max(ly, y0) - y0) / (y1 - y0)
            break
    else:
        lx = corners[-1][1]
    return (lx - PEAK_X0) * PEAK_SCALE + PEAK_PAD


def peak(rows, seed):
    """The sidebar's trail (see trail()), small and on the lab's mountain: the
    waypoints switch back between the two slopes and close in on the summit."""
    rng = random.Random(seed)
    n = len(rows)
    base, top = PEAK_H - PEAK_PAD - 11, PEAK_PAD + 10

    def band(y, m):
        """The room between the slopes at this height, m pixels in from each."""
        return _edge(PEAK_LEFT, y) + m, _edge(PEAK_RIGHT, y) - m

    pts = []
    for s in rows:
        y = base - s["no"] * (base - top) / (n - 1)
        lo, hi = band(y, 12)
        w = max(hi - lo, 0)
        if s["no"] == n - 1:
            x = (lo + hi) / 2                     # the summit
        elif s["no"] % 2 == 0:
            x = lo + rng.uniform(0, 0.28) * w     # same sides as the sidebar
        else:
            x = hi - rng.uniform(0, 0.28) * w
        pts.append((x, y))

    path = f"M {pts[0][0]:.1f} {pts[0][1]:.1f}"
    reach, samples_all = [0.0], [[pts[0]]]
    for a, b in zip(pts, pts[1:]):
        stops = [a]
        for k in (1, 2):
            y = a[1] + (b[1] - a[1]) * k / 3
            lo, hi = band(y, 6)
            x = a[0] + (b[0] - a[0]) * k / 3 + rng.uniform(-0.16, 0.16) * (hi - lo)
            stops.append((min(max(x, lo), hi), y))
        stops.append(b)
        length, seg = 0.0, []
        for p0, p1 in zip(stops, stops[1:]):
            mid = (p0[1] + p1[1]) / 2
            jitter = rng.uniform(-0.12, 0.12) * (p1[1] - p0[1])
            c0, c1 = (p0[0], mid + jitter), (p1[0], mid - jitter)
            path += f" C {c0[0]:.1f} {c0[1]:.1f}, {c1[0]:.1f} {c1[1]:.1f}, {p1[0]:.1f} {p1[1]:.1f}"
            sm = [_cubic(p0, c0, c1, p1, i / 12) for i in range(13)]
            length += sum(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 for (x0, y0), (x1, y1) in zip(sm, sm[1:]))
            seg += sm
        reach.append(reach[-1] + length)
        samples_all.append(seg)

    mine = gain(rows)
    whole, part = int(mine), mine - int(mine)
    climbed = reach[whole] + part * (reach[min(whole + 1, n - 1)] - reach[whole])
    # Where you are: walk the samples of the stretch you are on.
    you = pts[whole]
    if part and whole + 1 < n:
        want, seg = part * (reach[whole + 1] - reach[whole]), samples_all[whole + 1]
        for (x0, y0), (x1, y1) in zip(seg, seg[1:]):
            d = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
            if d >= want:
                you = (x0 + (x1 - x0) * want / d, y0 + (y1 - y0) * want / d) if d else (x0, y0)
                break
            want -= d
    # The ring marks where the team is: the first stage after the last one
    # finished. Someone who has not pressed Start yet still sees the team's
    # stage ringed, not the trailhead under stages already done.
    last = max((i for i, s in enumerate(rows) if s["done"]), default=-1)
    here = next((s for s in rows[last + 1:] if not s["done"]), rows[-1])
    marks = [{"x": round(x, 1), "y": round(y, 1), "label_x": round(_edge(PEAK_RIGHT, y) + 9, 1),
              "title": s["title"], "done": s["done"], "here": s is here and not s["done"], "locked": s["locked"]}
             for s, (x, y) in zip(rows, pts)]
    return {
        "height": PEAK_H, "width": round(max(m["label_x"] + 7.8 * len(m["title"]) for m in marks) + 2),
        "d": PEAK_D, "rock": f"translate({PEAK_PAD - PEAK_X0 * PEAK_SCALE:.2f} {PEAK_PAD - PEAK_Y0 * PEAK_SCALE:.2f}) scale({PEAK_SCALE})",
        "path": path, "length": round(reach[-1], 1), "climbed": round(climbed, 1),
        "you": (round(you[0], 1), round(you[1], 1)), "marks": marks, "base": base, "top": top,
    }


def hike_state(rows) -> str:
    """"done", "on" (under way) or "new" for one person on one study, read the
    way the dashboard's status line reads it."""
    here = next((s for s in rows if not s["done"]), None)
    if here is None:
        return "done"
    return "on" if here["n"] or here["part"] else "new"


MASSIF_WIDTH, MASSIF_STEP = 600, 5


def massif(studies: list[dict], seed: str) -> dict:
    """A series' drawing: one ridgeline per study, the first row at the back
    (top), the last at the front. Each ridge is solid green from the left as
    far as its share of stages done, dashed beyond, with a dot where an
    unfinished study has got to and a flag on a finished one's high point.
    Built only from each study's title and stage rows, so it fits any kind and
    any number of studies; the ridges close up as the count grows."""
    rng = random.Random(seed)
    n, width = len(studies), MASSIF_WIDTH
    gap = min(max(150 / n, 7), 26)
    amp = min(max(gap * 2.6, 18), 46)
    top = amp + 18
    height = round(top + (n - 1) * gap + 16)

    def line(points):
        return " ".join(f"{'L' if j else 'M'} {x:.1f} {y:.1f}" for j, (x, y) in enumerate(points))

    ridges, words = [], []
    for i, s in enumerate(studies):
        rows, title = s["stages"], s["track"]["dataset_title"]
        done = sum(1 for r in rows if r["done"])
        state = hike_state(rows)
        said = "finished" if state == "done" else f"{done} of {len(rows)} stages done" if state == "on" else "not started"
        words.append(f"{title}: {said}")
        y0 = top + i * gap
        # One main peak and two lesser ones, each a straight-sided tent (the
        # highest wins), plus a little seeded roughness.
        bumps = []
        for b in range(3):
            at, wide = (0.08 + rng.random() * 0.84) * width, (0.1 + rng.random() * 0.16) * width
            bumps.append((at, wide, 1.0 if b == 0 else 0.35 + rng.random() * 0.35))
        raw, rough = [], 0.0
        for x in range(0, width + 1, MASSIF_STEP):
            rough = rough * 0.5 + (rng.random() - 0.5) * 0.035
            v = max([0.04] + [tall * (1 - abs(x - at) / wide) for at, wide, tall in bumps])
            raw.append((x, v + rough))
        lo, hi = min(v for _, v in raw), max(v for _, v in raw)
        pts = [(x, y0 - amp * (v - lo) / (hi - lo)) for x, v in raw]
        cut = int(done / len(rows) * (len(pts) - 1) + 0.5)
        high = min(pts, key=lambda p: p[1])
        ridges.append({
            "state": state, "words": words[-1],
            "ground": f"{line(pts)} L {width} {height} L 0 {height} Z",
            "tint": f"{0.06 + 0.24 * (i / (n - 1) if n > 1 else 1):.3f}",
            "ahead": line(pts[cut:]) if cut < len(pts) - 1 else "",
            "gain": line(pts[:cut + 1]) if cut > 0 else "",
            "flag": f"M {high[0]:.1f} {high[1]:.1f} v -13 l 8 3.5 l -8 3.5" if state == "done" else "",
            "you": (round(max(pts[cut][0], 4), 1), round(pts[cut][1], 1)) if state == "on" else None,
        })
    states = [r["state"] for r in ridges]
    return {
        "width": width, "height": height, "ridges": ridges, "label": "; ".join(words),
        "counts": {state: states.count(state) for state in ("done", "on", "new")},
    }


def own_item(conn, track_id: int, token: str, role: str):
    item = repo.item_by_token(conn, token)
    if not item or item["track_id"] != track_id:
        raise HTTPException(404, "No such item on this track.")
    if not repo.can_view_item(item, role):
        raise HTTPException(403, "This item is held for a lead.")
    return item


def batch_context(conn, request: Request, batch_id: int, lead: bool = False):
    """(user, track, roster row, batch, submitted) where submitted is None for
    someone who is not a coder on the batch. Coders reach only their own batches."""
    batch = repo.batch(conn, batch_id)
    if not batch:
        raise HTTPException(404, "No such batch.")
    user, track, me = auth.require(conn, request, batch["track_id"], lead=lead)
    submitted = repo.has_submitted(conn, batch_id, me["id"])
    if submitted is None and me["role"] != "lead":
        raise HTTPException(403, "You are not a coder on this batch.")
    return user, track, me, batch, submitted


def stage_rows(conn, track, user) -> list[dict]:
    """The trail for one person: each stage with whether the team has finished
    it, whether it is still locked, and how far through it this person is."""
    tid = track["id"]
    me = conn.execute("SELECT id FROM roster WHERE track_id = ? AND email = ?", (tid, user.email)).fetchone()
    counts = repo.triage_counts(conn, tid, reading=True)
    started = repo.has_started(conn, track, user.email)
    marks = repo.stage_marks(conn, tid)
    published = repo.latest_published(conn, tid)
    irr_rounds = [b for b in repo.batches(conn, tid) if b["kind"] == "calibration"]
    deck = repo.starter(conn, tid)
    final = repo.production(conn, tid)
    study = studies.get(track["dataset_kind"])
    if study.rounds:
        rounds.deal(conn, tid)
        counts = repo.triage_counts(conn, tid, reading=True)
    photos = study.has_image
    titles = dict(study.stage_titles)
    team_stages = repo.team_stages(conn, tid)
    walk = stages.trail(study)  # the stages this kind of study goes through, in order
    order = [s[0] for s in walk]
    rows = []
    for n, _, title, key, path in walk:
        # `part` is how far through the stage this person is, 0 to 1. The
        # trail fills by it, so the path moves as the work is done. On the
        # round pathway `step` is where a round is (code, reconcile, revise)
        # and `tally` the count the dashboard shows for it.
        part, progress, step, tally = 0.0, "", "", None
        if key == "onboarding":
            part = 1.0 if started else 0.0
        elif key == "triage":
            # Photos are cleaned first, once each, by the team. Then everyone reads every card.
            cards = counts["cleared"] + counts["untriaged"]
            read = len(repo.seen_ids(conn, tid, me["id"])) if me else 0
            if counts["untriaged"]:
                part, progress = 0.5 * counts["cleared"] / cards, f"{counts['cleared']}/{cards} clean"
            else:
                share = read / cards if cards else 0
                part, progress = (0.5 + 0.5 * share if photos else share), f"{read}/{cards}"
                if study.rounds:
                    tally = (read, cards)
        elif key == "questions":
            asked = {r["roster_id"] for r in conn.execute("SELECT DISTINCT roster_id FROM memo WHERE track_id = ? AND kind = 'rq'", (tid,))}
            part = 1.0 if me and me["id"] in asked else 0.0
            progress = f"{len(asked)}/{len(repo.roster(conn, tid, active_only=True))}"
        elif key == "starter" and deck and me:
            mine = repo.my_assignments(conn, deck["id"], me["id"])
            coded = sum(1 for m in mine if m["done_at"])
            part = 1.0 if deck["status"] == "closed" else coded / len(mine) if mine else 0.0
            progress = f"{coded}/{len(mine)}" if mine else ""
        elif key == "codebook" and study.suggest:
            # The suggested codebook: asked for, then a draft, then v1.
            run = repo.job(conn, tid, "suggest")
            part = 1.0 if published else 0.6 if repo.draft(conn, tid) else 0.3 if run and run["status"] == "working" else 0.0
            progress = "v1" if published else ""
        elif key == "codebook" and study.rounds:
            meeting = rounds.meeting(conn, tid)
            cards = len(rounds.round_items(conn, tid, 1))
            settled = len(rounds.recorded(conn, meeting["id"])) if meeting else 0
            if meeting and meeting["status"] == "closed":
                part, progress = 1.0, f"v{meeting['version_n']}"
            else:
                part, progress = 0.9 * settled / cards if cards else 0.0, f"{settled}/{cards}" if meeting else ""
                tally = (settled, cards) if meeting else None
        elif stages.round_of(study, n):
            k = stages.round_of(study, n)
            step = rounds.step(conn, tid, k)
            deck = rounds.round_deck(conn, tid, k)
            if step == "code" and deck and me:
                mine = repo.my_assignments(conn, deck["id"], me["id"])
                done_cards = sum(1 for m in mine if m["done_at"])
                part = 0.4 * done_cards / len(mine) if mine else 0.0
                tally = (done_cards, len(mine)) if mine else None
            elif step == "reconcile":
                cards = rounds.splits(conn, deck)
                settled = sum(1 for c in cards if c["consensus"] is not None)
                part, tally = 0.4 + 0.4 * settled / len(cards), (settled, len(cards))
            elif step == "revise":
                part = 0.85
            progress = str(len(repo.batch_items(conn, deck["id"]))) if step == "done" else step if deck else ""
            step = "" if step == "done" else step
        elif key == "codebook":
            merged = repo.job(conn, tid, "merge")
            part = 1.0 if published else 0.6 if repo.draft(conn, tid) else 0.3 if merged and merged["status"] == "ready" else 0.0
            progress = f"v{published['n']}" if published else ""
        elif key == "calibration":
            part = 0.5 if any(b["status"] == "closed" for b in irr_rounds) else 0.25 if irr_rounds else 0.0
            progress = str(len(irr_rounds) or "")
        elif key == "production" and final and me:
            mine = repo.my_assignments(conn, final["id"], me["id"])
            coded = sum(1 for m in mine if m["done_at"])
            part = 1.0 if final["status"] == "closed" else coded / len(mine) if mine else 0.0
            progress = f"{coded}/{len(mine)}" if mine else ""
        elif key == "themes" and study.themes:
            n_themes = len(repo.themes(conn, tid))
            part = 1.0 if n_themes else 0.0
            progress = str(n_themes or "")
        elif key == "themes":
            # The counts are there once the final pass, or the last round, is finished.
            part = 1.0 if (stages.round_number(study, study.rounds) if study.rounds else 6) in marks else 0.0
        team = n in team_stages
        # Past the trailhead once you have started and the lead has locked the team.
        done = n in marks and (started or key != "onboarding")
        locked = n not in (0, 8) and not all(m in marks for m in team_stages if order.index(m) < order.index(n))
        rows.append({
            # `n` is the stage's number everywhere (URLs, stage_done). `no` is
            # where it comes on this study's trail, which differs from `n`
            # only when the study leaves stages out.
            "n": n, "no": len(rows), "title": titles.get(n, title), "key": key, "path": path, "done": done, "locked": locked,
            "progress": "locked" if locked else progress,
            "part": 1.0 if done else 0.0 if locked else part,
            # "auto" stages have nothing for the lead to finish. On the round
            # pathway the meeting and the rounds finish by publishing.
            "auto": not team or key == "onboarding" or (study.rounds and (n == 4 or n >= 9)),
            "step": "" if done or locked else step,
            "tally": None if done or locked else tally,
        })
    return rows


async def form_of(request: Request):
    return await request.form()


def chosen_codes(form, tree) -> dict[str, list[str]]:
    return {d["key"]: [str(v) for v in form.getlist("dim-" + d["key"])] for d in tree}


# ------------------------------------------------------------------- dashboard


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    """Browsers ask for this on every first page load; nothing to send."""
    return Response(status_code=204)


@app.get("/healthz", response_class=PlainTextResponse)
def healthz():
    return "ok"


@app.get("/")
def dashboard(request: Request):
    user = auth.current_user(request)
    db.maybe_backup()
    with db.db() as conn:
        tracks = repo.tracks_for(conn, user.email, user.admin)
        if not tracks:
            # An admin sees every study, so for them an empty list means none has been loaded.
            raise HTTPException(
                403,
                "No study has been loaded yet. Import a dataset on the server; the commands are in the tool's README."
                if user.admin else "You are not on the roster for any study here. Ask the project lead to add you.",
            )
        cards, series = [], {}
        for t in tracks:
            rows = stage_rows(conn, t, user)
            if t["dataset_series"]:
                # Studies of one series share a card, placed where its first study would be.
                if t["dataset_series"] not in series:
                    series[t["dataset_series"]] = {"series": t["dataset_series"], "studies": []}
                    cards.append(series[t["dataset_series"]])
                series[t["dataset_series"]]["studies"].append({"track": t, "stages": rows})
                continue
            cards.append({
                "track": t,
                "stages": rows,
                # The same seed as the sidebar's trail, so a study keeps its shape.
                "peak": peak(rows, f"trail-{t['id']}"),
                "climb": repo.trail_stats(conn, t["id"], {"id": t["roster_id"], "email": user.email}),
            })
        for group in series.values():
            group["studies"].sort(key=lambda s: natural_key(s["track"]["dataset_title"]))
            group["massif"] = massif(group["studies"], group["series"])
    return page(request, "dashboard.html", user=user, cards=cards, n_studies=len(tracks))


def natural_key(text: str) -> list:
    """Sort key that puts "Q8" before "Q11": digit runs compare as numbers."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part.lower()) for part in re.split(r"(\d+)", text)]


@app.get("/dev/as/{email}")
def dev_switch(email: str):
    """Developer machines only: pick who you are. Absent unless ANNOTATE_DEV_USER is set."""
    if not config.dev_user():
        raise HTTPException(404, "Not found.")
    response = go("/")
    response.set_cookie(auth.DEV_COOKIE, auth.normalize_email(email), httponly=True, samesite="lax")
    return response


# ---------------------------------------------------------------------- stages


def stage_of(track, n: int) -> tuple:
    """Stage n of this track's kind of study, or 404."""
    found = stages.find(studies.get(track["dataset_kind"]), n)
    if not found and 0 <= n < len(stages.STAGES):
        found = stages.STAGES[n]  # off this study's trail: its page says not found
    if not found:
        raise HTTPException(404, "No such stage.")
    return found


@app.get("/t/{tid}/stage/{n}")
def stage(request: Request, tid: int, n: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
    _, _, _, key, path = stage_of(track, n)
    if key != "onboarding":
        return go(f"/t/{tid}/{path}")
    intro, cards = stages.sections(stages.brief(n, track["dataset_kind"]))
    with db.db() as conn:
        people = repo.team_progress(conn, tid) if me["role"] == "lead" else []
        team_locked, started = repo.team_locked(conn, tid), repo.has_started(conn, track, user.email)
    return page(
        request, "onboarding.html", user=user, track=track, me=me, at=key, people=people, team_locked=team_locked, started=started,
        intro=Markup(markdown.render(intro)), cards=[(title, Markup(markdown.render(body))) for title, body in cards],
    )


@app.get("/t/{tid}/guide/{n}")
def guide(request: Request, tid: int, n: int):
    """A stage's guide, on a page of its own. Readable while the stage is locked."""
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
    if n == 0:
        raise HTTPException(404, "No such stage.")
    return page(request, "stage.html", user=user, track=track, me=me, at=stage_of(track, n)[3], guide_page=True)


@app.post("/t/{tid}/stage/{n}/done")
async def stage_done(request: Request, tid: int, n: int):
    form = await form_of(request)
    with db.db() as conn:
        user, track, _ = auth.require(conn, request, tid, lead=True)
        path = stage_of(track, n)[4]
        repo.set_stage_done(conn, tid, n, form.get("done") == "1", user.email)
    return go(f"/t/{tid}/{path}")


@app.post("/t/{tid}/start")
def start(request: Request, tid: int):
    """The one button on the onboarding page: off the trailhead, on to the first stage."""
    with db.db() as conn:
        user, track, _ = auth.require(conn, request, tid)
        repo.start(conn, track["dataset_id"], user.email)
        ready = repo.team_locked(conn, tid)
    return go(f"/t/{tid}/{stages.STAGES[1][4] if ready else 'stage/0'}")


# ---------------------------------------------------------------------- triage


@app.get("/t/{tid}/triage")
def triage_list(request: Request, tid: int, status: str = ""):
    """Your own pass through every card. A lead also has what was flagged and
    what is out."""
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        if me["role"] != "lead" or status not in ("pii_hold", "excluded"):
            status = ""
        items = repo.items_with_status(conn, tid, [status] if status else repo.PASS)
        if not status:
            items = [i for i in items if not i["coding_only"]]
        counts = repo.triage_counts(conn, tid, reading=True)
        # While any photo is uncleaned, that is the work. Reading comes after.
        to_clean = repo.next_uncleaned(conn, tid, me["id"])
        first = to_clean or repo.next_unseen(conn, tid, me["id"])
        seen = repo.seen_ids(conn, tid, me["id"])
        left = repo.cleaning_left(conn, tid)
        waiting = [(r["email"], left[r["id"]]) for r in repo.roster(conn, tid) if left.get(r["id"])]
    return page(
        request, "triage_list.html", user=user, track=track, me=me, at="triage",
        items=items, counts=counts, status=status, first=first, seen=seen,
        mine=left.get(me["id"], 0) + left.get(0, 0), to_clean=to_clean, waiting=waiting,
    )


def not_read_now(track, item) -> None:
    """On the round pathway only round 1's answers are read and jotted; a
    later round's are first seen in that round's blind deck. Not where the
    codes are suggested: there everything is read before any round."""
    study = studies.get(track["dataset_kind"])
    if item["round"] > 1 and item["status"] in repo.PASS and study.rounds and not study.suggest:
        raise HTTPException(404, f"That answer comes up in round {item['round']}.")


@app.get("/t/{tid}/triage/{token}")
def triage_item(request: Request, tid: int, token: str):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        item = own_item(conn, tid, token, me["role"])
        not_read_now(track, item)
        counts = repo.triage_counts(conn, tid, reading=True)
        jot = repo.my_jot(conn, me["id"], item["id"])
        part_jots = repo.my_part_jots(conn, me["id"], item["id"])
        frozen = repo.jots_frozen(conn, tid, me["id"])
        read = len(repo.seen_ids(conn, tid, me["id"]))
        back, forward = repo.neighbours(conn, tid, me["id"], item)
    # clean: a photo nobody has turned and cropped yet. read: a card in the
    # data. resolve: a lead deciding on one that was flagged or excluded.
    mode = {"untriaged": "clean", "cleared": "read"}.get(item["status"], "resolve")
    cards = counts["cleared"] + counts["untriaged"]
    deck = {"back": f"/t/{tid}/triage", "title": "Read", "value": read, "max": cards}
    if mode == "clean":
        deck.update(title="Clean", value=counts["cleared"])
    return page(
        request, "triage_item.html", user=user, track=track, me=me, item=item, at="triage", deck=deck,
        mode=mode, jot=jot, frozen=frozen, part_jots=part_jots,
        needs=studies.get(track["dataset_kind"]).jots_needed(item) if mode == "read" else (),
        back=f"/t/{tid}/triage/{back}" if back else None, forward=f"/t/{tid}/triage/{forward}" if forward else None,
    )


@app.get("/t/{tid}/chats/{token}")
def chats_popout(request: Request, tid: int, token: str):
    """A genai card's chats on their own, for a second window or screen. The
    card page tells this window which card is open (genai.js), so it follows
    the coder from card to card. Same roster and item checks as the card."""
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        item = own_item(conn, tid, token, me["role"])
    if track["dataset_kind"] != "genai":
        raise HTTPException(404, "This study has no chats.")
    return page(request, "chats_popout.html", user=user, track=track, me=me, item=item)


@app.post("/t/{tid}/triage/{token}")
async def triage_save(request: Request, tid: int, token: str):
    form = await form_of(request)
    action = str(form.get("action") or "")
    try:
        crop = tuple(float(str(form.get(k) or "")) for k in ("crop_x", "crop_y", "crop_w", "crop_h"))
    except ValueError:
        crop = None  # no rectangle drawn
    reason = str(form.get("exclude") or "")
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        repo.require_open(conn, tid, 1)
        study = studies.get(track["dataset_kind"])
        item = own_item(conn, tid, token, me["role"])
        not_read_now(track, item)
        before = repo.feet(conn, tid, me["id"], me["email"])
        label = dict(study.exclude_reasons).get(reason)
        if reason and not label:
            raise repo.Refused("Pick one of the reasons.")
        note = str(form.get("note") or "").strip()
        clean = {"legible": True, "off_task": False, "pii_visible": False, "low_content": bool(item["low_content"])}
        cleaning = item["status"] == "untriaged" or me["role"] == "lead"

        if form.get("turn") in ("left", "right") and cleaning and item["status"] != "cleared":
            # Turning saves at once and stays on the card; the crop is drawn after.
            rotation = (item["rotation"] + (90 if form.get("turn") == "right" else 270)) % 360
            kept = {k: bool(item[k]) for k in clean}
            repo.save_triage(conn, item, me["role"], user.email, "save", rotation, None, kept, item["note"])
            return go(f"/t/{tid}/triage/{token}")

        if item["status"] not in repo.PASS:
            # A lead settling a card that was flagged or excluded.
            flags = dict(clean, legible=reason != "unreadable", off_task=reason == "off_task", pii_visible=reason == "identifying")
            if label and label not in note:
                note = f"{label}. {note}".strip()  # the reason travels with the item, into the export
            status = repo.save_triage(conn, item, "lead", user.email, "exclude" if reason else "clear", item["rotation"], crop, flags, note)
            following = repo.next_held(conn, tid)
            said = "Excluded" if status == "excluded" else "Kept"
            if following:
                return go(f"/t/{tid}/triage/{following['token']}", ok=said)
            return go(f"/t/{tid}/triage", ok=said + " · nothing left waiting for you")

        if form.get("mode") == "clean" or item["status"] == "untriaged":
            # Cleaning: one photo, done once for everyone. No jot here; reading
            # comes after. The form says it was a cleaning card in case
            # someone else cleaned the photo while this person had it open.
            if item["status"] != "untriaged":
                said = "Someone had already cleaned that one"
            elif me["role"] != "lead" and repo.cleaner(conn, item["id"]) not in (None, me["id"]):
                raise repo.Refused("That photo is someone else's to clean.")
            elif reason:
                repo.flag_item(conn, item, user.email, reason, f"{label}. {note}".strip())
                said = f"Sent to the lead · +{repo.FEET['triaged']} ft"
            else:
                repo.save_triage(conn, item, me["role"], user.email, "clear", item["rotation"], crop, clean, item["note"])
                said = f"+{repo.FEET['triaged']} ft"
            said += passing(conn, tid, me, before)
            following = repo.next_uncleaned(conn, tid, me["id"], after=item["shuffle_key"])
            if following:
                return go(f"/t/{tid}/triage/{following['token']}", ok=said)
            return go(f"/t/{tid}/triage", ok="Every photo cleaned")

        if action == "reopen" and me["role"] == "lead":
            # Back to the lead to turn or crop again. It stays out of everyone
            # else's reach meanwhile: without its crop the photo may show
            # what the crop was hiding.
            repo.save_triage(conn, item, "lead", user.email, "reopen", item["rotation"], None, dict(clean, pii_visible=True), item["note"])
            return go(f"/t/{tid}/triage/{token}", ok="Reopened")

        # One card of a person's own pass: jot, and move on or flag it.
        auth.on_team(me)
        frozen = repo.jots_frozen(conn, tid, me["id"])
        if study.jot_parts:
            # One jot per source, each under its source. What was typed is
            # kept even when the card cannot be passed yet.
            needs = study.jots_needed(item)
            typed = {p: str(form.get(f"jot_{p}") or "").strip() for p in needs}
            if any(typed.values()) and frozen:
                raise repo.Refused("You have generated your candidate codes, so your jots are closed.")
            fresh = False
            for p, text in typed.items():
                if text:
                    fresh = repo.set_jotting(conn, tid, me["id"], item["id"], text, part=p) or fresh
            have = repo.my_part_jots(conn, me["id"], item["id"])
            missing = [p for p in needs if not have.get(p)]
            if missing and study.jot_required and not reason and not frozen:
                return go(f"/t/{tid}/triage/{token}", error="Jot on the " + " and the ".join(missing) + " before moving on.")
        else:
            jot = str(form.get("jot") or "").strip()
            if jot and frozen:
                raise repo.Refused("You have generated your candidate codes, so your jots are closed.")
            fresh = bool(jot) and repo.set_jotting(conn, tid, me["id"], item["id"], jot)
            if not jot and study.jot_required and not reason and not frozen:
                raise repo.Refused("Jot what you notice before moving on.")
        said = ""
        if reason:
            repo.flag_item(conn, item, user.email, reason, f"{label}. {note}".strip())
            said = "Sent to the lead"
        if repo.mark_seen(conn, item["id"], me["id"]):
            said = (said + " · " if said else "") + f"+{repo.FEET['triaged'] + (repo.FEET['jotting'] if fresh else 0)} ft"
        elif fresh:
            said = (said + " · " if said else "") + f"+{repo.FEET['jotting']} ft"
        said += passing(conn, tid, me, before)
        following = repo.next_unseen(conn, tid, me["id"], after=item["shuffle_key"])
    if following:
        return go(f"/t/{tid}/triage/{following['token']}", ok=said or "Saved")
    return go(f"/t/{tid}/triage", ok="Every card read")


@app.get("/img/{token}")
def image(request: Request, token: str, full: int = 0):
    with db.db() as conn:
        item = repo.item_by_token(conn, token)
        if not item:
            raise HTTPException(404, "No such image.")
        _, _, me = auth.require(conn, request, item["track_id"])
    if not item["raw_path"]:
        raise HTTPException(404, "This submission has no diagram.")
    if not repo.can_view_item(item, me["role"]):
        raise HTTPException(403, "This item is held for a lead.")
    # The uncropped photo is for whoever is drawing the crop: anyone while the
    # item is still untriaged, a lead afterwards.
    uncropped = bool(full) and (me["role"] == "lead" or item["status"] == "untriaged")
    return Response(images.served(item, uncropped=uncropped), media_type="image/jpeg")


@app.get("/img/{token}/{n}")
def page_image(request: Request, token: str, n: int, thumb: int = 0):
    """One page of an item that is a deck of pages, or its thumbnail. The
    pages were made into plain images before they were loaded, so they are
    sent as stored."""
    with db.db() as conn:
        item = repo.item_by_token(conn, token)
        if not item:
            raise HTTPException(404, "No such image.")
        _, track, me = auth.require(conn, request, item["track_id"])
    if not 1 <= n <= item["n_pages"]:
        raise HTTPException(404, "No such page.")
    if not repo.can_view_item(item, me["role"]):
        raise HTTPException(403, "This item is held for a lead.")
    # The token comes from the database row, never from the URL as typed.
    path = config.raw_dir() / track["dataset_slug"] / item["token"] / f"{'t' if thumb else 'p'}{n:02d}.jpg"
    if not path.is_file():
        raise HTTPException(404, "No such page.")
    return Response(path.read_bytes(), media_type="image/jpeg")


# ------------------------------------------------------------- items and memos


@app.get("/t/{tid}/items")
def items(request: Request, tid: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        rows = [i for i in repo.items_with_status(conn, tid, ["cleared"]) if not i["coding_only"]]
        mine = repo.my_jottings(conn, me["id"])
        study = studies.get(track["dataset_kind"])
        if study.jot_parts:
            # Jotted means a jot on every source the card has.
            done: dict[int, set] = {}
            for j in mine:
                done.setdefault(j["item_id"], set()).add(j["part"])
            jotted = {i["id"] for i in rows if i["id"] in done and set(study.jots_needed(i)) <= done[i["id"]]}
        else:
            jotted = {j["item_id"] for j in mine}
    return page(request, "items.html", user=user, track=track, me=me, items=rows, jotted=jotted, at="items")


@app.get("/t/{tid}/items/{token}")
def item_view(request: Request, tid: int, token: str):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        item = own_item(conn, tid, token, me["role"])
        if item["status"] != "cleared" and me["role"] != "lead":
            raise HTTPException(403, "This item has not been cleared for reading yet.")
        cleared = [i for i in repo.items_with_status(conn, tid, ["cleared"]) if not i["coding_only"]]
        jot = repo.my_jot(conn, me["id"], item["id"])
        part_jots = repo.my_part_jots(conn, me["id"], item["id"])
        frozen = repo.jots_frozen(conn, tid, me["id"])
    tokens = [i["token"] for i in cleared]
    at = tokens.index(token) if token in tokens else -1
    deck = {"back": f"/t/{tid}/items", "title": "Items", "value": at + 1, "max": len(tokens)}
    return page(
        request, "item.html", user=user, track=track, me=me, item=item, jot=jot, frozen=frozen, at="items", deck=deck,
        part_jots=part_jots, needs=studies.get(track["dataset_kind"]).jots_needed(item),
        previous=tokens[at - 1] if at > 0 else None,
        following=tokens[at + 1] if 0 <= at < len(tokens) - 1 else None,
    )


@app.post("/t/{tid}/items/{token}/jot")
async def jot(request: Request, tid: int, token: str):
    form = await form_of(request)
    with db.db() as conn:
        _, track, me = auth.require(conn, request, tid)
        item = own_item(conn, tid, token, me["role"])
        auth.on_team(me)
        if repo.jots_frozen(conn, tid, me["id"]):
            raise repo.Refused("You have generated your candidate codes, so your jots are closed.")
        before = repo.feet(conn, tid, me["id"], me["email"])
        study = studies.get(track["dataset_kind"])
        if study.jot_parts:
            typed = {p: str(form.get(f"jot_{p}") or "").strip() for p in study.jots_needed(item)}
            if not any(typed.values()):
                raise repo.Refused("Nothing to save: every box is empty.")
            fresh = False
            for p, text in typed.items():
                if text:
                    fresh = repo.set_jotting(conn, tid, me["id"], item["id"], text, part=p) or fresh
        else:
            fresh = repo.set_jotting(conn, tid, me["id"], item["id"], str(form.get("body") or ""))
        said = f"Jotted · +{repo.FEET['jotting']} ft" + passing(conn, tid, me, before) if fresh else "Jot saved"
    return go(f"/t/{tid}/items/{token}", ok=said)


@app.get("/t/{tid}/memos")
def memos(request: Request, tid: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        context = dict(
            shared=repo.shared_memos(conn, tid, "memo"),
            jottings=repo.my_jottings(conn, me["id"]),
        )
    return page(request, "memos.html", user=user, track=track, me=me, at="memos", **context)


@app.get("/t/{tid}/jots")
def jots_view(request: Request, tid: int):
    """Everyone's jots side by side, for a study that writes its codebook
    straight from them. Nothing is shown until the lead has finished the reading."""
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        if not studies.get(track["dataset_kind"]).jots_shared:
            raise HTTPException(404, "In this study the jots are brought together at the merge.")
        shared = repo.team_jots(conn, tid) if 1 in repo.stage_marks(conn, tid) else None
    return page(request, "jots.html", user=user, track=track, me=me, at="codebook", shared=shared)


@app.get("/t/{tid}/questions")
def questions(request: Request, tid: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        rows = repo.questions(conn, tid)
    return page(request, "questions.html", user=user, track=track, me=me, at="questions", questions=rows)


@app.post("/t/{tid}/questions/{qid}")
async def question_change(request: Request, tid: int, qid: int):
    form = await form_of(request)
    with db.db() as conn:
        _, _, me = auth.require(conn, request, tid)
        auth.on_team(me)
        repo.require_questions_open(conn, tid)
        # One press does one thing: a button that moves a question in or out
        # of the set sends `aside`, and leaves the wording alone.
        if "aside" in form:
            aside = form.get("aside") == "1"
            changed = repo.change_question(conn, tid, qid, me["id"], aside=aside)
            said = "Set aside" if aside else "Back in the set"
        else:
            changed = repo.change_question(conn, tid, qid, me["id"], body=str(form.get("body") or ""))
            said = "Reworded"
    return go(f"/t/{tid}/questions", ok=said if changed else "No change")


@app.post("/t/{tid}/memos")
async def memo_add(request: Request, tid: int):
    form = await form_of(request)
    kind = str(form.get("kind"))
    if kind not in ("memo", "rq"):
        raise HTTPException(400, "Unknown kind of memo.")
    with db.db() as conn:
        _, _, me = auth.require(conn, request, tid)
        auth.on_team(me)
        if kind == "rq":
            repo.require_questions_open(conn, tid)
        before = repo.feet(conn, tid, me["id"], me["email"])
        repo.add_memo(conn, tid, me["id"], kind, str(form.get("body") or ""), code_key=str(form.get("code_key") or "").strip())
        said = f"Shared with the team · +{repo.FEET['memo']} ft" + passing(conn, tid, me, before)
    return go(f"/t/{tid}/{'questions' if kind == 'rq' else 'memos'}", ok=said)


# -------------------------------------------------------------------- codebook


@app.get("/t/{tid}/codebook")
def codebook(request: Request, tid: int, v: int = 0):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        all_versions = [x for x in repo.versions(conn, tid) if x["status"] == "published"]
        shown = next((x for x in all_versions if x["n"] == v), all_versions[0] if all_versions else None)
        tree = repo.version_tree(conn, shown["id"]) if shown else []
        has_draft = bool(repo.draft(conn, tid))
        deck = repo.starter(conn, tid)
        merged = repo.job(conn, tid, "merge")
    # Once a version has been published since the merge, the merge is history.
    settled = bool(merged and merged["status"] == "ready" and all_versions and all_versions[0]["published_at"] > merged["finished_at"])
    return page(
        request, "codebook.html", user=user, track=track, me=me, at="codebook",
        versions=all_versions, shown=shown, tree=tree, has_draft=has_draft,
        merged=merged, can_merge=bool(deck and deck["status"] == "closed"), settled=settled, model=llm.mode(),
    )


@app.get("/t/{tid}/codebook/draft")
def codebook_draft(request: Request, tid: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        version = repo.draft(conn, tid)
        tree = repo.version_tree(conn, version["id"]) if version else []
    return page(request, "codebook_draft.html", user=user, track=track, me=me, version=version, tree=tree, at="codebook")


@app.post("/t/{tid}/codebook/draft/{action}")
async def codebook_edit(request: Request, tid: int, action: str):
    """The codebook is the whole team's: anyone on the roster edits the draft
    and publishes it, once the lead has opened the stage."""
    form = await form_of(request)
    get = lambda name: str(form.get(name) or "")  # noqa: E731
    with db.db() as conn:
        user, track, _ = auth.require(conn, request, tid)
        repo.require_open(conn, tid, 4)
        if studies.get(track["dataset_kind"]).rounds:
            how = "suggested from the jots" if studies.get(track["dataset_kind"]).suggest else "written at the round 1 meeting"
            raise repo.Refused(f"In this study the codebook is {how} and revised after each round.")
        parts = studies.get(track["dataset_kind"]).parts
        if action == "new":
            repo.new_draft(conn, tid, user.email)
        elif action == "discard":
            repo.discard_draft(conn, tid)
            return go(f"/t/{tid}/codebook", ok="Draft discarded.")
        elif action == "dimension":
            repo.save_dimension(conn, tid, get("key"), get("name"), get("mode"), get("part") or parts[0], parts, new=get("new") == "1")
        elif action == "dimension-delete":
            repo.delete_dimension(conn, tid, get("key"))
        elif action == "code":
            fields = {f: get(f) for f in ("label", "definition", "include", "exclude", "example")}
            repo.save_code(conn, tid, get("dimension"), get("key"), fields, new=get("new") == "1")
            if get("move_to") and get("move_to") != get("dimension"):
                repo.move_code(conn, tid, get("dimension"), get("key"), get("move_to"))
        elif action == "code-delete":
            repo.delete_code(conn, tid, get("dimension"), get("key"))
        elif action == "publish":
            repo.publish(conn, tid, get("note"))
            return go(f"/t/{tid}/codebook", ok="Published.")
        else:
            raise HTTPException(404, "Unknown codebook action.")
    return go(f"/t/{tid}/codebook/draft")


# ----------------------------------------------------------------- open coding


@app.get("/t/{tid}/open")
def open_coding(request: Request, tid: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        deck = repo.starter(conn, tid)
        context = dict(
            deck=None,  # `deck` is the card-deck layout's variable; this page is not one
            cards=deck,
            mine=repo.my_assignments(conn, deck["id"], me["id"]) if deck else [],
            run=repo.job(conn, tid, "candidates", me["id"]),
            codes=repo.my_codes(conn, tid, me["id"]),
            jots=len(repo.candidate_inputs(conn, tid, me["id"])["jots"]),
            unused=len(repo.unused_cleared(conn, tid)),
            members=len(repo.roster(conn, tid, active_only=True)),
            model=llm.mode(),
        )
    return page(request, "open.html", user=user, track=track, me=me, at="starter", **context)


@app.post("/t/{tid}/open/generate")
async def generate(request: Request, tid: int):
    """One person's candidate codes, from their own jots. Once."""
    form = await form_of(request)
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        auth.on_team(me)
        repo.require_open(conn, tid, 3)
        study = studies.get(track["dataset_kind"])
        existing = repo.job(conn, tid, "candidates", me["id"])
        if form.get("skip") == "1":
            if not existing or existing["status"] != "failed":
                raise repo.Refused("There is nothing to skip.")
            repo.finish_job(conn, tid, "candidates", me["id"], "ready", "Carried on without candidates.")
            return go(f"/t/{tid}/open")
        repo.start_job(conn, tid, "candidates", me["id"], user.email)
        given = repo.candidate_inputs(conn, tid, me["id"])
    tell, keep = assist.teller(tid, "candidates", me["id"]), assist.keeper(tid, me["id"])
    assist.run(tid, "candidates", me["id"], lambda: assist.candidates(study, given, tell, keep), assist.store_candidates(tid, me["id"]))
    return go(f"/t/{tid}/open")


@app.get("/t/{tid}/codes")
def codes_view(request: Request, tid: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        deck = repo.starter(conn, tid)
        codes = repo.my_codes(conn, tid, me["id"])
    return page(
        request, "codes.html", user=user, track=track, me=me, at="starter",
        codes=[c for c in codes if c["status"] == "own"], cards=deck, closed=bool(deck and deck["status"] == "closed"),
    )


@app.post("/t/{tid}/codes/{pid}")
async def code_edit(request: Request, tid: int, pid: int):
    form = await form_of(request)
    with db.db() as conn:
        _, track, me = auth.require(conn, request, tid)
        parts = studies.get(track["dataset_kind"]).parts
        repo.edit_pcode(conn, tid, me["id"], pid, str(form.get("name") or ""), str(form.get("definition") or ""), str(form.get("part") or parts[0]), parts)
    return go(f"/t/{tid}/codes", ok="Saved. The change is on every card the code is on.")


# ----------------------------------------------------------------------- merge


@app.post("/t/{tid}/merge/run")
async def merge_run(request: Request, tid: int):
    """The lead's one-time step after open coding closes: propose one codebook
    from everyone's."""
    form = await form_of(request)
    with db.db() as conn:
        user, track, _ = auth.require(conn, request, tid, lead=True)
        repo.require_open(conn, tid, 4)
        study = studies.get(track["dataset_kind"])
        given = repo.merge_inputs(conn, tid)
        if not given["codes"]:
            raise repo.Refused("Nobody made any codes in open coding, so there is nothing to merge.")
        repo.start_job(conn, tid, "merge", 0, user.email)
    plain = form.get("plain") == "1"
    assist.run(tid, "merge", 0, lambda: assist.proposal(study, given, plain), assist.store_proposal(tid, len(given["codes"])))
    return go(f"/t/{tid}/codebook")


@app.get("/t/{tid}/merge")
def merge_view(request: Request, tid: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        view = repo.merge_view(conn, tid)
        merged = repo.job(conn, tid, "merge")
        has_draft = bool(repo.draft(conn, tid))
    if not merged or merged["status"] != "ready":
        return go(f"/t/{tid}/codebook")
    return page(request, "merge.html", user=user, track=track, me=me, at="codebook", view=view, merged=merged, has_draft=has_draft)


@app.get("/t/{tid}/merge/cards/{pid}")
def merge_cards(request: Request, tid: int, pid: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        code, cards = repo.code_cards(conn, tid, pid)
    return page(request, "merge_cards.html", user=user, track=track, me=me, at="codebook", code=code, cards=cards)


@app.post("/t/{tid}/merge/{action}")
async def merge_edit(request: Request, tid: int, action: str):
    """The meeting. Anyone on the roster can do any of it."""
    form = await form_of(request)
    get = lambda name: str(form.get(name) or "")  # noqa: E731
    with db.db() as conn:
        user, track, _ = auth.require(conn, request, tid)
        repo.require_open(conn, tid, 4)
        if action == "move" and get("pcode").isdigit():
            repo.move_pcode(conn, tid, int(get("pcode")), get("to"))
        elif action == "code" and get("mcode").isdigit():
            repo.save_mcode(conn, tid, int(get("mcode")), get("name"), get("definition"))
        elif action == "agree" and get("mcode").isdigit():
            repo.agree_mcode(conn, tid, int(get("mcode")), get("on") == "1")
        elif action == "write":
            repo.merge_to_draft(conn, tid, user.email, studies.get(track["dataset_kind"]).parts)
            return go(f"/t/{tid}/codebook/draft", ok="Written to the draft. Edit it here, then publish.")
        else:
            raise HTTPException(404, "Unknown merge action.")
    return go(f"/t/{tid}/merge" + (f"#m{get('mcode')}" if action == "code" else ""))


# --------------------------------------------------------------------- batches


@app.get("/t/{tid}/batches")
def batch_list(request: Request, tid: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        rows = [b for b in repo.batches(conn, tid) if b["kind"] == "calibration"]  # open coding has its own page
        if me["role"] != "lead":
            rows = [b for b in rows if repo.has_submitted(conn, b["id"], me["id"]) is not None]
        context = dict(
            batches=rows,
            people=repo.roster(conn, tid, active_only=True),
            published=repo.latest_published(conn, tid),
            unused=len(repo.round_pool(conn, tid)),
            weak=repo.weak_codes(conn, tid),
        )
    return page(request, "batches.html", user=user, track=track, me=me, at="calibration", **context)


@app.post("/t/{tid}/batches")
async def batch_create(request: Request, tid: int):
    form = await form_of(request)
    try:
        n_items = int(form.get("n_items") or 0)
        coders = [int(v) for v in form.getlist("coder")]
        int(form.get("overlap") or 20)
    except ValueError:
        raise repo.Refused("The number of items must be a whole number.")
    with db.db() as conn:
        user, track, _ = auth.require(conn, request, tid, lead=True)
        kind = str(form.get("kind"))
        repo.require_open(conn, tid, {"starter": 3, "production": 6}.get(kind, 5))
        overlap = int(form.get("overlap") or studies.get(track["dataset_kind"]).final_overlap)
        batch_id = repo.create_batch(conn, tid, kind, str(form.get("title") or ""), n_items, coders, user.email, overlap)
    home = {"starter": f"/t/{tid}/open", "production": f"/t/{tid}/production"}.get(kind, f"/b/{batch_id}")
    return go(home, ok="Cards dealt.")


@app.get("/b/{bid}")
def batch_view(request: Request, bid: int):
    with db.db() as conn:
        user, track, me, batch, submitted = batch_context(conn, request, bid)
        if batch["kind"] in ("round", "meeting"):  # these have pages of their own
            return go(f"/t/{track['id']}/" + (f"round/{batch['round_no']}" if batch["kind"] == "round" else "meeting"))
        context = dict(
            coders=repo.batch_coders(conn, bid),
            mine=repo.my_assignments(conn, bid, me["id"]) if submitted is not None else [],
        )
    return page(request, "batch.html", user=user, track=track, me=me, batch=batch, submitted=submitted, at=batch_at(batch), **context)


def batch_at(batch) -> str:
    """The trail key of the stage a deck belongs to."""
    return f"round{batch['round_no']}" if batch["kind"] == "round" else batch["kind"]


def my_assignment(conn, batch, me, token: str):
    for row in repo.my_assignments(conn, batch["id"], me["id"]):
        if row["token"] == token:
            return row
    raise HTTPException(404, "That item is not in your part of this batch.")


@app.get("/b/{bid}/code/{token}")
def code_form(request: Request, bid: int, token: str):
    with db.db() as conn:
        user, track, me, batch, submitted = batch_context(conn, request, bid)
        item = my_assignment(conn, batch, me, token)
        mine = repo.my_assignments(conn, bid, me["id"])
        tree = repo.version_tree(conn, batch["version_id"]) if batch["version_id"] else []
        own = repo.visible_annotations(conn, batch, me).get((item["id"], me["coder_code"]), set())
        jot = repo.my_jot(conn, me["id"], item["id"])
        codes, on_card, run = [], set(), None
        if batch["kind"] == "starter":
            codes = repo.my_codes(conn, track["id"], me["id"])
            on_card = repo.codes_on(conn, me["id"], item["id"])
            run = repo.job(conn, track["id"], "candidates", me["id"])
    if batch["kind"] == "starter" and batch["status"] == "open" and (not run or run["status"] != "ready"):
        return go(f"/t/{track['id']}/open", error="Generate your candidate codes first.")
    position = [m["token"] for m in mine].index(token)
    deck = {"back": f"/b/{bid}", "title": batch["title"], "value": sum(1 for m in mine if m["done_at"]), "max": len(mine)}
    if batch["kind"] == "round":
        deck.update(back=f"/t/{track['id']}/round/{batch['round_no']}", title=f"{batch['title']} · codebook v{batch['version_n']}")
    return page(
        request, "code.html", user=user, track=track, me=me, batch=batch, item=item, tree=tree, at=batch_at(batch), deck=deck,
        previous=mine[position - 1]["token"] if position else None,
        following=mine[position + 1]["token"] if position + 1 < len(mine) else None,
        own=own, jot=jot, position=position + 1, total=len(mine),
        codes=[c for c in codes if c["status"] == "own"], candidates=[c for c in codes if c["status"] == "candidate"], on_card=on_card,
        locked=bool(submitted) or batch["status"] == "closed",
    )


@app.post("/b/{bid}/code/{token}")
async def code_save(request: Request, bid: int, token: str):
    form = await form_of(request)
    with db.db() as conn:
        _, track, me, batch, submitted = batch_context(conn, request, bid)
        item = my_assignment(conn, batch, me, token)
        before = repo.feet(conn, track["id"], me["id"], me["email"])
        if batch["status"] == "closed":
            raise repo.Refused("The lead closed this deck. This card was not saved.")
        if submitted:
            raise repo.Refused("You have submitted this batch, so your codes are locked.")
        reason = str(form.get("exclude") or "")
        if reason:
            # Flagged from the deck: it leaves everyone's cards until the lead
            # keeps or excludes it. A kept card comes back into the final pass.
            label = dict(studies.get(track["dataset_kind"]).exclude_reasons).get(reason)
            if not label:
                raise repo.Refused("Pick one of the reasons.")
            note = str(form.get("note") or "").strip()
            repo.flag_item(conn, item, me["email"], reason, f"{label}. {note}".strip())
            following = next((m["token"] for m in repo.my_assignments(conn, bid, me["id"]) if not m["done_at"]), None)
            if following:
                return go(f"/b/{bid}/code/{following}", ok="Sent to the lead")
            if batch["kind"] == "round":
                return go(f"/t/{track['id']}/round/{batch['round_no']}", ok="Sent to the lead")
            return go(f"/b/{bid}", ok="Sent to the lead")
        if batch["kind"] == "starter":
            parts = studies.get(track["dataset_kind"]).parts
            name = str(form.get("new_name") or "").strip()
            new = (name, str(form.get("new_definition") or ""), str(form.get("new_part") or parts[0])) if name else None
            chosen = {int(v) for v in form.getlist("code") if str(v).isdigit()}
            repo.save_card_codes(conn, track["id"], me["id"], item["id"], chosen, new, parts)
            repo.mark_done(conn, item["assignment_id"])
            if form.get("action") == "add":
                return go(f"/b/{bid}/code/{token}", ok="Code added")
        else:
            tree = repo.version_tree(conn, batch["version_id"])
            if batch["kind"] == "round":
                # A round card takes a jot and codes together, blind.
                auth.on_team(me)
                jot = str(form.get("jot") or "").strip()
                if not jot and studies.get(track["dataset_kind"]).jot_required:
                    raise repo.Refused("Jot what you notice before moving on.")
                if jot:
                    repo.set_jotting(conn, track["id"], me["id"], item["id"], jot)
            repo.save_codes(conn, batch, item["assignment_id"], chosen_codes(form, tree))
        note = str(form.get("note") or "").strip()
        if note:
            repo.set_jotting(conn, track["id"], me["id"], item["id"], note)
        following = next((m["token"] for m in repo.my_assignments(conn, bid, me["id"]) if not m["done_at"]), None)
        said = f"+{repo.FEET['coded']} ft" + passing(conn, track["id"], me, before)
    if following:
        return go(f"/b/{bid}/code/{following}", ok=said)
    if batch["kind"] == "round":
        return go(f"/t/{track['id']}/round/{batch['round_no']}", ok="Every card coded. Submit when ready.")
    return go(f"/b/{bid}", ok="Deck finished." if batch["kind"] == "starter" else "Deck finished. Submit when ready.")


@app.post("/b/{bid}/submit")
def batch_submit(request: Request, bid: int):
    with db.db() as conn:
        _, track, me, batch, submitted = batch_context(conn, request, bid)
        if submitted is None:
            raise repo.Refused("You are not a coder on this batch.")
        repo.submit(conn, bid, me["id"])
    if batch["kind"] == "round":
        return go(f"/t/{track['id']}/round/{batch['round_no']}", ok="Submitted.")
    return go(f"/b/{bid}", ok="Submitted.")


@app.post("/b/{bid}/close")
async def batch_close(request: Request, bid: int):
    form = await form_of(request)
    with db.db() as conn:
        user, _, _, batch, _ = batch_context(conn, request, bid, lead=True)
        repo.close_batch(conn, batch, force=form.get("force") == "1")
        # Only on the close itself: a repeated POST must not rewrite frozen figures.
        if batch["kind"] in ("calibration", "production", "round") and batch["status"] != "closed":
            agreement.snapshot(conn, batch)
        if batch["kind"] == "starter" and batch["status"] != "closed":
            # Closing open coding is the lead finishing that stage: it opens the codebook.
            repo.set_stage_done(conn, batch["track_id"], 3, True, user.email)
    if batch["kind"] == "starter":
        return go(f"/t/{batch['track_id']}/codebook", ok="Open coding closed.")
    if batch["kind"] == "round":
        return go(f"/t/{batch['track_id']}/round/{batch['round_no']}", ok="Round closed. Agreement is frozen.")
    return go(f"/b/{bid}/review", ok="Batch closed.")


def closed_batch(conn, request: Request, bid: int):
    user, track, me, batch, _ = batch_context(conn, request, bid)
    if batch["status"] != "closed":
        raise HTTPException(403, "This opens when the lead closes the batch.")
    return user, track, me, batch


@app.get("/b/{bid}/agreement")
def batch_agreement(request: Request, bid: int):
    with db.db() as conn:
        user, track, me, batch = closed_batch(conn, request, bid)
        rows = agreement.for_batch(conn, bid)
    return page(request, "agreement.html", user=user, track=track, me=me, batch=batch, rows=rows,
                at=batch_at(batch) if batch["kind"] == "round" else "calibration")


@app.get("/b/{bid}/review")
def batch_review(request: Request, bid: int, all: int = 0):
    with db.db() as conn:
        user, track, me, batch = closed_batch(conn, request, bid)
        if batch["kind"] == "starter":
            return go(f"/t/{track['id']}/codebook")  # open coding is reviewed at the merge
        if batch["kind"] in ("round", "meeting"):  # reconciled on their own screens
            return go(f"/t/{track['id']}/" + (f"round/{batch['round_no']}" if batch["kind"] == "round" else "meeting"))
        batch_items = repo.batch_items(conn, bid)
        coders = [c["coder_code"] for c in repo.batch_coders(conn, bid)]
        tree = repo.version_tree(conn, batch["version_id"]) if batch["version_id"] else []
        codes = repo.visible_annotations(conn, batch, me)
    rows = []
    for item in batch_items:
        by_coder = {c: codes[(item["id"], c)] for c in coders if (item["id"], c) in codes}
        split = len({frozenset(v) for v in by_coder.values()}) > 1
        if split or all:
            rows.append({
                "item": item, "by_coder": by_coder, "split": split,
                "consensus": codes.get((item["id"], "CONSENSUS")),
            })
    return page(
        request, "review.html", user=user, track=track, me=me, batch=batch, at=batch["kind"],
        rows=rows, tree=tree, coders=coders, show_all=bool(all), n_items=len(batch_items),
    )


@app.post("/b/{bid}/consensus/{token}")
async def consensus(request: Request, bid: int, token: str):
    form = await form_of(request)
    with db.db() as conn:
        # The team settles a disagreement together; whoever is driving records it.
        _, track, me, batch, _ = batch_context(conn, request, bid)
        if batch["kind"] == "starter":
            raise HTTPException(404, "Open coding has no consensus.")
        if batch["kind"] in ("round", "meeting"):
            raise HTTPException(404, "This deck is settled on its own screen.")
        item = own_item(conn, track["id"], token, me["role"])
        if item["id"] not in {i["id"] for i in repo.batch_items(conn, bid)}:
            raise HTTPException(404, "That item is not in this batch.")
        tree = repo.version_tree(conn, batch["version_id"])
        repo.save_consensus(conn, batch, item["id"], chosen_codes(form, tree))
    view = "?all=1" if form.get("all") == "1" else ""
    return go(f"/b/{bid}/review{view}#item-{token}", ok="Consensus saved.")


@app.get("/t/{tid}/history")
def history(request: Request, tid: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        rows = agreement.history(conn, tid)
        # A coder can open only the rounds they were on.
        mine = {b["id"] for b in repo.batches(conn, tid) if me["role"] == "lead" or repo.has_submitted(conn, b["id"], me["id"]) is not None}
    # One line per dimension: mean alpha by round, drawn on a 0..1 scale.
    # The chart is the calibration rounds; the final pass is in the table below it.
    charted = [r for r in rows if r["kind"] == "calibration"]
    rounds = sorted({r["round_no"] for r in charted})
    lines = []
    for i, dim in enumerate(sorted({r["dimension_key"] for r in charted})):
        points = [
            (40 + 420 * (rounds.index(r["round_no"]) / max(len(rounds) - 1, 1)), 170 - 150 * max(r["alpha"], 0))
            for r in charted if r["dimension_key"] == dim and r["alpha"] is not None
        ]
        lines.append({"dim": dim, "n": i % 4, "points": points, "path": " ".join(f"{x:.0f},{y:.0f}" for x, y in points)})
    return page(request, "history.html", user=user, track=track, me=me, at="history", rows=rows, lines=lines, rounds=rounds, mine=mine)


# ----------------------------------------------------- production and themes


@app.get("/t/{tid}/production")
def production(request: Request, tid: int):
    """The final pass: every kept item, most by one person, a share by two."""
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        cards = repo.production(conn, tid)
        context = dict(
            deck=None, cards=cards,
            mine=repo.my_assignments(conn, cards["id"], me["id"]) if cards else [],
            submitted=repo.has_submitted(conn, cards["id"], me["id"]) if cards else None,
            final=repo.final_codes(conn, tid) if cards and cards["status"] == "closed" else None,
            kept=repo.triage_counts(conn, tid)["cleared"],
            members=len(repo.roster(conn, tid, active_only=True)),
            published=repo.latest_published(conn, tid),
        )
    return page(request, "production.html", user=user, track=track, me=me, at="production", **context)


@app.get("/t/{tid}/themes")
def themes_view(request: Request, tid: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        ready = repo.is_open(conn, tid, 7)
        if not studies.get(track["dataset_kind"]).themes:
            # No themes to write in this kind of study: the stage is the counts.
            name, context = "counts.html", dict(counts=repo.code_counts(conn, tid) if ready else None)
        else:
            name, context = "themes.html", dict(
                topics=repo.topic_map(conn, tid) if ready else None,
                themes=repo.themes(conn, tid),
                run=repo.job(conn, tid, "themes"),
                # The round pathway's themes are the team's alone: no model.
                model="off" if studies.get(track["dataset_kind"]).rounds else llm.mode(),
            )
    return page(request, name, user=user, track=track, me=me, at="themes", **context)


@app.get("/t/{tid}/themes/code/{dimension}/{key}")
def theme_code_items(request: Request, tid: int, dimension: str, key: str):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        repo.require_open(conn, tid, 7)
        code, cards = repo.code_items(conn, tid, dimension, key)
    return page(request, "code_items.html", user=user, track=track, me=me, at="themes", code=code, cards=cards)


@app.post("/t/{tid}/themes/{action}")
async def themes_edit(request: Request, tid: int, action: str):
    """Themes are the team's. Anyone on the roster edits them; the lead can
    ask the model for a first proposal, once."""
    form = await form_of(request)
    get = lambda name: str(form.get(name) or "")  # noqa: E731
    theme_id = int(get("theme")) if get("theme").isdigit() else None
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        if not studies.get(track["dataset_kind"]).themes:
            raise HTTPException(404, "This study has no themes.")
        repo.require_open(conn, tid, 7)
        if action == "save":
            repo.save_theme(conn, tid, theme_id, get("name"), get("statement"))
        elif action == "delete" and theme_id:
            repo.delete_theme(conn, tid, theme_id)
        elif action == "move":
            repo.set_code_theme(conn, tid, get("dimension"), get("code"), theme_id)
        elif action == "propose":
            if me["role"] != "lead":
                raise HTTPException(403, "Only a lead on this track can do that.")
            study = studies.get(track["dataset_kind"])
            if study.rounds:
                raise HTTPException(404, "This study's themes are written without the model.")
            given = repo.topic_map(conn, tid)
            repo.start_job(conn, tid, "themes", 0, user.email)
        else:
            raise HTTPException(404, "Unknown themes action.")
    if action == "propose":
        assist.run(tid, "themes", 0, lambda: assist.themes(study, given), assist.store_themes(tid))
    return go(f"/t/{tid}/themes")


# ------------------------------------------------------------ the round pathway
#
# Studies with Study.rounds: the round 1 meeting that writes codebook v1, and
# each later round's code, reconcile and revise (annotate/rounds.py).


def round_study(track) -> studies.Study:
    study = studies.get(track["dataset_kind"])
    if not study.rounds:
        raise HTTPException(404, "This study does not work in rounds.")
    return study


def meeting_study(track) -> studies.Study:
    study = round_study(track)
    if study.suggest:
        raise HTTPException(404, "This study has no round 1 meeting: its codes are suggested.")
    return study


def round_card(conn, tid: int, token: str, k: int, role: str) -> dict:
    item = own_item(conn, tid, token, role)
    if item["round"] != k:
        raise HTTPException(404, f"That card is not in round {k}.")
    return item


@app.get("/t/{tid}/suggest")
def suggest_view(request: Request, tid: int):
    """Stage 4 where the codes are suggested (Study.suggest): the lead asks
    the model once, looks the draft over, and publishes it as codebook v1."""
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        if not round_study(track).suggest:
            raise HTTPException(404, "In this study the codes are not suggested.")
        ready = repo.is_open(conn, tid, 4)
        first = conn.execute("SELECT * FROM codebook_version WHERE track_id = ? AND n = 1", (tid,)).fetchone()
        context = dict(
            first=first, run=repo.job(conn, tid, "suggest"), model=llm.mode(),
            tree=repo.version_tree(conn, first["id"]) if first else [],
            jotted=len(repo.pooled_jots(conn, tid)) if ready and not first else 0,
        )
    return page(request, "suggest.html", user=user, track=track, me=me, at="codebook", **context)


@app.post("/t/{tid}/suggest/{action}")
async def suggest_edit(request: Request, tid: int, action: str):
    """The lead's part of the suggested codebook: ask the model (once), change
    the draft, publish v1. After that it is revised round by round."""
    form = await form_of(request)
    get = lambda name: str(form.get(name) or "")  # noqa: E731
    with db.db() as conn:
        user, track, _ = auth.require(conn, request, tid, lead=True)
        study = round_study(track)
        if not study.suggest:
            raise HTTPException(404, "In this study the codes are not suggested.")
        repo.require_open(conn, tid, 4)
        if repo.latest_published(conn, tid):
            raise repo.Refused("Codebook v1 is published. From here it is revised after each round.")
        said = "Saved."
        if action == "start":
            if repo.versions(conn, tid):
                raise repo.Refused("There is a draft already.")
            given = repo.pooled_jots(conn, tid)
            repo.start_job(conn, tid, "suggest", 0, user.email)
            said = "Asked. This takes a minute or two."
        elif action == "empty":
            run = repo.job(conn, tid, "suggest")
            if run and run["status"] == "working":
                raise repo.Refused("The model is still working on its suggestion.")
            rounds.seed(conn, tid, user.email, [])
            said = "An empty draft. Add the codes below."
        elif action == "add":
            rounds.add(conn, tid, get("label"), get("definition"))
        elif action == "edit":
            rounds.reword(conn, tid, get("key"), get("label"), get("definition"))
        elif action == "merge":
            rounds.merge(conn, tid, get("from"), get("into"))
        elif action == "drop":
            rounds.drop(conn, tid, get("key"))
        elif action == "publish":
            rounds.publish_first(conn, tid, user.email)
            return go(f"/t/{tid}/round/1", ok="Published as codebook v1.")
        else:
            raise HTTPException(404, "Unknown action.")
    if action == "start":
        assist.run(
            tid, "suggest", 0, lambda: assist.kinds(study, given, assist.kinds_keeper(tid)), assist.store_kinds(tid, user.email)
        )
    return go(f"/t/{tid}/suggest", ok=said)


@app.get("/t/{tid}/meeting")
def meeting_home(request: Request, tid: int):
    """Round 1's codebook: the meeting's progress, the codes so far, and the
    lead's Publish once every card is recorded."""
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        meeting_study(track)
        context: dict = dict(batch=None)
        if repo.is_open(conn, tid, 4):
            batch = rounds.meeting(conn, tid)
            if not batch and me["role"] == "lead":
                batch = rounds.open_meeting(conn, tid, user.email)
            cards = rounds.round_items(conn, tid, 1)
            done = rounds.recorded(conn, batch["id"]) if batch else {}
            counts = rounds.tick_counts(conn, batch["id"]) if batch else {}
            tree = repo.version_tree(conn, batch["version_id"]) if batch else []
            context = dict(
                batch=batch, cards=cards, done=done, tree=tree, counts=counts,
                resume=next((c for c in cards if c["id"] not in done), None),
                shared=repo.team_jots(conn, tid),
            )
    return page(request, "meeting_home.html", user=user, track=track, me=me, at="codebook", **context)


@app.get("/t/{tid}/meeting/{token}")
def meeting_card(request: Request, tid: int, token: str):
    """One round 1 card at the meeting: everyone's jots, the codes so far."""
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        meeting_study(track)
        repo.require_open(conn, tid, 4)
        batch = rounds.meeting(conn, tid)
        if not batch:
            return go(f"/t/{tid}/meeting")
        item = round_card(conn, tid, token, 1, me["role"])
        cards = rounds.round_items(conn, tid, 1)
        done = rounds.recorded(conn, batch["id"])
        tree = repo.version_tree(conn, batch["version_id"])
        counts = rounds.tick_counts(conn, batch["id"])
        jots = rounds.jots_on(conn, tid, item["id"])
        shared = repo.team_jots(conn, tid)
    tokens = [c["token"] for c in cards]
    at = tokens.index(token) if token in tokens else -1
    deck = {"back": f"/t/{tid}/meeting", "title": "Round 1: codebook", "value": len(done), "max": len(cards)}
    return page(
        request, "meeting.html", user=user, track=track, me=me, at="codebook", deck=deck, item=item, batch=batch,
        tree=tree, counts=counts, jots=jots, shared=shared, ticked=done.get(item["id"]), position=at + 1, total=len(cards),
        n_codes=sum(len(d["codes"]) for d in tree), recording=batch["status"] == "open" and me["role"] == "lead",
        back=f"/t/{tid}/meeting/{tokens[at - 1]}" if at > 0 else None,
        forward=f"/t/{tid}/meeting/{tokens[at + 1]}" if 0 <= at < len(tokens) - 1 else f"/t/{tid}/meeting",
    )


@app.post("/t/{tid}/meeting/{token}")
async def meeting_save(request: Request, tid: int, token: str):
    """The lead records what the team agreed on this card; the other actions
    are reword (a code of the draft) and publish (v1, at the end)."""
    form = await form_of(request)
    get = lambda name: str(form.get(name) or "")  # noqa: E731
    with db.db() as conn:
        user, track, _ = auth.require(conn, request, tid, lead=True)
        meeting_study(track)
        repo.require_open(conn, tid, 4)
        if token == "publish":
            rounds.publish_meeting(conn, tid, user.email)
            return go(f"/t/{tid}/meeting", ok="Published as codebook v1.")
        if token == "reword":
            rounds.reword(conn, tid, get("key"), get("label"), get("definition"))
            back = get("back")
            return go(f"/t/{tid}/meeting" + (f"/{back}" if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", back) else ""), ok="Saved. It shows wherever it is ticked.")
        item = round_card(conn, tid, token, 1, "lead")
        new = (get("new_name"), get("new_definition")) if get("new_name").strip() else None
        rounds.meeting_record(conn, tid, item, [str(v) for v in form.getlist("code")], new)
        if form.get("action") == "add":
            return go(f"/t/{tid}/meeting/{token}", ok="Code added and ticked.")
        batch = rounds.meeting(conn, tid)
        done = rounds.recorded(conn, batch["id"])
        cards = rounds.round_items(conn, tid, 1)
        after = [c for c in cards if c["shuffle_key"] > item["shuffle_key"]] + cards
        following = next((c for c in after if c["id"] not in done), None)
    if following:
        return go(f"/t/{tid}/meeting/{following['token']}", ok="Recorded.")
    return go(f"/t/{tid}/meeting", ok="Every card is recorded. Publish v1 when ready.")


@app.get("/t/{tid}/round/{k}")
def round_view(request: Request, tid: int, k: int):
    """A round from 2 on: deal, code, close, reconcile and revise start here,
    under the strip of every round."""
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        study = round_study(track)
        if not stages.first_round(study) <= k <= study.rounds:
            raise HTTPException(404, "No such round.")
        deck = rounds.round_deck(conn, tid, k)
        view = rounds.overview(conn, tid)
        context = dict(
            k=k, last=k == study.rounds, rdeck=deck, step=rounds.step(conn, tid, k), view=view,
            mine=repo.my_assignments(conn, deck["id"], me["id"]) if deck else [],
            submitted=repo.has_submitted(conn, deck["id"], me["id"]) if deck else None,
            coders=repo.batch_coders(conn, deck["id"]) if deck else [],
            cards=rounds.splits(conn, deck) if deck and deck["status"] == "closed" else [],
            # Not dealt yet: its own cards, or where a round is drawn as it is dealt, what it would draw now.
            held=rounds.waiting_flags(conn, tid, k), size=next(r["size"] for r in view["rounds"] if r["k"] == k),
        )
    return page(request, "round.html", user=user, track=track, me=me, at=f"round{k}", **context)


@app.post("/t/{tid}/round/{k}/deal")
def round_deal(request: Request, tid: int, k: int):
    with db.db() as conn:
        user, track, _ = auth.require(conn, request, tid, lead=True)
        round_study(track)
        rounds.deal_round(conn, tid, k, user.email)
    return go(f"/t/{tid}/round/{k}", ok=f"Round {k} dealt.")


@app.get("/t/{tid}/round/{k}/reconcile/{token}")
def reconcile_card(request: Request, tid: int, k: int, token: str):
    """One card of a closed round that was not coded alike: everyone's jots,
    what they ticked, and the codes to settle."""
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        round_study(track)
        deck = rounds.round_deck(conn, tid, k)
        if not deck or deck["status"] != "closed":
            raise HTTPException(403, "This opens when the lead closes the round.")
        cards = rounds.splits(conn, deck)
        card = next((c for c in cards if c["item"]["token"] == token), None)
        if not card:
            raise HTTPException(404, "That card was coded alike.")
        item = card["item"]
        tree = repo.version_tree(conn, deck["version_id"])
        jots = rounds.jots_on(conn, tid, item["id"])
    tokens = [c["item"]["token"] for c in cards]
    at = tokens.index(token)
    labels = {f"{d['key']}/{c['key']}": c["label"] for d in tree for c in d["codes"]}
    definitions = {f"{d['key']}/{c['key']}": c["definition"] for d in tree for c in d["codes"]}
    deck_bar = {"back": f"/t/{tid}/round/{k}", "title": f"Round {k} · reconcile", "value": sum(1 for c in cards if c["consensus"] is not None), "max": len(cards)}
    return page(
        request, "reconcile.html", user=user, track=track, me=me, at=f"round{k}", deck=deck_bar, item=item, card=card, k=k,
        labels=labels, definitions=definitions, single=tree[0]["mode"] == "single",
        jots=jots, coders=sorted(card["by_coder"]), recording=me["role"] == "lead",
        back=f"/t/{tid}/round/{k}/reconcile/{tokens[at - 1]}" if at else None,
        forward=f"/t/{tid}/round/{k}/reconcile/{tokens[at + 1]}" if at + 1 < len(tokens) else f"/t/{tid}/round/{k}",
    )


@app.post("/t/{tid}/round/{k}/reconcile/{token}")
async def reconcile_save(request: Request, tid: int, k: int, token: str):
    form = await form_of(request)
    with db.db() as conn:
        _, track, _ = auth.require(conn, request, tid, lead=True)
        round_study(track)
        deck = rounds.round_deck(conn, tid, k)
        if not deck:
            raise HTTPException(404, "No such round.")
        item = round_card(conn, tid, token, k, "lead")
        cards = rounds.splits(conn, deck)
        card = next((c for c in cards if c["item"]["id"] == item["id"]), None)
        if not card:
            raise repo.Refused("That card was coded alike; there is nothing to settle.")
        if repo.version_tree(conn, deck["version_id"])[0]["mode"] == "single":
            # One code a card: the one they settle on, of those they chose.
            on = {str(form.get("pick") or "")}
            if not on <= card["split"]:
                raise repo.Refused("Pick the one they agree on.")
        else:
            missing = [c for c in card["split"] if form.get("split-" + c) not in ("on", "off")]
            if missing:
                raise repo.Refused("Say On or Off for every code they split on.")
            on = {c for c in card["split"] if form.get("split-" + c) == "on"}
        rounds.reconcile(conn, deck, item["id"], on, str(form.get("why") or ""))
        cards = rounds.splits(conn, deck)
        after = [c for c in cards if c["item"]["shuffle_key"] > item["shuffle_key"]] + cards
        following = next((c for c in after if c["consensus"] is None), None)
    if following:
        return go(f"/t/{tid}/round/{k}/reconcile/{following['item']['token']}", ok="Settled.")
    return go(f"/t/{tid}/round/{k}", ok="Every split card is settled.")


@app.get("/t/{tid}/round/{k}/revise")
def revise_view(request: Request, tid: int, k: int):
    """The forward-only revision after round k: add, rename or reword, merge,
    drop, then publish the next version."""
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        study = round_study(track)
        if not stages.first_round(study) <= k <= study.rounds:
            raise HTTPException(404, "No such round.")
        if rounds.step(conn, tid, k) not in ("revise", "done"):
            return go(f"/t/{tid}/round/{k}", error="Revising starts when every split card is settled.")
        draft = repo.draft(conn, tid)
        if not draft and me["role"] == "lead" and rounds.step(conn, tid, k) == "revise":
            draft = rounds.revision_draft(conn, tid, k, user.email)
        shown = draft or repo.latest_published(conn, tid)
        tree = repo.version_tree(conn, shown["id"])
        changed = rounds.changes(conn, tid, shown["id"])
        agreed = rounds.agreed(conn, tid)
        carrying: dict[str, int] = {}
        for codes, _, _ in agreed["items"].values():
            for _, key in codes:
                carrying[key] = carrying.get(key, 0) + 1
        context = dict(
            k=k, last=k == study.rounds, draft=draft, shown=shown, tree=tree, changed=changed,
            by_key={c["key"]: [x["change"] for x in changed if x["key"] == c["key"]] for d in tree for c in d["codes"]},
            gone=[x for x in changed if x["change"] in ("merged", "dropped")],
            carrying=carrying, since=rounds.since(conn, tid), coded=len(agreed["items"]),
        )
    return page(request, "revise.html", user=user, track=track, me=me, at=f"round{k}", **context)


@app.post("/t/{tid}/round/{k}/revise/{action}")
async def revise_edit(request: Request, tid: int, k: int, action: str):
    form = await form_of(request)
    get = lambda name: str(form.get(name) or "")  # noqa: E731
    with db.db() as conn:
        user, track, _ = auth.require(conn, request, tid, lead=True)
        study = round_study(track)
        if rounds.step(conn, tid, k) != "revise":
            raise repo.Refused("This revision is not open.")
        rounds.revision_draft(conn, tid, k, user.email)
        if action == "add":
            if k == study.rounds:
                raise repo.Refused("After the last round a new code would be on no answer.")
            rounds.add(conn, tid, get("label"), get("definition"))
            said = "Added. It applies from the next round."
        elif action == "edit":
            rounds.reword(conn, tid, get("key"), get("label"), get("definition"))
            said = "Saved. It shows on every answer carrying it."
        elif action == "merge":
            rounds.merge(conn, tid, get("from"), get("into"))
            said = "Merged."
        elif action == "drop":
            rounds.drop(conn, tid, get("key"))
            said = "Dropped."
        elif action == "discard":
            repo.discard_draft(conn, tid)
            said = "Changes discarded."
        elif action == "publish":
            rounds.publish_revision(conn, tid, k, user.email)
            version = repo.latest_published(conn, tid)
            return go(f"/t/{tid}/round/{k}", ok=("Published the final codebook" if k == study.rounds else "Published") + f", v{version['n']}.")
        else:
            raise HTTPException(404, "Unknown revision action.")
    return go(f"/t/{tid}/round/{k}/revise", ok=said)


# ---------------------------------------------------------------------- quotes


@app.post("/t/{tid}/quote/{token}")
async def quote_toggle(request: Request, tid: int, token: str):
    """Mark a card, or a passage on it, to find again. With a passage it is
    saved (or taken off, if it was saved already); with none, the card is
    marked, or every mark on it taken off. The person's own, never shown to anyone else."""
    form = await form_of(request)
    with db.db() as conn:
        _, track, me = auth.require(conn, request, tid)
        auth.on_team(me)
        item = own_item(conn, tid, token, me["role"])
        repo.toggle_quote(conn, tid, me["id"], item["id"], str(form.get("passage") or ""))
        mine = [q["passage"] for q in repo.my_quotes(conn, me["id"], item["id"])]
    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse({"on": bool(mine), "quotes": mine})
    # Without script: back to the card's page, if that is where it came from.
    back = urlsplit(request.headers.get("referer", "")).path
    prefix = f"{config.ROOT_PATH}/t/{tid}/"
    return go(back[len(config.ROOT_PATH):] if back.startswith(prefix) else f"/t/{tid}/quotes")


@app.get("/t/{tid}/quotes")
def quotes_view(request: Request, tid: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid)
        rows = repo.quotes_of(conn, tid, me["id"]) if me["id"] else []
    return page(request, "quotes.html", user=user, track=track, me=me, at="quotes", rows=rows)


# ----------------------------------------------------------- roster and export


@app.get("/t/{tid}/roster")
def roster_view(request: Request, tid: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid, lead=True)
        people = repo.team_progress(conn, tid)
        counts = repo.triage_counts(conn, tid, reading=True)
        team_locked = repo.team_locked(conn, tid)
    return page(request, "roster.html", team_locked=team_locked, outside=not me["id"], kept=counts["cleared"] + counts["untriaged"], user=user, track=track, me=me, people=people, at="roster")


@app.post("/t/{tid}/roster")
async def roster_edit(request: Request, tid: int):
    form = await form_of(request)
    with db.db() as conn:
        user, _, _ = auth.require(conn, request, tid, lead=True)
        if form.get("roster_id"):
            if not str(form.get("roster_id")).isdigit():
                raise repo.Refused("Unknown roster entry.")
            repo.set_roster(conn, tid, int(str(form.get("roster_id"))), str(form.get("role")), form.get("active") == "1", user.admin)
        else:
            repo.add_roster(conn, tid, str(form.get("email") or ""), str(form.get("role")), user.admin)
    return go(f"/t/{tid}/roster", ok="Roster updated.")


@app.get("/t/{tid}/export")
def export_view(request: Request, tid: int):
    with db.db() as conn:
        user, track, me = auth.require(conn, request, tid, lead=True)
        names = export.files(conn, track["dataset_id"])
    return page(request, "export.html", user=user, track=track, me=me, files=names, at="export")


@app.get("/t/{tid}/export.zip")
def export_zip(request: Request, tid: int):
    with db.db() as conn:
        user, track, _ = auth.require(conn, request, tid, lead=True)
        # The bundle covers the whole study, so it takes a lead on every track of it.
        if not user.admin and not repo.leads_whole_dataset(conn, track["dataset_id"], user.email):
            raise HTTPException(403, "The export covers every track in the study, so it needs a lead on all of them.")
        data = export.bundle(conn, track["dataset_id"])
    name = f"{track['dataset_slug']}-export.zip"
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})
