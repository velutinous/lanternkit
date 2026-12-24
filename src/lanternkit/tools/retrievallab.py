"""RetrievalLab: why a document Q&A system got an answer wrong, and which way of searching would have found it."""
from __future__ import annotations

import csv
import json
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .. import models
from ..core import report as r
from ..core import tables
from ..core.tool import Case, Ctx, Edit, Files, Input, Result, Tool, UserError
from .casecompass import Keywords, words

NAMES = {"question": ("question", "questions", "query", "prompt"), "answer": ("answer", "expected", "expectedanswer", "truth", "label"), "source": ("source", "document", "doc", "file", "expectedsource"),
         "given": ("givenanswer", "systemanswer", "response", "output", "generated", "modelanswer"), "cited": ("cited", "citation", "citedsource", "reference")}
DECLINED = re.compile(r"(?i)\b(couldn'?t|could not|cannot|can'?t|don'?t|do not|unable|no (information|answer|mention)|not (find|found|sure|know|stated|mentioned))\b")
PIECES = ["Fixed pieces of 50 words", "Overlapping pieces of 50 words", "One piece per paragraph"]
SEARCHES = ["Keywords", "Meaning", "Both", "Both, then reread the top ten"]
KINDS = ["Missing source", "Poor retrieval", "Unsupported answer", "Fine"]


@dataclass
class Piece:
    doc: str
    start: int  # first and last line, counted from 1
    end: int
    text: str


def plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w:.%]+", " ", text.lower()).split()).strip(". ")


def numbers(text: str) -> set[str]:
    return {n.rstrip(".") for n in re.findall(r"\d+(?:[.:]\d+)?", text)}


def paragraphs(name: str, text: str) -> list[Piece]:
    out, block, first = [], [], 0
    for n, line in enumerate([*text.splitlines(), ""], 1):
        if line.strip() and not line.lstrip().startswith("#"):
            first = first or n
            block.append(line.strip())
        elif block:
            out.append(Piece(name, first, n - 1, " ".join(block)))
            block, first = [], 0
    return out


def windows(name: str, text: str, size: int, step: int) -> list[Piece]:
    spots = [(w, n) for n, line in enumerate(text.splitlines(), 1) if not line.lstrip().startswith("#") for w in line.split()]
    return [Piece(name, spots[i][1], spots[min(len(spots), i + size) - 1][1], " ".join(w for w, _ in spots[i: i + size])) for i in range(0, max(1, len(spots) - (size - step)), step)]


class Vectors:
    """Embeds each text once, however many setups ask for it."""

    def __init__(self) -> None:
        self.known: dict[str, np.ndarray] = {}

    def of(self, texts: list[str]) -> np.ndarray:
        fresh = sorted({t for t in texts if t not in self.known})
        if fresh:
            self.known.update(zip(fresh, models.embed(fresh)))
        return np.array([self.known[t] for t in texts])


class Index:
    def __init__(self, pieces: list[Piece], vectors: Vectors):
        self.pieces = pieces
        self.keywords = Keywords([p.text for p in pieces])
        self.meaning = vectors.of([p.text for p in pieces])
        self.sentences = [vectors.of(re.split(r"(?<=[.!?])\s+", p.text)) for p in pieces]

    def search(self, how: str, question: str, vector: np.ndarray) -> tuple[list[int], float]:
        """The best pieces first, and how sure this search is that the first one answers the question."""
        by_word, by_meaning = self.keywords.score(question), self.meaning @ vector
        asked = set(words(question))
        cover = lambda i: sum(self.keywords.rare.get(w, 0) for w in asked if w in self.keywords.bags[i]) / (sum(self.keywords.rare.get(w, 3.0) for w in asked) or 1)
        if how == SEARCHES[0]:
            order = list(np.argsort(-by_word, kind="stable"))
            return order[:5], float(cover(order[0])) if by_word[order[0]] > 0 else 0.0
        if how == SEARCHES[1]:
            order = list(np.argsort(-by_meaning, kind="stable"))
            return order[:5], float(by_meaning[order[0]])
        places = [np.argsort(np.argsort(-s, kind="stable")) for s in (by_word, by_meaning)]
        both = sum(1 / (60 + p) for p in places)
        order = list(np.argsort(-both, kind="stable"))
        if how == SEARCHES[2]:
            return order[:5], float(by_meaning[order[0]])
        close = {i: float((self.sentences[i] @ vector).max()) for i in order[:10]}
        order = sorted(close, key=lambda i: -(0.5 * close[i] + 0.4 * by_meaning[i] + 0.1 * cover(i)))
        return order[:5], close[order[0]]


SURE = {SEARCHES[0]: 0.3, SEARCHES[1]: 0.42, SEARCHES[2]: 0.42, SEARCHES[3]: 0.5}  # below this a search says it found nothing


@dataclass
class Asked:
    row: int
    question: str
    answer: str
    source: str
    given: str | None
    cited: str
    doc: str = ""  # where the expected answer really is
    start: int = 0
    end: int = 0
    passage: str = ""
    kind: str = ""
    why: str = ""


def read_questions(path: Path) -> list[Asked]:
    table = tables.read(path)
    squash = [re.sub(r"[^a-z]", "", h.lower()) for h in table.header]
    at = {key: next((i for name in names for i, h in enumerate(squash) if h == name), None) for key, names in NAMES.items()}
    if at["question"] is None or at["answer"] is None:
        raise UserError(f"{path.name} needs a “question” column and an “answer” column with the answer you expect. It has: {', '.join(table.header)}.")
    cell = lambda row, key: row[at[key]].strip() if at[key] is not None and at[key] < len(row) else ""
    out = [Asked(table.first_row + n, cell(row, "question"), cell(row, "answer"), cell(row, "source"), cell(row, "given") if at["given"] is not None else None, cell(row, "cited")) for n, row in enumerate(table.rows) if cell(row, "question")]
    if not out:
        raise UserError(f"{path.name} has no questions in it.")
    if len(out) > 500:
        raise UserError(f"{path.name} has {len(out):,} questions. The limit is 500.")
    return out


def locate(q: Asked, docs: dict[str, list[Piece]], vectors: Vectors) -> None:
    """Find the passage that holds the expected answer. This is a plain text search, so it can't be fooled by a similar passage."""
    want = plain(q.answer)
    if q.source and q.source not in docs or not want:
        return
    held = [p for name in ([q.source] if q.source else docs) for p in docs[name] if want in plain(p.text)]
    if held:
        best = held[int(np.argmax(vectors.of([p.text for p in held]) @ vectors.of([q.question])[0]))] if len(held) > 1 else held[0]
        q.doc, q.start, q.end, q.passage = best.doc, best.start, best.end, best.text


def diagnose(q: Asked, docs: dict[str, list[Piece]], vectors: Vectors) -> None:
    said = q.given or ""
    declined = not said.strip() or bool(DECLINED.search(said))
    where = f"{q.doc}, line {q.start}" if q.start == q.end else f"{q.doc}, lines {q.start} to {q.end}"
    if not q.doc:
        gone = f"“{q.source}” isn't among these documents" if q.source and q.source not in docs else f"“{q.answer}” isn't in {q.source or 'any of these documents'}"
        q.kind, q.why = KINDS[0], f"{gone}, so no way of searching could find it." + ("" if declined else f" The system answered anyway{', citing ' + q.cited if q.cited else ''}.")
        return
    if declined:
        q.kind, q.why = KINDS[1], f"The system found nothing, but the answer is in {where}."
        return
    if q.cited and q.cited not in docs:
        q.kind, q.why = KINDS[2], f"It cites “{q.cited}”, which isn't among these documents."
        return
    cited = docs[q.cited] if q.cited else [p for pieces in docs.values() for p in pieces]
    close = vectors.of([p.text for p in cited]) @ vectors.of([said])[0]
    nearest = cited[int(np.argmax(close))]
    extra = sorted(numbers(said) - numbers(nearest.text))
    if extra or float(close.max()) < 0.5:
        q.kind = KINDS[2]
        q.why = (f"The answer says {', '.join(extra)}. The closest passage ({nearest.doc}, line {nearest.start}) says {', '.join(sorted(numbers(nearest.text))) or 'no number'}." if extra
                 else f"Nothing in {q.cited or 'the documents'} says this. The closest passage is {nearest.doc}, line {nearest.start}.") + ("" if q.cited else " The answer cites nothing.")
        return
    right = numbers(q.answer) <= numbers(said) if numbers(q.answer) else plain(q.answer) in plain(said)
    if not right or nearest.doc != q.doc:
        q.kind, q.why = KINDS[1], f"The answer matches what it cites ({nearest.doc}, line {nearest.start}), but that's the wrong passage. The right one is in {where}."
        return
    q.kind, q.why = KINDS[3], f"Supported by {where}."


def holds(piece: Piece, q: Asked) -> bool:
    return piece.doc == q.doc and piece.start <= q.end and piece.end >= q.start and plain(q.answer) in plain(piece.text)


def try_setups(questions: list[Asked], texts: dict[str, str], vectors: Vectors, ctx: Ctx | None = None) -> tuple[list[dict[str, Any]], dict[int, list[str]]]:
    """Run every way of cutting and searching on every question, and measure each."""
    cut = {PIECES[0]: lambda n, t: windows(n, t, 50, 50), PIECES[1]: lambda n, t: windows(n, t, 50, 25), PIECES[2]: paragraphs}
    asked, spent = [], []
    for q in questions:
        began = time.perf_counter()
        asked.append(models.embed([q.question])[0])
        spent.append(time.perf_counter() - began)
    there, absent = [q for q in questions if q.doc], [q for q in questions if not q.doc]
    out, finds = [], {q.row: [] for q in questions}
    for n, (pieces, make) in enumerate(cut.items()):
        if ctx:
            ctx.step(f"Trying: {pieces.lower()}", 0.3 + 0.2 * n)
        began = time.perf_counter()
        index = Index([p for name, text in texts.items() for p in make(name, text)], vectors)
        build = time.perf_counter() - began
        for how in SEARCHES:
            ranks, sure, took = {}, {}, []
            for q, vector, embed in zip(questions, asked, spent):
                began = time.perf_counter()
                order, sure[q.row] = index.search(how, q.question, vector)
                took.append(time.perf_counter() - began + (embed if how != SEARCHES[0] else 0))
                ranks[q.row] = next((k for k, i in enumerate(order, 1) if q.doc and holds(index.pieces[i], q)), 0)
            answered = [q for q in there if sure[q.row] >= SURE[how]]
            name = f"{pieces}, {how.lower()}"
            for q in there:
                if 0 < ranks[q.row] <= 3:
                    finds[q.row].append(name)
            out.append({"setup": name, "pieces": len(index.pieces), **{f"recall_at_{k}": sum(0 < ranks[q.row] <= k for q in there) / max(1, len(there)) for k in (1, 3, 5)},
                        "citation_accuracy": sum(ranks[q.row] == 1 for q in answered) / max(1, len(answered)), "answered": len(answered), "answerable": len(there),
                        "declined_rightly": sum(sure[q.row] < SURE[how] for q in absent), "unanswerable": len(absent), "ms_per_question": round(1000 * float(np.mean(took)), 1), "ms_to_index": round(1000 * build)})
    return out, finds


def share(part: float) -> str:
    return f"{part:.0%}"


class RetrievalLab(Tool):
    slug = "retrievallab"
    name = "RetrievalLab"
    tagline = "Find out why document Q&A answers go wrong, and which search setup would fix them."
    sample = "A staff handbook, sixteen questions with the right answers, and what a made-up Q&A system replied to each"
    models = ("embed",)
    method = ("Sentence embeddings power the meaning searches and find the passage closest to each given answer",
              "Whether a source holds the answer is a plain text search. Numbers in an answer must appear in the passage it cites. Recall, citation accuracy and time are counted, not judged")
    untested = "Real document sets, long documents, tables and PDFs, languages other than English, and answers without a short exact form"
    inputs = [Input("documents", "Documents", ".md,.txt", "The files your system searches.", multiple=True),
              Input("questions", "Questions and answers", ".csv,.xlsx", "Columns: question, answer (what you expect), source (the file it's in), given_answer and cited (what your system said). The last two are optional.")]
    cases = [
        Case("sample", "Three different kinds of wrong", "One answer isn't in any document, one was in a passage the system didn't find, and one states a number its source doesn't.", r"1 missing source, 1 poor retrieval and 1 unsupported answer"),
        Case("tricky", "A confident answer with no source", "The handbook has no page on parental leave. The system answered anyway and cited the holiday page.", r"answered anyway"),
    ]
    edit = Edit("questions", "get 25 days of paid holiday", "get 30 days of paid holiday", "Change the number in the system's first answer.", r"2 unsupported answers")
    limits = ["You have to supply the right answers. It can't judge a question it has no expected answer for.", "The expected answer must appear word for word in the source. Paraphrased answers count as missing.",
              "It tests three ways of cutting and four ways of searching, not your own system's. Use the comparison as a direction, not a guarantee.",
              "“Reread the top ten” reuses the embedding model sentence by sentence. It isn't a trained reranker.", "Times are from this computer and this small set."]

    def fixture(self, folder: Path) -> Files:
        return made_up(folder, 0, "A", "sample")[0]

    def case(self, folder: Path, key: str) -> Files:
        return made_up(folder, 0, "A", "tricky")[0]

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        ctx.step("Reading the documents and questions", 0.1)
        texts = {p.name: p.read_text("utf-8-sig", errors="replace") for p in files["documents"]}
        if sum(len(t) for t in texts.values()) > 3_000_000:
            raise UserError("These documents come to more than 3 MB of text. Try a smaller set first.")
        questions, vectors = read_questions(files["questions"][0]), Vectors()
        docs = {name: paragraphs(name, text) for name, text in texts.items()}
        if not any(docs.values()):
            raise UserError("The documents are empty.")
        ctx.step("Looking for each expected answer", 0.2)
        judged = questions[0].given is not None
        for q in questions:
            locate(q, docs, vectors)
            if judged:
                diagnose(q, docs, vectors)
        setups, finds = try_setups(questions, texts, vectors, ctx)
        best = max(setups, key=lambda s: (s["recall_at_3"], s["citation_accuracy"], -s["ms_per_question"]))
        counts = [sum(q.kind == k for q in questions) for k in KINDS[:3]]
        names = ["missing source", "poor retrieval", "unsupported answer"]
        tally = [f"{c} {n}{'s' if c != 1 and n != 'poor retrieval' else ''}" for c, n in zip(counts, names)]
        found = f"Best setup here: {best['setup'].lower()}, which finds {share(best['recall_at_3'])} of the passages in its top three."
        if not judged:
            headline = f"{sum(1 for q in questions if not q.doc)} of {len(questions)} expected answers aren't in the documents. {found}"
        elif sum(counts):
            headline = f"{sum(counts)} of {len(questions)} answers {'has' if sum(counts) == 1 else 'have'} a problem: {tally[0]}, {tally[1]} and {tally[2]}. {found}"
        else:
            headline = f"All {len(questions)} answers are supported by the right passage. {found}"
        for q in questions:
            if q.kind == KINDS[1]:
                q.why += f" {len(finds[q.row])} of {len(setups)} setups tried here find it in their top three" + (f", for example: {finds[q.row][-1].lower()}." if finds[q.row] else ".")
        doubts = [f"Row {q.row}, {q.kind.lower()}: {q.why}" for q in questions if q.kind and q.kind != KINDS[3]] or [f"Row {q.row}: “{q.answer}” isn't in the documents." for q in questions if not judged and not q.doc]
        rows = [[q.row, q.question, q.answer, q.given if judged else "", q.kind or ("In the documents" if q.doc else "Not in the documents"), q.why or (f"{q.doc}, line {q.start}" if q.doc else "")] for q in questions]
        heads = ["Setup", "Pieces", "Recall@1", "Recall@3", "Recall@5", "Citation accuracy", "Rightly declined", "Time per question"]
        grid = [[s["setup"], s["pieces"], share(s["recall_at_1"]), share(s["recall_at_3"]), share(s["recall_at_5"]), f"{share(s['citation_accuracy'])} of {s['answered']} answered", f"{s['declined_rightly']} of {s['unanswerable']}", f"{s['ms_per_question']} ms"]
                for s in sorted(setups, key=lambda s: (-s["recall_at_3"], -s["citation_accuracy"], s["ms_per_question"]))]
        r.write(out / "report.html", "RetrievalLab result", r.el("h1", headline), r.doubts(doubts[:12]),
                r.table(["Row", "Question", "Expected", "System said", "Verdict", "Evidence"], rows, "Each question"),
                r.el("h2", "Ways of searching, compared on these questions"),
                r.el("p", "Recall@3 is how often the right passage is among the first three results. Citation accuracy is how often the first result holds the answer, among the questions a setup chose to answer. "
                          "“Rightly declined” counts questions with no source where the setup said it found nothing."),
                r.table(heads, grid, "Best first"))
        data = {"questions": [{"row": q.row, "question": q.question, "kind": q.kind, "why": q.why, "source": q.doc, "lines": [q.start, q.end] if q.doc else None} for q in questions], "setups": setups, "best": best["setup"]}
        (out / "results.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), "utf-8")
        for name, head, body in (("diagnosis.csv", ["Row", "Question", "Expected", "System said", "Verdict", "Evidence"], rows), ("setups.csv", heads, grid)):
            with (out / name).open("w", newline="", encoding="utf-8-sig") as handle:
                csv.writer(handle).writerows([head, *body])
        return Result(headline, [("Documents", str(len(texts))), ("Questions", str(len(questions))), ("Answers found in the documents", str(sum(1 for q in questions if q.doc))), ("Setups compared", str(len(setups))),
                                 ("Fastest", f"{min(s['ms_per_question'] for s in setups)} ms a question"), ("Slowest", f"{max(s['ms_per_question'] for s in setups)} ms a question")], doubts[:12],
                      ["diagnosis.csv", "setups.csv", "results.json", "report.html"], data=data)

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        ours, plain_ = [0, 0], [0, 0]
        total, fine, recall = 0, 0, {}
        for seed in (11, 12, 13):
            files, want = made_up(work / str(seed), seed, "B", "mixed")
            texts = {p.name: p.read_text("utf-8") for p in files["documents"]}
            questions, vectors = read_questions(files["questions"][0]), Vectors()
            docs = {name: paragraphs(name, text) for name, text in texts.items()}
            everything = " ".join(texts.values()).lower()
            for q in questions:
                locate(q, docs, vectors)
                diagnose(q, docs, vectors)
                said = set(words(q.given or ""))
                guess = KINDS[1] if DECLINED.search(q.given or "") or not said else KINDS[2] if len([w for w in said if w in everything]) < 0.8 * len(said) else KINDS[1] if not numbers(q.answer) <= numbers(q.given or "") else KINDS[3]
                truth = want[q.question]
                total, fine = total + (truth != KINDS[3]), fine + (truth == KINDS[3])
                for tally, got in ((ours, q.kind), (plain_, guess)):
                    tally[0] += truth != KINDS[3] and got == truth
                    tally[1] += truth == KINDS[3] and got != truth
            for s in try_setups(questions, texts, vectors)[0]:
                recall.setdefault(s["setup"], []).append((s["recall_at_3"], s["ms_per_question"], s["declined_rightly"], s["unanswerable"]))
        mean = {name: (float(np.mean([x[0] for x in v])), float(np.mean([x[1] for x in v])), sum(x[2] for x in v), sum(x[3] for x in v)) for name, v in recall.items()}
        best, simple = max(mean, key=lambda n: mean[n][0]), f"{PIECES[0]}, {SEARCHES[0].lower()}"
        show = lambda t: {"problems_given_the_right_cause": f"{t[0]} of {total}", "good_answers_wrongly_flagged": f"{t[1]} of {fine}"}
        setup = lambda n: {"setup": n, "right_passage_in_top_3": share(mean[n][0]), "ms_per_question": round(mean[n][1], 1), "rightly_declined": f"{mean[n][2]} of {mean[n][3]}"}
        return {"what": "Three generated sets about running an IT service, which share no topic with the sample. Each has five documents and about seventeen questions. A made-up system's replies include answers with no source, "
                        "answers from the wrong passage, replies that found nothing, and answers with a changed number. The thresholds were set on the sample's handbook, not on these.",
                "retrievallab": {**show(ours), "best_search": setup(best)},
                "baseline": {"method": "Judge an answer by its words: “unsupported” if a fifth of them appear in no document, “poor retrieval” if it lacks the expected number. Search with fixed pieces and keywords", **show(plain_), "search": setup(simple)}}


FILL = ["This page explains how {t} works for everyone at the company. It applies to permanent and temporary staff alike, and it replaces any earlier guidance that was sent round by email or pinned in a team channel.",
        "If something here is unclear, ask your manager first and then the team that owns this page. Changes are announced at the monthly meeting, and the previous version is kept in the archive for reference.",
        "Exceptions are rare and are agreed in writing. Keep a copy of any agreement, because the person who approved it may have moved to another team by the time it matters."]
TOPICS = {"A": [
    ("leave.md", "Time off", [("Full-time staff get {v} days of paid holiday each year, not counting public holidays.", "How much annual leave does a full-time employee have?", "{v} days", [25, 26, 28]),
                              ("Up to {v} unused days can be carried into the next year, and they must be taken by the end of March.", "How many holiday days can I roll over?", "{v} unused days", [3, 6, 8]),
                              ("Requests for more than {v} days in a row need a manager's approval a month ahead.", "When does a long break need sign-off from my manager?", "more than {v} days in a row", [10, 12])]),
    ("expenses.md", "Expenses", [("Claims must be sent within {v} days of the purchase, with a photo of the receipt.", "What is the deadline for submitting an expense claim?", "within {v} days", [30, 45, 60]),
                                 ("Meals while travelling are repaid up to {v} pounds a day.", "What is the daily food allowance on a work trip?", "{v} pounds a day", [35, 40, 55]),
                                 ("Anything above {v} pounds needs approval before you buy it.", "From what amount do I need permission before spending?", "above {v} pounds", [200, 250, 500])]),
    ("equipment.md", "Equipment", [("Each new starter receives a portable computer, which is replaced every {v} years.", "How often do I get a new laptop?", "every {v} years", [3, 4]),
                                   ("A lost or stolen device must be reported to the service desk within {v} hours.", "How quickly must I report a missing phone?", "within {v} hours", [2, 4, 24]),
                                   ("You can spend up to {v} pounds on a desk and chair for working at home.", "What is the budget for home office furniture?", "up to {v} pounds", [150, 300, 400])]),
    ("security.md", "Security", [("Passwords must be at least {v} characters long and are never shared.", "What is the minimum password length?", "at least {v} characters", [12, 14, 16]),
                                 ("Screens lock by themselves after {v} minutes without activity.", "After how long does my computer lock when idle?", "after {v} minutes", [5, 10]),
                                 ("Visitors are signed in at reception and wear a badge that is valid for {v} hours.", "How long is a guest pass good for?", "valid for {v} hours", [8, 12])]),
    ("remote.md", "Working from home", [("Teams agree {v} days a week when everyone is in the office.", "How many office days are expected weekly?", "{v} days a week", [2, 3]),
                                        ("Core hours, when everyone should be reachable, run from 10:00 to {v}:00.", "Until what time do core hours last?", "10:00 to {v}:00", [15, 16]),
                                        ("Working from another country is allowed for up to {v} days a year.", "For how long can I work abroad?", "up to {v} days a year", [20, 30, 45])]),
    ("parental.md", "Parental leave", [("Parents can take {v} weeks of leave at full pay after a birth or adoption.", "How many weeks of fully paid parental leave are there?", "{v} weeks", [16, 20, 26])]),
], "B": [
    ("backups.md", "Backups", [("Databases are copied to a second region every {v} hours.", "How frequently are database backups taken?", "every {v} hours", [4, 6, 12]),
                               ("Copies are kept for {v} days before they are deleted.", "What is the retention period for backups?", "kept for {v} days", [30, 35, 90]),
                               ("A restore is rehearsed every {v} weeks.", "How often do we check that recovering data works?", "every {v} weeks", [2, 4, 6])]),
    ("oncall.md", "On call", [("The engineer on call must answer a page within {v} minutes.", "What is the response time for an alert when on duty?", "within {v} minutes", [5, 10, 15]),
                              ("A shift lasts {v} days and changes hands on Monday morning.", "How long is one turn on the rota?", "{v} days", [7, 14]),
                              ("Anyone paged after midnight can start {v} hours later the next day.", "How much later may I begin work following a night call-out?", "{v} hours later", [2, 3, 4])]),
    ("releases.md", "Releases", [("New versions go out every {v} weeks, on a Tuesday.", "What is the shipping cadence?", "every {v} weeks", [2, 3]),
                                 ("A change needs {v} approving reviews before it can be merged.", "How many people have to sign off a code change?", "{v} approving reviews", [1, 2]),
                                 ("A release is rolled back if errors rise above {v} percent.", "At what failure rate do we revert a deployment?", "above {v} percent", [1, 2, 5])]),
    ("support.md", "Support", [("Urgent tickets get a first reply within {v} minutes.", "How fast do we answer a critical case?", "within {v} minutes", [20, 30, 60]),
                               ("Customers are refunded in full within {v} days of buying.", "What is the money-back window?", "within {v} days", [14, 28, 60]),
                               ("A ticket closes by itself after {v} days without an answer from the customer.", "When is a silent case shut automatically?", "after {v} days", [5, 8, 11])]),
    ("accounts.md", "Accounts", [("Accounts are locked after {v} wrong passwords in a row.", "How many failed sign-ins before lockout?", "{v} wrong passwords", [3, 5, 6]),
                                 ("Sessions end after {v} hours and people sign in again.", "How long does a login last?", "after {v} hours", [8, 12, 24]),
                                 ("Unused accounts are removed after {v} days.", "When are dormant users deleted?", "after {v} days", [90, 180, 365])]),
    ("billing.md", "Billing", [("Invoices are due {v} days after they are sent.", "What are the payment terms?", "{v} days after", [15, 45]),
                               ("Late payments are charged {v} percent interest a month.", "What is the penalty for paying late?", "{v} percent interest", [3, 4])]),
]}


def made_up(folder: Path, seed: int, group: str, kind: str) -> tuple[Files, dict[str, str]]:
    """A few short policy pages, questions about them, and the replies of a pretend Q&A system. One page is always left out."""
    rng = random.Random(seed)
    folder.mkdir(parents=True, exist_ok=True)
    topics = TOPICS[group]
    facts = [(name, text.replace("{v}", str(v)), question, answer.replace("{v}", str(v)), text, values, v) for name, _, items in topics
             for k, (text, question, answer, values) in enumerate(items) for v in [values[(seed + k) % len(values)]]]
    left_out = topics[-1][0]
    paths = []
    for name, title, _ in topics[:-1]:
        mine = [f[1] for f in facts if f[0] == name]
        body = [f"# {title}", FILL[0].replace("{t}", title.lower()), mine[0], FILL[1], *mine[1:2], FILL[2], *mine[2:]]
        (folder / name).write_text("\n\n".join(body) + "\n", "utf-8")
        paths.append(folder / name)
    present = [n for n, f in enumerate(facts) if f[0] != left_out]
    if kind == "sample":
        faults = {4: "wrong page", 9: "number"}
    elif kind == "tricky":
        faults = {}
    else:
        picked = rng.sample(present, 6)
        faults = dict(zip(picked, ["wrong page", "found nothing", "wrong passage", "number", "number", "no citation"]))
    rows, want = [], {}
    for n, (name, text, question, answer, template, values, v) in enumerate(facts):
        given, cited, truth = text, name, KINDS[3]
        if name == left_out:
            truth = KINDS[0]
            if kind == "tricky" or kind == "mixed" and rng.random() < 0.5:
                near = facts[0] if group == "A" else facts[present[0]]
                given, cited = f"{near[1]} The same applies here.", near[0]
            else:
                given, cited = "I couldn't find anything about that.", ""
        elif faults.get(n) == "wrong page":
            other = next(f for f in facts if f[0] not in (name, left_out))
            given, cited, truth = other[1], other[0], KINDS[1]
        elif faults.get(n) == "wrong passage":
            other = next(f for f in facts if f[0] == name and f[1] != text)
            given, truth = other[1], KINDS[1]
        elif faults.get(n) == "found nothing":
            given, cited, truth = "The documents don't say.", "", KINDS[1]
        elif faults.get(n) == "number":
            given, truth = template.replace("{v}", str(next(x for x in [*values, v + 5] if x != v) if kind != "sample" else v + 2)), KINDS[2]
        elif faults.get(n) == "no citation":
            given, cited, truth = f"It is usually {v + 7}, as far as I know, though this depends on the contract you signed when you joined.", "", KINDS[2]
        rows.append([question, answer, name, given, cited])
        want[question] = truth
    with (folder / "questions.csv").open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows([["question", "answer", "source", "given_answer", "cited"], *rows])
    return {"documents": paths, "questions": [folder / "questions.csv"]}, want
