"""FocusTrail: what goes wrong when someone uses a page with only a keyboard, shown step by step."""
from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .. import models
from ..core import report as r
from ..core.tool import Case, Ctx, Files, Input, Result, Tool, UserError
from .focustrail_pages import FAULTS, booking

ASSETS = Path(__file__).parent.parent / "assets" / "focustrail"
RULES = {"trap": ("Keyboard trap", "2.1.2 No Keyboard Trap"), "lost": ("Focus is lost", "2.4.3 Focus Order"), "ring": ("No visible focus", "2.4.7 Focus Visible"),
         "name": ("Control has no name", "4.1.2 Name, Role, Value"), "label": ("Name doesn't match the words shown", "2.5.3 Label in Name"), "mouse": ("Can't be reached by keyboard", "2.1.1 Keyboard")}


def load(walk: Path, screens: list[Path]) -> dict[str, Any]:
    try:
        data = json.loads(walk.read_text("utf-8"))
        steps = data["steps"]
        assert data["format"] == "focustrail/1" and 2 <= len(steps) <= 400
        for s in steps:
            assert isinstance(s["step"], int) and isinstance(s["key"], str) and isinstance(s["scroll"], (int, float)) and (s["focus"] is None or isinstance(s["focus"], int))
            for c in s["controls"]:
                assert isinstance(c["id"], int) and isinstance(c["name"], str) and isinstance(c["role"], str) and len(c["box"]) == 4 and all(isinstance(v, int) for v in c["box"])
    except (ValueError, KeyError, TypeError, AssertionError):
        raise UserError(f"{walk.name} isn't a FocusTrail walk. Record one with: python -m lanternkit.tools.focustrail_record page.html") from None
    by_name = {p.name: p for p in screens}
    missing = [s["screenshot"] for s in steps if s.get("screenshot") not in by_name]
    if missing:
        raise UserError(f"Add the screenshots that belong to this walk. Missing: {', '.join(map(str, missing[:4]))}{' and more' if len(missing) > 4 else ''}.")
    for s in steps:
        s["path"], s["by"] = by_name[s["screenshot"]], {c["id"]: c for c in s["controls"]}
    return data


def pixels(step: dict[str, Any]) -> np.ndarray:
    if "image" not in step:
        image = cv2.imread(str(step["path"]))
        if image is None:
            raise UserError(f"{step['screenshot']} isn't a picture this can open.")
        step["image"] = image
    return step["image"]


def spoken(keys: list[str]) -> str:
    """Tab, Tab, Enter becomes “Press Tab 2 times, then Enter”."""
    runs: list[list] = []
    for key in keys:
        if runs and runs[-1][0] == key:
            runs[-1][1] += 1
        else:
            runs.append([key, 1])
    return "Press " + ", then ".join(f"{k} {n} times" if n > 1 else k for k, n in runs) if runs else "Open the page"


def title(control: dict[str, Any]) -> str:
    return f"{control['role']} “{control['name']}”" if control["name"] else f"unnamed {control['role']}"


def examine(data: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    steps, found, doubts = data["steps"], [], []

    def add(kind: str, at: int, controls: list[dict[str, Any]], what: str) -> None:
        found.append({"kind": kind, "title": RULES[kind][0], "rule": RULES[kind][1], "step": at, "keys": [s["key"] for s in steps[1 : at + 1]], "controls": [title(c) for c in controls], "boxes": [c["box"] for c in controls if c["id"] in steps[at]["by"]], "what": what})

    # Focus that vanishes when a control is used. Tabbing off the end of the page isn't a loss.
    for before, now in zip(steps, steps[1:]):
        if now["key"] in ("Enter", "Space") and before["focus"] is not None and now["focus"] is None:
            used = before["by"].get(before["focus"])
            if used:
                gone = used["id"] not in now["by"]
                add("lost", now["step"], [used], f"Pressing {now['key']} on the {title(used)} {'removed it' if gone else 'took the focus away'}, and nothing else got the focus. A screen reader user is sent back to the top of the page.")

    # A trap: the same few controls twice over, while others wait.
    n = 1
    trapped: set[int] = set()
    while n < len(steps):
        end = n
        while end < len(steps) and steps[end]["key"] == steps[n]["key"]:
            end += 1
        run = steps[n:end]
        if steps[n]["key"] in ("Tab", "Shift+Tab"):
            path = [s["focus"] for s in run]
            for start in range(len(path)):
                ring = next((k for k in range(1, (len(path) - start) // 2 + 1) if None not in path[start:] and path[start : start + k] == path[start + k : start + 2 * k]), 0)
                if not ring:
                    continue
                last = run[start + 2 * ring - 1]
                inside = [last["by"][i] for i in dict.fromkeys(path[start : start + ring]) if i in last["by"]]
                outside = [c for c in last["controls"] if c["focusable"] and not c["disabled"] and c["id"] not in path]
                if not outside or not inside:
                    break
                later = steps[last["step"] + 1 :]
                ways = [s["key"] for s in later if s["key"] in ("Escape", "Shift+Tab")]
                left = any(s["focus"] is not None and s["focus"] not in {c["id"] for c in inside} for s in later)
                if all(c["modal"] for c in inside):
                    if not left:
                        doubts.append(f"Focus stays inside a dialog at step {last['step']}. That's right for a dialog, but the walk doesn't show a way to close it with the keyboard.")
                elif not left:
                    trapped = {c["id"] for c in outside}
                    add("trap", last["step"], inside, f"Tab goes round {len(inside)} control{'s' if len(inside) != 1 else ''} and never leaves. {len(outside)} other{'s' if len(outside) != 1 else ''} can't be reached this way: {', '.join(title(c) for c in outside[:4])}.")
                    if not ways:
                        doubts.append("The walk didn't try Escape or Shift+Tab inside the trap. Record those too before you call it a complete trap.")
                break
        n = end

    # Can you see where you are? Compare the control's surroundings with and without the focus.
    seen: set[int] = set()
    for step in steps:
        control = step["by"].get(step["focus"])
        if not control or control["id"] in seen:
            continue
        a, b, c, d = control["box"]
        other = next((s for s in steps if s["focus"] != control["id"] and s["scroll"] == step["scroll"] and s["by"].get(control["id"], {}).get("box") == control["box"] and abs(s["step"] - step["step"]) <= 3), None)
        if other is None or not (0 <= a and 0 <= b and c <= pixels(step).shape[1] and d <= pixels(step).shape[0]):
            continue
        seen.add(control["id"])
        cut = lambda s: pixels(s)[max(0, b - 8) : d + 8, max(0, a - 8) : c + 8].astype(int)
        if cut(step).shape == cut(other).shape and int((np.abs(cut(step) - cut(other)).max(axis=2) > 40).sum()) < 0.25 * (c - a + d - b):
            add("ring", step["step"], [control], f"Nothing on the screen changes when the {title(control)} gets the focus, so a keyboard user can't see where they are.")

    # Names, and controls only a mouse can use.
    checked: set[int] = set()
    words: dict[int, list] = {}
    for step in steps:
        height, width = pixels(step).shape[:2]
        for control in step["controls"]:
            a, b, c, d = control["box"]
            if control["id"] in checked or not (0 <= a < c <= width and 0 <= b < d <= height):
                continue
            checked.add(control["id"])
            if not control["focusable"] and not control["disabled"] and control["role"] in ("button", "link", "checkbox", "tab", "switch", "menuitem"):
                add("mouse", step["step"], [control], f"The {title(control)} is announced as a {control['role']}, but Tab skips it.")
            if control["role"] == "textbox" and control["name"]:
                continue
            if step["step"] not in words:
                words[step["step"]] = models.read_text(pixels(step))
            shown = " ".join(line.text for line in words[step["step"]] if a - 2 <= (line.box[0] + line.box[2]) / 2 <= c + 2 and b - 2 <= (line.box[1] + line.box[3]) / 2 <= d + 2)
            squash = lambda t: re.sub(r"[\W_]", "", t.lower())
            if not control["name"].strip():
                add("name", step["step"], [control], f"A screen reader only says “{control['role']}” here." + (f" The words shown are “{shown}”." if shown else " It shows a picture and no words."))
            elif len(squash(shown)) > 2 and squash(shown) not in squash(control["name"]) and control["role"] != "textbox":
                add("label", step["step"], [control], f"It shows “{shown}”, but its name is “{control['name']}”. People who use voice control say what they see.")

    reached = {s["focus"] for s in steps}
    last = steps[-1]
    missed = [c for c in last["controls"] if c["focusable"] and not c["disabled"] and c["id"] not in reached | trapped]
    if missed:
        doubts.append(f"This walk never got to {len(missed)} control{'s' if len(missed) != 1 else ''}: {', '.join(title(c) for c in missed[:5])}. Record a longer walk to check them.")
    order = list(RULES)
    return sorted(found, key=lambda f: (order.index(f["kind"]), f["step"])), doubts


REPLAY = '''"""Replays a FocusTrail walk and checks its findings again. Made from a fixed template: the only thing filled in is DATA.

    pip install pytest playwright && playwright install chromium
    PAGE=http://localhost:3000/booking python -m pytest {name}

Only addresses on this computer and local files are opened.
"""
import json
import os
from pathlib import Path
from urllib.parse import urlparse

import pytest
from playwright.sync_api import sync_playwright

DATA = json.loads({data})
FOCUS = "(() => {{ const e = document.activeElement; return !e || e === document.body ? null : (e.getAttribute('aria-label') || e.innerText || (e.labels && e.labels[0] && e.labels[0].innerText) || e.tagName).trim(); }})()"


@pytest.fixture(scope="module")
def walk():
    page_address = os.environ["PAGE"]
    if Path(page_address).exists():
        page_address = Path(page_address).resolve().as_uri()
    parts = urlparse(page_address)
    assert parts.scheme == "file" or parts.hostname in ("127.0.0.1", "localhost", "::1"), "Use a page on this computer"
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None)
        page = browser.new_page(viewport={{"width": 720, "height": 560}})
        page.goto(page_address)
        seen = [page.evaluate(FOCUS)]
        for key in DATA["keys"]:
            page.keyboard.press(key)
            page.wait_for_timeout(60)
            seen.append(page.evaluate(FOCUS))
        yield seen
        browser.close()


@pytest.mark.parametrize("step", DATA["lost"])
def test_focus_goes_somewhere_after_using_a_control(walk, step):
    assert walk[step] is not None, f"Nothing has the focus after step {{step}}"


@pytest.mark.parametrize("first,last,size", DATA["traps"])
def test_tab_gets_out(walk, first, last, size):
    assert len(set(walk[first:last + 1])) > size, f"Tab only ever reaches {{sorted(set(map(str, walk[first:last + 1])))}}"
'''


class FocusTrail(Tool):
    slug = "focustrail"
    name = "FocusTrail"
    tagline = "Find where keyboard users get stuck on a page."
    sample = "A recorded keyboard walk through a made-up booking page, where focus gets lost and then trapped"
    models = ("ocr",)
    method = ("Reads the words on each control in the screenshots", "Follows the browser's focus and accessibility tree, and compares pixels to see if the focus shows")
    untested = "Real websites, screen readers, touch and browsers other than Chromium"
    inputs = [Input("walk", "Recorded walk", ".json", "Record one with: python -m lanternkit.tools.focustrail_record page.html"), Input("screens", "Its screenshots", ".png", multiple=True)]
    cases = [
        Case("sample", "A booking page that traps you", "“Add guest” loses the focus when you press Enter, and the day buttons never let you out.", r"2 problems.*\n(.*\n)*Keyboard trap: 1"),
        Case("tricky", "A dialog that holds the focus on purpose", "Tab goes round two buttons until Escape closes the dialog. That's correct, so it shouldn't be reported.", r"^No problems found in this walk"),
        Case("other", "Problems you can't see at a glance", "One button has no name, one can't be reached, and one doesn't show when it has the focus.", r"3 problems"),
    ]
    limits = ["This isn't an accessibility certificate. It checks a few things in one recorded walk.", "It only knows about the keys that were pressed while recording.",
              "The recorder opens local files and addresses on this computer, and presses only the keys you list."]

    def _shipped(self, folder: Path, name: str) -> Files:
        folder.mkdir(parents=True, exist_ok=True)
        for source in sorted((ASSETS / name).iterdir()):
            (folder / source.name).write_bytes(source.read_bytes())
        return {"walk": [folder / "walk.json"], "screens": sorted(folder.glob("step-*.png"))}

    def fixture(self, folder: Path) -> Files:
        return self._shipped(folder, "faulty")

    def case(self, folder: Path, key: str) -> Files:
        return self._shipped(folder, {"tricky": "dialog", "other": "quiet"}[key])

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        ctx.step("Opening the walk", 0.1)
        data = load(files["walk"][0], files["screens"])
        ctx.step("Following the focus and reading the screen", 0.3)
        found, doubts = examine(data)
        steps = data["steps"]
        ctx.step("Drawing the evidence", 0.8)
        pictures = []
        for n, item in enumerate(found, 1):
            image = Image.fromarray(pixels(steps[item["step"]])[:, :, ::-1])
            pen = ImageDraw.Draw(image)
            boxes = item["boxes"] or [c["box"] for c in steps[max(0, item["step"] - 1)]["controls"] if title(c) in item["controls"]]
            for a, b, c, d in boxes:
                pen.rectangle((a - 7, b - 7, c + 7, d + 7), outline=(200, 30, 30), width=4)
            item["picture"] = f"finding-{n}.png"
            image.save(out / item["picture"])
            pictures.append(item["picture"])
        trail = []
        for s in steps:
            control = s["by"].get(s["focus"])
            trail.append([str(s["step"]), s["key"] or "Page opens", title(control) if control else "Nothing", "; ".join(f["title"] for f in found if f["step"] == s["step"])])
        headline = f"{len(found)} problem{'s' if len(found) != 1 else ''} for keyboard users in this walk." if found else "No problems found in this walk."
        note = "This covers one recorded walk. It isn't an accessibility certificate, and a clean result doesn't mean the page is accessible."
        r.write(out / "report.html", "FocusTrail result", r.el("h1", headline), r.el("p", note), r.doubts(doubts),
                *[r.el("section", r.el("h2", f"{n}. {f['title']}"), r.el("p", f["what"]), r.el("p", r.el("b", "To see it: "), spoken(f["keys"]) + "."), r.el("p", f"Related to WCAG {f['rule']}."), r.image(out / f["picture"], f"Step {f['step']} with {', '.join(f['controls'])} marked", f"Step {f['step']}")) for n, f in enumerate(found, 1)],
                r.table(["Step", "Key", "Focus is on", "Problem"], trail, "The whole walk"))
        (out / "findings.json").write_text(json.dumps({"page": data.get("page", ""), "note": note, "findings": [{k: v for k, v in f.items() if k != "boxes"} for f in found]}, indent=1, ensure_ascii=False), "utf-8")
        (out / "findings.md").write_text("\n".join([f"# {headline}", "", note, "", *[f"{n}. **{f['title']}** (WCAG {f['rule']})\n   {f['what']}\n   To see it: {spoken(f['keys'])}." for n, f in enumerate(found, 1)]]) + "\n", "utf-8")
        outputs = ["findings.md", "findings.json", "report.html", *pictures]
        lost, traps = [f["step"] for f in found if f["kind"] == "lost"], [[f["step"] - 2 * len(f["controls"]) + 1, f["step"], len(f["controls"])] for f in found if f["kind"] == "trap"]
        if lost or traps:
            (out / "test_focus.py").write_text(REPLAY.format(name="test_focus.py", data=repr(json.dumps({"keys": [s["key"] for s in steps[1:]], "lost": lost, "traps": traps}))), "utf-8")
            outputs.insert(0, "test_focus.py")
        count = {k: sum(f["kind"] == k for f in found) for k in RULES}
        return Result(headline, [("Key presses", str(len(steps) - 1)), *[(RULES[k][0], str(n)) for k, n in count.items() if n]], doubts, outputs, data={"findings": [{k: v for k, v in f.items() if k != "boxes"} for f in found]})

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        from .focustrail_record import record, spell

        try:
            from playwright.sync_api import sync_playwright
        except ModuleNotFoundError:
            raise UserError("This measurement records pages live, so it needs Playwright.") from None
        import os

        tally = {"focustrail": [0, 0, 0], "baseline": [0, 0, 0]}
        rng = random.Random(77)
        with sync_playwright() as p:
            own = "/opt/pw-browsers/chromium"
            browser = p.chromium.launch(executable_path=own if os.path.exists(own) else None)
            for n in range(10):
                truth = {f for f in FAULTS if rng.random() < 0.45}
                days = tuple(rng.sample(["Early", "Noon", "Late", "Thu 9", "Fri 10", "Any day"], rng.randrange(2, 5)))
                page = booking(truth, rng.choice(["Join a class", "Ask for a visit", "Reserve a table"]), days, dialog=n % 4 == 3)
                folder = work / str(n)
                folder.mkdir(parents=True)
                (folder / "page.html").write_text(page, "utf-8")
                keys = ("Tab*3 Escape Tab*3 " if n % 4 == 3 else "Tab*4 ") + "Enter Tab*13"
                record(str(folder / "page.html"), spell(keys), folder / "walk", browser=browser)
                found, _ = examine(load(folder / "walk" / "walk.json", sorted((folder / "walk").glob("*.png"))))
                got = {f["kind"] for f in found}
                # A trap hides whatever comes after it, so an unseen faint focus there isn't a miss anyone could catch in this walk.
                want = truth - {"ring"} if "trap" in truth else truth
                static = {k for k, rule in {"name": r"<button(?![^>]*aria-label)[^>]*><svg", "mouse": r"<div[^>]*onclick", "ring": r'class="bare"'}.items() if re.search(rule, page)}
                static = static - {"ring"} if "trap" in truth else static
                for key, have in (("focustrail", got), ("baseline", static)):
                    tally[key][0] += len(want)
                    tally[key][1] += len(want & have)
                    tally[key][2] += len(have - want)
            browser.close()
        show = lambda t: {"faults_found": f"{t[1]} of {t[0]}", "false_alarms": t[2]}
        return {"what": "Ten generated booking pages with random faults, recorded live in Chromium. The faults come from the same five kinds as the examples.", "focustrail": show(tally["focustrail"]),
                "baseline": {"method": "Reading the page's code for missing names, removed outlines and clickable plain boxes", **show(tally["baseline"])}}
