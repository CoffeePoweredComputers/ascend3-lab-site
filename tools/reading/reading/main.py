"""Pages. Every one starts by asking auth.require who is calling; the rules
and queries live in repo.py, the arithmetic in scoring.py.

nginx strips /tools/reading before proxying, so paths here start at "/" and
links are rendered with the prefix (the `root` template variable).
"""

from __future__ import annotations

import csv
import io
import random
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Optional
from urllib.parse import quote, urlencode, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from reading import api, auth, config, db, events, metadata, peaks, repo, scheduler, scoring, weeks

# Forms only: three short answers and a few fields. nginx allows tools 32 MB;
# this is the tool's own, much lower line.
MAX_BODY_BYTES = 256 * 1024


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.prepare()
    if config.scheduler_on():
        scheduler.start()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=config.APP_DIR / "static"), name="static")
# Production gets the site's fonts from the site itself, at /fonts on the same
# origin. A developer's machine has no site in front, so serve them from the repo.
_site_fonts = config.APP_DIR.parent.parent / "public" / "fonts"
if config.dev_user() and _site_fonts.is_dir():
    app.mount("/fonts", StaticFiles(directory=_site_fonts), name="fonts")
app.include_router(api.router)
templates = Jinja2Templates(directory=config.APP_DIR / "templates")


def _when(iso: str) -> str:
    """A stored UTC time, as the lab reads a clock."""
    local = datetime.fromisoformat(iso).astimezone(weeks.EASTERN)
    return f"{local:%b} {local.day}, {local.hour % 12 or 12}:{local:%M} {'AM' if local.hour < 12 else 'PM'}"


def _landmark_ahead(feet: int) -> Optional[peaks.Peak]:
    return next((p for p in peaks.PEAKS if p.landmark and p.feet > feet), None)


templates.env.filters.update(when=_when, ft=lambda n: f"{n:,}", week=weeks.label)
templates.env.globals.update(
    passed=peaks.passed, ahead=peaks.ahead, landmark_ahead=_landmark_ahead, rank_title=scoring.title,
    prompts=repo.PROMPTS, rules=scoring, min_words=repo.MIN_WORDS, max_tags=repo.MAX_TAGS,
)


class BodyLimit:
    """Refuse a request body over the limit while it arrives, not after it has
    been read: a declared Content-Length can be wrong or missing."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        seen = 0

        async def counted():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > MAX_BODY_BYTES:
                    raise HTTPException(413, "That is too much text for one form.")
            return message

        declared = dict(scope["headers"]).get(b"content-length", b"0")
        if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            response = PlainTextResponse("That is too much text for one form.", status_code=413)
            return await response(scope, receive, send)
        await self.app(scope, counted, send)


app.add_middleware(BodyLimit)


def page(request: Request, name: str, status_code: int = 200, **context) -> Response:
    context.update(root=config.ROOT_PATH, dev=config.dev_user())
    return templates.TemplateResponse(request, name, context, status_code=status_code)


def go(path: str, error: str = "", ok: str = "", **more) -> RedirectResponse:
    params = {k: v for k, v in {"error": error, "ok": ok, **more}.items() if v}
    url = config.ROOT_PATH + path
    if params:
        url += ("&" if "?" in url else "?") + urlencode(params, quote_via=quote)
    return RedirectResponse(url, status_code=303)


def _same_origin(request: Request) -> bool:
    """Was this form posted from one of our own pages? The gate's cookie is
    SameSite=Lax, and every *.vt.edu host counts as the same site, so the
    cookie alone does not say. Browsers do: Sec-Fetch-Site, or failing that
    Origin. A request that carries neither is refused."""
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return site == "same-origin"
    allowed = {config.site_origin()}
    if config.dev_user():
        allowed.add(str(request.base_url).rstrip("/"))
    return request.headers.get("origin") in allowed


@app.middleware("http")
async def security_headers(request: Request, call_next):
    if request.method not in ("GET", "HEAD") and not _same_origin(request):
        return PlainTextResponse("Cross-site request refused.", status_code=403)
    response = await call_next(request)
    # The tool shares an origin with the wiki and every other lab tool, so a
    # script injected here would run with the member's session. No inline
    # script or style is allowed at all.
    response.headers.setdefault("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    # Pages are never stored. Scripts and styles are checked with the server
    # each time, so a new version of the tool is not mixed with old ones.
    response.headers["Cache-Control"] = "no-cache" if request.url.path.startswith("/static/") else "no-store"
    return response


@app.exception_handler(HTTPException)
async def refused_page(request: Request, exc: HTTPException):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
    return page(request, "refused.html", status_code=exc.status_code, message=exc.detail)


@app.exception_handler(repo.Refused)
async def refused_action(request: Request, exc: repo.Refused):
    """A rule said no to a form. Send them back where they were, with the reason.
    The transaction has already rolled back."""
    back = urlsplit(request.headers.get("referer", "")).path
    prefix = config.ROOT_PATH + "/"
    path = back[len(config.ROOT_PATH):] if back.startswith(prefix) and not back.startswith("//") else "/"
    return go(path, error=str(exc))


# --------------------------------------------------------------- the climb

TRAIL_WIDTH, TRAIL_ROW, TRAIL_STOPS = 240, 62, 5


def _cubic(p0, c0, c1, p1, t: float) -> tuple[float, float]:
    u = 1 - t
    return tuple(u**3 * a + 3 * u * u * t * b + 3 * u * t * t * c + t**3 * d for a, b, c, d in zip(p0, c0, c1, p1))


def trail(feet: int, seed: str, mates: list[dict] = ()) -> dict:
    """The sidebar's trail, drawn the way the annotation bench and the main
    site draw theirs: waypoints alternate sides and the path wanders between
    them. Here the waypoints are real mountains: the landmark you last climbed
    past at the bottom, and the next few above it. It is seeded by the stretch
    of the climb, so it keeps its shape until you reach a new landmark.
    """
    marks = [(0, "Trailhead", None)] + [(p.feet, p.name, p) for p in peaks.PEAKS if p.landmark]
    at = max(i for i, m in enumerate(marks) if m[0] <= feet)
    first = max(0, min(at, len(marks) - TRAIL_STOPS))
    rows = [{"no": i, "feet": f, "title": name, "peak": p, "done": feet >= f} for i, (f, name, p) in enumerate(marks[first:first + TRAIL_STOPS])]

    rng = random.Random(f"{seed}-{first}")
    height = TRAIL_ROW * len(rows) + 12
    for s in rows:
        s["x"] = rng.randint(24, 86) if s["no"] % 2 == 0 else rng.randint(154, 216)
        s["y"] = height - 34 - s["no"] * TRAIL_ROW

    path = f"M {rows[0]['x']} {rows[0]['y']}"
    reach = [0.0]  # path length from the bottom waypoint to each one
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

    def along(altitude: int) -> float:
        """Path length climbed at an altitude: waypoints are evenly spaced on
        the page, so it is worked out one stretch at a time."""
        for i, (a, b) in enumerate(zip(rows, rows[1:])):
            if altitude < b["feet"]:
                return reach[i] + max(0.0, (altitude - a["feet"]) / (b["feet"] - a["feet"])) * (reach[i + 1] - reach[i])
        return reach[-1]

    low, high = rows[0]["feet"], rows[-1]["feet"]
    return {
        "rows": rows, "height": height, "path": path,
        "length": round(reach[-1], 1), "climbed": round(along(feet), 1),
        # Labmates on the same stretch, as a share of the path each.
        "mates": [{**m, "at": round(along(m["feet"]) / reach[-1], 4)} for m in mates if low <= m["feet"] <= high],
    }


def frame(conn, user: auth.User) -> dict:
    """What every page needs: who you are, where everyone stands, your climb."""
    all_ = repo.standings(conn)
    context = {"user": user, "me": user.member, "all": all_, "mine": None, "this_week": weeks.this_week(),
               "lab_feet": sum(s.feet for s in all_.values())}
    if user.member:
        mine = all_[user.id]
        others = [m for m in repo.members(conn) if m["id"] != user.id]
        mates = [{"who": m["display_name"], "n": i % 6, "feet": all_[m["id"]].feet} for i, m in enumerate(others)]
        context.update(mine=mine, score=mine.weeks[weeks.this_week()], trail=trail(mine.feet, f"reading-{user.id}", mates))
    return context


def _reader(conn, request: Request) -> auth.User:
    """Someone who has joined. The PI can read every page without joining, but
    logging, editing and settings are a reader's."""
    user = auth.require(conn, request, joined=True)
    if not user.member:
        raise HTTPException(403, "Join first: pick a weekly goal on the front page.")
    return user


def _entry(conn, user: auth.User, entry_id: int):
    try:
        return repo.entry(conn, user, entry_id)
    except LookupError:
        raise HTTPException(404, "No such entry.") from None


# ---------------------------------------------------------------------- home


@app.get("/healthz", response_class=PlainTextResponse)
def healthz():
    return "ok"


@app.get("/")
def home(request: Request):
    with db.db() as conn:
        user = auth.require(conn, request)
        context = frame(conn, user)
        if user.member:
            context.update(
                tagged=repo.tagged_for(conn, user.id),
                to_read=repo.to_read(conn, user.id),
                papers=repo.my_week(conn, user.id),
                latest=repo.feed(conn, user.id, limit=5),
            )
        else:
            context.update(readers=len(repo.members(conn)))
    return page(request, "home.html" if user.member else "join.html", at="home", **context)


@app.post("/join")
async def join(request: Request):
    form = await request.form()
    with db.db() as conn:
        repo.join(conn, auth.require(conn, request), form)
    return go("/", ok="You are on the trail. Log your first paper to start climbing.")


# ----------------------------------------------------------------------- log


def _log_page(request: Request, conn, user: auth.User, draft: dict, status_code: int = 200, **more) -> Response:
    """The log form, with whatever is already known about the paper filled in."""
    known = None
    if str(draft.get("paper_id") or "").isdigit():
        known = repo.paper(conn, int(draft["paper_id"]))
    elif draft.get("doi") or draft.get("arxiv_id") or draft.get("title"):
        known = repo.find_paper(conn, draft.get("doi") or "", draft.get("arxiv_id") or "", draft.get("title") or "")
    readers = repo.readers(conn, known["id"]) if known else []
    context = frame(conn, user)
    context.update(
        draft=draft, known=known, readers=readers, mine_already=next((r for r in readers if r["member_id"] == user.id), None),
        listed=bool(known) and any(p["id"] == known["id"] for p in repo.to_read(conn, user.id)),
        people=[m for m in repo.members(conn) if m["id"] != user.id], ticked=set(repo._many(draft, "tag")), **more,
    )
    return page(request, "log.html", status_code=status_code, at="log", **context)


@app.get("/log")
def log_page(request: Request, paper: Optional[int] = None):
    with db.db() as conn:
        user = _reader(conn, request)
        return _log_page(request, conn, user, {"paper_id": paper} if paper else {})


@app.post("/log/lookup")
async def log_lookup(request: Request):
    form = await request.form()
    pasted = str(form.get("identifier") or "").strip()[:500]
    with db.db() as conn:
        _reader(conn, request)
    # Outside the transaction: this waits on someone else's server.
    found = metadata.lookup(pasted) if pasted else None
    recognised = metadata.identify(pasted)
    draft = dict(found or {})
    draft["identifier"] = pasted
    problem = ""
    if not recognised:
        problem = "No DOI or arXiv id in that. Type the paper's details below."
    elif not found:
        draft[{"doi": "doi", "arxiv": "arxiv_id"}[recognised[0]]] = recognised[1]
        problem = "Could not look that up just now. The identifier is kept; type the rest below."
    with db.db() as conn:
        user = _reader(conn, request)
        return _log_page(request, conn, user, draft, error=problem, looked=bool(found))


@app.post("/log")
async def log_paper(request: Request):
    form = await request.form()
    try:
        with db.db() as conn:
            done = repo.log(conn, _reader(conn, request), form)
    except repo.Refused as err:
        # Back to the form with what they wrote still in it.
        with db.db() as conn:
            return _log_page(request, conn, _reader(conn, request), form, status_code=400, error=str(err))
    said = f"Logged · +{done['points']} pts · +{scoring.feet(done['points']):,} ft"
    if done["goal_met"]:
        said += " · weekly goal met"
    return go(f"/entry/{done['entry_id']}", ok=said, past=str(done["crossed"].feet) if done["crossed"] else "")


@app.post("/to-read")
async def save_to_read(request: Request):
    form = await request.form()
    try:
        with db.db() as conn:
            repo.save_to_read(conn, _reader(conn, request), form)
    except repo.Refused as err:
        with db.db() as conn:
            return _log_page(request, conn, _reader(conn, request), form, status_code=400, error=str(err))
    return go("/", ok="Saved to your list. It scores when you log it.")


@app.post("/to-read/remove")
async def remove_to_read(request: Request):
    form = await request.form()
    chosen = str(form.get("paper_id") or "")
    with db.db() as conn:
        user = _reader(conn, request)
        if chosen.isdigit():
            repo.drop_to_read(conn, user.id, int(chosen))
    return go("/", ok="Taken off your list.")


# --------------------------------------------------------------------- entry


def _entry_page(request: Request, conn, user: auth.User, e, status_code: int = 200, **more) -> Response:
    context = frame(conn, user)
    tags = repo.tags_on(conn, [e["id"]]).get(e["id"], [])
    # The moment after a save that climbed past a landmark: ?past=<its height>.
    past = request.query_params.get("past", "")
    summit = None
    if past.isdigit() and context["mine"] and e["member_id"] == user.id and context["mine"].feet >= int(past):
        summit = next((p for p in peaks.PEAKS if p.landmark and p.feet == int(past)), None)
    # The edit form starts from the entry, or from what was just sent back.
    draft = more.pop("draft", None) or dict(e)
    context.update(
        e=e, tags=tags, tagged_ids={t["id"] for t in tags}, summit=summit, draft=draft, ticked=set(repo._many(draft, "tag")),
        others=[r for r in repo.readers(conn, e["paper_id"]) if r["id"] != e["id"]],
        people=[m for m in repo.members(conn) if m["id"] != user.id],
        own=e["member_id"] == user.id, **more,
    )
    return page(request, "entry.html", status_code=status_code, at="feed", **context)


@app.get("/entry/{entry_id}")
def entry_page(request: Request, entry_id: int):
    with db.db() as conn:
        user = auth.require(conn, request, joined=True)
        return _entry_page(request, conn, user, _entry(conn, user, entry_id))


@app.post("/entry/{entry_id}/edit")
async def edit_entry(request: Request, entry_id: int):
    form = await request.form()
    try:
        with db.db() as conn:
            user = _reader(conn, request)
            repo.edit(conn, user, _entry(conn, user, entry_id), form)
    except repo.Refused as err:
        with db.db() as conn:
            user = _reader(conn, request)
            return _entry_page(request, conn, user, _entry(conn, user, entry_id), status_code=400, draft=form, error=str(err))
    return go(f"/entry/{entry_id}", ok="Saved.")


@app.post("/entry/{entry_id}/void")
async def void_entry(request: Request, entry_id: int):
    form = await request.form()
    with db.db() as conn:
        user = auth.require(conn, request, pi=True)
        repo.void(conn, user, _entry(conn, user, entry_id), str(form.get("reason") or ""))
    return go(f"/entry/{entry_id}", ok="Voided. It no longer counts, and its author can see why.")


@app.post("/entry/{entry_id}/restore")
def restore_entry(request: Request, entry_id: int):
    with db.db() as conn:
        user = auth.require(conn, request, pi=True)
        repo.restore(conn, _entry(conn, user, entry_id))
    return go(f"/entry/{entry_id}", ok="Restored. It counts again.")


# --------------------------------------------------------------------- lists


@app.get("/feed")
def feed_page(request: Request, show: str = "all"):
    show = show if show in ("all", "mustreads", "tagged") else "all"
    with db.db() as conn:
        user = auth.require(conn, request, joined=True)
        context = frame(conn, user)
        entries = repo.feed(conn, user.id, show)
        context.update(entries=entries, tags=repo.tags_on(conn, [e["id"] for e in entries]), show=show)
    return page(request, "feed.html", at="feed", **context)


@app.get("/must-reads")
def must_reads_page(request: Request):
    with db.db() as conn:
        user = auth.require(conn, request, joined=True)
        context = frame(conn, user)
        context.update(items=repo.must_reads(conn, user.id))
    return page(request, "mustreads.html", at="mustreads", **context)


@app.get("/board")
def board_page(request: Request, period: str = "week"):
    period = period if period in ("week", "all") else "week"
    with db.db() as conn:
        user = auth.require(conn, request, joined=True)
        context = frame(conn, user)
        context.update(board=repo.board(conn, period, all_=context["all"]), period=period)
    return page(request, "board.html", at="board", **context)


# ------------------------------------------------------------------ settings


@app.get("/settings")
def settings_page(request: Request):
    with db.db() as conn:
        user = _reader(conn, request)
        context = frame(conn, user)
        context.update(next_goal=repo.goal_for(conn, user.id, weeks.shift(weeks.this_week(), 1)))
    return page(request, "settings.html", at="settings", **context)


@app.post("/settings")
async def save_settings(request: Request):
    form = await request.form()
    with db.db() as conn:
        user = _reader(conn, request)
        repo.save_settings(conn, user, form)
    return go("/settings", ok="Saved. A new goal starts on Monday.")


# --------------------------------------------------------------------- admin


@app.get("/admin")
def admin_page(request: Request):
    with db.db() as conn:
        user = auth.require(conn, request, pi=True)
        context = frame(conn, user)
        context.update(
            grid=repo.grid(conn, context["all"]), breaks=repo.breaks(conn), share=repo.unaided_share(conn),
            last_event=events.last_id(conn), bot_on=bool(config.bot_token()),
        )
    return page(request, "admin.html", at="admin", **context)


@app.post("/admin/break")
async def add_break(request: Request):
    form = await request.form()
    with db.db() as conn:
        user = auth.require(conn, request, pi=True)
        week = repo.add_break(conn, user, str(form.get("day") or ""), str(form.get("label") or ""))
    return go("/admin", ok=f"The week of {weeks.label(week)} is a break: no goal, no streak change. Papers still score.")


@app.post("/admin/break/remove")
async def remove_break(request: Request):
    form = await request.form()
    with db.db() as conn:
        auth.require(conn, request, pi=True)
        repo.remove_break(conn, str(form.get("week") or ""))
    return go("/admin", ok="That week counts again.")


@app.post("/admin/member")
async def set_member(request: Request):
    form = await request.form()
    with db.db() as conn:
        auth.require(conn, request, pi=True)
        chosen = str(form.get("id") or "")
        if not chosen.isdigit() or not repo.member(conn, int(chosen)):
            raise HTTPException(404, "No such reader.")
        repo.set_active(conn, int(chosen), form.get("active") == "1")
    return go("/admin", ok="Saved.")


@app.get("/admin/export.csv")
def export(request: Request):
    with db.db() as conn:
        auth.require(conn, request, pi=True)
        rows = repo.export_rows(conn)
    out = io.StringIO()
    # A cell a spreadsheet would run as a formula is made plain text.
    csv.writer(out).writerows([["'" + c if isinstance(c, str) and c[:1] in "=+-@" else c for c in row] for row in rows])
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="reading-entries.csv"'})


@app.get("/dev/as/{email}")
def dev_switch(email: str):
    """Developer machines only: pick who you are. Absent unless READING_DEV_USER is set."""
    if not config.dev_user():
        raise HTTPException(404, "Not found.")
    response = go("/")
    response.set_cookie(auth.DEV_COOKIE, auth.normalize_email(email), httponly=True, samesite="lax")
    return response
