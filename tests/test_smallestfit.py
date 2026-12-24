import csv
import json

import pytest

from lanternkit.core import offline
from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import smallestfit as sf


def run(tmp_path, luck=1.0, **opts):
    files = sf.made_up(tmp_path / "in", 0, luck)
    return sf.SmallestFit().execute(files, tmp_path / "out", opts, Ctx()), files


def test_acceptance_router_against_fixed_models_on_held_out_prompts(tmp_path):
    offline.enable()  # it must work from the file alone
    try:
        result, _ = run(tmp_path)
    finally:
        offline.disable()
    table, n = result.data["table"], result.data["held_out"]
    mine, big, small = table["Router"], table["Always large-30b"], table["Always tiny-1b"]
    assert result.data["models"] == ["tiny-1b", "mid-7b", "large-30b"] and result.data["trained_on"] + n == 256
    assert mine["met"] / mine["sent"] > big["met"] / n > small["met"] / n, "the router is right more often on what it sends than any fixed model"
    assert mine["average_size"] < 0.7 * big["average_size"], "and it uses much smaller models on average"
    assert table["Perfect hindsight"]["met"] >= max(t["met"] for t in table.values())
    rows = list(csv.reader((tmp_path / "out" / "tradeoff.csv").open(encoding="utf-8-sig")))
    assert [row[0] for row in rows[1:]] == ["Router", "Always tiny-1b", "Always mid-7b", "Always large-30b", "Perfect hindsight"]


def test_acceptance_it_sends_nothing_when_no_model_meets_the_target(tmp_path):
    result, _ = run(tmp_path)
    mine = result.data["table"]["Router"]
    hopeless = result.data["table"]["Perfect hindsight"]["none_sent"]
    assert hopeless >= 10 and mine["rightly_none"] >= 0.9 * hopeless, "prompts no model can answer are sent nowhere"
    assert mine["rightly_none"] >= 0.6 * mine["none_sent"]
    routes = [route[1] for route in result.data["routes"]]
    assert "No model" not in routes and routes[-1] == "large-30b" and routes[0] != "large-30b"


def test_runs_where_nothing_is_good_enough(tmp_path):
    result, _ = run(tmp_path, 0.25)
    assert result.headline.startswith("No model here") and all(route[1] == "No model" for route in result.data["routes"])


def test_a_model_that_is_too_slow_is_never_chosen(tmp_path):
    result, _ = run(tmp_path, seconds=4)
    assert result.data["usable"] == [True, True, False] and "large-30b is too slow" in result.headline
    with (tmp_path / "out" / "held-out.csv").open(encoding="utf-8-sig") as handle:
        assert "large-30b" not in {row[1] for row in csv.reader(handle)}


def test_the_saved_router_has_no_prompts_in_it(tmp_path):
    _, files = run(tmp_path)
    saved = json.loads((tmp_path / "out" / "router.json").read_text())
    assert saved["models"] == ["tiny-1b", "mid-7b", "large-30b"] and len(saved["weights"]) == 3 and "review" not in json.dumps(saved)


def test_pass_and_fail_marks_and_milliseconds_are_read(tmp_path):
    rows = [["input", "model", "passed", "latency_ms"]] + [[f"question {n} about {'sums' if n % 2 else 'spelling'}", m, "pass" if (n % 2) == (m == "b") else "fail", 900 if m == "a" else 2500] for n in range(60) for m in "ab"]
    with (tmp_path / "r.csv").open("w", newline="") as handle:
        csv.writer(handle).writerows(rows)
    result = sf.SmallestFit().execute({"runs": [tmp_path / "r.csv"]}, tmp_path / "out", {}, Ctx())
    assert result.data["models"] == ["a", "b"] and any("no size column" in d for d in result.uncertain)
    assert result.data["table"]["Router"]["met"] == result.data["table"]["Router"]["sent"] > 0


def test_too_few_runs(tmp_path):
    (tmp_path / "r.csv").write_text("prompt,model,quality,seconds\nhi,a,1,1\nhi,b,1,1\n")
    with pytest.raises(UserError, match="at least 40"):
        sf.SmallestFit().execute({"runs": [tmp_path / "r.csv"]}, tmp_path / "out", {}, Ctx())
    (tmp_path / "bad.csv").write_text("a,b\n1,2\n")
    with pytest.raises(UserError, match="needs four columns"):
        sf.SmallestFit().execute({"runs": [tmp_path / "bad.csv"]}, tmp_path / "out", {}, Ctx())
