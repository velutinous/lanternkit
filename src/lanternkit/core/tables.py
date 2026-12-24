"""Reads spreadsheets as text so nothing is silently reformatted. Leading zeros survive."""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
from dataclasses import dataclass
from pathlib import Path

from .tool import UserError


@dataclass
class Table:
    name: str
    header: list[str]
    rows: list[list[str]]
    first_row: int  # spreadsheet row number of rows[0]

    def column(self, index: int) -> list[str]:
        return [row[index] for row in self.rows]


def _cell(cell) -> str:
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, dt.datetime):
        return value.date().isoformat() if value.time() == dt.time() else value.isoformat(sep=" ")
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, (int, float)):
        style = (cell.number_format or "").split(";")[0]
        if re.fullmatch(r"0{2,}", style) and float(value).is_integer():
            return str(int(value)).zfill(len(style))
        return str(int(value)) if float(value).is_integer() and abs(value) < 1e15 else repr(value)
    return str(value)


def _grid(path: Path) -> list[list[str]]:
    if path.suffix.lower() == ".xlsx":
        import openpyxl

        try:
            book = openpyxl.load_workbook(path, data_only=True)
        except Exception as error:
            raise UserError(f"Couldn't open {path.name} as an Excel file.") from error
        sheet = max(book.worksheets, key=lambda s: s.max_row * s.max_column)
        return [[_cell(c) for c in row] for row in sheet.iter_rows()]
    raw = path.read_bytes()
    text = None
    for encoding in (("utf-16",) if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252")):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None or "\0" in text:
        raise UserError(f"{path.name} doesn't look like a text table.")
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    try:
        delimiter = csv.Sniffer().sniff(text[:8000], delimiters=",;\t|").delimiter
    except csv.Error:
        pass
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))


def read(path: Path, limit: int = 50_000) -> Table:
    grid = [row for row in _grid(path)]
    width = max((len(r) for r in grid), default=0)
    if len(grid) > limit:
        raise UserError(f"{path.name} has {len(grid):,} rows. The limit is {limit:,}.")
    filled = [sum(bool(c.strip()) for c in row) for row in grid]
    typical = sorted(f for f in filled if f)[len([f for f in filled if f]) // 2] if any(filled) else 0
    start = next((i for i, f in enumerate(filled) if f >= max(2, typical * 0.7) or (width == 1 and f)), None)
    if start is None:
        raise UserError(f"{path.name} has no table in it.")
    header = [(grid[start][i].strip() if i < len(grid[start]) else "") or f"Column {i + 1}" for i in range(width)]
    rows = [row + [""] * (width - len(row)) for row in grid[start + 1 :]]
    while rows and not any(c.strip() for c in rows[-1]):
        rows.pop()
    if not rows:
        raise UserError(f"{path.name} has a header row but no data under it.")
    return Table(path.name, header, rows, start + 2)


MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def as_date(value: str, day_first: bool = False) -> str | None:
    text = value.strip()
    if m := re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T].*)?", text):
        parts = int(m[1]), int(m[2]), int(m[3])
    elif m := re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})", text):
        a, b, year = int(m[1]), int(m[2]), int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        parts = (year, b, a) if day_first or a > 12 else (year, a, b)
    elif m := re.fullmatch(r"(\d{1,2})[ -]([A-Za-z]{3})[a-z]*[ -,]+(\d{4})", text):
        parts = int(m[3]), MONTHS.get(m[2].lower(), 0), int(m[1])
    elif m := re.fullmatch(r"([A-Za-z]{3})[a-z]*\.? (\d{1,2}),? (\d{4})", text):
        parts = int(m[3]), MONTHS.get(m[1].lower(), 0), int(m[2])
    else:
        return None
    try:
        return dt.date(*parts).isoformat()
    except ValueError:
        return None


def as_number(value: str) -> float | None:
    text = re.sub(r"[£$€\s]", "", value)
    if not re.fullmatch(r"-?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?%?", text):
        return None
    return float(text.rstrip("%").replace(",", ""))


def day_first(values: list[str]) -> bool | None:
    """True or False when some value settles it, None when the column is ambiguous."""
    pairs = [m for v in values if (m := re.fullmatch(r"\s*(\d{1,2})[-/.](\d{1,2})[-/.]\d{2,4}\s*", v))]
    if any(int(m[1]) > 12 for m in pairs):
        return True
    if any(int(m[2]) > 12 for m in pairs):
        return False
    return None if pairs else False


def kind(values: list[str]) -> str:
    """id, date, number, email, or text."""
    real = [v.strip() for v in values if v.strip()]
    if not real:
        return "empty"
    share = lambda test: sum(bool(test(v)) for v in real) / len(real)
    if share(as_date) >= 0.8:
        return "date"
    if share(lambda v: re.fullmatch(r"[^@\s]+@[^@\s]+\.\w+", v)) >= 0.8:
        return "email"
    unique = len(set(real)) / len(real)
    coded = share(lambda v: re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9/_.-]{3,}", v) and re.search(r"\d", v))
    zeros = share(lambda v: re.fullmatch(r"0\d+", v))
    if coded >= 0.8 and unique > 0.7 and (zeros > 0 or share(as_number) < 0.8 or share(lambda v: v.isdigit() and len(v) >= 6) > 0.8):
        return "id"
    if share(lambda v: as_number(v) is not None) >= 0.8:
        return "number"
    return "text"
