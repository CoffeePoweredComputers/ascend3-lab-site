"""Routes. Every one starts by asking auth.require who is calling; the rules
and queries live in repo.py.

nginx strips /tools/compensation before proxying, so paths here start at "/"
and links are rendered with the prefix (the `root` template variable).

How a participant is reached travels only in form bodies and page bodies:
never in a URL, a redirect, a flash message or a log line.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import PurePath
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from compensation import auth, config, db, digest, mail, repo, uploads

# One upload plus the form around it. nginx allows tools 32 MB; this is the
# tool's own, lower line.
MAX_BODY_BYTES = uploads.MAX_BYTES + 64 * 1024


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.prepare()
    if config.scheduler_on():
        digest.start()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=config.APP_DIR / "static"), name="static")
# Production gets the site's fonts from the site itself, at /fonts on the same
# origin. A developer's machine has no site in front, so serve them from the repo.
_site_fonts = config.APP_DIR.parent.parent / "public" / "fonts"
if config.dev_user() and _site_fonts.is_dir():
    app.mount("/fonts", StaticFiles(directory=_site_fonts), name="fonts")
templates = Jinja2Templates(directory=config.APP_DIR / "templates")


def _when(iso: str) -> str:
    """A stored UTC time, as the lab reads a clock."""
    local = datetime.fromisoformat(iso).astimezone(mail.EASTERN)
    return f"{local:%b} {local.day}, {local.year}, {local.hour % 12 or 12}:{local:%M} {'AM' if local.hour < 12 else 'PM'}"


def _waiting(iso: str) -> str:
    days = (datetime.now(mail.EASTERN).date() - datetime.fromisoformat(iso).astimezone(mail.EASTERN).date()).days
    return "today" if days <= 0 else f"{days} day{'s' if days != 1 else ''}"


# People are shown by the name part of their email.
templates.env.filters.update(
    who=lambda email: str(email).split("@")[0],
    money=mail.money,
    when=_when,
    waiting=_waiting,
    kb=lambda size: f"{max(1, round(size / 1024)):,} KB",
)
templates.env.globals.update(types=config.TYPES, needs_confirmation=repo.needs_confirmation)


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
                    raise HTTPException(413, f"That upload is too large. The limit is {uploads.MAX_BYTES // (1024 * 1024)} MB.")
            return message

        declared = dict(scope["headers"]).get(b"content-length", b"0")
        if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            response = PlainTextResponse(f"That upload is too large. The limit is {uploads.MAX_BYTES // (1024 * 1024)} MB.", status_code=413)
            return await response(scope, receive, send)
        await self.app(scope, counted, send)


app.add_middleware(BodyLimit)


def page(request: Request, name: str, status_code: int = 200, **context) -> Response:
    context.update(root=config.ROOT_PATH, dev=config.dev_user())
    return templates.TemplateResponse(request, name, context, status_code=status_code)


def go(path: str, error: str = "", ok: str = "") -> RedirectResponse:
    url = config.ROOT_PATH + path
    if error or ok:
        url += ("&" if "?" in url else "?") + ("error=" + quote(error) if error else "ok=" + quote(ok))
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
    # script or style is allowed at all. (A download sets its own, stricter.)
    response.headers.setdefault("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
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


# ---------------------------------------------------------------------- home


@app.get("/healthz", response_class=PlainTextResponse)
def healthz():
    return "ok"


def _home(conn, user: auth.User) -> dict:
    return {
        "user": user,
        "groups": repo.entries(conn, user),
        "projects": repo.projects(conn),
        "failed_mail": mail.failed_count() if user.pi else 0,
    }


@app.get("/")
def home(request: Request):
    with db.db() as conn:
        context = _home(conn, auth.require(conn, request))
    return page(request, "home.html", **context)


@app.post("/entries")
async def file_entry(request: Request):
    form = await request.form()
    try:
        with db.db() as conn:
            entry_id = repo.file_entry(conn, auth.require(conn, request), form)
    except repo.Refused as err:
        # Back to the form with what they typed still in it. Rendered, not
        # redirected: what they typed includes the contact.
        with db.db() as conn:
            context = _home(conn, auth.require(conn, request))
        return page(request, "home.html", status_code=400, draft=form, error=str(err), duplicate=isinstance(err, repo.Duplicate), **context)
    return go(f"/e/{entry_id}", ok="Filed. It is on the PI's list of participants to pay.")


# --------------------------------------------------------------------- entry


@app.get("/e/{entry_id}")
def entry_page(request: Request, entry_id: int):
    with db.db() as conn:
        user = auth.require(conn, request)
        e = repo.entry(conn, user, entry_id)
        context = {"documents": repo.documents(conn, entry_id), "events": repo.events(conn, entry_id), "projects": repo.projects(conn)}
    return page(request, "entry.html", user=user, e=e, **context)


@app.post("/e/{entry_id}/edit")
async def edit_entry(request: Request, entry_id: int):
    form = await request.form()
    with db.db() as conn:
        user = auth.require(conn, request)
        repo.edit(conn, user, repo.entry(conn, user, entry_id), form)
    return go(f"/e/{entry_id}", ok="Saved.")


@app.post("/e/{entry_id}/void")
async def void_entry(request: Request, entry_id: int):
    form = await request.form()
    with db.db() as conn:
        user = auth.require(conn, request)
        repo.void(conn, user, repo.entry(conn, user, entry_id), form.get("reason"))
    return go(f"/e/{entry_id}", ok="Voided. It is off the PI's list.")


@app.post("/e/{entry_id}/paid")
async def mark_paid(request: Request, entry_id: int):
    form = await request.form()
    with db.db() as conn:
        user = auth.require(conn, request, pi=True)
        e = repo.entry(conn, user, entry_id)
        state = repo.mark_paid(conn, user, e)
        mail.paid(e, state, by=user.email)
    told = "" if e["filed_by"] == user.email else f" {e['filed_by'].split('@')[0]} has been emailed."
    return go("/" if form.get("back") == "list" else f"/e/{entry_id}", ok=f"Entry #{entry_id} marked as paid.{told}")


@app.post("/e/{entry_id}/unpaid")
def unmark_paid(request: Request, entry_id: int):
    with db.db() as conn:
        user = auth.require(conn, request, pi=True)
        e = repo.entry(conn, user, entry_id)
        repo.unmark_paid(conn, user, e)
        mail.unpaid(e, by=user.email)
    return go(f"/e/{entry_id}", ok="Set back to not paid.")


@app.post("/e/{entry_id}/upload")
async def upload_confirmation(request: Request, entry_id: int):
    form = await request.form()
    file = form.get("file")
    with db.db() as conn:
        user = auth.require(conn, request)
        e = repo.entry(conn, user, entry_id)
        repo.check_upload(e)
        if not hasattr(file, "read"):
            raise repo.Refused("Choose a file to upload.")
        stored_name, mime, size = uploads.store(entry_id, await file.read())
        # The name is kept to show back to them, and only ever shown escaped.
        repo.attach(conn, user, e, stored_name, PurePath(file.filename or "").name[:200], mime, size)
    return go(f"/e/{entry_id}", ok="Confirmation uploaded. This entry is closed.")


@app.get("/e/{entry_id}/doc/{document_id}")
def download(request: Request, entry_id: int, document_id: int):
    with db.db() as conn:
        user = auth.require(conn, request)
        repo.entry(conn, user, entry_id)
        doc = repo.document(conn, entry_id, document_id)
    # The path is built from the database row, never from the URL as typed.
    path = config.docs_dir() / doc["stored_name"]
    if not path.is_file():
        raise HTTPException(404, "That file is no longer on the server.")
    return Response(
        path.read_bytes(),
        media_type=doc["mime"],
        headers={
            # Always a download, under a name of ours. This origin is the
            # wiki's too: an uploaded file must never open as a page on it.
            "Content-Disposition": f'attachment; filename="confirmation-{entry_id}.{uploads.EXTENSION[doc["mime"]]}"',
            "Content-Security-Policy": "sandbox; default-src 'none'",
        },
    )


# -------------------------------------------------------------------- roster


@app.get("/roster")
def roster_page(request: Request):
    with db.db() as conn:
        user = auth.require(conn, request, pi=True)
        people = repo.roster(conn)
    return page(request, "roster.html", user=user, people=people)


@app.post("/roster")
async def roster_add(request: Request):
    form = await request.form()
    with db.db() as conn:
        auth.require(conn, request, pi=True)
        email = repo.add_roster(conn, str(form.get("email") or ""))
    return go("/roster", ok=f"{email} can now file entries, once they are an approved lab member.")


@app.post("/roster/remove")
async def roster_remove(request: Request):
    form = await request.form()
    with db.db() as conn:
        auth.require(conn, request, pi=True)
        repo.remove_roster(conn, str(form.get("email") or ""))
    return go("/roster", ok="Removed. What they filed is still here.")


@app.get("/dev/as/{email}")
def dev_switch(email: str):
    """Developer machines only: pick who you are. Absent unless COMP_DEV_USER is set."""
    if not config.dev_user():
        raise HTTPException(404, "Not found.")
    response = go("/")
    response.set_cookie(auth.DEV_COOKIE, auth.normalize_email(email), httponly=True, samesite="lax")
    return response
