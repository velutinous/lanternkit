import json

import pytest

from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import localewitness as lw


def run(tmp_path, key):
    tool = lw.LocaleWitness()
    return tool.execute(tool.load_case(tmp_path / "in", key), tmp_path / "out", {}, Ctx())


def test_acceptance_clipped_german_unmirrored_arabic_missing_placeholder(tmp_path):
    found = {f["kind"]: f for f in run(tmp_path, "sample").data["problems"]}
    assert set(found) == {"placeholder", "clipped", "mirror"}
    assert found["placeholder"]["locale"] == "de" and "{name} is missing" in found["placeholder"]["what"]
    assert found["clipped"]["locale"] == "de" and "Änderungen speichern" in found["clipped"]["what"]
    a, b, c, d = found["mirror"]["box"]
    assert found["mirror"]["locale"] == "ar" and a < 334 < c and b < 268 < d  # the switch in the second row


def test_harmless_shifts_are_ignored(tmp_path):
    result = run(tmp_path, "tricky")
    assert result.data["problems"] == [] and any("can't read ar" in d for d in result.uncertain)


@pytest.mark.parametrize("text,want", [("Hi {name}", ["{name}"]), ("%1$s of %2$d", ["%1$s", "%2$d"]), ("{{ user }}!", ["{{user}}"]), ("{n, plural, one {# day} other {# days}}", ["{n}"]), ("100% sure", [])])
def test_placeholders(text, want):
    assert lw.holes(text) == want


def test_missing_and_extra():
    found = lw.compare_strings({"a": "Hi {name}", "b": "Go", "c": "<b>x</b>"}, {"a": "Salut {nom}", "c": "x"})
    assert [f["kind"] for f in found] == ["placeholder", "missing", "tag"]
    assert "{name} is missing and {nom} is not in the original" in found[0]["what"]


def test_file_problems(tmp_path):
    (tmp_path / "words.json").write_text("{}")
    with pytest.raises(UserError, match="Can't tell the language"):
        lw.locale_of(tmp_path / "Screen 1.png")
    with pytest.raises(UserError, match="no text"):
        lw.strings(tmp_path / "words.json")
    (tmp_path / "de.json").write_text(json.dumps({"a": "x"}))
    with pytest.raises(UserError, match="original language"):
        lw.LocaleWitness().execute({"strings": [tmp_path / "de.json"]}, tmp_path / "out", {}, Ctx())
