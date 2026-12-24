import json
import os
import subprocess
import sys

import pytest

from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import reprocut as rc


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    folder = tmp_path_factory.mktemp("repro")
    tool = rc.ReproCut()
    files = tool.fixture(folder / "in")
    return tool, tool.execute(files, folder / "out", tool.sample_options, Ctx()), folder


def replay(test, page, url=None):
    pytest.importorskip("playwright")
    env = {**os.environ, "REPRO_URL": url or page.as_uri()}
    if os.path.exists("/opt/pw-browsers/chromium"):
        env["CHROMIUM_PATH"] = "/opt/pw-browsers/chromium"
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(test)], env=env, capture_output=True, text=True, timeout=90)


def test_acceptance_test_fails_on_the_bug_and_passes_on_the_fix(sample):
    _, result, folder = sample
    kept = [(s["action"], s["name"], s["value"]) for s in result.data["steps"] if s["keep"]]
    assert kept == [("fill", "Number of kits", "3"), ("check", "Express delivery", ""), ("click", "Add to basket", "")]
    assert result.data["seen"] == "Total: 14.00"
    buggy = replay(folder / "out" / "test_repro.py", folder / "in" / "order-buggy.html")
    assert buggy.returncode == 1 and "Total: 32.00" in buggy.stdout and "to_be_visible" in buggy.stdout.replace("be visible", "to_be_visible")
    fixed = replay(folder / "out" / "test_repro.py", folder / "in" / "order-fixed.html")
    assert fixed.returncode == 0 and "1 passed" in fixed.stdout


def test_the_test_refuses_a_live_service(sample):
    _, _, folder = sample
    ran = replay(folder / "out" / "test_repro.py", None, "https://example.com/")
    assert ran.returncode == 1 and "refuses to run against a live service" in ran.stdout


@pytest.mark.slow
@pytest.mark.parametrize("name", rc.HELD_OUT)
def test_short_steps_reach_the_same_ending_on_other_pages(name, tmp_path):
    held = rc.ASSETS / "held-out"
    result = rc.ReproCut().execute({"recording": [held / f"{name}.mp4"], "snapshot": [held / f"{name}.a11y.json"]}, tmp_path / "a", {}, Ctx())
    assert "Fill in EXPECTED" in (tmp_path / "a" / "test_repro.py").read_text()  # not guessed
    steps = [{} for _ in result.data["steps"]]
    rc.ReproCut().act(tmp_path / "a", "edit", {"steps": steps, "expected": result.data["seen"]}, Ctx())
    ran = replay(tmp_path / "a" / "test_repro.py", held / f"{name}.html")
    assert ran.returncode == 0, ran.stdout[-2000:]


@pytest.mark.slow
def test_reads_the_picture_when_there_is_no_snapshot(tmp_path):
    result = rc.ReproCut().execute({"recording": [rc.ASSETS / "order-form.mp4"]}, tmp_path / "a", {}, Ctx())
    assert [(s["action"], s["name"], s["value"]) for s in result.data["steps"] if s["keep"]][-1] == ("click", "Add to basket", "")
    assert any("read from the picture" in d for d in result.uncertain)


def test_text_from_the_recording_stays_text(sample):
    """A page can show anything. It must not become code in the test."""
    nasty = '"); import os; os.system("x") #\n"""\\'
    step = {"keep": True, "action": "fill", "role": "textbox", "name": nasty, "value": nasty, "time": 1, "box": [0, 0, 1, 1]}
    code = rc.playwright([step], nasty, nasty)
    import ast

    tree = ast.parse(code)
    calls = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    assert "system" not in calls and [n.value.value for n in tree.body if isinstance(n, ast.Assign)] == [nasty]


def test_corrections_and_bad_files(sample, tmp_path):
    tool, result, folder = sample
    with pytest.raises(UserError, match="Send all"):
        tool.act(folder / "out", "edit", {"steps": [], "expected": ""}, Ctx())
    with pytest.raises(UserError, match="at least one"):
        tool.act(folder / "out", "edit", {"steps": [{"keep": False} for _ in result.data["steps"]], "expected": ""}, Ctx())
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"snapshots": [{"time": 1}]}))
    with pytest.raises(UserError, match="expected form"):
        rc.read_snapshots(bad)


def test_a_recording_without_a_pointer_is_refused(tmp_path):
    import numpy as np

    rc_video = tmp_path / "still.mp4"
    from lanternkit.tools.veilframe import write_video

    write_video(rc_video, ((i / 10, np.full((120, 160, 3), 240, "uint8")) for i in range(6)), 10)
    with pytest.raises(UserError, match="pointer"):
        rc.ReproCut().execute({"recording": [rc_video]}, tmp_path / "out", {}, Ctx())
