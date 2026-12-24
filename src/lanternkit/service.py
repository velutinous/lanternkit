"""One set of handlers behind the MCP server, the local API and the command line.

An operation has a name, a JSON Schema and a handler. Whatever calls it, the same checks run. Operations never write
to a person's folders: they can only ask, and `Approvals` carries the request out when a person says yes.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema

from . import models, registry
from .core import state
from .core.grounding import Origin
from .core.tool import Action, Cancelled, Ctx, Result, Tool, UserError
from .core.workspace import Workspace

MAX_REPLY = 40_000  # characters
MAX_RUNNING = 2
MAX_SECONDS = 1800
KEEP_DAYS = 7
APPROVAL_HOURS = 24
RUN_ID = {"type": "string", "pattern": "^[0-9a-f]{16}$", "description": "The run_id from a sample or run call."}
WAIT = {"type": "integer", "minimum": 0, "maximum": 50, "default": 20,
        "description": "Seconds to wait for it to finish before answering. If it's still working, call lantern_run_status."}


def now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


# --- runs --------------------------------------------------------------------------------
class Runs:
    def __init__(self) -> None:
        self.root = state.folder("runs")
        self.live: dict[str, Ctx] = {}
        self.lock = threading.Lock()
        self.done: dict[str, threading.Event] = {}
        self.tidy()

    def tidy(self) -> None:
        for path in self.root.iterdir():
            if path.is_dir() and time.time() - path.stat().st_mtime > KEEP_DAYS * 86400:
                shutil.rmtree(path, ignore_errors=True)

    def path(self, run: str) -> Path:
        path = self.root / run
        if not re.fullmatch(r"[0-9a-f]{16}", run) or not (path / "run.json").is_file():
            raise UserError("There's no run with that ID. It may have been deleted. Start it again.")
        return path

    def read(self, run: str) -> dict[str, Any]:
        record = state.load(self.path(run) / "run.json")
        if record["state"] == "working" and run not in self.live and not alive(record["pid"]):
            record.update(state="failed", error="LanternKit closed before this finished. Start it again.")
        return record

    def result(self, run: str) -> Result:
        if self.read(run)["state"] != "done":
            raise UserError("That run hasn't finished, so there's no result to use yet.")
        return Result.load(self.path(run) / "out")

    def start(self, tool: Tool, gather: Callable[[Path], dict[str, list[Path]]], options: dict[str, Any], label: str) -> str:
        with self.lock:
            if len(self.live) >= MAX_RUNNING:
                raise UserError("Two runs are already working. Wait for one to finish, or cancel it.")
            run = secrets.token_hex(8)
            ctx = self.live[run] = Ctx()
            self.done[run] = threading.Event()
        home = self.root / run
        try:
            (home / "out").mkdir(mode=0o700, parents=True)
            record = {"id": run, "tool": tool.slug, "input": label, "state": "working", "message": "Starting", "fraction": 0.0, "error": "",
                      "started": now().isoformat(timespec="seconds"), "pid": os.getpid()}
            state.save(home / "run.json", record)
            files = gather(home / "in")
            tool.check(files)
            tool.opts(options)
        except BaseException:
            with self.lock:
                del self.live[run]
            shutil.rmtree(home, ignore_errors=True)
            raise
        began = time.monotonic()

        def step(message: str, fraction: float) -> None:
            if time.monotonic() - began > MAX_SECONDS:
                raise UserError("This took longer than 30 minutes, so it was stopped.")
            record.update(message=message, fraction=round(fraction, 3))
            state.save(home / "run.json", record)

        ctx._on_step = step

        def work() -> None:
            try:
                tool.execute(files, home / "out", options, ctx)
                record.update(state="done", message="Finished", fraction=1.0)
            except Cancelled:
                record.update(state="cancelled", message="Cancelled")
            except UserError as error:
                record.update(state="failed", error=str(error))
            except Exception:
                traceback.print_exc(file=sys.stderr)
                record.update(state="failed", error="Something went wrong inside the tool. The details are in LanternKit's own log.")
            record["seconds"] = round(time.monotonic() - began, 1)
            with self.lock:
                state.save(home / "run.json", record)
                del self.live[run]
            self.done[run].set()

        threading.Thread(target=work, daemon=True).start()
        return run

    def wait(self, run: str, seconds: float, on_step: Callable[[str, float], None] | None = None) -> dict[str, Any]:
        until, last = time.monotonic() + seconds, None
        while True:
            record = self.read(run)
            if on_step and (record["message"], record["fraction"]) != last:
                last = (record["message"], record["fraction"])
                on_step(*last)
            left = until - time.monotonic()
            if record["state"] != "working" or left <= 0:
                return record
            event = self.done.get(run)
            event.wait(min(left, 0.25)) if event else time.sleep(min(left, 0.25))

    def cancel(self, run: str) -> dict[str, Any]:
        self.path(run)
        ctx = self.live.get(run)
        if ctx:
            ctx.cancel()
        return self.wait(run, 5 if ctx else 0)


def alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
        return bool(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


# --- approvals ---------------------------------------------------------------------------
class Approvals:
    """Requests that only a person can carry out.

    A request file never says “approved” in a way anything trusts. Approving means the trusted screen, or the person's
    own terminal, does the work itself, so editing the file gains nothing.
    """

    def __init__(self, runs: Runs):
        self.root, self.runs = state.folder("approvals"), runs

    def ask(self, kind: str, run: str, detail: dict[str, Any], preview: dict[str, Any], who: str) -> dict[str, Any]:
        waiting = [a for a in self.every() if a["state"] == "waiting"]
        for a in waiting:
            if (a["kind"], a["run"], a["detail"]) == (kind, run, detail):
                return a  # asking twice doesn't make two requests
        if len(waiting) >= 20:
            raise UserError("20 requests are already waiting. A person needs to answer some first.")
        record = {"id": secrets.token_hex(6), "kind": kind, "run": run, "tool": self.runs.read(run)["tool"], "detail": detail, "preview": preview,
                  "asked_by": who, "state": "waiting", "asked": now().isoformat(timespec="seconds"), "seal": self.seal(run)}
        state.save(self.root / f"{record['id']}.json", record)
        return record

    def seal(self, run: str) -> str:
        """Changes when any file in the result changes, so what's carried out is what was shown."""
        out, digest = self.runs.path(run) / "out", hashlib.sha256()
        for path in sorted(p for p in out.rglob("*") if p.is_file()):
            digest.update(path.relative_to(out).as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
        return digest.hexdigest()

    def read(self, key: str) -> dict[str, Any]:
        record = state.load(self.root / f"{key}.json") if re.fullmatch(r"[0-9a-f]{12}", key) else None
        if not record:
            raise UserError("There's no request with that ID.")
        if record["state"] == "waiting" and now() - dt.datetime.fromisoformat(record["asked"]) > dt.timedelta(hours=APPROVAL_HOURS):
            record["state"] = "expired"
        return record

    def every(self) -> list[dict[str, Any]]:
        return sorted((self.read(p.stem) for p in self.root.glob("[0-9a-f]*.json")), key=lambda a: a["asked"])

    def answer(self, key: str, yes: bool, workspace: Workspace | None = None) -> dict[str, Any]:
        """Only the trusted screens call this. It is not an operation, so no client can reach it."""
        claim = self.root / f"{key}.lock"
        record = self.read(key)
        try:
            os.close(os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            raise UserError("Someone is already answering this request.") from None
        try:
            record = self.read(key)
            if record["state"] != "waiting":
                raise UserError(f"This request is already {record['state']}.")
            if not yes:
                record["state"] = "denied"
            else:
                try:
                    if self.seal(record["run"]) != record["seal"]:
                        raise UserError("The result changed after this was asked for, so nothing was done. Ask for it again.")
                    record["done"] = self.export(record) if record["kind"] == "export" else self.apply(record)
                    record["state"] = "approved"
                except UserError as error:
                    record.update(state="failed", error=str(error))
            record["answered"] = now().isoformat(timespec="seconds")
            state.save(self.root / f"{key}.json", record)
            return record
        finally:
            claim.unlink(missing_ok=True)

    def export(self, record: dict[str, Any]) -> list[str]:
        out, root = self.runs.path(record["run"]) / "out", Path(record["detail"]["root"])
        target = Workspace([root]).destination("/".join((root.name, *record["detail"]["inside"])))
        names = record["detail"]["files"]
        allowed = set(Result.load(out).files)
        if not set(names) <= allowed:
            raise UserError("Those files aren't exports of this run.")
        clash = [n for n in names if (target / n).exists() or (target / n).is_symlink()]
        if clash:
            raise UserError(f"{target} already has {', '.join(clash)}. Nothing was copied, so nothing was overwritten.")
        target.mkdir(parents=True, exist_ok=True)
        written = []
        for name in names:
            with (out / name).open("rb") as source, (target / name).open("xb") as copy:
                shutil.copyfileobj(source, copy)
            written.append(str(target / name))
        return written

    def apply(self, record: dict[str, Any]) -> list[str]:
        out, tool = self.runs.path(record["run"]) / "out", registry.get(record["tool"])
        result = tool.act(out, record["detail"]["action"], record["detail"]["payload"], Ctx()).save(out)
        return [result.headline]


# --- operations --------------------------------------------------------------------------
@dataclass
class Operation:
    name: str
    title: str
    description: str
    properties: dict[str, Any]
    required: list[str]
    handler: Callable[[dict[str, Any], Caller], dict[str, Any]]
    changes: str = "nothing"  # nothing | result | asks
    tool: str = ""

    @property
    def schema(self) -> dict[str, Any]:
        return {"type": "object", "properties": self.properties, "required": self.required, "additionalProperties": False}


@dataclass
class Caller:
    who: str = "a local program"
    origin: Origin = Origin("client")
    on_step: Callable[[str, float], None] | None = None


class Service:
    def __init__(self, workspace: Workspace | None = None):
        self.workspace = workspace or Workspace([])
        self.runs = Runs()
        self.approvals = Approvals(self.runs)
        self.operations = {o.name: o for o in self._build()}

    def call(self, name: str, given: dict[str, Any] | None, caller: Caller | None = None) -> dict[str, Any]:
        operation = self.operations.get(name)
        if not operation:
            raise UserError(f"There's no operation called “{name[:60]}”.")
        given = given or {}
        wrong = next(iter(jsonschema.Draft202012Validator(operation.schema).iter_errors(given)), None)
        if wrong:
            raise UserError(f"{name}: {'.'.join(map(str, wrong.absolute_path)) or 'input'}: {wrong.message[:300]}")
        return bound(operation.handler(given, caller or Caller()))

    # building the list
    def _build(self) -> list[Operation]:
        run_only = {"run_id": RUN_ID}
        out = [
            Operation("lantern_tools", "List LanternKit tools", "What each tool does, what it takes, which local models are ready, and its limits.", {}, [], self._tools),
            Operation("lantern_files", "List shared files", "Files in the folders the person shared with LanternKit. Hidden files and links are left out.", {}, [], self._files),
            Operation("lantern_run_status", "Check a run", "State and progress of a run, and its result once it's done.", {**run_only, "wait_seconds": WAIT}, ["run_id"], self._status),
            Operation("lantern_run_cancel", "Cancel a run", "Stop a run that is still working. Nothing outside LanternKit's own folder is affected.", run_only, ["run_id"],
                      lambda a, c: self._view(self.runs.cancel(a["run_id"])), "result"),
            Operation("lantern_read_export", "Read an export", "Read part of a text export (Markdown, CSV, JSON, HTML) from a finished run.",
                      {**run_only, "name": {"type": "string", "maxLength": 200}, "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "Character to start at."},
                       "limit": {"type": "integer", "minimum": 1, "maximum": 20000, "default": 8000}}, ["run_id", "name"], self._read),
            Operation("lantern_request_export", "Ask to save exports", "Ask the person to let LanternKit copy a run's exports into a shared folder. Nothing is copied until "
                      "they approve it in LanternKit. You can't approve it yourself.",
                      {**run_only, "files": {"type": "array", "items": {"type": "string", "maxLength": 200}, "minItems": 1, "maxItems": 20},
                       "folder": {"type": "string", "maxLength": 500, "description": "Where to save, starting with a shared folder's name."}}, ["run_id", "files", "folder"], self._ask_export, "asks"),
            Operation("lantern_request_status", "Check a request", "Whether the person has answered a request.",
                      {"request_id": {"type": "string", "pattern": "^[0-9a-f]{12}$"}}, ["request_id"], lambda a, c: self._asked(self.approvals.read(a["request_id"]))),
        ]
        for tool in registry.every():
            out += self._for_tool(tool)
        out.append(Operation("outageloom_explain", "OutageLoom: explain with the person's local model",
                             "Ask the model the person connected to LanternKit for a cited explanation. Works only with a model on this computer; hosted models "
                             "cost money, so the person starts those themselves.", run_only, ["run_id"], self._explain, "result", "outageloom"))
        return out

    def _for_tool(self, tool: Tool) -> list[Operation]:
        file = {"type": "string", "maxLength": 1000}
        inputs = {i.key: {**({"type": "array", "items": file, "minItems": 1, "maxItems": 50} if i.multiple else file),
                          "description": f"{i.label} ({i.accept}). {i.help} Paths come from lantern_files."} for i in tool.inputs}
        kinds = {"number": {"type": "number"}, "bool": {"type": "boolean"}, "select": {"type": "string"}, "text": {"type": "string", "maxLength": 4000}}
        options = {o.key: {**kinds[o.kind], **({"enum": o.choices} if o.choices else {}), "default": o.default,
                           "description": f"{o.label}. {o.help}".strip()} for o in tool.options}
        limits = " Limits: " + " ".join(tool.limits[:2])
        out = [
            Operation(f"{tool.slug}_sample", f"{tool.name}: try the sample", f"Run {tool.name} on made-up data. {tool.sample}", {"wait_seconds": WAIT}, [],
                      lambda a, c: self._start(tool, tool.fixture, tool.sample_options, "made-up sample", a, c), "result", tool.slug),
            Operation(f"{tool.slug}_run", f"{tool.name}: run on shared files", f"{tool.tagline} Reads copies, never changes the originals.{limits}",
                      {**inputs, **options, "wait_seconds": WAIT}, [i.key for i in tool.inputs if i.required], lambda a, c: self._run(tool, a, c), "result", tool.slug),
        ]
        for action in tool.actions:
            note = {"look": "", "add": "", "decide": " This only proposes the change. A person reviews it in LanternKit and you can't approve it yourself."}[action.kind]
            out.append(Operation(f"{tool.slug}_{action.key}", f"{tool.name}: {action.title.lower()}", action.description + note, {"run_id": RUN_ID, **action.schema},
                                 ["run_id", *action.required], lambda a, c, action=action: self._act(tool, action, a, c),
                                 {"look": "nothing", "add": "result", "decide": "asks"}[action.kind], tool.slug))
        return out

    # handlers
    def _tools(self, given, caller) -> dict[str, Any]:
        return {"tools": [{"tool": t.slug, "name": t.name, "does": t.tagline, "takes": [f"{i.label} ({i.accept})" for i in t.inputs], "limits": t.limits,
                           "models": [{"name": models.CATALOGUE[k].name, "ready": models.installed(k)} for k in t.models],
                           "operations": [o.name for o in self.operations.values() if o.tool == t.slug]} for t in registry.every()],
                "planned": registry.PLANNED, "shared_folders": list(self.workspace.roots)}

    def _files(self, given, caller) -> dict[str, Any]:
        files, more = self.workspace.files()
        return {"shared_folders": list(self.workspace.roots), "files": files, "more_not_shown": more}

    def _start(self, tool, gather, options, label, given, caller) -> dict[str, Any]:
        run = self.runs.start(tool, gather, options, label)
        return self._view(self.runs.wait(run, given.get("wait_seconds", WAIT["default"]), caller.on_step))

    def _run(self, tool, given, caller) -> dict[str, Any]:
        wanted = {i.key: given[i.key] if i.multiple else [given[i.key]] for i in tool.inputs if i.key in given}

        def gather(folder: Path) -> dict[str, list[Path]]:
            files = {}
            for key, paths in wanted.items():
                if len({p.replace("\\", "/").rsplit("/", 1)[-1] for p in paths}) < len(paths):
                    raise UserError("Two of these files have the same name, so their events couldn't be told apart. Rename one.")
                files[key] = [self.workspace.copy_in(p, folder / key / str(n)) for n, p in enumerate(paths)]
            return files

        return self._start(tool, gather, {o.key: given[o.key] for o in tool.options if o.key in given}, ", ".join(p for v in wanted.values() for p in v)[:300], given, caller)

    def _status(self, given, caller) -> dict[str, Any]:
        return self._view(self.runs.wait(given["run_id"], given.get("wait_seconds", WAIT["default"]), caller.on_step))

    def _view(self, record: dict[str, Any]) -> dict[str, Any]:
        view = {"run_id": record["id"], "tool": record["tool"], "input": record["input"], "state": record["state"], "progress": record["fraction"], "message": record["message"]}
        if record["error"]:
            view["error"] = record["error"]
        if record["state"] == "done":
            result = Result.load(self.runs.path(record["id"]) / "out")
            view |= {"seconds": record["seconds"], "headline": result.headline, "facts": {k: v for k, v in result.facts}, "needs_a_person": result.uncertain,
                     "exports": result.files, **({"warning": result.warning} if result.warning else {}), "result": result.data}
        return view

    def _read(self, given, caller) -> dict[str, Any]:
        result = self.runs.result(given["run_id"])
        if given["name"] not in result.files or Path(given["name"]).suffix not in (".md", ".csv", ".json", ".html", ".txt", ".srt", ".vtt", ".js", ".py"):
            raise UserError(f"Choose a text export of this run: {', '.join(result.files)}.")
        text = (self.runs.path(given["run_id"]) / "out" / given["name"]).read_text("utf-8-sig")
        first, limit = given.get("offset", 0), given.get("limit", 8000)
        return {"name": given["name"], "text": text[first: first + limit], "offset": first, "total_characters": len(text), "more": first + limit < len(text)}

    def _ask_export(self, given, caller) -> dict[str, Any]:
        result = self.runs.result(given["run_id"])
        strange = [f for f in given["files"] if f not in result.files]
        if strange:
            raise UserError(f"This run has no export called {strange[0][:80]}. It has: {', '.join(result.files)}.")
        target = self.workspace.destination(given["folder"])
        root, rest = self.workspace.split(given["folder"])
        files = list(dict.fromkeys(given["files"]))
        return self._asked(self.approvals.ask("export", given["run_id"], {"files": files, "root": str(root), "inside": list(rest)}, {"copy": files, "to": str(target), **({"check_first": [result.warning, *result.uncertain[:20]]} if result.warning else {})}, caller.who))

    def _asked(self, record: dict[str, Any]) -> dict[str, Any]:
        view = {k: record[k] for k in ("state", "kind", "tool", "preview", "error", "done") if k in record}
        view |= {"request_id": record["id"], "run_id": record["run"]}
        if record["state"] == "waiting":
            view["next"] = "Ask the person to run `lanternkit approvals` in their own terminal, or open LanternKit and choose Requests."
        return view

    def _explain(self, given, caller) -> dict[str, Any]:
        from .ai import explain, profile

        record = profile.needed()
        if record["place"] != "local":
            raise UserError("The connected model is hosted and can cost money. Ask the person to run it themselves: lanternkit explain RUN_ID")
        self.runs.result(given["run_id"])
        if self.runs.read(given["run_id"])["tool"] != "outageloom":
            raise UserError("That run isn't an OutageLoom run.")
        explain.explain(registry.get("outageloom"), self.runs.path(given["run_id"]) / "out", record, Ctx())
        return self._view(self.runs.read(given["run_id"]))

    def _act(self, tool: Tool, action: Action, given, caller) -> dict[str, Any]:
        run = given["run_id"]
        self.runs.result(run)
        if self.runs.read(run)["tool"] != tool.slug:
            raise UserError(f"That run isn't a {tool.name} run.")
        out, payload = self.runs.path(run) / "out", {k: v for k, v in given.items() if k != "run_id"}
        if action.kind == "look":
            return tool.look(out, action.key, payload)
        if action.kind == "decide":
            return self._asked(self.approvals.ask("change", run, {"action": action.key, "payload": payload}, tool.preview(out, action.key, payload), caller.who))
        tool.act(out, action.key, {**payload, "origin": caller.origin}, Ctx()).save(out)
        return self._view(self.runs.read(run))


def bound(value: dict[str, Any], limit: int = MAX_REPLY) -> dict[str, Any]:
    """Shorten the longest lists until the reply fits, and say what was left out."""
    size = lambda v: len(json.dumps(v, ensure_ascii=False, default=str))
    if size(value) <= limit:
        return value
    value = json.loads(json.dumps(value, ensure_ascii=False, default=str))
    left_out: dict[str, int] = {}

    def lists(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                yield from lists(v, f"{path}.{k}" if path else str(k))
        elif isinstance(node, list):
            yield path, node
            for i, v in enumerate(node):
                yield from lists(v, f"{path}[{i}]")

    for _ in range(60):
        if size(value) <= limit:
            break
        path, longest = max(((p, n) for p, n in lists(value, "") if len(n) > 1), key=lambda x: size(x[1]), default=("", None))
        if longest is None:
            return {"too_long": f"The result is too long to show here ({size(value):,} characters). Read it with lantern_read_export.",
                    **{k: value[k] for k in ("run_id", "state", "headline", "exports") if k in value}}
        drop = max(1, len(longest) // 3)
        del longest[-drop:]
        left_out[path] = left_out.get(path, 0) + drop
    return {**value, "left_out": {k: f"{n} more, read the exports for all of them" for k, n in left_out.items()}}


def describe_all(approvals: Approvals) -> dict[str, Any]:
    shown = ("id", "kind", "asked_by", "asked", "state", "preview", "error", "done")
    found = [{**{k: a[k] for k in shown if k in a}, "tool": registry.get(a["tool"]).name} for a in approvals.every()]
    return {"waiting": [a for a in found if a["state"] == "waiting"], "answered": [a for a in found if a["state"] != "waiting"][-20:][::-1]}


def describe(approval: dict[str, Any]) -> str:
    """Plain text for the terminal, with control characters removed so a file name can't redraw the screen."""
    text = json.dumps(approval["preview"], indent=2, ensure_ascii=False)
    return "".join(c if c == "\n" or c.isprintable() else "�" for c in text)


