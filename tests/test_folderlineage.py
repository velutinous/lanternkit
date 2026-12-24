import hashlib
import zipfile

import pytest

from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import folderlineage as fl


def run(tmp_path, texts):
    paths = []
    for name, text in texts.items():
        (tmp_path / name).write_text(text)
        paths.append(tmp_path / name)
    return fl.FolderLineage().execute({"files": paths}, tmp_path / "out", {}, Ctx())


def test_acceptance_two_independent_edits_despite_names_and_originals_untouched(tmp_path):
    tool = fl.FolderLineage()
    files = tool.fixture(tmp_path / "in")
    before = [(p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest()) for p in files["files"]]
    family = tool.execute(files, tmp_path / "out", {}, Ctx()).data["families"][0]
    assert set(family["latest"]) == {"report_old.txt", "Copy of report.txt"} and family["sure"]
    assert ["report_final.txt", "report_v9 (2).txt"] in family["steps"]  # “final” is the oldest
    assert family["copies"] == {"report_FINAL_really.txt": "report_v9 (2).txt"}
    assert before == [(p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest()) for p in files["files"]]
    assert sorted(p.name for p in (tmp_path / "in").iterdir()) == sorted(p.name for p in files["files"])


def test_a_version_number_inside_the_file_decides(tmp_path):
    body = "Open the gate.\nWater the beds.\nLock the shed.\n"
    result = run(tmp_path, {"a.txt": "Version 1.10\n" + body, "b.txt": "Version 1.9\n" + body})
    assert result.headline == "The latest version is “a.txt”."


def test_both_changed_the_same_line(tmp_path):
    base = [f"Line number {n} of the plan." for n in range(8)]
    texts = {"x.txt": base, "y.txt": [*base[:3], "We start in May.", *base[4:], "One.", "Two."], "z.txt": [*base[:3], "We start in June.", *base[4:], "Three.", "Four."]}
    family = run(tmp_path, {k: "\n".join(v) for k, v in texts.items()}).data["families"][0]
    assert [c[2] for c in family["lines_both_changed"]] == ["Line number 3 of the plan."]


def test_unrelated_files_are_not_forced_together(tmp_path):
    assert run(tmp_path, {"a.txt": "Milk\nBread", "b.txt": "The engine is loud.\nCheck the oil."}).headline.startswith("None of these")


def test_word_files_and_damaged_files(tmp_path):
    xml = '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Hel</w:t></w:r><w:r><w:t>lo</w:t></w:r></w:p></w:body></w:document>'
    with zipfile.ZipFile(tmp_path / "a.docx", "w") as box:
        box.writestr("word/document.xml", xml)
    assert fl.read(tmp_path / "a.docx") == ["Hello"]
    (tmp_path / "b.docx").write_bytes(b"nope")
    with pytest.raises(UserError, match="Word file"):
        fl.read(tmp_path / "b.docx")
