import json

import numpy as np
import pytest

from lanternkit.core import speech
from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import captionmend as cm

TRUTH = json.loads((cm.ASSETS / "truth.json").read_text())["garden"]


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    folder = tmp_path_factory.mktemp("captions")
    tool = cm.CaptionMend()
    return tool.execute(tool.fixture(folder / "in"), folder / "out", {}, Ctx()), folder / "out"


def test_acceptance_drift_fixed_against_known_times(sample):
    _, out = sample
    cues = cm.read_cues(out / "subtitles.srt")
    assert [round(abs(c.start - t["start"]), 1) <= 0.2 for c, t in zip(cues, TRUTH["cues"], strict=True)] == [True] * 7
    assert max(c.old[0] - t["start"] for c, t in zip(cm.read_cues(cm.ASSETS / "garden.srt")[-1:], TRUTH["cues"][-1:])) > 1.4  # it really was late


def test_acceptance_term_fixed_and_nothing_added_in_silence(sample):
    result, out = sample
    cues = cm.read_cues(out / "subtitles.srt")
    assert "You need a Raspberry Pi and one temperature sensor." in [c.text for c in cues]
    assert "subscribe" not in (out / "subtitles.srt").read_text() and any("subscribe" in d for d in result.uncertain)
    quiet = TRUTH["cues"][4]["end"] + 1.2, TRUTH["cues"][5]["start"] - 0.3
    assert not [c for c in cues if c.start > quiet[0] and c.end < quiet[1]]
    known = " ".join(c["text"] for c in TRUTH["cues"]).split()
    assert " ".join(c.text for c in cues).split() == known


def test_a_look_alike_term_is_not_forced_on_the_recording(tmp_path):
    sound = speech.load(cm.ASSETS / "garden.mp3")
    first = TRUTH["cues"][3]  # “Connect the red wire to the first pin.”
    piece = sound[int((first["start"] - 0.2) * 16000) : int((first["end"] + 0.2) * 16000)]
    cue = cm.Cue(0, 2, first["text"], 1)
    cm.mend_words(cue, piece, {"Redwood": [p for w in speech.words("redwood") for p in speech.phones(w)]})
    assert cue.text == first["text"]


def test_reading_speed_and_line_length():
    said = [(f"w{n}", n * 0.3, n * 0.3 + 0.25) for n in range(24)]
    cue = cm.Cue(0, 7, " ".join(["word"] * 24), 1, spoken=said)
    done = cm.lay_out([cue], 17, 42)
    assert len(done) == 2 and all(len(x) <= 42 for c in done for x in c.text.split("\n"))
    assert done[0].end <= done[1].start - cm.GAP + 1e-9 and " ".join(c.text for c in done).split() == ["word"] * 24
    fast = cm.lay_out([cm.Cue(0, 0.5, "a" * 40, 1), cm.Cue(0.6, 2, "b", 2)], 17, 42)
    assert "Too fast" in fast[0].notes[0] and fast[0].end <= 0.6


def test_reads_vtt_and_refuses_other_files(tmp_path):
    (tmp_path / "a.vtt").write_text("WEBVTT\n\n00:01.500 --> 00:03.000 align:start\n<i>Hello</i>\nthere\n")
    assert [(c.start, c.end, c.text) for c in cm.read_cues(tmp_path / "a.vtt")] == [(1.5, 3.0, "Hello there")]
    (tmp_path / "b.srt").write_text("nothing here")
    with pytest.raises(UserError, match="no subtitles"):
        cm.read_cues(tmp_path / "b.srt")
    (tmp_path / "c.mp3").write_bytes(b"nope")
    with pytest.raises(UserError, match="Couldn't read"):
        speech.load(tmp_path / "c.mp3")


def test_quiet_recordings_have_no_speech():
    assert not speech.talking(np.random.default_rng(1).normal(0, 80, 16000 * 5)).any()
