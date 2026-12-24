import re

import cv2
import numpy as np
import pytest

from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import chartnarrator as cn


def run(tmp_path, key):
    tool = cn.ChartNarrator()
    return tool.execute(tool.load_case(tmp_path / "in", key), tmp_path / "out", {}, Ctx())


def test_trend_range_and_exception_all_come_from_cells(tmp_path):
    result = run(tmp_path, "sample")
    text = " ".join(result.data["description"])
    assert "Printed books falls from 410 in Jan to 240 in Oct" in text and "Jul stands out: 410 is above" in text
    assert {c["number"]: c["cells"] for c in result.data["numbers"]}["240"] == ["B11"]
    said = set(re.findall(r"\d[\d,.]*\d|\d", text))
    assert said == {c["number"] for c in result.data["numbers"]}  # no number without a source


def test_acceptance_swapped_legend(tmp_path):
    result = run(tmp_path, "swapped")
    assert "looks swapped" in result.headline and "“Printed books” follows the numbers for “Audiobooks”" in result.uncertain[0]


def test_acceptance_no_exact_values_from_a_picture_alone(tmp_path):
    result = run(tmp_path, "tricky")
    text = result.data["alt"] + " ".join(result.data["description"])
    assert not re.search(r"\d", text) and result.data["numbers"] == []
    assert "Printed books ends lower than it starts." in text and "Audiobooks ends higher" in text


def test_a_table_alone_is_enough(tmp_path):
    (tmp_path / "t.csv").write_text("Year,Trees\n2020,5\n2021,\n2022,5\n2023,5\n")
    result = cn.ChartNarrator().execute({"table": [tmp_path / "t.csv"]}, tmp_path / "out", {}, Ctx())
    assert result.data["description"] == ["Trees stays at 5 throughout."]


def test_bars_are_told_apart_from_lines():
    seen = cn.look(cv2.cvtColor(np.asarray(cn.draw(*cn.LOANS, bars=True)), cv2.COLOR_RGB2BGR), cn.LOANS[0][1:])
    assert seen.bars and seen.ticks[0][0] in (0.0, 500.0, 400.0) and len(seen.legend) == 2


def test_nothing_to_describe(tmp_path):
    with pytest.raises(UserError, match="Add a table"):
        cn.ChartNarrator().execute({}, tmp_path / "out", {}, Ctx())
    (tmp_path / "t.csv").write_text("a,b\nx,y\nz,w\n")
    with pytest.raises(UserError, match="column of numbers"):
        cn.read_table(tmp_path / "t.csv")
