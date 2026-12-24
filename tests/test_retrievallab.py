import csv

import pytest

from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import retrievallab as rl


def run(tmp_path, kind="sample", group="A", seed=0):
    files, want = rl.made_up(tmp_path / "in", seed, group, kind)
    return rl.RetrievalLab().execute(files, tmp_path / "out", {}, Ctx()), want, files


def test_acceptance_three_causes_are_told_apart(tmp_path):
    result, want, _ = run(tmp_path)
    got = {q["question"]: q["kind"] for q in result.data["questions"]}
    assert got == want and sorted(k for k in got.values() if k != "Fine") == ["Missing source", "Poor retrieval", "Unsupported answer"]
    why = {q["kind"]: q["why"] for q in result.data["questions"]}
    assert "parental.md" in why["Missing source"] and "no way of searching" in why["Missing source"]
    assert "expenses.md, line 9" in why["Poor retrieval"] and "setups tried here find it" in why["Poor retrieval"]
    assert "says 14" in why["Unsupported answer"] and "says 12" in why["Unsupported answer"]


def test_acceptance_every_setup_reports_recall_citations_time_and_declining(tmp_path):
    result, _, _ = run(tmp_path)
    setups = result.data["setups"]
    assert len(setups) == 12 and {s["setup"] for s in setups} == {f"{p}, {s.lower()}" for p in rl.PIECES for s in rl.SEARCHES}
    for s in setups:
        assert 0 <= s["recall_at_1"] <= s["recall_at_3"] <= s["recall_at_5"] <= 1 and 0 <= s["citation_accuracy"] <= 1
        assert s["ms_per_question"] >= 0 and s["answerable"] == 15 and s["unanswerable"] == 1 and 0 <= s["declined_rightly"] <= 1
    by_name = {s["setup"]: s for s in setups}
    assert by_name["One piece per paragraph, meaning"]["recall_at_3"] > by_name["One piece per paragraph, keywords"]["recall_at_3"], "the questions are worded differently from the pages"
    with (tmp_path / "out" / "setups.csv").open(encoding="utf-8-sig") as handle:
        assert len(list(csv.reader(handle))) == 13


def test_an_answer_with_no_source_is_called_out_even_when_it_cites_a_real_page(tmp_path):
    result, _, _ = run(tmp_path, "tricky")
    (bad,) = [q for q in result.data["questions"] if q["kind"] != "Fine"]
    assert bad["kind"] == "Missing source" and "answered anyway, citing leave.md" in bad["why"]


def test_held_out_topics(tmp_path):
    result, want, _ = run(tmp_path, "mixed", "B", 12)
    assert {q["question"]: q["kind"] for q in result.data["questions"]} == want


def test_without_system_answers_it_still_compares_setups(tmp_path):
    _, _, files = run(tmp_path)
    rows = list(csv.reader(files["questions"][0].open(encoding="utf-8")))
    with (tmp_path / "plain.csv").open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows([row[:3] for row in rows])
    result = rl.RetrievalLab().execute({"documents": files["documents"], "questions": [tmp_path / "plain.csv"]}, tmp_path / "out2", {}, Ctx())
    assert result.headline.startswith("1 of 16 expected answers aren't in the documents") and len(result.data["setups"]) == 12


def test_pieces_keep_their_line_numbers(tmp_path):
    text = "# Title\n\nFirst paragraph\nruns on.\n\nSecond one."
    assert [(p.start, p.end, p.text) for p in rl.paragraphs("a.md", text)] == [(3, 4, "First paragraph runs on."), (6, 6, "Second one.")]
    cut = rl.windows("a.md", text, 3, 2)
    assert (cut[0].start, cut[0].end, cut[0].text) == (3, 4, "First paragraph runs") and cut[-1].end == 6


def test_a_sheet_without_the_needed_columns(tmp_path):
    _, _, files = run(tmp_path)
    (tmp_path / "bad.csv").write_text("q,a\nx,y\n")
    with pytest.raises(UserError, match="needs a “question” column"):
        rl.RetrievalLab().execute({"documents": files["documents"], "questions": [tmp_path / "bad.csv"]}, tmp_path / "o", {}, Ctx())
