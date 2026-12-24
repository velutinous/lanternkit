import json

import numpy as np
import pytest
from PIL import Image

from lanternkit.core.tool import Cancelled, Ctx, UserError
from lanternkit.tools import veilframe as v


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    folder = tmp_path_factory.mktemp("veil")
    tool = v.VeilFrame()
    files = tool.fixture(folder / "in")
    before = files["media"][0].read_bytes()
    result = tool.execute(files, folder / "out", {}, Ctx())
    return tool, files, before, result, folder


@pytest.mark.slow
def test_acceptance_every_sensitive_area_on_every_frame(sample):
    _, files, before, result, folder = sample
    truth = json.loads((folder / "in" / "support-ticket.truth.json").read_text())
    covered, total, _, _ = v.score(result.data["masks"], truth, 60)
    assert total > 300 and covered == total
    popup = next(t for t in truth if t["text"] == "739 204")
    assert len(popup["boxes"]) == 4  # a third of a second
    assert files["media"][0].read_bytes() == before


@pytest.mark.slow
def test_export_is_flat_silent_and_clean(sample):
    import av

    _, files, _, result, folder = sample
    with av.open(str(files["media"][0])) as box:
        assert box.streams.audio and box.metadata["title"]  # the input really had both
    with av.open(str(folder / "out" / "redacted.mp4")) as box:
        assert not box.streams.audio
        assert "title" not in box.metadata and "comment" not in box.metadata
    proof = json.loads((folder / "out" / "masks.json").read_text())["checks"]
    assert proof["solid"] and proof["frames"] == proof["frames_expected"] == 60
    assert result.uncertain
    for name in ("masks.json", "report.html"):
        text = (folder / "out" / name).read_text()
        assert "whitfield" not in text.lower() and "4242 4242" not in text


@pytest.mark.slow
def test_corrections_are_applied(sample):
    tool, _, _, result, folder = sample
    masks = [{**m, "on": False} for m in result.data["masks"]]
    masks.append({"kind": "Drawn by you", "boxes": {"3": [100, 100, 300, 200]}})
    tool.act(folder / "out", "apply", {"masks": masks}, Ctx())
    frames = [f for _, _, f in v.Media(folder / "out" / "redacted.mp4").frames()]
    assert np.abs(frames[3][110:190, 110:290].astype(int) - v.FILL).max() < 24
    assert np.abs(frames[4][110:190, 110:290].astype(int) - v.FILL).max() > 24
    with pytest.raises(UserError, match="outside"):
        tool.act(folder / "out", "apply", {"masks": [{"boxes": {"999": [0, 0, 1, 1]}}]}, Ctx())


def test_image_export_drops_metadata(tmp_path):
    from PIL import ImageDraw, ImageFont, PngImagePlugin

    image = Image.new("RGB", (641, 201), "white")
    ImageDraw.Draw(image).text((20, 80), "Email: dana.whitfield@example.com", font=ImageFont.load_default(24), fill="black")
    info = PngImagePlugin.PngInfo()
    info.add_text("Author", "Dana Whitfield")
    image.save(tmp_path / "a.png", pnginfo=info)
    result = v.VeilFrame().execute({"media": [tmp_path / "a.png"]}, tmp_path / "out", {"names": False}, Ctx())
    with Image.open(tmp_path / "out" / "redacted.png") as done:
        assert not done.info and done.size == (641, 201)
    assert any(m["kind"] == "Email address" for m in result.data["masks"])


def test_nothing_found_says_so(tmp_path):
    Image.new("RGB", (300, 200), "white").save(tmp_path / "blank.png")
    result = v.VeilFrame().execute({"media": [tmp_path / "blank.png"]}, tmp_path / "out", {"names": False}, Ctx())
    assert "Nothing was masked" in result.headline


def test_tracker_fills_a_gap_and_follows_a_scroll():
    def found(y):
        return [{"kind": "Name", "text": "Dana", "box": (10, y, 60, y + 20), "sure": True, "why": ""}]

    masks = v.track([found(100), found(94), [], found(82), found(76)], 200, 400)
    assert len(masks) == 1 and masks[0]["boxes"]["2"][1] == 88 - v.PAD and 2 in masks[0]["inferred"]


def test_cancel_and_bad_files(tmp_path):
    ctx = Ctx()
    ctx.cancel()
    Image.new("RGB", (300, 200), "white").save(tmp_path / "blank.png")
    with pytest.raises(Cancelled):
        v.VeilFrame().execute({"media": [tmp_path / "blank.png"]}, tmp_path / "out", {}, ctx)
    (tmp_path / "bad.mp4").write_bytes(b"nope")
    with pytest.raises(UserError, match="Couldn't read"):
        v.VeilFrame().execute({"media": [tmp_path / "bad.mp4"]}, tmp_path / "out2", {}, Ctx())


@pytest.mark.slow
def test_a_moving_clip_with_a_one_frame_popup(tmp_path):
    from lanternkit.tools import veilframe_clips as clips

    frames, truth = clips.make(1500, clips.MOTIONS[1500 % len(clips.MOTIONS)])
    v.write_video(tmp_path / "clip.mp4", ((i / 12, f) for i, f in enumerate(frames)), 12)
    result = v.VeilFrame().execute({"media": [tmp_path / "clip.mp4"]}, tmp_path / "out", {}, Ctx())
    got = clips.score(result.data["masks"], truth, len(frames))
    assert [g for g in got["sensitive"] if g["popup"] and g["frames"] == 1]
    assert not [g for g in got["sensitive"] if g["wrong_frames"]]
    assert "before you share it" in result.warning
