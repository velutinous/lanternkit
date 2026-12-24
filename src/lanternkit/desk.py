"""What the three workflow screens call: recipes with a pause for approval, evidence search, and model comparison.

Everything works inside the web app's own temporary folder. Nothing here contacts a model or another computer.
"""
from __future__ import annotations

import secrets
import shutil
import threading
import traceback
from pathlib import Path
from typing import Any

from . import compare, evidence, flows
from .core.tool import Ctx, UserError

SHOWN = {".md", ".txt", ".csv", ".json", ".log"}
MOST_SHOWN = 20_000


def safe_name(name: str) -> str:
    name = Path(name.replace("\\", "/")).name
    if name in ("", ".", "..") or name.startswith("."):
        raise UserError("That file can't be added here.")
    return name


class Run:
    """One workflow run. The steps work in a background thread; the page asks how far it has got."""

    def __init__(self, root: Path, recipe: str):
        if recipe not in flows.RECIPES:
            raise UserError("Choose a workflow first.")
        self.id, self.recipe = secrets.token_hex(8), recipe
        self.base = root / "flows" / self.id
        self.folder, self.given = self.base / "run", self.base / "given"
        self.given.mkdir(parents=True)
        self.busy, self.message, self.fraction, self.error = False, "", 0.0, ""
        self.lock = threading.Lock()

    def add(self, key: str, name: str, body: bytes) -> None:
        if key not in flows.RECIPES[self.recipe].inputs or self.folder.exists():
            raise UserError("That file can't be added here.")
        (self.given / key).mkdir(exist_ok=True)
        (self.given / key / safe_name(name)).write_bytes(body)

    def go(self, work) -> None:
        with self.lock:
            if self.busy:
                raise UserError("This is still working.")
            self.busy, self.error, self.message, self.fraction = True, "", "Starting", 0.0

        def step(message: str, fraction: float) -> None:
            self.message, self.fraction = message, fraction

        def run() -> None:
            try:
                work(Ctx(step))
            except UserError as error:
                self.error = str(error)
            except Exception:
                traceback.print_exc()
                self.error = "Something went wrong inside the workflow. The details are in the terminal window."
            finally:
                self.busy = False

        threading.Thread(target=run, daemon=True).start()

    def start(self, sample: bool) -> None:
        if self.folder.exists():
            raise UserError("This run has already started.")
        inputs = None if sample else {p.name: sorted(p.iterdir()) for p in sorted(self.given.iterdir())}
        self.go(lambda ctx: flows.start(self.recipe, self.folder, inputs, ctx))

    def approve(self) -> None:
        """Only the page's own button reaches this, with the app's token. No tool or model can call it."""
        flow = flows.Flow(self.folder)
        if not flow.state or flow.state["state"] != "waiting for a person":
            raise UserError("Nothing is waiting for approval.")
        self.go(lambda ctx: flows.resume(self.folder, approve=True, who="a person in the web app", ctx=ctx))

    def retry(self) -> None:
        self.go(lambda ctx: flows.resume(self.folder, ctx=ctx))

    def view(self) -> dict[str, Any]:
        recipe = flows.RECIPES[self.recipe]
        seen: dict[str, Any] = {"id": self.id, "recipe": self.recipe, "workflow": recipe.title, "busy": self.busy, "message": self.message, "fraction": self.fraction,
                                "error": self.error, "state": "not started", "steps": [{"step": s.title, "state": "waiting"} for s in recipe.steps], "exported": []}
        flow = flows.Flow(self.folder) if (self.folder / "flow.json").exists() else None
        if not flow or not flow.state:
            return seen
        made = flow.view()
        seen.update(state=made["state"], steps=[{"key": s.key, "kind": s.kind, **shown} for s, shown in zip(recipe.steps, made["steps"])], log=flow.state["log"][-12:])
        for step, shown in zip(recipe.steps, seen["steps"]):
            out = self.folder / "steps" / step.key
            shown["files"] = [self.peek(out / name, f"steps/{step.key}/{name}") for name in step.gives if (out / name).is_file()] if shown["state"] == "done" else []
        if made["export"]:
            seen["exported"] = sorted(p.name for p in (self.folder / "export").iterdir())
        return seen

    @staticmethod
    def peek(path: Path, link: str) -> dict[str, Any]:
        text = path.read_text("utf-8", "replace") if path.suffix.lower() in SHOWN and path.stat().st_size <= MOST_SHOWN else None
        return {"name": path.name, "link": link, "text": text}


class Shelf:
    """The evidence screen's files and index. Removing a file re-indexes, so it stops being found."""

    def __init__(self, root: Path):
        self.files, self.index = root / "evidence" / "files", root / "evidence" / "index"
        self.files.mkdir(parents=True)
        self.lock = threading.Lock()

    def refresh(self) -> dict[str, Any]:
        with self.lock:
            store = evidence.Store(self.index)
            counts = store.update([self.files])
            names = sorted(f["name"] for f in store.record["files"].values())
            return {"files": names, "pieces": sum(len(f["pieces"]) for f in store.record["files"].values()), "last": counts}

    def sample(self) -> dict[str, Any]:
        from .tools import retrievallab

        shutil.rmtree(self.files)
        retrievallab.made_up(self.files, 0, "A", "sample")
        (self.files / "questions.csv").unlink(missing_ok=True)
        return {**self.refresh(), "try": ["How often do I get a new laptop?", "What is the minimum password length?", "What is the capital of Mongolia?"]}

    def add(self, name: str, body: bytes) -> dict[str, Any]:
        name = safe_name(name)
        if Path(name).suffix.lower() not in evidence.TYPES:
            raise UserError(f"That type of file can't be searched. Use one of: {', '.join(sorted(evidence.TYPES))}.")
        (self.files / name).write_bytes(body)
        return self.refresh()

    def remove(self, name: str) -> dict[str, Any]:
        target = self.files / safe_name(name)
        if not target.is_file():
            raise UserError("That file isn't in the index.")
        target.unlink()
        return self.refresh()

    def search(self, question: str) -> dict[str, Any]:
        with self.lock:
            found = evidence.Store(self.index).search(question, 5)
        for hit in found["results"]:
            del hit["path"]  # the page has no use for a path on disk
        return found


def compared(root: Path, recorded: bytes | None) -> dict[str, Any]:
    """Score recorded answers. The sample is made up and says so; no model is called either way."""
    out = root / "compare" / secrets.token_hex(8)
    out.mkdir(parents=True)
    if recorded is None:
        source, note = compare.sample(out / "input"), "Made-up recorded answers from pretend models. No model was called."
    else:
        (out / "input").mkdir()
        source, note = out / "input" / "recorded.csv", "Recorded answers from your file. No model was called."
        source.write_bytes(recorded)
    rows = compare.read_recorded(source)
    if not rows:
        raise UserError("That file has no rows.")
    summary = compare.summarise(rows, {})
    compare.write(out, rows, summary, note)
    return {"id": out.name, "source": note, **summary, "files": ["report.html", "summary.csv", "runs.csv", "comparison.json"]}


def recipes() -> list[dict[str, Any]]:
    return [{"key": r.key, "title": r.title, "about": r.about, "inputs": r.inputs, "steps": [{"title": s.title, "kind": s.kind} for s in r.steps]} for r in flows.RECIPES.values()]

