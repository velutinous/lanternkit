import pytest

from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import casecompass as cc


def test_acceptance_verified_match_beats_a_closer_incompatible_one(tmp_path):
    tool = cc.CaseCompass()
    result = tool.execute(tool.fixture(tmp_path / "in"), tmp_path / "out", {}, Ctx())
    found = {m["ticket"]: m for m in result.data["matches"]}
    assert result.headline == "Try the fix from T-104."
    assert found["T-103"]["closeness"] > found["T-104"]["closeness"]  # it sounds closer, but it's for a Mac
    assert not found["T-103"]["suitable"] and found["T-103"]["platform"] == "different"
    assert not found["T-105"]["suitable"] and found["T-105"]["outcome"] == "failed"


def test_acceptance_abstains_on_an_unseen_issue(tmp_path):
    tool = cc.CaseCompass()
    result = tool.execute(tool.load_case(tmp_path / "in", "tricky"), tmp_path / "out", {}, Ctx())
    assert result.headline.startswith("No solved ticket") and result.data["matches"] == []


@pytest.mark.parametrize("want,have,answer", [("Windows 11", "windows 11", "same"), ("Windows 11", "Windows 10", "near"), ("Mac OS 14", "macOS 14.1", "same"), ("Linux", "Windows 11", "different"), ("", "Windows", "unknown"), ("Linux", "All", "same")])
def test_platforms(want, have, answer):
    assert cc._platform(want, have) == answer


def test_versions():
    assert [cc._version(*p) for p in (("4.2.1", "4.2"), ("4.2", "4.9"), ("4.2", "5.2"), ("", "4"))] == ["same", "near", "different", "unknown"]


def test_a_failed_outcome_is_never_read_as_success(tmp_path):
    (tmp_path / "t.csv").write_text("title,fix,status\na b,x,Not resolved\nc d,y,Resolved\ne f,z,\n")
    assert [t.outcome for t in cc.read_tickets(tmp_path / "t.csv")] == ["failed", "verified", "unknown"]


def test_personal_details_and_missing_columns(tmp_path):
    (tmp_path / "p.txt").write_text("The printer is jammed again")
    (tmp_path / "t.csv").write_text("title,fix\nPrinter jammed,Email kim.example@example.com about the tray\nScreen dark,Turn it on\n")
    result = cc.CaseCompass().execute({"problem": [tmp_path / "p.txt"], "tickets": [tmp_path / "t.csv"]}, tmp_path / "out", {}, Ctx())
    assert "personal details" in result.uncertain[0] and "kim.example" not in " ".join(result.uncertain)
    (tmp_path / "bad.csv").write_text("a,b\n1,2\n")
    with pytest.raises(UserError, match="needs a column"):
        cc.read_tickets(tmp_path / "bad.csv")
