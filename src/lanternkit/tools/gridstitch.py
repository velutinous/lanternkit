"""GridStitch: join two messy exports, show the doubtful matches, and keep a log that can undo everything."""
from __future__ import annotations

import csv
import difflib
import hashlib
import json
import math
import random
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from scipy.optimize import linear_sum_assignment

from .. import models
from ..core import report as r
from ..core import tables as t
from ..core.tool import Action, Case, Ctx, Edit, Files, Input, Option, Result, Tool, UserError

SHORT = {"s/n": "serial number", "sn": "serial number", "serial no": "serial number", "serial #": "serial number", "no": "number",
         "qty": "quantity", "dob": "date of birth", "tel": "telephone", "ph": "phone", "addr": "address", "desc": "description",
         "ref": "reference", "dept": "department", "mfr": "manufacturer", "mfg": "manufacturer", "amt": "amount", "acct": "account",
         "cust": "customer", "emp": "employee", "inv": "invoice", "po": "purchase order", "eta": "expected arrival date", "id": "identifier"}


def plain(header: str) -> str:
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", header).replace("_", " ").strip().lower()
    if text in SHORT:
        return SHORT[text]
    words = re.sub(r"[^\w/#]+", " ", text).split()
    return " ".join(SHORT.get(w, w) for w in words)


def compact(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def lookalike(value: str) -> str:
    return compact(value).translate(str.maketrans("OIL", "011")).lstrip("0")


# --- columns -------------------------------------------------------------------
def weigh(left: t.Table, right: t.Table):
    """Score every pair of columns on header meaning, shared values and type."""
    kinds = [[t.kind(table.column(i)) for i in range(len(table.header))] for table in (left, right)]
    a, b = models.embed([plain(x) for x in left.header]), models.embed([plain(x) for x in right.header])
    meaning = a @ b.T
    total = np.zeros_like(meaning)
    overlap = np.zeros_like(meaning)
    for i in range(len(left.header)):
        for j in range(len(right.header)):
            ki, kj = kinds[0][i], kinds[1][j]
            norm = compact if ki == "id" or kj == "id" else (lambda v: (t.as_date(v) or v).strip().lower())
            one, two = ({norm(v) for v in table.column(k) if v.strip()} for table, k in ((left, i), (right, j)))
            overlap[i, j] = len(one & two) / max(1, min(len(one), len(two)))
            same = ki == kj or {ki, kj} == {"id", "number"}
            total[i, j] = 0.6 * max(0, meaning[i, j]) + 0.3 * overlap[i, j] + (0.1 if same else -0.15)
    return total, meaning, overlap, kinds


def match_columns(left: t.Table, right: t.Table) -> list[dict[str, Any]]:
    total, meaning, overlap, kinds = weigh(left, right)
    pairs = []
    for i, j in zip(*linear_sum_assignment(-total)):
        if total[i, j] >= 0.4:
            pairs.append({"left": int(i), "right": int(j), "score": round(float(total[i, j]), 3), "meaning": round(float(meaning[i, j]), 3),
                          "overlap": round(float(overlap[i, j]), 3), "kind": "id" if "id" in (kinds[0][i], kinds[1][j]) else kinds[0][i],
                          "sure": bool(total[i, j] >= 0.6 or overlap[i, j] >= 0.6)})
    return pairs


# --- records -------------------------------------------------------------------
def compare(a: str, b: str, kind: str, first: tuple[bool | None, bool | None]) -> str:
    if not a.strip() or not b.strip():
        return "missing"
    if kind == "id":
        one, two = compact(a), compact(b)
        if one == two:
            return "same"
        if lookalike(a) == lookalike(b):
            return "close"
        if len(one) >= 6 and len(one) == len(two) and sum(x != y for x, y in zip(one, two)) == 1:
            return "close"
        return "differs"
    if kind == "date":
        one, two = t.as_date(a, bool(first[0])), t.as_date(b, bool(first[1]))
        if one and two:
            return "same" if one == two else "differs"
    if kind == "number":
        one, two = t.as_number(a), t.as_number(b)
        if one is not None and two is not None:
            return "same" if math.isclose(one, two, abs_tol=0.005) else "differs"
    one, two = (" ".join(sorted(re.findall(r"\w+", v.lower()))) for v in (a, b))
    if one == two:
        return "same"
    shorter, longer = sorted((set(one.split()), set(two.split())), key=len)
    if shorter and shorter <= longer or difflib.SequenceMatcher(None, one, two).ratio() >= 0.85:
        return "close"
    return "differs"


def link(left: t.Table, right: t.Table, columns: list[dict[str, Any]], accept: float) -> list[dict[str, Any]]:
    """Fellegi–Sunter style scoring: agreeing on a rare value counts for more than agreeing on a common one."""
    if not columns:
        return []
    values: list[dict[str, int]] = []
    order = []
    for c in columns:
        counts: dict[str, int] = defaultdict(int)
        for v in right.column(c["right"]):
            counts[compact(v)] += 1
        values.append(counts)
        order.append((t.day_first(left.column(c["left"])), t.day_first(right.column(c["right"]))))
    index: dict[tuple[int, str], set[int]] = defaultdict(set)

    def keys(value: str, kind: str) -> set[str]:
        if kind == "id":
            v = lookalike(value)
            return {v, "^" + v[:5], "$" + v[-5:]} if v else set()
        return {w for w in re.findall(r"\w{3,}", value.lower())}

    for number, c in enumerate(columns):
        if c["kind"] in ("id", "text", "email"):
            for j, row in enumerate(right.rows):
                for key in keys(row[c["right"]], c["kind"]):
                    index[number, key].add(j)
    everything = set(range(len(right.rows))) if len(left.rows) * len(right.rows) <= 250_000 else None
    found: list[dict[str, Any]] = []
    prior = -math.log2(max(2, len(right.rows)))
    for i, row in enumerate(left.rows):
        near = everything if everything is not None else {
            j for number, c in enumerate(columns) if c["kind"] in ("id", "text", "email")
            for key in keys(row[c["left"]], c["kind"]) if len(index.get((number, key), ())) <= 200 for j in index[number, key]}
        for j in near:
            bits, evidence = prior, []
            for number, c in enumerate(columns):
                a, b = row[c["left"]], right.rows[j][c["right"]]
                how = compare(a, b, c["kind"], order[number])
                share = max(1, values[number].get(compact(b), 1)) / len(right.rows)
                rare = {"id": 1e-5, "email": 1e-5}.get(c["kind"], share if c["kind"] != "date" else max(share, 1 / 365))
                gain = {"same": math.log2(0.95 / max(rare, 1e-5)), "missing": 0.0,
                        "close": 0.45 * math.log2(0.95 / max(rare, 1e-5)), "differs": -9.0 if c["kind"] in ("id", "email") else -2.5}[how]
                if not c["sure"]:
                    gain *= 0.5
                bits += gain
                evidence.append(how)
            if bits > -2:
                found.append({"left": i, "right": j, "bits": round(bits, 2), "p": round(1 / (1 + 2 ** -min(60, bits)), 4), "evidence": evidence})
    found.sort(key=lambda x: -x["bits"])
    by_left, by_right = defaultdict(list), defaultdict(list)
    for pair in found:
        by_left[pair["left"]].append(pair)
        by_right[pair["right"]].append(pair)
    ids = [n for n, c in enumerate(columns) if c["kind"] in ("id", "email")]
    kept, taken_left, taken_right = [], set(), set()
    for pair in found:
        rivals = [p for p in by_left[pair["left"]] + by_right[pair["right"]] if p is not pair and p["bits"] > pair["bits"] - 6]
        reasons = []
        if any(p["left"] == pair["left"] for p in rivals):
            reasons.append(f"{1 + sum(p['left'] == pair['left'] for p in rivals)} rows on the right fit this row")
        if any(p["right"] == pair["right"] for p in rivals):
            reasons.append(f"{1 + sum(p['right'] == pair['right'] for p in rivals)} rows on the left fit this record")
        for n in ids:
            a, b = left.rows[pair["left"]][columns[n]["left"]], right.rows[pair["right"]][columns[n]["right"]]
            name = left.header[columns[n]["left"]]
            if pair["evidence"][n] == "close":
                zeros = compact(a).lstrip("0") == compact(b).lstrip("0")
                reasons.append(f"{name} differs only by leading zeros" if zeros else f"{name} is one or two characters apart")
            if pair["evidence"][n] == "differs":
                reasons.append(f"{name} is different")
        if ids and all(pair["evidence"][n] == "missing" for n in ids):
            reasons.append("No serial or ID to compare")
        if pair["p"] < accept:
            reasons.append("Not enough of the row agrees")
        if not reasons:
            if pair["left"] in taken_left or pair["right"] in taken_right:
                continue
            status = "matched"
            taken_left.add(pair["left"])
            taken_right.add(pair["right"])
        elif pair["p"] >= 0.3 and not (ids and all(pair["evidence"][n] == "differs" for n in ids)):
            status = "review"
        else:
            continue
        kept.append({**pair, "status": status, "why": reasons})
    kept = [p for p in kept if p["status"] == "matched" or (p["left"] not in taken_left and p["right"] not in taken_right)]
    for number, pair in enumerate(sorted(kept, key=lambda p: (p["left"], -p["bits"]))):
        pair["id"] = f"p{number + 1}"
    return sorted(kept, key=lambda p: (p["left"], -p["bits"]))


# --- the reversible log -----------------------------------------------------------
def fingerprint(grid: list[list[str]]) -> str:
    return hashlib.sha256(json.dumps(grid, ensure_ascii=False).encode()).hexdigest()


def stitch(left: t.Table, right: t.Table, columns, pairs) -> tuple[list[list[str]], list[dict[str, Any]]]:
    """Build the joined grid as a series of logged steps. Every step holds what it needs to be reversed."""
    log: list[dict[str, Any]] = [{"step": "start", "left": {"file": left.name, "columns": len(left.header), "rows": len(left.rows)},
                                 "right": {"file": right.name, "columns": len(right.header), "rows": len(right.rows)}}]
    lefts, rights = [list(x) for x in left.rows], [list(x) for x in right.rows]
    for side, table, grid in (("left", left, lefts), ("right", right, rights)):
        for c in range(len(table.header)):
            column = table.column(c)
            dates = t.kind(column) == "date"
            first = t.day_first(column) if dates else False
            for i, row in enumerate(grid):
                before = row[c]
                after = before.strip()
                if dates and first is not None:
                    after = t.as_date(after, first) or after
                if after != before:
                    row[c] = after
                    log.append({"step": "clean", "side": side, "row": i, "column": c, "before": before, "after": after})
    names, used = list(left.header), set(left.header)
    for c, name in enumerate(right.header):
        new = name
        while new in used:
            new += " (right)"
        if new != name:
            log.append({"step": "rename", "side": "right", "column": c, "before": name, "after": new})
        used.add(new)
        names.append(new)
    linked = {p["left"]: p for p in pairs if p["status"] in ("matched", "confirmed")}
    grid = [["Match", *names]]
    empty_left, empty_right = [""] * len(left.header), [""] * len(right.header)
    placed = set()
    for i, row in enumerate(lefts):
        pair = linked.get(i)
        label = {"matched": "Matched", "confirmed": "Confirmed by you"}[pair["status"]] if pair else (
            "Needs review" if any(p["left"] == i and p["status"] == "review" for p in pairs) else "Left only")
        grid.append([label, *row, *(rights[pair["right"]] if pair else empty_right)])
        log.append({"step": "place", "output_row": len(grid) - 1, "left": i, "right": pair["right"] if pair else None})
        if pair:
            placed.add(pair["right"])
    for j, row in enumerate(rights):
        if j not in placed:
            label = "Needs review" if any(p["right"] == j and p["status"] == "review" for p in pairs) else "Right only"
            grid.append([label, *empty_left, *row])
            log.append({"step": "place", "output_row": len(grid) - 1, "left": None, "right": j})
    return grid, log


def undo(grid: list[list[str]], log: list[dict[str, Any]]) -> tuple[list[list[str]], list[list[str]]]:
    """Rebuild both original tables from the joined grid and the log alone."""
    start = log[0]
    wide, narrow = start["left"]["columns"], start["right"]["columns"]
    lefts: list = [None] * start["left"]["rows"]
    rights: list = [None] * start["right"]["rows"]
    heads = {"left": list(grid[0][1 : 1 + wide]), "right": list(grid[0][1 + wide : 1 + wide + narrow])}
    sides = {"left": lefts, "right": rights}
    for step in reversed(log[1:]):
        if step["step"] == "place":
            row = grid[step["output_row"]]
            if step["left"] is not None:
                lefts[step["left"]] = list(row[1 : 1 + wide])
            if step["right"] is not None:
                rights[step["right"]] = list(row[1 + wide : 1 + wide + narrow])
        elif step["step"] == "rename":
            heads[step["side"]][step["column"]] = step["before"]
        elif step["step"] == "clean":
            sides[step["side"]][step["row"]][step["column"]] = step["before"]
    return [heads["left"], *lefts], [heads["right"], *rights]


def write_csv(path: Path, grid: list[list[str]]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        csv.writer(handle).writerows(grid)


def write_xlsx(path: Path, grid: list[list[str]]) -> None:
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Joined"
    paint = PatternFill("solid", fgColor="FFE58A")
    for number, row in enumerate(grid, 1):
        for c, value in enumerate(row, 1):
            value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value)
            cell = sheet.cell(number, c)
            cell.value, cell.data_type, cell.number_format = value, "s", "@"  # text, so 00417 stays 00417 and =1+1 stays inert
            if number == 1:
                cell.font = Font(bold=True)
            elif row[0] == "Needs review":
                cell.fill = paint
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = sheet.dimensions
    book.save(path)


class GridStitch(Tool):
    slug = "gridstitch"
    name = "GridStitch"
    tagline = "Join two messy spreadsheets even when the column names don't match, and check the doubtful rows side by side."
    sample = "A made-up laptop inventory and a warranty export with different column names, leading zeros and three doubtful serials."
    models = ("embed",)
    method = ("Matches column names by meaning", "Type checks, weighted row matching, undo log")
    untested = "Real company exports, and files over 20,000 rows"
    inputs = [Input("left", "Main list", ".csv,.tsv,.xlsx", "Every row of this file appears in the result."),
              Input("right", "List to join on", ".csv,.tsv,.xlsx", "Up to 50,000 rows each.")]
    actions = [
        Action("suggest_columns", "Show doubtful column matches", "Column matches that could go another way, with candidates, example values and scores. Use this before proposing a change."),
        Action("propose_columns", "Propose column matches", "Suggest which column in the main list matches which column in the other. Use exact header names, or null for no match.",
               {"columns": {"type": "array", "minItems": 1, "maxItems": 50, "items": {
                   "type": "object", "additionalProperties": False, "required": ["left", "right"],
                   "properties": {"left": {"type": "string", "maxLength": 300}, "right": {"type": ["string", "null"], "maxLength": 300}, "why": {"type": "string", "maxLength": 300}}}}}, ["columns"], "decide"),
        Action("propose_rows", "Propose row decisions", "Suggest whether doubtful row pairs are the same item. pair_id is the id in the result's pairs.",
               {"rows": {"type": "array", "minItems": 1, "maxItems": 100, "items": {
                   "type": "object", "additionalProperties": False, "required": ["pair_id", "same"],
                   "properties": {"pair_id": {"type": "string", "maxLength": 60}, "same": {"type": "boolean"}, "why": {"type": "string", "maxLength": 300}}}}}, ["rows"], "decide"),
    ]
    options = [Option("accept", "How sure to be before joining without asking (0 to 1)", "number", 0.95)]
    limits = [
        "Column names are compared in English. Other languages rely on the values matching.",
        "Dates like 03/04/2026 are left as they are when nothing in the column shows whether the day or month comes first.",
        "Only the largest sheet of a workbook is read, and formulas are read as their last saved value.",
        "Undo restores every cell's text and every header. It doesn't recreate fonts, colours or formulas; your original files are never changed.",
    ]

    cases = [
        Case("sample", "Laptop inventory and warranty export", "The headers differ, some serials lost their leading zeros and one laptop has two contracts. Doubtful rows wait for you.", r"rows joined.*need a decision"),
        Case("tricky", "Two lists with nothing in common", "No row should be joined. GridStitch says so instead of forcing a match.", r"^0 rows joined|No rows"),
    ]
    edit = Edit("left", "LT-0110,9ZZ1QQ7", "LT-0110,2BB7TT1", "Give laptop LT-0110 the serial 2BB7TT1, which has a warranty.", r"^7 rows joined")

    def case(self, folder: Path, key: str) -> Files:
        (folder / "rooms.csv").write_text("Room,Seats,Floor\nAlder,8,1\nBirch,12,2\nCedar,4,2\n", "utf-8")
        (folder / "plants.csv").write_text("Species,Watering,Shade\nMonstera,weekly,partial\nAloe,monthly,none\nFern,daily,full\n", "utf-8")
        return {"left": [folder / "rooms.csv"], "right": [folder / "plants.csv"]}

    def fixture(self, folder: Path) -> Files:
        import openpyxl

        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "laptop-inventory.csv").open("w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows([["Asset Tag", "S/N", "Model", "Assigned To", "Bought"], *LAPTOPS])
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.append(["Warranty export, all regions"])
        sheet.append(["Contract", "Device Serial Number", "Product Description", "Purchase Date", "Cover Ends"])
        for row in WARRANTY:
            sheet.append(row)
        for row in sheet.iter_rows(min_row=3, min_col=2, max_col=2):
            for cell in row:
                if isinstance(cell.value, int):
                    cell.number_format = "00000000"
        book.save(folder / "warranty-export.xlsx")
        return {"left": [folder / "laptop-inventory.csv"], "right": [folder / "warranty-export.xlsx"]}

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        if not 0.5 <= opts["accept"] <= 1:
            raise UserError("The joining threshold must be between 0.5 and 1.")
        ctx.step("Reading both files", 0.05)
        left, right = t.read(files["left"][0]), t.read(files["right"][0])
        ctx.step("Matching columns by meaning and content", 0.2)
        columns = match_columns(left, right)
        ctx.step("Comparing rows", 0.5)
        pairs = link(left, right, columns, opts["accept"])
        state = {"left": left.__dict__, "right": right.__dict__, "columns": columns, "pairs": pairs, "accept": opts["accept"]}
        return self._export(out, state, ctx)

    def act(self, out: Path, action: str, payload: dict[str, Any], ctx: Ctx) -> Result:
        path = out / "private" / "state.json"
        state = json.loads(path.read_text("utf-8"))
        past = state.pop("past", [])
        if action == "revert":
            if not past:
                raise UserError("There's no earlier version to go back to.")
            return self._export(out, {**state, **past[-1], "past": past[:-1]}, ctx)
        new = self._plan(state, action, payload)
        return self._export(out, {**new, "past": [*past, {"columns": state["columns"], "pairs": state["pairs"]}][-20:]}, ctx)

    def _plan(self, old: dict[str, Any], action: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Work out what an action would do, without writing anything."""
        state = json.loads(json.dumps({k: v for k, v in old.items() if k != "past"}))
        left, right = t.Table(**state["left"]), t.Table(**state["right"])
        if action == "propose_columns":  # by header name, on top of the current matching
            wanted = {c["left"]: c["right"] for c in state["columns"]}
            for change in payload["columns"]:
                for table, side in ((left, "left"), (right, "right")):
                    name = change[side]
                    if name is not None and table.header.count(name) != 1:
                        raise UserError(f"{table.name} {'has more than one column' if name in table.header else 'has no column'} called “{name[:80]}”.")
                i, j = left.header.index(change["left"]), None if change["right"] is None else right.header.index(change["right"])
                wanted = {a: b for a, b in wanted.items() if a != i and b != j}
                if j is not None:
                    wanted[i] = j
            action, payload = "columns", {"columns": wanted}
        elif action == "propose_rows":
            known = {p["id"] for p in state["pairs"]}
            if strange := [c["pair_id"] for c in payload["rows"] if c["pair_id"] not in known]:
                raise UserError(f"This run has no row pair {strange[0][:40]}.")
            action, payload = "decide", {"choices": {c["pair_id"]: "confirmed" if c["same"] else "rejected" for c in payload["rows"]}}
        if action == "columns":
            chosen = []
            for i, j in {int(k): int(v) for k, v in payload.get("columns", {}).items() if v not in ("", None)}.items():
                if not (0 <= i < len(left.header) and 0 <= j < len(right.header)) or j in {c["right"] for c in chosen}:
                    raise UserError("Each column on the right can be matched once.")
                kinds = {t.kind(left.column(i)), t.kind(right.column(j))}
                chosen.append({"left": i, "right": j, "score": 1.0, "meaning": 1.0, "overlap": 1.0, "sure": True,
                               "kind": "id" if "id" in kinds else kinds.pop() if len(kinds) == 1 else "text"})
            if not chosen:
                raise UserError("At least one column has to be matched.")
            state["columns"] = chosen
            state["pairs"] = link(left, right, chosen, state["accept"])
        elif action == "decide":
            choices = payload.get("choices", {})
            for pair in state["pairs"]:
                if pair["id"] in choices and choices[pair["id"]] in ("confirmed", "rejected", "review"):
                    pair["status"] = choices[pair["id"]]
            yes = [p for p in state["pairs"] if p["status"] in ("confirmed", "matched")]
            if len({p["left"] for p in yes}) < len(yes) or len({p["right"] for p in yes}) < len(yes):
                raise UserError("A row can only be joined once. Choose one of the candidates and mark the others as different.")
            for pair in state["pairs"]:
                if pair["status"] == "review" and any(p is not pair and (p["left"] == pair["left"] or p["right"] == pair["right"]) for p in yes):
                    pair["status"] = "rejected"
        else:
            raise UserError(f"Unknown action “{action}”.")
        return state

    def look(self, out: Path, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Column matches that could reasonably go another way, with the evidence for each candidate."""
        state = json.loads((out / "private" / "state.json").read_text("utf-8"))
        left, right = t.Table(**state["left"]), t.Table(**state["right"])
        total, meaning, overlap, _ = weigh(left, right)
        now = {c["left"]: c for c in state["columns"]}
        some = lambda table, k: list(dict.fromkeys(v for v in table.column(k) if v.strip()))[:3]
        doubtful, settled = [], []
        for i, name in enumerate(left.header):
            order = [int(j) for j in np.argsort(-total[i])[:3]]
            current = now.get(i)
            close = len(order) > 1 and total[i, order[0]] - total[i, order[1]] < 0.12 and total[i, order[0]] >= 0.3
            if current and current["sure"] and not close:
                settled.append({"left": name, "right": right.header[current["right"]]})
                continue
            doubtful.append({"left": name, "examples": some(left, i), "matched_to": right.header[current["right"]] if current else None,
                             "why": "The best candidates score almost the same." if close else "Weak match." if current else "Nothing was close enough to match.",
                             "candidates": [{"right": right.header[j], "examples": some(right, j), "score": round(float(total[i, j]), 2), "meaning": round(float(meaning[i, j]), 2),
                                             "shared_values": round(float(overlap[i, j]), 2)} for j in order]})
        return {"left_file": left.name, "right_file": right.name, "doubtful": doubtful, "settled": settled}

    def preview(self, out: Path, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        old = json.loads((out / "private" / "state.json").read_text("utf-8"))
        new = self._plan(old, action, payload)
        left, right = t.Table(**old["left"]), t.Table(**old["right"])
        columns = lambda state: {left.header[c["left"]]: right.header[c["right"]] for c in state["columns"]}
        def rows(state):
            joined = {p["left"]: p["right"] for p in state["pairs"] if p["status"] in ("matched", "confirmed")}
            waiting = {p["left"] for p in state["pairs"] if p["status"] == "review"}
            return {n: f"joined to row {joined[n] + right.first_row}" if n in joined else "waiting for you" if n in waiting else "no match" for n in range(len(left.rows))}
        a, b, was, now = columns(old), columns(new), rows(old), rows(new)
        return {"columns": [{"left": k, "before": a.get(k), "after": b.get(k)} for k in left.header if a.get(k) != b.get(k)],
                "rows": [{"row": n + left.first_row, "first_cells": left.rows[n][:3], "before": was[n], "after": now[n]} for n in was if was[n] != now[n]][:200],
                "rows_changed": sum(was[n] != now[n] for n in was), "why": [c["why"] for c in payload.get("columns", payload.get("rows", [])) if c.get("why")],
                "undo": "This can be undone from the GridStitch screen. Your original files aren't touched."}

    def _export(self, out: Path, state: dict[str, Any], ctx: Ctx) -> Result:
        left, right = t.Table(**state["left"]), t.Table(**state["right"])
        columns, pairs = state["columns"], state["pairs"]
        ctx.step("Writing the joined file and undo log", 0.85)
        grid, log = stitch(left, right, columns, pairs)
        (out / "private").mkdir(exist_ok=True)
        (out / "private" / "state.json").write_text(json.dumps(state, ensure_ascii=False), "utf-8")
        write_csv(out / "joined.csv", grid)
        write_xlsx(out / "joined.xlsx", grid)
        originals = [[left.header, *left.rows], [right.header, *right.rows]]
        record = {"tool": "GridStitch", "originals": [{"file": f, "sha256_of_cells": fingerprint(g)}
                                                      for f, g in zip((left.name, right.name), originals)], "steps": log}
        (out / "undo-log.json").write_text(json.dumps(record, indent=1, ensure_ascii=False), "utf-8")
        ctx.step("Testing undo", 0.95)
        with (out / "joined.csv").open(newline="", encoding="utf-8-sig") as handle:
            saved = list(csv.reader(handle))
        restored = undo(saved, json.loads((out / "undo-log.json").read_text("utf-8"))["steps"])
        proven = [fingerprint(g) for g in restored] == [o["sha256_of_cells"] for o in record["originals"]]
        for stem, table in zip(("restored-left.csv", "restored-right.csv"), restored):
            write_csv(out / stem, table)
        review = [p for p in pairs if p["status"] == "review"]
        joined = sum(p["status"] in ("matched", "confirmed") for p in pairs)
        waiting = {p["left"] for p in review}
        alone = len(left.rows) - joined - len(waiting)

        def side(table, row, col):
            return r.table(["Column", "Value"], [[r.el("mark", table.header[k]) if k in col else table.header[k], v] for k, v in enumerate(table.rows[row])],
                           f"{table.name}, row {row + table.first_row}")

        doubtful = [f"{left.name} row {p['left'] + left.first_row} and {right.name} row {p['right'] + right.first_row}: {'; '.join(p['why'])}."
                    for p in review]
        doubtful += [f"Columns “{left.header[c['left']]}” and “{right.header[c['right']]}” are a weak match." for c in columns if not c["sure"]]
        for table in (left, right):
            doubtful += [f"{table.name}: “{name}” could be day-first or month-first, so its dates were left alone." for i, name in enumerate(table.header)
                         if t.kind(table.column(i)) == "date" and t.day_first(table.column(i)) is None]
        r.write(out / "report.html", "GridStitch result", r.el("h1", f"{joined} of {len(left.rows)} rows joined, {len(waiting)} waiting for you"),
                r.doubts(doubtful), r.el("h2", "How the columns were matched"),
                r.table([left.name, right.name, "Meaning", "Shared values", "Type"],
                        [[left.header[c["left"]], right.header[c["right"]], f"{c['meaning']:.2f}", f"{c['overlap']:.0%}", c["kind"]] for c in columns]),
                r.el("h2", "Doubtful rows, side by side") if review else "",
                *[r.el("section", r.el("h3", "; ".join(p["why"])), r.el("div", side(left, p["left"], {c["left"] for c in columns}),
                                                                    side(right, p["right"], {c["right"] for c in columns}), class_="pair")) for p in review[:60]],
                r.el("h2", "Undo check"), r.el("p", "Both original tables were rebuilt from the joined file and the log, then compared cell by cell. "
                                               + ("They match exactly." if proven else "They do not match. Keep your originals.")),
                r.table(["Step", "Count"], [[n, sum(s["step"] == k for s in log)] for k, n in
                                          (("clean", "Cells tidied (spaces, date style)"), ("rename", "Headers renamed"), ("place", "Rows placed"))]))
        facts = [("Rows joined", f"{joined} of {len(left.rows)}"), ("Waiting for you", str(len(waiting))), ("No match found", str(alone)),
                 ("Undo restores the originals", "Yes, every cell" if proven else "No")]
        return Result(f"{joined} rows joined. {len(waiting)} need a decision and {alone} had no match.", facts, doubtful,
                      ["joined.xlsx", "joined.csv", "undo-log.json", "restored-left.csv", "restored-right.csv", "report.html"], data={
            "left": {"name": left.name, "header": left.header}, "right": {"name": right.name, "header": right.header}, "columns": columns, "undo_proven": proven, "can_revert": bool(state.get("past")),
            "joined": joined, "pairs": [{**p, "a": left.rows[p["left"]], "b": right.rows[p["right"]]} for p in pairs if p["status"] != "matched"]})

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        totals = {k: defaultdict(int) for k in ("gridstitch", "baseline")}
        for number, seed in enumerate((101, 202, 303)):
            left, right, truth, headers, tricky = held_out(seed)
            folder = work / str(number)
            folder.mkdir(parents=True)
            write_csv(folder / "a.csv", left)
            write_csv(folder / "b.csv", right)
            a, b = t.read(folder / "a.csv"), t.read(folder / "b.csv")
            columns = match_columns(a, b)
            pairs = link(a, b, columns, 0.95)
            flagged = {p["left"] for p in pairs if p["status"] == "review"}
            tally(totals["gridstitch"], {(p["left"], p["right"]) for p in pairs if p["status"] == "matched"}, truth, tricky, flagged)
            totals["gridstitch"]["headers_right"] += len({(a.header[c["left"]], b.header[c["right"]]) for c in columns} & headers)
            totals["gridstitch"]["headers"] += len(headers)
            guess = {(i, j) for i, x in enumerate(a.header) for j, y in enumerate(b.header) if difflib.SequenceMatcher(None, x.lower(), y.lower()).ratio() > 0.6}
            totals["baseline"]["headers_right"] += len({(a.header[i], b.header[j]) for i, j in guess} & headers)
            totals["baseline"]["headers"] += len(headers)
            exact = set()
            for i, j in guess:
                where = {row[j]: n for n, row in enumerate(b.rows) if row[j]}
                exact |= {(n, where[row[i]]) for n, row in enumerate(a.rows) if row[i] in where and t.kind(a.column(i)) == "id"}
            tally(totals["baseline"], exact, truth, tricky, set())
        done = lambda v: {"auto_join_precision": round(v["right"] / max(1, v["made"]), 3), "auto_join_recall": round(v["right"] / v["clean"], 3),
                          "tricky_rows_sent_to_review": f"{v['flagged']} of {v['tricky']}", "tricky_rows_joined_silently": v["silent"],
                          "columns_matched": f"{v['headers_right']} of {v['headers']}"}
        return {"what": "Three generated table pairs (phones and repairs, suppliers and payments, books and loans) that were not used while tuning.",
                "gridstitch": done(totals["gridstitch"]),
                "baseline": {"method": "Join on similar-looking header names and identical IDs", **done(totals["baseline"])}}


def tally(v, made, truth, tricky, flagged):
    clean = {p for p in truth if p[0] not in tricky}
    v["made"] += len(made)
    v["right"] += len(made & clean)
    v["clean"] += len(clean)
    v["tricky"] += len(tricky)
    v["flagged"] += len(tricky & flagged)
    v["silent"] += len({i for i, _ in made} & tricky)


LAPTOPS = [
    ["LT-0101", "00417263", "ThinkPad T14", "Dana Whitfield", "03/14/2025"], ["LT-0102", "00417288", "ThinkPad T14", "Marcus Oyelaran", "03/14/2025"],
    ["LT-0103", "5CG0412XYZ", "EliteBook 840", "Priya Raman", "06/02/2025"], ["LT-0104", "5CG0877KLM", "EliteBook 840", "Tom Becker", "06/02/2025"],
    ["LT-0105", "C02XK1AAJG", "MacBook Pro 14", "Elena Petrova", "09/21/2025"], ["LT-0106", "C02XK1ABJG", "MacBook Pro 14", "Sam Okafor", "09/21/2025"],
    ["LT-0107", "7HQ2LM3", "Latitude 7440", "Jo Lindqvist ", "11/05/2025"], ["LT-0108", "417301", "ThinkPad T14", "Ana Duarte", "03/14/2025"],
    ["LT-0109", "8KP4RT9", "Latitude 7440", "Wei Zhang", "11/05/2025"], ["LT-0110", "9ZZ1QQ7", "Latitude 5540", "Nora Haddad", "12/01/2025"],
]
WARRANTY = [
    ["W-88121", 417263, "Lenovo ThinkPad T14 Gen 5", "2025-03-14", "2028-03-14"], ["W-88122", 417288, "Lenovo ThinkPad T14 Gen 5", "2025-03-14", "2028-03-14"],
    ["W-90417", "5CG-0412-XYZ", "HP EliteBook 840 G11", "2025-06-02", "2028-06-02"], ["W-90418", "5CGO877KLM", "HP EliteBook 840 G11", "2025-06-02", "2028-06-02"],
    ["W-93300", "C02XK1AAJG", "Apple MacBook Pro 14", "2025-09-21", "2026-09-21"], ["W-93301", "C02XK1ABJG", "Apple MacBook Pro 14", "2025-09-21", "2026-09-21"],
    ["W-95010", "7HQ2LM3", "Dell Latitude 7440", "2025-11-05", "2028-11-05"], ["W-88123", 417301, "Lenovo ThinkPad T14 Gen 5", "2025-03-14", "2028-03-14"],
    ["W-95011", "8KP4RT9", "Dell Latitude 7440", "2025-11-05", "2028-11-05"], ["W-97755", "8KP4RT9", "Dell Latitude 7440, extended", "2025-11-05", "2030-11-05"],
    ["W-99102", "2BB7TT1", "Dell Latitude 5540", "2025-12-19", "2028-12-19"],
]


def held_out(seed: int):
    """Table pairs from other domains, with known answers."""
    rng = random.Random(seed)
    first = ["Ada", "Bram", "Chen", "Dita", "Emeka", "Freya", "Goran", "Hana", "Idris", "Jana", "Kofi", "Lena"]
    last = ["Abara", "Brandt", "Costa", "Dvorak", "Engel", "Farah", "Greco", "Holm", "Ito", "Jansen", "Kaya", "Lund"]
    heads, words = {
        101: ((["Handset ID", "IMEI", "User", "Handed Out"], ["Repair Ticket", "Equipment Identity (IMEI)", "Reported by", "Date Issued"],
               [(1, 1), (2, 2), (3, 3)]), None),
        202: ((["Supplier Code", "Company", "VAT Number", "Onboarded"], ["Payment Ref", "Vendor No", "Business Name", "Tax Registration ID"],
               [(0, 1), (1, 2), (2, 3)]), ["Harbour Tools", "Kestrel Print", "Moss & Pine", "Juniper Freight", "Orbit Glass", "Tallow Foods"]),
        303: ((["Copy Barcode", "Title", "Shelf", "Acquired"], ["Loan", "Item Barcode", "Book Name", "Borrower"], [(0, 1), (1, 2)]),
              ["The Salt Road", "Night Ferry", "A Quiet Orchard", "Paper Harbour", "The Ninth Bell", "Low Tide"]),
    }[seed]
    (lh, rh, same) = heads
    left, right, truth, tricky = [lh], [rh], set(), set()
    rows = []
    for n in range(80):
        code = "".join(rng.choice("0123456789") for _ in range(9)).replace("0", "0", 1)
        if n % 9 == 0:
            code = "00" + code[2:]
        letters = "".join(rng.choice("ABCDEFGHJKMNPQRSTUVWXYZ") for _ in range(3))
        ident = f"{letters}{code}" if seed != 101 else "35" + code + f"{rng.randrange(10**4):04d}"
        second = f"GB{rng.randrange(10**8, 10**9)}"
        person = f"{rng.choice(first)} {rng.choice(last)}"
        title = f"{rng.choice(words)} {rng.randrange(1, 40)}" if words else ""
        day = f"2025-{rng.randrange(1, 13):02d}-{rng.randrange(1, 29):02d}"
        rows.append((ident, second, person, title, day))
    order = list(range(80))
    rng.shuffle(order)
    place = {}
    for n in order[:64]:
        ident, second, person, title, day = rows[n]
        shown = ident
        if n % 8 == 3:  # a mistyped character, so it must go to a person
            k = rng.randrange(4, len(ident))
            shown = ident[:k] + rng.choice([c for c in "123456789" if c != ident[k]]) + ident[k + 1 :]
            tricky.add(n)
        elif n % 5 == 1:
            shown = ident[:4] + "-" + ident[4:]
        swap = " ".join(reversed(person.split()))
        row = {101: [f"R{n:04d}", shown, swap, day], 202: [f"P{n:04d}", shown, title + (" Ltd" if n % 2 else ""), second if n not in tricky else ""],
               303: [f"L{n:04d}", shown, title, person]}[seed]
        place[n] = len(right) - 1
        right.append(row)
    for n in range(12):
        right.append({101: [f"R9{n:03d}", "35" + "".join(rng.choice("0123456789") for _ in range(13)), f"{rng.choice(last)} {rng.choice(first)}", "2025-05-05"],
                      202: [f"P9{n:03d}", "ZZZ" + "".join(rng.choice("0123456789") for _ in range(9)), rng.choice(words or [""]) + " 77", f"GB{rng.randrange(10**8, 10**9)}"],
                      303: [f"L9{n:03d}", "ZZZ" + "".join(rng.choice("0123456789") for _ in range(9)), rng.choice(words or [""]) + " 88", "Guest"]}[seed])
    for n, (ident, second, person, title, day) in enumerate(rows):
        left.append({101: [f"H{n:03d}", ident, person, day], 202: [ident, title, second, day], 303: [ident, title, f"S{n % 7}", day]}[seed])
        if n in place:
            truth.add((n, place[n]))
    return left, right, truth, {(lh[a], rh[b]) for a, b in same}, tricky
