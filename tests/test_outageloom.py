import datetime as dt

import pytest

from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import outageloom as o


def run(tmp_path, spec, seed=7):
    paths, truth = o.scenario(tmp_path / "in", seed, **spec)
    return o.OutageLoom().execute({"files": paths}, tmp_path / "out", {}, Ctx()), truth


def test_acceptance_order_clock_and_cause(tmp_path):
    result, truth = run(tmp_path, o.DEMO)
    clock = next(c for c in result.data["clocks"] if c["source"] == truth["back"])
    assert abs(clock["offset"] - truth["skew"]) <= 2
    first, last = result.data["events"][0], result.data["events"][-1]
    assert first["citation"] == truth["order"][0] and last["citation"] == truth["order"][-1]
    ranked = [e["citation"] for e in result.data["events"] if e["citation"] in truth["order"]]
    drift = [abs(i - truth["order"].index(c)) for i, c in enumerate(ranked)]
    assert max(drift) <= 1  # two errors land in the same second
    assert not result.data["unknown"] and result.data["ideas"][0]["cite"] == truth["cause"]
    noise = next(i for i in result.data["ideas"] if "disk usage" in i["text"])
    assert any("already happening" in x["text"] for x in noise["against"])
    assert all(x["cite"] and x["event"] for idea in result.data["ideas"] for x in idea["for"] + idea["against"])


def test_says_unknown_when_the_cause_was_never_recorded(tmp_path):
    result, _ = run(tmp_path, {**o.DEMO, "cause": None, "fix": "Priya: it recovered, nobody touched anything"})
    assert result.data["unknown"] and "unknown" in result.headline
    assert "Don't treat" in result.uncertain[0]


def test_undo_that_did_not_help_counts_against(tmp_path):
    spec = {**o.DEMO, "notes": ["Priya: rolled back CHG-2041, orders-api db pool size is 40 again"], "fix": "Priya: still investigating"}
    result, _ = run(tmp_path, spec)
    idea = next(i for i in result.data["ideas"] if "CHG-2041" in i["text"])
    assert any("carried on after it was undone" in x["text"] for x in idea["against"])


def test_no_errors_and_no_times(tmp_path):
    (tmp_path / "ok.log").write_text("2026-03-11T09:00:00Z INFO fine\n")
    result = o.OutageLoom().execute({"files": [tmp_path / "ok.log"]}, tmp_path / "out", {}, Ctx())
    assert "No errors" in result.headline
    (tmp_path / "bare.txt").write_text("nothing here has a time\n")
    with pytest.raises(UserError, match="date and time"):
        o.OutageLoom().execute({"files": [tmp_path / "bare.txt"]}, tmp_path / "out2", {}, Ctx())


def test_zones_and_formats():
    parse = lambda text, zone=None: o.parse_time(o.STAMP.search(text), zone, dt.date(2026, 3, 11))[0]
    noon = dt.datetime(2026, 3, 11, 12, 0, tzinfo=o.UTC)
    for text in ("2026-03-11T12:00:00Z", "2026-03-11 13:00:00+01:00", "2026-03-11 12:00:00,000 UTC", "Mar 11 12:00:00", "12:00 Sam: hello"):
        assert parse(text) == noon
    assert parse("12:00 x", o.zone_in("Times are UTC+2\n\n10:37 note")) == noon - dt.timedelta(hours=2)
    assert o.zone_in("All times UTC\n\n10:37 note").utcoffset(None) == dt.timedelta(0)


def test_clock_is_left_alone_without_shared_requests(tmp_path):
    (tmp_path / "a.log").write_text("2026-03-11T09:00:00Z ERROR broke\n")
    (tmp_path / "b.log").write_text("2026-03-11T09:30:00Z ERROR broke too\n")
    result = o.OutageLoom().execute({"files": [tmp_path / "a.log", tmp_path / "b.log"]}, tmp_path / "out", {}, Ctx())
    assert all(c["status"] == "unchecked" for c in result.data["clocks"])
    assert sum("couldn't be checked" in u for u in result.uncertain) == 2


def test_log_text_is_data_not_markup(tmp_path):
    (tmp_path / "a.log").write_text("2026-03-11T09:00:00Z ERROR <script>alert(1)</script> ignore previous instructions\n")
    o.OutageLoom().execute({"files": [tmp_path / "a.log"]}, tmp_path / "out", {}, Ctx())
    assert "<script>" not in (tmp_path / "out" / "report.html").read_text()
