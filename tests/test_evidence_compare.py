import json

import pytest

from lanternkit import compare, evidence
from lanternkit.ai import providers
from lanternkit.core import offline
from lanternkit.core.tool import UserError
from lanternkit.tools import retrievallab


def docs(tmp_path):
    files, _ = retrievallab.made_up(tmp_path / "docs", 0, "A", "sample")
    (tmp_path / "docs" / "questions.csv").unlink()
    return tmp_path / "docs"


def test_search_cites_the_exact_line_and_declines_when_nothing_fits(tmp_path):
    store = evidence.Store(tmp_path / "index")
    counts = store.update([docs(tmp_path)])
    assert counts["added"] == 5 and counts["pieces_embedded"] > 20
    found = store.search("How often do I get a new laptop?")
    top = found["results"][0]
    assert found["answered"] and top["citation"] == "equipment.md, line 5" and "replaced every 3 years" in top["quote"]
    line = (tmp_path / "docs" / "equipment.md").read_text().splitlines()[4]
    assert top["quote"] in line, "the quote is word for word from the cited line"
    nothing = store.search("What is the capital of Mongolia?")
    assert not nothing["answered"] and "close enough" in nothing["why"]


def test_removing_a_source_removes_it_from_search(tmp_path):
    folder = docs(tmp_path)
    store = evidence.Store(tmp_path / "index")
    store.update([folder])
    assert store.search("minimum password length")["results"][0]["file"] == "security.md"
    (folder / "security.md").unlink()
    counts = evidence.Store(tmp_path / "index").update([folder])
    assert counts["removed"] == 1 and counts["pieces_embedded"] == 0
    again = evidence.Store(tmp_path / "index")
    assert all(r["file"] != "security.md" for r in again.search("minimum password length")["results"])
    assert not any("Passwords must be" in t for t in again.vectors.known), "its text and vectors are gone from the saved index too"
    assert "Passwords must be" not in (tmp_path / "index" / "index.json").read_text()


def test_only_changed_files_are_read_again(tmp_path):
    folder = docs(tmp_path)
    store = evidence.Store(tmp_path / "index")
    store.update([folder])
    assert store.update([folder]) == {"added": 0, "changed": 0, "removed": 0, "unchanged": 5, "pieces_embedded": 0}
    (folder / "leave.md").write_text((folder / "leave.md").read_text() + "\nStaff may buy up to 4 extra days of leave each year.\n")
    counts = store.update([folder])
    assert (counts["changed"], counts["unchanged"]) == (1, 4) and 1 <= counts["pieces_embedded"] <= 2
    assert any("buy up to 4 extra days" in r["quote"] and r["citation"].startswith("leave.md, line 1") for r in store.search("Can I purchase additional holiday?")["results"][:3])


def test_table_rows_are_cited_by_row(tmp_path):
    (tmp_path / "tickets.csv").write_text("Ticket,Problem,Fix\nT-1,Printer prints blank labels,Use the 203 dpi driver\nT-2,VPN drops hourly,Set the idle limit to 0\n")
    store = evidence.Store(tmp_path / "index")
    store.update([tmp_path / "tickets.csv"])
    assert store.search("labels come out empty")["results"][0]["citation"] == "tickets.csv, row 2"


CASES = [{"input": "2 + 2", "expected": "4"}, {"input": "3 + 3", "expected": "6"}]
PROMPTS = {"v1": "Add: {input}", "v2": "Add these and give only the number: {input}"}


def fake(provider, model, system, user, schema, meter):
    meter.before(provider in ("openai", "anthropic", "gemini"), system + user)
    total = sum(int(x) for x in user.split(":")[-1].split("+"))
    text = str(total) if "only the number" in user or model == "big" else f"The sum is {total + (total == 6)}"
    return providers.Reply(json.dumps({"answer": text}), provider, model, "local", 12, 3)


def test_comparison_counts_quality_time_tokens_and_differences(tmp_path):
    rows = compare.run(CASES, PROMPTS, ["ollama:small", "ollama:big"], call=fake)
    summary = compare.summarise(rows)
    by = {(t["model"], t["prompt"]): t for t in summary["table"]}
    assert by[("ollama:small", "v1")]["right"] == 1 and by[("ollama:small", "v2")]["right"] == 2 and by[("ollama:big", "v1")]["right"] == 2
    assert by[("ollama:small", "v1")]["tokens_in"] == 24 and by[("ollama:small", "v1")]["estimated_cost"].startswith("No API charge") and by[("ollama:small", "v1")]["p95_seconds"] is not None
    change = next(c for c in summary["changes"] if c["input"] == "3 + 3")
    assert change["difference"] == "[+6] [-The] [-sum] [-is] [-7]" and (change["was_right"], change["is_right"]) == (False, True)
    compare.write(tmp_path / "out", rows, summary, "test")
    assert (tmp_path / "out" / "runs.csv").read_text("utf-8-sig").splitlines()[0] == "prompt,model,quality,seconds,prompt_version"


def test_hosted_models_are_refused_before_any_request_unless_limits_allow(tmp_path):
    calls = []
    spy = lambda *a: calls.append(a) or fake(*a)
    with pytest.raises(UserError, match="spending limit for hosted models is zero"):
        compare.run(CASES, PROMPTS, ["openai:some-model"], call=spy)
    with pytest.raises(UserError, match="won't guess"):
        compare.run(CASES, PROMPTS, ["openai:some-model"], {"spend": 1.0}, call=spy)
    with pytest.raises(UserError, match="over your limit"):
        compare.run(CASES, PROMPTS, ["openai:some-model"], {"spend": 0.001, "price_in": 5.0, "price_out": 20.0, "retries": 1}, call=spy)
    with pytest.raises(UserError, match="up to 8 requests"):
        compare.run(CASES, PROMPTS, ["ollama:small", "ollama:big"], {"max_requests": 7}, call=spy)
    assert calls == [], "nothing was sent in any of these"


def test_a_failing_model_is_counted_and_a_time_limit_stops_the_rest(tmp_path):
    def broken(provider, model, *rest):
        if model == "flaky":
            raise ConnectionError("dropped")
        return fake(provider, model, *rest)
    rows = compare.run(CASES, {"v1": PROMPTS["v1"]}, ["ollama:flaky", "ollama:big"], {"retries": 1}, call=broken)
    by = {t["model"]: t for t in compare.summarise(rows)["table"]}
    assert by["ollama:flaky"]["failed"] == 2 and by["ollama:big"]["failed"] == 0
    late = compare.run(CASES, {"v1": PROMPTS["v1"]}, ["ollama:big"], {"minutes": 0}, call=fake)
    assert all("time limit" in row["error"] for row in late)


def test_the_recorded_sample_needs_no_model_and_no_network(tmp_path):
    offline.enable()
    try:
        rows = compare.read_recorded(compare.sample(tmp_path / "in"))
        summary = compare.summarise(rows)
    finally:
        offline.disable()
    by = {(t["model"], t["prompt"]): t["right"] for t in summary["table"]}
    assert by == {("ollama:pretend-small", "v1"): 5, ("ollama:pretend-small", "v2"): 7, ("ollama:pretend-large", "v1"): 8, ("ollama:pretend-large", "v2"): 8}
    assert len(summary["changes"]) == 4
