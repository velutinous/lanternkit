"""ImportDrift: what changed in this import compared with the last ones, and where."""
from __future__ import annotations

import csv
import json
import random
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from ..core import report as r
from ..core import tables
from ..core.tool import Case, Ctx, Edit, Files, Input, Result, Tool, UserError

UNITS = {1000: "grams for kilograms, or metres for kilometres", 0.001: "kilograms for grams", 100: "pence for pounds, or cents for dollars", 0.01: "pounds for pence", 2.2046: "pounds for kilograms", 0.4536: "kilograms for pounds",
         2.54: "centimetres for inches", 0.3937: "inches for centimetres", 1.609: "kilometres for miles", 0.6214: "miles for kilometres", 60: "minutes for hours, or seconds for minutes", 3600: "seconds for hours", 10: "one decimal place", 0.1: "one decimal place"}


class Sheet:
    def __init__(self, path: Path):
        table = tables.read(path, 200_000)
        self.name, self.header, self.rows = path.name, table.header, table.rows
        self.kind = {h: tables.kind(table.column(k)) for k, h in enumerate(table.header)}

    def numbers(self, column: str, rows: list[list[str]] | None = None) -> np.ndarray:
        k = self.header.index(column)
        return np.array([v for v in (tables.as_number(row[k]) for row in (self.rows if rows is None else rows)) if v is not None], float)

    def groups(self, column: str) -> dict[str, list[list[str]]]:
        k, out = self.header.index(column), {}
        for row in self.rows:
            out.setdefault(row[k].strip(), []).append(row)
        return out


def far(old: np.ndarray, new: np.ndarray) -> tuple[float, float]:
    """How far the middle moved, in units of the old spread, and how surprising the whole shape is."""
    from scipy.stats import ks_2samp

    spread = 1.4826 * np.median(np.abs(old - np.median(old))) or np.std(old) or abs(np.median(old)) * 0.01 or 1.0
    return float((np.median(new) - np.median(old)) / spread), float(ks_2samp(old, new).pvalue)


def factor(old: np.ndarray, new: np.ndarray) -> tuple[float, str] | None:
    """If multiplying the old values by a round number explains the new ones, that number."""
    if np.median(old) == 0 or len(new) < 5:
        return None
    ratio = np.median(new) / np.median(old)
    if ratio <= 0 or (old <= 0).any():
        return None
    # The medians of two samples never agree exactly. Allow three times what chance would give.
    slack = max(0.08, 3 * 1.25 * float(np.std(np.log(old))) * (1 / len(old) + 1 / len(new)) ** 0.5)
    for known, meaning in sorted(UNITS.items(), key=lambda u: abs(np.log(ratio / u[0]))):
        if abs(np.log(ratio / known)) < slack and abs(np.log(ratio)) > 2 * slack:
            scaled = old * known
            shape = abs(np.subtract(*np.percentile(new, [75, 25])) / (np.subtract(*np.percentile(scaled, [75, 25])) or 1) - 1)
            if shape < 0.5:
                return known, meaning
    return None


def compare(old: Sheet, new: Sheet) -> tuple[list[dict[str, Any]], list[str]]:
    found, notes = [], []
    for column in old.header:
        if column not in new.header:
            found.append({"rank": 9.0, "column": column, "where": "", "what": "Column is missing", "detail": f"“{column}” was in every earlier import and isn't in this one."})
    notes += [f"“{c}” is a new column, so there's nothing to compare it with." for c in new.header if c not in old.header]
    shared = [c for c in old.header if c in new.header]
    growth = len(new.rows) / max(1, len(old.rows))
    if not 0.5 <= growth <= 2:
        notes.append(f"This import has {len(new.rows):,} rows and the earlier data {len(old.rows):,}. If the earlier file covers the same length of time, that's a big change in volume.")
    labels = [c for c in shared if old.kind[c] == "text" and 2 <= len(old.groups(c)) <= 30 and len(old.rows) / len(old.groups(c)) >= 8]
    for column in shared:
        k_old, k_new = old.header.index(column), new.header.index(column)
        empty = [np.mean([not row[k].strip() for row in rows]) for k, rows in ((k_old, old.rows), (k_new, new.rows))]
        if empty[1] - empty[0] > 0.05 and empty[1] > 3 * empty[0]:
            found.append({"rank": 3 + 10 * empty[1], "column": column, "where": "", "what": "More empty cells", "detail": f"{empty[1]:.0%} of “{column}” is empty. Before, it was {empty[0]:.0%}."})
        if old.kind[column] == "number":
            a, b = old.numbers(column), new.numbers(column)
            if len(b) < 0.5 * len(new.rows) * (1 - empty[1]) and len(a) > 0.9 * len(old.rows) * (1 - empty[0]):
                found.append({"rank": 8.0, "column": column, "where": "", "what": "No longer numbers", "detail": f"Only {len(b):,} of {len(new.rows):,} values in “{column}” are numbers now."})
                continue
            if len(a) < 8 or len(b) < 8:
                continue
            parts = []
            for label in labels:
                was, now = old.groups(label), new.groups(label)
                for group in was:
                    x, y = old.numbers(column, was[group]), new.numbers(column, now.get(group, []))
                    if len(x) >= 8 and len(y) >= 5:
                        parts.append((label, group, x, y, *far(x, y)))
            moved = [p for p in parts if abs(p[4]) > 3 and p[5] < 0.001]
            share = sum(len(p[3]) for p in moved) / max(1, sum(len(p[3]) for p in parts if p[0] == moved[0][0])) if moved else 0
            if moved and share < 0.6:
                for label, group, x, y, shift, _ in sorted(moved, key=lambda p: -abs(p[4]))[:3]:
                    unit = factor(x, y)
                    detail = f"Typical “{column}” where {label} is {group} went from {np.median(x):,.4g} to {np.median(y):,.4g}. Elsewhere it's unchanged."
                    if unit:
                        detail += f" That's about {unit[0]:g} times, which is what you get by sending {unit[1]}."
                    found.append({"rank": 6 + min(4, abs(shift) / 10) + (2 if unit else 0), "column": column, "where": f"{label} = {group}", "what": "Unit change in one group" if unit else "One group moved", "detail": detail, "rows": len(y)})
                continue
            shift, chance = far(a, b)
            unit = factor(a, b)
            if unit:
                found.append({"rank": 8.0, "column": column, "where": "", "what": "Unit change", "detail": f"Typical “{column}” went from {np.median(a):,.4g} to {np.median(b):,.4g}, about {unit[0]:g} times. That's what you get by sending {unit[1]}."})
            elif abs(shift) > 2.5 and chance < 0.001:
                found.append({"rank": 3 + min(4, abs(shift) / 5), "column": column, "where": "", "what": "Values moved", "detail": f"Typical “{column}” went from {np.median(a):,.4g} to {np.median(b):,.4g}."})
            elif abs(shift) > 0.05 and chance < 0.05:
                notes.append(f"“{column}” is a little {'higher' if shift > 0 else 'lower'} than before (typically {np.median(b):,.4g}, was {np.median(a):,.4g}). That's within its usual range.")
        elif old.kind[column] == "text" and len(old.groups(column)) <= 50:
            was, now = Counter(row[k_old].strip() for row in old.rows), Counter(row[k_new].strip() for row in new.rows)
            fresh = [v for v in now if v and v not in was and now[v] >= max(3, 0.01 * len(new.rows))]
            gone = [v for v in was if v and v not in now and was[v] / len(old.rows) * len(new.rows) >= 8]
            for value in fresh:
                twin = next((o for o in was if o.lower().strip(" .") == value.lower().strip(" .")), None)
                found.append({"rank": 5 + 5 * now[value] / len(new.rows), "column": column, "where": "", "what": "New value", "rows": now[value], "detail": f"“{value}” appears {now[value]:,} times in “{column}” and was never seen before." + (f" It looks like “{twin}” written differently." if twin else "")})
            for value in gone:
                found.append({"rank": 4 + 5 * was[value] / len(old.rows), "column": column, "where": "", "what": "Value is gone", "detail": f"“{value}” made up {was[value] / len(old.rows):.0%} of “{column}” and doesn't appear at all now."})
            both = [v for v in was if v in now]
            if len(both) >= 2 and not fresh and not gone:
                from scipy.stats import chi2_contingency

                chance = chi2_contingency([[was[v] for v in both], [now[v] for v in both]]).pvalue
                swing = max(both, key=lambda v: abs(now[v] / len(new.rows) - was[v] / len(old.rows)))
                change = now[swing] / len(new.rows) - was[swing] / len(old.rows)
                if chance < 0.001 and abs(change) > 0.1:
                    found.append({"rank": 3 + 10 * abs(change), "column": column, "where": "", "what": "Mix changed", "detail": f"“{swing}” is now {now[swing] / len(new.rows):.0%} of “{column}”. It was {was[swing] / len(old.rows):.0%}."})
    numeric = [c for c in shared if old.kind[c] == "number" and new.kind.get(c) == "number"]
    for i, a in enumerate(numeric):
        for b in numeric[:i]:
            if any(f["column"] in (a, b) for f in found):
                continue
            pairs = [[(tables.as_number(row[s.header.index(a)]), tables.as_number(row[s.header.index(b)])) for row in s.rows] for s in (old, new)]
            xs = [np.array([p for p in q if None not in p], float) for q in pairs]
            if min(len(x) for x in xs) < 20:
                continue
            before, after = (float(np.corrcoef(x.T)[0, 1]) for x in xs)
            if abs(before) > 0.8 and abs(after) < 0.4:
                found.append({"rank": 5.0, "column": f"{a}, {b}", "where": "", "what": "Link is broken", "detail": f"“{a}” and “{b}” used to move together (correlation {before:.2f}). Now they don't ({after:.2f})."})
    return sorted(found, key=lambda f: -f["rank"]), notes


class ImportDrift(Tool):
    slug = "importdrift"
    name = "ImportDrift"
    tagline = "See what changed in a new data import, and where."
    sample = "Last month's deliveries and this month's, where one region started sending weights in grams"
    method = ("None. This tool is statistics only", "Compares each column, and each group inside it, with the earlier data. Round multipliers are tested as unit changes")
    untested = "Real exports, seasonal data, dates and more than a few hundred thousand rows"
    inputs = [Input("before", "Earlier data", ".csv,.tsv,.xlsx", "One or more imports that you know were right."), Input("after", "New import", ".csv,.tsv,.xlsx")]
    cases = [
        Case("sample", "A new month of deliveries", "There are 12% more orders, which is normal. But the North region's weights are a thousand times bigger.", r"^1 change to look at"),
        Case("tricky", "A busier month and nothing else", "More rows and slightly higher prices, all within the usual range. It shouldn't raise an alarm.", r"^Nothing unusual"),
    ]
    edit = Edit("after", "Region,", "Area,", "Rename the Region column in the new import.", r"Column is missing")
    limits = ["It compares with what you give it. If the earlier data was already wrong, that looks normal.", "It can't tell a mistake from a real change in the world. It points, and you decide.",
              "Small groups, under about eight rows, aren't judged."]

    def fixture(self, folder: Path) -> Files:
        return made_up(folder, 1, "unit")[0]

    def case(self, folder: Path, key: str) -> Files:
        return made_up(folder, 2, "")[0]

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        ctx.step("Reading both files", 0.2)
        old, new = Sheet(files["before"][0]), Sheet(files["after"][0])
        if len(old.rows) < 20 or len(new.rows) < 5:
            raise UserError("There isn't enough data to compare. The earlier file needs at least 20 rows.")
        ctx.step("Comparing columns and groups", 0.6)
        found, notes = compare(old, new)
        headline = f"{len(found)} change{'s' if len(found) != 1 else ''} to look at in {new.name}." if found else f"Nothing unusual in {new.name}."
        doubts = [f"{f['what']}: {f['detail']}" for f in found[:8]]
        rows = [[str(n), f["what"], f["column"], f["where"] or "All rows", f["detail"]] for n, f in enumerate(found, 1)]
        r.write(out / "report.html", "ImportDrift result", r.el("h1", headline), r.table(["", "Change", "Column", "Where", "Details"], rows, "Most important first") if rows else "",
                r.el("h2", "Looked at and found normal") if notes else "", r.el("ul", *[r.el("li", n) for n in notes]) if notes else "",
                r.table(["Column", "Kind", "Earlier rows", "New rows"], [[c, old.kind[c], f"{len(old.rows):,}", f"{len(new.rows):,}"] for c in old.header if c in new.header], "Columns compared"))
        clean = [{k: v for k, v in f.items() if k != "rank"} for f in found]
        (out / "changes.json").write_text(json.dumps({"changes": clean, "normal": notes}, indent=1, ensure_ascii=False), "utf-8")
        with (out / "changes.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            csv.writer(handle).writerows([["Order", "Change", "Column", "Where", "Details"], *rows])
        return Result(headline, [("Rows before", f"{len(old.rows):,}"), ("Rows now", f"{len(new.rows):,}"), ("Columns compared", str(len([c for c in old.header if c in new.header]))), ("Normal differences", str(len(notes)))], doubts,
                      ["changes.csv", "changes.json", "report.html"], data={"changes": clean, "normal": notes})

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        from scipy.stats import ks_2samp

        kinds = ["unit", "", "new value", "", "gap", "unit", "", "mix", "column", "", "unit", ""]
        ours, plain = [0, 0, 0, 0], [0, 0, 0, 0]
        for seed, kind in enumerate(kinds, 10):
            files, want = made_up(work / str(seed), seed, kind)
            old, new = Sheet(files["before"][0]), Sheet(files["after"][0])
            found = compare(old, new)[0]
            naive = [c for c in old.header if c in new.header and old.kind[c] == "number" and len(new.numbers(c)) > 5 and ks_2samp(old.numbers(c), new.numbers(c)).pvalue < 0.05]
            for tally, hit, top in ((ours, bool(found), bool(found) and (found[0]["column"], found[0]["where"]) == want), (plain, bool(naive), bool(naive) and want is not None and naive[0] == want[0] and not want[1])):
                tally[0] += bool(kind) and hit
                tally[1] += bool(kind) and top
                tally[2] += not kind and hit
        bad, good = sum(bool(k) for k in kinds), sum(not k for k in kinds)
        show = lambda t: {"faulty_imports_flagged": f"{t[0]} of {bad}", "right_column_and_group_named_first": f"{t[1]} of {bad}", "false_alarms_on_normal_growth": f"{t[2]} of {good}"}
        return {"what": "Twelve generated pairs of imports. Seven have one planted fault (a unit change in one group, a new label, empty cells, a changed mix or a lost column). Five just have more rows and a small price rise.",
                "importdrift": show(ours), "baseline": {"method": "A Kolmogorov–Smirnov test on each number column, flagged at p below 0.05", **show(plain)}}


def made_up(folder: Path, seed: int, fault: str) -> tuple[Files, tuple[str, str] | None]:
    """Two months of deliveries. The second is busier and a little dearer, which is ordinary."""
    rng = random.Random(seed)
    folder.mkdir(parents=True, exist_ok=True)
    regions, carriers = ["North", "South", "East", "West"], ["Swift", "Parcelo", "RoadRun"]
    victim = rng.choice(regions)

    def rows(count: int, later: bool) -> list[list]:
        out = []
        for n in range(count):
            region, carrier = rng.choices(regions, [4, 3, 2, 2])[0], rng.choices(carriers, [5, 3, 2] if not (later and fault == "mix") else [1, 3, 6])[0]
            weight = max(0.2, rng.lognormvariate(1.1, 0.5))
            price = round((4 + 1.8 * weight + rng.gauss(0, 0.6)) * (1.03 if later else 1), 2)
            days = max(1, round(rng.gauss(3 if carrier == "Swift" else 4, 1)))
            if later and fault == "unit" and region == victim:
                weight *= 1000
            if later and fault == "new value" and carrier == "Parcelo":
                carrier = "parcelo."
            shown = f"{weight:.0f}" if weight > 100 else f"{weight:.2f}"
            if later and fault == "gap" and rng.random() < 0.3:
                shown = ""
            out.append([f"{'B' if later else 'A'}{n + 1000}", region, carrier, shown, f"{price:.2f}", days])
        return out
    header = ["Order", "Region", "Carrier", "Weight", "Price", "Days"]
    size = rng.randrange(380, 460)
    for name, later in (("deliveries-may.csv", False), ("deliveries-june.csv", True)):
        data = rows(round(size * 1.12) if later else size, later)
        head = [h for h in header if not (later and fault == "column" and h == "Days")]
        with (folder / name).open("w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows([head, *[row[: len(head)] for row in data]])
    want = {"unit": ("Weight", f"Region = {victim}"), "new value": ("Carrier", ""), "gap": ("Weight", ""), "mix": ("Carrier", ""), "column": ("Days", "")}.get(fault)
    return {"before": [folder / "deliveries-may.csv"], "after": [folder / "deliveries-june.csv"]}, want
