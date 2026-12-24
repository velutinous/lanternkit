"""ReproCut: turn a screen recording into a short bug report and a Playwright test a person can edit."""
from __future__ import annotations

import json
import re
import shutil
import time
from collections import Counter
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .. import models
from ..core import report as r
from ..core.tool import Action, Case, Ctx, Files, Input, Option, Result, Tool, UserError
from .veilframe import Media, write_video

ASSETS = Path(__file__).parent.parent / "assets" / "reprocut"
CHANGED = 36  # grey levels; compression noise in recordings stays below this
STILL = 2  # pixels the pointer may wander and still count as resting
ROLES = {"button", "link", "textbox", "checkbox", "radio", "combobox", "searchbox", "tab", "menuitem", "switch"}
TYPING = {"textbox", "searchbox"}


# --- the pointer --------------------------------------------------------------
def read_frames(path: Path, ctx: Ctx) -> tuple[list[np.ndarray], list[float]]:
    media = Media(path)
    if media.count > 1500:
        raise UserError(f"This recording has {media.count:,} frames. Trim it to 1,500 or fewer first.")
    if media.count * media.width * media.height > 3e9:
        raise UserError("This recording is too large to hold in memory. Trim it, or make the picture smaller.")
    frames, times = [], []
    for index, when, rgb in media.frames():
        ctx.step(f"Reading frame {index + 1} of {media.count}", 0.2 * index / media.count)
        frames.append(rgb)
        times.append(when)
    return frames, times


def _blobs(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, list[tuple[int, int, int, int]]]:
    diff = cv2.absdiff(a, b) > CHANGED
    if not diff.any():
        return diff, []
    _, _, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate(diff.astype("uint8"), np.ones((9, 9))), connectivity=8)
    boxes = []
    for x, y, w, h, _ in stats[1:]:
        ys, xs = np.nonzero(diff[y : y + h, x : x + w])
        if len(xs) >= 6:
            boxes.append((int(x + xs.min()), int(y + ys.min()), int(x + xs.max()) + 1, int(y + ys.max()) + 1))
    return diff, boxes


def learn_pointer(grey: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray] | None:
    """Find the shape that jumps from place to place: gone from one spot, there in another, and otherwise the same."""
    best, most = None, 40
    for a, b in zip(grey, grey[1:]):
        diff, boxes = _blobs(a, b)
        if len(boxes) != 2 or any(max(x[2] - x[0], x[3] - x[1]) > 64 for x in boxes):
            continue
        for old, new in (boxes, boxes[::-1]):
            w, h = min(old[2] - old[0], new[2] - new[0]), min(old[3] - old[1], new[3] - new[1])
            if abs((old[2] - old[0]) - (new[2] - new[0])) > 4 or abs((old[3] - old[1]) - (new[3] - new[1])) > 4:
                continue
            there = a[old[1] : old[1] + h, old[0] : old[0] + w]
            here = b[new[1] : new[1] + h, new[0] : new[0] + w]
            mask = (cv2.absdiff(there, here) < CHANGED) & diff[old[1] : old[1] + h, old[0] : old[0] + w] & diff[new[1] : new[1] + h, new[0] : new[0] + w]
            # The bare background matches itself just as well. The pointer is the one that stands out from what surrounds it.
            if mask.all() or not mask.any() or abs(float(here[mask].mean()) - float(np.median(here[~mask]))) < CHANGED:
                continue
            if mask.sum() > most and mask.sum() > 0.6 * diff[new[1] : new[1] + h, new[0] : new[0] + w].sum():
                best, most = (here.copy(), mask.astype("uint8")), int(mask.sum())
    return best


def track(grey: list[np.ndarray], pointer: tuple[np.ndarray, np.ndarray]) -> list[tuple[int, int] | None]:
    shape, mask = pointer
    h, w = shape.shape
    spots: list[tuple[int, int] | None] = []
    last = None

    def look(area: np.ndarray, dx: int, dy: int):
        if area.shape[0] < h or area.shape[1] < w:
            return 1e9, (0, 0)
        found = cv2.matchTemplate(area, shape, cv2.TM_SQDIFF, mask=mask)
        low, _, at, _ = cv2.minMaxLoc(np.nan_to_num(found, nan=1e12, posinf=1e12))
        return (low / mask.sum()) ** 0.5, (at[0] + dx, at[1] + dy)

    for index, image in enumerate(grey):
        if index and last and np.array_equal(image, grey[index - 1]):
            spots.append(last)
            continue
        off, spot = 1e9, (0, 0)
        if last:
            x, y = max(0, last[0] - 160), max(0, last[1] - 160)
            off, spot = look(image[y : last[1] + 160 + h, x : last[0] + 160 + w], x, y)
        if off > 25:
            off, spot = look(image, 0, 0)
        last = spot if off <= 45 else None
        spots.append(last)
    return spots


# --- what happened ------------------------------------------------------------
def _inside(box, x: float, y: float, slack: float = 0) -> bool:
    return box[0] - slack <= x <= box[2] + slack and box[1] - slack <= y <= box[3] + slack


class Screen:
    """What was on screen at one moment, from the accessibility snapshot when there is one and from reading the pixels when there isn't."""

    def __init__(self, frames: list[np.ndarray], times: list[float], snapshots: list[dict[str, Any]]):
        self.frames, self.times, self.snapshots, self._read = frames, times, snapshots, {}
        self.spots: list[tuple[int, int] | None] = [None] * len(frames)
        self.size = (0, 0)

    def snapshot(self, index: int, after: bool = False) -> list[dict[str, Any]] | None:
        when, chosen = self.times[index], None
        for snap in self.snapshots:
            if snap["time"] <= when + (0.02 if after else -0.02) or chosen is None and not after:
                chosen = snap["elements"]
        return chosen

    def clean(self, index: int, later: bool = False) -> np.ndarray:
        """The frame without the pointer. What it covers comes from the nearest frame where it was elsewhere and the area around it looked the same."""
        image, spot = self.frames[index], self.spots[index]
        if not spot:
            return image
        h, w = self.size
        x0, y0, x1, y1 = max(0, spot[0] - 6), max(0, spot[1] - 6), spot[0] + w + 8, spot[1] + h + 8
        a, b, c, d = max(0, x0 - 8), max(0, y0 - 8), x1 + 8, y1 + 8
        ring = np.ones(image[b:d, a:c].shape[:2], bool)
        ring[y0 - b : y1 - b, x0 - a : x1 - a] = False
        out = image.copy()
        for other in sorted(range(len(self.frames)), key=lambda i: (later and i < index, abs(i - index))):
            there = self.spots[other]
            if there and (abs(there[0] - spot[0]) > w + 24 or abs(there[1] - spot[1]) > h + 24):
                patch = self.frames[other]
                if (cv2.absdiff(patch[b:d, a:c], image[b:d, a:c]).max(axis=2)[ring] > CHANGED).sum() < 4:
                    out[y0:y1, x0:x1] = patch[y0:y1, x0:x1]
                    return out
        out[y0:y1, x0:x1] = np.median(image[b:d, a:c][ring], axis=0)
        return out

    def lines(self, index: int) -> list[models.Line]:
        if index not in self._read:
            self._read[index] = models.read_text(cv2.cvtColor(self.clean(index), cv2.COLOR_RGB2BGR))
        return self._read[index]


def _by_pixels(screen: Screen, index: int, x: int, y: int, changed: tuple[int, int, int, int]) -> dict[str, Any]:
    """Work out the control under the pointer from outlines and nearby words."""
    grey = cv2.cvtColor(screen.clean(index), cv2.COLOR_RGB2GRAY)
    edges = cv2.dilate(cv2.Canny(grey, 40, 120), np.ones((2, 2)))
    outlines = [cv2.boundingRect(c) for c in cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]]
    around = [(a, b, a + w, b + h) for a, b, w, h in outlines if _inside((a, b, a + w, b + h), x, y, 2) and 12 <= h <= 90 and w >= 12 and w < grey.shape[1] * 0.95]
    lines = [q for q in screen.lines(index) if q.text.strip()]
    small = [b for b in around if max(b[2] - b[0], b[3] - b[1]) <= 34 and min(b[2] - b[0], b[3] - b[1]) >= 12]
    beside = sorted((q for q in lines if q.box[0] >= x and min(q.box[3], y + 14) - max(q.box[1], y - 14) > 6), key=lambda q: q.box[0])
    if small and beside and changed[2] - changed[0] <= 40:
        return {"role": "checkbox", "name": beside[0].text.strip(), "box": list(min(small, key=lambda b: b[2] - b[0])), "score": beside[0].score}
    big = sorted((b for b in around if b[2] - b[0] > 40), key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
    for box in big:
        words = [q for q in lines if _inside(box, (q.box[0] + q.box[2]) / 2, (q.box[1] + q.box[3]) / 2)]
        typed = _inside(box, (changed[0] + changed[2]) / 2, (changed[1] + changed[3]) / 2)
        if typed and changed[3] - changed[1] < box[3] - box[1]:
            above = [q for q in lines if q.box[3] <= box[1] + 6 and q.box[0] < box[2] and q.box[2] > box[0]]
            left = [q for q in lines if q.box[2] <= box[0] + 6 and min(q.box[3], box[3]) - max(q.box[1], box[1]) > 6]
            near = max(left, key=lambda q: q.box[2]) if left else max(above, key=lambda q: q.box[3]) if above else None
            if near:
                return {"role": "textbox", "name": near.text.strip().rstrip(":*"), "box": list(box), "score": near.score}
        if words:
            return {"role": "button", "name": " ".join(q.text.strip() for q in words), "box": list(box), "score": min(q.score for q in words)}
    under = [q for q in lines if _inside(q.box, x, y, 6)]
    if under:
        return {"role": "button", "name": under[0].text.strip(), "box": [round(v) for v in under[0].box], "score": under[0].score}
    return {"role": "unknown", "name": "", "box": [x - 12, y - 12, x + 12, y + 12], "score": 0.0}


def find_steps(screen: Screen, ctx: Ctx) -> tuple[list[dict[str, Any]], list[str]]:
    grey = [cv2.cvtColor(f, cv2.COLOR_RGB2GRAY) for f in screen.frames]
    doubts: list[str] = []
    ctx.step("Following the pointer", 0.2)
    pointer = learn_pointer(grey)
    if pointer is None:
        raise UserError("Couldn't find a moving pointer in this recording. Record again with the pointer showing.")
    spots = track(grey, pointer)
    lost = sum(s is None for s in spots)
    if lost:
        doubts.append(f"The pointer couldn't be followed on {lost} of {len(spots)} frames, so a step there may be missing.")
    h, w = screen.size = pointer[0].shape
    screen.spots = spots

    def without_pointer(i: int, *others: int) -> np.ndarray:
        """Where frame i differs from the one before, leaving out the pointer in both."""
        diff = cv2.absdiff(grey[i], grey[others[0]]) > CHANGED
        for j in (i, *others):
            if spots[j]:
                x, y = spots[j]
                diff[max(0, y - 8) : y + h + 8, max(0, x - 8) : x + w + 8] = False
        return diff

    # A change while the pointer rests is something the person did there.
    dwells, start = [], 0
    for i in range(1, len(grey) + 1):
        moved = i == len(grey) or not spots[i] or not spots[start] or max(abs(spots[i][0] - spots[start][0]), abs(spots[i][1] - spots[start][1])) > STILL
        if moved:
            if i - start >= 3 and spots[start]:
                dwells.append((start, i - 1))
            start = i
    steps: list[dict[str, Any]] = []
    for number, (first, last) in enumerate(dwells):
        ctx.step("Working out each step", 0.3 + 0.5 * number / max(1, len(dwells)))
        x, y = spots[first]
        changes = []
        for i in range(first + 1, last + 1):
            diff = without_pointer(i, i - 1)
            diff = cv2.morphologyEx(diff.astype("uint8"), cv2.MORPH_OPEN, np.ones((2, 2)))  # one-pixel flicker along outlines is compression
            if diff.sum() >= 8:
                ys, xs = np.nonzero(diff)
                changes.append((i, (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)))
        if not changes:
            if last - first >= 4 and number:
                snap = screen.snapshot(first) or []
                under = [e for e in snap if e["role"] in ROLES and _inside(e["box"], x, y)]
                if under:
                    doubts.append(f"At {screen.times[first]:.1f} s the pointer rested on “{under[0]['name']}” and nothing changed. If that was a click, it isn't in the steps.")
            continue
        while changes:
            when, area = changes[0]
            before = when - 1
            snap = screen.snapshot(before)
            element, source = None, "accessibility snapshot"
            if snap is not None:
                under = [e for e in snap if e["role"] in ROLES and _inside(e["box"], x, y, 1)]
                element = min(under, key=lambda e: (e["box"][2] - e["box"][0]) * (e["box"][3] - e["box"][1])) if under else None
            if element is None:
                element, source = _by_pixels(screen, before, x, y, area), "read from the picture"
            step = {"time": round(screen.times[when], 2), "role": element["role"], "name": element["name"], "box": [int(v) for v in element["box"]], "source": source,
                    "pointer": [x, y], "before": before, "value": "", "keep": True, "note": ""}
            if element["role"] in TYPING:
                step.update(action="fill", after=last, value=_typed(screen, element, last, source))  # the pointer can hide the last few letters
                changes = []
                if not step["value"]:
                    doubts.append(f"Something was typed in “{step['name']}”, but it couldn't be read. Fill it in.")
            else:
                step.update(action="click" if element["role"] != "checkbox" else "check", after=min(when + 1, last))
                if element["role"] == "checkbox" and _was_on(screen, element, when):
                    step["action"] = "uncheck"
                changes = [c for c in changes if c[0] > when + 2]
            if element["role"] == "unknown":
                doubts.append(f"At {step['time']} s something was clicked, but its name couldn't be read. Fill it in before you use the test.")
            elif source != "accessibility snapshot":
                doubts.append(f"“{step['name']}” was read from the picture{' and was hard to read' if element.get('score', 1) < 0.85 else ''}. Check the spelling.")
            steps.append(step)
    return steps, doubts


def _was_on(screen: Screen, element: dict[str, Any], when: int) -> bool:
    if "value" in element:
        return element["value"] == "true"
    a, b, c, d = element["box"]
    ink = [float(cv2.cvtColor(screen.clean(i)[b:d, a:c], cv2.COLOR_RGB2GRAY).mean()) for i in (when - 1, when)]
    return ink[0] < ink[1]  # a ticked box is darker


def _typed(screen: Screen, element: dict[str, Any], after: int, source: str) -> str:
    if source == "accessibility snapshot":
        for e in screen.snapshot(after, after=True) or []:
            if e["role"] == element["role"] and e["name"] == element["name"] and e.get("value"):
                return str(e["value"])
    a, b, c, d = (int(v) for v in element["box"])
    crop = cv2.cvtColor(screen.clean(after, later=True)[max(0, b + 4) : d - 4, max(0, a + 4) : c - 4], cv2.COLOR_RGB2BGR)
    crop = cv2.copyMakeBorder(crop, 20, 20, 20, 20, cv2.BORDER_REPLICATE)
    for scale in (1, 3):  # one or two characters are often missed at normal size
        big = crop if scale == 1 else cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        if text := " ".join(q.text for q in models.read_text(big)).strip():
            return text
    return ""


def same_screen(screen: Screen, steps: list[dict[str, Any]], enough: int = 25):
    """A test for whether two frames show the same thing, leaving out the pointer."""
    def same(a: int, b: int) -> bool:
        if screen.snapshots and screen.snapshot(a, after=True) != screen.snapshot(b, after=True):
            return False
        diff = (cv2.absdiff(cv2.cvtColor(screen.frames[a], cv2.COLOR_RGB2GRAY), cv2.cvtColor(screen.frames[b], cv2.COLOR_RGB2GRAY)) > CHANGED).astype("uint8")
        for i in (a, b):  # ignore the pointer, which may have moved
            for step in steps:
                if i in (step["before"], step["after"]) and step.get("pointer"):
                    x, y = step["pointer"]
                    diff[max(0, y - 6) : y + 40, max(0, x - 6) : x + 40] = 0
        return int(diff.sum()) < enough
    return same


def cut(steps: list[dict[str, Any]], same: Any) -> list[tuple[int, int]]:
    """Drop runs of steps that leave the screen exactly as it was. Longest run first, so nested loops go together."""
    cuts, i = [], 0
    while i < len(steps):
        j = next((j for j in range(len(steps) - 1, i - 1, -1) if same(steps[i]["before"], steps[j]["after"])), None)
        if j is not None and j < len(steps) - 1:  # never cut the last step: it shows the problem
            for step in steps[i : j + 1]:
                step.update(keep=False, note="The screen ended up exactly as it was before this")
            cuts.append((i, j))
            i = j + 1
        else:
            i += 1
    return cuts


# --- what to hand over --------------------------------------------------------
def words(step: dict[str, Any], doing: bool = False) -> str:
    name = f"“{step['name']}”" if step["name"] else "an item whose name couldn't be read"
    if doing:
        return {"click": "choosing", "check": "ticking", "uncheck": "unticking", "fill": "typing in"}[step["action"]] + f" {name}"
    return {"click": f"Choose {name}", "check": f"Tick {name}", "uncheck": f"Untick {name}", "fill": f"Type “{step['value']}” in {name}"}[step["action"]]


def playwright(steps: list[dict[str, Any]], expected: str, title: str) -> str:
    q = lambda text: json.dumps(text, ensure_ascii=True)
    body = []
    does = {"click": lambda s: "click()", "check": lambda s: "check()", "uncheck": lambda s: "uncheck()", "fill": lambda s: f"fill({q(s['value'])})"}
    for step in (s for s in steps if s["keep"]):
        if not step["name"]:
            body.append(f"        # TODO: name the item at {step['box']}, {step['time']} seconds into the recording\n        raise AssertionError(\"One step still needs a name\")")
            continue
        labelled = step["role"] in TYPING | {"checkbox", "radio", "combobox"}
        find = f"page.get_by_label({q(step['name'])}, exact=True)" if labelled else f"page.get_by_role({q(step['role'])}, name={q(step['name'])}, exact=True)"
        body.append(f"        {find}.{does[step['action']](step)}")
    return f'''"""{title.replace('"', "'").replace(chr(92), "/")}

Written by ReproCut from a recording. Read it before you run it. It only opens pages on this computer:

    pip install pytest playwright && playwright install chromium
    REPRO_URL=http://localhost:3000/ pytest test_repro.py
"""
import os
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

EXPECTED = {q(expected)}  # what should be on the page at the end


def is_local(url):
    return urlsplit(url).scheme in ("file", "data", "blob", "about") or urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1")


def test_repro():
    url = os.environ.get("REPRO_URL", "")
    if not url:
        pytest.skip("Set REPRO_URL to a copy of the app on this computer")
    assert is_local(url), "This test refuses to run against a live service"
    if not EXPECTED:
        pytest.skip("Fill in EXPECTED with what should have happened")
    with sync_playwright() as p:
        page = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH")).new_page()
        page.set_default_timeout(5000)
        page.route("**/*", lambda route: route.continue_() if is_local(route.request.url) else route.abort())
        page.goto(url)
{chr(10).join(body)}
        expect(page.get_by_text(EXPECTED, exact=True)).to_be_visible()
'''


class ReproCut(Tool):
    slug = "reprocut"
    panel = True
    name = "ReproCut"
    tagline = "Turn a screen recording into a short bug report and a test."
    sample = "A shop order form that charges too little when express delivery is ticked"
    models = ("ocr",)
    method = ("Reads names, typed text and results from the picture when there's no accessibility snapshot", "Pointer tracking, change detection, cutting steps that lead back to the same screen")
    untested = "Recordings of real apps, scrolling pages, drag and drop, keyboard-only use and mobile"
    inputs = [Input("recording", "Screen recording with the pointer showing", ".mp4,.mov,.mkv,.webm", "Up to 1,500 frames."),
              Input("snapshot", "Accessibility snapshots", ".json", "Optional. Names and boxes of what was on the page, with times.", required=False)]
    options = [Option("expected", "What should have appeared at the end", "text", "", help="Exact text, such as “Total: 32.00”. The test can't run without it.")]
    actions = [Action("edit", "Correct the steps", "Change which steps are kept, their names or values, and the expected text. Rebuilds the report and test.",
                      {"steps": {"type": "array", "maxItems": 200, "items": {"type": "object", "properties": {"keep": {"type": "boolean"}, "name": {"type": "string", "maxLength": 200}, "value": {"type": "string", "maxLength": 2000}}, "additionalProperties": False}},
                       "expected": {"type": "string", "maxLength": 500}}, ["steps", "expected"], "decide")]
    sample_options = {"expected": "Total: 32.00"}
    limits = [
        "It sees only what the recording shows. A click that changes nothing on screen can't be seen.",
        "Cut steps left the screen looking the same, but the app may still remember them. If the short version doesn't fail, put them back.",
        "It never opens your app or replays anything. The test refuses addresses that aren't on your computer.",
        "The report has pictures from the recording. Use VeilFrame first if they show private details.",
    ]

    cases = [
        Case("sample", "A shop form with a wrong total", "Five actions were recorded and three matter. The two help clicks lead back to the same screen, so they're left out.", r"Total: 14\.00"),
        Case("tricky", "A recording with no pointer", "The page changes, but nothing shows what was clicked. ReproCut should stop and say what's missing.", r"pointer", stops=True),
        Case("other", "A sign-up form, without accessibility data", "Names and typed text come from the picture alone, so each one is marked for checking.", r"read from the picture", options={"expected": ""}),
    ]

    def case(self, folder: Path, key: str) -> Files:
        if key == "other":
            shutil.copyfile(ASSETS / "held-out" / "signup.mp4", folder / "signup.mp4")
            return {"recording": [folder / "signup.mp4"]}
        frames = [np.full((240, 360, 3), 246 if n < 10 else 205, "uint8") for n in range(20)]
        write_video(folder / "no-pointer.mp4", ((n / 10, f) for n, f in enumerate(frames)), 10)
        return {"recording": [folder / "no-pointer.mp4"]}

    def fixture(self, folder: Path) -> Files:
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("order-form.mp4", "order-form.a11y.json", "order-buggy.html", "order-fixed.html"):
            shutil.copyfile(ASSETS / name, folder / name)
        return {"recording": [folder / "order-form.mp4"], "snapshot": [folder / "order-form.a11y.json"]}

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        frames, times = read_frames(files["recording"][0], ctx)
        snapshots = read_snapshots(files["snapshot"][0]) if files.get("snapshot") else []
        screen = Screen(frames, times, snapshots)
        steps, doubts = find_steps(screen, ctx)
        if not steps:
            raise UserError("Nothing changed on screen while the pointer was resting, so there are no steps to report.")

        ctx.step("Cutting steps that don't matter", 0.85)
        cut(steps, same_screen(screen, steps))
        if any(not s["keep"] for s in steps):
            doubts.append("Some steps were cut because the screen went back to how it was. The app may still remember them.")
        seen = ending(screen, steps[-1], snapshots)
        if not seen:
            doubts.append("No new text appeared after the last step, so say what you saw in the report yourself.")
        for number, step in enumerate(steps):
            shot = frames[step["before"]].copy()
            a, b, c, d = step["box"]
            cv2.rectangle(shot, (a - 5, b - 5), (c + 5, d + 5), (163, 52, 31), 3)
            cv2.imwrite(str(out / f"step-{number + 1:02d}.jpg"), cv2.cvtColor(shot, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 85])
        cv2.imwrite(str(out / "ending.jpg"), cv2.cvtColor(frames[-1], cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 85])
        state = {"steps": steps, "seen": seen, "doubts": doubts, "expected": str(opts["expected"]).strip(), "recording": files["recording"][0].name}
        return self.write(out, state)

    def write(self, out: Path, state: dict[str, Any]) -> Result:
        steps, expected, seen = state["steps"], state["expected"], state["seen"]
        kept = [s for s in steps if s["keep"]]
        doubts = list(state["doubts"])
        if not expected:
            doubts.append("Say what should have happened. Until then the test is skipped.")
        title = f"{seen or 'Unexpected result'} after {words(kept[-1], doing=True)}" if kept else "No steps kept"
        lines = [f"# {title}", "", "## Steps", "", *[f"{n}. {words(s)}" for n, s in enumerate(kept, 1)], "", "## What happened", "", seen or "Not readable from the recording.", "",
                 "## What should have happened", "", expected or "Fill this in.", "", "## Evidence", "",
                 *[f"- Step {n}: {s['time']} s into {state['recording']}, {s['source']}" for n, s in enumerate(kept, 1)]]
        dropped = [s for s in steps if not s["keep"]]
        if dropped:
            lines += ["", "## Left out", "", *[f"- {words(s)} at {s['time']} s. {s['note'] or 'Left out by you'}." for s in dropped]]
        (out / "bug-report.md").write_text("\n".join(lines) + "\n", "utf-8")
        (out / "test_repro.py").write_text(playwright(steps, expected, title), "utf-8")
        (out / "steps.json").write_text(json.dumps(state, indent=2, ensure_ascii=False), "utf-8")
        shots = [r.image(out / f"step-{n + 1:02d}.jpg", words(s), f"{words(s)} ({s['time']} s)") for n, s in enumerate(steps) if s["keep"]]
        r.write(out / "report.html", title, r.el("h1", title), r.doubts(doubts), r.el("h2", "Steps"), r.el("ol", *[r.el("li", words(s)) for s in kept]),
                r.table(["", "Text"], [["What happened", seen or "Not readable"], ["What should have happened", expected or "Not filled in"]]),
                r.el("h2", "Where each step was seen"), r.el("div", *shots, r.image(out / "ending.jpg", "End of the recording", "End of the recording"), class_="pair"),
                r.el("h2", "Left out") if dropped else "", r.table(["Step", "Time", "Why"], [[words(s), f"{s['time']} s", s["note"] or "Left out by you"] for s in dropped]) if dropped else "",
                r.el("h2", "The test"), r.el("pre", (out / "test_repro.py").read_text("utf-8")))
        return Result(title, [("Actions seen", str(len(steps))), ("Kept", str(len(kept))), ("Ends with", seen or "no new text")], doubts,
                      ["bug-report.md", "test_repro.py", "steps.json", "report.html"], data=state)

    def act(self, out: Path, action: str, payload: dict[str, Any], ctx: Ctx) -> Result:
        if action != "edit":
            return super().act(out, action, payload, ctx)
        state = json.loads((out / "steps.json").read_text("utf-8"))
        given = payload.get("steps")
        if not isinstance(given, list) or len(given) != len(state["steps"]):
            raise UserError(f"Send all {len(state['steps'])} steps, in order.")
        for step, new in zip(state["steps"], given):
            step.update({k: (bool(new[k]) if k == "keep" else str(new[k])[:2000]) for k in ("keep", "name", "value") if k in new})
        if not any(s["keep"] for s in state["steps"]):
            raise UserError("Keep at least one step.")
        state["expected"] = str(payload.get("expected", ""))[:500].strip()
        return self.write(out, state).save(out)

    def preview(self, out: Path, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        state = json.loads((out / "steps.json").read_text("utf-8"))
        changed = [{"row": n, "first_cells": [words(old)], "before": f"{'kept' if old['keep'] else 'left out'}: {old['name']} {old['value']}".strip(), "after": f"{'kept' if {**old, **new}['keep'] else 'left out'}: {({**old, **new})['name']} {({**old, **new})['value']}".strip()}
                   for n, (old, new) in enumerate(zip(state["steps"], payload.get("steps", [])), 1) if any(old.get(k) != v for k, v in new.items())]
        return {"columns": [], "rows": changed, "rows_changed": len(changed), "why": [f"Expected text: {payload.get('expected') or 'none'}"], "undo": "Edit the steps again to change them back. The recording isn't touched."}

    # measurement --------------------------------------------------------------
    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        """Three recordings of other pages, each with and without its accessibility snapshot. Their misses led to two fixes, so new recordings will do worse."""
        def measure(with_snapshot: bool) -> dict[str, Any]:
            tally, wrong = Counter(), []
            for name in HELD_OUT:
                truth = [tuple(s) for s in json.loads((ASSETS / "held-out" / f"{name}.truth.json").read_text())["steps"]]
                files = {"recording": [ASSETS / "held-out" / f"{name}.mp4"], "snapshot": [ASSETS / "held-out" / f"{name}.a11y.json"] if with_snapshot else []}
                out = work / f"{name}-{with_snapshot}"
                started = time.perf_counter()
                state = self.execute(files, out, {}, ctx).data
                tally["seconds"] += time.perf_counter() - started
                got = [(s["action"], s["name"], *([s["value"]] if s["action"] == "fill" else [])) for s in state["steps"]]
                tally["steps"] += len(truth)
                tally["right"] += sum(a == b for a, b in zip(got, truth))
                tally["extra"] += max(0, len(got) - len(truth))
                keep = [i for i, s in enumerate(state["steps"]) if s["keep"]]
                tally["cut_right"] += keep == NEEDED[name]
                if got != truth:
                    wrong.append({"clip": name, "found": got, "true": truth})
            return {"steps_exactly_right": f"{tally['right']} of {tally['steps']}", "extra_steps": tally["extra"], "clips_cut_to_the_shortest_steps": f"{tally['cut_right']} of {len(HELD_OUT)}",
                    "seconds_per_clip": round(tally["seconds"] / len(HELD_OUT), 1), **({"wrong": wrong} if wrong else {})}

        base = Counter()
        for name in HELD_OUT:
            truth = [tuple(s) for s in json.loads((ASSETS / "held-out" / f"{name}.truth.json").read_text())["steps"]]
            got = change_only(ASSETS / "held-out" / f"{name}.mp4")
            base["steps"] += len(truth)
            base["right"] += sum(a == b for a, b in zip(got, truth))
            base["extra"] += max(0, len(got) - len(truth))
        return {"what": "A step counts as right only if its action, name and typed text all match, in the right place in the list.", "reprocut": measure(True), "without_snapshot": {**measure(False), "first_run_before_any_fix": "5 of 16 steps, 1 extra. The pointer was being read as a letter, and short typed text was missed"},
                "baseline": {"method": "Every visible change is a click on the nearest text", "steps_exactly_right": f"{base['right']} of {base['steps']}", "extra_steps": base["extra"], "clips_cut_to_the_shortest_steps": f"0 of {len(HELD_OUT)}"}}


HELD_OUT = ("signup", "search", "booking")
NEEDED = {"signup": [0, 3, 4], "search": [3, 4], "booking": [2, 3, 4, 5]}


def read_snapshots(path: Path) -> list[dict[str, Any]]:
    try:
        given = json.loads(path.read_text("utf-8"))["snapshots"]
        found = [{"time": float(s["time"]), "elements": [{"role": str(e["role"]), "name": str(e["name"])[:200], "value": str(e.get("value", ""))[:2000], "box": [float(v) for v in e["box"]]}
                                                         for e in s["elements"]]} for s in given]
        if any(len(e["box"]) != 4 for s in found for e in s["elements"]):
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError):
        raise UserError(f"{path.name} isn't in the expected form. It needs “snapshots”, each with a “time” and “elements” that have a role, name and box.") from None
    return sorted(found, key=lambda s: s["time"])


def ending(screen: Screen, step: dict[str, Any], snapshots: list[dict[str, Any]]) -> str:
    """Text on the last frame that wasn't there before the last step."""
    last = len(screen.frames) - 1
    if snapshots:
        had = {e["name"] for e in screen.snapshot(step["before"], after=True) or []}
        return " ".join(e["name"] for e in screen.snapshot(last, after=True) or [] if e["name"] and e["name"] not in had)
    had = {re.sub(r"\W", "", q.text).lower() for q in screen.lines(step["before"])}
    return " ".join(q.text.strip() for q in screen.lines(last) if re.sub(r"\W", "", q.text).lower() not in had and q.score > 0.6)


def change_only(path: Path) -> list[tuple[str, ...]]:
    """The simple method: no pointer, no element names, no idea of typing."""
    found, previous = [], None
    for _, _, rgb in Media(path).frames():
        grey = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        if previous is not None:
            _, boxes = _blobs(previous[0], grey)
            for box in boxes[:1]:
                x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                if previous[1] is None:
                    previous = (previous[0], models.read_text(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)))
                near = min(previous[1], key=lambda q: abs((q.box[0] + q.box[2]) / 2 - x) + abs((q.box[1] + q.box[3]) / 2 - y), default=None)
                found.append(("click", near.text if near else ""))
            previous = (grey, previous[1])
        else:
            previous = (grey, None)
    return found
