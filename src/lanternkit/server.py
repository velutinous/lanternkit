"""Local web app. Listens on 127.0.0.1 only, checks Host and a per-run token, and deletes its files on exit."""
from __future__ import annotations

import json
import mimetypes
import re
import secrets
import shutil
import tempfile
import threading
import traceback
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from . import models, registry
from .core.tool import Cancelled, Ctx, UserError
from .gallery import bundled

WEB = Path(__file__).parent / "web"
MAX_UPLOAD = 500 * 1024 * 1024
PAGE_CSP = "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data: blob:; " \
           "connect-src 'self'; media-src 'self'; frame-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
FILE_CSP = "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'"


class Job:
    def __init__(self, root: Path, slug: str):
        self.id, self.slug = secrets.token_hex(8), slug
        self.folder = root / self.id
        self.out = self.folder / "out"
        self.out.mkdir(parents=True)
        self.files: dict[str, list[Path]] = {}
        self.state, self.message, self.fraction = "new", "", 0.0
        self.error, self.result = "", None
        self.ctx, self.lock = Ctx(self._step), threading.Lock()

    def _step(self, message: str, fraction: float) -> None:
        self.message, self.fraction = message, fraction

    def start(self, work) -> None:
        with self.lock:
            if self.state == "working":
                raise UserError("This is still working. Wait for it to finish or cancel it.")
            self.state, self.message, self.fraction, self.error = "working", "Starting", 0.0, ""
            self.ctx = Ctx(self._step)

        def go():
            try:
                self.result = work(self.ctx)
                self.state = "done"
            except Cancelled:
                self.state = "cancelled"
            except UserError as error:
                self.state, self.error = "failed", str(error)
            except Exception:
                traceback.print_exc()
                self.state = "failed"
                self.error = "Something went wrong inside the tool. The details are in the terminal window."

        threading.Thread(target=go, daemon=True).start()

    def view(self) -> dict:
        from dataclasses import asdict

        return {"id": self.id, "state": self.state, "message": self.message, "fraction": self.fraction, "error": self.error,
                "result": asdict(self.result) if self.result and self.state == "done" else None}


def make_server(port: int) -> tuple[ThreadingHTTPServer, str, Path]:
    token, root, jobs = secrets.token_urlsafe(24), Path(tempfile.mkdtemp(prefix="lanternkit-web-")), {}
    runs: dict[str, Any] = {}
    shelf: list[Any] = []

    def the_shelf():
        from .desk import Shelf

        if not shelf:
            shelf.append(Shelf(root))
        return shelf[0]

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # request lines can contain file names, so they aren't logged
            pass

        # replies
        def send(self, status: int, body: bytes, kind: str, extra: dict[str, str] | None = None):
            self.send_response(status)
            headers = {"Content-Type": kind, "Content-Length": str(len(body)), "X-Content-Type-Options": "nosniff",
                       "Referrer-Policy": "no-referrer", "Cache-Control": "no-store", **(extra or {})}
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def json(self, value, status: int = 200):
            if status >= 400:
                self.close_connection = True  # an unread request body would corrupt the next request
            self.send(status, json.dumps(value).encode(), "application/json")

        def file(self, path: Path, csp: str, download: bool = False):
            kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            if kind.startswith("text/") or kind in ("application/json", "application/javascript"):
                kind += "; charset=utf-8"
            extra = {"Content-Security-Policy": csp, "Accept-Ranges": "bytes"}
            if download:
                extra["Content-Disposition"] = f'attachment; filename="{re.sub(r"[^A-Za-z0-9._-]", "_", path.name)}"'
            size = path.stat().st_size
            wanted = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
            if wanted and int(wanted[1]) < size:
                first, last = int(wanted[1]), min(int(wanted[2] or size - 1), size - 1)
                with path.open("rb") as handle:
                    handle.seek(first)
                    body = handle.read(last - first + 1)
                return self.send(206, body, kind, {**extra, "Content-Range": f"bytes {first}-{last}/{size}"})
            self.send(200, path.read_bytes(), kind, extra)

        # guards
        def local(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            return host in ("127.0.0.1", "localhost")

        def allowed(self) -> bool:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            given = self.headers.get("X-Lantern-Token") or (cookie["lantern"].value if "lantern" in cookie else "")
            return secrets.compare_digest(given, token)

        def body(self, limit: int) -> bytes:
            size = int(self.headers.get("Content-Length") or 0)
            if size > limit:
                raise UserError("That's too large. Files can be up to 500 MB.")
            return self.rfile.read(size)

        def handle_safely(self, work):
            try:
                if not self.local():
                    return self.json({"error": "This app only answers on this computer."}, 403)
                work()
            except UserError as error:
                self.close_connection = True
                self.json({"error": str(error)}, 400)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                traceback.print_exc()
                self.json({"error": "Something went wrong. The details are in the terminal window."}, 500)

        def do_GET(self):
            self.handle_safely(self.get)

        do_HEAD = do_GET

        def do_POST(self):
            self.handle_safely(self.post)

        def get(self):
            url = urlparse(self.path)
            path = unquote(url.path)
            if path in ("/", "/connections", "/requests", "/workflows", "/evidence", "/compare") or re.fullmatch(r"/t/[a-z]+", path):
                page = (WEB / "app.html").read_text("utf-8")
                return self.send(200, page.encode(), "text/html; charset=utf-8", {
                    "Content-Security-Policy": PAGE_CSP,
                    "Set-Cookie": f"lantern={token}; Path=/; HttpOnly; SameSite=Strict"})
            if path.startswith("/static/"):
                return self.serve_under(WEB, path[len("/static/"):], PAGE_CSP)
            if not self.allowed():
                return self.json({"error": "Open the app from the address shown in the terminal."}, 403)
            if path == "/api/tools":
                return self.json([describe(t) for t in registry.every()])
            if path == "/api/planned":
                return self.json([{"slug": n.lower(), "name": n, "tagline": text, "built": n.lower() in registry.slugs()} for n, text in registry.PLAN.items()])
            if match := re.fullmatch(r"/inputs/([0-9a-f]{16})/([a-z_]+)/(\d{1,3})", path):
                files = self.job(match[1]).files.get(match[2], [])
                if int(match[3]) >= len(files):
                    return self.json({"error": "Not found."}, 404)
                return self.file(files[int(match[3])], FILE_CSP)
            if path == "/api/connections":
                return self.json(connections("status", {}))
            if path == "/api/requests":
                from .service import Approvals, Runs, describe_all

                return self.json(describe_all(Approvals(Runs())))
            if path == "/api/workflows":
                from .desk import recipes

                return self.json(recipes())
            if match := re.fullmatch(r"/api/workflows/([0-9a-f]{16})", path):
                return self.json(self.run(match[1]).view())
            if match := re.fullmatch(r"/flowfiles/([0-9a-f]{16})/(steps|export)/(.+)", path):
                return self.serve_under(self.run(match[1]).folder / match[2], match[3], FILE_CSP, True)
            if path == "/api/evidence":
                return self.json(the_shelf().refresh())
            if match := re.fullmatch(r"/compared/([0-9a-f]{16})/([a-z.]+)", path):
                return self.serve_under(root / "compare" / match[1], match[2], FILE_CSP, "download" in parse_qs(url.query, True))
            if match := re.fullmatch(r"/api/job/([0-9a-f]{16})", path):
                return self.json(self.job(match[1]).view())
            if match := re.fullmatch(r"/files/([0-9a-f]{16})/(.+)", path):
                return self.serve_under(self.job(match[1]).out, match[2], FILE_CSP, "download" in parse_qs(url.query, True))
            if match := re.fullmatch(r"/samples/([a-z]+)/(.+)", path):
                return self.serve_under(bundled() / match[1], match[2], FILE_CSP, "download" in parse_qs(url.query, True))
            self.json({"error": "Not found."}, 404)

        def serve_under(self, base: Path, name: str, csp: str, download: bool = False):
            target = (base / name).resolve()
            if not target.is_relative_to(base.resolve()) or not target.is_file():
                return self.json({"error": "Not found."}, 404)
            self.file(target, csp, download)

        def job(self, key: str) -> Job:
            if key not in jobs:
                raise UserError("That result has gone. Run the tool again.")
            return jobs[key]

        def run(self, key: str):
            if key not in runs:
                raise UserError("That run has gone. Start it again.")
            return runs[key]

        def desk(self, url) -> bool:
            """The workflow, evidence and comparison screens. True when the request was one of theirs."""
            from . import desk

            path, query = url.path, parse_qs(url.query)
            if path == "/api/workflows/new":
                made = desk.Run(root, str(json.loads(self.body(1000) or b"{}").get("recipe")))
                runs[made.id] = made
                self.json(made.view())
            elif match := re.fullmatch(r"/api/workflows/([0-9a-f]{16})/(upload|start|approve|retry)", path):
                made, verb = self.run(match[1]), match[2]
                if verb == "upload":
                    made.add(query["key"][0], query["name"][0], self.body(MAX_UPLOAD))
                elif verb == "start":
                    made.start(json.loads(self.body(1000) or b"{}").get("sample") is True)
                else:
                    self.body(1000)
                    made.approve() if verb == "approve" else made.retry()
                self.json(made.view())
            elif path == "/api/evidence/sample":
                self.body(1000)
                self.json(the_shelf().sample())
            elif path == "/api/evidence/add":
                self.json(the_shelf().add(query["name"][0], self.body(20_000_000)))
            elif path == "/api/evidence/remove":
                self.json(the_shelf().remove(str(json.loads(self.body(2000)).get("name"))))
            elif path == "/api/evidence/search":
                self.json(the_shelf().search(str(json.loads(self.body(5000)).get("question", ""))))
            elif path == "/api/compare/sample":
                self.body(1000)
                self.json(desk.compared(root, None))
            elif path == "/api/compare/recorded":
                self.json(desk.compared(root, self.body(20_000_000)))
            else:
                return False
            return True

        def post(self):
            if self.headers.get("X-Lantern-Token") is None and self.headers.get("Sec-Fetch-Site") not in ("same-origin", None):
                return self.json({"error": "Blocked a request from another site."}, 403)
            if not self.allowed():
                return self.json({"error": "Open the app from the address shown in the terminal."}, 403)
            url = urlparse(self.path)
            if self.desk(url):
                return
            if match := re.fullmatch(r"/api/new/([a-z]+)", url.path):
                self.body(1000)
                registry.get(match[1])
                job = Job(root, match[1])
                jobs[job.id] = job
                return self.json(job.view())
            if match := re.fullmatch(r"/api/connections/(check|probe|use|key|forget|remove|mcp)", url.path):
                return self.json(connections(match[1], json.loads(self.body(20_000) or b"{}")))
            if match := re.fullmatch(r"/api/requests/([0-9a-f]{12})", url.path):
                from .service import Approvals, Runs

                return self.json(Approvals(Runs()).answer(match[1], json.loads(self.body(1000))["yes"] is True))
            match = re.fullmatch(r"/api/job/([0-9a-f]{16})/(upload|start|sample|cancel|act|case|text)", url.path)
            if not match:
                return self.json({"error": "Not found."}, 404)
            job, verb = self.job(match[1]), match[2]
            tool = registry.get(job.slug)
            if verb == "upload":
                query = parse_qs(url.query)
                key, name = query["key"][0], Path(query["name"][0].replace("\\", "/")).name
                if key not in {i.key for i in tool.inputs} or name in ("", ".", ".."):
                    raise UserError("That file can't be added here.")
                target = job.folder / "in" / key / str(len(job.files.get(key, []))) / name
                target.parent.mkdir(parents=True)
                target.write_bytes(self.body(MAX_UPLOAD))
                job.files.setdefault(key, []).append(target)
                return self.json({"ok": True})
            data = json.loads(self.body(50_000_000) or b"{}")
            if verb == "case":
                job.files = tool.load_case(job.folder / "in" / "case", str(data.get("case")))
                return self.json({"files": [show_input(p, key, n) for key, paths in job.files.items() for n, p in enumerate(paths)]})
            if verb == "text":
                paths = job.files.get(str(data.get("key")), [])
                if not (isinstance(data.get("number"), int) and 0 <= data["number"] < len(paths)) or paths[data["number"]].suffix.lower() not in EDITABLE:
                    raise UserError("That file can't be edited here.")
                paths[data["number"]].write_text(str(data.get("text", "")), "utf-8", newline="")
                return self.json({"ok": True})
            if verb == "cancel":
                job.ctx.cancel()
            elif verb == "start":
                job.start(lambda ctx: tool.execute(job.files, job.out, data.get("options"), ctx))
            elif verb == "sample":
                job.start(lambda ctx: tool.execute(tool.fixture(job.folder / "in"), job.out, tool.sample_options, ctx))
            else:
                job.start(lambda ctx: tool.act(job.out, str(data.get("action")), data.get("payload") or {}, ctx).save(job.out))
            self.json(job.view())

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server, token, root


EDITABLE = {".csv", ".tsv", ".txt", ".md", ".log", ".json", ".jsonl", ".srt", ".vtt", ".py", ".html", ".xml", ".po", ".properties"}


def show_input(path: Path, key: str, number: int) -> dict:
    """One example file, with its text when it can be edited in the page."""
    text = path.read_text("utf-8") if path.suffix.lower() in EDITABLE and path.stat().st_size < 300_000 else None
    kind = (mimetypes.guess_type(path.name)[0] or "").split("/")[0]
    return {"key": key, "number": number, "name": path.name, "text": text, "kind": kind if kind in ("image", "video", "audio") else "file"}


def connections(action: str, given: dict) -> dict:
    """The same checks as `lanternkit connections`. A typed key goes straight to the system's store and is never sent back."""
    from .ai import check, keys, profile

    provider, model = str(given.get("provider", "")), str(given.get("model", ""))
    if action in ("check", "probe", "use", "key", "remove") and provider not in check.NAMES:
        raise UserError("Choose a provider first.")
    if action in ("key", "remove") and provider not in check.CLOUD:
        raise UserError("Local models don't need a key.")
    if action == "mcp":
        from .mcp_test import check as check_mcp

        return check_mcp()
    if action == "check":
        return check.local(provider) if provider in check.LOCAL else check.catalogue(provider)
    if action == "probe":
        if provider not in check.LOCAL:
            raise UserError("Test questions only go to local models. Hosted models could charge you.")
        report = check.probe(provider, model, given.get("confirmed") is True)
        profile.note_inference(provider, model, report["passed"], report["total"], report["inference"] == "verified")
        return report
    if action == "use":
        return profile.use(provider, model)
    if action == "key":
        keys.save(provider, str(given.get("key", "")))
    elif action == "remove":
        keys.remove(provider)
    elif action == "forget":
        profile.forget()
    return {**profile.overview(), "can_save_keys": keys._store() is not None}


def describe(tool) -> dict:
    from dataclasses import asdict

    sample = bundled() / tool.slug
    return {"cases": [asdict(c) for c in tool.cases], "edit": asdict(tool.edit) if tool.edit else None, "sample_options": tool.sample_options,
            "slug": tool.slug, "name": tool.name, "tagline": tool.tagline, "sample": tool.sample, "limits": tool.limits,
            "inputs": [asdict(i) for i in tool.inputs], "options": [asdict(o) for o in tool.options],
            "panel": (WEB / "panels" / f"{tool.slug}.js").exists(),
            "models": [{"name": m.name, "licence": m.licence, "ready": models.installed(k), "key": k, "mb": m.download_mb}
                       for k in tool.models for m in [models.CATALOGUE[k]]],
            "recorded": json.loads((sample / "result.json").read_text("utf-8")) if (sample / "result.json").exists() else None}


def serve(port: int, open_browser: bool) -> None:
    try:
        server, _, root = make_server(port)
    except OSError:
        raise UserError(f"Port {port} is in use. Try: lanternkit serve --port {port + 1}") from None
    address = f"http://127.0.0.1:{server.server_port}/"
    print(f"LanternKit is running at {address}\nOnly this computer can reach it. Press Ctrl+C to stop and delete its working files.")
    if open_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)
