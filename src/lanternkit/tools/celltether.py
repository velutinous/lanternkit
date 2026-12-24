"""CellTether: tables out of scanned pages, with every cell tied to the place it came from."""
from __future__ import annotations

import csv
import difflib
import json
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .. import models
from ..core import pages as pg
from ..core import report as r
from ..core.tool import Action, Case, Ctx, Files, Input, Option, Result, Tool, UserError

NUMBER = re.compile(r"^\(?-?[£$€]?\s?-?\d[\d,. ]*\)?%?$")


@dataclass
class Cell:
    text: str = ""
    page: int = 0
    box: tuple[int, int, int, int] = (0, 0, 0, 0)
    score: float = 1.0
    problem: str = ""


@dataclass
class Sheet:
    header: list[Cell]
    rows: list[list[Cell]] = field(default_factory=list)


def number(text: str) -> float | None:
    clean = re.sub(r"[£$€\s,%]", "", text)
    if not NUMBER.match(text.strip()) or not re.fullmatch(r"\(?-?\d+(\.\d+)?\)?", clean):
        return None
    return -float(clean.strip("()-")) if clean[0] in "(-" else float(clean)


# --- layout -------------------------------------------------------------------
def _rules(grey: np.ndarray) -> tuple[tuple[int, int], list[int], np.ndarray]:
    """How far down the page the table's printed lines run, where the upright ones are, and a mask of them all."""
    dark = cv2.adaptiveThreshold(grey, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 12)
    h, w = grey.shape
    across = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((1, w // 12)))
    down = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((max(40, h // 25), 1)))

    def places(mask, axis, need):
        strong = np.nonzero((mask > 0).sum(axis=axis) > need)[0]
        groups = np.split(strong, np.nonzero(np.diff(strong) > 4)[0] + 1) if len(strong) else []
        return [int(g.mean()) for g in groups]

    upright = places(down, 0, min(h * 0.06, 90))
    # At least half of the upright lines, so a tall letter in the title isn't taken for part of the table.
    there = sum(((down[:, max(0, x - 4) : x + 5] > 0).any(axis=1).astype(int) for x in upright), np.zeros(h, int))
    tall = np.nonzero(there >= max(2, len(upright) / 2))[0]
    return (int(tall[0]), int(tall[-1])) if len(tall) else (0, h), upright, cv2.dilate(cv2.bitwise_or(across, down), np.ones((5, 5))) > 0


def _words(lines: list[models.Line]) -> list[models.Word]:
    """The reader can join two columns into one line. Words split again where the gap is wide."""
    found = []
    for line in lines:
        run: list[models.Word] = []
        tall = line.box[3] - line.box[1]
        for word in line.words or [models.Word(line.text, line.score, line.box)]:
            if run and word.box[0] - run[-1].box[2] > 1.1 * tall:
                found.append((run, line))
                run = []
            run.append(word)
        if run:
            found.append((run, line))
    out = []
    for run, line in found:
        whole = len(run) == len(line.words) or not line.words
        text = line.text if whole else _between(line.text, run)
        out.append(models.Word(text.strip(), line.score, (min(w.box[0] for w in run), line.box[1], max(w.box[2] for w in run), line.box[3])))
    return [w for w in out if w.text]


def _between(text: str, run: list[models.Word]) -> str:
    start = text.find(run[0].text)
    end = text.find(run[-1].text, start) + len(run[-1].text) if start >= 0 else -1
    return text[start:end] if 0 <= start < end else " ".join(w.text for w in run)


def _bands(words: list[models.Word]) -> list[list[models.Word]]:
    rows: list[list[models.Word]] = []
    for word in sorted(words, key=lambda w: (w.box[1] + w.box[3]) / 2):
        middle = (word.box[1] + word.box[3]) / 2
        if rows and abs(middle - np.mean([(w.box[1] + w.box[3]) / 2 for w in rows[-1]])) < 0.55 * (word.box[3] - word.box[1]):
            rows[-1].append(word)
        else:
            rows.append([word])
    return [sorted(row, key=lambda w: w.box[0]) for row in rows]


def _columns(rows: list[list[models.Word]]) -> list[tuple[float, float]]:
    """Where columns sit, from the gaps that run down the whole table."""
    spans: list[list[float]] = []
    for word in sorted((w for row in rows for w in row), key=lambda w: w.box[0]):
        if spans and word.box[0] < spans[-1][1] - 2:
            spans[-1][1] = max(spans[-1][1], word.box[2])
        else:
            spans.append([word.box[0], word.box[2]])
    return [(a, b) for a, b in spans]


def read_page(page: np.ndarray, number_: int) -> list[list[Cell]]:
    grey = cv2.cvtColor(page, cv2.COLOR_RGB2GRAY)
    (top, bottom), down, ruled = _rules(grey)
    rows = _bands(_words(models.read_text(cv2.cvtColor(page, cv2.COLOR_RGB2BGR))))
    if len(down) >= 3:
        rows = [row for row in rows if top <= (row[0].box[1] + row[0].box[3]) / 2 <= bottom]
        spans = [(a, b) for a, b in zip(down, down[1:]) if b - a > 15]
    else:
        # The table is the longest run of rows with several columns. Titles and footers have one.
        best, run = [], []
        for row in [*rows, []]:
            if len(row) >= 2:
                run.append(row)
            else:
                best, run = (run if len(run) > len(best) else best), ([] if len(row) == 0 or len(run) < 2 else run)
        rows, spans = best, _columns(best) if best else []
        if len(spans) >= 2:
            edges = [0.0, *[(a[1] + b[0]) / 2 for a, b in zip(spans, spans[1:])], float(page.shape[1])]
            spans = list(zip(edges, edges[1:]))
    grid = []
    for row in rows:
        y0, y1 = int(min(w.box[1] for w in row)), int(max(w.box[3] for w in row))
        cells = []
        for a, b in spans:
            inside = [w for w in row if a <= (w.box[0] + w.box[2]) / 2 < b]
            if inside:
                box = (int(min(w.box[0] for w in inside)), y0, int(max(w.box[2] for w in inside)), y1)
                cells.append(Cell(" ".join(w.text for w in inside), number_, box, min(w.score for w in inside)))
                continue
            x0, x1 = max(0, int(a) + 6), int(b) - 6
            ink = (grey[y0 + 2 : y1 - 2, x0:x1] < np.median(grey) - 45) & ~ruled[y0 + 2 : y1 - 2, x0:x1]
            marked = ink.sum() > 40
            ys, xs = np.nonzero(ink) if marked else ([0], [0])
            box = (x0 + int(np.min(xs)), y0, x0 + int(np.max(xs)) + 1, y1) if marked else (x0, y0, x1, y1)
            cells.append(Cell("", number_, box, 0.0 if marked else 1.0, "There is something here, but it can't be read" if marked else ""))
        grid.append(cells)
    return grid


def _alike(a: list[Cell], b: list[Cell]) -> bool:
    return len(a) == len(b) and difflib.SequenceMatcher(None, "|".join(c.text.lower() for c in a), "|".join(c.text.lower() for c in b)).ratio() > 0.85


def assemble(grids: list[list[list[Cell]]]) -> tuple[list[Sheet], int]:
    """Join tables that carry on over a page. A repeated header is dropped; a different one starts a new table."""
    sheets: list[Sheet] = []
    repeated = 0
    for grid in grids:
        if len(grid) < 2 or len(grid[0]) < 2:
            continue
        last = sheets[-1] if sheets else None
        if last and _alike(last.header, grid[0]):
            repeated += 1
            last.rows += grid[1:]
        elif last and len(last.header) == len(grid[0]) and any(number(c.text) is not None for c in grid[0]):
            last.rows += grid
        else:
            sheets.append(Sheet(grid[0], grid[1:]))
    return sheets, repeated


def check(sheet: Sheet, least: float) -> list[dict[str, Any]]:
    """Blank out what can't be trusted, then test any total against the rows above it."""
    for row in [sheet.header, *sheet.rows]:
        for cell in row:
            if cell.text and cell.score < least:
                cell.problem, cell.text = f"Hard to read. Best guess was “{cell.text}”", ""
    kinds = []
    for k in range(len(sheet.header)):
        seen = [number(row[k].text) is not None for row in sheet.rows if row[k].text]
        kinds.append(len(seen) >= 2 and sum(seen) >= 0.7 * len(seen))
        if kinds[-1]:
            for row in sheet.rows:
                if row[k].text and number(row[k].text) is None and re.search(r"\d", row[k].text):
                    row[k].problem = "Doesn't look like a number, but the rest of the column does"
    sums = []
    since = 0
    for n, row in enumerate(sheet.rows):
        if not any(re.match(r"(grand |sub)?-?total\b|sum\b", c.text.strip(), re.I) for c in row):
            continue
        for k in range(len(row)):
            above = [r_[k] for r_ in sheet.rows[since:n]]
            values = [number(c.text) for c in above]
            if not kinds[k] or not (row[k].text or row[k].problem):
                continue
            found = number(row[k].text) if row[k].text else None
            if any(v is None for v in values):
                sums.append({"column": sheet.header[k].text, "found": found, "above": None, "ok": False, "say": f"The {sheet.header[k].text} total can't be checked, because a row above it couldn't be read."})
                continue
            real = round(sum(values), 2)
            if found is None:
                row[k].problem = row[k].problem or "Can't be read"
                sums.append({"column": sheet.header[k].text, "found": None, "above": real, "ok": False, "say": f"The {sheet.header[k].text} total can't be read, so it's left blank. The rows above add up to {real:,.2f}."})
            elif abs(found - real) > 0.005:
                row[k].problem = "Doesn't match the rows above"
                sums.append({"column": sheet.header[k].text, "found": found, "above": real, "ok": False, "say": f"The {sheet.header[k].text} total says {found:,.2f}, but the rows above add up to {real:,.2f}."})
            else:
                sums.append({"column": sheet.header[k].text, "found": found, "above": real, "ok": True, "say": ""})
        since = n + 1
    return sums


# --- the tool -----------------------------------------------------------------
class CellTether(Tool):
    slug = "celltether"
    name = "CellTether"
    tagline = "Get tables out of scanned pages, with every cell linked to its place."
    sample = "A two-page scanned parts order, slightly crooked, with a smudged total"
    models = ("ocr",)
    method = ("Reads the text on the page", "Straightening, row and column layout, repeated headers, total checks")
    untested = "Real scans. Merged cells and tables inside tables aren't handled"
    inputs = [Input("scans", "Scanned pages", pg.PAGE_TYPES, "One PDF, or page images in order.", multiple=True)]
    options = [Option("least", "Blank out cells read with less confidence than", "number", 0.8, help="From 0 to 1.")]
    cases = [
        Case("sample", "A parts order across two pages", "The second page repeats the header, and the total is smudged. It should be left blank and flagged, not guessed.", r"total can't be read"),
        Case("tricky", "A letter with no table", "There's no table here, so nothing should be exported.", r"[Nn]o table", stops=True),
        Case("other", "A list with no ruled lines, and a wrong total", "Columns come from the spacing. The printed total doesn't match the rows.", r"but the rows above add up to"),
    ]
    actions = [Action("correct", "Correct cells", "Type the right text for cells. Each is recorded as typed by a person.", {"cells": {"type": "array", "maxItems": 500, "items": {
        "type": "object", "required": ["table", "row", "column", "text"], "additionalProperties": False,
        "properties": {"table": {"type": "integer"}, "row": {"type": "integer"}, "column": {"type": "integer"}, "text": {"type": "string", "maxLength": 500}}}}}, ["cells"], "decide")]
    limits = ["Merged cells, rotated text and tables inside tables come out wrong.", "A cell that wraps onto two lines may become two rows.",
              "A misread number can still look sure of itself. Check the totals and anything that matters against the page."]

    def fixture(self, folder: Path) -> Files:
        folder.mkdir(parents=True, exist_ok=True)
        rows = [[f"P-{1040 + 7 * n:05d}", name, str(q), f"{price:.2f}", f"{q * price:,.2f}"] for n, (name, q, price) in enumerate(PARTS)]
        total = sum(q * p for _, q, p in PARTS)
        first = draw(["Part no.", "Item", "Qty", "Unit price", "Amount"], rows[:14], "Harbour Tools order 5518", tilt=0.7)
        second = draw(["Part no.", "Item", "Qty", "Unit price", "Amount"], [*rows[14:], ["", "Total", "", "", f"{total:,.2f}"]], "Harbour Tools order 5518, page 2", tilt=-0.5, smudge=True)
        first.save(folder / "order-scan.tiff", save_all=True, append_images=[second], compression="tiff_deflate")
        return {"scans": [folder / "order-scan.tiff"]}

    def case(self, folder: Path, key: str) -> Files:
        path = folder / f"{key}.png"
        if key == "tricky":
            page = Image.new("RGB", (900, 700), "white")
            for n, text in enumerate(["Dear Ms Duarte,", "Thank you for your letter about the harbour lights.", "We'll send someone to look at them on Monday.", "", "Kind regards,", "Port office"]):
                ImageDraw.Draw(page).text((70, 80 + 60 * n), text, fill=(30, 30, 40), font=ImageFont.load_default(26))
            page.save(path)
        else:
            rows = [["Oak", "12", "340.50"], ["Birch", "8", "116.00"], ["Cedar", "21", "902.25"], ["Willow", "5", "61.10"], ["Total", "46", "1,429.85"]]
            draw(["Tree", "Count", "Value"], rows, "Nursery stock", ruled=False).save(path)
        return {"scans": [path]}

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        pages = []
        for path in files["scans"]:
            pages += pg.load(path)
        if len(pages) > pg.MOST:
            raise UserError(f"That's {len(pages)} pages. Do up to {pg.MOST} at a time.")
        grids, tilts = [], []
        for n, page in enumerate(pages):
            ctx.step(f"Reading page {n + 1} of {len(pages)}", 0.9 * n / len(pages))
            flat, tilt = pg.straighten(page)
            Image.fromarray(flat).save(out / f"page-{n + 1}.jpg", quality=80)
            tilts.append(tilt)
            grids.append(read_page(flat, n + 1))
        sheets, repeated = assemble(grids)
        if not sheets:
            raise UserError("No table was found on these pages. CellTether looks for at least two columns and two rows.")
        state = {"repeated": repeated, "tilts": tilts, "sheets": [], "least": float(opts["least"])}
        for sheet in sheets:
            check(sheet, float(opts["least"]))
            state["sheets"].append({"header": [c.__dict__ for c in sheet.header], "rows": [[c.__dict__ for c in row] for row in sheet.rows]})
        return self.write(out, state)

    def act(self, out: Path, action: str, payload: dict[str, Any], ctx: Ctx) -> Result:
        state = json.loads((out / "cells.json").read_text("utf-8"))
        for fix in payload.get("cells", []):
            try:
                if min(fix["table"], fix["row"], fix["column"]) < 0:
                    raise IndexError
                cell = state["sheets"][fix["table"]]["rows"][fix["row"]][fix["column"]]
            except (IndexError, KeyError, TypeError):
                raise UserError("One of those cells isn't in this table.") from None
            cell.update(text=str(fix["text"])[:500], score=1.0, problem="", typed=True)
        return self.write(out, state).save(out)

    def write(self, out: Path, state: dict[str, Any]) -> Result:
        doubts, names, parts, filled, checks = [], [], [], 0, []
        for n, raw in enumerate(state["sheets"]):
            make = lambda c: Cell(**{k: v for k, v in c.items() if k != "typed"})
            sheet = Sheet([make(c) for c in raw["header"]], [[make(c) for c in row] for row in raw["rows"]])
            sums = check(sheet, state["least"])
            checks += sums
            name = "table.csv" if len(state["sheets"]) == 1 else f"table-{n + 1}.csv"
            names.append(name)
            with (out / name).open("w", newline="", encoding="utf-8-sig") as handle:
                csv.writer(handle).writerows([[c.text for c in row] for row in [sheet.header, *sheet.rows]])
            doubts += [s["say"] for s in sums if s["say"]]
            for m, row in enumerate(sheet.rows):
                for k, cell in enumerate(row):
                    filled += bool(cell.text)
                    if cell.problem and not (cell.problem == "Doesn't match the rows above" or any(s["column"] == sheet.header[k].text and s["found"] is None and s["say"] for s in sums) and m == len(sheet.rows) - 1):
                        doubts.append(f"Page {cell.page}, row {m + 1}, {sheet.header[k].text or f'column {k + 1}'}: {cell.problem}.")
            shown = [[r.el("mark", c.text or "blank", title=c.problem) if c.problem else r.el("a", c.text, href=f"#p{c.page}", title=f"Page {c.page}, box {c.box}") for c in row] for row in sheet.rows]
            parts += [r.el("h2", f"Table {n + 1}" if len(state["sheets"]) > 1 else "The table"), r.table([c.text for c in sheet.header], shown, f"{len(sheet.rows)} rows")]
        (out / "cells.json").write_text(json.dumps(state, indent=1, ensure_ascii=False), "utf-8")
        views = []
        for n in range(len(state["tilts"])):
            page = cv2.imread(str(out / f"page-{n + 1}.jpg"))
            for raw in state["sheets"]:
                for row in [raw["header"], *raw["rows"]]:
                    for c in row:
                        if c["page"] == n + 1 and (c["text"] or c["problem"]):
                            cv2.rectangle(page, tuple(c["box"][:2]), tuple(c["box"][2:]), (31, 52, 200) if c["problem"] else (99, 140, 11), 3 if c["problem"] else 1)
            cv2.imwrite(str(out / "marked.jpg"), page, [cv2.IMWRITE_JPEG_QUALITY, 75])
            views.append(r.el("section", r.image(out / "marked.jpg", f"Page {n + 1} with every cell outlined", f"Page {n + 1}, turned {state['tilts'][n]:+.1f}° to straighten it"), id=f"p{n + 1}"))
        (out / "marked.jpg").unlink(missing_ok=True)
        rows = sum(len(s["rows"]) for s in state["sheets"])
        good = sum(s["ok"] for s in checks)
        headline = f"{rows} rows from {len(state['tilts'])} page{'s' if len(state['tilts']) != 1 else ''}. " + (f"{len(doubts)} thing{'s' if len(doubts) != 1 else ''} to check." if doubts else "Nothing was hard to read.")
        r.write(out / "report.html", "CellTether result", r.el("h1", headline), r.doubts(doubts), *parts, r.el("p", "Red boxes on the pages are the marked cells."), *views)
        return Result(headline, [("Rows", str(rows)), ("Cells read", str(filled)), ("Repeated headers dropped", str(state["repeated"])), ("Totals that add up", f"{good} of {len(checks)}")],
                      doubts, [*names, "cells.json", "report.html"], data={"tables": [[[c["text"] for c in s["header"]], *[[c["text"] for c in row] for row in s["rows"]]] for s in state["sheets"]]})

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        tally = {"celltether": [0, 0, 0], "baseline": [0, 0, 0]}
        for seed in range(6):
            pages, truth = made_up(seed)
            folder = work / str(seed)
            folder.mkdir(parents=True)
            pages[0].save(folder / "scan.tiff", save_all=True, append_images=pages[1:])
            got = self.execute({"scans": [folder / "scan.tiff"]}, folder / "out", {}, ctx).data["tables"]
            plain = [[line.text for line in band] for page in pages for band in _line_bands(models.read_text(np.asarray(page)[:, :, ::-1])) if len(band) > 1]
            for key, table in (("celltether", got[0] if got else []), ("baseline", plain)):
                for n, row in enumerate(truth):
                    for k, want in enumerate(row):
                        cell = table[n][k] if n < len(table) and k < len(table[n]) else ""
                        tally[key][0] += 1
                        tally[key][1] += cell.replace(" ", "") == want.replace(" ", "")
                        tally[key][2] += bool(cell) and cell.replace(" ", "") != want.replace(" ", "")
        show = lambda t: {"cells_exactly_right": f"{t[1]} of {t[0]}", "wrong_text_in_a_cell": t[2]}
        return {"what": "Six generated two-page scans with random tilt and noise, half without ruled lines. A cell counts only if its text and its place in the table are both right.",
                "celltether": show(tally["celltether"]), "baseline": {"method": "Read the text and split it into rows by height, with no straightening or columns", **show(tally["baseline"])}}


PARTS = [("Hex bolt M8", 120, 0.18), ("Hex bolt M10", 80, 0.27), ("Washer M8", 200, 0.04), ("Lock nut M8", 150, 0.09), ("Hinge 90 mm", 24, 3.15), ("Door closer", 6, 41.5), ("Cable tie 200 mm", 500, 0.03),
         ("Junction box", 18, 4.6), ("Conduit 20 mm", 40, 2.95), ("Wall plug 8 mm", 300, 0.05), ("Wood screw 50 mm", 400, 0.06), ("Angle bracket", 32, 1.4), ("Sealant tube", 15, 6.2), ("Work gloves", 20, 5.75),
         ("Safety goggles", 12, 8.9), ("Drill bit 6 mm", 25, 2.1), ("Drill bit 8 mm", 25, 2.6), ("Sanding disc", 60, 0.85), ("Paint tray", 9, 3.3), ("Masking tape", 36, 1.95)]


def draw(header, rows, title, tilt=0.0, ruled=True, smudge=False, size=22, seed=1) -> Image.Image:
    font, widths = ImageFont.load_default(size), []
    for k in range(len(header)):
        widths.append(int(max(font.getlength(str(row[k])) for row in [header, *rows])) + (44 if ruled else 90))
    wide, step = sum(widths) + 140, size + 20
    page = Image.new("RGB", (max(760, wide), 190 + step * (len(rows) + 1)), (252, 251, 247))
    pen = ImageDraw.Draw(page)
    pen.text((70, 50), title, fill=(25, 25, 35), font=ImageFont.load_default(size + 6))
    y = 110
    for n, row in enumerate([header, *rows]):
        x = 70
        for k, text in enumerate(row):
            right = k and all(number(str(q[k])) is not None or not q[k] for q in rows)
            pen.text((x + widths[k] - 18 if right else x + 16, y + 8), str(text), fill=(25, 25, 35), font=font, anchor="ra" if right else "la")
            if ruled:
                pen.rectangle((x, y, x + widths[k], y + step), outline=(90, 90, 100), width=2)
            x += widths[k]
        if smudge and n == len(rows):
            pen.ellipse((x - widths[-1] + 14, y + 5, x - 14, y + step - 5), fill=(70, 66, 60))
        y += step
    noise = np.random.default_rng(seed).normal(0, 5, (page.height, page.width, 1))
    page = Image.fromarray(np.clip(np.asarray(page) + noise, 0, 255).astype("uint8"))
    return page.rotate(tilt, resample=Image.Resampling.BICUBIC, fillcolor=(252, 251, 247))


def made_up(seed: int) -> tuple[list[Image.Image], list[list[str]]]:
    rng = random.Random(seed + 700)
    header = [["Member", "Joined", "Visits", "Fees"], ["Vessel", "Berth", "Tonnes", "Charge", "Paid"], ["Course", "Room", "Seats"]][seed % 3]
    first = ["Aster", "Briar", "Clover", "Dahlia", "Elder", "Fennel", "Garnet", "Hazel", "Iris", "Juniper"]
    rows = [[f"{rng.choice(first)} {rng.choice(first)}", f"{rng.choice('ABCD')}{rng.randrange(10, 99)}", str(rng.randrange(1, 400)), f"{rng.uniform(5, 4000):,.2f}", rng.choice(["Yes", "No"])][: len(header)] for _ in range(16)]
    look = dict(ruled=seed % 2 == 0, size=rng.choice([20, 22, 26]))
    pages = [draw(header, part, "Quarterly list", tilt=rng.uniform(-1.6, 1.6), seed=seed + n, **look) for n, part in enumerate((rows[:9], rows[9:]))]
    return pages, [header, *rows]


def _line_bands(lines: list[models.Line]) -> list[list[models.Line]]:
    rows: list[list[models.Line]] = []
    for line in lines:
        if rows and abs(line.box[1] - rows[-1][-1].box[1]) < 10:
            rows[-1].append(line)
        else:
            rows.append([line])
    return rows
