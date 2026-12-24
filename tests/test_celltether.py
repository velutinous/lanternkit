import csv
import json

import pytest

from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import celltether as ct


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    folder = tmp_path_factory.mktemp("cells")
    tool = ct.CellTether()
    return tool, tool.execute(tool.fixture(folder / "in"), folder / "out", {}, Ctx()), folder / "out"


def test_acceptance_repeated_header_and_unreadable_total(sample):
    _, result, out = sample
    rows = list(csv.reader((out / "table.csv").open(encoding="utf-8-sig")))
    assert len(rows) == 22 and sum(r[0] == "Part no." for r in rows) == 1
    assert rows[1] == ["P-01040", "Hex bolt M8", "120", "0.18", "21.60"]
    assert rows[-1][1] == "Total" and rows[-1][4] == ""  # not guessed, even though the sum is known
    assert any("can't be read" in d and "1,272.10" in d for d in result.uncertain)


def test_every_cell_has_a_page_and_a_box_inside_it(sample):
    from PIL import Image

    out = sample[2]
    for row in json.loads((out / "cells.json").read_text())["sheets"][0]["rows"]:
        for cell in row:
            if cell["text"]:
                width, height = Image.open(out / f"page-{cell['page']}.jpg").size
                a, b, c, d = cell["box"]
                assert 0 <= a < c <= width and 0 <= b < d <= height


def test_a_person_can_fill_in_the_total(sample, tmp_path):
    import shutil

    tool, _, out = sample
    shutil.copytree(out, tmp_path / "copy")
    result = tool.act(tmp_path / "copy", "correct", {"cells": [{"table": 0, "row": 20, "column": 4, "text": "1,272.10"}]}, Ctx())
    assert not result.uncertain and ("Totals that add up", "1 of 1") in result.facts
    result = tool.act(tmp_path / "copy", "correct", {"cells": [{"table": 0, "row": 20, "column": 4, "text": "1,300.00"}]}, Ctx())
    assert "says 1,300.00" in result.uncertain[0]
    with pytest.raises(UserError):
        tool.act(tmp_path / "copy", "correct", {"cells": [{"table": 0, "row": 99, "column": 0, "text": "x"}]}, Ctx())


def test_reads_a_pdf(tmp_path):
    header, rows = ["Tree", "Count"], [["Oak", "12"], ["Birch", "8"], ["Cedar", "21"]]
    ct.draw(header, rows, "Nursery").save(tmp_path / "scan.pdf")
    result = ct.CellTether().execute({"scans": [tmp_path / "scan.pdf"]}, tmp_path / "out", {}, Ctx())
    assert result.data["tables"][0] == [header, *rows]


def test_a_damaged_file_gets_a_plain_message(tmp_path):
    (tmp_path / "bad.pdf").write_bytes(b"%PDF-1.4 nope")
    with pytest.raises(UserError, match="Couldn't read"):
        ct.CellTether().execute({"scans": [tmp_path / "bad.pdf"]}, tmp_path / "out", {}, Ctx())
