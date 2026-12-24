import zipfile

import pytest

from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import contextparcel as cp


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    folder = tmp_path_factory.mktemp("parcel")
    tool = cp.ContextParcel()
    return tool.execute(tool.fixture(folder / "in"), folder / "out", {}, Ctx()), folder / "out"


def test_acceptance_indirect_helper_and_its_test_under_budget(sample):
    result, out = sample
    included = {(i["file"], i["name"]): i for i in result.data["included"]}
    helper = included[("money.py", "to_pennies")]  # the task never mentions it; apply_code calls it
    assert helper["lines"] == [1, 3] and helper["full"] and "Called by apply_code" in helper["why"]
    assert included[("test_money.py", "test_to_pennies_whole_amounts")]["why"] == "Tests to_pennies"
    assert ("emails.py", "send_receipt") not in included and ("stock.py", "restock_report") not in included
    assert result.data["tokens_estimated"] <= result.data["budget"] == 700
    assert cp.tokens((out / "context.md").read_text()) == result.data["tokens_estimated"]
    assert "## money.py lines 1–3" in (out / "context.md").read_text()


def test_acceptance_secrets_and_generated_files_stay_out(sample):
    result, out = sample
    everything = "".join(p.read_text() for p in out.iterdir())
    assert "made-up-token" not in everything and "made-up-password" not in everything and "checkout_discount_code_total" not in everything
    assert {x["file"]: x["why"] for x in result.data["left_out_on_purpose"]} == {"local.env": "Looks like a file of secrets", "discount_schema_pb2.py": "Generated, not written by hand"}


def test_a_small_budget_reports_what_did_not_fit(tmp_path):
    tool = cp.ContextParcel()
    result = tool.execute(tool.fixture(tmp_path / "in"), tmp_path / "out", {"budget": 150}, Ctx())
    assert result.data["tokens_estimated"] <= 150 and result.data["did_not_fit"]
    text = (tmp_path / "out" / "context.md").read_text()
    assert text.count("```") % 2 == 0  # nothing is cut off halfway


def test_secret_lines_inside_needed_code_are_covered():
    text, count = cp.hide_secrets('NAME = "x"\nAPI_KEY = "abcd1234efgh"\npassword = os.environ["P"]\ndb_password: hunter2hunter2\n')
    assert count == 2 and "abcd1234" not in text and "hunter2" not in text and 'os.environ["P"]' in text


def test_a_zip_keeps_folders_and_bad_paths_are_refused(tmp_path):
    with zipfile.ZipFile(tmp_path / "repo.zip", "w") as box:
        box.writestr("shop/pricing.py", "from shop.util import half\n\n\ndef sale_price(price):\n    return half(price)\n")
        box.writestr("shop/util.py", "def half(n):\n    return n / 2\n")
        box.writestr("node_modules/x/index.py", "def sale_price_helper():\n    pass\n")
    (tmp_path / "task.txt").write_text("The sale price is wrong for odd numbers")
    result = cp.ContextParcel().execute({"task": [tmp_path / "task.txt"], "code": [tmp_path / "repo.zip"]}, tmp_path / "out", {}, Ctx())
    assert {(i["file"], i["name"]) for i in result.data["included"]} == {("shop/pricing.py", "sale_price"), ("shop/util.py", "half")}
    with zipfile.ZipFile(tmp_path / "bad.zip", "w") as box:
        box.writestr("../outside.py", "x = 1\n")
    with pytest.raises(UserError, match="outside the archive"):
        cp.gather([tmp_path / "bad.zip"])


def test_code_is_never_run(tmp_path):
    (tmp_path / "task.txt").write_text("Fix the launch function")
    (tmp_path / "boom.py").write_text(f"open({str(tmp_path / 'ran.txt')!r}, 'w').write('x')\n\n\ndef launch():\n    pass\n")
    cp.ContextParcel().execute({"task": [tmp_path / "task.txt"], "code": [tmp_path / "boom.py"]}, tmp_path / "out", {}, Ctx())
    assert not (tmp_path / "ran.txt").exists()
