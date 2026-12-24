"""CaseCompass: solved tickets that really match a new one, or an honest “nothing here fits”."""
from __future__ import annotations

import csv
import json
import math
import random
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .. import models
from ..core import report as r
from ..core import tables
from ..core.sensitive import by_rule
from ..core.tool import Case, Ctx, Edit, Files, Input, Option, Result, Tool, UserError

NAMES = {
    "id": ("id", "ticket", "case", "number", "ref", "ticketid", "caseid"),
    "title": ("title", "subject", "summary", "problem", "issue"),
    "text": ("description", "details", "body", "symptoms", "notes"),
    "platform": ("platform", "os", "system", "operatingsystem", "device"),
    "version": ("version", "appversion", "release", "build"),
    "outcome": ("outcome", "status", "result", "resolutionstatus", "verified"),
    "fix": ("fix", "resolution", "solution", "answer", "action"),
}
STOP = set("a an and are as at be been but by can can't did do does for from get gets got had has have i if in is it its it's me my no not of on or our she so some than that the their them then there they this to try trying up us was we were what when which while who will with won't you your after again all any every just now since still very".split())
WORKED = re.compile(r"\b(verified|confirmed|worked|works|fixed|solved|yes|true|resolved)\b", re.I)
FAILED = re.compile(r"\b(not|didn't|did not|failed|no|false|reopened|unverified|workaround only|unresolved|unsolved)\b", re.I)


@dataclass
class Ticket:
    id: str
    title: str
    text: str
    platform: str
    version: str
    outcome: str  # verified | failed | unknown
    fix: str
    row: int


def words(text: str) -> list[str]:
    found = [w for w in re.findall(r"[a-z0-9][a-z0-9'._-]*[a-z0-9]|[a-z0-9]", text.lower()) if w not in STOP]
    return [re.sub(r"(?<=\w{3})(ing|ed|es|s)$", "", w) for w in found]


class Keywords:
    """BM25: rare words that appear in both count most."""

    def __init__(self, texts: list[str]):
        self.bags = [Counter(words(t)) for t in texts]
        self.sizes = [sum(b.values()) for b in self.bags]
        self.mean = sum(self.sizes) / max(1, len(self.sizes))
        seen = Counter(w for b in self.bags for w in b)
        self.rare = {w: math.log(1 + (len(texts) - n + 0.5) / (n + 0.5)) for w, n in seen.items()}

    def score(self, query: str) -> np.ndarray:
        ask = set(words(query))
        return np.array([sum(self.rare[w] * b[w] * 2.5 / (b[w] + 1.5 * (0.25 + 0.75 * size / self.mean)) for w in ask if w in b) for b, size in zip(self.bags, self.sizes)])

    def shared(self, query: str, index: int) -> list[str]:
        """The query's own words, most telling first."""
        plain = {re.sub(r"(?<=\w{3})(ing|ed|es|s)$", "", w): w for w in re.findall(r"[a-z0-9][a-z0-9'._-]*", query.lower())}
        return sorted((plain.get(w, w) for w in set(words(query)) if w in self.bags[index]), key=lambda w: -self.rare.get(re.sub(r"(?<=\w{3})(ing|ed|es|s)$", "", w), 0))


def read_tickets(path: Path) -> list[Ticket]:
    table = tables.read(path)
    squash = [re.sub(r"[^a-z]", "", h.lower()) for h in table.header]
    at = {key: next((i for name in names for i, h in enumerate(squash) if h == name), None) for key, names in NAMES.items()}
    if at["fix"] is None or at["title"] is None and at["text"] is None:
        raise UserError(f"{path.name} needs a column for the problem (such as title or description) and one for the fix. It has: {', '.join(table.header)}.")
    out = []
    for n, row in enumerate(table.rows):
        get = lambda key, row=row: row[at[key]].strip() if at[key] is not None else ""
        said = get("outcome")
        outcome = "failed" if FAILED.search(said) else "verified" if WORKED.search(said) else "unknown"
        if get("fix"):
            out.append(Ticket(get("id") or f"row {table.first_row + n}", get("title"), get("text"), get("platform"), get("version"), outcome, get("fix"), table.first_row + n))
    if not out:
        raise UserError(f"No ticket in {path.name} has a fix written down.")
    return out


def read_problem(path: Path) -> tuple[str, str, str]:
    """The new ticket: free text, with optional Platform: and Version: lines."""
    text = path.read_text("utf-8-sig", "replace")
    found = {}
    for key in ("platform", "version"):
        if match := re.search(rf"^\s*{key}\s*:\s*(.+)$", text, re.I | re.M):
            found[key] = match[1].strip()
            text = text.replace(match[0], "")
    text = re.sub(r"^\s*(problem|title|description)\s*:\s*", "", text.strip(), flags=re.I | re.M).strip()
    if len(words(text)) < 2:
        raise UserError("Describe the problem in a sentence or two.")
    return text, found.get("platform", ""), found.get("version", "")


def _platform(want: str, have: str) -> str:
    if not want or not have or re.search(r"\b(any|all)\b", have, re.I):
        return "unknown" if not want or not have else "same"
    first = lambda t: re.sub(r"\b(mac ?os|os ?x)\b", "macos", t.lower()).split()
    a, b = first(want), first(have)
    if a[0] != b[0]:
        return "different"
    return "same" if len(a) < 2 or len(b) < 2 or a[1].split(".")[0] == b[1].split(".")[0] else "near"


def _version(want: str, have: str) -> str:
    a, b = re.findall(r"\d+", want), re.findall(r"\d+", have)
    if not a or not b:
        return "unknown"
    return "different" if a[0] != b[0] else "same" if a[:2] == b[:2] else "near"


class Index:
    def __init__(self, tickets: list[Ticket]):
        self.tickets = tickets
        texts = [f"{t.title}. {t.text}" for t in tickets]
        self.keywords = Keywords(texts)
        self.vectors = models.embed(texts)

    def search(self, text: str, platform: str = "", version: str = "", least: float = 0.42) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Matches that could be used, and close ones that can't. Both are empty when nothing is close enough."""
        meaning = self.vectors @ models.embed([text])[0]
        key = self.keywords.score(text)
        most = max(1e-6, sum(sorted((self.keywords.rare.get(w, 0) for w in set(words(text))), reverse=True)[:6]))
        key = np.minimum(1.0, key / most)
        order = lambda score: {int(n): place for place, n in enumerate(np.argsort(-score, kind="stable"))}
        by_word, by_meaning = order(key), order(meaning)
        first = sorted(range(len(self.tickets)), key=lambda n: -(1 / (60 + by_word[n]) + 1 / (60 + by_meaning[n])))[:25]
        usable, blocked = [], []
        for n in first:
            ticket = self.tickets[n]
            close = 0.9 * float(meaning[n]) + 0.1 * float(key[n])
            if close < least:
                continue
            fits = {"platform": _platform(platform, ticket.platform), "version": _version(version, ticket.version)}
            value = close + {"verified": 0.2, "unknown": 0.0, "failed": -0.4}[ticket.outcome]
            value += sum({"same": 0.12, "near": 0.03, "unknown": 0.0, "different": -0.5}[f] for f in fits.values())
            item = {"ticket": ticket, "close": round(close, 3), "score": round(value, 3), **fits, "words": self.keywords.shared(text, n)[:6]}
            (blocked if "different" in fits.values() or ticket.outcome == "failed" else usable).append(item)
        rank = lambda i: (-i["score"], i["ticket"].row)
        return sorted(usable, key=rank), sorted(blocked, key=rank)


class CaseCompass(Tool):
    slug = "casecompass"
    name = "CaseCompass"
    tagline = "Find solved support tickets that fit a new problem."
    sample = "Fourteen solved tickets and a new one, where the closest-sounding fix is for the wrong system"
    models = ("embed",)
    method = ("Finds tickets that mean the same thing in other words", "Keyword search, then platform, version and outcome checks")
    untested = "Real ticket exports, and collections of more than a few thousand"
    inputs = [Input("problem", "New problem", ".txt,.md", "A sentence or two. Lines such as “Platform: Windows 11” and “Version: 4.2” help."),
              Input("tickets", "Solved tickets", ".csv,.tsv,.xlsx", "An export you're allowed to use, with names and contact details removed first.")]
    options = [Option("least", "How close a ticket must be", "number", 0.42, help="From 0 to 1. A higher number finds less but makes fewer wrong matches.")]
    cases = [
        Case("sample", "A printer problem on Windows", "The ticket with the most similar wording is for a Mac. A verified Windows fix should come first.", r"T-104"),
        Case("tricky", "A problem nobody has had before", "Nothing in the export covers it. It should say so and not offer the nearest thing.", r"No solved ticket is close enough"),
    ]
    edit = Edit("problem", "Platform: Windows 11", "Platform: macOS 14", "Change the platform to macOS 14.", r"T-103")
    limits = ["It finds past fixes. It can't tell whether one will work this time.", "It's only as good as the outcome column. If nobody recorded what worked, nothing can be marked as verified.",
              "It warns about emails, phone numbers and similar details in the export, but it won't catch them all."]

    def fixture(self, folder: Path) -> Files:
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "solved-tickets.csv").open("w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows([["Ticket", "Title", "Description", "Platform", "Version", "Outcome", "Fix"], *TICKETS])
        (folder / "new-problem.txt").write_text("Platform: Windows 11\nVersion: 4.2\n\nLabels come out blank from the printer after the update. The queue says the job finished.\n", "utf-8")
        return {"problem": [folder / "new-problem.txt"], "tickets": [folder / "solved-tickets.csv"]}

    def case(self, folder: Path, key: str) -> Files:
        files = self.fixture(folder)
        files["problem"][0].write_text("Platform: Windows 11\nVersion: 4.2\n\nThe fingerprint reader on the new door lock doesn't open the server room.\n", "utf-8")
        return files

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        ctx.step("Reading the tickets", 0.1)
        text, platform, version = read_problem(files["problem"][0])
        tickets = read_tickets(files["tickets"][0])
        doubts = []
        private = [(t.id, hit.kind) for t in tickets for hit in by_rule(f"{t.title} {t.text} {t.fix}")]
        if private:
            kinds = ", ".join(sorted({k.lower() for _, k in private}))
            doubts.append(f"This export may still hold personal details ({kinds}) in {', '.join(sorted({i for i, _ in private})[:5])}. Remove them before you share results.")
        ctx.step(f"Indexing {len(tickets)} tickets", 0.4)
        index = Index(tickets)
        ctx.step("Comparing", 0.8)
        usable, blocked = index.search(text, platform, version, min(1.0, max(0.0, opts["least"])))
        for key, given in (("platform", platform), ("version", version)):
            if not given:
                doubts.append(f"The new problem doesn't give a {key}, so matches couldn't be checked for it.")
        if usable:
            top = usable[0]
            fits = top["ticket"].outcome == "verified"
            headline = f"Try the fix from {top['ticket'].id}." if fits else f"{top['ticket'].id} is close, but nobody recorded whether its fix worked."
            if not fits:
                doubts.append(f"No one confirmed the fix in {top['ticket'].id}.")
            if "near" in (top["platform"], top["version"]):
                doubts.append(f"{top['ticket'].id} was for {top['ticket'].platform or 'an unknown platform'}, version {top['ticket'].version or 'unknown'}. That's near yours, not the same.")
        elif blocked:
            headline = "Similar problems were found, but none of their fixes suits this system."
        else:
            headline = "No solved ticket is close enough. This looks like a new problem."
        explain = {"same": "Same", "near": "Near", "different": "Different", "unknown": "Not given"}
        row = lambda i: [i["ticket"].id, r.join([r.el("b", i["ticket"].title), r.el("p", i["ticket"].text)]), i["ticket"].fix, f"{i['ticket'].platform or '?'} ({explain[i['platform']].lower()})", f"{i['ticket'].version or '?'} ({explain[i['version']].lower()})",
                         {"verified": "Confirmed", "failed": "Did not work", "unknown": "Not recorded"}[i["ticket"].outcome], f"{i['close']:.2f}", ", ".join(i["words"]) or "none, matched by meaning"]
        heads = ["Ticket", "Problem", "Fix", "Platform", "Version", "Fix worked?", "Closeness", "Words in common"]
        r.write(out / "report.html", "CaseCompass result", r.el("h1", headline), r.doubts(doubts), r.el("h2", "New problem"), r.el("p", text), r.el("p", f"Platform: {platform or 'not given'}. Version: {version or 'not given'}."),
                r.table(heads, [row(i) for i in usable[:5]], "Fixes to consider, best first") if usable else "", r.table(heads, [row(i) for i in blocked[:5]], "Similar, but not suitable") if blocked else "")
        flat = lambda i, good: {"ticket": i["ticket"].id, "row": i["ticket"].row, "title": i["ticket"].title, "fix": i["ticket"].fix, "outcome": i["ticket"].outcome, "platform": i["platform"], "version": i["version"], "closeness": i["close"], "score": i["score"], "suitable": good}
        found = [*[flat(i, True) for i in usable[:5]], *[flat(i, False) for i in blocked[:5]]]
        (out / "matches.json").write_text(json.dumps(found, indent=1, ensure_ascii=False), "utf-8")
        steps = [f"# {headline}", "", f"New problem: {text}", ""] + [f"- {i['ticket'].id} (row {i['ticket'].row}): {i['ticket'].fix} Outcome: {i['ticket'].outcome}." for i in usable[:3]]
        (out / "suggested-fixes.md").write_text("\n".join(steps) + "\n", "utf-8")
        return Result(headline, [("Tickets searched", str(len(tickets))), ("Suitable", str(len(usable))), ("Similar but not suitable", str(len(blocked)))], doubts, ["suggested-fixes.md", "matches.json", "report.html"], data={"matches": found})

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        tickets, asks = collection()
        index = Index(tickets)
        tally = {"casecompass": [0, 0, 0], "baseline": [0, 0, 0]}
        known, new = sum(bool(a[3]) for a in asks), sum(not a[3] for a in asks)
        for text, platform, version, want in asks:
            usable, _ = index.search(text, platform, version)
            plain = index.keywords.score(text)
            for key, got in (("casecompass", usable[0]["ticket"].id if usable else ""), ("baseline", tickets[int(plain.argmax())].id if plain.max() > 0 else "")):
                if want:
                    tally[key][0] += got == want
                    tally[key][2] += bool(got) and got != want
                else:
                    tally[key][1] += not got
        show = lambda t: {"right_fix_first": f"{t[0]} of {known}", "wrong_fix_first": t[2], "rightly_found_nothing": f"{t[1]} of {new}"}
        return {"what": f"{len(tickets)} made-up tickets: each problem appears for three systems, plus a version whose fix failed. {known} new wordings, and {new} questions about problems that aren't there. The closeness limit was set on an earlier set of questions, where the first try found 6 of 24.",
                "casecompass": show(tally["casecompass"]), "baseline": {"method": "Keyword search (BM25), first result", **show(tally["baseline"])}}


TICKETS = [
    ["T-101", "VPN drops every hour", "The connection closes after sixty minutes and has to be started again.", "Windows 11", "4.1", "Verified", "Set the idle limit to 0 in the VPN profile."],
    ["T-102", "Can't sign in after password change", "The app keeps asking for the old password.", "Windows 10", "4.0", "Verified", "Clear the saved password in Credential Manager."],
    ["T-103", "Labels come out blank from the printer after the update", "The queue says the job finished but labels are blank.", "macOS 14", "4.2", "Verified", "Remove the printer and add it again with the AirPrint driver."],
    ["T-104", "Printer feeds empty labels", "Since updating, nothing is printed on the label. The job shows as done.", "Windows 11", "4.2", "Verified", "Switch the label printer to the 203 dpi driver and restart the print spooler."],
    ["T-105", "Blank labels after update", "Label printer prints empty labels, the queue shows finished.", "Windows 11", "4.2", "Did not work", "Restart the computer."],
    ["T-106", "Calendar shows wrong time", "Meetings appear one hour early for everyone abroad.", "Windows 11", "4.2", "Verified", "Set the time zone to update automatically."],
    ["T-107", "Files won't sync", "The sync icon spins for ever and new files never reach the server.", "Windows 11", "4.1", "Verified", "Remove the colon from the folder name, then restart sync."],
    ["T-108", "Second screen stays black", "The monitor is found but shows nothing.", "Windows 10", "3.9", "Verified", "Install the dock firmware from March."],
    ["T-109", "No sound in calls", "Others can't hear me but music plays.", "macOS 14", "4.2", "Verified", "Allow the microphone in Privacy settings."],
    ["T-110", "Search finds nothing", "The search box returns no results for files I can see.", "Windows 11", "4.2", "", "Rebuild the search index."],
    ["T-111", "App is slow to open", "It takes two minutes to start in the morning.", "Windows 11", "4.0", "Verified", "Turn off the old add-in called ReportHelper."],
    ["T-112", "Export to PDF fails", "An error appears when saving a report as PDF.", "Windows 11", "4.2", "Verified", "Install the missing Noto Sans font."],
    ["T-113", "Keyboard types the wrong symbols", "Pressing the at key gives a quote mark.", "Windows 11", "4.2", "Verified", "Change the keyboard layout back to UK English."],
    ["T-114", "Email stuck in outbox", "Messages with big attachments never leave.", "macOS 14", "4.1", "Verified", "Send files over 20 MB as a link."],
]


def collection() -> tuple[list[Ticket], list[tuple[str, str, str, str]]]:
    """Problems as they were logged, with a held-out rewording of each."""
    problems = [
        ("Battery drains overnight", "The laptop is flat in the morning even when it was full.", "My notebook loses all its charge while I sleep", "By breakfast my computer has no power left though I charged it"),
        ("Webcam not detected", "Video calls say there is no camera.", "Nobody can see me in meetings, it claims I don't have a camera", "The conference app doesn't see my camera"),
        ("Two-step code never arrives", "The text message with the login code doesn't come.", "I'm waiting for the sign-in number by SMS but nothing turns up", "My phone never gets the verification code"),
        ("Spreadsheet opens read-only", "I can't save changes to the shared budget file.", "The shared workbook won't let me edit it, it's locked", "The team's budget sheet is greyed out and I can't change it"),
        ("Wi-Fi is slow upstairs", "Pages take ages to load on the second floor.", "Internet crawls when I sit on the upper floor", "Browsing takes forever in the rooms upstairs"),
        ("Screen flickers", "The display flashes when scrolling.", "Monitor keeps blinking as I move down a page", "The picture on my display flashes"),
        ("Phone won't pair", "Bluetooth can't find the headset.", "My wireless earphones aren't discovered over bluetooth", "I can't connect my headset without the cable"),
        ("Disk is full", "A warning says there is no space left.", "It complains that storage has run out", "There's no room left to save files"),
        ("Update stuck at 30 percent", "The installer stops and never finishes.", "Installing the new release hangs a third of the way", "The upgrade froze partway and has been like that for an hour"),
        ("Shared drive is missing", "The S drive is gone after a restart.", "After rebooting I no longer see our network folder", "The S: folder disappeared when I turned the PC back on"),
        ("Fan is very loud", "The computer sounds like a hairdryer.", "There's a roaring noise from the cooling all day", "My PC makes a terrible whirring sound"),
        ("Fonts look blurry", "Text is fuzzy on the large monitor.", "Letters aren't sharp on my big display", "Words look out of focus on the new monitor"),
    ]
    strange = ["The tap in the kitchen is dripping", "Can someone water the plants while I'm away?", "My travel claim was paid to the wrong account", "The van needs a new tyre", "Who approves holiday requests?", "The door badge printer ran out of cards", "The 3D printer nozzle is clogged", "The fire extinguisher is out of date"]
    rng = random.Random(5)
    tickets, asks = [], []
    for n, (title, text, reworded, ask) in enumerate(problems):
        systems = [("Windows 11", "4.2"), ("macOS 14", "4.2"), ("Windows 11", "3.1")]
        rng.shuffle(systems)
        for k, (platform, version) in enumerate(systems):
            tickets.append(Ticket(f"K{n}-{k}", title, text, platform, version, "verified", f"Fix {n}-{k}", len(tickets) + 2))
        tickets.append(Ticket(f"K{n}-x", reworded.split(",")[0], text, *systems[0], "failed", "Restart", len(tickets) + 2))
        for k in (0, 1):
            asks.append((ask, *systems[k], f"K{n}-{k}"))
    return tickets, asks + [(s, "Windows 11", "4.2", "") for s in strange]
