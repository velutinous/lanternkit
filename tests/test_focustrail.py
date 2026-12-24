import json
import os
import subprocess
import sys

import pytest

from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import focustrail as ft
from lanternkit.tools.focustrail_pages import booking
from lanternkit.tools.focustrail_record import here, record, spell

CHROMIUM = "/opt/pw-browsers/chromium"


def run(tmp_path, key):
    tool = ft.FocusTrail()
    return tool.execute(tool.load_case(tmp_path / "in", key), tmp_path / "out", {}, Ctx())


def test_acceptance_trap_and_lost_focus_with_steps(tmp_path):
    result = run(tmp_path, "sample")
    found = {f["kind"]: f for f in result.data["findings"]}
    assert set(found) == {"trap", "lost"}
    assert found["lost"]["keys"] == ["Tab"] * 4 + ["Enter"] and found["lost"]["controls"] == ["button “Add guest”"]
    assert "Send booking" in found["trap"]["what"] and len(found["trap"]["controls"]) == 3
    page = (tmp_path / "out" / "report.html").read_text()
    assert "Press Tab 4 times, then Enter." in page and "isn't an accessibility certificate" in page.replace("&#x27;", "'")
    assert any("didn't try Escape" in d for d in result.uncertain)


def test_a_dialog_that_holds_focus_is_right_and_a_clean_walk_claims_little(tmp_path):
    result = run(tmp_path, "tricky")
    assert result.data["findings"] == [] and "doesn't mean the page is accessible" in (tmp_path / "out" / "findings.md").read_text()


def test_quiet_problems(tmp_path):
    assert [f["kind"] for f in run(tmp_path, "other").data["findings"]] == ["ring", "name", "mouse"]


def test_the_replay_fails_on_the_faulty_page_and_passes_on_the_fixed_one(tmp_path):
    pytest.importorskip("playwright.sync_api")
    run(tmp_path, "sample")
    for faults, code in (({"trap", "lost"}, 1), (set(), 0)):
        (tmp_path / "page.html").write_text(booking(faults))
        env = {**os.environ, "PAGE": str(tmp_path / "page.html"), **({"CHROMIUM": CHROMIUM} if os.path.exists(CHROMIUM) else {})}
        got = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path / "out" / "test_focus.py")], env=env, capture_output=True, text=True, timeout=90)
        assert got.returncode == code, got.stdout
        assert ("2 failed" if code else "2 passed") in got.stdout


def test_a_fresh_recording_matches_the_shipped_one(tmp_path):
    pytest.importorskip("playwright.sync_api")
    (tmp_path / "page.html").write_text(booking({"trap", "lost"}))
    walk = record(str(tmp_path / "page.html"), spell("Tab*4 Enter Tab*8"), tmp_path / "walk")
    found, _ = ft.examine(ft.load(walk, sorted((tmp_path / "walk").glob("*.png"))))
    assert {f["kind"] for f in found} == {"trap", "lost"}


def test_the_recorder_stays_on_this_computer():
    assert here("http://localhost:3000/x") and here("file:///tmp/a.html")
    assert not here("https://example.com") and not here("http://localhost.example.com") and not here("ftp://localhost/x")
    with pytest.raises(SystemExit):
        spell("Tab Control+W")


def test_bad_walks_are_refused(tmp_path):
    (tmp_path / "walk.json").write_text('{"steps": []}')
    with pytest.raises(UserError, match="isn't a FocusTrail walk"):
        ft.load(tmp_path / "walk.json", [])
    good = json.loads((ft.ASSETS / "faulty" / "walk.json").read_text())
    good["steps"][0]["screenshot"] = "../../secret.png"
    (tmp_path / "walk.json").write_text(json.dumps(good))
    with pytest.raises(UserError, match="Missing"):
        ft.load(tmp_path / "walk.json", list((ft.ASSETS / "faulty").glob("*.png")))
