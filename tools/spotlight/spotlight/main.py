"""Pages. Every one starts by asking auth.require who is calling, and every
kit page then asks repo.open_kit whether that person may open that kit. The
rules and queries live in repo.py, the model calls in jobs.py.

nginx strips /tools/spotlight before proxying, so paths here start at "/" and
links are rendered with the prefix (the `root` template variable).

Nothing here posts anywhere. Every output is text on a page with a Copy button.
"""

from __future__ import annotations

import json
import re
import shutil
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Optional
from urllib.parse import quote, urlencode, urlsplit
from zoneinfo import ZoneInfo, available_timezones

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from spotlight import auth, clock, config, counts, db, jobs, llm, metadata, pdftext, prompts, repo, scheduler

# Forms are a few fields of text. nginx allows tools 32 MB; this is the tool's
# own, much lower line. The two routes that take a PDF get room for one.
MAX_BODY_BYTES = 256 * 1024
MAX_UPLOAD_BYTES = pdftext.MAX_BYTES + 512 * 1024
MAX_PHOTOS_BYTES = 40 * 1024 * 1024  # one upload to the photo bank, however many pictures
EASTERN = ZoneInfo("America/New_York")


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.prepare()
    with db.db() as conn:
        repo.fail_orphans(conn)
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
templates = Jinja2Templates(directory=config.APP_DIR / "templates")


def _when(iso: Optional[str]) -> str:
    """A stored UTC time, as the lab reads a clock."""
    if not iso:
        return ""
    local = datetime.fromisoformat(iso).astimezone(EASTERN)
    return f"{local:%b} {local.day}, {local.hour % 12 or 12}:{local:%M} {'AM' if local.hour < 12 else 'PM'}"


templates.env.filters.update(when=_when)
templates.env.globals.update(
    MOMENTS=prompts.MOMENTS, PLATFORMS=prompts.PLATFORMS, ROLES=prompts.ROLES, LIMITS=counts.LIMITS, CHECKS=repo.CHECKS,
    LAB=repo.LAB, length=counts.length,
    zones=sorted(available_timezones()), lab_name=config.lab_name, lab_place=config.lab_place,
)


def _takes_pdf(path: str) -> bool:
    return path in ("/new", "/new/quick") or (path.startswith("/kit/") and path.endswith("/facts/read"))


class BodyLimit:
    """Refuse a request body over the limit while it arrives, not after it has
    been read: a declared Content-Length can be wrong or missing."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        if _takes_pdf(path):
            limit, said = MAX_UPLOAD_BYTES, "That PDF is over 20 MB."
        elif path.startswith("/kit/") and path.endswith("/photos"):
            limit, said = MAX_PHOTOS_BYTES, "That is over 40 MB in one go. Upload fewer pictures at a time."
        else:
            limit, said = MAX_BODY_BYTES, "That is too much text for one form."
        seen = 0

        async def counted():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    raise HTTPException(413, said)
            return message

        declared = dict(scope["headers"]).get(b"content-length", b"0")
        if declared.isdigit() and int(declared) > limit:
            response = PlainTextResponse(said, status_code=413)
            return await response(scope, receive, send)
        await self.app(scope, counted, send)


app.add_middleware(BodyLimit)


def page(request: Request, name: str, status_code: int = 200, **context) -> Response:
    context.update(root=config.ROOT_PATH, dev=config.dev_user(), model=llm.mode())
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
    if request.url.path.endswith(".json"):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
    return page(request, "refused.html", status_code=exc.status_code, message=exc.detail)


@app.exception_handler(repo.NotFound)
async def no_such_kit(request: Request, exc: repo.NotFound):
    if request.url.path.endswith(".json"):
        return JSONResponse({"error": "Not found."}, status_code=404)
    return page(request, "refused.html", status_code=404, message="There is no such kit, or it is not one you are named on.")


@app.exception_handler(repo.Refused)
async def refused_action(request: Request, exc: repo.Refused):
    """A rule said no to a form. Send them back where they were, with the reason.
    The transaction has already rolled back."""
    back = urlsplit(request.headers.get("referer", ""))
    prefix = config.ROOT_PATH + "/"
    path = back.path[len(config.ROOT_PATH):] if back.path.startswith(prefix) and not back.path.startswith("//") else "/"
    # Keep which person's posts they were looking at.
    whose = [part for part in back.query.split("&") if part.startswith("as=")]
    return go(path + ("?" + whose[0] if whose else ""), error=str(exc))


@app.get("/healthz", response_class=PlainTextResponse)
def healthz():
    return "ok"


# --------------------------------------------------------------------- home


@app.get("/")
def home(request: Request):
    user = auth.require(request)
    with db.db() as conn:
        return page(request, "home.html", user=user, at="home", kits=repo.kits_for(conn, user), mine=repo.style(conn, user.email))


# -------------------------------------------------------------------- style


def _style_page(request: Request, user: auth.User, owner: str, shown: dict, status_code: int = 200, error: str = "") -> Response:
    return page(
        request, "style.html", status_code=status_code, error=error, user=user, at="lab-style" if owner == repo.LAB else "style",
        style=shown, owner=owner, action="/style/lab" if owner == repo.LAB else "/style", defaults=config.default_rules(),
    )


def _typed_style(owner: str, form) -> dict:
    """The panel as it was just submitted, to show again beside what was wrong with it."""
    samples = [str(v) for v in form.getlist("sample")][:repo.MAX_SAMPLES]
    out = {k: str(form.get(k, "")) for k in ("display_name", "persona", "rules", "x_handle", "linkedin", "bluesky", "website")}
    out.update(owner=owner, saved=True, samples=samples + [""] * (repo.MAX_SAMPLES - len(samples)))
    return out


@app.get("/style")
def my_style(request: Request):
    user = auth.require(request)
    with db.db() as conn:
        return _style_page(request, user, user.email, repo.style(conn, user.email))


@app.get("/style/lab")
def lab_style(request: Request):
    user = auth.require(request, pi=True)
    with db.db() as conn:
        return _style_page(request, user, repo.LAB, repo.style(conn, repo.LAB))


async def _save_style(request: Request, owner: str, user: auth.User) -> Response:
    form = await request.form()
    try:
        with db.db() as conn:
            repo.save_style(conn, owner, form, user.email)
    except repo.Refused as err:
        return _style_page(request, user, owner, _typed_style(owner, form), status_code=400, error=str(err))
    return go("/style/lab" if owner == repo.LAB else "/style", ok="Saved. It applies to posts written from now on.")


@app.post("/style")
async def save_my_style(request: Request):
    user = auth.require(request)
    return await _save_style(request, user.email, user)


@app.post("/style/lab")
async def save_lab_style(request: Request):
    return await _save_style(request, repo.LAB, auth.require(request, pi=True))


@app.post("/style/reset")
def reset_my_rules(request: Request):
    user = auth.require(request)
    with db.db() as conn:
        repo.reset_rules(conn, user.email, user.email)
    return go("/style", ok="The lab's default rules are back.")


@app.post("/style/lab/reset")
def reset_lab_rules(request: Request):
    user = auth.require(request, pi=True)
    with db.db() as conn:
        repo.reset_rules(conn, repo.LAB, user.email)
    return go("/style/lab", ok="The lab's default rules are back.")


# ----------------------------------------------------------------- new kit

AUTHOR_ROWS_SPARE = 3
CREDIT_ROWS_SPARE = 3
DETAIL_FIELDS = ("title", "authors", "venue", "year", "doi", "arxiv_id", "paper_url", "public_from", "talk_date", "talk_time", "talk_tz", "talk_where", "talk_session")


def _kit_fields(source, author_rows: list, credit_rows: list) -> dict:
    out = {k: "" if source.get(k) is None else str(source.get(k)) for k in DETAIL_FIELDS}
    out["talk_tz"] = out["talk_tz"] or repo.DEFAULT_TZ
    out["author_rows"] = author_rows + [("", "coauthor")] * AUTHOR_ROWS_SPARE
    out["credit_rows"] = credit_rows + [("", "", "")] * CREDIT_ROWS_SPARE
    return out


def _typed_kit(form) -> dict:
    """The kit form as it was just submitted."""
    people = [(e, r) for e, r in zip(form.getlist("author_email"), form.getlist("author_role")) if str(e).strip()]
    credits = [(n, x, b) for n, x, b in zip(form.getlist("credit_name"), form.getlist("credit_x"), form.getlist("credit_bluesky")) if str(n).strip()]
    return _kit_fields(form, people, credits)


def _stored_kit(conn, kit: dict) -> dict:
    people = [(a["email"], a["role"]) for a in repo.authors(conn, kit["id"])]
    credits = [(c.get("name", ""), c.get("x", ""), c.get("bluesky", "")) for c in kit["credit_list"]]
    return _kit_fields(kit, people, credits)


@app.get("/new")
def new_kit(request: Request, lookup: str = ""):
    user = auth.require(request)
    found, error = None, ""
    if lookup.strip():
        found = metadata.lookup(lookup)
        if not found:
            error = "Nothing was found for that. Type the details in below; an accepted paper often has no DOI yet."
    fields = _kit_fields(found or {}, [(user.email, "first")], [])
    if found:
        fields["paper_url"] = found.get("url", "")
    return page(request, "new.html", user=user, at="new", f=fields, lookup=lookup, error=error, by_hand=bool(lookup.strip()) or request.query_params.get("by") == "hand")


@app.post("/new/quick")
async def create_quick_kit(request: Request):
    """A kit from the paper alone: the PDF, a description in the person's own
    words, or both. The model fills in the details and the fact sheet."""
    user = auth.require(request)
    form = await request.form()
    data, notes = await _pdf(form), str(form.get("notes") or "")
    if llm.mode() == "off":
        raise repo.Refused("No model is set up for this tool yet. Fill the details in by hand.")
    with db.db() as conn:
        if not data and len(repo.text(notes, repo.NOTES)) < repo.MIN_NOTES:
            raise repo.Refused("Choose the paper's PDF, or describe the paper in a few sentences.")
        kit_id = repo.create_quick(conn, user)
        launch = jobs.read_paper(conn, repo.open_kit(conn, user, kit_id), data, user, notes)
    launch()
    return go(f"/kit/{kit_id}/facts")  # the loading page says the rest


async def _pdf(form) -> bytes:
    upload = form.get("pdf")
    if upload is None or isinstance(upload, str) or not upload.filename:
        return b""
    data = await upload.read()
    await upload.close()
    return data


@app.post("/new")
async def create_kit(request: Request):
    user = auth.require(request)
    form = await request.form()
    data = await _pdf(form)
    launch = None
    try:
        with db.db() as conn:
            kit_id = repo.create_kit(conn, user, form)
            if data and llm.mode() != "off":
                launch = jobs.read_paper(conn, repo.open_kit(conn, user, kit_id), data, user)
    except repo.Refused as err:
        return page(request, "new.html", status_code=400, user=user, at="new", by_hand=True, f=_typed_kit(form), lookup="", error=f"{err} Choose the PDF again before you save." if data else str(err))
    if launch:
        launch()
        return go(f"/kit/{kit_id}/facts", ok="The kit is saved and the paper is being read.")
    return go(f"/kit/{kit_id}/facts", ok="The kit is saved." + (" No model is set up, so the PDF was not read: fill the sheet in by hand." if data else ""))


# --------------------------------------------------------------------- kit


def _kit_page(request: Request, name: str, conn, user: auth.User, kit: dict, at: str, status_code: int = 200, **context) -> Response:
    """A page inside a kit: the sidebar lists the kit's parts, and a paper that
    is not public yet says so on every one of them."""
    today = clock.now().astimezone(EASTERN).date().isoformat()
    running = repo.working(conn, kit["id"])
    return page(
        request, name, status_code=status_code, user=user, at=at, kit=kit, people=repo.authors(conn, kit["id"]),
        embargoed=bool(kit["public_from"]) and today < kit["public_from"], busy=len(running), **context,
        # The sidebar's tree: whose posts there are, which exist, which are being written now.
        photo_count=conn.execute("SELECT COUNT(*) FROM photo WHERE kit_id = ?", (kit["id"],)).fetchone()[0],
        voices=repo.voices(conn, kit), running={(r["kind"], r["owner"]) for r in running},
        written={(r["owner"], r["moment"]) for r in conn.execute("SELECT DISTINCT owner, moment FROM draft WHERE kit_id = ?", (kit["id"],)).fetchall()},
    )


@app.get("/kit/{kit_id}")
def kit_home(request: Request, kit_id: int):
    user = auth.require(request)
    with db.db() as conn:
        return _overview(request, conn, user, repo.open_kit(conn, user, kit_id))


def _overview(request: Request, conn, user: auth.User, kit: dict) -> Response:
    """The one page to review: the paper, the talk and the fact sheet."""
    # An empty row to add a result in, up to the most a sheet holds.
    spare = min(1, repo.MAX_RESULTS - len(kit["sheet"]["results"]))
    rows = kit["sheet"]["results"] + [{"text": "", "quote": "", "check": ""}] * spare
    return _kit_page(
        request, "kit.html", conn, user, kit, "kit", run=repo.job(conn, kit["id"], "facts"), rows=rows,
        may_delete=user.pi or kit["created_by"] == user.email, UNTITLED=repo.UNTITLED,
    )


@app.get("/kit/{kit_id}/edit")
def edit_kit(request: Request, kit_id: int):
    user = auth.require(request)
    with db.db() as conn:
        kit = repo.open_kit(conn, user, kit_id)
        return _kit_page(request, "edit.html", conn, user, kit, "edit", f=_stored_kit(conn, kit))


@app.post("/kit/{kit_id}/edit")
async def save_kit(request: Request, kit_id: int):
    user = auth.require(request)
    form = await request.form()
    try:
        with db.db() as conn:
            repo.update_kit(conn, repo.open_kit(conn, user, kit_id), form)
    except repo.Refused as err:
        with db.db() as conn:
            kit = repo.open_kit(conn, user, kit_id)
            return _kit_page(request, "edit.html", conn, user, kit, "edit", status_code=400, f=_typed_kit(form), error=str(err))
    return go(f"/kit/{kit_id}", ok="Saved.")


@app.post("/kit/{kit_id}/delete")
async def delete_kit(request: Request, kit_id: int):
    user = auth.require(request)
    form = await request.form()
    with db.db() as conn:
        kit = repo.open_kit(conn, user, kit_id)
        if form.get("sure") != "yes":
            raise repo.Refused("Tick the box to delete the kit and every post in it.")
        repo.delete_kit(conn, user, kit)
    shutil.rmtree(repo.photo_dir(kit_id), ignore_errors=True)  # once the rows are gone for good
    return go("/", ok="The kit, its posts and its pictures are deleted.")


@app.get("/kit/{kit_id}/jobs.json")
def kit_jobs(request: Request, kit_id: int):
    """How many model runs this kit is waiting on, for the page that polls."""
    user = auth.require(request)
    with db.db() as conn:
        runs = repo.working(conn, repo.open_kit(conn, user, kit_id)["id"])
    return {"working": len(runs), "runs": [{"kind": r["kind"], "owner": r["owner"], **jobs.progress(kit_id, r["kind"], r["owner"])} for r in runs]}


# --------------------------------------------------------------- fact sheet


@app.get("/kit/{kit_id}/facts")
def facts(request: Request, kit_id: int):
    user = auth.require(request)
    with db.db() as conn:
        return _overview(request, conn, user, repo.open_kit(conn, user, kit_id))  # the fact sheet's old address


@app.post("/kit/{kit_id}/facts")
async def save_facts(request: Request, kit_id: int):
    user = auth.require(request)
    form = await request.form()
    launches, key = [], ""
    with db.db() as conn:
        if "title" in form:  # the overview carries the paper and the talk with the sheet
            repo.save_paper(conn, repo.open_kit(conn, user, kit_id), form)
        repo.save_sheet(conn, repo.open_kit(conn, user, kit_id), form, user)
        # Confirming is the go-ahead for the rest of the kit: every set of
        # posts that does not exist yet is written, each lab author's and the
        # lab account's, for both moments. What exists is left alone.
        kit = repo.open_kit(conn, user, kit_id)
        if llm.mode() != "off":
            voices = [v["key"] for v in repo.voices(conn, kit)]
            key = user.email if user.email in voices else repo.LAB
            for moment in ("accepted", "talk") if kit["talk_date"] else ("accepted",):
                for voice in voices:
                    if not repo.drafts(conn, kit, voice, moment) and not (repo.job(conn, kit_id, moment, voice) or {}).get("status") == "working":
                        launches.append(jobs.write_posts(conn, kit, voice, moment, "", user))
    for launch in launches:
        launch()
    if launches:
        return go(f"/kit/{kit_id}/accepted", **({"as": key} if key == repo.LAB else {}))
    return go(f"/kit/{kit_id}", ok="Confirmed. Posts are written from this sheet.")


@app.post("/kit/{kit_id}/facts/read")
async def read_pdf(request: Request, kit_id: int):
    user = auth.require(request)
    with db.db() as conn:  # before the upload is read: a PDF is not taken from someone who cannot open the kit
        repo.open_kit(conn, user, kit_id)
    form = await request.form()
    data = await _pdf(form)
    if llm.mode() == "off":
        raise repo.Refused("No model is set up for this tool yet, so a PDF cannot be read. Fill the sheet in by hand.")
    with db.db() as conn:
        launch = jobs.read_paper(conn, repo.open_kit(conn, user, kit_id), data, user, str(form.get("notes") or ""))
    launch()
    return go(f"/kit/{kit_id}/facts")


# --------------------------------------------------------------- photo bank


@app.get("/kit/{kit_id}/photos")
def photos(request: Request, kit_id: int):
    """The photo bank: pictures for this paper that anyone on it can use."""
    user = auth.require(request)
    with db.db() as conn:
        kit = repo.open_kit(conn, user, kit_id)
        found = repo.photos(conn, kit_id)
        for row in found:
            row["mine"] = repo.may_delete_photo(user, kit, row)
        return _kit_page(request, "photos.html", conn, user, kit, "photos", photos=found, most=repo.MAX_PHOTOS)


@app.post("/kit/{kit_id}/photos")
async def add_photos(request: Request, kit_id: int):
    user = auth.require(request)
    form = await request.form(max_files=repo.MAX_PHOTOS, max_part_size=repo.MAX_PHOTO + 1024)
    files = []
    for upload in form.getlist("photo"):
        if isinstance(upload, str) or not upload.filename:
            continue
        files.append((upload.filename, await upload.read()))
        await upload.close()
    with db.db() as conn:
        kit = repo.open_kit(conn, user, kit_id)
        count = repo.add_photos(conn, kit, user, files)
    return go(f"/kit/{kit_id}/photos", ok=f"{count} picture{'s' if count != 1 else ''} added.")


@app.get("/kit/{kit_id}/photos/{photo_id}")
def photo_file(request: Request, kit_id: int, photo_id: int, save: str = ""):
    user = auth.require(request)
    with db.db() as conn:
        repo.open_kit(conn, user, kit_id)
        row = repo.photo(conn, kit_id, photo_id)
    if not row or not repo.photo_path(row).is_file():
        raise HTTPException(404, "Not found.")
    # Served as what its first bytes said it was, under a name with nothing odd in it.
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", row["name"]).strip(". ") or "picture"
    if not name.lower().endswith("." + row["kind"]) and not (row["kind"] == "jpg" and name.lower().endswith(".jpeg")):
        name += "." + row["kind"]
    return FileResponse(
        repo.photo_path(row), media_type=repo.PHOTO_KINDS[row["kind"]],
        headers={"Content-Disposition": f'{"attachment" if save else "inline"}; filename="{name}"', "Cache-Control": "private, max-age=3600"},
    )


@app.post("/kit/{kit_id}/photos/{photo_id}/delete")
async def delete_photo(request: Request, kit_id: int, photo_id: int):
    user = auth.require(request)
    with db.db() as conn:
        kit = repo.open_kit(conn, user, kit_id)
        repo.delete_photo(conn, user, kit, photo_id)
    return go(f"/kit/{kit_id}/photos", ok="Deleted.")


# -------------------------------------------------------------------- posts


def _moment(moment: str) -> str:
    if moment not in prompts.MOMENTS:
        raise HTTPException(404, "Not found.")
    return moment


def _whose(conn, user: auth.User, kit: dict, key: str) -> dict:
    """Whose posts are on the page: the one asked for, else your own if you
    are on the paper, else the lab account's."""
    if not key:
        key = user.email if kit["mine"] else repo.LAB
    return repo.voice(conn, kit, key)


@app.get("/kit/{kit_id}/{moment}")
def posts(request: Request, kit_id: int, moment: str):
    user = auth.require(request)
    moment = _moment(moment)
    with db.db() as conn:
        kit = repo.open_kit(conn, user, kit_id)
        who = _whose(conn, user, kit, request.query_params.get("as", ""))
        found = repo.drafts(conn, kit, who["key"], moment)
        return _kit_page(
            request, "moment.html", conn, user, kit, moment, moment=moment, who=who,
            drafts=found, editable=repo.may_edit(user, who["key"]), run=repo.job(conn, kit_id, moment, who["key"]),
            undo=any(d["previous"] for d in found.values()), stale=any(d["stale"] for d in found.values()),
            style=repo.style(conn, who["key"]), story=repo.recap(conn, kit_id, who["key"]) if moment == "after" else "",
        )


def _editing(conn, request: Request, kit_id: int, moment: str, key: str) -> tuple[auth.User, dict, dict]:
    user = auth.require(request)
    kit = repo.open_kit(conn, user, kit_id)
    who = _whose(conn, user, kit, key)
    if not repo.may_edit(user, who["key"]):
        raise repo.Refused("Those are someone else's posts. You can read them, and write your own.")
    return user, kit, who


@app.post("/kit/{kit_id}/{moment}")
async def save_posts(request: Request, kit_id: int, moment: str):
    moment = _moment(moment)
    form = await request.form()
    with db.db() as conn:
        user, kit, who = _editing(conn, request, kit_id, moment, str(form.get("as", "")))
        changed = repo.save_drafts(conn, kit, who["key"], moment, form, user)
    return go(f"/kit/{kit_id}/{moment}", ok="Saved." if changed else "Nothing had changed.", **{"as": who["key"]})


@app.post("/kit/{kit_id}/{moment}/write")
async def write_posts(request: Request, kit_id: int, moment: str):
    moment = _moment(moment)
    form = await request.form()
    with db.db() as conn:
        user, kit, who = _editing(conn, request, kit_id, moment, str(form.get("as", "")))
        if moment == "after":  # what they say happened is kept, so a rewrite still has it
            repo.save_recap(conn, kit["id"], who["key"], form.get("story"))
        launch = jobs.write_posts(conn, kit, who["key"], moment, str(form.get("instruction", "")), user)
    launch()
    return go(f"/kit/{kit_id}/{moment}", **{"as": who["key"]})


@app.post("/kit/{kit_id}/{moment}/restore")
async def restore_posts(request: Request, kit_id: int, moment: str):
    moment = _moment(moment)
    form = await request.form()
    with db.db() as conn:
        _, kit, who = _editing(conn, request, kit_id, moment, str(form.get("as", "")))
        swapped = repo.restore(conn, kit["id"], who["key"], moment)
    return go(f"/kit/{kit_id}/{moment}", ok="The earlier posts are back. Restore again to undo." if swapped else "There was nothing to restore.", **{"as": who["key"]})


# ---------------------------------------------------------------------- dev


@app.get("/dev/as/{email}")
def dev_switch(email: str):
    """Developer machines only: pick who you are. Absent unless SPOTLIGHT_DEV_USER is set."""
    if not config.dev_user():
        raise HTTPException(404, "Not found.")
    response = go("/")
    response.set_cookie(auth.DEV_COOKIE, auth.normalize_email(email), httponly=True, samesite="lax")
    return response
