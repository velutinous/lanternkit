"""SpecWitness: turn written requirements into checks you can read and edit, and try each one at its boundary.

The code under test is never imported or run by Python. A small interpreter walks it and stops at anything it doesn't know.
"""
from __future__ import annotations

import ast
import csv
import json
import operator
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .. import models
from ..core import report as r
from ..core.tool import Case, Ctx, Edit, Files, Input, Result, Tool, UserError

NUM = r"(\d+(?:\.\d+)?)"
UNIT = r"(?:\s+(?!or\b)[a-z%]+){0,2}?"
COMPARE = [(">=", rf"(?:at least|no less than|a minimum of|from)\s+{NUM}"), (">=", rf"{NUM}{UNIT}\s+or (?:more|over|above|older|longer)"), (">", rf"(?:more than|over|above|exceeding|greater than|older than|longer than)\s+{NUM}"),
           ("<=", rf"(?:at most|no more than|up to|a maximum of)\s+{NUM}"), ("<=", rf"{NUM}{UNIT}\s+or (?:less|fewer|under|below|younger|shorter)"), ("<", rf"(?:less than|fewer than|under|below|younger than|shorter than)\s+{NUM}")]
VAGUE = re.compile(r"(?i)\b(fast|quick(ly)?|friendly|easy|easily|simple|intuitive|appropriate(ly)?|reasonable|reasonably|secure(ly)?|robust|modern|nice|good|seamless(ly)?|efficient(ly)?|as needed|where possible|etc|user-friendly|sensibl[ey]|soon|large|small|promptly|clear(ly)?)\b")
REFUSE = re.compile(r"(?i)\b(rejected|refused|not allowed|isn't allowed|is an error|invalid|blocked|denied|not accepted|can't|cannot|must not)\b")
ALLOW = re.compile(r"(?i)\b(allowed|accepted|valid|permitted|can|may|qualif(y|ies))\b")
TESTS = {">=": operator.ge, ">": operator.gt, "<=": operator.le, "<": operator.lt}
SAFE = {"min": min, "max": max, "round": round, "abs": abs, "len": len, "int": int, "float": float, "str": str, "bool": bool, "sum": sum, "sorted": sorted}
MATHS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
ORDER = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge, ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}


class Unknown(Exception):
    """The code does something the interpreter won't follow."""


class Raised(Exception):
    """The code under test raised an error of its own."""


class _Return(Exception):
    def __init__(self, value: Any):
        self.value = value


@dataclass
class Function:
    name: str
    path: str
    line: int
    params: list[str]
    doc: str
    node: ast.FunctionDef


class Walker:
    """Runs plain functions: arithmetic, comparisons, if, loops over small ranges, calls to other functions in the same files. No imports, attributes or files."""

    def __init__(self, functions: dict[str, Function], constants: dict[str, Any]):
        self.functions, self.constants, self.steps = functions, constants, 0

    def call(self, name: str, args: list[Any]) -> Any:
        self.steps = 0
        return self._call(name, args)

    def _call(self, name: str, args: list[Any]) -> Any:
        f = self.functions[name].node
        spec = f.args
        if spec.vararg or spec.kwarg or spec.kwonlyargs or spec.posonlyargs:
            raise Unknown(f"{name} takes its arguments in a way that isn't supported")
        names = [a.arg for a in spec.args]
        given = dict(zip(names, args))
        for a, default in zip(names[len(names) - len(spec.defaults):], spec.defaults):
            given.setdefault(a, self.value(default, {}))
        if len(args) > len(names) or len(given) < len(names):
            raise Unknown(f"{name} needs {len(names)} arguments")
        try:
            self.block(f.body, given)
        except _Return as done:
            return done.value
        return None

    def block(self, body: list[ast.stmt], scope: dict[str, Any]) -> None:
        for node in body:
            self.steps += 1
            if self.steps > 20_000:
                raise Unknown("it runs for too long")
            if isinstance(node, ast.Return):
                raise _Return(self.value(node.value, scope) if node.value else None)
            if isinstance(node, ast.If):
                self.block(node.body if self.value(node.test, scope) else node.orelse, scope)
            elif isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) for t in node.targets):
                for target in node.targets:
                    scope[target.id] = self.value(node.value, scope)
            elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name) and type(node.op) in MATHS:
                scope[node.target.id] = MATHS[type(node.op)](self.value(node.target, scope), self.value(node.value, scope))
            elif isinstance(node, ast.Raise):
                kind = node.exc.func.id if isinstance(node.exc, ast.Call) and isinstance(node.exc.func, ast.Name) else node.exc.id if isinstance(node.exc, ast.Name) else "an error"
                raise Raised(kind)
            elif isinstance(node, ast.For) and isinstance(node.target, ast.Name) and not node.orelse:
                for item in list(self.value(node.iter, scope))[:1000]:
                    scope[node.target.id] = item
                    self.block(node.body, scope)
            elif isinstance(node, ast.While) and not node.orelse:
                while self.value(node.test, scope):
                    self.block(node.body, scope)
            elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) or isinstance(node, ast.Pass):
                continue
            else:
                raise Unknown(f"line {node.lineno} uses “{type(node).__name__.lower()}”, which isn't supported")

    def value(self, node: ast.expr, scope: dict[str, Any]) -> Any:
        self.steps += 1
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in scope:
                return scope[node.id]
            if node.id in self.constants:
                return self.constants[node.id]
            raise Unknown(f"it uses “{node.id}”, which isn't defined in these files")
        if isinstance(node, ast.BinOp) and type(node.op) in MATHS:
            a, b = self.value(node.left, scope), self.value(node.right, scope)
            if isinstance(node.op, ast.Pow) and (not isinstance(b, (int, float)) or abs(b) > 64) or isinstance(a, str) or isinstance(b, str):
                raise Unknown("it does arithmetic that isn't supported")
            try:
                return MATHS[type(node.op)](a, b)
            except ZeroDivisionError:
                raise Raised("ZeroDivisionError") from None
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.Not, ast.UAdd)):
            v = self.value(node.operand, scope)
            return -v if isinstance(node.op, ast.USub) else (not v) if isinstance(node.op, ast.Not) else v
        if isinstance(node, ast.BoolOp):
            result = None
            for part in node.values:
                result = self.value(part, scope)
                if bool(result) != isinstance(node.op, ast.And):
                    break
            return result
        if isinstance(node, ast.Compare) and all(type(op) in ORDER for op in node.ops):
            left = self.value(node.left, scope)
            for op, right in zip(node.ops, node.comparators):
                right = self.value(right, scope)
                if not ORDER[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return self.value(node.body if self.value(node.test, scope) else node.orelse, scope)
        if isinstance(node, (ast.Tuple, ast.List)):
            return [self.value(e, scope) for e in node.elts]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            args = [self.value(a, scope) for a in node.args]
            if node.func.id in self.functions:
                return self._call(node.func.id, args)
            if node.func.id == "range" and all(isinstance(a, int) for a in args):
                return list(range(*args))[:1000]
            if node.func.id in SAFE:
                try:
                    return SAFE[node.func.id](*args)
                except (TypeError, ValueError) as error:
                    raise Raised(type(error).__name__) from None
        raise Unknown(f"line {getattr(node, 'lineno', '?')} uses “{type(node).__name__.lower()}”, which isn't supported")


@dataclass
class Clause:
    id: str
    line: int
    text: str
    op: str = ""
    limit: float = 0
    when: Any = None  # what the clause promises on the stated side
    other: Any = None  # and on the other side, if it says
    function: str = ""
    sure: float = 0.0
    param: str = ""
    status: str = ""
    why: str = ""
    tests: list[str] = field(default_factory=list)
    tried: list[float] = field(default_factory=list)
    checks: list[dict[str, Any]] = field(default_factory=list)


NOTHING, ERROR, FINE = "nothing stated", "an error", "no error"


def outcome(text: str) -> Any:
    if REFUSE.search(text):
        return ERROR
    if re.search(r"(?i)\bfree\b|\bno (charge|fee|cost)\b", text):
        return 0
    found = re.search(rf"(?i)\b(?:costs?|is|are|gets?|returns?|pays?|earns?|of|at)\s+(?:a\s+|an\s+)?(?:\w+\s+){{0,3}}?{NUM}", text)
    if found:
        return float(found.group(1))
    return FINE if ALLOW.search(text) else NOTHING


def read_spec(path: Path) -> list[Clause]:
    out = []
    for n, raw in enumerate(path.read_text("utf-8-sig", errors="replace").splitlines(), 1):
        text = re.sub(r"^\s*(?:[-*•]|\d+[.)]|R\d+[:.)]?)\s*", "", raw).strip()
        if len(text.split()) < 3 or raw.lstrip().startswith("#"):
            continue
        clause = Clause(f"R{len(out) + 1}", n, text)
        first, _, rest = text.partition(". ")
        otherwise = re.search(r"(?i)\botherwise\b(.*)", text)
        main = text[: otherwise.start()] if otherwise else text
        for op, pattern in COMPARE:
            found = re.search(pattern, main, re.I)
            if found:
                clause.op, clause.limit = op, float(found.group(1))
                clause.when = outcome(main[: found.start()] + " " + main[found.end():])
                clause.other = outcome(otherwise.group(1)) if otherwise else NOTHING
                break
        out.append(clause)
    if not out:
        raise UserError(f"{path.name} has no requirements in it. Write one on each line.")
    if len(out) > 300:
        raise UserError(f"{path.name} has {len(out)} requirements. The limit is 300.")
    return out


def read_code(paths: list[Path]) -> tuple[dict[str, Function], dict[str, Any], dict[str, list[tuple[str, list[Any], Any, str]]], list[str]]:
    """Functions, module constants, and what the existing tests call with which values."""
    functions, constants, calls, notes = {}, {}, {}, []
    trees = {}
    for path in paths:
        try:
            trees[path.name] = ast.parse(path.read_text("utf-8-sig", errors="replace"))
        except SyntaxError as error:
            notes.append(f"{path.name} couldn't be read as Python (line {error.lineno}).")
    for name, tree in trees.items():
        if name.startswith("test_") or name.endswith("_test.py"):
            continue
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                functions[node.name] = Function(node.name, name, node.lineno, [a.arg for a in node.args.args], ast.get_docstring(node) or "", node)
            elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
                constants.update({t.id: node.value.value for t in node.targets if isinstance(t, ast.Name)})
    for name, tree in trees.items():
        if not (name.startswith("test_") or name.endswith("_test.py")):
            continue
        for test in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name.startswith("test")]:
            for node in ast.walk(test):
                if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) in functions and all(isinstance(a, ast.Constant) for a in node.args):
                    calls.setdefault(getattr(node.func, "id", getattr(node.func, "attr", "")), []).append((f"{name}::{test.name}", [a.value for a in node.args], None, ""))
            for node in [n for n in ast.walk(test) if isinstance(n, ast.Assert) and isinstance(n.test, ast.Compare) and len(n.test.ops) == 1 and isinstance(n.test.ops[0], ast.Eq)]:
                left, right = node.test.left, node.test.comparators[0]
                if isinstance(left, ast.Call) and getattr(left.func, "id", "") in functions and all(isinstance(a, ast.Constant) for a in left.args) and isinstance(right, ast.Constant):
                    calls.setdefault(left.func.id, []).append((f"{name}::{test.name}", [a.value for a in left.args], right.value, "=="))
    return functions, constants, calls, notes


def words(text: str) -> set[str]:
    found = re.findall(r"[a-z]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).replace("_", " ").lower())
    return {re.sub(r"(?<=\w{3})(ing|ed|es|s)$", "", w) for w in found if len(w) > 2 and w not in {"the", "and", "for", "are", "with", "that", "this", "more", "than", "less", "least", "most", "get", "must", "should", "can", "not", "return"}}


def match(clauses: list[Clause], functions: dict[str, Function]) -> None:
    """Pair each clause with the function it is most likely about. Embeddings do most of it; shared words break ties."""
    if not functions:
        return
    names = list(functions)
    texts = [f"{n.replace('_', ' ')}. {functions[n].doc} Takes {', '.join(p.replace('_', ' ') for p in functions[n].params)}." for n in names]
    vectors = models.embed([c.text for c in clauses] + texts)
    close = vectors[: len(clauses)] @ vectors[len(clauses):].T
    for clause, row in zip(clauses, close):
        shared = np.array([len(words(clause.text) & words(t)) / max(1, len(words(n))) for n, t in zip(names, texts)])
        total = 0.7 * row + 0.3 * np.minimum(1, shared)
        best = int(np.argmax(total))
        if total[best] >= 0.33:
            clause.function, clause.sure = names[best], float(total[best])
            params = functions[names[best]].params
            mine = [p for p in params if words(p) & words(clause.text)]
            clause.param = (mine or params or [""])[0]


def same(got: Any, want: Any) -> bool:
    if want == ERROR:
        return isinstance(got, Raised) or got is False
    if isinstance(got, Raised):
        return False
    if want == FINE:
        return got is not False
    return isinstance(got, (int, float)) and not isinstance(got, bool) and abs(got - want) < 1e-9 or got == want


def shown(value: Any) -> str:
    if isinstance(value, Raised):
        return f"raised {value}"
    if isinstance(value, float) and value == int(value):
        return str(int(value))
    return str(value)


def judge(clause: Clause, functions: dict[str, Function], constants: dict[str, Any], calls: dict[str, list], given: list[dict[str, Any]] | None = None) -> None:
    if not clause.function:
        clause.status, clause.why = ("Needs a person", f"“{VAGUE.search(clause.text).group()}” has no measure, and no function here matches it.") if VAGUE.search(clause.text) else ("No code found", "No function in these files looks like it does this.")
        return
    f = functions[clause.function]
    seen = calls.get(f.name, [])
    clause.tests = sorted({c[0] for c in seen})
    at = f.params.index(clause.param) if clause.param in f.params else 0
    clause.tried = sorted({c[1][at] for c in seen if len(c[1]) > at and isinstance(c[1][at], (int, float))})
    if given is None and not clause.op:
        vague = VAGUE.search(clause.text)
        clause.status = "Needs a person"
        clause.why = f"“{vague.group()}” has no measure, so there's nothing to check." if vague else f"It seems to be about {f.name}, but it doesn't state a limit this tool can turn into cases."
        return
    if given is None and clause.when == NOTHING:
        clause.status, clause.why = "Needs a person", f"It gives a limit of {shown(clause.limit)} but not what should happen there."
        return
    if given is None:
        whole = clause.limit == int(clause.limit) and all(isinstance(v, int) for v in clause.tried)
        step = 1 if whole else 0.01
        template = next((list(c[1]) for c in seen if len(c[1]) == len(f.params)), None)
        if template is None and len(f.params) > 1:
            clause.status, clause.why = "Needs a person", f"{f.name} takes {len(f.params)} values and no existing test shows what to use for the others."
            return
        for value in (clause.limit - step, clause.limit, clause.limit + step):
            value = int(value) if whole else round(value, 2)
            inside = TESTS[clause.op](value, clause.limit)
            args = [*(template or [0])]
            args[at] = value
            want = clause.when if inside else clause.other if clause.other != NOTHING else None
            clause.checks.append({"requirement": clause.id, "function": f.name, "arguments": args, "expect": want if want is not None else f"not {shown(clause.when)}"})
    else:
        clause.checks = given
    walker = Walker(functions, constants)
    failed = []
    for check in clause.checks:
        try:
            got = walker.call(f.name, list(check["arguments"]))
        except Raised as error:
            got = error
        except Unknown as error:
            clause.status, clause.why, clause.checks = "Needs a person", f"{f.name} can't be followed safely: {error}.", []
            return
        except (TypeError, ValueError, KeyError, IndexError, RecursionError) as error:
            got = Raised(type(error).__name__)
        want = check["expect"]
        ok = not same(got, clause.when if want == f"not {shown(clause.when)}" else outcome_of(want[4:])) if isinstance(want, str) and want.startswith("not ") else same(got, want)
        check["got"], check["passes"] = shown(got), bool(ok)
        if not ok:
            failed.append(check)
    boundary = [c["arguments"][at] for c in clause.checks if len(c["arguments"]) > at]
    untested = [v for v in boundary if v not in clause.tried]
    gap = f" The existing tests never try {', '.join(shown(v) for v in untested)}." if untested and clause.op else ""
    if failed:
        c = failed[0]
        clause.status = "Fails"
        clause.why = f"{f.name}({', '.join(shown(a) for a in c['arguments'])}) gave {c['got']}. The requirement says {shown(c['expect']) if not isinstance(c['expect'], str) else c['expect']}." + gap
    else:
        clause.status, clause.why = "Holds", f"All {len(clause.checks)} cases around the limit pass." + gap


def outcome_of(text: str) -> Any:
    try:
        return float(text)
    except ValueError:
        return text


class SpecWitness(Tool):
    slug = "specwitness"
    name = "SpecWitness"
    tagline = "Turn written requirements into checks at the boundary, and see which ones the code fails."
    sample = "Six requirements for a small shop's pricing code, the code, and its tests, which all pass"
    models = ("embed",)
    method = ("Sentence embeddings pair each requirement with the function it is about",
              "Limits such as “50 or more” are read with fixed patterns and turned into three cases around the limit. A small interpreter walks the function for each case. Nothing is imported or executed by Python")
    untested = "Real projects, classes and methods, requirements with two conditions at once, dates and text limits, and languages other than Python"
    inputs = [Input("code", "Code and its tests", ".py", "Python files. Tests are the ones named test_something.py.", multiple=True), Input("spec", "Requirements", ".md,.txt", "One requirement on each line."),
              Input("checks", "Edited checks", ".json", "A checks.json from an earlier run, after you've changed it.", required=False)]
    cases = [
        Case("sample", "Tests pass, a requirement doesn't", "Delivery should be free from 50. The tests try 20 and 80, and both pass. Nobody tried 50.", r"^1 of 6 requirements fails"),
        Case("tricky", "Requirements nobody could test", "Every line is a wish, such as “quick” or “friendly”. The honest answer is to hand them back.", r"^No requirement here could be checked"),
    ]
    edit = Edit("code", "if total > FREE_DELIVERY_FROM:", "if total >= FREE_DELIVERY_FROM:", "Fix the comparison in delivery_fee.", r"^No requirement fails")
    limits = ["It checks limits written as numbers, such as “at least 10” or “under 5”. Anything else is handed to a person.", "The pairing of requirement and function is a best guess. Check the “about” column before trusting a result.",
              "The interpreter follows plain functions only. Code with imports, classes, files or network calls is left alone and reported as such.", "Passing at the limit doesn't prove the requirement. It shows the three cases nearest the limit."]

    def fixture(self, folder: Path) -> Files:
        return shop(folder, False)

    def case(self, folder: Path, key: str) -> Files:
        return shop(folder, True)

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        ctx.step("Reading the requirements and the code", 0.1)
        clauses = read_spec(files["spec"][0])
        functions, constants, calls, notes = read_code(files["code"])
        if not functions:
            raise UserError("There are no functions in these files to check the requirements against.")
        ctx.step("Pairing requirements with functions", 0.4)
        match(clauses, functions)
        edited: dict[str, list[dict[str, Any]]] = {}
        if files.get("checks"):
            try:
                for check in json.loads(files["checks"][0].read_text("utf-8"))["checks"]:
                    if check.get("function") in functions and isinstance(check.get("arguments"), list):
                        edited.setdefault(str(check.get("requirement")), []).append({k: check.get(k) for k in ("requirement", "function", "arguments", "expect")})
            except (ValueError, KeyError, TypeError):
                raise UserError("The edited checks file isn't a checks.json from this tool.") from None
        ctx.step("Trying each requirement at its limit", 0.7)
        for clause in clauses:
            if clause.id in edited:
                clause.function = edited[clause.id][0]["function"]
                clause.param = clause.param if clause.param in functions[clause.function].params else (functions[clause.function].params or [""])[0]
            judge(clause, functions, constants, calls, edited.get(clause.id))
        old = [(t, f, args, want) for f, seen in calls.items() for t, args, want, how in seen if how]
        walker, passing = Walker(functions, constants), 0
        for _, f, args, want in old:
            try:
                passing += walker.call(f, args) == want
            except (Unknown, Raised, TypeError, ValueError):
                pass
        count = lambda status: sum(c.status == status for c in clauses)
        fails, holds, people = count("Fails"), count("Holds"), count("Needs a person") + count("No code found")
        if fails:
            first = next(c for c in clauses if c.status == "Fails")
            headline = f"{fails} of {len(clauses)} requirements fail{'s' if fails == 1 else ''} at {'its' if fails == 1 else 'their'} limit. {first.id}: {first.why} {holds} hold{'s' if holds == 1 else ''} and {people} {'is' if people == 1 else 'are'} left for a person."
        elif holds:
            headline = f"No requirement fails. {holds} hold{'s' if holds == 1 else ''} at {'its' if holds == 1 else 'their'} limit and {people} {'is' if people == 1 else 'are'} left for a person."
        else:
            headline = f"No requirement here could be checked. All {len(clauses)} are left for a person, each with the reason."
        doubts = notes + [f"{c.id} “{c.text}”: {c.why}" for c in clauses if c.status in ("Fails", "Needs a person", "No code found")][:12] + [
            f"{c.id} is paired with {c.function} on a weak match. Check that it's the right function." for c in clauses if c.checks and c.sure < 0.45]
        where = lambda c: f"{c.function} ({functions[c.function].path}, line {functions[c.function].line})" if c.function else ""
        rows = [[c.id, c.text, where(c), ", ".join(t.split("::")[1] for t in c.tests) or ("None" if c.function else ""), c.status, c.why] for c in clauses]
        cases = [[k["requirement"], f"{k['function']}({', '.join(shown(a) for a in k['arguments'])})", shown(k["expect"]), k.get("got", ""), "Pass" if k.get("passes") else "Fail"] for c in clauses for k in c.checks]
        r.write(out / "report.html", "SpecWitness result", r.el("h1", headline),
                r.el("p", f"The existing tests make {len(old)} plain comparisons, and {passing} of them pass. The code was read and walked through, not run."), r.doubts(doubts),
                r.table(["", "Requirement", "About", "Existing tests", "Result", "Why"], rows, "Each requirement, the code it is about and the evidence"),
                r.table(["Requirement", "Case", "Should give", "Gave", ""], cases, "The cases that were tried. Edit checks.json to change them") if cases else "")
        checks = {"about": "Acceptance checks made from the requirements. Change the arguments or what to expect, then give this file back to SpecWitness to run them again. “an error” and “no error” are allowed as expectations.",
                  "checks": [{k: v for k, v in check.items() if k in ("requirement", "function", "arguments", "expect")} for c in clauses for check in c.checks]}
        (out / "checks.json").write_text(json.dumps(checks, indent=1, ensure_ascii=False), "utf-8")
        with (out / "trace.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            csv.writer(handle).writerows([["Id", "Requirement", "About", "Existing tests", "Result", "Why"], *rows])
        data = {"requirements": [{"id": c.id, "text": c.text, "line": c.line, "function": c.function, "match": round(c.sure, 2), "tests": c.tests, "status": c.status, "why": c.why, "checks": c.checks} for c in clauses],
                "existing_tests": {"comparisons": len(old), "passing": passing}}
        (out / "results.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), "utf-8")
        return Result(headline, [("Requirements", str(len(clauses))), ("Fail at the limit", str(fails)), ("Hold at the limit", str(holds)), ("Left for a person", str(people)), ("Cases tried", str(len(cases))),
                                 ("Existing tests", f"{passing} of {len(old)} comparisons pass")], doubts, ["checks.json", "trace.csv", "results.json", "report.html"], data=data)

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        ours, plain = [0, 0, 0, 0], [0, 0, 0, 0]
        totals = [0, 0, 0, 0]
        for seed in range(40, 46):
            files, want = generated(work / str(seed), seed)
            clauses = read_spec(files["spec"][0])
            functions, constants, calls, _ = read_code(files["code"])
            match(clauses, functions)
            walker = Walker(functions, constants)
            broken_tests = set()
            for f, seen in calls.items():
                for _, args, expect, how in seen:
                    if how and walker.call(f, args) != expect:
                        broken_tests.add(f)
            for clause in clauses:
                judge(clause, functions, constants, calls)
                truth = want[clause.text]
                by_name = max(functions, key=lambda n: len(words(n) & words(clause.text)))
                totals[0] += truth["bug"]
                totals[1] += truth["function"] != "" and not truth["bug"]
                totals[2] += truth["function"] == ""
                totals[3] += truth["function"] != ""
                for tally, fails, person, picked in ((ours, clause.status == "Fails", clause.status in ("Needs a person", "No code found"), clause.function), (plain, by_name in broken_tests, False, by_name)):
                    tally[0] += truth["bug"] and fails and picked == truth["function"]
                    tally[1] += truth["function"] != "" and not truth["bug"] and fails
                    tally[2] += truth["function"] == "" and person
                    tally[3] += truth["function"] != "" and picked == truth["function"]
        show = lambda t: {"planted_off_by_one_faults_found": f"{t[0]} of {totals[0]}", "correct_code_wrongly_failed": f"{t[1]} of {totals[1]}", "vague_or_unrelated_requirements_left_for_a_person": f"{t[2]} of {totals[2]}",
                          "requirements_paired_with_the_right_function": f"{t[3]} of {totals[3]}"}
        return {"what": "Six generated projects, each with eight functions, eight requirements worded in one of two ways, and three lines that are vague or about nothing in the code. About a third of the functions have an off-by-one "
                        "fault at the limit. Each project's own tests avoid the limit, so they all pass.",
                "specwitness": show(ours), "baseline": {"method": "Run the project's existing tests, and pair each requirement with the function whose name shares most words with it", **show(plain)}}


SHOP = '''"""Pricing rules for a small shop."""

FREE_DELIVERY_FROM = 50
DELIVERY = 4.95


def delivery_fee(total):
    """What delivery costs for a basket worth this much."""
    if total > FREE_DELIVERY_FROM:
        return 0
    return DELIVERY


def bulk_discount(quantity):
    """Percent taken off when many items are ordered."""
    if quantity >= 10:
        return 15
    return 0


def check_quantity(quantity):
    """Refuse orders for too many of one item."""
    if quantity < 1:
        raise ValueError("order at least one")
    if quantity > 99:
        raise ValueError("too many")
    return quantity


def loyalty_points(total):
    """Points a customer earns on an order."""
    return int(total) // 10
'''
SHOP_TESTS = '''from pricing import bulk_discount, check_quantity, delivery_fee, loyalty_points


def test_delivery():
    assert delivery_fee(20) == 4.95
    assert delivery_fee(80) == 0


def test_discount():
    assert bulk_discount(9) == 0
    assert bulk_discount(10) == 15


def test_quantity():
    assert check_quantity(5) == 5


def test_points():
    assert loyalty_points(45) == 4
'''
SHOP_SPEC = """# What the shop's pricing must do

- Delivery is free for orders of 50 or more. Otherwise it costs 4.95.
- Orders of 10 items or more get a 15 percent discount.
- A quantity above 99 is rejected.
- Customers earn 1 point for every 10 spent.
- Checkout should feel quick and friendly.
- Gift cards can't be used to buy other gift cards.
"""
WISHES = """- Checkout should feel quick and friendly.
- Prices must be shown clearly.
- The discount should be reasonable for large orders.
- Delivery has to be fast.
"""


def shop(folder: Path, wishes: bool) -> Files:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in (("pricing.py", SHOP), ("test_pricing.py", SHOP_TESTS), ("requirements.md", WISHES if wishes else SHOP_SPEC)):
        (folder / name).write_text(text, "utf-8")
    return {"code": [folder / "pricing.py", folder / "test_pricing.py"], "spec": [folder / "requirements.md"]}


# name, parameter, docstring, comparison in the code, what it gives inside and outside, and two ways to write the requirement
RULES = [
    ("shipping_fee", "total", "What shipping costs for a basket.", ">=", "0", "{f}", ["Shipping is free for baskets of {n} or more. Otherwise it costs {f}.", "Baskets of at least {n} ship free. Otherwise shipping costs {f}."]),
    ("bulk_discount", "quantity", "Percent off for big orders.", ">=", "{f}", "0", ["Orders of {n} items or more get a {f} percent discount.", "Buying at least {n} items earns a discount of {f} percent."]),
    ("check_quantity", "quantity", "Refuse orders that are too big.", ">", "raise", "quantity", ["A quantity above {n} is rejected.", "Ordering more than {n} units at once is not allowed."]),
    ("can_rent", "age", "Whether a driver is old enough to rent a car.", ">=", "True", "False", ["Drivers aged {n} or older are allowed to rent a car.", "Renting a car is allowed for a driver of at least {n} years of age."]),
    ("late_fee", "days", "The fee for returning a book late.", ">", "{f}", "0", ["Books returned more than {n} days late pay a fee of {f}. Otherwise the fee is 0.", "A late fee of {f} is charged for books over {n} days late. Otherwise the fee is 0."]),
    ("check_password", "length", "Refuse passwords that are too short.", "<", "raise", "length", ["Passwords shorter than {n} characters are rejected.", "A password of fewer than {n} characters is not accepted."]),
    ("plan_price", "seats", "What a team pays each month.", "<=", "0", "{f}", ["Teams of up to {n} seats are free. Otherwise the plan costs {f}.", "The plan is free for a team of {n} seats or fewer. Otherwise it costs {f}."]),
    ("overtime_rate", "hours", "The pay rate for a week's hours.", ">", "{f}", "1", ["Weeks of more than {n} hours are paid at a rate of {f}.", "Working over {n} hours in a week is paid at a rate of {f}."]),
]
NOISE = ["The checkout should feel fast.", "Error messages must be friendly.", "Big orders should be handled appropriately.", "Invoices are kept for seven years.", "Staff can see who changed a price.", "The site should look modern.",
         "Refunds should be easy to request.", "Managers approve unusual discounts."]
FLIP = {">=": ">", ">": ">=", "<=": "<", "<": "<="}


def generated(folder: Path, seed: int) -> tuple[Files, dict[str, dict[str, Any]]]:
    rng = random.Random(seed)
    folder.mkdir(parents=True, exist_ok=True)
    code, tests, spec, want = ['"""Generated rules."""\n'], [], [], {}
    for name, param, doc, op, inside, outside, wordings in RULES:
        n, f = rng.choice([5, 8, 10, 12, 18, 21, 25, 30, 40, 60]), rng.choice([2, 3, 5, 15, 20])
        bug = rng.random() < 0.35
        give = lambda v: f'raise ValueError("{name}")' if v == "raise" else f"return {v.replace('{f}', str(f))}"
        code.append(f'\ndef {name}({param}):\n    """{doc}"""\n    if {param} {FLIP[op] if bug else op} {n}:\n        {give(inside)}\n    {give(outside)}\n')
        far = [n + 7, max(0, n - 4)]
        for value in far:
            hit = TESTS[op](value, n)
            result = inside if hit else outside
            if result != "raise":
                tests.append(f"    assert {name}({value}) == {str(value) if result == param else result.replace('{f}', str(f))}")
        text = wordings[seed % 2].replace("{n}", str(n)).replace("{f}", str(f))
        spec.append(text)
        want[text] = {"function": name, "bug": bug}
    for text in rng.sample(NOISE, 3):
        spec.append(text)
        want[text] = {"function": "", "bug": False}
    rng.shuffle(spec)
    (folder / "rules.py").write_text("\n".join(code), "utf-8")
    (folder / "test_rules.py").write_text("from rules import *\n\n\ndef test_far_from_the_limits():\n" + "\n".join(tests) + "\n", "utf-8")
    (folder / "requirements.md").write_text("\n".join(f"- {s}" for s in spec) + "\n", "utf-8")
    return {"code": [folder / "rules.py", folder / "test_rules.py"], "spec": [folder / "requirements.md"]}, want
