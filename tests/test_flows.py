import json
import re

import pytest

from lanternkit import flows
from lanternkit.core.tool import UserError


def test_support_recipe_pauses_for_a_person_then_exports_a_cited_draft(tmp_path):
    seen = flows.start("support", tmp_path / "run")
    assert seen["state"] == "waiting for a person" and seen["export"] is None and not (tmp_path / "run" / "export").exists()
    states = {s["step"]: s["state"] for s in seen["steps"]}
    assert list(states.values()) == ["done", "done", "done", "done", "asking", "waiting"]
    redacted = (tmp_path / "run" / "steps" / "redact" / "new-ticket.txt").read_text()
    assert "dana.whitfield@example.test" not in redacted and "7946" not in redacted and "[email address]" in redacted
    original = next((tmp_path / "run" / "inputs" / "ticket").iterdir()).read_text()
    assert "dana.whitfield@example.test" in original, "the copy of the original is kept as it was"
    draft = (tmp_path / "run" / "steps" / "draft" / "draft.md").read_text()
    assert "Whitfield" not in draft and "T-190" in draft and "not a proven cause" in draft
    events = {e["event"] for e in json.loads((tmp_path / "run" / "steps" / "timeline" / "result.json").read_text())["data"]["events"]}
    cited = json.loads((tmp_path / "run" / "steps" / "draft" / "citations.json").read_text())
    assert cited and all(c in events or c.startswith("T-") for c in cited), "every citation is a real event or ticket"
    assert set(re.findall(r"EV-[0-9a-f]+", draft)) <= events
    done = flows.resume(tmp_path / "run", approve=True, who="tester")
    assert done["state"] == "finished" and sorted(p.name for p in (tmp_path / "run" / "export").iterdir()) == ["draft.md", "incident.md", "suggested-fixes.md"]


def test_resume_without_a_yes_stays_paused(tmp_path):
    flows.start("support", tmp_path / "run")
    again = flows.resume(tmp_path / "run")
    assert again["state"] == "waiting for a person" and not (tmp_path / "run" / "export").exists()


def test_a_crash_right_after_exporting_does_not_export_twice(tmp_path):
    flows.start("support", tmp_path / "run")
    flow = flows.Flow(tmp_path / "run")
    with pytest.raises(flows.Stop):
        flow.run(approve=True, crash_after="export")  # files are out, the checkpoint is not
    export = tmp_path / "run" / "export"
    first = {p.name: (p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_ino) for p in export.iterdir()}
    assert flows.Flow(tmp_path / "run").state["exports"] == {}
    done = flows.resume(tmp_path / "run")
    assert done["state"] == "finished", "the approval was saved before the crash, so no second yes is needed"
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_ino) for p in export.iterdir()} == first, "the same files, untouched"
    record = flows.Flow(tmp_path / "run").state
    assert record["exports"]["export"]["times_written"] == 1 and "already exported" in record["steps"]["export"]["note"]
    assert flows.resume(tmp_path / "run")["state"] == "finished" and len(list(export.iterdir())) == 3


def test_finished_steps_are_not_run_again_after_a_failure(tmp_path):
    flows.start("support", tmp_path / "run")
    flow = flows.Flow(tmp_path / "run")
    stamp = (tmp_path / "run" / "steps" / "similar" / "matches.json").stat().st_mtime_ns
    real = flows.WORK["draft"]
    flow.state["steps"]["draft"]["state"] = "waiting"
    flows.WORK["draft"] = lambda *a: (_ for _ in ()).throw(UserError("The draft step broke."))
    try:
        failed = flow.run()
    finally:
        flows.WORK["draft"] = real
    assert failed["state"] == "failed" and "The draft step broke." in json.dumps(failed)
    after = flows.resume(tmp_path / "run")
    assert after["state"] == "waiting for a person"
    assert (tmp_path / "run" / "steps" / "similar" / "matches.json").stat().st_mtime_ns == stamp, "the search was not repeated"


def test_scans_recipe_end_to_end(tmp_path):
    seen = flows.start("scans", tmp_path / "run")
    assert seen["state"] == "waiting for a person", seen
    done = flows.resume(tmp_path / "run", approve=True)
    assert done["state"] == "finished"
    table = (tmp_path / "run" / "export" / "this-order.csv").read_text().splitlines()
    assert table[0] == "Part no.,Item,Qty,Unit price,Amount,Part number,Supplier,List price" and len(table) >= 15
    assert (tmp_path / "run" / "export" / "undo-log.json").exists()


def test_recipes_are_checked_before_anything_runs(tmp_path):
    for recipe in flows.RECIPES.values():
        recipe.check()
    bad = flows.Recipe("x", "x", "x", {"a": "text"}, [flows.Step("out", "Export", "export", takes={"files": ["nowhere:file.txt"]})])
    with pytest.raises(UserError, match="nothing before it provides"):
        bad.check()
    risky = flows.Recipe("x", "x", "x", {"a": "text"}, [flows.Step("out", "Export", "export", takes={"files": ["input:a"]}, retries=2)])
    with pytest.raises(UserError, match="can't be retried"):
        risky.check()
    with pytest.raises(UserError, match="no workflow called"):
        flows.start("nope", tmp_path / "run")
