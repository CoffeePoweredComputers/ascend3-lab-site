"""Wiki sources: serves the PDFs behind the wiki's citations to lab members.

The lab-tools gate decides who gets here (approved members only), and nginx
strips the /tools/sources prefix, so this only maps /<ref-id>.pdf to
/data/<ref-id>.pdf. The ids are the ones in src/data/references.json. Nothing
is written, and nothing outside /data can be named: a request must match
ID_RE exactly, so there is no path to traverse.

The PDFs are copyrighted papers. They are copied onto the server by hand
(see README.md) and are never in the repository.
"""
import html
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DATA = Path(os.environ.get("SOURCES_DIR", "/data"))
ID_RE = re.compile(r"^/([a-z0-9][a-z0-9-]{1,80})\.pdf$")


class Handler(BaseHTTPRequestHandler):
    server_version = "wiki-sources"

    def _send(self, code, body, ctype, head=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "private, max-age=3600")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def _handle(self, head=False):
        path = self.path.split("?", 1)[0]
        if path in ("/", ""):
            names = sorted(p.stem for p in DATA.glob("*.pdf")) if DATA.is_dir() else []
            items = "".join(f'<li><a href="{html.escape(n)}.pdf">{html.escape(n)}</a></li>' for n in names)
            page = (
                '<!doctype html><meta charset="utf-8"><title>Wiki sources</title>'
                '<body style="font:16px/1.5 system-ui,sans-serif;color:#0F172A;max-width:44rem;margin:2rem auto;padding:0 1rem">'
                f"<h1>Wiki sources</h1><p>{len(names)} PDFs behind the wiki's citations. "
                "Click a citation in a lesson to open its source at the quoted passage.</p>"
                f"<ul>{items}</ul></body>"
            )
            return self._send(200, page.encode(), "text/html; charset=utf-8", head)
        m = ID_RE.match(path)
        f = DATA / f"{m.group(1)}.pdf" if m else None
        if not f or not f.is_file():
            return self._send(404, b"not found\n", "text/plain; charset=utf-8", head)
        self._send(200, f.read_bytes(), "application/pdf", head)

    def do_GET(self):
        self._handle()

    def do_HEAD(self):
        self._handle(head=True)

    def log_message(self, fmt, *args):
        print(f"sources: {self.command} {self.path.split('?', 1)[0]} -> {args[1] if len(args) > 1 else ''}", flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
