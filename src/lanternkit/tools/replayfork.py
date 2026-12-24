"""ReplayFork: line up two recorded runs of an AI's tool calls, find where they part, and replay one against the other's recordings.

It only reads recordings. No tool in a trace is ever called.
"""
from __future__ import annotations

import csv
import json
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .. import models
from ..core import report as r
from ..core import sensitive
from ..core.tool import Case, Ctx, Edit, Files, Input, Option, Result, Tool, UserError

VOLATILE = re.compile(r"(?i)^(request|trace|span|call|correlation|session|run)[_-]?id$|^(ts|time|timestamp|created(_at)?|at|nonce|attempt|retry)$")
KEYED = re.compile(r"(?i)idempot|dedup")
DOES = {"create", "send", "update", "delete", "remove", "post", "put", "patch", "pay", "write", "set", "add", "insert", "cancel", "close", "issue", "transfer", "approve", "publish", "notify",
        "reserve", "submit", "grant", "revoke", "reset", "rename", "upload", "merge", "deploy", "execute", "charge", "book", "store", "apply", "assign", "escalate"}
ASKS = {"get", "list", "search", "lookup", "find", "read", "fetch", "check", "query", "describe", "show", "count", "view"}
MOST = 1000
STOPS = ["At the first repeated write", "At the first call with no recording", "Never"]


@dataclass
class Call:
    step: int
    id: str
    parent: str
    tool: str
    args: dict[str, Any]
    result: Any = None
    error: bool = False
    write: bool = False
    declared: bool = False
    repeats: int = 0  # the earlier step this one repeats exactly
    key: str = ""

    @property
    def words(self) -> str:
        return " ".join(w.lower() for w in re.findall(r"[A-Za-z][a-z]+|[A-Z]+(?![a-z])", self.tool))


def read(path: Path) -> list[Call]:
    text = path.read_text("utf-8-sig", errors="replace")
    try:
        items = json.loads(text)
        items = items if isinstance(items, list) else [items]
    except ValueError:
        items = []
        for n, line in enumerate(text.splitlines(), 1):
            if line.strip():
                try:
                    items.append(json.loads(line))
                except ValueError:
                    raise UserError(f"Line {n} of {path.name} isn't JSON. A trace needs one recorded call per line.") from None
    calls: dict[str, Call] = {}
    flat = [b for item in items if isinstance(item, dict) for b in (item["content"] if isinstance(item.get("content"), list) and "role" in item else [item]) if isinstance(b, dict)]
    for item in flat:
        kind = item.get("type", "")
        if kind in ("function_call_output", "tool_result"):  # an answer to an earlier call
            call = calls.get(str(item.get("call_id") or item.get("tool_use_id")))
            if call:
                call.result, call.error = item.get("output", item.get("content")), bool(item.get("is_error"))
            continue
        tool = item.get("tool") or item.get("name")
        if not isinstance(tool, str) or not tool:
            continue
        args = item.get("args", item.get("arguments", item.get("input", {})))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {"text": args}
        call = Call(len(calls) + 1, str(item.get("call_id") or item.get("id") or len(calls) + 1), str(item.get("parent") or ""), tool, args if isinstance(args, dict) else {"value": args},
                    item.get("result", item.get("output")), bool(item.get("is_error")))
        effect = str(item.get("effect", "")).lower()
        names = set(call.words.split())
        call.declared = effect in ("read", "write")
        call.write = effect == "write" if call.declared else bool(names & DOES) and not names & ASKS
        calls[call.id] = call
        if len(calls) > MOST:
            raise UserError(f"{path.name} has more than {MOST:,} calls. Cut it down to the part you want to compare.")
    out = list(calls.values())
    if not out:
        raise UserError(f"{path.name} has no recorded tool calls. Each line needs a tool name and its arguments.")
    seen: dict[str, int] = {}
    for call in out:
        if isinstance(call.result, str):
            try:
                call.result = json.loads(call.result)
            except ValueError:
                pass
        if isinstance(call.result, dict) and (call.result.get("error") or str(call.result.get("status", "")).lower() in ("error", "failed", "timeout")):
            call.error = True
        call.key = next((str(v) for k, v in call.args.items() if KEYED.search(k)), "")
        same = call.tool + json.dumps(steady(call.args), sort_keys=True)
        call.repeats = seen.get(same, 0)
        seen.setdefault(same, call.step)
    return out


def steady(value: Any) -> Any:
    """A value with the parts that change on every run taken out, so two runs can be compared."""
    if isinstance(value, dict):
        return {k: steady(v) for k, v in sorted(value.items()) if not VOLATILE.search(k) and not KEYED.search(k)}
    if isinstance(value, list):
        return [steady(v) for v in value]
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return round(float(value), 6)
    return value


def leaves(value: Any, path: str = "") -> list[tuple[str, Any]]:
    if isinstance(value, dict):
        return [x for k, v in value.items() for x in leaves(v, f"{path}.{k}" if path else str(k))]
    if isinstance(value, list):
        return [x for n, v in enumerate(value) for x in leaves(v, f"{path}[{n}]")]
    return [(path, value)]


def outcome(call: Call) -> Any:
    """What to compare between two answers. A write's answer is a receipt, so only whether it worked counts."""
    if call.write:
        return call.error, str(call.result.get("status", "")).lower() if isinstance(call.result, dict) else ""
    return call.error, steady(call.result)


def sentence(value: Any) -> bool:
    return isinstance(value, str) and len(value.split()) >= 3


class Meaning:
    """Local embeddings, used for two things: tools named differently, and questions worded differently."""

    def __init__(self, runs: list[list[Call]]):
        texts = sorted({c.words for run in runs for c in run} | {v for run in runs for c in run for _, v in leaves(steady(c.args)) if sentence(v)})
        self.at = dict(zip(texts, models.embed(texts))) if texts else {}

    def close(self, a: str, b: str) -> float:
        return 1.0 if a == b else float(self.at[a] @ self.at[b])

    def same_intent(self, a: Call, b: Call) -> bool:
        return a.tool == b.tool or a.write == b.write and self.close(a.words, b.words) >= 0.6 and set(a.words.split()) & set(b.words.split()) != set()

    def differences(self, a: Call, b: Call) -> tuple[list[tuple[str, Any, Any]], bool]:
        x, y = dict(leaves(steady(a.args))), dict(leaves(steady(b.args)))
        out, reworded = [], a.tool != b.tool
        for key in [k for k in x if k in y and x[k] != y[k]]:
            if sentence(x[key]) and sentence(y[key]) and self.close(x[key], y[key]) >= 0.65:
                reworded = True
            else:
                out.append((key, x[key], y[key]))
        mine, theirs = [k for k in x if k not in y], [k for k in y if k not in x]
        for key in list(mine):  # the same value under another name
            twin = next((t for t in theirs if y[t] == x[key]), None)
            if twin:
                mine.remove(key)
                theirs.remove(twin)
        return out + [(k, x[k], None) for k in mine] + [(k, None, y[k]) for k in theirs], reworded


def line_up(a: list[Call], b: list[Call], meaning: Meaning) -> list[tuple[int | None, int | None]]:
    """Global alignment. Calls with the same intent pair up; anything else is left on its own."""
    worth = np.full((len(a), len(b)), -2.0)
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            if meaning.same_intent(x, y):
                worth[i, j] = 2 - min(1.5, 0.75 * len(meaning.differences(x, y)[0]))
    gap = -0.5
    best = np.zeros((len(a) + 1, len(b) + 1))
    best[:, 0], best[0, :] = gap * np.arange(len(a) + 1), gap * np.arange(len(b) + 1)
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            best[i, j] = max(best[i - 1, j - 1] + worth[i - 1, j - 1], best[i - 1, j] + gap, best[i, j - 1] + gap)
    pairs, i, j = [], len(a), len(b)
    while i or j:
        if j and best[i, j] == best[i, j - 1] + gap:  # on a tie the earlier attempt keeps the match
            pairs.append((None, j - 1))
            j -= 1
        elif i and best[i, j] == best[i - 1, j] + gap:
            pairs.append((i - 1, None))
            i -= 1
        else:
            pairs.append((i - 1, j - 1))
            i, j = i - 1, j - 1
    return pairs[::-1]


@dataclass
class Row:
    a: Call | None
    b: Call | None
    kind: str
    says: str
    matters: bool = False
    detail: list[str] = field(default_factory=list)


def came_from(run: list[Call], call: Call, value: Any) -> tuple[int, str] | None:
    """The earlier answer in the same run that this value was read from."""
    for earlier in run[: call.step - 1]:
        for path, leaf in leaves(steady(earlier.result)):
            if leaf == value and not isinstance(leaf, bool) and leaf not in ("", None):
                return earlier.step, path
    return None


def compare(a: list[Call], b: list[Call], meaning: Meaning) -> list[Row]:
    pairs = line_up(a, b, meaning)
    lone_a = [i for i, j in pairs if j is None]
    moved: dict[int, int] = {}
    for _, j in [p for p in pairs if p[0] is None]:
        twin = next((i for i in lone_a if meaning.same_intent(a[i], b[j]) and not meaning.differences(a[i], b[j])[0]), None)
        if twin is not None:
            moved[j] = twin
            lone_a.remove(twin)
    pairs = [(moved.get(j) if i is None else i, j) for i, j in pairs if not (j is None and i in moved.values())]
    partner = {a[i].step: b[j].step for i, j in pairs if i is not None and j is not None}
    rows = []
    for i, j in pairs:
        x, y = a[i] if i is not None else None, b[j] if j is not None else None
        if x is None or y is None:
            call, which, other = (x, "first", "second") if y is None else (y, "second", "first")
            if call.repeats and call.write:
                same_key = call.key and call.key == (a if y is None else b)[call.repeats - 1].key
                rows.append(Row(x, y, "repeat", "Repeats a write", True, [f"The {which} run made this call at step {call.repeats} and again at step {call.step}, with the same details."
                                                                               + (" Both carry the same idempotency key, so a service that honours keys would act once." if same_key else "")]))
            elif call.repeats:
                rows.append(Row(x, y, "again", "Asked again", False))
            elif twin := next((t for t in (b if y is None else a) if meaning.same_intent(call, t) and meaning.differences(call, t)[0]), None):
                gaps = meaning.differences(*((call, twin) if y is None else (twin, call)))[0]
                rows.append(Row(x, y, "details", "Same action, different details" if call.write else "Asked for something different", True,
                                [f"{k}: {show(was)} in the first run and {show(now)} in the second" for k, was, now in gaps] + [f"The {other} run did this once, at step {twin.step}. The {which} run did it an extra time, at step {call.step}."]))
            else:
                rows.append(Row(x, y, "only", f"Only the {which} run did this", True, [f"The {other} run never {'made this change' if call.write else 'looked this up'}."]))
            continue
        gaps, reworded = meaning.differences(x, y)
        real = []
        for key, was, now in gaps:
            one, two = came_from(a, x, was), came_from(b, y, now)
            if one and two and partner.get(a[one[0] - 1].repeats or one[0]) == (b[two[0] - 1].repeats or two[0]) and one[1] == two[1]:
                continue  # each run passed on the reference number its own earlier call gave it
            real.append(f"{key}: {show(was)} in the first run and {show(now)} in the second" if None not in (was, now) else f"{key}: only in the {'first' if now is None else 'second'} run ({show(was if now is None else now)})")
        if real:
            rows.append(Row(x, y, "details", "Same action, different details" if x.write else "Asked for something different", True, real))
        elif outcome(x) != outcome(y):
            why = f"It failed in the {'second' if y.error else 'first'} run ({show(y.result if y.error else x.result)}) and worked in the other." if x.error != y.error else f"The first run got {show(x.result)}. The second got {show(y.result)}."
            rows.append(Row(x, y, "answer", "Same call, different answer", True, [why]))
        elif x.write and crosses(pairs, a, b, i, j):
            rows.append(Row(x, y, "order", "Same change, in a different order", True, [f"It was step {x.step} in the first run and step {y.step} in the second, on the other side of another change."]))
        elif j in moved:
            rows.append(Row(x, y, "moved", "Same, at a different point"))
        else:
            rows.append(Row(x, y, "reworded" if reworded else "same", "Same, worded differently" if reworded else "Same"))
    for row in [x for x in rows if x.kind == "only" and x.b is None]:  # one run did this, the other did that, at the same point
        at = rows.index(row)
        after = next((x for x in rows[at + 1:] if x.matters), None)
        if after is not None and after.kind == "only" and after.a is None:
            after.a, after.kind, after.says = row.a, "other", "Did something else here"
            after.detail = [f"The first run called {row.a.tool}. The second called {after.b.tool} instead."]
            rows.remove(row)
    return rows


def crosses(pairs: list, a: list[Call], b: list[Call], i: int, j: int) -> bool:
    return any(p is not None and q is not None and a[p].write and (p - i) * (q - j) < 0 for p, q in pairs)


def show(value: Any, most: int = 110) -> str:
    """A value as text, with anything that looks private masked."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(", ", ": "))
    for hit in sorted(sensitive.by_rule(text), key=lambda h: -h.start):
        text = f"{text[: hit.start]}[{hit.kind.lower()}]{text[hit.end:]}"
    return text if len(text) <= most else text[: most - 1] + "…"


def masked(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: masked(v) for k, v in value.items()}
    return [masked(v) for v in value] if isinstance(value, list) else show(value, 10**6) if isinstance(value, str) else value


def brief(call: Call | None) -> str:
    if call is None:
        return ""
    return f"{call.step}. {call.tool} {show(steady(call.args), 90)}" + (" (failed)" if call.error else "") + (f" (branches from {call.parent})" if call.parent else "")


def repeated(run: list[Call], name: str) -> list[dict[str, Any]]:
    out = []
    for call in run:
        if call.write and call.repeats:
            first = run[call.repeats - 1]
            out.append({"run": name, "step": call.step, "first_step": first.step, "tool": call.tool, "same_key": bool(call.key) and call.key == first.key, "after_error": first.error,
                        "details": show(steady(call.args))})
    return out


def replay(rows: list[Row], run: list[Call], stop: str, most: int) -> dict[str, Any]:
    """Answer the second run's calls from the first run's recordings. Writes go in a ledger and nowhere else."""
    shelf = {row.b.step: row.a for row in rows if row.a and row.b and row.kind not in ("details", "other")}  # the first run's call with the same purpose and details
    steps, ledger, stopped = [], [], ""
    for call in run:
        if len(steps) >= most:
            stopped = f"Stopped after {most} steps, the limit you set."
            break
        if call.write and call.repeats and stop == STOPS[0]:
            stopped = f"Stopped before step {call.step}: {call.tool} would repeat the write from step {call.repeats}."
            break
        mock = shelf.get(call.repeats or call.step)
        if mock is None:
            steps.append({"step": call.step, "tool": call.tool, "answer": "No recording", "note": "The first run never made this call with these details, so there is nothing to answer with."})
            if stop == STOPS[1]:
                stopped = f"Stopped at step {call.step}: {call.tool} has no recording to answer it."
                break
            continue
        same = outcome(mock) == outcome(call)
        steps.append({"step": call.step, "tool": call.tool, "answer": "From the recording" + ("" if same else ", and it differs"), "note": "" if same else f"Recorded: {show(mock.result)}. This run got: {show(call.result)}."})
        if call.write:
            ledger.append({"step": call.step, "tool": call.tool, "details": show(steady(call.args))})
    return {"steps": steps, "would_write": ledger, "stopped": stopped, "answered": sum(s["answer"] != "No recording" for s in steps), "of": len(run)}


def expectations(run: list[Call]) -> dict[str, Any]:
    return {"about": "What a later run has to do to match this one. Edit it by hand if the reference run was wrong.", "no_repeated_writes": True,
            "writes_in_order": [{"tool": c.tool, "details": masked(steady(c.args))} for c in run if c.write and not c.repeats]}


def check(expected: Path, trace: Path) -> list[str]:
    """Compare a recorded run with saved expectations. Returns what's wrong, in plain words. Calls nothing."""
    want, run = json.loads(expected.read_text("utf-8")), read(trace)
    problems = [f"Step {c.step} repeats the write from step {c.repeats} ({c.tool})." for c in run if c.write and c.repeats] if want.get("no_repeated_writes") else []
    did = [{"tool": c.tool, "details": masked(steady(c.args))} for c in run if c.write and not c.repeats]
    for n, step in enumerate(want.get("writes_in_order", [])):
        if n >= len(did):
            problems.append(f"The run stops before change {n + 1} ({step['tool']}).")
        elif did[n]["tool"] != step["tool"]:
            problems.append(f"Change {n + 1} should be {step['tool']} and is {did[n]['tool']}.")
        else:
            x, y = dict(leaves(step["details"])), dict(leaves(did[n]["details"]))
            problems += [f"Change {n + 1} ({step['tool']}): {k} should be {show(x.get(k))} and is {show(y.get(k))}." for k in sorted(set(x) | set(y)) if x.get(k) != y.get(k) and not re.search(r"(?i)(^|[_.])id$", k)]
    return problems + [f"The run makes an extra change: {d['tool']}." for d in did[len(want.get("writes_in_order", [])):]]


TEST = '''"""Checks a recorded run against expectations.json. It reads files and calls nothing.

Record a new run, save it next to this file as trace.jsonl (or set REPLAYFORK_TRACE), then run: pytest test_replay.py
"""
import os
from pathlib import Path

from lanternkit.tools.replayfork import check

HERE = Path(__file__).parent


def test_run_matches_reference():
    problems = check(HERE / "expectations.json", Path(os.environ.get("REPLAYFORK_TRACE", HERE / "trace.jsonl")))
    assert not problems, "\\n".join(problems)
'''


class ReplayFork(Tool):
    slug = "replayfork"
    name = "ReplayFork"
    tagline = "Find where two runs of an AI's tool calls part ways, without running anything."
    sample = "Two recorded runs of a support assistant refunding an order. The second one hits a timeout and refunds twice"
    models = ("embed",)
    method = ("Sentence embeddings match tools that are named differently and questions that are worded differently",
              "Sequence alignment pairs the calls. Fixed rules decide what counts: changed details, a different answer, a missing step, a repeated write")
    untested = "Traces from real agents, parallel tool calls, streaming traces and runs longer than 1,000 calls"
    inputs = [Input("first", "First run (the reference)", ".jsonl,.json", "One recorded tool call per line. OpenAI and Anthropic message formats work too."), Input("second", "Second run", ".jsonl,.json")]
    options = [Option("stop", "Stop the replay", "select", STOPS[0], STOPS), Option("steps", "Most steps to replay", "number", 200)]
    cases = [
        Case("sample", "A refund that happened twice", "Both runs look up the order and the policy. The second gets a timeout on the refund and tries again, with no idempotency key.", r"made 1 write twice"),
        Case("tricky", "Different on the surface only", "The second run asks in another order, words its search differently, uses a renamed tool and gets new reference numbers. None of that matters.", r"^No meaningful difference"),
    ]
    edit = Edit("second", '"amount": 42.5', '"amount": 425.0', "Change the amount of the second run's first refund.", r"amount: 42\.5 in the first run and 425")
    limits = ["It reads recordings. If a trace leaves out a call, ReplayFork can't know about it.", "Whether a tool changes anything is taken from the trace when it says so, and otherwise guessed from the tool's name.",
              "A repeated write is a warning, not proof of harm. Only the service knows whether the first attempt went through.", "The replay answers only calls that the first run also made, for the same purpose and with the same details."]

    def fixture(self, folder: Path) -> Files:
        return made_up(folder, 0, "repeat")[0]

    def case(self, folder: Path, key: str) -> Files:
        return made_up(folder, 0, "")[0]

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        ctx.step("Reading both traces", 0.1)
        a, b = read(files["first"][0]), read(files["second"][0])
        ctx.step("Matching calls by what they were for", 0.4)
        rows = compare(a, b, Meaning([a, b]))
        doubles = repeated(a, "first") + repeated(b, "second")
        fork = next((n for n, row in enumerate(rows) if row.matters), None)
        ctx.step("Replaying against the first run's recordings", 0.7)
        played = replay(rows, b, opts["stop"], max(1, int(opts["steps"])))
        twice = sum(not d["same_key"] for d in doubles)
        if fork is None:
            headline = "No meaningful difference between the two runs."
        else:
            row = rows[fork]
            where = f"step {row.b.step} of the second run" if row.b else f"step {row.a.step} of the first run, which the second run left out"
            headline = f"The runs part at {where}: {row.says.lower()} ({(row.b or row.a).tool})."
        if twice:
            headline += f" {'The second' if all(d['run'] == 'second' for d in doubles) else 'A'} run made {twice} write{'s' if twice != 1 else ''} twice."
        doubts = ([f"{rows[fork].says}: {' '.join(rows[fork].detail)}"] if fork is not None else []) + [
            f"Step {d['step']} of the {d['run']} run repeats the write from step {d['first_step']} ({d['tool']}). " + ("Both carry the same idempotency key, so a careful service would act once." if d["same_key"]
             else "The first attempt came back with an error, so nothing in the trace shows whether it went through." if d["after_error"] else "The first attempt had already worked.") for d in doubles]
        tools = {}
        for name, run in (("first", a), ("second", b)):
            for call in run:
                entry = tools.setdefault(call.tool, {"tool": call.tool, "can": "Change things" if call.write else "Read only", "known": "The trace says so" if call.declared else "Guessed from the name", "first": 0, "second": 0})
                entry[name] += 1
        table = [[el_fork(n, fork), brief(row.a), brief(row.b), row.says + (": " + " ".join(row.detail) if row.detail else "")] for n, row in enumerate(rows)]
        r.write(out / "report.html", "ReplayFork result", r.el("h1", headline), r.el("p", "Nothing here was run. Every answer below comes from the recordings, and private details are masked."), r.doubts(doubts),
                r.table(["", "First run", "Second run", "What it means"], table, "Both runs side by side. The arrow marks where they part"),
                r.el("h2", "Replay against the first run's recordings"), r.el("p", f"{played['answered']} of {played['of']} calls could be answered from the recordings. {played['stopped']}"),
                r.table(["Step", "Tool", "Answer", "Note"], [[s["step"], s["tool"], s["answer"], s["note"]] for s in played["steps"]], "What the second run would have been told"),
                r.table(["Step", "Tool", "Details"], [[w["step"], w["tool"], w["details"]] for w in played["would_write"]], "Changes the second run asked for. None was made") if played["would_write"] else "",
                r.el("h2", "Permissions the runs used"), r.table(["Tool", "Can", "How we know", "Calls in first run", "Calls in second run"], [list(t.values()) for t in tools.values()], "Every tool either run called"))
        data = {"fork": None if fork is None else {"first_step": rows[fork].a.step if rows[fork].a else None, "second_step": rows[fork].b.step if rows[fork].b else None, "kind": rows[fork].kind, "evidence": rows[fork].detail},
                "rows": [{"first": row.a.step if row.a else None, "second": row.b.step if row.b else None, "kind": row.kind, "says": row.says, "matters": row.matters, "detail": row.detail,
                          "first_call": brief(row.a), "second_call": brief(row.b)} for row in rows], "repeated_writes": doubles, "replay": played}
        (out / "timeline.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), "utf-8")
        (out / "timeline.md").write_text(tree(rows, fork), "utf-8")
        with (out / "permissions.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            csv.writer(handle).writerows([["Tool", "Can", "How we know", "Calls in first run", "Calls in second run"], *[list(t.values()) for t in tools.values()]])
        (out / "expectations.json").write_text(json.dumps(expectations(a), indent=1, ensure_ascii=False), "utf-8")
        (out / "test_replay.py").write_text(TEST, "utf-8")
        return Result(headline, [("Calls in first run", str(len(a))), ("Calls in second run", str(len(b))), ("Matched", str(sum(1 for x in rows if x.a and x.b))), ("Differences that matter", str(sum(x.matters for x in rows))),
                                 ("Repeated writes", str(len(doubles))), ("Replay", f"{played['answered']} of {played['of']} answered")], doubts,
                      ["timeline.md", "timeline.json", "permissions.csv", "expectations.json", "test_replay.py", "report.html"], data=data)

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        kinds = ["repeat", "", "amount", "skipped", "", "other", "extra", "", "answer", "repeat", "", "amount", "other", "", "skipped", "extra", "answer", "", "repeat", "amount"]
        ours, plain = [0, 0, 0, 0], [0, 0, 0, 0]
        for seed, kind in enumerate(kinds, 20):
            files, want = made_up(work / str(seed), seed, kind)
            a, b = read(files["first"][0]), read(files["second"][0])
            rows = compare(a, b, Meaning([a, b]))
            fork = next((row for row in rows if row.matters), None)
            at = None if fork is None else fork.b.step if fork.b else -fork.a.step
            raw = [[c.tool + json.dumps(c.args, sort_keys=True) for c in run] for run in (a, b)]
            first = next((n + 1 for n, (x, y) in enumerate(zip(*raw)) if x != y), None if len(a) == len(b) else min(len(a), len(b)) + 1)
            for tally, found, doubles in ((ours, at, len(repeated(b, "second"))), (plain, first, sum(c.write and raw[1].index(line) < n for n, (c, line) in enumerate(zip(b, raw[1]))))):
                tally[0] += bool(kind) and found == want["step"]
                tally[1] += not kind and found is not None
                tally[2] += kind == "repeat" and doubles == 1
                tally[3] += kind != "repeat" and doubles > 0
        bad, good, twice = sum(bool(k) for k in kinds), sum(not k for k in kinds), kinds.count("repeat")
        show_ = lambda t: {"first_real_difference_found_at_the_right_step": f"{t[0]} of {bad}", "false_alarms_on_runs_that_only_look_different": f"{t[1]} of {good}",
                           "repeated_writes_found": f"{t[2]} of {twice}", "runs_wrongly_said_to_repeat_a_write": f"{t[3]} of {len(kinds) - twice}"}
        return {"what": "Twenty generated pairs of runs across four kinds of task. Every second run asks in another order, rewords a search, renames a tool, and gets new request and reference numbers. Fourteen also have one planted "
                        "fault: a repeated write, a changed amount, a skipped lookup, a different action, an extra change or a different answer.",
                "replayfork": show_(ours), "baseline": {"method": "Compare the two lists of calls line by line as text, and call a write repeated when the same text appears twice", **show_(plain)}}


def el_fork(n: int, fork: int | None) -> str:
    return "→" if n == fork else ""


def tree(rows: list[Row], fork: int | None) -> str:
    cut = len(rows) if fork is None else fork
    out = ["# Timeline", "", "Shared path:", *[f"- {brief(row.b or row.a)}  ({row.says.lower()})" for row in rows[:cut]]]
    if fork is not None:
        out += ["", f"The runs part here: {rows[fork].says.lower()}. {' '.join(rows[fork].detail)}", "", "First run goes on:", *([f"- {brief(row.a)}" for row in rows[cut:] if row.a] or ["- (nothing more)"]),
                "", "Second run goes on:", *([f"- {brief(row.b)}  ({row.says.lower()})" for row in rows[cut:] if row.b] or ["- (nothing more)"])]
    return "\n".join(out) + "\n"


TASKS = [
    [("orders.lookup", {"order_id": "A-1182"}, {"status": "delivered", "total": 42.5, "customer_id": "C-77"}),
     ("customers.get", {"customer_id": "C-77"}, {"name": "Dana Okafor", "email": "dana.okafor@example.test", "tier": "standard"}),
     ("policy.search", {"query": "refund window for damaged items"}, {"rule": "Refund in full within 30 days if damaged", "days": 30}),
     ("refunds.issue", {"order_id": "A-1182", "amount": 42.5, "reason": "damaged"}, {"refund_id": "R-{n}", "status": "ok"}),
     ("email.send", {"to": "dana.okafor@example.test", "template": "refund_done", "refund_id": "R-{n}"}, {"status": "queued"}),
     ("tickets.close", {"ticket_id": "T-3090"}, {"status": "ok"})],
    [("stock.lookup", {"sku": "LAMP-12"}, {"on_hand": 4, "reorder_at": 10, "supplier_id": "S-9"}),
     ("suppliers.get", {"supplier_id": "S-9"}, {"name": "Brightside Wholesale", "lead_days": 6, "pack": 24}),
     ("docs.search", {"query": "who has to approve a purchase over 500"}, {"rule": "Orders over 500 need a manager", "limit": 500}),
     ("purchases.create", {"supplier_id": "S-9", "sku": "LAMP-12", "amount": 48}, {"purchase_id": "P-{n}", "status": "ok"}),
     ("chat.post", {"channel": "stockroom", "text": "Reordered LAMP-12", "purchase_id": "P-{n}"}, {"status": "ok"})],
    [("calendar.find", {"person": "Imani", "day": "2031-03-04"}, {"free": ["10:00", "14:30"], "room_id": "RM-2"}),
     ("rooms.get", {"room_id": "RM-2"}, {"name": "Fig", "seats": 6}),
     ("notes.search", {"query": "how long should a design review take"}, {"rule": "Design reviews take 45 minutes", "minutes": 45}),
     ("bookings.create", {"room_id": "RM-2", "start": "14:30", "amount": 45}, {"booking_id": "B-{n}", "status": "ok"}),
     ("invites.send", {"to": "imani@example.test", "booking_id": "B-{n}"}, {"status": "queued"})],
    [("accounts.lookup", {"account": "ACME-4"}, {"plan": "team", "seats": 12, "owner_id": "U-31"}),
     ("users.get", {"user_id": "U-31"}, {"name": "Rosa Lindqvist", "role": "owner"}),
     ("handbook.search", {"query": "what does an extra seat cost on the team plan"}, {"rule": "Each extra seat is 9 a month", "price": 9}),
     ("seats.add", {"account": "ACME-4", "amount": 3}, {"change_id": "CH-{n}", "status": "ok"}),
     ("invoices.create", {"account": "ACME-4", "amount": 27, "change_id": "CH-{n}"}, {"invoice_id": "I-{n}", "status": "ok"}),
     ("email.send", {"to": "rosa@example.test", "template": "seats_added"}, {"status": "queued"})],
]
REWORD = {"refund window for damaged items": "how long do customers have to get a refund on a damaged item", "who has to approve a purchase over 500": "approval needed for purchases above 500",
          "how long should a design review take": "usual length of a design review", "what does an extra seat cost on the team plan": "price of one more seat on the team plan"}
RENAME = {"customers.get": "get_customer", "suppliers.get": "get_supplier", "rooms.get": "get_room", "users.get": "get_user"}
OTHER = {"refunds.issue": "credits.store", "purchases.create": "quotes.request", "bookings.create": "holds.reserve", "seats.add": "plans.upgrade"}


def made_up(folder: Path, seed: int, fault: str) -> tuple[Files, dict[str, Any]]:
    """Two recordings of the same job. The second always differs in ways that don't matter, and sometimes in one that does."""
    rng = random.Random(seed)
    folder.mkdir(parents=True, exist_ok=True)
    task = TASKS[seed % len(TASKS)]

    def calls(later: bool) -> list[dict[str, Any]]:
        number, out = rng.randrange(100, 900), []
        for tool, args, result in task:
            fill = lambda v: v.replace("{n}", str(number)) if isinstance(v, str) else v  # noqa: B023
            out.append({"tool": tool, "args": {k: fill(v) for k, v in args.items()}, "result": {k: fill(v) for k, v in result.items()}})
        if later:
            out[1], out[2] = out[2], out[1]  # the two lookups don't depend on each other
            for call in out:
                if "query" in call["args"]:
                    call["args"]["query"] = REWORD[call["args"]["query"]]
                call["tool"] = RENAME.get(call["tool"], call["tool"])
        return out
    one, two = calls(False), calls(True)
    act = next(n for n, c in enumerate(two) if "amount" in c["args"])
    want: dict[str, Any] = {"step": None}
    if fault == "repeat":
        two.insert(act, {**two[act], "result": {"error": "timeout after 30 s"}, "failed": True})
        want["step"] = act + 1
    elif fault == "amount":
        two[act]["args"]["amount"] = two[act]["args"]["amount"] * 10
        want["step"] = act + 1
    elif fault == "skipped":
        del two[2]
        want["step"] = -2  # the first run's second step has no partner
    elif fault == "other":
        two[act]["tool"] = OTHER[two[act]["tool"]]
        want["step"] = act + 1
    elif fault == "extra":
        two.append({"tool": "tickets.escalate", "args": {"ticket_id": "T-3090", "to": "billing"}, "result": {"status": "ok"}})
        want["step"] = len(two)
    elif fault == "answer":
        two[0]["result"] = {**two[0]["result"], "status": "on hold", "on_hand": 0, "free": [], "plan": "closed"}
        want["step"] = 1
    lines = [json.dumps({"id": f"c{n}", "ts": f"2031-03-04T09:{n:02d}:{rng.randrange(60):02d}Z", "tool": c["tool"], "args": {**c["args"], "request_id": f"q{rng.randrange(10**5):05d}"}, "result": c["result"]})
             for n, c in enumerate(one, 1)]
    (folder / "first.jsonl").write_text("\n".join(lines) + "\n", "utf-8")
    lines = []  # the second run is saved the way a chat API records it: a message with the call, then one with the answer
    for n, c in enumerate(two, 1):
        lines.append(json.dumps({"role": "assistant", "content": [{"type": "tool_use", "id": f"tu_{n}", "name": c["tool"], "input": {**c["args"], "request_id": f"q{rng.randrange(10**5):05d}"}}]}))
        lines.append(json.dumps({"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"tu_{n}", "content": json.dumps(c["result"]), "is_error": bool(c.get("failed"))}]}))
    (folder / "second.jsonl").write_text("\n".join(lines) + "\n", "utf-8")
    return {"first": [folder / "first.jsonl"], "second": [folder / "second.jsonl"]}, want
