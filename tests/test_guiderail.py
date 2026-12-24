import json

import cv2
import pytest

from lanternkit import models
from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import guiderail as gr


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    folder = tmp_path_factory.mktemp("guide")
    tool = gr.GuideRail()
    return tool, tool.execute(tool.fixture(folder / "in"), folder / "out", {}, Ctx()), folder / "out"


def test_acceptance_repeated_clicks_become_one_step(sample):
    _, result, out = sample
    assert [s["text"] for s in result.data["steps"]] == ["Type the visitor name in **Visitor name**.", "Type the email in **Email**.", "Choose **Add a guest** 3 times.", "Tick **Needs parking**.", "Choose **Print badge**."]
    guide = (out / "guide.md").read_text()
    assert guide.count("![") == 5 and all((out / f"step-{n}.png").exists() for n in range(1, 6))


def test_acceptance_private_details_are_gone_everywhere(sample):
    _, result, out = sample
    text = " ".join(p.read_text() for p in out.iterdir() if p.suffix in (".md", ".json", ".html"))
    text += " ".join(q.text for p in out.glob("step-*.png") for q in models.read_text(cv2.imread(str(p))))
    assert not [w for w in ("Priya", "Nair", "priya.nair", "example.com") if w in text]
    assert result.data["ending"] == "Badge ready for …" and result.warning


def test_acceptance_a_jump_is_flagged(tmp_path):
    tool = gr.GuideRail()
    result = tool.execute(tool.load_case(tmp_path / "in", "tricky"), tmp_path / "out", {}, Ctx())
    assert "between step 2 and step 3" in " ".join(result.uncertain) and "A step may be missing here" in (tmp_path / "out" / "guide.md").read_text()
    assert "Type “Tuesday” in **Day**." in (tmp_path / "out" / "guide.md").read_text()  # not private, so it stays


def test_editing_rebuilds_the_guide(sample, tmp_path):
    import shutil

    tool, result, out = sample
    shutil.copytree(out, tmp_path / "copy")
    steps = [{"keep": s["keep"], "text": s["text"]} for s in result.data["steps"]]
    steps[2]["keep"], steps[4]["text"] = False, "Press **Print badge** and wait."
    tool.act(tmp_path / "copy", "edit", {"title": "Badges", "steps": steps}, Ctx())
    guide = (tmp_path / "copy" / "guide.md").read_text()
    assert guide.startswith("# Badges") and "Add a guest" not in guide and "4. Press **Print badge** and wait." in guide
    with pytest.raises(UserError):
        tool.act(tmp_path / "copy", "edit", {"title": "x", "steps": []}, Ctx())
    assert json.loads((out / "steps.json").read_text())["title"] != "Badges"


@pytest.mark.parametrize("field,value,answer", [("Room name", "Maple", False), ("Contact email", "x", True), ("Notes", "call 020 7946 0018", True), ("Day", "Tuesday", False)])
def test_what_counts_as_private(field, value, answer):
    assert gr.is_private(field, value) is answer
