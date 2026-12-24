import pytest

from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import manualdiff as md


def compare(tmp_path, old, new):
    (tmp_path / "a.txt").write_text(old)
    (tmp_path / "b.txt").write_text(new)
    return md.ManualDiff().execute({"old": [tmp_path / "a.txt"], "new": [tmp_path / "b.txt"]}, tmp_path / "out", {}, Ctx())


def test_acceptance_one_measurement_and_no_page_noise(tmp_path):
    tool = md.ManualDiff()
    result = tool.execute(tool.fixture(tmp_path / "in"), tmp_path / "out", {}, Ctx())
    matters = [c for c in result.data["changes"] if c["what"] not in ("moved", "renumbered", "wording")]
    assert [(c["what"], c["why"], c["old_page"], c["new_page"]) for c in matters] == [("measurement", "25 Nm became 35 Nm", 1, 2)]
    page = (tmp_path / "out" / "report.html").read_text()
    assert 'href="#old1"' in page and 'id="old1"' in page and 'href="#new2"' in page and 'id="new2"' in page


@pytest.mark.parametrize("old,new,what", [
    ("Turn the valve clockwise to close it.", "Turn the valve counterclockwise to close it.", "instruction"),
    ("Do not oil the bearing at any time.", "Oil the bearing at any time.", "instruction"),
    ("Leave 1,200 mm of space behind it.", "Leave 1200 mm of space behind it.", None),
    ("Leave 3 cm of space behind the pump.", "Leave 3 mm of space behind the pump.", "measurement"),
])
def test_small_changes_that_matter(tmp_path, old, new, what):
    found = [c["what"] for c in compare(tmp_path, f"## Use\n\n{old}\n", f"## Use\n\n{new}\n").data["changes"]]
    assert found == ([what] if what else [])


def test_a_step_split_across_pages_is_one_step(tmp_path):
    old = "[page 1]\n1. Tighten the long bolt on the\n[page 2]\nleft side to 20 Nm.\n"
    assert not [c for c in compare(tmp_path, old, "[page 1]\n1. Tighten the long bolt on the left side to 20 Nm.\n").data["changes"] if c["what"] != "moved"]


def test_unreadable_text_is_refused(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"\xff\xfe\x00bad")
    (tmp_path / "b.txt").write_text("x")
    with pytest.raises(UserError, match="plain text"):
        md.ManualDiff().execute({"old": [tmp_path / "a.txt"], "new": [tmp_path / "b.txt"]}, tmp_path / "out", {}, Ctx())
