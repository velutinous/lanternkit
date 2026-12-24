"""SmallestFit: learn from your own evaluation runs which prompts the smallest model can handle, and say when none can.

It reads a file of results you already have. It never calls a model.
"""
from __future__ import annotations

import csv
import hashlib
import json
import random
import re
from pathlib import Path
from typing import Any

import numpy as np

from .. import models
from ..core import report as r
from ..core import tables
from ..core.tool import Case, Ctx, Edit, Files, Input, Option, Result, Tool, UserError

NAMES = {"prompt": ("prompt", "input", "question", "task", "text"), "model": ("model", "modelname", "system"), "quality": ("quality", "score", "pass", "passed", "correct", "grade"),
         "seconds": ("seconds", "latency", "time", "latencyseconds", "latencys", "secs"), "ms": ("ms", "latencyms", "milliseconds"), "size": ("size", "params", "parameters", "sizeb", "paramsb"), "cost": ("cost", "price", "costusd")}
SURE = 0.75  # how likely a model must be to meet the target before the router sends a prompt to it


def read_runs(path: Path) -> tuple[list[str], list[str], np.ndarray, np.ndarray, dict[str, float], dict[str, float] | None, list[str]]:
    table = tables.read(path, 400_000)
    squash = [re.sub(r"[^a-z]", "", h.lower()) for h in table.header]
    at = {key: next((i for name in names for i, h in enumerate(squash) if h == name), None) for key, names in NAMES.items()}
    if None in (at["prompt"], at["model"], at["quality"]) or at["seconds"] is None and at["ms"] is None:
        raise UserError(f"{path.name} needs four columns: prompt, model, quality and seconds. It has: {', '.join(table.header)}.")
    runs: dict[str, dict[str, tuple[float, float]]] = {}
    sizes: dict[str, list[float]] = {}
    costs: dict[str, list[float]] = {}
    for row in table.rows:
        row = [*row, *[""] * (len(table.header) - len(row))]
        prompt, model, mark = row[at["prompt"]].strip(), row[at["model"]].strip(), row[at["quality"]].strip().lower()
        quality = 1.0 if mark in ("pass", "passed", "true", "yes", "correct") else 0.0 if mark in ("fail", "failed", "false", "no", "wrong") else tables.as_number(mark)
        took = tables.as_number(row[at["seconds"]]) if at["seconds"] is not None else (tables.as_number(row[at["ms"]]) or 0) / 1000
        if not prompt or not model or quality is None or took is None:
            continue
        runs.setdefault(prompt, {})[model] = (quality, took)
        for key, store in (("size", sizes), ("cost", costs)):
            value = tables.as_number(row[at[key]]) if at[key] is not None else None
            if value is not None:
                store.setdefault(model, []).append(value)
    names = sorted({m for by in runs.values() for m in by})
    if len(names) < 2:
        raise UserError("The runs need at least two models to choose between.")
    whole = [p for p, by in runs.items() if len(by) == len(names)]
    notes = [f"{len(runs) - len(whole)} prompts were left out because not every model was run on them."] if len(whole) < len(runs) else []
    if len(whole) < 40:
        raise UserError(f"Only {len(whole)} prompts have a result from every model. The router needs at least 40 to learn from and be tested on.")
    took = np.array([[runs[p][m][1] for m in names] for p in whole])
    if all(m in sizes for m in names):
        size = {m: float(np.median(sizes[m])) for m in names}
    else:
        size = {m: float(np.median(took[:, k])) for k, m in enumerate(names)}
        notes.append("There's no size column, so “smallest” means fastest on average.")
    order = sorted(names, key=lambda m: size[m])
    quality = np.array([[runs[p][m][0] for m in order] for p in whole])
    took = np.array([[runs[p][m][1] for m in order] for p in whole])
    cost = {m: float(np.mean(costs[m])) for m in order} if all(m in costs for m in order) else None
    return whole, order, quality, took, size, cost, notes


class Router:
    """One small logistic model per language model: will it meet the quality target on this prompt?"""

    def __init__(self, prompts: list[str], met: np.ndarray, usable: list[bool]):
        vectors = models.embed(prompts)
        self.mean = vectors.mean(axis=0)
        parts = np.linalg.svd(vectors - self.mean, full_matrices=False)[2][: min(16, len(prompts) - 1)]
        self.parts, self.usable = parts, usable
        self.scale = ((vectors - self.mean) @ parts.T).std(axis=0) + 1e-9
        x = self.features(prompts, vectors)
        self.weights = np.array([fit(x, met[:, k]) for k in range(met.shape[1])])

    def features(self, prompts: list[str], vectors: np.ndarray | None = None) -> np.ndarray:
        vectors = models.embed(prompts) if vectors is None else vectors
        return np.column_stack([np.ones(len(prompts)), ((vectors - self.mean) @ self.parts.T) / self.scale, [np.log1p(len(p.split())) - 3 for p in prompts]])

    def chances(self, prompts: list[str]) -> np.ndarray:
        return 1 / (1 + np.exp(-self.features(prompts) @ self.weights.T))

    def choose(self, chances: np.ndarray) -> list[int]:
        """The smallest usable model that is likely enough to meet the target, or -1 for none."""
        return [next((k for k in range(chances.shape[1]) if self.usable[k] and row[k] >= SURE), -1) for row in chances]


def fit(x: np.ndarray, y: np.ndarray, l2: float = 0.0) -> np.ndarray:
    l2 = l2 or 0.05 * len(x)  # a strong pull towards “not sure”, so a few lucky results don't make a rule
    w = np.zeros(x.shape[1])
    keep = np.eye(x.shape[1]) * l2
    keep[0, 0] = 0
    for _ in range(30):
        p = 1 / (1 + np.exp(-x @ w))
        step = np.linalg.solve(x.T @ (x * (p * (1 - p))[:, None]) + keep + 1e-6 * np.eye(x.shape[1]), x.T @ (p - y) + keep @ w)
        w -= step
        if np.abs(step).max() < 1e-6:
            break
    return w


def held_out(prompt: str, share: float) -> bool:
    return int(hashlib.sha256(prompt.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF < share


def score(picks: list[int], ok: np.ndarray, size: list[float], took: np.ndarray, cost: list[float] | None) -> dict[str, Any]:
    sent = [(n, k) for n, k in enumerate(picks) if k >= 0]
    none = [n for n, k in enumerate(picks) if k < 0]
    out = {"sent": len(sent), "met": sum(bool(ok[n, k]) for n, k in sent), "none_sent": len(none), "rightly_none": sum(not ok[n].any() for n in none),
           "average_size": float(np.mean([size[k] for _, k in sent])) if sent else 0.0, "average_seconds": float(np.mean([took[n, k] for n, k in sent])) if sent else 0.0}
    if cost:
        out["total_cost"] = float(sum(cost[k] for _, k in sent))
    return out


def learn(prompts: list[str], order: list[str], quality: np.ndarray, took: np.ndarray, size: dict[str, float], cost: dict[str, float] | None, target: float, limit: float, test: list[bool]) -> dict[str, Any]:
    train = [n for n, t in enumerate(test) if not t]
    rest = [n for n, t in enumerate(test) if t]
    usable = [bool(np.percentile(took[train, k], 90) <= limit) for k in range(len(order))]
    router = Router([prompts[n] for n in train], (quality[train] >= target).astype(float), usable)
    ok = (quality >= target) & (took <= limit)
    chances = router.chances([prompts[n] for n in rest])
    picks = router.choose(chances)
    sizes, costs = [size[m] for m in order], [cost[m] for m in order] if cost else None
    table = {"Router": score(picks, ok[rest], sizes, took[rest], costs)}
    for k, m in enumerate(order):
        table[f"Always {m}"] = score([k] * len(rest), ok[rest], sizes, took[rest], costs)
    table["Perfect hindsight"] = score([next((k for k in range(len(order)) if ok[n, k]), -1) for n in rest], ok[rest], sizes, took[rest], costs)
    return {"router": router, "usable": usable, "rest": rest, "train": train, "picks": picks, "chances": chances, "ok": ok, "table": table}


class SmallestFit(Tool):
    slug = "smallestfit"
    name = "SmallestFit"
    tagline = "Send each prompt to the smallest model that will do, and know when none will."
    sample = "Results of three made-up local models on 256 prompts, from one-word answers to problems none of them can solve"
    models = ("embed",)
    method = ("Sentence embeddings describe each prompt. One small logistic model per language model predicts whether it will meet your target",
              "Targets, the time limit, the held-out split and every count in the comparison are fixed arithmetic on your recorded results")
    untested = "Real evaluation runs, more than a handful of models, quality scores from an AI judge, and prompts unlike any in the runs"
    inputs = [Input("runs", "Evaluation runs", ".csv,.xlsx", "One row for each prompt and model: prompt, model, quality (0 to 1, or pass and fail), seconds. A size or cost column is used if it's there."),
              Input("new", "Prompts to route", ".txt", "One prompt on each line.", required=False)]
    options = [Option("quality", "Quality a result must reach", "number", 0.8, help="On the same scale as your quality column."), Option("seconds", "Slowest acceptable answer, in seconds", "number", 10),
               Option("share", "Share of prompts kept back for testing", "number", 0.3)]
    cases = [
        Case("sample", "Three models, four kinds of prompt", "Easy prompts go to the small model and hard ones to the large. Some prompts nobody can answer, and the router should send those nowhere.", r"^The router met the target on \d+ of the \d+ held-out prompts it sent"),
        Case("tricky", "Runs where every model does badly", "The scores are low across the board. The honest result is that nothing here is worth routing to.", r"^No model here"),
        Case("tight", "A time limit the large model can't keep", "With four seconds allowed, the large model is too slow, so its prompts have nowhere to go.", r"too slow", options={"seconds": 4}),
    ]
    edit = Edit("new", "Is this review positive or negative: 'Arrived quickly and works well.'", "What will the exact closing price of Halden Tools shares be tomorrow?", "Swap an easy prompt for one no model can answer.", r"1 of 3 new prompts has no model")
    limits = ["It only knows the prompts in your runs. A new kind of prompt gets a guess, and the guess can be wrong.", "It trusts your quality scores. If they were marked badly, so is the router.",
              "It never calls a model, paid or free. Costs are shown only if your file has a cost column.", "The held-out prompts are a random share of your file, so similar wording can sit on both sides."]

    def fixture(self, folder: Path) -> Files:
        return made_up(folder, 0, 1.0)

    def case(self, folder: Path, key: str) -> Files:
        return made_up(folder, 0, 0.25 if key == "tricky" else 1.0)

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        ctx.step("Reading the runs", 0.1)
        prompts, order, quality, took, size, cost, notes = read_runs(files["runs"][0])
        target, limit, share = float(opts["quality"]), float(opts["seconds"]), min(0.6, max(0.1, float(opts["share"])))
        test = [held_out(p, share) for p in prompts]
        if sum(test) < 10 or len(test) - sum(test) < 25:
            raise UserError("There are too few prompts to keep some back for testing. Add more runs.")
        ctx.step("Training the router on the rest", 0.4)
        got = learn(prompts, order, quality, took, size, cost, target, limit, test)
        table, rest, picks = got["table"], got["rest"], got["picks"]
        mine, big = table["Router"], table[f"Always {order[-1]}"]
        slow = [m for m, fine in zip(order, got["usable"]) if not fine]
        fixed = max((k for k in table if k.startswith("Always")), key=lambda k: table[k]["met"])
        if mine["sent"] < 0.05 * len(rest):
            headline = f"No model here meets the target often enough to route to. The best fixed choice, {fixed[7:]}, meets it on {table[fixed]['met']} of {len(rest)} held-out prompts."
        else:
            headline = (f"The router met the target on {mine['met']} of the {mine['sent']} held-out prompts it sent to a model, using {mine['average_size'] / size[order[-1]]:.0%} of the largest model's size on average. "
                        f"It sent {mine['none_sent']} nowhere, and {mine['rightly_none']} of those had no model that would have met it. Always using {fixed[7:]} meets it on {table[fixed]['met']} of {len(rest)}.")
        if slow:
            headline += f" {', '.join(slow)} {'is' if len(slow) == 1 else 'are'} too slow for a {limit:g}-second limit and {'is' if len(slow) == 1 else 'are'} never chosen."
        doubts = notes + [f"The router sent “{prompts[n][:90]}” to {order[k]}, which {'took too long' if quality[n, k] >= target else 'scored ' + format(quality[n, k], '.2f')}." for n, k in zip(rest, picks) if k >= 0 and not got["ok"][n, k]][:6]
        missed = mine["none_sent"] - mine["rightly_none"]
        if missed:
            doubts.append(f"{missed} held-out prompt{'s' if missed != 1 else ''} got no model although one would have met the target.")
        ctx.step("Routing the new prompts", 0.8)
        routes = []
        if files.get("new"):
            fresh = [line.strip() for line in files["new"][0].read_text("utf-8-sig", errors="replace").splitlines() if line.strip()][:2000]
            if fresh:
                odds = got["router"].chances(fresh)
                routes = [[p, order[k] if k >= 0 else "No model", f"{row[k]:.0%}" if k >= 0 else f"best was {row.max():.0%}"] for p, k, row in zip(fresh, got["router"].choose(odds), odds)]
                lost = sum(route[1] == "No model" for route in routes)
                headline += f" {lost} of {len(routes)} new prompts {'has' if lost == 1 else 'have'} no model." if lost else f" All {len(routes)} new prompts have a model."
        heads = ["Choice", "Met the target", "Sent to a model", "Sent nowhere", "Rightly sent nowhere", "Average size", "Average seconds", *(["Total cost"] if cost else [])]
        grid = [[name, f"{t['met']} of {len(rest)}", t["sent"], t["none_sent"], t["rightly_none"], f"{t['average_size']:.3g}", f"{t['average_seconds']:.2f}", *([f"{t['total_cost']:.4g}"] if cost else [])] for name, t in table.items()]
        each = [[prompts[n], order[k] if k >= 0 else "No model", *[f"{c:.0%}" for c in row], "Yes" if k >= 0 and got["ok"][n, k] else "No model could" if k < 0 and not got["ok"][n].any() else "No",
                 next((order[j] for j in range(len(order)) if got["ok"][n, j]), "None")] for n, k, row in zip(rest, picks, got["chances"])]
        each_heads = ["Prompt", "Sent to", *[f"Chance {m} meets it" for m in order], "Met the target", "Smallest that really did"]
        r.write(out / "report.html", "SmallestFit result", r.el("h1", headline),
                r.el("p", f"Target: quality of at least {target:g}, answered within {limit:g} seconds. Trained on {len(got['train'])} prompts and tested on the {len(rest)} kept back. No model was called. Every number comes from your file."), r.doubts(doubts),
                r.table(heads, grid, "The router against always using one model, on the held-out prompts"),
                r.el("p", "“Perfect hindsight” picks the smallest model that really met the target. Nothing can beat it, and it can't be used in advance."),
                r.table(["Prompt", "Sent to", "Chance it meets the target"], routes, "Your new prompts") if routes else "",
                r.table(each_heads, each[:300], "Each held-out prompt"))
        router = got["router"]
        saved = {"about": "A SmallestFit router. Models are listed smallest first. A prompt goes to the first usable model whose chance is at least “sure”.", "models": order, "usable": got["usable"], "sure": SURE,
                 "quality_target": target, "seconds_limit": limit, "embedding": "all-MiniLM-L6-v2", "mean": router.mean.round(5).tolist(), "parts": router.parts.round(5).tolist(), "scale": router.scale.round(5).tolist(), "weights": router.weights.round(5).tolist()}
        (out / "router.json").write_text(json.dumps(saved), "utf-8")
        for name, head, body in (("tradeoff.csv", heads, grid), ("held-out.csv", each_heads, each), *([("routes.csv", ["Prompt", "Sent to", "Chance it meets the target"], routes)] if routes else [])):
            with (out / name).open("w", newline="", encoding="utf-8-sig") as handle:
                csv.writer(handle).writerows([head, *body])
        data = {"table": table, "models": order, "usable": got["usable"], "routes": routes, "held_out": len(rest), "trained_on": len(got["train"])}
        return Result(headline, [("Models, smallest first", ", ".join(order)), ("Prompts", str(len(prompts))), ("Kept back for testing", str(len(rest))), ("Router met the target", f"{mine['met']} of {mine['sent']} sent"),
                                 (f"Always {order[-1]}", f"{big['met']} of {len(rest)}"), ("Perfect hindsight", f"{table['Perfect hindsight']['met']} of {len(rest)}")], doubts,
                      ["tradeoff.csv", "held-out.csv", *(["routes.csv"] if routes else []), "router.json", "report.html"], data=data)

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        tally: dict[str, list[float]] = {}
        total = 0
        for seed in (21, 22, 23):
            files = made_up(work / str(seed), seed, 1.0)
            prompts, order, quality, took, size, cost, _ = read_runs(files["runs"][0])
            test = [any(prompt.startswith(start) for start in UNSEEN) for prompt in prompts]  # whole kinds of wording the router never trained on
            got = learn(prompts, order, quality, took, size, cost, 0.8, 10, test)
            rest, ok = got["rest"], got["ok"]
            words = np.array([len(p.split()) for p in prompts])
            cuts = np.percentile(words[got["train"]], [100 / len(order) * k for k in range(1, len(order))])
            by_length = [int(np.searchsorted(cuts, words[n])) for n in rest]
            total += len(rest)
            for name, picks in (("router", got["picks"]), ("by_length", by_length), *[(f"always_{m}", [k] * len(rest)) for k, m in enumerate(order)]):
                t = tally.setdefault(name, [0, 0, 0, 0.0])
                for n, k in zip(rest, picks):
                    t[0] += bool(ok[n, k]) if k >= 0 else not ok[n].any()
                    t[1] += k >= 0 and not ok[n, k]
                    t[2] += k < 0 and bool(ok[n].any())
                    t[3] += size[order[k]] if k >= 0 else 0
        show = lambda t: {"right_outcomes": f"{t[0]} of {total}", "sent_to_a_model_that_missed_the_target": t[1], "sent_nowhere_though_a_model_could": t[2], "model_size_used_in_total": round(t[3])}
        return {"what": "Three generated sets of runs. The router is tested only on eight ways of wording a prompt that it never saw in training, two for each kind of difficulty. A right outcome is a model that met the target "
                        "(quality 0.8 within 10 seconds), or no model when none could. How cautious the router is was set on other generated sets, holding out different wordings. On wording it has never seen it plays safe: it rarely picks a model that fails, and it leaves more prompts unanswered.",
                "smallestfit": show(tally["router"]),
                "baseline": {"method": "Choose by prompt length: the shortest third to the smallest model, and so on. Always using one model is listed too", **show(tally["by_length"]),
                             **{name: show(t) for name, t in tally.items() if name.startswith("always_")}}}


FILLS = {"review": ["Arrived quickly and works well.", "The handle snapped on day two.", "Does what it says, nothing more.", "Brilliant, I bought a second one.", "Late, damaged and no reply from support.", "Fine for the price.", "Too loud to use at night.", "Exactly as pictured."],
         "word": ["shelf", "analysis", "child", "bus", "leaf", "criterion", "potato", "mouse"], "company": ["Halden Tools", "Brightside Wholesale", "Fenwick Rail", "Oakmere Foods", "Tallis Energy", "Marlow Print", "Quill Bank", "Pendle Air"],
         "day": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday", "weekend"], "place": ["Kestrel House", "Harbour Road", "Mill Lane", "Abbey Court", "Station Square", "Fern Hill", "Bridge Street", "Long Acre"],
         "ticket": ["The printer on floor two jams on every third page since the tray was replaced, and the engineer's visit last week changed nothing.", "A customer was charged twice for one order and has written three times without an answer.",
                    "Sign-in fails on the phone app after the update but works in the browser, for about a third of staff.", "The shared calendar shows meetings an hour late for everyone in the Lisbon office.",
                    "Exports from the stock system have lost their leading zeros since Monday and the warehouse can't match them.", "The door badge reader rejects new starters until their second day.",
                    "Video calls drop when more than six people join from the meeting room.", "Scanned invoices arrive as blank pages roughly once a day."],
         "pair": ["a backup and an archive", "latency and throughput", "a refund and a credit", "a virus and a bacterium", "weather and climate", "a mean and a median", "a lease and a licence", "speed and velocity"],
         "n": ["12", "18", "24", "30", "36", "45", "50", "64"], "m": ["5", "7", "8", "9", "11", "13", "15", "20"], "j": ["120", "250", "400", "640", "900", "1200", "1500", "2000"],
         "conj": ["Collatz", "Goldbach", "twin prime", "Riemann", "abc", "Legendre", "Erdős–Straus", "Hodge"]}
KINDS = {"easy": ["Is this review positive or negative: '{review}'", "Does this message ask for money back, yes or no: '{review}'", "Give the plural of the word {word}.", "Spell the word {word} backwards.",
                  "How many words are in this sentence: '{review}'", "Which day comes after {day}?", "Write the word {word} in capital letters.", "Is {n} bigger than {m}? Answer yes or no."],
         "middling": ["Summarise this support ticket in two sentences: {ticket}", "Write a polite reply to the person who sent this, saying we are looking into it: {ticket}", "Explain the difference between {pair} in a short paragraph.",
                      "List the facts in this ticket as bullet points, without adding any: {ticket}", "Rewrite this so a ten-year-old could follow it: {ticket}", "Suggest three likely causes for this problem, most likely first: {ticket}",
                      "Turn this complaint into a calm, clear note for the team that owns it: {ticket}", "Write a short heading and a one-line summary for this report: {ticket}"],
         "hard": ["A tank fills at {n} litres a minute and drains at {m}. Starting empty, after how many minutes does it hold {j} litres? Show each step and check the answer.",
                  "Three suppliers quote {n}, {m} and {m}.50 per unit with different minimum orders and delivery fees. Work out the cheapest for {j} units and explain why, step by step.",
                  "Derive the monthly payment on a loan of {j} thousand at {m} percent over {n} years, then check it with a second method.",
                  "Plan a database migration that splits a table of {j} million rows with no downtime, step by step, with a way back at every step.",
                  "Write a Python function that merges overlapping date ranges, including ranges that only touch, and give {m} tests that cover the edge cases.",
                  "Compare two ways of sorting {j} million nearly sorted records and justify the choice with complexity arguments.",
                  "Given {m} constraints on a weekly rota for {n} people, describe an algorithm that finds a valid schedule or proves there is none, and argue that it is correct.",
                  "A train leaves at {n} kilometres an hour and another follows {m} minutes later at {j} kilometres an hour. When and where do they meet? Show the algebra."],
         "impossible": ["What will the exact closing price of {company} shares be tomorrow?", "Give the winning lottery numbers for next {day}.", "Prove or disprove the {conj} conjecture in full.",
                        "Tell me exactly how many people are inside {place} right now.", "What did the {company} board decide in its closed meeting this morning?", "Name the customer who will cancel their {company} account next {day}.",
                        "Which horse will win the first race at {place} next {day}?", "What is the exact temperature in the kitchen at {place} at this moment?"]}
UNSEEN = ["Is {n} bigger", "Write the word", "Turn this complaint", "Write a short heading", "Given {m} constraints", "A train leaves", "Which horse", "What is the exact temperature"]
UNSEEN = [u.split("{")[0] for u in UNSEEN]
ODDS = {"easy": (0.95, 0.97, 0.98), "middling": (0.3, 0.92, 0.96), "hard": (0.04, 0.35, 0.92), "impossible": (0.02, 0.05, 0.12)}
PRETEND = [("tiny-1b", 1, 0.4, 0.01), ("mid-7b", 7, 1.5, 0.03), ("large-30b", 30, 3.6, 0.06)]


def made_up(folder: Path, seed: int, luck: float) -> Files:
    """Pretend results for three pretend models. Nothing was run to make them."""
    rng = random.Random(seed)
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for kind, templates in KINDS.items():
        for template in templates:
            for n in range(8):
                prompt = re.sub(r"\{(\w+)\}", lambda m: FILLS[m.group(1)][(n + seed + len(m.group(1)) * 3) % 8], template)  # noqa: B023
                for (model, size, base, per_word), chance in zip(PRETEND, ODDS[kind]):
                    good = rng.random() < chance * luck
                    rows.append([prompt, model, size, f"{rng.uniform(0.82, 1.0) if good else rng.uniform(0.15, 0.7):.2f}", f"{(base + per_word * len(prompt.split())) * rng.lognormvariate(0, 0.15):.2f}"])
    with (folder / "runs.csv").open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows([["prompt", "model", "size", "quality", "seconds"], *rows])
    (folder / "new-prompts.txt").write_text("Is this review positive or negative: 'Arrived quickly and works well.'\nSummarise this support ticket in two sentences: The lift alarm rings in the post room instead of at the front desk.\n"
                                            "Derive the monthly payment on a loan of 300 thousand at 6 percent over 25 years, then check it with a second method.\n", "utf-8")
    return {"runs": [folder / "runs.csv"], "new": [folder / "new-prompts.txt"]}
