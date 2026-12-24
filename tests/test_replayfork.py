import json

import pytest

from lanternkit.core import offline
from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import replayfork as rf


def run(tmp_path, seed, fault, **opts):
    files, want = rf.made_up(tmp_path / "in", seed, fault)
    return rf.ReplayFork().execute(files, tmp_path / "out", opts, Ctx()), want, files


def test_acceptance_first_divergence_has_evidence_and_the_duplicate_write_is_found(tmp_path):
    result, want, _ = run(tmp_path, 0, "repeat")
    fork = result.data["fork"]
    assert fork["second_step"] == want["step"] == 4 and fork["kind"] == "answer" and "timeout" in fork["evidence"][0]
    (twice,) = result.data["repeated_writes"]
    assert (twice["run"], twice["first_step"], twice["step"], twice["tool"], twice["after_error"]) == ("second", 4, 5, "refunds.issue", True)
    kinds = [row["kind"] for row in result.data["rows"]]
    assert kinds[:3] == ["same", "reworded", "moved"], "a renamed tool, a reworded search and a swapped order are the same intent"
    assert kinds[5] == "same", "each run's own refund number is not a difference"


def test_acceptance_nothing_is_executed_and_the_replay_stops_before_the_repeat(tmp_path):
    offline.enable()
    try:
        result, _, _ = run(tmp_path, 0, "repeat")
    finally:
        offline.disable()
    played = result.data["replay"]
    assert "Stopped before step 5" in played["stopped"] and [s["step"] for s in played["steps"]] == [1, 2, 3, 4]
    assert [w["tool"] for w in played["would_write"]] == ["refunds.issue"], "the ledger lists the write once, and it was never sent"


def test_runs_that_only_look_different_are_the_same(tmp_path):
    result, _, _ = run(tmp_path, 0, "", stop="Never")
    assert result.data["fork"] is None and result.data["repeated_writes"] == [] and result.headline.startswith("No meaningful difference")
    assert result.data["replay"]["answered"] == 6


@pytest.mark.parametrize("fault,kind", [("amount", "details"), ("skipped", "only"), ("other", "other"), ("extra", "only"), ("answer", "answer")])
def test_other_differences(tmp_path, fault, kind):
    result, want, _ = run(tmp_path, 1, fault)
    fork = result.data["fork"]
    assert fork["kind"] == kind and (fork["second_step"] or -fork["first_step"]) == want["step"]


def test_the_same_idempotency_key_is_reported_as_safe(tmp_path):
    lines = [{"tool": "payments.create", "args": {"amount": 5, "idempotency_key": "k1"}, "result": {"error": "timeout"}}, {"tool": "payments.create", "args": {"amount": 5, "idempotency_key": "k1"}, "result": {"status": "ok"}}]
    for name in ("a.jsonl", "b.jsonl"):
        (tmp_path / name).write_text("\n".join(json.dumps(x) for x in lines))
    result = rf.ReplayFork().execute({"first": [tmp_path / "a.jsonl"], "second": [tmp_path / "b.jsonl"]}, tmp_path / "out", {}, Ctx())
    assert all(d["same_key"] for d in result.data["repeated_writes"]) and "made" not in result.headline and "same idempotency key" in " ".join(result.uncertain)


def test_private_details_are_masked_in_every_export(tmp_path):
    run(tmp_path, 0, "repeat")
    for path in (tmp_path / "out").iterdir():
        assert "dana.okafor@example.test" not in path.read_text("utf-8"), path.name


def test_the_saved_check_fails_on_the_faulty_run_and_passes_on_a_good_one(tmp_path):
    _, _, files = run(tmp_path, 0, "repeat")
    expected = tmp_path / "out" / "expectations.json"
    assert any("repeats the write" in p for p in rf.check(expected, files["second"][0]))
    good, _ = rf.made_up(tmp_path / "good", 0, "")
    assert rf.check(expected, good["second"][0]) == []
    worse, _ = rf.made_up(tmp_path / "worse", 0, "amount")
    assert any("amount should be 42.5 and is 425" in p for p in rf.check(expected, worse["second"][0]))


def test_openai_style_items_are_read(tmp_path):
    (tmp_path / "t.json").write_text(json.dumps([{"type": "function_call", "call_id": "c1", "name": "orders.lookup", "arguments": "{\"order_id\": \"A-1\"}"},
                                                 {"type": "function_call_output", "call_id": "c1", "output": "{\"status\": \"ok\"}"}]))
    (call,) = rf.read(tmp_path / "t.json")
    assert (call.tool, call.args, call.result, call.write) == ("orders.lookup", {"order_id": "A-1"}, {"status": "ok"}, False)


def test_a_file_that_is_not_a_trace(tmp_path):
    (tmp_path / "a.jsonl").write_text("hello\n")
    (tmp_path / "b.jsonl").write_text("{}\n")
    with pytest.raises(UserError, match="Line 1"):
        rf.read(tmp_path / "a.jsonl")
    with pytest.raises(UserError, match="no recorded tool calls"):
        rf.read(tmp_path / "b.jsonl")
