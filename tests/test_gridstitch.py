import csv
import json

import openpyxl
import pytest

from lanternkit.core import tables as t
from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import gridstitch as g


@pytest.fixture
def sample(tmp_path):
    tool = g.GridStitch()
    files = tool.fixture(tmp_path / "in")
    before = [files[k][0].read_bytes() for k in ("left", "right")]
    return tool, files, before, tool.execute(files, tmp_path / "out", {}, Ctx()), tmp_path / "out"


def rows(path):
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def test_acceptance_join(sample):
    _, files, before, result, out = sample
    joined = {r["Asset Tag"]: r for r in rows(out / "joined.csv") if r["Asset Tag"]}
    assert joined["LT-0101"]["S/N"] == joined["LT-0101"]["Device Serial Number"] == "00417263"
    assert joined["LT-0103"]["Contract"] == "W-90417"
    for tag in ("LT-0104", "LT-0108", "LT-0109"):  # look-alike letter, lost zeros, two contracts
        assert joined[tag]["Match"] == "Needs review" and joined[tag]["Contract"] == ""
    assert joined["LT-0110"]["Match"] == "Left only"
    sheet = openpyxl.load_workbook(out / "joined.xlsx").active
    assert sheet["C2"].value == "00417263" and sheet["C2"].number_format == "@"
    assert [files[k][0].read_bytes() for k in ("left", "right")] == before
    assert len(result.uncertain) >= 4


def test_undo_rebuilds_both_originals(sample):
    _, files, _, _, out = sample
    with (out / "joined.csv").open(newline="", encoding="utf-8-sig") as handle:
        grid = list(csv.reader(handle))
    log = json.loads((out / "undo-log.json").read_text())["steps"]
    assert any(s["step"] == "clean" and s["before"] == "Jo Lindqvist " for s in log)
    for restored, key in zip(g.undo(grid, log), ("left", "right")):
        original = t.read(files[key][0])
        assert restored == [original.header, *original.rows]
    grid[1][2] = "tampered"
    assert g.undo(grid, log)[0] != [t.read(files["left"][0]).header, *t.read(files["left"][0]).rows]


def test_decisions(sample):
    tool, _, _, result, out = sample
    two = [p["id"] for p in result.data["pairs"] if p["a"][0] == "LT-0109"]
    with pytest.raises(UserError, match="only be joined once"):
        tool.act(out, "decide", {"choices": {i: "confirmed" for i in two}}, Ctx())
    done = tool.act(out, "decide", {"choices": {two[1]: "confirmed"}}, Ctx())
    row = next(r for r in rows(out / "joined.csv") if r["Asset Tag"] == "LT-0109")
    assert row["Match"] == "Confirmed by you" and row["Contract"] in ("W-95011", "W-97755")
    assert done.data["undo_proven"]


def test_reader_edges(tmp_path):
    (tmp_path / "semi.csv").write_bytes("Name;Code\nZoë;007\n".encode("cp1252"))
    assert t.read(tmp_path / "semi.csv").rows == [["Zoë", "007"]]
    (tmp_path / "empty.csv").write_text("a,b\n")
    with pytest.raises(UserError, match="no data"):
        t.read(tmp_path / "empty.csv")
    (tmp_path / "bad.xlsx").write_bytes(b"nope")
    with pytest.raises(UserError, match="Couldn't open"):
        t.read(tmp_path / "bad.xlsx")


def test_ambiguous_dates_are_left_alone():
    assert t.day_first(["03/04/2026", "05/06/2026"]) is None
    assert t.day_first(["03/04/2026", "25/06/2026"]) is True
    assert t.as_date("31/02/2026") is None


def test_formula_text_stays_inert(tmp_path):
    g.write_xlsx(tmp_path / "x.xlsx", [["Match", "a"], ["Matched", "=1+1"]])
    assert openpyxl.load_workbook(tmp_path / "x.xlsx").active["B2"].data_type == "s"
