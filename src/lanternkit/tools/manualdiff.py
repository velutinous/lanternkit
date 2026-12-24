"""ManualDiff: what really changed between two editions of a manual, ignoring where it moved to."""
from __future__ import annotations

import difflib
import html
import json
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .. import models
from ..core import pages as pg
from ..core import report as r
from ..core.tool import Case, Ctx, Edit, Files, Input, Result, Tool, UserError

UNITS = r"mm|cm|m|km|in|ft|kg|g|mg|lb|oz|n·?m|nm|lbf|°?c|°?f|k|v|mv|kv|a|ma|w|kw|hz|khz|mhz|psi|bar|kpa|mpa|pa|l|ml|s|sec|seconds?|min|minutes?|h|hours?|days?|weeks?|months?|years?|%|rpm|db|turns?"
MEASURE = re.compile(rf"(?<![\w.])([-+±]?\d+(?:[.,]\d+)*)\s?({UNITS})?(?![\w])", re.I)
FORBID = re.compile(r"\b(not|never|no|don't|do not|must not|cannot|can't|without|except|only|before|after|first|clockwise|counterclockwise|anticlockwise|left|right|open|close|on|off|up|down|above|below|disconnect|connect|increase|decrease|loosen|tighten)\b", re.I)
PAGE = re.compile(r"^\s*(?:-{2,}\s*)?\[?page (\d+)\]?(?:\s*-{2,})?\s*$", re.I)


@dataclass
class Unit:
    """One heading, step, paragraph or figure, and where it is."""
    text: str
    page: int
    kind: str  # heading | step | text | figure
    section: str = ""
    label: str = ""
    picture: np.ndarray | None = None


# --- reading ------------------------------------------------------------------
def _units(lines: list[tuple[int, str]]) -> list[Unit]:
    units: list[Unit] = []
    section, open_ = "", False
    repeated = {re.sub(r"\d+", "#", t.strip()) for _, t in lines if t.strip()}
    pages = len({p for p, _ in lines})
    counts = {t: len({p for p, x in lines if re.sub(r"\d+", "#", x.strip()) == t}) for t in repeated} if pages > 2 else {}
    for page, raw in lines:
        line = raw.strip()
        if not line:
            open_ = False
            continue
        if counts.get(re.sub(r"\d+", "#", line), 0) > pages / 2 or re.fullmatch(r"(page )?\d{1,4}( of \d+)?", line, re.I):
            continue  # running headers and page numbers
        if match := re.match(r"(fig(?:ure)?\.?\s*\d+)[.:]?\s*(.*)", line, re.I):
            units.append(Unit(line, page, "figure", section, match[1].lower().replace("fig.", "figure")))
            open_ = False
        elif match := re.match(r"(?:#+\s*)((?:\d+(?:\.\d+)*\.?\s+)?.+)$|(\d+(?:\.\d+)+\.?\s+[A-Z].{2,70})$", line):
            section = re.sub(r"^\d+(\.\d+)*\.?\s+", "", (match[1] or match[2]).strip())
            units.append(Unit(section, page, "heading", section))
            open_ = False
        elif match := re.match(r"(?:step\s*)?(\d{1,2})[.)]\s+(.*)", line, re.I):
            units.append(Unit(match[2], page, "step", section, match[1]))
            open_ = True
        elif match := re.match(r"[-•*]\s+(.*)", line):
            units.append(Unit(match[1], page, "text", section))
            open_ = True
        elif open_ and units and units[-1].kind in ("step", "text"):
            units[-1].text += " " + line  # a wrapped line, also across a page break
        else:
            units.append(Unit(line, page, "text", section))
            open_ = True
    return units


def read(path: Path) -> list[Unit]:
    if path.suffix.lower() != ".pdf":
        page, lines = 1, []
        try:
            text = path.read_text("utf-8-sig")
        except UnicodeDecodeError:
            raise UserError(f"{path.name} isn't plain text. Save it as UTF-8 text or PDF.") from None
        for part in re.split(r"(\f|\n)", text):
            if part == "\f":
                page += 1
            elif match := PAGE.match(part):
                page = int(match[1])
            elif part != "\n":
                lines.append((page, part))
        units = _units(lines)
    else:
        import pypdfium2

        lines, spots = [], []
        images = pg.load(path)
        with pypdfium2.PdfDocument(str(path)) as book:
            for n, page in enumerate(book, 1):
                text = page.get_textpage()
                rows: dict[int, list] = {}
                for i in range(text.count_rects()):
                    a, b, c, d = text.get_rect(i)
                    rows.setdefault(round((b + d) / 2 / 3), []).append((a, b, c, d, text.get_text_bounded(a, b, c, d).strip()))
                high, last = page.get_height(), None
                for _, parts in sorted(rows.items(), reverse=True):
                    parts.sort()
                    top, low = max(q[3] for q in parts), min(q[1] for q in parts)
                    if last is not None and last - top > 0.9 * (top - low):
                        lines.append((n, ""))
                    lines.append((n, " ".join(q[4] for q in parts)))
                    spots.append((n, lines[-1][1], (high - top) * 150 / 72, (high - low) * 150 / 72))
                    last = low
                lines.append((n, "")) if last is not None and re.search(r"[.!?:]$", lines[-1][1]) else None
        if not any(t for _, t in lines):  # a scan: read the pictures
            for n, image in enumerate(images, 1):
                found = models.read_text(image[:, :, ::-1])
                lines += [(n, q.text) for q in found] + [(n, "")]
                spots += [(n, q.text, q.box[1], q.box[3]) for q in found]
        units = _units(lines)
        for unit in (u for u in units if u.kind == "figure"):
            unit.picture = _figure(images[unit.page - 1], [s for s in spots if s[0] == unit.page], unit.text)
    if not units:
        raise UserError(f"{path.name} has no text to compare.")
    return units


def _figure(page: np.ndarray, spots: list, caption: str) -> np.ndarray | None:
    """The drawing sits between its caption and the nearest ordinary line of text above."""
    at = next((s for s in spots if s[1].strip() == caption), None)
    if not at:
        return None
    above = [s[3] for s in spots if s[3] < at[2] - 40 and len(s[1]) > 25]
    top, bottom = int(max(above, default=0)) + 6, int(at[2]) - 4
    grey = cv2.cvtColor(page[top:bottom], cv2.COLOR_RGB2GRAY)
    ys, xs = np.nonzero(grey < 170)
    return page[top + ys.min() : top + ys.max() + 1, xs.min() : xs.max() + 1] if len(xs) > 50 else None


# --- matching -----------------------------------------------------------------
def align(old: list[Unit], new: list[Unit]) -> list[tuple[int | None, int | None, float]]:
    """Best one-to-one matching in reading order, then a second look for pieces that moved."""
    va, vb = models.embed([u.text for u in old]), models.embed([u.text for u in new])
    meaning = va @ vb.T
    score = np.zeros_like(meaning)
    for i, a in enumerate(old):
        for j, b in enumerate(new):
            if (a.kind == "heading") != (b.kind == "heading") or (a.kind == "figure") != (b.kind == "figure"):
                continue
            same = difflib.SequenceMatcher(None, a.text.lower().split(), b.text.lower().split(), autojunk=False).ratio()
            score[i, j] = 0.5 * same + 0.5 * max(0.0, float(meaning[i, j])) + (0.05 if a.section == b.section else 0) + (0.1 if a.kind == "figure" and a.label == b.label else 0)
    least = 0.55
    best = np.zeros((len(old) + 1, len(new) + 1))
    for i in range(len(old) - 1, -1, -1):
        for j in range(len(new) - 1, -1, -1):
            best[i, j] = max(best[i + 1, j], best[i, j + 1], best[i + 1, j + 1] + score[i, j] - least + 0.01 if score[i, j] >= least else 0)
    pairs, i, j = [], 0, 0
    while i < len(old) and j < len(new):
        if score[i, j] >= least and abs(best[i, j] - (best[i + 1, j + 1] + score[i, j] - least + 0.01)) < 1e-9:
            pairs.append((i, j, float(score[i, j])))
            i, j = i + 1, j + 1
        elif best[i + 1, j] >= best[i, j + 1]:
            i += 1
        else:
            j += 1
    left, right = set(range(len(old))) - {p[0] for p in pairs}, set(range(len(new))) - {p[1] for p in pairs}
    for i, j in sorted(((i, j) for i in left for j in right), key=lambda p: -score[p]):
        if score[i, j] >= 0.75 and i in left and j in right:
            pairs.append((i, j, float(score[i, j])))
            left.discard(i)
            right.discard(j)
    return [*pairs, *[(i, None, 0.0) for i in left], *[(None, j, 0.0) for j in right]]


def measures(text: str) -> list[str]:
    return [" ".join(x for x in (m[1].replace(",", ""), m[2]) if x) for m in MEASURE.finditer(text)]


def compare(old: list[Unit], new: list[Unit]) -> list[dict[str, Any]]:
    changes = []
    for i, j, score in align(old, new):
        a, b = old[i] if i is not None else None, new[j] if j is not None else None
        item = {"section": (b or a).section, "kind": (b or a).kind, "old": a.text if a else "", "new": b.text if b else "", "old_page": a.page if a else None, "new_page": b.page if b else None,
                "order": j if j is not None else i, "what": "", "why": "", "score": round(score, 2)}
        if a is None or b is None:
            item["what"], item["why"] = ("added", "Only in the new edition") if a is None else ("removed", "Only in the old edition")
        else:
            plain = lambda t: re.sub(r"[\W_]+", " ", re.sub(r"(?<=\d),(?=\d)", "", t.lower())).strip()
            nums = measures(a.text), measures(b.text)
            words = [[w.lower() for w in FORBID.findall(t)] for t in (a.text, b.text)]
            picture = _pictures(a.picture, b.picture)
            if [x.lower() for x in nums[0]] != [x.lower() for x in nums[1]]:
                gone, came = [x for x in nums[0] if x not in nums[1]], [x for x in nums[1] if x not in nums[0]]
                item["what"], item["why"] = "measurement", f"{', '.join(gone) or 'nothing'} became {', '.join(came) or 'nothing'}" if gone or came else "The same numbers are in a different order"
            elif words[0] != words[1]:
                gone, came = [x for x in words[0] if x not in words[1]], [x for x in words[1] if x not in words[0]]
                item["what"], item["why"] = "instruction", f"“{', '.join(gone) or 'nothing'}” became “{', '.join(came) or 'nothing'}”" if gone or came else "The order of the words that carry the instruction changed"
            elif picture:
                item["what"], item["why"] = "diagram", picture
            elif plain(a.text) != plain(b.text):
                item["what"], item["why"] = "wording", "The words changed, but no number, direction or warning word did"
            elif a.kind == "step" and a.label != b.label:
                item["what"], item["why"] = "renumbered", f"Step {a.label} is now step {b.label}"
            elif a.page != b.page:
                item["what"], item["why"] = "moved", "Same text on another page"
            else:
                continue
        changes.append(item)
    rank = ["measurement", "instruction", "diagram", "removed", "added", "wording", "renumbered", "moved"]
    return sorted(changes, key=lambda c: (rank.index(c["what"]), c["order"]))


def _pictures(a: np.ndarray | None, b: np.ndarray | None) -> str:
    if a is None or b is None:
        return "" if a is None and b is None else "The drawing is only in one edition"
    tall = [x.shape[1] / x.shape[0] for x in (a, b)]
    if abs(tall[0] - tall[1]) > 0.08 * tall[0]:
        return "The drawing has a different shape"
    ink = [cv2.dilate((cv2.cvtColor(cv2.resize(x, (400, 300), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY) < 190).astype("uint8"), np.ones((5, 5))) for x in (a, b)]
    thin = [cv2.erode(x, np.ones((3, 3))) for x in ink]
    lost = int(((thin[0] > 0) & (ink[1] == 0)).sum()), int(((thin[1] > 0) & (ink[0] == 0)).sum())
    share = sum(lost) / max(1, (thin[0] | thin[1]).sum())
    return f"About {share:.0%} of the drawing's lines are different" if share > 0.02 else ""


def _marked(old: str, new: str) -> tuple[r.Html, r.Html]:
    a, b = old.split(), new.split()
    sides: list[list[str]] = [[], []]
    for op, i0, i1, j0, j1 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        for side, part in zip(sides, (a[i0:i1], b[j0:j1])):
            if part:
                text = html.escape(" ".join(part))
                side.append(text if op == "equal" else f"<mark>{text}</mark>")
    return r.Html(" ".join(sides[0])), r.Html(" ".join(sides[1]))


NAMES = {"measurement": "Changed measurement", "instruction": "Changed instruction", "diagram": "Changed diagram", "removed": "Removed", "added": "Added", "wording": "Reworded", "renumbered": "Renumbered", "moved": "Moved only"}


class ManualDiff(Tool):
    slug = "manualdiff"
    name = "ManualDiff"
    tagline = "Find what really changed between two editions of a manual."
    sample = "Two editions of a pump manual, where text moved pages and one torque setting changed"
    models = ("embed", "ocr")
    method = ("Matches sections and steps by meaning, and reads scanned pages", "Order-keeping alignment, number and direction checks, drawing comparison")
    untested = "Real manuals, multi-column pages and photographs"
    inputs = [Input("old", "Old edition", ".txt,.md,.pdf", "In text files, mark pages with a line such as [page 2]."), Input("new", "New edition", ".txt,.md,.pdf")]
    cases = [
        Case("sample", "A pump manual, repaginated", "Most text only moved to other pages. One torque setting changed, and that comes first.", r"1 changed measurement"),
        Case("tricky", "The same manual twice, only repaginated", "Nothing changed but the page breaks. It shouldn't raise a false alarm.", r"Nothing that matters changed"),
        Case("other", "Two PDFs with a changed drawing", "The words are the same, but the valve in figure 1 points the other way.", r"1 changed diagram"),
    ]
    edit = Edit("new", "Close the drain valve before", "Open the drain valve before", "Change “Close” to “Open” in a step of the new edition.", r"1 changed instruction")
    limits = ["It compares text and line drawings. It can't tell whether a change is safe or correct.", "Two pieces of text that were both rewritten and moved may show as removed and added.",
              "Columns, tables and photographs in PDFs may come out in the wrong order."]

    def fixture(self, folder: Path) -> Files:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "pump-manual-A.txt").write_text(paged(PUMP, [7, 14]), "utf-8")
        new = [line.replace("25 Nm", "35 Nm").replace("Check the seal for wear.", "Inspect the seal for wear.") for line in PUMP]
        (folder / "pump-manual-B.txt").write_text(paged(new, [4, 9, 13, 17]), "utf-8")
        return {"old": [folder / "pump-manual-A.txt"], "new": [folder / "pump-manual-B.txt"]}

    def case(self, folder: Path, key: str) -> Files:
        if key == "tricky":
            (folder / "manual-A.txt").write_text(paged(PUMP, [7, 14]), "utf-8")
            (folder / "manual-B.txt").write_text(paged(PUMP, [3, 11]), "utf-8")
            return {"old": [folder / "manual-A.txt"], "new": [folder / "manual-B.txt"]}
        for name, turned in (("A", False), ("B", True)):
            write_pdf(folder / f"valve-{name}.pdf", turned)
        return {"old": [folder / "valve-A.pdf"], "new": [folder / "valve-B.pdf"]}

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        ctx.step("Reading the old edition", 0.1)
        old = read(files["old"][0])
        ctx.step("Reading the new edition", 0.35)
        new = read(files["new"][0])
        if len(old) * len(new) > 4_000_000:
            raise UserError("These manuals are too long to compare at once. Split them by chapter.")
        ctx.step("Matching sections and steps", 0.6)
        changes = compare(old, new)
        count = {k: sum(c["what"] == k for c in changes) for k in NAMES}
        matters = [c for c in changes if c["what"] in ("measurement", "instruction", "diagram", "removed", "added")]
        doubts = [f"“{c['new'][:70]}” on page {c['new_page']} is a loose match to page {c['old_page']}. Check that they're the same step." for c in changes if c["what"] in ("measurement", "instruction") and c["score"] < 0.75]
        kept = sum(1 for _ in new) - sum(c["new_page"] is not None and c["what"] not in ("moved", "renumbered") for c in changes)
        if not any(a.section == b.section for a in old for b in new[:200]) and len(matters) > 0.7 * len(old):
            doubts.append("These two files have very little in common. Check that they're editions of the same manual.")
        many = lambda n, name: f"{n} {name.lower()}{'s' if n != 1 and name[-1] != 'd' else ''}"
        headline = ", ".join(many(count[k], NAMES[k]) for k in ("measurement", "instruction", "diagram", "removed", "added") if count[k]) if matters else "Nothing that matters changed"
        headline = headline[0].upper() + headline[1:] + f". {count['moved'] + count['renumbered']} pieces only moved."
        rows = []
        for c in changes:
            a, b = _marked(c["old"], c["new"])
            rows.append([NAMES[c["what"]], r.join([a, r.el("p", r.el("a", f"Old page {c['old_page']}", href=f"#old{c['old_page']}"))]) if c["old_page"] else "", r.join([b, r.el("p", r.el("a", f"New page {c['new_page']}", href=f"#new{c['new_page']}"))]) if c["new_page"] else "", c["why"]])
        first = [x for x, c in zip(rows, changes) if c["what"] not in ("moved", "renumbered", "wording")]
        rest = [x for x, c in zip(rows, changes) if c["what"] in ("moved", "renumbered", "wording")]
        full = lambda units, side: [r.el("section", r.el("h3", f"{side.title()} page {n}"), *[r.el("p", (f"{u.label}. " if u.kind == "step" else "") + u.text) for u in units if u.page == n], id=f"{side}{n}") for n in sorted({u.page for u in units})]
        r.write(out / "report.html", "ManualDiff result", r.el("h1", headline), r.doubts(doubts), r.table(["Change", "Old edition", "New edition", "Why"], first, "Changes to read first") if first else "",
                r.table(["Change", "Old edition", "New edition", "Why"], rest, "Moved, renumbered or reworded") if rest else "", r.el("h2", "Both editions"), r.el("div", r.el("div", *full(old, "old")), r.el("div", *full(new, "new")), class_="pair"))
        lines = [f"# {headline}", ""] + [f"- **{NAMES[c['what']]}** ({c['section'] or 'start'}): {c['why']}.\n  - Old, page {c['old_page']}: {c['old']}\n  - New, page {c['new_page']}: {c['new']}" for c in changes if c["what"] not in ("moved", "renumbered")]
        (out / "changes.md").write_text("\n".join(lines) + "\n", "utf-8")
        (out / "changes.json").write_text(json.dumps(changes, indent=1, ensure_ascii=False), "utf-8")
        return Result(headline, [("Pieces compared", str(len(new))), ("Unchanged or only moved", str(kept)), ("Reworded only", str(count["wording"]))], doubts, ["changes.md", "changes.json", "report.html"], data={"changes": changes})

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        """Ten manuals with known edits. A baseline line diff sees every moved page break and rewording as a change."""
        tally = {"manualdiff": [0, 0, 0], "baseline": [0, 0, 0]}
        for seed in range(10):
            old, new, truth = edited(seed)
            folder = work / str(seed)
            folder.mkdir(parents=True)
            (folder / "a.txt").write_text(old, "utf-8")
            (folder / "b.txt").write_text(new, "utf-8")
            got = {c["new"] or c["old"] for c in compare(read(folder / "a.txt"), read(folder / "b.txt")) if c["what"] not in ("moved", "renumbered", "wording")}
            clean = lambda t: re.sub(r"^\d+\. |^## ", "", t)
            lines = {clean(x[2:]) for x in difflib.ndiff(old.splitlines(), new.splitlines()) if x[0] == "+" and x[2:].strip()}
            lines |= {clean(x[2:]) for x in difflib.ndiff(old.splitlines(), new.splitlines()) if x[0] == "-" and clean(x[2:]) in truth}
            for key, found in (("manualdiff", got), ("baseline", lines)):
                tally[key][0] += len(truth)
                tally[key][1] += len(truth & found)
                tally[key][2] += len(found - truth)
        show = lambda t: {"real_changes_found": f"{t[1]} of {t[0]}", "false_alarms": t[2]}
        return {"what": "Ten generated manuals. Each has new page breaks, moved sections and rewording that doesn't matter, plus changed numbers, reversed instructions, and added or removed steps that do.",
                "manualdiff": show(tally["manualdiff"]), "baseline": {"method": "Line-by-line text diff", **show(tally["baseline"])}}


PUMP = ["## 1 Before you start", "Read this manual before you touch the pump.", "Keep children away from the work area.", "## 2 Mounting the pump", "1. Place the pump on a level base.", "2. Fit the four M10 bolts.",
        "3. Tighten each bolt to 25 Nm.", "4. Leave 300 mm of space behind the motor.", "## 3 Connecting the pipes", "1. Close the drain valve before you connect the inlet pipe.", "2. Wrap the thread with sealing tape.",
        "3. Turn the inlet pipe clockwise until it stops.", "## 4 First start", "1. Fill the pump with 2 litres of clean water.", "2. Switch on the power.", "3. Wait 30 seconds for the pressure to reach 4 bar.",
        "Never run the pump dry.", "## 5 Maintenance", "Check the seal for wear.", "Replace the oil every 12 months.", "Disconnect the power before you open the cover."]


def paged(lines: list[str], breaks: list[int]) -> str:
    out, page = ["[page 1]"], 1
    for n, line in enumerate(lines):
        if n in breaks:
            page += 1
            out.append(f"[page {page}]")
        out += ([""] if line.startswith("##") else []) + [line, ""]
    return "\n".join(out) + "\n"


def edited(seed: int) -> tuple[str, str, set[str]]:
    rng = random.Random(4100 + seed)
    things = ["filter", "fan belt", "side panel", "heater", "gauge", "hose clamp", "control board", "bearing", "coupling", "float switch"]
    rng.shuffle(things)
    templates = ["Tighten the {t} screws to {n} Nm.", "Turn the {t} clockwise to lock it.", "Replace the {t} every {n} months.", "Leave {n} mm of space around the {t}.", "Disconnect the power before you remove the {t}.",
                 "Clean the {t} with a dry cloth.", "Do not oil the {t}.", "Check that the {t} sits flat.", "Heat the {t} to {n} °C.", "Open the {t} cover."]
    parts = []
    for t in things[:5]:
        parts.append((f"## Working on the {t}", [x.format(t=t, n=rng.randrange(5, 90)) for x in rng.sample(templates, 5)]))
    new, truth = [(h, list(s)) for h, s in parts], set()
    swaps = [("clockwise", "counterclockwise"), ("Do not oil", "Oil"), ("before", "after"), ("Open", "Close")]
    for _, steps in new:
        n = rng.randrange(5)
        if match := re.search(r"\d+", steps[n]):
            steps[n] = steps[n].replace(match[0], str(int(match[0]) + rng.randrange(1, 9)))
            truth.add(steps[n])
        elif swap := next((s for s in swaps if s[0] in steps[n]), None):
            steps[n] = steps[n].replace(*swap)
            truth.add(steps[n])
        else:
            steps[n] = steps[n].replace("Clean", "Wipe").replace("Check that", "Make sure")
    extra = f"Write the date on the {things[7]} label."
    new[1][1].insert(2, extra)
    truth.add(extra)
    truth.add(new[2][1].pop(4) if new[2][1][4] not in truth else new[2][1].pop(0))
    truth = {t for t in truth if t in {s for _, x in new for s in x} or t in {s for _, x in parts for s in x}}
    new[3], new[4] = new[4], new[3]
    write = lambda q, size: paged([line for h, s in q for line in (h, *[f"{n}. {x}" for n, x in enumerate(s, 1)])], list(range(size, 40, size)))
    return write(parts, 8), write(new, 5), truth


def write_pdf(path: Path, turned: bool) -> None:
    """A one-page PDF with real text and a line drawing. Made by hand, so the demo needs no PDF writer."""
    text = ["Valve sheet", "The valve controls the flow of water into the tank.", "Set the handle as shown in the figure below."]
    draw = ["BT /F1 13 Tf 60 780 Td 20 TL"] + [f"({t}) Tj T*" for t in text] + ["(Figure 1: Handle position for normal use) Tj".join(["1 0 0 1 60 470 Tm ", ""]), "T* T* (Check the handle once a week.) Tj ET"]
    draw += ["2 w 180 560 m 400 560 l S 180 620 m 400 620 l S 260 560 m 320 620 l S 260 620 m 320 560 l S 290 590 m 290 665 l S", "4 w 290 665 m " + ("230" if turned else "350") + " 665 l S"]
    stream = "\n".join(draw).encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream)]
    data, places = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        places.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    start = len(data)
    data += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % p for p in places) + b"trailer << /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % start
    path.write_bytes(data)
