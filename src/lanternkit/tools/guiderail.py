"""GuideRail: an illustrated how-to from a recording of someone doing the task."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .. import models
from ..core import report as r
from ..core.sensitive import by_rule
from ..core.tool import Action, Case, Ctx, Files, Input, Option, Result, Tool, UserError
from .reprocut import Screen, cut, find_steps, read_frames, same_screen
from .veilframe import _names, _scan, write_video

ASSETS = Path(__file__).parent.parent / "assets" / "guiderail"
PRIVATE = re.compile(r"\b(name|e-?mail|phone|mobile|address|password|passcode|pin|code|card|account|birth|customer|contact|recipient|patient|employee|postcode|iban)\b", re.I)
NOT_PRIVATE = re.compile(r"\b(room|product|item|file|project|event|company|team|display|user ?group|country|discount|promo)\b", re.I)
COVER = (31, 41, 59)


def is_private(field: str, value: str) -> bool:
    return bool(by_rule(value)) or bool(PRIVATE.search(field)) and not NOT_PRIVATE.search(field)


def collapse(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same button several times in a row is one step. Typing twice in a field keeps the last text."""
    out: list[dict[str, Any]] = []
    for step in steps:
        last = out[-1] if out else None
        near = last and last["action"] == step["action"] and all(abs(a - b) <= 8 for a, b in zip(last["box"], step["box"]))
        if near and step["action"] == "click":
            last["times"] += 1
            last["after"] = step["after"]
        elif near and step["action"] == "fill":
            last.update(value=step["value"], after=step["after"], before=step["before"])
        else:
            out.append({**step, "times": 1})
    return out


def sentence(step: dict[str, Any]) -> str:
    if step.get("text"):
        return step["text"]
    name = f"**{step['name']}**" if step["name"] else "the marked spot"
    if step["action"] == "fill":
        field = step["name"].lower()
        what = f"the {field}" if step["private"] else f"“{step['value']}”" if step["value"] else "the text"
        return f"Type {what} in {name}."
    if step["action"] in ("check", "uncheck"):
        return f"{'Tick' if step['action'] == 'check' else 'Untick'} {name}."
    again = "" if step["times"] < 2 else " twice" if step["times"] == 2 else f" {step['times']} times"
    return f"Choose {name}{again}."


class GuideRail(Tool):
    slug = "guiderail"
    panel = True
    name = "GuideRail"
    tagline = "Turn a recording of a task into an illustrated guide."
    sample = "Someone printing a visitor badge, with a name and email address typed in"
    models = ("ocr", "ner")
    method = ("Reads buttons and fields in the picture, and spots names", "Pointer tracking, joining repeated clicks, covering private text, and checking for jumps between steps")
    untested = "Recordings of real apps, scrolling, drag and drop, menus that open on hover, and phones"
    inputs = [Input("recording", "Screen recording with the pointer showing", ".mp4,.mov,.mkv,.webm", "Up to 1,500 frames.")]
    options = [Option("title", "What the guide is for", help="Used as its title, such as “Print a visitor badge”.")]
    sample_options = {"title": "Print a visitor badge"}
    actions = [Action("edit", "Edit the guide", "Change the title and the wording of steps, or leave steps out. Rebuilds the guide.",
                      {"title": {"type": "string", "maxLength": 200}, "steps": {"type": "array", "maxItems": 200, "items": {"type": "object", "properties": {"keep": {"type": "boolean"}, "text": {"type": "string", "maxLength": 1000}}, "additionalProperties": False}}}, ["title", "steps"], "decide")]
    cases = [
        Case("sample", "Printing a visitor badge", "“Add a guest” was clicked three times and becomes one step. The visitor's name and email are covered.", r"^A guide with 5 steps"),
        Case("tricky", "A recording with a piece cut out", "The screen jumps to a new page and nothing shows how. GuideRail should say a step is missing.", r"step may be missing"),
        Case("other", "A recording where nothing happens", "The pointer moves about, but nothing is clicked. There's nothing to write a guide from.", r"no steps to write", stops=True),
    ]
    limits = ["It sees only what the recording shows. Keyboard shortcuts and clicks that change nothing are missed.", "It covers private text it recognises. Check every picture before you share the guide.",
              "It never opens your app or repeats the actions."]

    def fixture(self, folder: Path) -> Files:
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ASSETS / "badge.mp4", folder / "visitor-badge.mp4")
        return {"recording": [folder / "visitor-badge.mp4"]}

    def case(self, folder: Path, key: str) -> Files:
        if key == "tricky":
            shutil.copyfile(ASSETS / "desk.mp4", folder / "book-a-desk.mp4")
            return {"recording": [folder / "book-a-desk.mp4"]}
        from PIL import Image, ImageDraw

        frames = []
        for n in range(30):
            page = Image.new("RGB", (360, 240), (250, 250, 250))
            pen = ImageDraw.Draw(page)
            pen.rectangle((30, 40, 200, 80), outline=(60, 70, 90), width=2)
            hop = min(n, 4) - max(0, min(n - 12, 3))  # across, a rest, and part of the way back
            x, y = 40 + 60 * hop, 110 + 25 * hop
            pen.polygon([(x + a, y + b) for a, b in ((0, 0), (0, 17), (4, 13), (7, 20), (10, 19), (7, 12), (13, 12))], fill="black", outline="white")
            frames.append((n / 10, np.asarray(page)))
        write_video(folder / "just-moving.mp4", frames, 10)
        return {"recording": [folder / "just-moving.mp4"]}

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        frames, times = read_frames(files["recording"][0], ctx)
        screen = Screen(frames, times, [])
        steps, heard = find_steps(screen, ctx)
        if not steps:
            raise UserError("Nothing changed on screen while the pointer was resting, so there are no steps to write.")
        doubts = [d for d in heard if "was read from the picture. Check the spelling" not in d]
        same = same_screen(screen, steps, 400)
        jumps = [n for n, (a, b) in enumerate(zip(steps, steps[1:]), 1) if not same(a["after"], b["before"])]
        for n in jumps:
            steps[n]["jump"] = True
        dropped = len(steps)
        cut(steps, same_screen(screen, steps))
        steps = collapse([s for s in steps if s["keep"]])
        for step in steps:
            step["keep"], step["private"] = True, step["action"] == "fill" and is_private(step["name"], step["value"])
        ctx.step("Covering private text", 0.85)
        # A picture before the click shows where to click. After typing, it shows the filled field.
        picks = [s["after"] if s["action"] == "fill" else s["before"] for s in steps]
        reads = {i: screen.lines(i) for i in {*picks, len(frames) - 1}}
        secret = {w for s in steps if s["private"] for w in [s["value"], *re.findall(r"[\w'’-]{3,}", s["value"])] if len(w) >= 3}
        known = _names(list(reads.values())) | secret
        covered = 0
        for n, (step, index) in enumerate(zip(steps, picks), 1):
            covered += self._picture(out / f"step-{n}.png", screen.clean(index), reads[index], known, step["box"], steps, index)
            if step.get("jump"):
                doubts.append(f"The screen changed between step {n - 1} and step {n}, and nothing shows why. A step may be missing.")
            step.update(value="" if step["private"] else step["value"], picture=f"step-{n}.png")
        last = steps[-1]
        before = {q.text for q in screen.lines(last["before"])}
        news = [q for q in reads[len(frames) - 1] if q.text not in before and q.score > 0.7]
        ending = ""
        if news:
            ending = news[-1].text
            for hit in sorted(_scan([news[-1]], known, True), key=lambda h: -len(h["text"])):
                if hit["text"]:
                    ending = ending.replace(hit["text"], "…")
            ending = re.sub(r"…(\s*…)+", "…", ending)
        title = opts["title"].strip() or (max(reads[picks[0]], key=lambda q: q.box[3] - q.box[1]).text if reads[picks[0]] else "") or "How to do this"
        state = {"title": title, "steps": steps, "ending": ending, "doubts": doubts, "covered": covered, "joined": dropped - len(steps)}
        return self.write(out, state)

    def _picture(self, path: Path, image: np.ndarray, lines: list[models.Line], known: set[str], box: list[int], steps: list[dict[str, Any]], index: int) -> int:
        image, hidden = image.copy(), 0
        areas = [h["box"] for h in _scan(lines, known, True)]
        for s in steps:  # whole typed fields, once they've been filled in
            if s["action"] == "fill" and s["private"] and s["after"] <= index:
                a, b, c, d = s["box"]
                inside = [q.box for q in lines if a <= (q.box[0] + q.box[2]) / 2 <= c and b <= (q.box[1] + q.box[3]) / 2 <= d]
                areas += inside or [(a + 6, b + 6, c - 6, d - 6)]
        height, width = image.shape[:2]
        for a, b, c, d in areas:
            cv2.rectangle(image, (max(0, int(a) - 3), max(0, int(b) - 2)), (min(width, int(c) + 3), min(height, int(d) + 2)), COVER, -1)
            hidden += 1
        a, b, c, d = box
        cv2.rectangle(image, (a - 5, b - 5), (c + 5, d + 5), (200, 80, 20), 3)
        x0, y0, x1, y1 = max(0, a - 90), max(0, b - 80), min(width, max(c + 90, a + 270)), min(height, d + 80)
        cv2.imwrite(str(path), cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_RGB2BGR))
        return hidden

    def write(self, out: Path, state: dict[str, Any]) -> Result:
        kept = [s for s in state["steps"] if s["keep"]]
        lines, parts = [f"# {state['title']}", ""], []
        for n, step in enumerate(kept, 1):
            text = sentence(step)
            plain = text.replace("**", "")
            if step.get("jump"):
                lines += ["> A step may be missing here. The recording jumps to a new screen.", ""]
                parts.append(r.el("p", r.el("b", "A step may be missing here."), " The recording jumps to a new screen."))
            lines += [f"{n}. {text}", "", f"   ![{plain}]({step['picture']})", ""]
            parts.append(r.el("section", r.el("h2", f"{n}. {plain}"), r.image(out / step["picture"], plain)))
        if state["ending"]:
            lines += [f"You should now see “{state['ending']}”.", ""]
            parts.append(r.el("p", f"You should now see “{state['ending']}”."))
        (out / "guide.md").write_text("\n".join(lines), "utf-8")
        (out / "steps.json").write_text(json.dumps(state, indent=1, ensure_ascii=False), "utf-8")
        headline = f"A guide with {len(kept)} step{'s' if len(kept) != 1 else ''}. Check the pictures before you share it."
        r.write(out / "report.html", state["title"], r.el("h1", state["title"]), r.doubts(state["doubts"]), *parts)
        return Result(headline, [("Repeated or undone clicks joined", str(state["joined"])), ("Private pieces covered", str(state["covered"]))], state["doubts"], ["guide.md", *[s["picture"] for s in kept], "steps.json", "report.html"],
                      data={"title": state["title"], "steps": [{"text": sentence(s), "keep": s["keep"], "picture": s["picture"]} for s in state["steps"]], "ending": state["ending"]},
                      warning="Check that no private details are left in the pictures.")

    def act(self, out: Path, action: str, payload: dict[str, Any], ctx: Ctx) -> Result:
        if action != "edit":
            return super().act(out, action, payload, ctx)
        state = json.loads((out / "steps.json").read_text("utf-8"))
        given = payload.get("steps")
        if not isinstance(given, list) or len(given) != len(state["steps"]):
            raise UserError(f"Send all {len(state['steps'])} steps, in order.")
        for step, new in zip(state["steps"], given):
            step["keep"] = bool(new.get("keep", step["keep"]))
            if str(new.get("text", "")).strip():
                step["text"] = re.sub(r"\s+", " ", str(new["text"])[:1000]).strip()
        if not any(s["keep"] for s in state["steps"]):
            raise UserError("Keep at least one step.")
        state["title"] = re.sub(r"\s+", " ", str(payload.get("title", "")))[:200].strip() or state["title"]
        return self.write(out, state).save(out)

    def preview(self, out: Path, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        state = json.loads((out / "steps.json").read_text("utf-8"))
        rows = [{"row": n, "first_cells": [f"Step {n}"], "before": sentence(old) if old["keep"] else "left out", "after": (new.get("text") or sentence(old)) if new.get("keep", old["keep"]) else "left out"} for n, (old, new) in enumerate(zip(state["steps"], payload.get("steps", [])), 1)]
        rows = [x for x in rows if x["before"] != x["after"]]
        return {"columns": [], "rows": rows, "rows_changed": len(rows), "why": [f"Title: {payload.get('title', '')}"], "undo": "Edit the guide again to change it back. The recording isn't touched."}

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        right = total = plain_right = plain_steps = made = leaks = plain_leaks = secrets = gaps = found_gaps = 0
        for path in sorted((ASSETS / "held-out").glob("*.mp4")):
            truth = json.loads(path.with_suffix("").with_suffix(".truth.json").read_text())["steps"]
            out = work / path.stem
            out.mkdir(parents=True)
            result = self.run({"recording": [path]}, out, self.opts(), ctx)
            state = json.loads((out / "steps.json").read_text())
            want = [(a, b.lower(), c if a == "click" else 1) for a, b, c in (t for t in truth if t[0] != "missing")]
            got = [(s["action"], s["name"].lower(), s["times"]) for s in state["steps"]]
            total += len(want)
            made += len(got)
            right += sum(w in got for w in want)
            frames, times = read_frames(path, ctx)
            raw, _ = find_steps(Screen(frames, times, []), ctx)
            plain_steps += len(raw)
            plain_right += sum((a, b, c) in [(s["action"], s["name"].lower(), 1) for s in raw] for a, b, c in want)
            gaps += sum(t[0] == "missing" for t in truth)
            found_gaps += sum("may be missing" in d for d in result.uncertain)
            private = [t[2] for t in truth if t[0] == "fill" and is_private(t[1], t[2])]
            secrets += len(private)
            shown = " ".join(q.text for p in out.glob("step-*.png") for q in models.read_text(cv2.imread(str(p)))) + (out / "guide.md").read_text()
            leaks += sum(v.lower().replace(" ", "") in shown.lower().replace(" ", "") for v in private)
            end = " ".join(q.text for q in models.read_text(cv2.cvtColor(frames[-1], cv2.COLOR_RGB2BGR)))
            plain_leaks += sum(v.lower().replace(" ", "") in end.lower().replace(" ", "") for v in private)
        return {"what": "Three held-out recordings of made-up tasks, with repeated clicks, private details and one missing step.",
                "guiderail": {"steps_right": f"{right} of {total}", "steps_written": made, "private_details_left_showing": f"{leaks} of {secrets}", "missing_steps_noticed": f"{found_gaps} of {gaps}"},
                "baseline": {"method": "One step for every click, with full screenshots", "steps_right": f"{plain_right} of {total}", "steps_written": plain_steps, "private_details_left_showing": f"{plain_leaks} of {secrets}", "missing_steps_noticed": f"0 of {gaps}"}}
