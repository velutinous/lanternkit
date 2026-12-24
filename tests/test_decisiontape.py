import pytest

from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import decisiontape as dt


def items(tmp_path, text, name="t.txt"):
    (tmp_path / name).write_text(text)
    return dt.extract(dt.read(tmp_path / name))


def test_acceptance_retracted_action_leaves_the_list_but_keeps_its_history(tmp_path):
    found, _ = items(tmp_path, dt.CALL)
    press = next(i for i in found if "press release" in i.text)
    assert press.status == "cancelled" and press.owner == "Marcus"
    assert [(h["time"], h["what"]) for h in press.history] == [("00:00:40", "first said"), ("00:02:35", "cancelled")]
    active = [i for i in found if i.status == "active" and i.kind == "follow-up"]
    assert "press release" not in " ".join(i.text for i in active)
    hall = next(i for i in active if "hall" in i.text)
    assert (hall.owner, hall.due) == ("Sam", "Thursday") and hall.history[-1]["what"] == "due Friday → Thursday"
    assert next(i for i in active if "fire exits" in i.text).owner == ""  # nobody was named, so nobody is guessed


def test_an_unclear_retraction_removes_nothing(tmp_path):
    found, doubts = items(tmp_path, "00:01 Ann: I'll buy the paint.\n00:02 Bo: I'll order the ladders.\n00:03 Ann: Cancel the caterers please.\n")
    assert all(i.status == "active" for i in found) and "isn't clear" in doubts[0]


def test_questions_and_past_events_are_not_follow_ups(tmp_path):
    assert items(tmp_path, dt.CHAT)[0] == []


def test_reads_subtitles(tmp_path):
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n<v Kim>I'll send the slides by Monday.</v>\n"
    found, _ = items(tmp_path, vtt, "t.vtt")
    assert [(i.owner, i.due, i.history[0]["time"]) for i in found] == [("Kim", "Monday", "00:00:01")]


def test_an_empty_transcript_is_refused(tmp_path):
    (tmp_path / "t.txt").write_text("\n\n")
    with pytest.raises(UserError, match="no speech"):
        dt.DecisionTape().execute({"transcript": [tmp_path / "t.txt"]}, tmp_path / "out", {}, Ctx())
