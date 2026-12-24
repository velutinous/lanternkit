"""Workflows: several tools run one after another, with a saved checkpoint after every step and a stop for a person before anything is exported.

A workflow never sends anything anywhere. Its last step copies files into an export folder on this computer, once.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import random
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import registry
from .core import sensitive, state
from .core.tool import Ctx, UserError

KINDS = ("tool", "work", "approve", "export")
SAFE_TO_REPEAT = ("tool", "work")  # these only write inside their own step folder


@dataclass
class Step:
    key: str
    title: str
    kind: str
    tool: str = ""  # for kind "tool": the tool's slug. For "work": the name of a built-in function
    takes: dict[str, list[str]] = field(default_factory=dict)  # input name -> "input:name" or "step:file"
    gives: dict[str, str] = field(default_factory=dict)  # file name -> what it is: table, text, data, report
    options: dict[str, Any] = field(default_factory=dict)
    only_if: str = ""  # "step.key" that must be truthy in that step's result data, or "!step.key"
    retries: int = 0


@dataclass
class Recipe:
    key: str
    title: str
    about: str
    inputs: dict[str, str]  # name -> kind of file
    steps: list[Step]
    sample: Callable[[Path], dict[str, list[Path]]] | None = None

    def check(self) -> None:
        """Every step must get what it needs, of the right kind, from an input or an earlier step."""
        made: dict[str, dict[str, str]] = {}
        for step in self.steps:
            if step.kind not in KINDS:
                raise UserError(f"Step “{step.key}” has an unknown kind, “{step.kind}”.")
            if step.retries and step.kind not in SAFE_TO_REPEAT:
                raise UserError(f"Step “{step.key}” can't be retried. Only steps that write nothing outside their own folder can.")
            if step.kind == "tool":
                tool = registry.get(step.tool)
                unknown = set(step.takes) - {i.key for i in tool.inputs}
                if unknown:
                    raise UserError(f"Step “{step.key}” gives {tool.name} an input it doesn't have: {', '.join(sorted(unknown))}.")
            for sources in step.takes.values():
                for source in sources:
                    where, _, name = source.partition(":")
                    if where == "input" and name not in self.inputs or where != "input" and name not in made.get(where, {}):
                        raise UserError(f"Step “{step.key}” needs “{source}”, which nothing before it provides.")
            if step.only_if and step.only_if.lstrip("!").split(".")[0] not in made:
                raise UserError(f"Step “{step.key}” depends on a step that doesn't come before it.")
            made[step.key] = step.gives


class Stop(Exception):
    """Used by tests to break a run at a chosen moment, the way a crash would."""


class Flow:
    def __init__(self, folder: Path):
        self.folder = folder
        self.file = folder / "flow.json"
        self.state: dict[str, Any] = state.load(self.file) or {}

    @classmethod
    def begin(cls, recipe: Recipe, inputs: dict[str, list[Path]], folder: Path) -> Flow:
        recipe.check()
        if folder.exists() and any(folder.iterdir()):
            raise UserError(f"{folder} already has files in it. Choose a new folder, or use “resume” to carry on.")
        missing = [name for name in recipe.inputs if not inputs.get(name)]
        if missing:
            raise UserError(f"This workflow needs: {', '.join(missing)}.")
        (folder / "inputs").mkdir(parents=True)
        kept = {}
        for name, paths in inputs.items():
            if name not in recipe.inputs:
                raise UserError(f"This workflow has no input called “{name}”.")
            (folder / "inputs" / name).mkdir()
            kept[name] = [str(shutil.copy2(p, folder / "inputs" / name / p.name)) for p in paths]  # work on copies, never the originals
        flow = cls(folder)
        flow.state = {"recipe": recipe.key, "state": "ready", "inputs": kept, "steps": {s.key: {"state": "waiting"} for s in recipe.steps}, "exports": {}, "log": []}
        flow.save("Started")
        return flow

    def save(self, note: str = "") -> None:
        if note:
            self.state["log"].append({"at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "note": note})
        state.save(self.file, self.state)

    def source(self, text: str) -> Path:
        where, _, name = text.partition(":")
        return [Path(p) for p in self.state["inputs"][name]] if where == "input" else [self.folder / "steps" / where / name]

    def run(self, approve: bool = False, who: str = "", ctx: Ctx | None = None, crash_after: str = "") -> dict[str, Any]:
        """Carry on from the last checkpoint. Stops at an approval step unless a person has approved it."""
        recipe = RECIPES[self.state["recipe"]]
        ctx = ctx or Ctx()
        for n, step in enumerate(recipe.steps):
            mine = self.state["steps"][step.key]
            if mine["state"] in ("done", "skipped"):
                continue
            ctx.step(step.title, n / len(recipe.steps))
            if step.only_if:
                name, _, key = step.only_if.lstrip("!").partition(".")
                found = bool(self.state["steps"][name].get("data", {}).get(key))
                if found == step.only_if.startswith("!"):
                    mine.update(state="skipped", why=f"Not needed: {step.only_if}")
                    self.save(f"Skipped “{step.title}”")
                    continue
            if step.kind == "approve":
                if not approve:
                    mine["state"] = "asking"
                    self.state["state"] = "waiting for a person"
                    self.save(f"Paused at “{step.title}”")
                    return self.view()
                mine.update(state="done", by=who or "a person at this computer")
                approve = False  # one yes approves one step
                self.save(f"Approved “{step.title}”")
                continue
            if step.kind == "export":
                self.export(step, crash_after == step.key)
                continue
            out = self.folder / "steps" / step.key
            for attempt in range(step.retries + 1):
                shutil.rmtree(out, ignore_errors=True)  # a half-finished attempt is thrown away, so a step never builds on its own leftovers
                out.mkdir(parents=True)
                try:
                    files = {name: [p for s in sources for p in self.source(s)] for name, sources in step.takes.items()}
                    if step.kind == "tool":
                        tool = registry.get(step.tool)
                        result = tool.execute(files, out, {**tool.sample_options, **step.options} if self.state.get("sample") else step.options, ctx)
                        mine.update(headline=result.headline, doubts=result.uncertain[:8], data=brief(result.data))
                    else:
                        mine.update(WORK[step.tool](files, out, self.state["steps"]))
                    break
                except UserError as error:
                    return self.fail(step, str(error))
                except Stop:
                    raise
                except Exception as error:  # noqa: BLE001 - anything unexpected is recorded, and retried if the step allows
                    if attempt == step.retries:
                        return self.fail(step, f"{type(error).__name__}: {error}")
            mine.update(state="done", attempts=attempt + 1)
            self.save(f"Finished “{step.title}”")
            if crash_after == step.key:
                raise Stop(step.key)
        self.state["state"] = "finished"
        self.save("Finished")
        return self.view()

    def fail(self, step: Step, why: str) -> dict[str, Any]:
        self.state["steps"][step.key].update(state="failed", error=why)
        self.state["state"] = "failed"
        self.save(f"“{step.title}” failed: {why}")
        return self.view()

    def export(self, step: Step, crash: bool) -> None:
        """Copy the chosen files into the export folder exactly once, however many times the run is resumed."""
        mine, target = self.state["steps"][step.key], self.folder / "export"
        files = [p for sources in step.takes.values() for s in sources for p in self.source(s)]
        marks = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
        already = target.exists() and {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in target.iterdir()} == marks
        if step.key not in self.state["exports"] and not already:
            staging = self.folder / ".export-staging"
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir()
            for p in files:
                shutil.copy2(p, staging / p.name)
            shutil.rmtree(target, ignore_errors=True)
            staging.rename(target)  # the folder appears whole or not at all
        if crash:
            raise Stop(step.key)  # the files are out, the checkpoint isn't written yet
        self.state["exports"].setdefault(step.key, {"files": marks, "times_written": 1})  # written by this attempt or by the one that crashed, never both
        mine.update(state="done", files=sorted(marks), note="Found already exported, so nothing was written again." if already else "")
        self.save(f"Exported {len(marks)} files to {target}")

    def view(self) -> dict[str, Any]:
        recipe = RECIPES[self.state["recipe"]]
        return {"workflow": recipe.title, "state": self.state["state"], "folder": str(self.folder),
                "steps": [{"step": s.title, **{k: v for k, v in self.state["steps"][s.key].items() if k != "data"}} for s in recipe.steps],
                "export": str(self.folder / "export") if self.state["exports"] else None,
                "next": {"waiting for a person": f"Look at the files in {self.folder / 'steps'}, then: lanternkit workflow approve {self.folder}",
                         "failed": f"Fix the problem, then: lanternkit workflow resume {self.folder}", "finished": "Nothing. The export folder is ready and nothing was sent anywhere."}.get(self.state["state"], "")}


def brief(data: dict[str, Any]) -> dict[str, Any]:
    """Keep the small facts later steps branch on, not the whole result."""
    return {k: v if isinstance(v, (bool, int, float, str)) or v is None else len(v) for k, v in data.items()}


# built-in work ------------------------------------------------------------------------------------------------------

def redact(files: dict[str, list[Path]], out: Path, steps: dict[str, Any]) -> dict[str, Any]:
    """Mask personal details in text files. This runs on this computer, before any other step sees the text."""
    counts: dict[str, int] = {}
    for path in files["texts"]:
        text = path.read_text("utf-8-sig", errors="replace")
        for hit in sorted(sensitive.find(text), key=lambda h: -h.start):
            counts[hit.kind] = counts.get(hit.kind, 0) + 1
            text = f"{text[: hit.start]}[{hit.kind.lower()}]{text[hit.end:]}"
        (out / path.name).write_text(text, "utf-8")
    total = sum(counts.values())
    return {"headline": f"{total} personal detail{'s' if total != 1 else ''} masked in {len(files['texts'])} file{'s' if len(files['texts']) != 1 else ''}.", "data": {"masked": total},
            "doubts": [f"{n} × {kind.lower()}" for kind, n in sorted(counts.items())] + ["Masking can miss things. Read the text before you share it."]}


def draft(files: dict[str, list[Path]], out: Path, steps: dict[str, Any]) -> dict[str, Any]:
    """A reply built only from what the earlier steps found. Every statement carries the ticket or event it came from."""
    problem = files["problem"][0].read_text("utf-8").strip()
    matches = [m for m in json.loads(files["matches"][0].read_text("utf-8")) if m.get("suitable")] if files.get("matches") else []
    timeline = json.loads(files["timeline"][0].read_text("utf-8")).get("data", {}) if files.get("timeline") else {}
    ideas = timeline.get("ideas", [])
    lines = ["# Draft reply", "", "_A person has to read, correct and send this. Nothing here was sent._", "", "## What was reported", "", problem, "", "## What we found", ""]
    cited = []
    if ideas and not timeline.get("unknown"):
        top = ideas[0]
        lines.append(f"- The best-supported explanation is: {top['text']} [{top['event']}, {top['cite']}].")
        cited.append(top["event"])
        for reason in top.get("for", [])[:3]:
            lines.append(f"  - {reason['text']} [{reason['event']}, {reason['cite']}].")
            cited.append(reason["event"])
        lines.append("- This is a likely explanation, not a proven cause.")
    else:
        lines.append("- The logs don't show a cause. We are still looking.")
    for match in matches[:2]:
        lines.append(f"- A similar problem was solved before: “{match['title']}”. The fix then was: {match['fix']} [{match['ticket']}, row {match['row']}].")
        cited.append(match["ticket"])
    if not matches:
        lines.append("- No solved ticket is close enough to suggest a fix from.")
    lines += ["", "## Suggested wording", "", "Thank you for telling us. " + ("We found a likely cause and have acted on it. " if ideas and not timeline.get("unknown") else "We are investigating. ") + "We will write again when we have confirmed it.", ""]
    (out / "draft.md").write_text("\n".join(lines), "utf-8")
    (out / "citations.json").write_text(json.dumps(cited), "utf-8")
    return {"headline": f"Draft written with {len(cited)} citations.", "data": {"citations": len(cited)}, "doubts": ["The draft is a starting point. Check each citation before sending."]}


def table_for_drift(files: dict[str, list[Path]], out: Path, steps: dict[str, Any]) -> dict[str, Any]:
    """Keep the joined rows that matched, without the column that says so, ready to compare with an earlier import."""
    with files["joined"][0].open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    keep = [n for n, name in enumerate(rows[0]) if name != "Match"]
    body = [[row[n] for n in keep] for row in rows[1:] if row and row[0].startswith("Matched")]
    with (out / "this-order.csv").open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows([[rows[0][n] for n in keep], *body])
    left = len(rows) - 1 - len(body)
    return {"headline": f"{len(body)} joined rows kept for comparison.", "data": {"rows": len(body)}, "doubts": [f"{left} row{'s' if left != 1 else ''} without a sure match {'were' if left != 1 else 'was'} left out. See the join step."] if left else []}


WORK: dict[str, Callable[[dict[str, list[Path]], Path, dict[str, Any]], dict[str, Any]]] = {"redact": redact, "draft": draft, "table_for_drift": table_for_drift}


# made-up samples ----------------------------------------------------------------------------------------------------

def support_sample(folder: Path) -> dict[str, list[Path]]:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "new-ticket.txt").write_text("Platform: Web\nVersion: 4.2\n\nCheckout just spins and never finishes since about half past ten. Two orders failed.\n"
                                           "Please call me back on 020 7946 0155 or write to dana.whitfield@example.test\n\nThanks,\nDana Whitfield\n", "utf-8")
    solved = registry.get("casecompass").fixture(folder / "solved")["tickets"][0]
    with solved.open("a", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerow(["T-190", "Checkout spins and orders fail", "Checkout never finishes and orders time out after a settings change to the orders service.", "Web", "4.2", "Verified",
                                     "Undo the last change to the orders service and check its database pool size."])
    logs = registry.get("outageloom").fixture(folder / "logs")["files"]
    return {"ticket": [folder / "new-ticket.txt"], "solved": [solved], "logs": logs}


def scans_sample(folder: Path) -> dict[str, list[Path]]:
    from .tools.celltether import PARTS

    folder.mkdir(parents=True, exist_ok=True)
    rng = random.Random(4)
    scan = registry.get("celltether").fixture(folder / "scan")["scans"]
    parts = [(f"P-{1040 + 7 * n:05d}", name, price) for n, (name, _, price) in enumerate(PARTS)]
    with (folder / "catalogue.csv").open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows([["Part number", "Supplier", "List price"], *[[code, rng.choice(["Harbour Tools", "Northgate Fixings"]), f"{price:.2f}"] for code, _, price in parts]])
    rows = []
    for _ in range(3):  # three earlier orders, typed in by hand at the time
        for code, name, price in parts:
            qty = max(1, round(next(q for item, q, _ in PARTS if item == name) * rng.uniform(0.7, 1.3)))
            rows.append([code, name, qty, f"{price:.2f}", f"{qty * price:.2f}", code, "Harbour Tools", f"{price:.2f}"])
    with (folder / "earlier-orders.csv").open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows([["Part no.", "Item", "Qty", "Unit price", "Amount", "Part number", "Supplier", "List price"], *rows])
    return {"scans": scan, "catalogue": [folder / "catalogue.csv"], "earlier": [folder / "earlier-orders.csv"]}


RECIPES = {r.key: r for r in [
    Recipe("support", "Support ticket to cited draft", "Mask personal details, look for a solved ticket like it, build a timeline from the logs, and write a draft reply that cites both. A person approves before anything is exported.",
           {"ticket": "text", "solved": "table", "logs": "files"},
           [Step("redact", "Mask personal details on this computer", "work", "redact", {"texts": ["input:ticket"]}, {"new-ticket.txt": "text"}, retries=1),
            Step("similar", "Look for solved tickets like it", "tool", "casecompass", {"problem": ["redact:new-ticket.txt"], "tickets": ["input:solved"]}, {"matches.json": "data", "suggested-fixes.md": "text"}, retries=1),
            Step("timeline", "Build a timeline from the logs", "tool", "outageloom", {"files": ["input:logs"]}, {"result.json": "data", "incident.md": "text", "timeline.csv": "table"}, retries=1),
            Step("draft", "Write a draft that cites its sources", "work", "draft", {"problem": ["redact:new-ticket.txt"], "matches": ["similar:matches.json"], "timeline": ["timeline:result.json"]}, {"draft.md": "text", "citations.json": "data"}),
            Step("review", "A person reads the draft", "approve"),
            Step("export", "Copy the approved draft to the export folder", "export", takes={"files": ["draft:draft.md", "timeline:incident.md", "similar:suggested-fixes.md"]})], support_sample),
    Recipe("scans", "Scanned order to checked table", "Read a table from scanned pages, join it to the catalogue, compare it with earlier orders, and export once a person has looked.",
           {"scans": "pages", "catalogue": "table", "earlier": "table"},
           [Step("read", "Read the table from the scan", "tool", "celltether", {"scans": ["input:scans"]}, {"table.csv": "table"}, retries=1),
            Step("join", "Join it to the catalogue", "tool", "gridstitch", {"left": ["read:table.csv"], "right": ["input:catalogue"]}, {"joined.csv": "table", "undo-log.json": "data"}, retries=1),
            Step("tidy", "Keep the rows that joined", "work", "table_for_drift", {"joined": ["join:joined.csv"]}, {"this-order.csv": "table"}),
            Step("compare", "Compare with earlier orders", "tool", "importdrift", {"before": ["input:earlier"], "after": ["tidy:this-order.csv"]}, {"changes.csv": "table", "report.html": "report"}, retries=1),
            Step("review", "A person checks the doubts", "approve"),
            Step("export", "Copy the checked table to the export folder", "export", takes={"files": ["tidy:this-order.csv", "compare:changes.csv", "join:undo-log.json"]})], scans_sample),
]}


def start(recipe: str, folder: Path, inputs: dict[str, list[Path]] | None = None, ctx: Ctx | None = None) -> dict[str, Any]:
    if recipe not in RECIPES:
        raise UserError(f"There's no workflow called “{recipe}”. Choose from: {', '.join(RECIPES)}.")
    sample = inputs is None
    if sample:
        import tempfile

        inputs = RECIPES[recipe].sample(Path(tempfile.mkdtemp(prefix="lanternkit-flow-")))
    flow = Flow.begin(RECIPES[recipe], inputs, folder)
    flow.state["sample"] = sample
    return flow.run(ctx=ctx)


def resume(folder: Path, approve: bool = False, who: str = "", ctx: Ctx | None = None) -> dict[str, Any]:
    flow = Flow(folder)
    if not flow.state:
        raise UserError(f"{folder} isn't a workflow folder.")
    if flow.state["state"] == "finished":
        return flow.view()
    for step in flow.state["steps"].values():
        if step["state"] == "failed":
            step["state"] = "waiting"
    return flow.run(approve=approve, who=who, ctx=ctx)
