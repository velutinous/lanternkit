"""OutageLoom: turn logs, notes and change records into one timeline and ranked, cited explanations."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import math
import random
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import models
from ..core import grounding
from ..core import report as r
from ..core.tool import Action, Case, Ctx, Edit, Files, Input, Option, Result, Tool, UserError

UTC = dt.UTC
STAMP = re.compile(
    r"(?P<iso>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?\s?(?:Z|UTC|[+-]\d{2}:?\d{2})?)"
    r"|(?P<sys>\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2} \d{2}:\d{2}:\d{2})"
    r"|(?P<clock>^\W*\d{1,2}:\d{2}(?::\d{2})?\b)")
LEVEL = re.compile(r"\b(FATAL|CRITICAL|ERROR|ERR|WARN(?:ING)?|INFO|DEBUG|NOTICE)\b")
IDENT = re.compile(r"\b(?:req|request|trace|corr|order|txn)(?:[_-]?id)?[=:]\s?([A-Za-z0-9-]{6,})", re.I)
UNDO = re.compile(r"\b(roll(?:ed|ing)? ?back|revert(?:ed|ing)?|undid|undo|restor(?:ed|ing)|raised .* back|renew(?:ed|ing)?|switched .* back)\b", re.I)
PLAIN = {"error", "warn", "warning", "info", "failed", "failure", "service", "request", "after", "from", "with", "that", "this", "have", "were",
         "been", "for", "the", "and", "not", "http", "status", "time", "change", "changed", "update", "updated", "new", "level", "message", "retry",
         "returned", "customers", "report", "seeing", "still", "again", "back", "rolled", "minutes", "seconds", "set", "max", "all", "during", "to", "id"}


@dataclass
class Event:
    source: str
    line: int
    when: dt.datetime  # UTC, corrected
    raw: str
    text: str
    level: str
    role: str  # log | note | change
    ids: list[str] = field(default_factory=list)
    assumed_zone: bool = False

    @property
    def cite(self) -> str:
        return f"{self.source}:{self.line}"

    @property
    def id(self) -> str:
        """The same line in the same file always gets the same ID, and an edited line gets a new one."""
        first = self.raw.split("\n", 1)[0]
        return "EV-" + hashlib.sha256(f"{self.source}\0{self.line}\0{first}".encode()).hexdigest()[:12]


# --- reading ------------------------------------------------------------------------
def zone_in(text: str) -> dt.timezone | None:
    m = re.search(r"\b(?:times?|clock|timezone|tz)\b[^\n]{0,20}?UTC[ ]?(?:([+-]\d{1,2})(?::?(\d{2}))?)?", text, re.I)
    if not m:
        return None
    hours = int(m[1] or 0)
    return dt.timezone(dt.timedelta(hours=hours, minutes=math.copysign(int(m[2] or 0), hours or 1)))


def parse_time(match: re.Match, zone: dt.timezone | None, day: dt.date | None) -> tuple[dt.datetime, bool] | None:
    try:
        if text := match["iso"]:
            text = re.sub(r"\s?UTC$|Z$", "+00:00", text.strip().replace(",", "."))
            text = re.sub(r"\s([+-]\d{2}:?\d{2})$", r"\1", text)
            when = dt.datetime.fromisoformat(text)
        elif text := match["sys"]:
            when = dt.datetime.strptime(f"{(day or dt.date(2000, 1, 1)).year} {' '.join(text.split())}", "%Y %b %d %H:%M:%S")
        else:
            if day is None:
                return None
            parts = [int(x) for x in re.findall(r"\d+", match["clock"])]
            when = dt.datetime.combine(day, dt.time(*parts))
    except ValueError:
        return None
    if when.tzinfo:
        return when.astimezone(UTC), False
    return when.replace(tzinfo=zone or UTC).astimezone(UTC), zone is None


def read_sources(paths: list[Path]) -> tuple[list[Event], list[str]]:
    texts = {}
    for path in paths:
        raw = path.read_bytes()
        if len(raw) > 60_000_000:
            raise UserError(f"{path.name} is over 60 MB. Cut it down to the hours around the incident.")
        texts[path.name] = raw.decode("utf-8", errors="replace")
    days = Counter(m for text in texts.values() for m in re.findall(r"\d{4}-\d{2}-\d{2}", text[:200_000]))
    common = dt.date.fromisoformat(days.most_common(1)[0][0]) if days else None
    events, notes = [], []
    for name, text in texts.items():
        zone, before = zone_in(text[:600]), len(events)
        own = re.search(r"\d{4}-\d{2}-\d{2}", text[:300])
        day = dt.date.fromisoformat(own[0]) if own else common
        if name.lower().endswith(".csv"):
            events += read_changes(name, text, zone, day)
        else:
            lines = text.splitlines()
            timed = sum(bool(LEVEL.search(x)) for x in lines)
            role = "log" if timed > len(lines) * 0.3 or name.lower().endswith((".log", ".jsonl")) else "note"
            for number, line in enumerate(lines, 1):
                if not line.strip():
                    continue
                payload = None
                if line.lstrip().startswith("{"):
                    try:
                        payload = json.loads(line)
                    except json.JSONDecodeError:
                        pass
                if isinstance(payload, dict):
                    stamp = str(next((payload[k] for k in ("ts", "time", "timestamp", "@timestamp") if k in payload), ""))
                    body = " ".join(f"{k}={v}" if k not in ("msg", "message", "level") else str(v) for k, v in payload.items()
                                    if k not in ("ts", "time", "timestamp", "@timestamp"))
                    match = STAMP.search(stamp)
                    level = str(payload.get("level", ""))
                else:
                    match, body, level = STAMP.search(line), line, ""
                got = parse_time(match, zone, day) if match else None
                if not got:
                    if events and events[-1].source == name and role == "log" and line[:1] in " \t":
                        events[-1].raw += "\n" + line  # stack traces belong to the line above
                    continue
                if not payload:
                    body = (line[: match.start()] + line[match.end():]).strip(" -|[]:*\t")
                found = LEVEL.search(level or body)
                word = {"ERR": "ERROR", "CRITICAL": "ERROR", "FATAL": "ERROR", "WARNING": "WARN"}.get(found[1], found[1]) if found else ""
                if found and not level:
                    body = (body[: found.start()] + body[found.end():]).strip(" -|[]:")
                events.append(Event(name, number, got[0], line, " ".join(body.split()), word, role, IDENT.findall(line), got[1]))
        if len(events) == before:
            notes.append(f"{name} has no lines with a time that could be read, so it was left out.")
        elif any(e.assumed_zone for e in events[before:]):
            notes.append(f"{name} doesn't name a time zone. Its times were read as UTC.")
    if not events:
        raise UserError("None of these files has lines with a date and time.")
    return events, notes


def read_changes(name: str, text: str, zone, day) -> list[Event]:
    rows = list(csv.reader(io.StringIO(text)))
    out = []
    for number, row in enumerate(rows[1:], 2):
        for c, cell in enumerate(row):
            match = STAMP.match(cell.strip())
            got = parse_time(match, zone, day) if match else None
            if got:
                body = "; ".join(x.strip() for i, x in enumerate(row) if i != c and x.strip())
                out.append(Event(name, number, got[0], ",".join(row), body, "", "change", IDENT.findall(body), got[1]))
                break
    return out


# --- clocks -------------------------------------------------------------------------
def align(events: list[Event]) -> list[dict[str, Any]]:
    """Estimate each log's clock error from request IDs that appear in more than one log."""
    seen: dict[str, dict[str, dt.datetime]] = defaultdict(dict)
    for e in events:
        if e.role == "log":
            for ident in e.ids:
                seen[ident].setdefault(e.source, e.when)
    logs = sorted({e.source for e in events if e.role == "log"})
    gaps: dict[tuple[str, str], list[float]] = defaultdict(list)
    for places in seen.values():
        for a in places:
            for b in places:
                if a != b:
                    gaps[a, b].append((places[b] - places[a]).total_seconds())
    links = Counter()
    for (a, _), values in gaps.items():
        links[a] += len(values)
    agree = {a: sum(abs(statistics.median(v)) <= 2 for (x, _), v in gaps.items() if x == a) for a in logs}
    offsets: dict[str, float] = {}
    evidence: dict[str, tuple[int, float, str]] = {}
    if links:
        root = max(logs, key=lambda s: (agree[s], links[s], s))
        offsets[root] = 0.0
        queue = [root]
        while queue:
            a = queue.pop(0)
            for b in logs:
                values = gaps.get((a, b), [])
                if b not in offsets and len(values) >= 3:
                    middle = statistics.median(values)
                    spread = statistics.median(abs(v - middle) for v in values)
                    if spread <= max(3.0, abs(middle) * 0.05):
                        offsets[b] = offsets[a] + (middle if abs(middle) > 2 else 0.0)
                        evidence[b] = (len(values), spread, a)
                        queue.append(b)
    for e in events:
        if offsets.get(e.source):
            e.when -= dt.timedelta(seconds=offsets[e.source])
    out = []
    for s in logs:
        if s in evidence:
            n, spread, against = evidence[s]
            out.append({"source": s, "offset": round(offsets[s], 1), "pairs": n, "spread": round(spread, 2), "against": against, "status": "corrected" if offsets[s] else "agrees"})
        else:
            out.append({"source": s, "offset": 0.0, "pairs": 0, "spread": 0, "against": "", "status": "reference" if s in offsets else "unchecked"})
    return out


# --- grouping ------------------------------------------------------------------------
def template(text: str) -> str:
    text = IDENT.sub("ID", text)
    text = re.sub(r"\b[0-9a-f]{8,}(?:-[0-9a-f]+)*\b", "HEX", text, flags=re.I)
    return re.sub(r"\d+(?:\.\d+)?", "#", text).strip()


def group(events: list[Event]) -> list[dict[str, Any]]:
    buckets: dict[tuple, list[Event]] = defaultdict(list)
    for e in sorted(events, key=lambda e: e.when):
        key = (e.source, e.level, template(e.text)) if e.role == "log" else (e.source, e.line)
        buckets[key].append(e)
    groups = [{"events": v, "source": v[0].source, "level": v[0].level, "role": v[0].role, "text": v[0].text, "first": v[0].when, "last": v[-1].when}
              for v in buckets.values()]
    loud = [g for g in groups if g["role"] == "log" and g["level"] in ("ERROR", "WARN")]
    vectors = models.embed([template(g["text"]) for g in loud])
    gone = set()
    for i in range(len(loud)):
        for j in range(i + 1, len(loud)):
            a, b = loud[i], loud[j]
            if j not in gone and i not in gone and a["source"] == b["source"] and a["level"] == b["level"] and float(vectors[i] @ vectors[j]) > 0.9:
                a["events"] = sorted(a["events"] + b["events"], key=lambda e: e.when)
                a["first"], a["last"] = a["events"][0].when, a["events"][-1].when
                gone.add(j)
    dropped = {id(loud[j]) for j in gone}
    return sorted((g for g in groups if id(g) not in dropped), key=lambda g: g["first"])


def is_symptom(g: dict[str, Any]) -> bool:
    return g["role"] == "log" and (g["level"] == "ERROR" or bool(re.search(r"\b5\d\d\b", g["text"])) and g["level"] != "INFO")


def terms(text: str) -> set[str]:
    words = re.findall(r"[a-z][a-z0-9]+(?:[-_.][a-z0-9]+)*", re.sub(r"\b(?:CHG|OPS|INC)-?\d+\b", "", text).lower())
    out = set()
    for w in words:
        out |= {p for p in [w, *re.split(r"[-_.]", w)] if len(p) > 2 and p not in PLAIN}
    return out


# --- explaining -----------------------------------------------------------------------
def explain(groups: list[dict[str, Any]]) -> dict[str, Any]:
    symptoms = [g for g in groups if is_symptom(g)]
    if not symptoms:
        return {"onset": None, "end": None, "ideas": [], "unknown": True, "reason": "No errors were found in the logs, so there's nothing to explain."}
    every = sorted((e for g in symptoms for e in g["events"]), key=lambda e: e.when)
    onset = every[0].when
    for i, e in enumerate(every):  # the first error that is followed by more, not a stray one
        soon = sum(1 for x in every[i:] if (x.when - e.when).total_seconds() <= 300)
        if soon >= max(3, 0.1 * len(every)):
            onset = e.when
            break
    end = every[-1].when
    finish = max(g["last"] for g in groups)
    main = [g for g in symptoms if g["last"] >= onset]
    story = " ".join(g["text"] for g in main)
    symptom_terms = Counter(t for g in main for t in terms(g["text"]) | terms(g["source"].rsplit(".", 1)[0]))
    span = max((onset - groups[0]["first"]).total_seconds(), 1)
    undos = [g for g in groups if g["role"] in ("note", "change") and UNDO.search(g["text"]) and g["first"] >= onset]
    candidates = [g for g in groups if g not in undos and not is_symptom(g) and (
        g["role"] == "change" or g["role"] == "log" and g["level"] == "WARN")]
    if not candidates:
        return {"onset": onset, "end": end, "ideas": [], "unknown": True, "reason": "No change or unusual warning was recorded, so the cause is unknown from these files."}
    texts = [template(g["text"]) for g in candidates]
    likeness = models.embed(texts) @ models.embed([template(g["text"]) for g in main]).T
    commons = Counter(t for g in candidates for t in terms(g["text"]))
    ideas = []
    for n, g in enumerate(candidates):
        points, reasons, against = 0.0, [], []
        near = [e for e in g["events"] if e.when <= onset]
        first = g["events"][0]
        if g["first"] > onset + dt.timedelta(seconds=5):
            points -= 4
            against.append((f"It first appears {gap(g['first'] - onset)} after the errors began", first))
        else:
            lead = (onset - (near[-1].when if g["role"] == "change" else g["first"])).total_seconds()
            earlier = [e for e in g["events"] if (onset - e.when).total_seconds() > max(1800, span * 0.4)]
            if g["role"] == "log" and len(earlier) >= 2:
                points -= 2.5
                against.append((f"It was already happening {gap(onset - g['first'])} before the errors, {len(earlier)} times, without trouble", first))
            else:
                points += 2 * math.exp(-lead / 2400)
                if lead <= 3600:
                    reasons.append((f"It came {gap(dt.timedelta(seconds=lead))} before the first error", near[-1] if near else first))
                else:
                    against.append((f"It came {gap(dt.timedelta(seconds=lead))} before the first error, which is a long gap", first))
        shared = sorted((t for t in terms(g["text"]) if t in symptom_terms), key=lambda t: (commons[t], -len(t)))
        if shared:
            points += min(2.0, 0.9 * len(shared))
            proof = next(x for x in main if shared[0] in terms(x["text"]) | terms(x["source"].rsplit(".", 1)[0]))
            reasons.append((f"It and the errors both mention {', '.join(shared[:3])}", proof["events"][0]))
        else:
            points -= 0.75
            against.append(("It doesn't mention anything the failing lines mention", main[0]["events"][0]))
        best = int(likeness[n].argmax())
        if likeness[n][best] >= 0.4:
            points += 1
            reasons.append(("It describes something close in meaning to the error", main[best]["events"][0]))
        own = terms(g["text"])
        for u in undos:
            common = own & terms(u["text"])
            tag = re.search(r"\b(?:CHG|OPS|INC)-?\d+\b", g["text"])
            others = [c for c in candidates if c is not g and len(terms(c["text"]) & terms(u["text"])) > len(common)]
            if not (tag and tag[0] in u["text"]) and (len(common) < 2 or others):
                continue
            later = [e for e in every if e.when > u["first"] + dt.timedelta(minutes=3)]
            watched = (finish - u["first"]).total_seconds()
            if later:
                points -= 2.5
                against.append((f"Errors carried on after it was undone ({len(later)} more)", u["events"][0]))
            elif watched >= 300:
                points += 2.5
                reasons.append((f"Errors stopped within {gap(max(end - u['first'], dt.timedelta(0)))} of it being undone", u["events"][0]))
            break
        ideas.append({"text": g["text"], "cite": first.cite, "event": first.id, "score": round(float(points), 2), "for": reasoned(reasons), "against": reasoned(against), "linked": bool(shared or likeness[n][best] >= 0.4)})
    ideas.sort(key=lambda x: -x["score"])
    top = ideas[0]
    margin = top["score"] - (ideas[1]["score"] if len(ideas) > 1 else -5)
    unknown = bool(top["score"] < 3 or margin < 0.75 or not top["linked"])
    reason = "" if not unknown else (
        "Two explanations fit about equally well." if top["score"] >= 3 and margin < 0.75 else
        "Nothing recorded before the errors is clearly connected to them.")
    return {"onset": onset, "end": end, "ideas": ideas[:6], "unknown": unknown, "reason": reason, "story": story[:200]}


def reasoned(pairs: list[tuple[str, Event]]) -> list[dict[str, str]]:
    return [{"text": text, "event": e.id, "cite": e.cite} for text, e in pairs]


def gap(delta: dt.timedelta) -> str:
    seconds = int(abs(delta.total_seconds()))
    if seconds < 90:
        return f"{seconds} seconds"
    if seconds < 5400:
        return f"{round(seconds / 60)} minutes"
    return f"{seconds / 3600:.1f} hours"


HEADING = "## Submitted explanation"
START, STOP = "<!--submitted-->", "<!--/submitted-->"  # file text is escaped, so it can't contain these
SLOT = r.Html(START + STOP)


def cited(evidence: dict[str, dict[str, str]], key: str) -> r.Html:
    event = evidence[key]
    return r.el("details", r.el("summary", f"{key}, {event['where']}"), r.el("pre", event["text"][:800]))


class OutageLoom(Tool):
    slug = "outageloom"
    name = "OutageLoom"
    tagline = "Turn logs, support notes and change records into one incident timeline, with ranked explanations and what argues against each."
    sample = "A made-up checkout outage with three logs, one clock that runs over four minutes fast, and a loud disk warning that has nothing to do with it."
    models = ("embed",)
    method = ("Groups similar lines and links claims to events", "Clock correction, ranking, citations")
    untested = "Real incidents, and an explanation from a trained language model"
    inputs = [Input("files", "Logs, notes and change records", ".log,.txt,.md,.jsonl,.csv",
                    "Add everything you have. Change records go in a .csv with a time column.", multiple=True)]
    options = [Option("window", "Hours to keep before the first error", "number", 6)]
    actions = [
        Action("events", "Look up events", "Return the original log line, file, line number and corrected time for event IDs from this run.",
               {"event_ids": {"type": "array", "items": {"type": "string", "pattern": "^EV-[0-9a-f]{12}$"}, "minItems": 1, "maxItems": 25}}, ["event_ids"]),
        Action("add_explanation", "Add a cited explanation",
               "Attach an explanation to this run's report. Every claim must cite event IDs from this run. If any ID doesn't exist, "
               "the whole explanation is rejected and nothing is saved. Claims are recorded as submitted, never as verified. If the evidence doesn't settle the cause, say so in unknowns.",
               grounding.SCHEMA["properties"], grounding.SCHEMA["required"], "add"),
    ]
    limits = [
        "It ranks explanations by timing, shared terms and whether undoing them helped. That's evidence, not proof of cause.",
        "Clocks are only checked when at least three request IDs appear in two logs.",
        "It can't suggest a cause that nobody logged or wrote down.",
        "Times without a zone are read as UTC, and the report says so.",
    ]

    cases = [
        Case("sample", "Checkout outage after a settings change", "One server's clock is about four minutes fast and a disk warning is a distraction.", r"CHG-2041"),
        Case("tricky", "An outage nobody can explain", "Nothing in these files is clearly linked to the errors, so the right answer is that the cause is unknown.", r"[Uu]nknown"),
    ]
    edit = Edit("files", "CHG-2041; orders-api; lower db pool size from 40 to 4; deploy", "CHG-2041; staff canteen; update lunch menu; content",
                "Turn the change that caused the outage into something harmless. The cause should become unknown.", r"[Uu]nknown", 3)

    def case(self, folder: Path, key: str) -> Files:
        return {"files": scenario(folder, 11, **HELD_OUT["nothing recorded"])[0]}

    def fixture(self, folder: Path) -> Files:
        paths, truth = scenario(folder, 7, **DEMO)
        (folder / "truth.json").write_text(json.dumps(truth, indent=1))
        return {"files": paths}

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        ctx.step("Reading files", 0.05)
        events, doubtful = read_sources(files["files"])
        ctx.step("Checking the clocks against each other", 0.3)
        clocks = align(events)
        for c in clocks:
            if c["status"] == "unchecked" and len(clocks) > 1:
                doubtful.append(f"The clock in {c['source']} couldn't be checked against another log, so its order may be off.")
        ctx.step("Grouping repeated events", 0.5)
        groups = group(events)
        found = explain(groups)
        if found["onset"]:
            start = found["onset"] - dt.timedelta(hours=opts["window"])
            groups = [g for g in groups if g["last"] >= start]
        ctx.step("Writing the report", 0.85)
        key = [g for g in groups if g["role"] != "log" or g["level"] in ("ERROR", "WARN")]
        rows = [{"time_utc": g["first"].isoformat(timespec="seconds"), "last_utc": g["last"].isoformat(timespec="seconds"), "count": len(g["events"]),
                 "kind": g["role"] if g["role"] != "log" else (g["level"].lower() or "log"), "what": g["text"], "event": g["events"][0].id, "citation": g["events"][0].cite} for g in key]
        with (out / "timeline.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, rows[0].keys() if rows else ["time_utc"])
            writer.writeheader()
            writer.writerows(rows)
        ideas = found["ideas"]
        needed = {x["event"] for i in ideas for x in [i, *i["for"], *i["against"]]}
        needed |= {e.id for g in key for e in (*g["events"][:3], g["events"][-1])}
        evidence = {e.id: {"where": e.cite, "time_utc": e.when.isoformat(timespec="seconds"), "kind": e.level.lower() or e.role, "text": e.raw[:2000]}
                    for e in sorted(events, key=lambda e: e.when) if e.id in needed}
        (out / "evidence.json").write_text(json.dumps(evidence, indent=1, ensure_ascii=False), "utf-8")
        fixed = [c for c in clocks if c["status"] == "corrected"]
        headline = (f"The cause is unknown from these files. {found['reason']}" if found["unknown"] else f"Best-supported explanation: {ideas[0]['text']}")
        if found["unknown"]:
            doubtful.insert(0, "Don't treat the first explanation as the cause. " + found["reason"])
        lines = ["# Incident timeline", "", f"**{headline}**", ""]
        lines += [f"- Clock in {c['source']} was {abs(c['offset']):.0f} seconds {'fast' if c['offset'] > 0 else 'slow'} (from {c['pairs']} shared request IDs)" for c in fixed]
        lines += ["", "| Time (UTC) | What | Times seen | Event | Where |", "|---|---|---|---|---|"]
        lines += [f"| {x['time_utc'][11:19]} | {x['what'].replace('|', '/')} | {x['count']} | {x['event']} | {x['citation']} |" for x in rows]
        lines += ["", "## Possible explanations", ""]
        for i, idea in enumerate(ideas, 1):
            lines += [f"{i}. {idea['text']} [{idea['event']}, {idea['cite']}]"]
            lines += [f"   - {side}: {x['text']} [{x['event']}, {x['cite']}]" for side, given in (("For", idea["for"]), ("Against", idea["against"])) for x in given]
        (out / "incident.md").write_text("\n".join(lines) + "\n", "utf-8")
        quote = lambda key: cited(evidence, key)
        cards = [r.el("section", r.el("h3", f"{i}. {idea['text']}"), quote(idea["event"]),
                      r.table(["", "Reason", "Source line"], [["For", x["text"], quote(x["event"])] for x in idea["for"]] + [["Against", x["text"], quote(x["event"])] for x in idea["against"]]))
                 for i, idea in enumerate(ideas, 1)]
        r.write(out / "report.html", "OutageLoom result", r.el("h1", headline), r.doubts(doubtful),
                r.el("h2", "Possible explanations, strongest first"), *(cards or [r.el("p", "None of the files record a change or an unusual warning.")]), SLOT,
                r.el("h2", "Clocks"), r.table(["Log", "Result", "Evidence"], [[c["source"], {
                    "corrected": f"{abs(c['offset']):.0f} seconds {'fast' if c['offset'] > 0 else 'slow'}, corrected", "agrees": "Agrees", "reference": "Used as the reference",
                    "unchecked": "Couldn't be checked"}[c["status"]], f"{c['pairs']} shared request IDs with {c['against']}" if c["pairs"] else ""] for c in clocks]),
                r.el("h2", "Timeline"), chart(key, found),
                r.table(["Time (UTC)", "What", "Seen", "Where"], [[x["time_utc"][11:19], r.join([r.el("b", x["kind"].capitalize() + ": "), x["what"]]),
                                                                x["count"], quote(x["event"])] for x in rows[:400]]))
        (out / "timeline.json").write_text(json.dumps({"clocks": clocks, "events": rows, "explanations": ideas, "cause_known": not found["unknown"]}, indent=1, ensure_ascii=False), "utf-8")
        facts = [("First error (UTC)", found["onset"].strftime("%H:%M:%S") if found["onset"] else "None"),
                 ("Last error (UTC)", found["end"].strftime("%H:%M:%S") if found["end"] else "None"), ("Clocks corrected", str(len(fixed))),
                 ("Lines read", f"{len(events):,}"), ("Shown as", f"{len(rows)} events")]
        return Result(headline, facts, doubtful, ["incident.md", "timeline.csv", "timeline.json", "report.html", "evidence.json"],
                      data={"unknown": found["unknown"], "ideas": ideas, "clocks": clocks, "events": rows})

    def look(self, out: Path, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        evidence = json.loads((out / "evidence.json").read_text("utf-8"))
        missing = [i for i in payload["event_ids"] if i not in evidence]
        if missing:
            raise UserError(f"These event IDs aren't in this run: {', '.join(missing)}.")
        return {"events": {i: evidence[i] for i in payload["event_ids"]}}

    def act(self, out: Path, action: str, payload: dict[str, Any], ctx: Ctx) -> Result:
        if action != "add_explanation":
            raise UserError(f"OutageLoom can't do “{action}”.")
        result = Result.load(out)
        evidence = json.loads((out / "evidence.json").read_text("utf-8"))
        origin = payload.get("origin")
        if not isinstance(origin, grounding.Origin):  # only LanternKit's own code can say where something came from
            origin = grounding.Origin("client")
        ctx.step("Checking every cited event", 0.5)
        kept = grounding.check({k: payload.get(k) for k in ("claims", "unknowns")}, evidence, result.data["unknown"], origin)
        result.data["explanation"] = kept
        page, note = (out / "report.html").read_text("utf-8"), (out / "incident.md").read_text("utf-8")
        section = r.el("section", r.el("h2", "Submitted explanation"),
                       r.el("p", kept["origin"]["says"]), r.el("p", grounding.CAUTION),
                       r.table(["Claim", "What it says", "Events", "Check"], [[grounding.KINDS[c["kind"]], c["text"], r.join(cited(evidence, i) for i in c["event_ids"]),
                                                                            " ".join([*c["flags"], grounding.NOT_VERIFIED])] for c in kept["claims"]]),
                       *([r.el("h3", "What it says is still unknown"), r.el("ul", *[r.el("li", u) for u in kept["unknowns"]])] if kept["unknowns"] else []))
        (out / "report.html").write_text(re.sub(f"{START}.*?{STOP}", lambda _: START + section + STOP, page, count=1, flags=re.S), "utf-8")
        lines = [HEADING, "", kept["origin"]["says"], "", grounding.CAUTION, ""]
        lines += [f"- {grounding.KINDS[c['kind']]}: {c['text']} [{', '.join(c['event_ids'])}]" + f" ({' '.join([*c['flags'], grounding.NOT_VERIFIED])})" for c in kept["claims"]]
        lines += [f"- Still unknown: {u}" for u in kept["unknowns"]]
        (out / "incident.md").write_text(note.split("\n" + HEADING, 1)[0].rstrip() + "\n\n" + "\n".join(lines) + "\n", "utf-8")
        return result

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        ours, plain, detail = Counter(), Counter(), []
        for n, (name, spec) in enumerate(HELD_OUT.items()):
            paths, truth = scenario(work / str(n), 40 + n, **spec)
            result = self.execute({"files": paths}, work / f"out{n}", {}, ctx)
            order = [truth["order"].index(c) for c in dict.fromkeys(x["citation"] for x in sorted(result.data["events"], key=lambda x: x["time_utc"])) if c in truth["order"]]
            events, _ = read_sources(paths)
            raw = [truth["order"].index(e.cite) for e in sorted(events, key=lambda e: e.when) if e.cite in truth["order"]]
            for tally, seq in ((ours, order), (plain, raw)):
                pairs = [(a, b) for i, a in enumerate(seq) for b in seq[i + 1:]]
                tally["pairs"] += len(pairs)
                tally["ordered"] += sum(a < b for a, b in pairs)
            answer = None if result.data["unknown"] else result.data["ideas"][0]["cite"]
            errors = [e for e in events if e.level == "ERROR"]
            before = [e for e in events if e.role == "change" and e.when <= errors[0].when] if errors else []
            guess = max(before, key=lambda e: e.when).cite if before else None
            ours["cause"] += answer == truth["cause"]
            plain["cause"] += guess == truth["cause"]
            detail.append({"incident": name, "true_cause": truth["cause"] or "not recorded", "answer": answer or "unknown", "correct": answer == truth["cause"]})
        show = lambda c: {"event_pairs_in_true_order_pct": round(100 * c["ordered"] / c["pairs"], 1), "cause_or_unknown_correct": f"{c['cause']} of {len(HELD_OUT)}"}
        return {"what": "Six generated incidents with different services, clock errors and causes. Two have no recorded cause, so “unknown” is the right answer.",
                "outageloom": show(ours), "baseline": {"method": "Sort by the printed time; blame the last change before the first error", **show(plain)}, "incidents": detail}


def chart(groups, found) -> r.Html:
    """A strip per source: when each kind of event happened."""
    if not groups or not found["onset"]:
        return r.Html("")
    a, b = found["onset"] - dt.timedelta(minutes=45), found["end"] + dt.timedelta(minutes=20)
    span = (b - a).total_seconds()
    sources = list(dict.fromkeys(g["source"] for g in groups))
    x = lambda when: 170 + 700 * (when - a).total_seconds() / span
    parts = []
    for row, source in enumerate(sources):
        y = 34 + row * 34
        parts.append(f'<text x="0" y="{y + 5}" font-size="14">{r.h(source[:22])}</text><line x1="170" x2="870" y1="{y}" y2="{y}" stroke="#b9c6cf"/>')
        for g in groups:
            if g["source"] == source:
                for e in g["events"][:: max(1, len(g["events"]) // 60)]:
                    if a <= e.when <= b:
                        shape = {"ERROR": ("#a3341f", 9), "WARN": ("#b98900", 6)}.get(g["level"], ("#0b5563", 9))
                        parts.append(f'<rect x="{x(e.when) - 1.5:.1f}" y="{y - shape[1]}" width="3" height="{shape[1] * 2}" fill="{shape[0]}"/>')
    height = 34 + len(sources) * 34 + 14
    for k in range(5):
        when = a + (b - a) * k / 4
        parts.append(f'<text x="{x(when):.0f}" y="{height}" font-size="13" text-anchor="middle">{when:%H:%M}</text>')
    label = "Events per source around the incident. Tall red bars are errors, short yellow bars are warnings, tall blue bars are notes and changes."
    return r.el("figure", r.Html(f'<svg viewBox="0 0 900 {height + 8}" role="img" aria-label="{label}" fill="#14213a">{"".join(parts)}</svg>'), r.el("figcaption", label))


# --- synthetic incidents ----------------------------------------------------------------
DEMO = dict(
    front="gateway", back="orders-api", store="postgres", skew=252, error="checkout failed: upstream orders-api timed out", back_error="could not get a connection from the db pool within 5000 ms",
    noise="disk usage at {n}% on backup-1", cause=("change", "CHG-2041; orders-api; lower db pool size from 40 to 4; deploy"), decoy=("change", "CHG-2038; website; update footer text; deploy", 170),
    fix="Priya: rolled back CHG-2041, orders-api db pool size is 40 again", notes=["Sam: two customers say checkout just spins", "Priya: gateway looks healthy, orders-api is slow"])
HELD_OUT = {
    "expired certificate": dict(front="edge", back="login", store="ldap", skew=-95, error="sign-in failed: login returned 502", back_error="tls handshake with ldap failed: certificate has expired",
                                noise="queue depth at {n} on mailer", cause=("log", "ldap certificate expires in 0 days, tls clients will reject it"), decoy=("change", "CHG-310; mailer; raise worker count; deploy", 25),
                                fix="Ana: renewed the ldap certificate, tls handshake works", notes=["Desk: nobody can sign in"]),
    "wrong cache setting": dict(front="web", back="catalog", store="redis", skew=610, error="product page failed: catalog timed out", back_error="redis cache miss storm, query took 9000 ms",
                                noise="fan speed {n} rpm above target on rack-4", cause=("change", "CHG-77; catalog; set redis cache lifetime to 0 seconds; config"), decoy=("change", "CHG-75; payroll; rotate report template; config", 55),
                                fix="Lee: reverted CHG-77, redis cache lifetime is 1 hour", notes=["Lee: product pages are very slow"]),
    "nothing recorded": dict(front="gateway", back="shipping", store="mysql", skew=130, error="label request failed: shipping returned 500", back_error="unexpected null in carrier response",
                             noise="memory at {n}% on analytics-2", cause=None, decoy=("change", "CHG-501; intranet; new holiday banner; deploy", 200), fix="Omar: errors stopped by themselves, no action taken",
                             notes=["Omar: no idea why, carrier status page is green"]),
    "blocked port": dict(front="portal", back="billing", store="ledger", skew=-320, error="invoice page failed: billing timed out", back_error="connect to ledger port 5432 refused",
                         noise="backup job {n} minutes late on tape-1", cause=("change", "CHG-912; firewall; close port 5432 between billing and ledger; rule"), decoy=("change", "CHG-915; billing; fix typo in invoice email; deploy", 6),
                         fix="Kim: rolled back CHG-912, firewall allows port 5432 to ledger", notes=["Kim: billing can't reach the ledger"]),
    "only a decoy": dict(front="edge", back="search", store="index", skew=75, error="search failed: search returned 503", back_error="shard 3 stopped answering",
                         noise="temperature {n}C on rack-9", cause=None, decoy=("change", "CHG-640; careers; add two job adverts; content", 12), fix="Noor: restarted nothing, shard 3 answered again after a while", notes=["Noor: search box returns nothing"]),
    "bad rollout": dict(front="web", back="uploads", store="bucket", skew=1800, error="photo upload failed: uploads returned 500", back_error="bucket rejected the write: signature version not supported",
                        noise="login page slow, {n} ms", cause=("change", "CHG-1207; uploads; switch bucket client to signature version 2; deploy"), decoy=("change", "CHG-1201; blog; publish autumn post; content", 40),
                        fix="Rae: rolled back CHG-1207, uploads uses the old bucket signature version", notes=["Rae: every photo upload fails"]),
}


def scenario(folder: Path, seed: int, front, back, store, skew, error, back_error, noise, cause, decoy, fix, notes) -> tuple[list[Path], dict[str, Any]]:
    """Write one incident. `skew` is how many seconds the back service's clock runs fast."""
    rng = random.Random(seed)
    folder.mkdir(parents=True, exist_ok=True)
    zero = dt.datetime(2026, 3, 11, 9, 0, tzinfo=UTC)
    onset = 5400  # seconds after 09:00
    lines: dict[str, list[tuple[float, str, str]]] = defaultdict(list)
    at = lambda s, extra=0: zero + dt.timedelta(seconds=s + extra)
    key = []
    for n in range(260):
        when = n * 36 + rng.random() * 20
        ident = f"req={rng.getrandbits(40):010x}"
        broken = onset <= when < onset + 1900 and rng.random() < 0.8
        lines[front].append((when, "ERROR" if broken else "INFO", (error if broken else "request ok") + f" {ident}"))
        lines[back].append((when + 0.2, "ERROR" if broken else "INFO", (back_error if broken else "handled") + f" {ident}"))
        if n % 3 == 0:
            lines[store].append((when + 0.4, "INFO", f"query done in {rng.randrange(2, 30)} ms {ident}"))
    for n in range(24):
        lines[store].append((n * 390 + 17, "WARN", noise.format(n=70 + n)))
    changes = [(onset - decoy[2] * 60, decoy[1])]
    if cause and cause[0] == "change":
        changes.append((onset - 240, cause[1]))
    elif cause:
        lines[store].append((onset - 30, "WARN", cause[1]))
    paths, places = [], {}
    for name, rows in lines.items():
        rows.sort()
        path = folder / f"{name}.log"
        with path.open("w", encoding="utf-8") as handle:
            for number, (when, level, text) in enumerate(rows, 1):
                if name == back:
                    stamp = at(when, skew).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] + " UTC"
                elif name == store:
                    stamp = (at(when) + dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S") + "+01:00"
                else:
                    stamp = at(when).strftime("%Y-%m-%dT%H:%M:%SZ")
                handle.write(f"{stamp} {level} {text}\n")
                places.setdefault((name, template(text)), (when, f"{path.name}:{number}"))
        paths.append(path)
    key += [places[front, template(error + " req=0000000000")], places[back, template(back_error + " req=0000000000")]]
    if cause and cause[0] == "log":
        key.append(places[store, template(cause[1])])
    with (folder / "changes.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Time", "Change"])
        for number, (when, text) in enumerate(sorted(changes), 2):
            writer.writerow([at(when).strftime("%Y-%m-%d %H:%M UTC"), text])
            key.append((when, f"changes.csv:{number}"))
    said = [(onset + 420 + 300 * i, text) for i, text in enumerate(notes)] + [(onset + 1900, fix), (onset + 2600, "No new errors for ten minutes, watching")]
    text = ["# Support notes 2026-03-11", "All times UTC", ""] + [f"{at(w):%H:%M} {x}" for w, x in said]
    (folder / "support-notes.md").write_text("\n".join(text) + "\n", "utf-8")
    key += [(w, f"support-notes.md:{i}") for i, (w, _) in enumerate(said, 4)]
    paths += [folder / "changes.csv", folder / "support-notes.md"]
    where = None
    if cause:
        where = next(c for w, c in key if (c.startswith("changes") and w == onset - 240) or (cause[0] == "log" and w == onset - 30))
    return paths, {"order": [c for _, c in sorted(key)], "cause": where, "skew": skew, "back": f"{back}.log"}
