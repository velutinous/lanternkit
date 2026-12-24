import json

import pytest

from lanternkit.core.tool import Ctx, UserError
from lanternkit.tools import specwitness as sw


def run(tmp_path, wishes=False, **extra):
    files = {**sw.shop(tmp_path / "in", wishes), **extra}
    return sw.SpecWitness().execute(files, tmp_path / "out", {}, Ctx()), files


def test_acceptance_a_boundary_the_tests_missed_is_exposed_with_the_failing_case(tmp_path):
    result, _ = run(tmp_path)
    by_id = {q["id"]: q for q in result.data["requirements"]}
    assert result.data["existing_tests"] == {"comparisons": 6, "passing": 6}, "the project's own tests all pass"
    r1 = by_id["R1"]
    assert (r1["function"], r1["status"]) == ("delivery_fee", "Fails") and "delivery_fee(50) gave 4.95. The requirement says 0." in r1["why"] and "never try 49, 50, 51" in r1["why"]
    assert [(c["arguments"], c["expect"], c["passes"]) for c in r1["checks"]] == [([49], 4.95, True), ([50], 0, False), ([51], 0, True)]
    assert r1["tests"] == ["test_pricing.py::test_delivery"]
    assert by_id["R2"]["status"] == by_id["R3"]["status"] == "Holds" and by_id["R3"]["checks"][2]["got"] == "raised ValueError"


def test_acceptance_unclear_requirements_are_left_for_a_person(tmp_path):
    result, _ = run(tmp_path)
    by_id = {q["id"]: q for q in result.data["requirements"]}
    assert by_id["R4"]["status"] == "Needs a person" and by_id["R4"]["function"] == "loyalty_points" and by_id["R4"]["checks"] == []
    assert by_id["R5"]["status"] == "Needs a person" and "“quick” has no measure" in by_id["R5"]["why"]
    assert by_id["R6"]["status"] == "No code found"
    wishes, _ = run(tmp_path / "w", True)
    assert wishes.headline.startswith("No requirement here could be checked") and all(q["checks"] == [] for q in wishes.data["requirements"])


def test_fixing_the_code_clears_the_failure(tmp_path):
    files = sw.shop(tmp_path / "in", False)
    files["code"][0].write_text(files["code"][0].read_text().replace("if total > FREE_DELIVERY_FROM:", "if total >= FREE_DELIVERY_FROM:"))
    result = sw.SpecWitness().execute(files, tmp_path / "out", {}, Ctx())
    assert result.headline.startswith("No requirement fails. 3 hold")


def test_edited_checks_are_run_instead(tmp_path):
    run(tmp_path)
    checks = json.loads((tmp_path / "out" / "checks.json").read_text())
    assert len(checks["checks"]) == 9
    mine = tmp_path / "mine.json"
    mine.write_text(json.dumps({"checks": [{"requirement": "R2", "function": "bulk_discount", "arguments": [10], "expect": 20}, {"requirement": "R3", "function": "check_quantity", "arguments": [0], "expect": "an error"}]}))
    result, _ = run(tmp_path / "again", checks=[mine])
    by_id = {q["id"]: q for q in result.data["requirements"]}
    assert by_id["R2"]["status"] == "Fails" and "bulk_discount(10) gave 15. The requirement says 20." in by_id["R2"]["why"]
    assert by_id["R3"]["status"] == "Holds" and len(by_id["R3"]["checks"]) == 1


def test_code_is_walked_not_run(tmp_path):
    files = sw.shop(tmp_path / "in", False)
    marker = tmp_path / "ran.txt"
    files["code"][0].write_text(f"open({str(marker)!r}, 'w').write('x')\nimport os\n\n\ndef delivery_fee(total):\n    \"\"\"What delivery costs for a basket.\"\"\"\n    os.remove('x')\n    return 0\n")
    result = sw.SpecWitness().execute(files, tmp_path / "out", {}, Ctx())
    assert not marker.exists(), "module-level code must never execute"
    r1 = result.data["requirements"][0]
    assert r1["status"] == "Needs a person" and "can't be followed safely" in r1["why"]


def test_the_walker_stops_runaway_and_unknown_code(tmp_path):
    import ast

    source = "def spin(n):\n    while True:\n        n += 1\n\ndef peek(n):\n    return n.__class__\n\ndef half(n):\n    return 10 / n\n\ndef total(n):\n    t = 0\n    for i in range(n):\n        t += i\n    return t\n"
    functions = {f.name: sw.Function(f.name, "m.py", f.lineno, [a.arg for a in f.args.args], "", f) for f in ast.parse(source).body}
    walker = sw.Walker(functions, {})
    with pytest.raises(sw.Unknown, match="too long"):
        walker.call("spin", [1])
    with pytest.raises(sw.Unknown, match="attribute"):
        walker.call("peek", [1])
    with pytest.raises(sw.Raised, match="ZeroDivisionError"):
        walker.call("half", [0])
    assert walker.call("total", [5]) == 10 and walker.call("half", [4]) == 2.5


@pytest.mark.parametrize("text,op,limit,when,other", [
    ("Delivery is free for orders of 50 or more. Otherwise it costs 4.95.", ">=", 50, 0, 4.95), ("Passwords shorter than 12 characters are rejected.", "<", 12, sw.ERROR, sw.NOTHING),
    ("Teams of up to 5 seats are free. Otherwise the plan costs 20.", "<=", 5, 0, 20), ("Drivers aged 21 or older are allowed to rent a car.", ">=", 21, sw.FINE, sw.NOTHING),
    ("Weeks of more than 40 hours are paid at a rate of 2.", ">", 40, 2, sw.NOTHING)])
def test_limits_are_read_from_plain_sentences(tmp_path, text, op, limit, when, other):
    (tmp_path / "s.md").write_text(f"- {text}\n")
    (clause,) = sw.read_spec(tmp_path / "s.md")
    assert (clause.op, clause.limit, clause.when, clause.other) == (op, limit, when, other)


def test_no_functions(tmp_path):
    files = sw.shop(tmp_path / "in", False)
    files["code"][0].write_text("x = 1\n")
    with pytest.raises(UserError, match="no functions"):
        sw.SpecWitness().execute({"code": files["code"][:1], "spec": files["spec"]}, tmp_path / "out", {}, Ctx())
