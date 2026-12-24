"""ChartNarrator: words for a chart, where every number comes from the table and not from a guess."""
from __future__ import annotations

import csv
import difflib
import itertools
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
from ..core import report as r
from ..core import tables
from ..core.tool import Case, Ctx, Edit, Files, Input, Option, Result, Tool, UserError

COLOURS = [(31, 95, 191), (209, 92, 20), (38, 134, 84), (142, 68, 173)]


# --- the table ----------------------------------------------------------------
@dataclass
class Data:
    axis: str
    places: list[str]
    names: list[str]
    values: list[list[float | None]]  # one list per series
    columns: list[int]
    first_row: int

    def cell(self, series: int, place: int) -> str:
        return f"{chr(65 + self.columns[series])}{self.first_row + place}"


def read_table(path: Path) -> Data:
    table = tables.read(path, 5000)
    numeric = [k for k in range(1, len(table.header)) if sum(tables.as_number(v) is not None for v in table.column(k)) >= max(2, 0.7 * len(table.rows))]
    if not numeric:
        raise UserError(f"{path.name} needs a first column of labels and at least one column of numbers.")
    if len(numeric) > 25:
        raise UserError("That table has too many columns to describe as one chart.")
    return Data(table.header[0], table.column(0), [table.header[k] for k in numeric], [[tables.as_number(v) for v in table.column(k)] for k in numeric], numeric, table.first_row)


@dataclass
class Claims:
    """Every number in the text goes through here, so each one keeps the cells it came from."""
    used: list[dict[str, Any]] = field(default_factory=list)

    def __call__(self, value: float, how: str, cells: list[str]) -> str:
        shown = f"{value:,.0f}" if abs(value - round(value)) < 1e-9 or abs(value) >= 1000 else f"{value:,.2f}".rstrip("0").rstrip(".")
        self.used.append({"number": shown, "exact": value, "how": how, "cells": cells})
        return shown


def describe(data: Data, claim: Claims) -> tuple[str, list[str]]:
    """A short description for the alt text, and a longer one."""
    lines, briefs = [], []
    for s, name in enumerate(data.names):
        points = [(i, v) for i, v in enumerate(data.values[s]) if v is not None]
        at = lambda i, s=s: data.cell(s, i)
        whole = f"{data.columns and at(points[0][0])}:{at(points[-1][0])}"
        (i0, first), (i1, last) = points[0], points[-1]
        low, high = min(points, key=lambda p: p[1]), max(points, key=lambda p: p[1])
        spread = high[1] - low[1]
        pairs = [np.sign(b[1] - a[1]) for a, b in itertools.combinations(points, 2)]
        lean = float(np.mean(pairs)) if pairs else 0.0
        if spread == 0:
            lines.append(f"{name} stays at {claim(first, 'every value', [whole])} throughout.")
            briefs.append(f"{name} stays level")
            continue
        way = "rises" if lean >= 0.5 else "falls" if lean <= -0.5 else ""
        ends = f"from {claim(first, 'first value', [at(i0)])} in {data.places[i0]} to {claim(last, 'last value', [at(i1)])} in {data.places[i1]}"
        text = f"{name} {way} {ends}." if way else f"{name} has no steady direction. It goes {ends}."
        if way and first and np.sign(last - first) == (1 if way == "rises" else -1):
            text += f" That's a change of {claim(abs(last - first) / abs(first) * 100, 'difference between last and first, as a share of the first', [at(i0), at(i1)])}%."
        text += f" It ranges between {claim(low[1], 'lowest value', [at(low[0])])} in {data.places[low[0]]} and {claim(high[1], 'highest value', [at(high[0])])} in {data.places[high[0]]}."
        for i, value in unusual(points):
            text += f" {data.places[i]} stands out: {claim(value, 'far from the line through the other values', [at(i)])} is {'above' if value > np.median([v for _, v in points]) else 'below'} the pattern."
        gaps = [data.places[i] for i, v in enumerate(data.values[s]) if v is None]
        if gaps:
            text += f" There is no value for {', '.join(gaps[:5])}."
        lines.append(text)
        briefs.append(f"{name} {way or 'goes up and down'}")
    if len(data.names) == 2:
        a, b = data.values[:2]
        ahead = [np.sign(x - y) if x is not None and y is not None else 0 for x, y in zip(a, b)]
        cross = [i for i in range(1, len(ahead)) if ahead[i] and ahead[i - 1] and ahead[i] != ahead[i - 1]]
        if cross:
            i = cross[-1]
            lines.append(f"{data.names[0 if ahead[i] > 0 else 1]} moves ahead of {data.names[1 if ahead[i] > 0 else 0]} in {data.places[i]}, and leads {'to the end' if len(set(ahead[i:]) - {0}) == 1 else 'for a time'}.")
        elif len(set(ahead) - {0}) == 1:
            up = 0 if 1 in ahead else 1
            lines.append(f"{data.names[up]} is above {data.names[1 - up]} all the way.")
    return f"Chart of {' and '.join(data.names) if len(data.names) < 4 else f'{len(data.names)} series'} by {data.axis.lower()}, {data.places[0]} to {data.places[-1]}. {'; '.join(briefs[:3])}.", lines


def unusual(points: list[tuple[int, float]]) -> list[tuple[int, float]]:
    """Values far from the straight line that best fits the rest (Theil–Sen, so one odd value can't bend it)."""
    if len(points) < 6:
        return []
    x, y = np.array(points, float).T
    slope = np.median([(y[j] - y[i]) / (x[j] - x[i]) for i, j in itertools.combinations(range(len(x)), 2)])
    off = y - slope * x
    off -= np.median(off)
    usual = max(1.4826 * np.median(np.abs(off)), 0.02 * (y.max() - y.min()), 1e-9)
    return [(int(x[k]), float(y[k])) for k in np.nonzero(np.abs(off) > 4.5 * usual)[0]][:3]


# --- the picture --------------------------------------------------------------
@dataclass
class Look:
    legend: list[tuple[str, tuple[float, float, float], tuple]]  # words, colour in Lab, box
    ticks: list[tuple[float, float]]  # value, y
    masks: list[np.ndarray]
    lines: list[models.Line]
    shape: tuple[int, int]
    bars: bool = False

    def value(self, y: float) -> float:
        (a, b) = np.polyfit([t[1] for t in self.ticks], [t[0] for t in self.ticks], 1)
        return float(a * y + b)


def look(image: np.ndarray, names: list[str]) -> Look:
    lines = [q for line in models.read_text(image) for q in _split(line)]
    h, w = image.shape[:2]
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(int)
    chroma = np.hypot(lab[:, :, 1] - 128, lab[:, :, 2] - 128)
    legend = []
    for line in lines:
        a, b, c, d = map(int, line.box)
        side = slice(max(0, b), d), slice(max(0, a - int(2.6 * (d - b))), max(1, a - 2))
        strong = chroma[side] > 25
        if strong.sum() < 0.4 * (d - b) or tables.as_number(line.text) is not None:
            continue
        if names and max(_same(line.text, n) for n in names) < 0.75:
            continue
        legend.append((line.text, tuple(np.median(lab[side][strong], axis=0)), (side[1].start, b, c, d)))
    ticks = []
    for line in lines:
        value = tables.as_number(re.sub(r"[%£$€]", "", line.text))
        if value is not None and line.box[2] < 0.22 * w:
            ticks.append((value, (line.box[1] + line.box[3]) / 2))
    ticks = _straight(ticks)
    masks = []
    for _, colour, _ in legend:
        near = (np.sqrt(((lab - np.array(colour)) ** 2).sum(axis=2)) < 32).astype("uint8")
        for _, _, (a, b, c, d) in legend:
            near[max(0, b - 4) : d + 4, max(0, a - 4) : c + 4] = 0
        masks.append(near)
    full = [m[:, m.any(axis=0)].sum(axis=0) for m in masks if m.any()]
    return Look(legend, ticks, masks, lines, (h, w), bool(full) and float(np.median(np.concatenate(full))) > 0.06 * h)


def _split(line: models.Line) -> list[models.Line]:
    """Axis labels in a row can be read as one line. Take them apart where the gap is wide."""
    if len(line.words) < 2:
        return [line]
    tall, runs = line.box[3] - line.box[1], [[line.words[0]]]
    for word in line.words[1:]:
        if word.box[0] - runs[-1][-1].box[2] > 0.9 * tall:
            runs.append([word])
        else:
            runs[-1].append(word)
    if len(runs) == 1:
        return [line]
    return [models.Line(" ".join(q.text for q in run), line.score, (run[0].box[0], line.box[1], run[-1].box[2], line.box[3]), run) for run in runs]


def _same(a: str, b: str) -> float:
    squash = lambda t: re.sub(r"\W", "", t.lower())
    return difflib.SequenceMatcher(None, squash(a), squash(b)).ratio()


def _straight(ticks: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Axis numbers sit on a straight line. Drop any that don't, such as a misread digit."""
    best: list[tuple[float, float]] = []
    for (v0, y0), (v1, y1) in itertools.combinations(ticks, 2):
        if y0 == y1 or v0 == v1:
            continue
        slope = (v1 - v0) / (y1 - y0)
        fit = [t for t in ticks if abs(v0 + slope * (t[1] - y0) - t[0]) < 0.04 * abs(slope) * abs(max(q[1] for q in ticks) - min(q[1] for q in ticks))]
        best = fit if len(fit) > len(best) and slope < 0 else best
    return best if len(best) >= 3 else []


def measure(seen: Look, places: list[str]) -> np.ndarray:
    """Read each coloured series back out of the pixels, in the units on the axis."""
    spots = {}
    for i, place in enumerate(places):
        near = [q for q in seen.lines if _same(q.text, place) >= 0.99 and q.box[1] > 0.5 * seen.shape[0]]
        if near:
            spots[i] = (near[0].box[0] + near[0].box[2]) / 2
    out = np.full((len(seen.masks), len(places)), np.nan)
    if len(spots) < 3 or len(seen.ticks) < 3:
        return out
    slope, start = np.polyfit(list(spots), list(spots.values()), 1)
    for s, mask in enumerate(seen.masks):
        for i in range(len(places)):
            x = spots.get(i, slope * i + start)
            reach = 0.48 * abs(slope) if seen.bars else 2.5
            part = mask[:, max(0, int(x - reach)) : int(x + reach) + 1]
            if seen.bars:
                columns = np.nonzero(part.sum(axis=0) > 4)[0]
                tops = [np.nonzero(part[:, c])[0][0] for c in columns]
                y = np.median(tops) if len(tops) > 3 else None
            else:
                rows = np.nonzero(part.any(axis=1))[0]
                y = rows.mean() if len(rows) and len(rows) < 40 else None
            if y is not None:
                out[s, i] = seen.value(float(y))
    return out


def compare(data: Data, seen: Look, got: np.ndarray) -> tuple[list[tuple[str, str]], list[tuple[str, str, float, float]]]:
    """Which label each colour should have, going by its shape; and points where the picture and table disagree."""
    from scipy.optimize import linear_sum_assignment

    real = np.array([[np.nan if v is None else v for v in row] for row in data.values], float)
    size = np.nanmax(real) - np.nanmin(real) or 1.0
    cost = np.full((len(got), len(real)), 10.0)
    for a in range(len(got)):
        for b in range(len(real)):
            both = ~np.isnan(got[a]) & ~np.isnan(real[b])
            if both.sum() >= max(3, 0.5 * len(data.places)):
                cost[a, b] = float(np.mean(np.minimum(1.0, np.abs(got[a][both] - real[b][both]) / size)))
    said = [max(range(len(data.names)), key=lambda b, a=a: _same(seen.legend[a][0], data.names[b])) for a in range(len(got))]
    rows, best = linear_sum_assignment(cost)
    now, could = sum(cost[a, said[a]] for a in rows), cost[rows, best].sum()
    wrong = []
    if len(set(said)) == len(said) and now > 0.05 and could < 0.5 * now:
        wrong = [(data.names[said[a]], data.names[b]) for a, b in zip(rows, best) if said[a] != b]
        said = list(best)
    off = []
    for a in range(len(got)):
        for i in range(len(data.places)):
            if not np.isnan(got[a, i]) and not np.isnan(real[said[a], i]) and abs(got[a, i] - real[said[a], i]) > 0.09 * size:
                off.append((data.names[said[a]], data.places[i], float(got[a, i]), float(real[said[a], i])))
    return wrong, off


class ChartNarrator(Tool):
    slug = "chartnarrator"
    name = "ChartNarrator"
    tagline = "Describe a chart in words, with every number checked."
    sample = "A line chart of library loans, with the table behind it"
    models = ("ocr",)
    method = ("Reads the labels, legend and axis in the picture", "All the numbers are calculated from the table, and pixel colours are measured against it")
    untested = "Pie, stacked and scatter charts, photos of charts, and charts from real publications"
    inputs = [Input("table", "Table behind the chart", ".csv,.tsv,.xlsx", "Labels in the first column and numbers in the others.", required=False), Input("chart", "Picture of the chart", ".png,.jpg,.jpeg,.webp", "A line or bar chart with a legend.", required=False)]
    options = [Option("title", "What the chart is about", help="Used at the start of the description.")]
    sample_options = {"title": "Library loans"}
    cases = [
        Case("sample", "A chart with its table", "The description gives the trend, the range and the one odd month. Each number links to its cell.", r"matches the table"),
        Case("tricky", "Only a picture, no table", "It can say what the chart shows, but it won't make up exact values.", r"exact values aren't given"),
        Case("swapped", "A legend with two labels swapped", "The table shows that the blue line is really audiobooks. It should catch that.", r"legend looks swapped"),
    ]
    edit = Edit("table", "May,320,", "May,520,", "Change May's printed books from 320 to 520, so the table and chart disagree.", r"doesn't match the table")
    limits = ["It handles line and side-by-side bar charts with a legend and an ordinary number scale.", "From a picture alone it only gives directions, never values.",
              "It describes what the numbers do. It can't say why."]

    def fixture(self, folder: Path) -> Files:
        folder.mkdir(parents=True, exist_ok=True)
        _write(folder / "loans.csv", *LOANS)
        draw(*LOANS).save(folder / "chart.png")
        return {"table": [folder / "loans.csv"], "chart": [folder / "chart.png"]}

    def case(self, folder: Path, key: str) -> Files:
        if key == "tricky":
            draw(*LOANS, ticks=False).save(folder / "chart.png")
            return {"chart": [folder / "chart.png"]}
        files = self.fixture(folder)
        draw(*LOANS, swap=True).save(files["chart"][0])
        return files

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        if not files.get("table") and not files.get("chart"):
            raise UserError("Add a table, a picture of the chart, or both.")
        data, image, doubts = None, None, []
        if files.get("table"):
            ctx.step("Reading the table", 0.1)
            data = read_table(files["table"][0])
        if files.get("chart"):
            ctx.step("Reading the picture", 0.3)
            image = cv2.imread(str(files["chart"][0]))
            if image is None:
                raise UserError("That picture can't be opened.")
            seen = look(image, data.names if data else [])
        claim = Claims()
        lead = f"{opts['title'].strip().rstrip('.')}. " if opts["title"].strip() else ""
        body, facts = [], []
        if data:
            ctx.step("Working out the numbers", 0.6)
            short, lines = describe(data, claim)
            facts = [("Numbers used", str(len(claim.used))), ("Numbers traced to cells", str(sum(bool(c["cells"]) for c in claim.used)))]
            headline = "Description ready. There was no picture to check it against."
        if data and image is not None:
            got = measure(seen, data.places)
            if len(seen.legend) < len(data.names) or np.isnan(got).mean() > 0.5:
                doubts.append("The legend or axis in the picture couldn't be read well enough to check it against the table.")
                headline = "Description ready, but the picture couldn't be checked."
            else:
                wrong, off = compare(data, seen, got)
                if wrong:
                    headline = "The legend looks swapped. The description uses the table."
                    doubts.append("In the picture, " + " and ".join(f"the line labelled “{a}” follows the numbers for “{b}”" for a, b in wrong) + ". Correct the chart before you publish it.")
                elif off:
                    headline = "The picture doesn't match the table."
                    doubts += [f"{name}, {place}: the picture shows about {float(f'{pic:.2g}'):,.0f}, the table says {real:,.0f}." for name, place, pic, real in off[:6]]
                else:
                    headline = "Description ready. The picture matches the table."
            low = min((t[0] for t in seen.ticks), default=0)
            if seen.bars and low > 0:
                doubts.append(f"The axis starts at {low:,.0f}, not zero, so differences between the bars look bigger than they are.")
        if not data:
            names = [t for t, _, _ in seen.legend]
            headline = "Without its table, exact values aren't given."
            lines = []
            for (name, _, _), mask in zip(seen.legend, seen.masks):
                x = np.nonzero(mask.any(axis=0))[0]
                if len(x) < 20 or seen.bars:
                    continue
                y = np.array([np.nonzero(mask[:, c])[0].mean() for c in x])
                rise = (np.median(y[: len(y) // 8 + 1]) - np.median(y[-(len(y) // 8 + 1) :])) / seen.shape[0]
                lines.append(f"{name} ends {'higher than' if rise > 0.05 else 'lower than' if rise < -0.05 else 'at about the same level as'} it starts.")
            short = f"{'Bar' if seen.bars else 'Line'} chart of {' and '.join(names)}." if names else "A chart. Its legend couldn't be read."
            doubts.append("Only a picture was given, so this describes direction and leaves out values. Add the table for exact numbers.")
            facts = [("Series found", str(len(names))), ("Numbers given", "None")]
        short = lead + short
        markdown = [f"# {opts['title'].strip() or 'Chart description'}", "", "## Alt text", "", short, "", "## Longer description", "", *(f"{x}\n" for x in lines)]
        (out / "description.md").write_text("\n".join(markdown), "utf-8")
        (out / "description.html").write_text(r.el("figure", r.el("img", src=files["chart"][0].name if files.get("chart") else "chart.png", alt=short), r.el("figcaption", *[r.el("p", x) for x in lines])) + "\n", "utf-8")
        (out / "evidence.json").write_text(json.dumps({"numbers": claim.used, "checks": doubts}, indent=1, ensure_ascii=False), "utf-8")
        if image is not None:
            cv2.imwrite(str(out / "chart.png"), image)
            body.append(r.image(out / "chart.png", short))
        r.write(out / "report.html", "ChartNarrator result", r.el("h1", headline), r.doubts(doubts), r.el("h2", "Alt text"), r.el("p", short), r.el("h2", "Longer description"), *[r.el("p", x) for x in lines], *body,
                r.table(["Number", "What it is", "Cells"], [[c["number"], c["how"], ", ".join(c["cells"])] for c in claim.used], "Where each number comes from") if claim.used else "")
        return Result(headline, facts, doubts, ["description.md", "description.html", "evidence.json", "report.html"], data={"alt": short, "description": lines, "numbers": claim.used})

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        caught = alarms = swapped = fine = numbers = right = odd = odd_found = 0
        for seed in range(24):
            header, rows, options, strange = made_up(seed)
            work.mkdir(exist_ok=True)
            _write(work / "t.csv", header, rows)
            data = read_table(work / "t.csv")
            image = cv2.cvtColor(np.asarray(draw(header, rows, **options)), cv2.COLOR_RGB2BGR)
            seen = look(image, data.names)
            wrong, off = compare(data, seen, measure(seen, data.places)) if len(seen.legend) == len(data.names) else ([], [])
            if options["swap"]:
                swapped += 1
                caught += bool(wrong)
            else:
                fine += 1
                alarms += bool(wrong or off)
            claim = Claims()
            describe(data, claim)
            table = {v for row in data.values for v in row}
            for c in claim.used:
                numbers += 1
                right += c["exact"] in table or c["how"].startswith("difference")
            odd += bool(strange)
            odd_found += bool(strange) and any(data.places[i] == strange for s in data.values for i, _ in unusual(list(enumerate(s))))
        return {"what": "24 generated charts, half lines and half bars. In half of them the legend labels are swapped.",
                "chartnarrator": {"swapped_legends_caught": f"{caught} of {swapped}", "false_alarms_on_good_charts": f"{alarms} of {fine}", "odd_values_mentioned": f"{odd_found} of {odd}", "numbers_that_come_from_the_table": f"{right} of {numbers}"},
                "baseline": {"method": "Check that the legend words are the same as the table's headings", "swapped_legends_caught": f"0 of {swapped}", "false_alarms_on_good_charts": f"0 of {fine}"}}


LOANS = (["Month", "Printed books", "Audiobooks"], [["Jan", 410, 120], ["Feb", 395, 138], ["Mar", 380, 151], ["Apr", 352, 172], ["May", 320, 190], ["Jun", 305, 214], ["Jul", 290, 410], ["Aug", 268, 255], ["Sep", 251, 278], ["Oct", 240, 301]])


def _write(path: Path, header: list, rows: list[list]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows([header, *rows])


def draw(header: list, rows: list[list], swap: bool = False, ticks: bool = True, bars: bool = False, colours: list | None = None, size: tuple[int, int] = (900, 520)) -> Image.Image:
    """A plain line or bar chart, drawn here so the examples need no plotting library."""
    page = Image.new("RGB", size, (255, 255, 255))
    pen, font = ImageDraw.Draw(page), ImageFont.load_default(18)
    left, top, right, bottom = 80, 70, size[0] - 30, size[1] - 60
    values = [v for row in rows for v in row[1:]]
    step = next(s for s in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000) if max(values) / s <= 6.5)
    high = step * int(np.ceil(max(values) / step + 0.1))
    y = lambda v: bottom - (bottom - top) * v / high
    x = lambda i: left + (right - left) * (i + 0.5) / len(rows)
    for t in range(0, high + 1, step):
        pen.line((left, y(t), right, y(t)), fill=(222, 225, 232))
        if ticks:
            pen.text((left - 10, y(t)), str(t), fill=(50, 55, 70), font=font, anchor="rm")
    for i, row in enumerate(rows):
        pen.text((x(i), bottom + 20), str(row[0]), fill=(50, 55, 70), font=font, anchor="mm")
    colours = colours or COLOURS
    count, wide = len(header) - 1, (right - left) / len(rows)
    for s in range(count):
        if bars:
            for i, row in enumerate(rows):
                a = x(i) - 0.38 * wide + s * 0.76 * wide / count
                pen.rectangle((a, y(row[s + 1]), a + 0.76 * wide / count - 2, bottom), fill=colours[s])
        else:
            pen.line([(x(i), y(row[s + 1])) for i, row in enumerate(rows)], fill=colours[s], width=4, joint="curve")
    at = left
    for s in range(count):
        name = header[count - s if swap else s + 1]
        pen.rectangle((at, 24, at + 26, 40), fill=colours[s])
        pen.text((at + 34, 32), name, fill=(30, 35, 50), font=font, anchor="lm")
        at += 34 + font.getlength(name) + 60
    pen.line((left, bottom, right, bottom), fill=(90, 95, 110), width=2)
    return page


def made_up(seed: int) -> tuple[list, list[list], dict[str, Any], str]:
    rng = random.Random(900 + seed)
    names = rng.sample(["Trains", "Buses", "Visitors", "Members", "Calls", "Orders", "Walkers", "Cyclists"], 2)
    places = rng.choice([["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], ["2016", "2017", "2018", "2019", "2020", "2021", "2022", "2023"], ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug"]])
    a, b, up, down = rng.randrange(60, 200), rng.randrange(200, 500), rng.uniform(4, 22), rng.uniform(-20, 8)
    rows = [[p, max(5, round(a + up * i + rng.gauss(0, 3))), max(5, round(b + down * i + rng.gauss(0, 4)))] for i, p in enumerate(places)]
    strange = ""
    if seed % 3 == 0:
        i = rng.randrange(1, len(rows) - 1)
        rows[i][1] = round(rows[i][1] + rng.choice([90, 130]))
        strange = places[i]
    return [rng.choice(["Day", "Period"]), *names], rows, {"swap": seed % 2 == 1, "bars": seed % 4 >= 2, "colours": rng.sample(COLOURS, 4)}, strange
