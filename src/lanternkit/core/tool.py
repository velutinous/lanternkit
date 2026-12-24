"""The contract every tool implements: inputs in, evidence-backed result and exports out."""
from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


class UserError(Exception):
    """A problem the person can fix. The message says what happened and what to do."""


class Cancelled(Exception):
    pass


class Ctx:
    """Progress and cancellation, shared by the CLI and the web UI."""

    def __init__(self, on_step: Callable[[str, float], None] | None = None):
        self._cancel = threading.Event()
        self._on_step = on_step or (lambda message, fraction: None)

    def cancel(self) -> None:
        self._cancel.set()

    def step(self, message: str, fraction: float) -> None:
        if self._cancel.is_set():
            raise Cancelled()
        self._on_step(message, max(0.0, min(1.0, fraction)))


@dataclass
class Input:
    key: str
    label: str
    accept: str
    help: str = ""
    multiple: bool = False
    required: bool = True


@dataclass
class Option:
    key: str
    label: str
    kind: str = "text"  # text | number | bool | select
    default: Any = ""
    choices: list[str] = field(default_factory=list)
    help: str = ""


@dataclass
class Result:
    headline: str
    facts: list[tuple[str, str]] = field(default_factory=list)
    uncertain: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    view: str = "report.html"
    data: dict[str, Any] = field(default_factory=dict)
    warning: str = ""  # shown before export; the person has to say they've checked

    def save(self, out: Path) -> Result:
        (out / "result.json").write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), "utf-8")
        return self

    @classmethod
    def load(cls, out: Path) -> Result:
        return cls(**json.loads((out / "result.json").read_text("utf-8")))


@dataclass
class Action:
    """Something that can be done with a finished result.

    `look` only reads. `add` changes LanternKit's own copy of the result, after checks. `decide` is a judgement
    that belongs to a person, so an AI client can only propose it.
    """
    key: str
    title: str
    description: str
    schema: dict[str, Any] = field(default_factory=dict)  # JSON Schema properties
    required: list[str] = field(default_factory=list)
    kind: str = "look"  # look | add | decide


Files = dict[str, list[Path]]


@dataclass
class Case:
    """One made-up example on a tool's demo page. Every tool has at least a normal one and a tricky one."""
    key: str
    title: str
    about: str  # what to look for
    expect: str  # a pattern the headline, facts, doubts or error must match; the demo checks use it
    stops: bool = False  # the right answer is a clear refusal
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class Edit:
    """A change worth trying in the first example. Shown on the demo page and run by the demo checks."""
    input: str
    find: str
    replace: str
    about: str
    expect: str
    number: int = 0  # which file of that input


class Tool:
    slug = ""
    name = ""
    tagline = ""
    sample = ""  # one sentence describing the bundled synthetic sample
    models: tuple[str, ...] = ()
    method: tuple[str, str] = ("", "")  # what local models do, and what fixed rules do
    untested: str = ""  # what nobody has checked yet
    inputs: list[Input] = []
    options: list[Option] = []
    actions: list[Action] = []
    limits: list[str] = []
    sample_options: dict[str, Any] = {}
    cases: list[Case] = []
    edit: Edit | None = None  # tools that read pictures have none, so they need a third example instead

    def fixture(self, folder: Path) -> Files:
        """Write the synthetic sample files and return them as inputs."""
        raise NotImplementedError

    def case(self, folder: Path, key: str) -> Files:
        """Write the files of one example. The first is the sample; tools add the rest."""
        raise UserError(f"{self.name} has no example called “{key}”.")

    def load_case(self, folder: Path, key: str) -> Files:
        if key not in {c.key for c in self.cases}:
            raise UserError(f"{self.name} has no example called “{key[:40]}”.")
        folder.mkdir(parents=True, exist_ok=True)
        return self.fixture(folder) if key == self.cases[0].key else self.case(folder, key)

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        raise NotImplementedError

    def act(self, out: Path, action: str, payload: dict[str, Any], ctx: Ctx) -> Result:
        """Apply an `add` or `decide` action to LanternKit's copy of a result."""
        raise UserError("This tool has no corrections to apply.")

    def look(self, out: Path, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Answer a `look` action. Must not write anything."""
        raise UserError("This tool has nothing more to look up.")

    def preview(self, out: Path, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Describe exactly what a `decide` action would change, for the person who approves it."""
        return payload

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        """Measure on held-out examples against a non-AI baseline."""
        raise NotImplementedError

    # helpers -----------------------------------------------------------------
    def opts(self, given: dict[str, Any] | None = None) -> dict[str, Any]:
        merged = {o.key: o.default for o in self.options}
        for key, value in (given or {}).items():
            spec = next((o for o in self.options if o.key == key), None)
            if spec is None:
                raise UserError(f"{self.name} has no option called “{key}”.")
            if spec.kind == "number":
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    raise UserError(f"{spec.label} needs a number, not “{value}”.") from None
            elif spec.kind == "bool":
                value = value in (True, "true", "1", "yes", "on")
            elif spec.kind == "select" and value not in spec.choices:
                raise UserError(f"{spec.label} must be one of: {', '.join(spec.choices)}.")
            merged[key] = value
        return merged

    def check(self, files: Files) -> None:
        for spec in self.inputs:
            given = files.get(spec.key, [])
            if spec.required and not given:
                raise UserError(f"Add a file for “{spec.label}”.")
            if len(given) > 1 and not spec.multiple:
                raise UserError(f"“{spec.label}” takes one file.")
            allowed = [a.strip().lower() for a in spec.accept.split(",") if a.strip()]
            for path in given:
                if not path.exists():
                    raise UserError(f"Can't find {path}.")
                if allowed and path.is_file() and path.suffix.lower() not in allowed:
                    raise UserError(f"“{spec.label}” takes {', '.join(allowed)} files, not {path.name}.")

    def execute(self, files: Files, out: Path, given: dict[str, Any] | None, ctx: Ctx) -> Result:
        self.check(files)
        out.mkdir(parents=True, exist_ok=True)
        return self.run(files, out, self.opts(given), ctx).save(out)
