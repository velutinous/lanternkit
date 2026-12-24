"""DecisionTape: decisions, owners and follow-ups from a transcript, including the ones people took back."""
from __future__ import annotations

import csv
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .. import models
from ..core import report as r
from ..core.tool import Case, Ctx, Edit, Files, Input, Result, Tool, UserError

LINE = re.compile(r"^\s*\[?(\d{1,2}:\d{2}(?::\d{2})?)(?:[.,]\d+)?\]?\s*[-–]?\s*(?:([^:\[\]]{1,40}):)?\s*(.*)$")
CUE = re.compile(r"^(\d{1,2}:)?(\d{2}:\d{2})[.,]\d+\s*-->")
DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
MONTH = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
DUE = re.compile(rf"\b(?:by|before|on|until|for|to|make (?:it|that))\s+((?:next |this |the end of |end of )?(?:{DAY}|tomorrow|today|tonight|week|month|(?:the )?\d{{1,2}}(?:st|nd|rd|th)?(?: of)? {MONTH}|{MONTH} \d{{1,2}}(?:st|nd|rd|th)?|\d{{1,2}}(?:st|nd|rd|th))(?: morning| afternoon| evening| at noon)?|noon|lunch)\b", re.I)

HEDGE = re.compile(r"\b(maybe|perhaps|might|could we|should we|what if|not sure|i wonder|thinking about|would be nice|in theory|hypothetically|if we)\b|\?\s*$", re.I)
DONE = re.compile(r"\b(?:i|we|he|she|they)(?:'ve| have| has)? (?:already |just )(?:\w+)|\bis (?:already )?done\b|\balready (?:did|sent|fixed|done|booked)\b|\blast (?:week|month|year|time)\b", re.I)
CANCEL = re.compile(r"\b(scrap (?:that|it|the)|cancel|forget (?:about )?(?:that|the|it)|never ?mind|drop (?:that|it|the)|no longer need|don't need to|do not need to|needn't|doesn't need to|won't (?:be )?(?:do|doing|need)|(?:let's )?not (?:do|bother)|take (?:that|it) (?:off|back)|i take (?:that|it) back|call(?:ing)? (?:that|it) off|hold off on|skip (?:that|the))\b", re.I)
DECIDE = re.compile(r"\b(we(?:'ve| have)? (?:decided|agreed|settled)|(?:it's |that's )?(?:decided|agreed|settled)\b|(?:the )?decision is|let's (?:go with|use|keep|stick with|make it|do|move|launch|ship|call it)|we(?:'ll| will| are going to|'re going to) (?:go with|use|keep|stick with|launch|ship|move|switch|stay)|final (?:answer|call))", re.I)
MINE = re.compile(r"\b(?:i'll|i will|i can|i'm going to|let me|leave (?:it|that) (?:with|to) me|i've got (?:that|this|it)|(?:that's|it's) on me)\b", re.I)
SOMEONE = re.compile(r"\b(?:someone|somebody|one of us|we) (?:should|needs? to|has to|must|ought to|have to|need to)\b|\bneeds? to be \w+ed\b|\baction(?: item)?:", re.I)
CHANGE = re.compile(r"\b(actually|instead|rather|change (?:that|it)|make (?:that|it)|move (?:that|it)|push (?:that|it)|swap|on second thoughts?|correction|let me take|take over)\b", re.I)
FILLER = re.compile(r"^(?:(?:okay|ok|right|so|well|yes|yeah|sure|great|good|fine|um+|uh+|and|but|also|actually|then|sorry|no|thanks|alright|agreed)[,.!]?\s+)+", re.I)


@dataclass
class Turn:
    number: int
    time: str
    who: str
    text: str


@dataclass
class Item:
    id: str
    kind: str  # decision | follow-up
    text: str
    owner: str
    due: str
    status: str  # active | cancelled | replaced
    history: list[dict[str, Any]] = field(default_factory=list)
    doubt: str = ""


def read(path: Path) -> list[Turn]:
    try:
        lines = path.read_text("utf-8-sig").splitlines()
    except UnicodeDecodeError:
        raise UserError(f"{path.name} isn't plain text. Save it as UTF-8 text.") from None
    turns: list[Turn] = []
    time = ""
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.strip() in ("WEBVTT",) or line.strip().isdigit():
            continue
        if match := CUE.match(line):
            time = (match[1] or "") + match[2]
            continue
        text = re.sub(r"<v ([^>]+)>", r"\1: ", line)
        text = re.sub(r"</?\w[^>]*>", "", text).strip()
        match = LINE.match(text)
        if match and match[3]:
            turns.append(Turn(number, match[1], (match[2] or "").strip(), match[3].strip()))
        elif match := re.match(r"^([A-Z][\w.'-]*(?: [A-Z][\w.'-]*){0,2}):\s+(.+)$", text):
            turns.append(Turn(number, time, match[1], match[2]))
        elif turns and time in ("", turns[-1].time):
            turns[-1].text += " " + text
        elif text:
            turns.append(Turn(number, time, turns[-1].who if turns else "", text))
    if not turns:
        raise UserError(f"{path.name} has no speech in it. Each line should look like “00:01:20 Sam: I'll send it”.")
    return turns


def _owner(text: str, speaker: str, people: list[str]) -> str:
    """Only a name that was really said, or the speaker when they volunteer."""
    for name in people:
        first = re.escape(name.split()[0])
        if re.search(rf"\b{first}\b(?:'s going to| will|'ll| can you| could you| to\b| is going to| takes?| owns?| has\b|,? (?:please|can you|could you|would you))|\b(?:with|to|ask|for|get|on) {first}\b(?! (?:said|says|thinks))|^{first},|(?:owner|assigned to|action)[: ]+{first}\b", text, re.I):
            return name
    return speaker if MINE.search(text) else ""


def _due(text: str) -> str:
    match = DUE.search(text)
    return match[1] if match else ""


def _core(text: str) -> str:
    text = FILLER.sub("", text.strip())
    return text[0].upper() + text[1:] if text else text


def _split(turn: Turn) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?;])\s+", turn.text) if s.strip()]


def extract(turns: list[Turn]) -> tuple[list[Item], list[str]]:
    people = sorted({t.who for t in turns if t.who}, key=len, reverse=True)
    items: list[Item] = []
    vectors: list[np.ndarray] = []
    doubts: list[str] = []
    said = [(t, s) for t in turns for s in _split(t)]
    every = models.embed([_core(s) for _, s in said])

    def about(vector: np.ndarray, text: str, live: bool = True) -> tuple[Item | None, bool]:
        """Which earlier item a sentence is about. Shared words and meaning first, then whatever was said last."""
        words = lambda t: {w[:6] for w in re.findall(r"[a-z]{4,}", t.lower())} - {"that", "this", "with", "will", "instea", "actual", "need", "don't", "cancel", "make", "have", "take", "shoul", "someon", "forget", "scrap", "about", "let's", "monday", "tuesda", "wednes", "thursd", "friday", "saturd", "sunday"} - {p.split()[0].lower()[:6] for p in people}
        ranked = []
        for n, item in enumerate(items):
            if live and item.status != "active":
                continue
            both = words(text) & words(item.text)
            ranked.append((0.35 * min(2, len(both)) + float(vectors[n] @ vector), n, len(both)))
        ranked.sort(reverse=True)
        if not ranked:
            return None, False
        clear = ranked[0][2] >= 1 and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] > 0.1) or ranked[0][0] > 0.75
        if clear:
            return items[ranked[0][1]], True
        pointing = re.search(r"\b(that|it|this)\b", text, re.I) and not words(text)
        latest = [i for i in items if i.status == "active"]
        return (latest[-1], True) if pointing and latest else (items[ranked[0][1]], False)

    for (turn, sentence), vector in zip(said, every):
        note = {"time": turn.time, "line": turn.number, "who": turn.who, "said": sentence}
        if CANCEL.search(sentence) and not sentence.rstrip().endswith("?"):
            item, sure = about(vector, sentence)
            if item and sure:
                item.status = "cancelled"
                item.history.append({**note, "what": "cancelled"})
                continue
            if item:
                doubts.append(f"At {turn.time or f'line {turn.number}'}, “{sentence}” takes something back, but it isn't clear what. Nothing was removed.")
                continue
        due, owner = _due(sentence), _owner(sentence, turn.who, people)
        if CHANGE.search(sentence) and not HEDGE.search(sentence) and items:
            # “Make it Thursday instead, they close on Friday”: the new date comes first
            due = (re.search(rf"\b((?:next )?{DAY}|tomorrow|today)\b", sentence, re.I) or [""])[0] or due
            item, sure = about(vector, sentence)
            if item and sure and (due or owner or DECIDE.search(sentence)):
                changes = []
                if due and due.lower() != item.due.lower():
                    changes.append(f"due {item.due or 'not set'} → {due}")
                    item.due = due
                if owner and owner != item.owner:
                    changes.append(f"owner {item.owner or 'not set'} → {owner}")
                    item.owner = owner
                if item.kind == "decision" and not changes:
                    changes.append("decision changed")
                    item.text = _core(sentence)
                if changes:
                    item.history.append({**note, "what": "; ".join(changes)})
                    continue
        if HEDGE.search(sentence) and not re.search(r"\b(can|could|would) you\b", sentence, re.I) or DONE.search(sentence):
            continue
        asked = bool(re.search(r"\b(can|could|would) you\b|\bplease\b", sentence, re.I)) and owner
        kind = "decision" if DECIDE.search(sentence) else "follow-up" if owner or SOMEONE.search(sentence) or asked else ""
        if not kind or len(sentence.split()) < 3:
            continue
        if kind == "follow-up" and not re.search(r"\b\w{3,}\b.*\b\w{3,}\b", sentence):
            continue
        twin, sure = about(vector, sentence)
        if twin and sure and twin.kind == kind and float(vectors[items.index(twin)] @ vector) > 0.7:
            if owner and not twin.owner:
                twin.owner = owner
            twin.history.append({**note, "what": "said again" + (f", owner {owner}" if owner else "")})
            continue
        if kind == "follow-up" and MINE.search(sentence) and items and re.search(r"\b(that|it|this)\b", sentence, re.I) and len(sentence.split()) < 9:
            asked_for = [i for i in items if i.status == "active" and i.kind == "follow-up" and i.owner in ("", owner)]
            if asked_for and asked_for[-1].owner == owner and turn.number - asked_for[-1].history[-1]["line"] <= 6:
                asked_for[-1].history.append({**note, "what": f"{owner} agreed"})
                continue
            open_ = [i for i in asked_for if not i.owner]
            if open_:  # "I'll do that" answers the last open request
                open_[-1].owner = owner
                open_[-1].due = open_[-1].due or due
                open_[-1].history.append({**note, "what": f"owner not set → {owner}"})
                continue
        items.append(Item(f"{'D' if kind == 'decision' else 'F'}{sum(i.kind == kind for i in items) + 1}", kind, _core(sentence), owner if kind == "follow-up" else "", due, "active", [{**note, "what": "first said"}]))
        vectors.append(vector)
    return items, doubts


class DecisionTape(Tool):
    slug = "decisiontape"
    name = "DecisionTape"
    tagline = "List decisions, owners and follow-ups from a transcript."
    sample = "A short team call where one action is taken back and one deadline moves"
    models = ("embed",)
    method = ("Links a later remark to the item it's about", "Phrases for deciding, promising and taking back. Owners only when a name was said")
    untested = "Real meetings, people talking over each other and languages other than English"
    inputs = [Input("transcript", "Transcript", ".txt,.vtt,.srt,.md", "Lines such as “00:01:20 Sam: I'll send it”. Subtitles work too.")]
    cases = [
        Case("sample", "Launch planning call", "Priya first asks for a press release and later drops it. It leaves the active list, but its history stays.", r"1 cancelled"),
        Case("tricky", "A chat where nothing is agreed", "People wonder and ask questions. None of it is a decision, so the lists stay empty.", r"^No decisions or follow-ups"),
    ]
    edit = Edit("transcript", "Priya: Actually, forget the press release.", "Priya: The press release looks good.", "Keep the press release, by changing the line where Priya drops it.", r"^2 decisions and 4 follow-ups.*\b0 cancelled")
    limits = ["It works on phrases people commonly use. Quiet or indirect agreement will be missed.", "It's for English.", "An owner is left blank unless someone was named or volunteered.", "It summarises what was said. It doesn't show that anyone was right to agree."]

    def fixture(self, folder: Path) -> Files:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "launch-call.txt").write_text(CALL, "utf-8")
        return {"transcript": [folder / "launch-call.txt"]}

    def case(self, folder: Path, key: str) -> Files:
        (folder / "chat.txt").write_text(CHAT, "utf-8")
        return {"transcript": [folder / "chat.txt"]}

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        ctx.step("Reading the transcript", 0.1)
        turns = read(files["transcript"][0])
        ctx.step("Looking for decisions and promises", 0.4)
        items, doubts = extract(turns)
        active = [i for i in items if i.status == "active"]
        decisions, actions = [i for i in active if i.kind == "decision"], [i for i in active if i.kind == "follow-up"]
        gone = [i for i in items if i.status == "cancelled"]
        doubts += [f"Nobody took on “{i.text}” (at {i.history[0]['time'] or 'line ' + str(i.history[0]['line'])})." for i in actions if not i.owner]
        many = lambda n, w: f"{n} {w}{'s' if n != 1 else ''}"
        headline = f"{many(len(decisions), 'decision')} and {many(len(actions), 'follow-up')} still stand. {len(gone)} cancelled." if items else "No decisions or follow-ups were found."
        where = lambda h: r.el("a", h["time"] or f"line {h['line']}", href=f"#l{h['line']}")
        story = lambda i: r.join([r.el("p", where(h), f" {h['who'] or 'Someone'}: “{h['said']}” ", r.el("b", f"({h['what']})")) for h in i.history])
        rows = lambda group: [[i.id, i.text, i.owner or "", i.due or "", story(i)] for i in group]
        heads = ["", "What", "Owner", "Due", "Evidence"]
        r.write(out / "report.html", "DecisionTape result", r.el("h1", headline), r.doubts(doubts), r.table(heads, rows(decisions), "Decisions") if decisions else "", r.table(heads, rows(actions), "Follow-ups") if actions else "",
                r.table(heads, rows(gone), "Cancelled, kept for the record") if gone else "", r.el("h2", "Transcript"), *[r.el("p", f"{t.time} ", r.el("b", t.who), f" {t.text}", id=f"l{t.number}") for t in turns])
        bullet = lambda i: f"- {i.text}" + (f" **Owner:** {i.owner}." if i.owner else " **Owner:** not named." if i.kind == "follow-up" else "") + (f" **Due:** {i.due}." if i.due else "") + f" ({i.history[0]['time'] or 'line ' + str(i.history[0]['line'])})"
        text = [f"# {headline}", ""]
        for title, group in (("Decisions", decisions), ("Follow-ups", actions), ("Cancelled", gone)):
            if group:
                text += [f"## {title}", "", *map(bullet, group), ""]
        (out / "minutes.md").write_text("\n".join(text), "utf-8")
        with (out / "follow-ups.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            csv.writer(handle).writerows([["ID", "What", "Owner", "Due", "Status", "First said"], *[[i.id, i.text, i.owner, i.due, i.status, i.history[0]["time"]] for i in items if i.kind == "follow-up"]])
        data = [asdict(i) for i in items]
        (out / "items.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), "utf-8")
        return Result(headline, [("Decisions", str(len(decisions))), ("Follow-ups", str(len(actions))), ("Without an owner", str(sum(not i.owner for i in actions))), ("Cancelled", str(len(gone)))], doubts,
                      ["minutes.md", "follow-ups.csv", "items.json", "report.html"], data={"items": data})

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        tally = {"decisiontape": [0, 0, 0, 0, 0], "baseline": [0, 0, 0, 0, 0]}
        for text, truth in HELD_OUT:
            path = work / "t.txt"
            path.write_text(text, "utf-8")
            turns = read(path)
            ours = {(i.history[0]["line"], i.owner) for i in extract(turns)[0] if i.status == "active"}
            simple = {(t.number, t.who) for t in turns if re.search(r"\b(will|i'll|should|decided|need to|let's)\b", t.text, re.I)}
            for key, got in (("decisiontape", ours), ("baseline", simple)):
                lines = {a for a, _ in got}
                want = {a for a, _ in truth}
                tally[key][0] += len(want)
                tally[key][1] += len(want & lines)
                tally[key][2] += len(lines - want)
                tally[key][3] += sum(p in got for p in truth if p[1] != "decision")
                tally[key][4] += sum(p[1] != "decision" for p in truth)
        show = lambda t: {"standing_items_found": f"{t[1]} of {t[0]}", "wrongly_listed": t[2], "owner_right_or_rightly_blank": f"{t[3]} of {t[4]}"}
        return {"what": "Four written transcripts with known answers. An item counts only if it still stands at the end of the call.",
                "decisiontape": show(tally["decisiontape"]), "baseline": {"method": "Every line with a word such as “will”, “should” or “let's”, owned by the speaker", **show(tally["baseline"])}}


CALL = """00:00:05 Sam: Okay, let's start. We've decided to launch on the 14th of May.
00:00:21 Priya: Good. Sam, can you book the hall by Friday?
00:00:27 Sam: Yes, I'll do that.
00:00:40 Priya: Marcus will write the press release by Wednesday.
00:01:02 Marcus: Should we print posters as well?
00:01:08 Sam: Maybe. Let's see how the budget looks.
00:01:30 Dana: Someone should check the fire exits.
00:01:44 Dana: I'll send the invitations tomorrow.
00:02:10 Sam: Actually, make the hall booking Thursday instead, they close early on Friday.
00:02:35 Priya: Actually, forget the press release. The magazine is writing its own piece.
00:02:41 Marcus: Fine by me.
00:03:05 Priya: Let's go with the blue logo for the badges.
00:03:12 Sam: Agreed. Thanks everyone.
"""
CHAT = """00:00:03 Jo: How was the weekend?
00:00:07 Lee: Good, I already fixed the fence last week.
00:00:15 Jo: I wonder if the office could be warmer.
00:00:22 Lee: Maybe we could ask the landlord at some point?
00:00:30 Jo: What if we moved to the second floor?
00:00:36 Lee: Not sure. It would be nice, in theory.
"""
HELD_OUT = [
    ("00:00:04 Ana: We agreed to keep the old supplier until June.\n00:00:15 Wei: I will call them on Monday.\n00:00:22 Ana: Nora will update the price list by the end of the month.\n00:00:35 Nora: We might need a new scale, not sure.\n00:00:50 Ana: Someone needs to clean the cold store.\n00:01:10 Wei: Never mind the call on Monday, they just emailed me.\n",
     {(1, "decision"), (3, "Nora"), (5, "")}),
    ("00:00:02 Tom: The decision is to move the server on Saturday.\n00:00:12 Elena: I'll warn the night team tomorrow.\n00:00:20 Tom: Ravi, please test the backup before Friday.\n00:00:31 Ravi: Sure.\n00:00:44 Elena: Could we do it in the morning?\n00:01:02 Tom: Actually Elena will test the backup instead, Ravi is away.\n00:01:20 Tom: The old rack needs to be removed.\n",
     {(1, "decision"), (2, "Elena"), (3, "Elena"), (7, "")}),
    ("00:00:06 Mia: Let's use the big room for the workshop.\n00:00:14 Karl: I can order the lunch by Tuesday.\n00:00:25 Mia: I'm going to ask Zoe about the projector.\n00:00:39 Karl: Did we pay last year's invoice?\n00:00:47 Mia: Yes, I already sent it.\n00:01:05 Mia: We don't need to order the lunch, the hotel includes it.\n00:01:18 Karl: Great.\n",
     {(1, "decision"), (3, "Mia")}),
    ("00:00:03 Omar: I'll draft the safety poster.\n00:00:11 Ines: And I'll translate it by the 3rd of March.\n00:00:20 Omar: We'll stick with two shifts.\n00:00:33 Ines: What about three shifts in winter?\n00:00:41 Omar: No. On second thoughts, let's make it three shifts from November.\n00:00:55 Ines: Somebody should tell the drivers.\n00:01:02 Omar: Leave that to me.\n",
     {(1, "Omar"), (2, "Ines"), (3, "decision"), (6, "Omar")}),
]
