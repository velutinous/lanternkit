import pytest

from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import importdrift as dr


def run(tmp_path, seed, fault):
    files, want = dr.made_up(tmp_path / "in", seed, fault)
    return dr.ImportDrift().execute(files, tmp_path / "out", {}, Ctx()), want


def test_acceptance_units_changed_in_one_region_only(tmp_path):
    result, want = run(tmp_path, 1, "unit")
    (change,) = result.data["changes"]
    assert (change["column"], change["where"]) == want and change["what"] == "Unit change in one group"
    assert "about 1000 times" in change["detail"] and "grams for kilograms" in change["detail"]


def test_acceptance_ordinary_growth_is_not_flagged(tmp_path):
    result, _ = run(tmp_path, 2, "")
    assert result.data["changes"] == [] and result.headline.startswith("Nothing unusual")


@pytest.mark.parametrize("fault,what", [("new value", "New value"), ("gap", "More empty cells"), ("mix", "Mix changed"), ("column", "Column is missing")])
def test_other_faults(tmp_path, fault, what):
    result, want = run(tmp_path, 5, fault)
    assert (result.data["changes"][0]["what"], result.data["changes"][0]["column"]) == (what, want[0])


def test_a_relabelled_value_is_recognised(tmp_path):
    result, _ = run(tmp_path, 5, "new value")
    assert "looks like “Parcelo” written differently" in result.data["changes"][0]["detail"]


def test_too_little_data(tmp_path):
    for name in ("a.csv", "b.csv"):
        (tmp_path / name).write_text("x,y\n1,2\n3,4\n")
    with pytest.raises(UserError, match="enough data"):
        dr.ImportDrift().execute({"before": [tmp_path / "a.csv"], "after": [tmp_path / "b.csv"]}, tmp_path / "out", {}, Ctx())
