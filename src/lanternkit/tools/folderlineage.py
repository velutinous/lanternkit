"""FolderLineage: which copy of a file is really the latest, going by what's in it and not by its name."""
from __future__ import annotations

import csv
import difflib
import hashlib
import html
import json
import random
import re
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import numpy as np

from .. import models
from ..core import report as r
from ..core.tool import Case, Ctx, Edit, Files, Input, Result, Tool, UserError

MARK = re.compile(r"\b(?:version|revision|rev\.?|issue|edition)[: ]+v?(\d+(?:\.\d+)*)", re.I)
MOST = 200


@dataclass
class Doc:
    name: str
    lines: list[str]
    digest: str
    mark: tuple[int, ...] | None = None
    same_as: str = ""


def read(path: Path) -> list[str]:
    """The text of a file, line by line. Nothing is ever written back."""
    if path.suffix.lower() == ".docx":
        try:
            with zipfile.ZipFile(path) as box:
                if box.getinfo("word/document.xml").file_size > 50_000_000:
                    raise UserError(f"{path.name} is too large.")
                tree = ElementTree.fromstring(box.read("word/document.xml"))
        except (KeyError, zipfile.BadZipFile, ElementTree.ParseError):
            raise UserError(f"{path.name} can't be opened as a Word file.") from None
        space = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        text = "\n".join("".join(t.text or "" for t in p.iter(f"{space}t")) for p in tree.iter(f"{space}p"))
    else:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", "replace")
        if "\0" in text:
            raise UserError(f"{path.name} isn't text. FolderLineage reads text, code, CSV and Word files.")
    return [x for x in (re.sub(r"\s+", " ", line).strip() for line in text.splitlines()) if x]


def edits(a: list[str], b: list[str]) -> tuple[list[str], list[str], int]:
    """Lines lost, lines gained and lines reworded, going from a to b."""
    lost, gained, reworded = [], [], 0
    for op, i0, i1, j0, j1 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        lost += a[i0:i1]
        gained += b[j0:j1]
        reworded += min(i1 - i0, j1 - j0)
    return lost, gained, reworded


@dataclass
class Family:
    docs: list[Doc]
    links: list[tuple[int, int]]  # parent, child
    sure: bool
    why: str

    def ends(self) -> list[int]:
        parents = {a for a, _ in self.links}
        return [n for n in range(len(self.docs)) if n not in parents]


def _families(docs: list[Doc]) -> list[list[Doc]]:
    """Files that share much of their text, or share some and are about the same thing."""
    vectors = models.embed([" ".join(d.lines)[:1500] for d in docs])
    group = list(range(len(docs)))
    for i, a in enumerate(docs):
        for j in range(i):
            both = sum((Counter(a.lines) & Counter(docs[j].lines)).values())
            share = both / max(1, min(len(a.lines), len(docs[j].lines)))
            if share > 0.5 or share > 0.2 and float(vectors[i] @ vectors[j]) > 0.8:
                old, new = group[i], group[j]
                group = [new if g == old else g for g in group]
    return [[d for d, g in zip(docs, group) if g == k] for k in dict.fromkeys(group)]


def tree(docs: list[Doc]) -> Family:
    """The cheapest way to get from one version to all the others. Adding text is a small step, losing it a big one."""
    count = len(docs)
    if count == 1:
        return Family(docs, [], True, "")
    far = np.zeros((count, count))
    for i in range(count):
        for j in range(i):
            lost, gained, _ = edits(docs[i].lines, docs[j].lines)
            far[i, j] = far[j, i] = len(lost) + len(gained)
    joined, links = {0}, []
    while len(joined) < count:
        a, b = min(((a, b) for a in joined for b in range(count) if b not in joined), key=lambda p: (far[p], p))
        links.append((a, b))
        joined.add(b)

    def grown(root: int) -> tuple[list[tuple[int, int]], float, bool]:
        out, reach, cost, marked = [], [root], 0.0, False
        for at in reach:
            for a, b in links:
                to = b if a == at else a if b == at else None
                if to is None or to in reach:
                    continue
                lost, gained, reworded = edits(docs[at].lines, docs[to].lines)
                cost += (len(lost) - reworded) - (len(gained) - reworded)
                old, new = docs[at].mark, docs[to].mark
                if old and new and old != new:
                    marked = True
                    cost += -20 if new > old else 20
                out.append((at, to))
                reach.append(to)
        return out, cost, marked

    options = sorted(((grown(n), n) for n in range(count)), key=lambda x: (x[0][1], x[1]))
    (best, cost, marked), _ = options[0]
    sure = options[1][0][1] - cost >= 2
    why = "Version numbers written inside the files agree with this order" if marked and sure else "Text was added step by step, which is how documents usually grow" if sure else "Nothing inside these files shows which one came first"
    return Family(docs, best, sure, why)


def clashes(base: Doc, a: Doc, b: Doc) -> list[str]:
    """Lines of the shared version that both later versions changed."""
    def touched(new: Doc) -> set[int]:
        return {i for op, i0, i1, _, _ in difflib.SequenceMatcher(None, base.lines, new.lines, autojunk=False).get_opcodes() if op != "equal" for i in range(i0, i1)}
    return [base.lines[i] for i in sorted(touched(a) & touched(b))]


def _draw(family: Family) -> r.Html:
    """The version tree, left to right."""
    kids: dict[int, list[int]] = {}
    for a, b in family.links:
        kids.setdefault(a, []).append(b)
    root = next(n for n in range(len(family.docs)) if n not in {b for _, b in family.links})
    place, row = {}, [0]

    def put(node: int, depth: int) -> None:
        if not kids.get(node):
            place[node] = (depth, row[0])
            row[0] += 1
            return
        for kid in kids[node]:
            put(kid, depth + 1)
        place[node] = (depth, sum(place[k][1] for k in kids[node]) / len(kids[node]))
    put(root, 0)
    wide, ends = 250, set(family.ends())
    at = lambda n: (10 + place[n][0] * (wide + 40), 10 + place[n][1] * 60)
    parts = [f'<path d="M{at(a)[0] + wide} {at(a)[1] + 21} L{at(b)[0]} {at(b)[1] + 21}" stroke="currentColor" fill="none" stroke-width="2"/>' for a, b in family.links]
    for n, doc in enumerate(family.docs):
        x, y = at(n)
        name = doc.name if len(doc.name) < 30 else doc.name[:27] + "…"
        parts.append(f'<rect x="{x}" y="{y}" width="{wide}" height="42" rx="6" fill="none" stroke="currentColor" stroke-width="{3 if n in ends else 1}"/><text x="{x + 10}" y="{y + 26}" fill="currentColor" font-size="14">{html.escape(name)}</text>')
    width, height = 20 + (max(d for d, _ in place.values()) + 1) * (wide + 40), 20 + row[0] * 60
    words = "; ".join(f"{family.docs[b].name} comes from {family.docs[a].name}" for a, b in family.links)
    return r.Html(f'<div class="scroll" tabindex="0" role="region" aria-label="Version tree"><svg width="{width}" height="{height}" role="img" aria-label="{html.escape(words, quote=True)}">{"".join(parts)}</svg></div>')


class FolderLineage(Tool):
    slug = "folderlineage"
    name = "FolderLineage"
    tagline = "Find the latest version of a file in a messy folder."
    sample = "Seven files with misleading names, where two people changed the same report separately"
    models = ("embed",)
    method = ("Spots files about the same thing", "Fingerprints for copies, line comparison, and the shortest route between versions")
    untested = "Real folders, spreadsheets, images and very long files"
    inputs = [Input("files", "Files from the folder", ".txt,.md,.csv,.json,.html,.py,.js,.docx", "Choose all the copies at once. They're only read, never changed.", multiple=True)]
    cases = [
        Case("sample", "A folder with misleading names", "“report_final” is the oldest, and two people edited the same draft separately. There is no single latest version.", r"2 separate edits"),
        Case("tricky", "Two versions with nothing to date them", "One sentence differs and nothing says which came first. It should say it can't tell.", r"can't tell which"),
    ]
    edit = Edit("files", "Drivers need a new timetable.", "Drivers have agreed to the new timetable.", "Edit a sentence in the exact copy, so that it becomes a third separate edit.", r"3 separate edits", 4)
    limits = ["It looks at text only. Names and dates are shown but never decide the order.", "If someone deleted text on purpose, a shorter newer version can look older.",
              "A version that's missing from the folder leaves a gap it can't see."]

    def fixture(self, folder: Path) -> Files:
        folder.mkdir(parents=True, exist_ok=True)
        base = REPORT
        longer = [*base[:4], "Two buses need new brakes before winter.", *base[4:], "The depot roof was repaired in August."]
        ann = [x.replace("carried 4,100 passengers", "carried 4,350 passengers") for x in longer]
        bob = [*longer[:-1], "The depot roof was repaired in September.", "The website needs a new map."]
        files = {"report_final.txt": base, "report_old.txt": ann, "report_v9 (2).txt": longer, "Copy of report.txt": bob, "report_FINAL_really.txt": longer,
                 "shopping list.txt": ["Milk", "Bread", "Two lemons", "Batteries"], "notes.txt": ["Call the garage about the wing mirror.", "Ask Sana for the August photos."]}
        for name, lines in files.items():
            (folder / name).write_text("\n\n".join(lines) + "\n", "utf-8")
        return {"files": [folder / n for n in files]}

    def case(self, folder: Path, key: str) -> Files:
        for name, day in (("agenda.txt", "Tuesday"), ("agenda new.txt", "Thursday")):
            (folder / name).write_text("\n".join(["Agenda for the garden club", f"We meet on {day} at noon.", "Seeds and tools", "Plans for the pond", "Any other business"]) + "\n", "utf-8")
        return {"files": [folder / "agenda.txt", folder / "agenda new.txt"]}

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        paths = files["files"]
        if len(paths) > MOST:
            raise UserError(f"That's {len(paths)} files. Do up to {MOST} at a time.")
        if len(paths) < 2:
            raise UserError("Add at least two files to compare.")
        docs: list[Doc] = []
        for n, path in enumerate(paths):
            ctx.step(f"Reading {path.name}", 0.3 * n / len(paths))
            lines = read(path)
            mark = next((m[1] for x in lines[:8] if (m := MARK.search(x))), None)
            doc = Doc(path.name, lines, hashlib.sha256("\n".join(lines).encode()).hexdigest(), tuple(map(int, mark.split("."))) if mark else None)
            twin = next((d for d in docs if d.digest == doc.digest and not d.same_as), None)
            doc.same_as = twin.name if twin else ""
            docs.append(doc)
        empty = [d.name for d in docs if not d.lines]
        ctx.step("Grouping versions of the same file", 0.5)
        groups = _families([d for d in docs if not d.same_as and d.lines])
        ctx.step("Working out the order", 0.7)
        families = [tree(g) for g in groups if len(g) > 1]
        alone = [g[0] for g in groups if len(g) == 1]
        doubts, body, plan = [], [], []
        for number, family in enumerate(families, 1):
            names = [d.name for d in family.docs]
            ends = [family.docs[n] for n in family.ends()]
            copies = {d.name: d.same_as for d in docs if d.same_as in names}
            title = f"Family {number}: {len(names) + len(copies)} files"
            body.append(r.el("h2", title))
            if not family.sure:
                doubts.append(f"I can't tell which of {', '.join('“' + n + '”' for n in names)} is the latest. {family.why}.")
            elif len(ends) > 1:
                doubts.append(f"{' and '.join('“' + d.name + '”' for d in ends)} were edited separately. Neither holds all the changes, so someone needs to combine them.")
            body += [r.el("p", family.why + "." + ("" if family.sure else " The drawing shows how they're related, not their order.")), _draw(family)]
            rows = []
            for a, b in family.links:
                lost, gained, _ = edits(family.docs[a].lines, family.docs[b].lines)
                rows.append([f"{family.docs[a].name} to {family.docs[b].name}", r.join([r.el("p", "− " + x) for x in lost[:12]]), r.join([r.el("p", "+ " + x) for x in gained[:12]])])
            body.append(r.table(["Step", "Lines that went", "Lines that came"], rows, "What changed at each step"))
            conflict = []
            if len(ends) > 1:
                parents = {b: a for a, b in family.links}
                def line_back(n: int) -> list[int]:
                    return [n] if n not in parents else [n, *line_back(parents[n])]
                ids = family.ends()
                for i, a in enumerate(ids):
                    for b in ids[:i]:
                        shared = next(n for n in line_back(a) if n in line_back(b))
                        hit = clashes(family.docs[shared], family.docs[a], family.docs[b])
                        conflict += [(family.docs[b].name, family.docs[a].name, x) for x in hit]
                body.append(r.table(["First file", "Second file", "Line both changed"], conflict, "Lines to settle by hand") if conflict else r.el("p", "The separate edits touch different lines, so they can be combined without a conflict."))
            if copies:
                body.append(r.table(["File", "Same text as"], sorted(copies.items()), "Copies"))
            plan.append({"files": names, "latest": [d.name for d in ends] if family.sure else [], "sure": family.sure, "why": family.why, "steps": [[names[a], names[b]] for a, b in family.links], "copies": copies, "lines_both_changed": conflict})
        if alone:
            body.append(r.table(["File"], [[d.name] for d in alone], "Files with no other version here"))
        if empty:
            doubts.append(f"{', '.join(empty)} {'has' if len(empty) == 1 else 'have'} no text.")
        lead = plan[0] if plan else None
        if not lead:
            headline = "None of these files are versions of each other."
        elif not lead["sure"]:
            headline = "These are versions of one file, but I can't tell which is the latest."
        elif len(lead["latest"]) > 1:
            headline = f"No single latest version. There are {len(lead['latest'])} separate edits to combine."
        else:
            headline = f"The latest version is “{lead['latest'][0]}”."
        r.write(out / "report.html", "FolderLineage result", r.el("h1", headline), r.doubts(doubts), *body)
        (out / "versions.json").write_text(json.dumps({"families": plan, "alone": [d.name for d in alone]}, indent=1, ensure_ascii=False), "utf-8")
        with (out / "files.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            sheet = csv.writer(handle)
            sheet.writerow(["File", "Family", "Comes from", "Standing"])
            for number, p in enumerate(plan, 1):
                before = {b: a for a, b in p["steps"]}
                for name in p["files"]:
                    sheet.writerow([name, number, before.get(name, "") if p["sure"] else "", "Can't tell" if not p["sure"] else ("Latest" if len(p["latest"]) == 1 else "Separate edit") if name in p["latest"] else "Older"])
                sheet.writerows([[a, number, b, "Copy"] for a, b in p["copies"].items()])
            sheet.writerows([[d.name, "", "", "No other version"] for d in alone])
        return Result(headline, [("Files read", str(len(docs))), ("Exact copies", str(sum(bool(d.same_as) for d in docs))), ("Groups of versions", str(len(families))), ("Files on their own", str(len(alone)))], doubts, ["versions.json", "files.csv", "report.html"], data={"families": plan})

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        ours = names = dates = right_links = links = 0
        total = 30
        for seed in range(total):
            made, truth, ends = history(seed)
            order = list(made)
            random.Random(seed).shuffle(order)
            family = tree([Doc(n, made[n], n) for n in order])
            got = {family.docs[n].name for n in family.ends()}
            ours += family.sure and got == ends
            names += {max(order, key=lambda n: ("final" in n.lower(), "new" in n.lower(), n))} == ends
            dates += {random.Random(seed + 99).choice(order)} == ends
            links += len(truth)
            right_links += len(truth & {(family.docs[a].name, family.docs[b].name) for a, b in family.links})
        return {"what": "Thirty generated file histories of 4 to 7 versions. Half end in two separate edits. File names were given out at random.",
                "folderlineage": {"right_latest_version_or_versions": f"{ours} of {total}", "right_steps_between_versions": f"{right_links} of {links}"},
                "baseline": {"method": "The file whose name says final, new or the highest number. It can only name one file", "right_latest_version_or_versions": f"{names} of {total}"}}


REPORT = ["Community bus report", "The service carried 4,100 passengers in the summer.", "Most trips were on Saturday mornings.", "The northern route is still the busiest.",
          "Fuel cost less than last year.", "Drivers need a new timetable.", "The next meeting is in October."]


def history(seed: int) -> tuple[dict[str, list[str]], set[tuple[str, str]], set[str]]:
    rng = random.Random(7000 + seed)
    who, does, what = ["The office", "Our team", "The library", "A volunteer", "The council", "The school"], ["ordered", "repaired", "counted", "painted", "moved", "checked"], ["the chairs", "the maps", "the lights", "the gates", "the radios", "the signs", "the lockers"]
    line = lambda: f"{rng.choice(who)} {rng.choice(does)} {rng.choice(what)} in week {rng.randrange(1, 53)}."
    names = ["report final.txt", "report new.txt", "report (1).txt", "old report.txt", "report v7.txt", "report v2.txt", "draft.txt", "report copy.txt"]
    rng.shuffle(names)

    def later(lines: list[str]) -> list[str]:
        out = list(lines)
        for _ in range(rng.randrange(2, 5)):
            out.insert(rng.randrange(len(out) + 1), line())
        for _ in range(rng.randrange(0, 3)):
            out[rng.randrange(len(out))] = line()
        if rng.random() < 0.3:
            out.pop(rng.randrange(len(out)))
        return out
    made, truth = {names[0]: [line() for _ in range(12)]}, set()
    chain = [names[0]]
    for n in range(1, rng.randrange(3, 6)):
        made[names[n]] = later(made[chain[-1]])
        truth.add((chain[-1], names[n]))
        chain.append(names[n])
    ends = {chain[-1]}
    if seed % 2:
        at = chain[-2]
        name = names[len(chain)]
        made[name] = later(made[at])
        truth.add((at, name))
        ends.add(name)
    return made, truth, ends
