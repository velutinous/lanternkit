"""LocaleWitness: what broke when a screen was translated, found by comparing the pictures and the text files."""
from __future__ import annotations

import difflib
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .. import models
from ..core import report as r
from ..core.tool import Case, Ctx, Edit, Files, Input, Option, Result, Tool, UserError

ASSETS = Path(__file__).parent.parent / "assets" / "localewitness"
CODE = re.compile(r"(?:^|[-_. ])([a-z]{2,3}(?:[-_][A-Za-z]{2,4})?)$")
MIRRORED = {"ar", "he", "fa", "ur", "yi", "ps", "sd"}
READS = {"en", "de", "fr", "es", "it", "nl", "pt", "sv", "da", "no", "nb", "fi", "pl", "cs", "ro", "hu", "tr", "id", "ms", "hr", "sk", "sl", "et", "lt", "lv", "zh", "ja"}
HOLES = re.compile(r"\{\{\s*[\w.]+\s*\}\}|\{\s*[\w.]*\s*(?:,[^{}]*(?:\{[^{}]*\}[^{}]*)*)?\}|%(?:\d+\$)?[sdif@]|%\(\w+\)[sd]|\$\{\w+\}")
TITLES = {"placeholder": "Placeholder is wrong", "missing": "Text is missing", "clipped": "Text is cut off", "mirror": "Control isn't mirrored", "direction": "Arrow points the wrong way", "tag": "Markup is different"}


def locale_of(path: Path) -> str:
    match = CODE.search(path.stem)
    if not match:
        raise UserError(f"Can't tell the language of {path.name}. End the name with a code, such as “screen-de{path.suffix}”.")
    return match[1].replace("_", "-").lower()


def strings(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        raise UserError(f"{path.name} isn't valid JSON.") from None
    out: dict[str, str] = {}

    def walk(value: Any, at: str) -> None:
        if isinstance(value, dict):
            for key, inner in value.items():
                walk(inner, f"{at}.{key}" if at else str(key))
        elif isinstance(value, str):
            out[at] = value
    walk(data, "")
    if not out:
        raise UserError(f"{path.name} has no text in it.")
    return out


def holes(text: str) -> list[str]:
    """{name}, %1$d and similar. Plural forms count by their variable, because languages need different forms."""
    return sorted(re.sub(r"\s", "", m[0].split(",")[0].rstrip("}") + "}") if m[0].startswith("{") and not m[0].startswith("{{") else re.sub(r"\s", "", m[0]) for m in HOLES.finditer(text))


def compare_strings(base: dict[str, str], other: dict[str, str]) -> list[dict[str, Any]]:
    found = []
    for key, text in base.items():
        if key not in other or not other[key].strip() and text.strip():
            found.append({"kind": "missing", "key": key, "what": f"“{key}” has no translation. The original is “{text}”."})
            continue
        want, have = holes(text), holes(other[key])
        if want != have:
            gone, extra = [h for h in want if h not in have], [h for h in have if h not in want]
            what = " and ".join(x for x in (f"{', '.join(gone)} is missing" if gone else "", f"{', '.join(extra)} is not in the original" if extra else "") if x) or "a placeholder appears a different number of times"
            found.append({"kind": "placeholder", "key": key, "what": f"“{key}”: {what}. It reads “{other[key]}”."})
        tags = [sorted(re.findall(r"</?\w+", t)) for t in (text, other[key])]
        if tags[0] != tags[1]:
            found.append({"kind": "tag", "key": key, "what": f"“{key}” has different markup from the original."})
    return found


# --- pictures -----------------------------------------------------------------
def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return re.sub(r"[\W_]", "", "".join(c for c in text if not unicodedata.combining(c)))


def _pieces(text: str) -> list[str]:
    return [p for p in (_plain(x) for x in HOLES.split(text) if x) if p]


def _seen(text: str, line: str) -> tuple[float, bool]:
    """How well a line on the screen fits a string, and whether its end is missing."""
    got, parts = _plain(line), _pieces(text)
    if not got or not parts:
        return 0.0, False
    want = "".join(parts)
    if HOLES.search(text):
        whole = sum(len(p) for p in parts if p in got) / len(want)
        return (whole, False) if len(want) > 3 else (0.0, False)
    whole = difflib.SequenceMatcher(None, want, got, autojunk=False).ratio()
    if len(got) >= 4 and len(got) < len(want) - 1:
        start = difflib.SequenceMatcher(None, want[: len(got)], got, autojunk=False).ratio()
        if start > max(0.84, whole + 0.03):
            return start, True
    return whole, False


def clipped(texts: dict[str, str], lines: list[models.Line]) -> tuple[list[dict[str, Any]], set[str]]:
    """Strings whose last letters never made it to the screen, and the ones that were found whole."""
    found, whole = [], set()
    for key, text in texts.items():
        best = max(((*_seen(text, q.text), q) for q in lines), key=lambda x: x[0], default=None)
        if not best or best[0] < 0.8:
            continue
        # A long text can wrap onto the next line. Only a loose end counts as cut off.
        line = best[2]
        tall = line.box[3] - line.box[1]
        rest = _plain(text)[len(_plain(line.text)) :]
        below = [q for q in lines if 0 < q.box[1] - line.box[1] < 2.2 * tall and abs(q.box[0] - line.box[0]) < 2 * tall]
        if best[1] and not any(_plain(q.text)[:4] and _plain(q.text)[:4] in rest for q in below):
            found.append({"kind": "clipped", "key": key, "box": list(map(round, line.box)), "what": f"The screen shows “{line.text}”, but the full text is “{text}”."})
        else:
            whole.add(key)
    return found, whole


@dataclass
class Part:
    box: tuple[int, int, int, int]
    colour: tuple[int, int, int]
    mask: np.ndarray


def parts(image: np.ndarray) -> list[Part]:
    """Buttons, switches and icons: solid patches of one colour that are bigger than a letter."""
    flat = (cv2.medianBlur(image, 3) >> 4).astype(int)
    code = flat[:, :, 0] * 256 + flat[:, :, 1] * 16 + flat[:, :, 2]
    values, counts = np.unique(code, return_counts=True)
    height, width = code.shape
    out = []
    for value in values[np.argsort(-counts)][:30]:
        amount, labels, stats, _ = cv2.connectedComponentsWithStats((code == value).astype("uint8"), connectivity=8)
        for n in range(1, amount):
            x, y, w, h, area = stats[n]
            if w >= 10 and h >= 14 and area >= 60 and w < 0.85 * width:
                out.append(Part((int(x), int(y), int(x + w), int(y + h)), (value // 256, value // 16 % 16, value % 16), labels[y : y + h, x : x + w] == n))
    return out


def _over(a: np.ndarray, b: np.ndarray) -> float:
    b = cv2.resize(b.astype("uint8"), (a.shape[1], a.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
    return float((a & b).sum() / max(1, (a | b).sum()))


def mirrored(base: np.ndarray, other: np.ndarray) -> list[dict[str, Any]]:
    """In a right-to-left language the whole layout swaps sides. Find controls that stayed behind."""
    from scipy.optimize import linear_sum_assignment

    a, b, width = parts(base), parts(other), base.shape[1]
    if not a or not b:
        return []
    cost = np.full((len(a), len(b)), 1e4)
    for i, p in enumerate(a):
        for j, q in enumerate(b):
            w, h, w2, h2 = p.box[2] - p.box[0], p.box[3] - p.box[1], q.box[2] - q.box[0], q.box[3] - q.box[1]
            if abs(w - w2) <= 3 + 0.1 * w and abs(h - h2) <= 3 + 0.1 * h and abs(p.box[1] - q.box[1]) < 60 and max(abs(x - y) for x, y in zip(p.colour, q.colour)) <= 2:
                cost[i, j] = abs(p.box[1] - q.box[1]) + 0.05 * min(abs(width - p.box[2] - q.box[0]), abs(p.box[0] - q.box[0]))
    stayed, moved, arrows = [], 0, []
    for i, j in zip(*linear_sum_assignment(cost)):
        if cost[i, j] >= 1e4:
            continue
        p, q = a[i], b[j]
        swapped, same = abs(width - p.box[2] - q.box[0]), abs(p.box[0] - q.box[0])
        if same + 24 < swapped:
            stayed.append(q.box)
        elif swapped + 24 < same:
            moved += 1
        w, h = p.box[2] - p.box[0], p.box[3] - p.box[1]
        if max(w, h) <= 64 and _over(p.mask, p.mask[::-1]) > 0.7 and _over(p.mask, p.mask[:, ::-1]) < 0.55 and _over(p.mask, q.mask) > _over(p.mask[:, ::-1], q.mask) + 0.2:
            arrows.append(q.box)
    if stayed and moved < len(stayed) and moved < 2:
        return [{"kind": "mirror", "box": [0, 0, other.shape[1] - 1, other.shape[0] - 1], "what": "The layout wasn't swapped to right-to-left at all."}]
    outer = [x for x in stayed if not any(x != y and y[0] <= x[0] and y[1] <= x[1] and x[2] <= y[2] and x[3] <= y[3] for y in stayed)]
    return [{"kind": "mirror", "box": list(x), "what": f"This control is still on its original side, {x[0]} pixels from the left. The rest of the screen is mirrored."} for x in outer] + \
           [{"kind": "direction", "box": list(x), "what": "This arrow points the same way as in the original. In a right-to-left layout it should be flipped."} for x in arrows]


class LocaleWitness(Tool):
    slug = "localewitness"
    name = "LocaleWitness"
    tagline = "Find what broke when a screen was translated."
    sample = "A settings screen in English, German and Arabic, with three mistakes"
    models = ("ocr",)
    method = ("Reads the words on each screen", "Compares the text files, and matches buttons and icons between screens")
    untested = "Real apps, right-to-left text recognition, and languages the reader doesn't know"
    inputs = [Input("strings", "Text files", ".json", "One JSON file for each language. End the names with a code, such as en.json and de.json.", multiple=True),
              Input("screens", "Screenshots", ".png,.jpg,.jpeg,.webp", "The same screen in each language, named the same way: en.png, de.png.", multiple=True, required=False)]
    options = [Option("base", "Original language", default="en", help="The code of the language you translated from.")]
    cases = [
        Case("sample", "Three translation mistakes", "German lost a name and cuts off a button. In Arabic, one switch stayed on the wrong side.", r"^3 problems"),
        Case("tricky", "Only harmless changes", "Everything moved down a little and the texts have new lengths. Nothing is broken, so nothing should be reported.", r"^No problems found"),
        Case("other", "A screenshot of a different screen", "The Spanish words don't appear in the picture. It should ask you to check the files.", r"doesn't seem to show"),
    ]
    edit = Edit("strings", "Hallo!", "Hallo, {name}!", "Put the missing {name} back in the German file.", r"^2 problems", 1)
    limits = ["It can't judge whether a translation is good. Ask someone who speaks the language.", "It can't read Arabic, Hebrew or several other scripts, so cut-off text in those isn't checked.",
              "It works best on screenshots of the same size, taken in the same state."]

    def _shipped(self, folder: Path, name: str) -> Files:
        folder.mkdir(parents=True, exist_ok=True)
        order = sorted((p for p in (ASSETS / name).iterdir()), key=lambda p: (p.stem != "en", p.stem == "ar", p.name))
        for p in order:
            (folder / p.name).write_bytes(p.read_bytes())
        return {"strings": [folder / p.name for p in order if p.suffix == ".json"], "screens": [folder / p.name for p in order if p.suffix == ".png"]}

    def fixture(self, folder: Path) -> Files:
        return self._shipped(folder, "sample")

    def case(self, folder: Path, key: str) -> Files:
        return self._shipped(folder, {"tricky": "shifted", "other": "mixed"}[key])

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        base = opts["base"].strip().lower().replace("_", "-") or "en"
        texts = {locale_of(p): strings(p) for p in files["strings"]}
        if base not in texts:
            raise UserError(f"There's no text file for the original language, “{base}”. Add {base}.json or change the option.")
        if len(texts) < 2:
            raise UserError("Add at least one translated text file.")
        screens = {}
        for path in files.get("screens", []):
            image = cv2.imread(str(path))
            if image is None:
                raise UserError(f"{path.name} can't be opened as a picture.")
            screens[locale_of(path)] = image
        found, doubts = [], []
        others = [c for c in texts if c != base]
        for n, code in enumerate(others):
            ctx.step(f"Checking {code}", 0.1 + 0.8 * n / len(others))
            found += [{"locale": code, **f} for f in compare_strings(texts[base], texts[code])]
            same = [k for k, v in texts[code].items() if v == texts[base].get(k) and len(_plain(HOLES.sub("", v))) > 3]
            if same:
                doubts.append(f"{code}: {', '.join('“' + k + '”' for k in same[:4])} {'is' if len(same) == 1 else 'are'} the same as the original. Check that {'it was' if len(same) == 1 else 'they were'} translated.")
            if code not in screens:
                doubts.append(f"There's no screenshot for {code}, so only its text file was checked.")
                continue
            if code.split("-")[0] in READS:
                cut, whole = clipped(texts[code], models.read_text(screens[code]))
                if len(cut) + len(whole) < 0.3 * len(texts[code]):
                    doubts.append(f"The {code} screenshot doesn't seem to show the words in {code}'s text file. Check that they belong together.")
                else:
                    found += [{"locale": code, **f} for f in cut]
            else:
                doubts.append(f"I can't read {code} on a screen, so look for cut-off text there yourself.")
            if code.split("-")[0] in MIRRORED and base in screens and base.split("-")[0] not in MIRRORED:
                if screens[base].shape != screens[code].shape:
                    doubts.append(f"The {code} screenshot has a different size, so its layout wasn't compared.")
                else:
                    found += [{"locale": code, **f} for f in mirrored(screens[base], screens[code])]
        pictures = []
        for code in others:
            boxes = [f for f in found if f["locale"] == code and "box" in f]
            if code in screens:
                image = Image.fromarray(screens[code][:, :, ::-1])
                pen = ImageDraw.Draw(image)
                for f in boxes:
                    a, b, c, d = f["box"]
                    pen.rectangle((max(0, a - 5), max(0, b - 5), min(image.width - 1, c + 5), min(image.height - 1, d + 5)), outline=(210, 30, 30), width=3)
                image.save(out / f"screen-{code}.png")
                pictures.append((code, len(boxes)))
        headline = f"{len(found)} problem{'s' if len(found) != 1 else ''} in {len({f['locale'] for f in found})} language{'s' if len({f['locale'] for f in found}) != 1 else ''}." if found else "No problems found."
        rows = [[f["locale"], TITLES[f["kind"]], f["what"], f"At {f['box'][0]}, {f['box'][1]}" if "box" in f else f"{f['locale']}.json, {f['key']}"] for f in found]
        r.write(out / "report.html", "LocaleWitness result", r.el("h1", headline), r.doubts(doubts), r.table(["Language", "Problem", "Details", "Where"], rows, "Problems") if rows else "",
                *[r.image(out / f"screen-{c}.png", f"The {c} screen with {n} places marked", f"{c}: {n} marked") for c, n in pictures])
        (out / "problems.json").write_text(json.dumps(found, indent=1, ensure_ascii=False), "utf-8")
        (out / "problems.md").write_text("\n".join([f"# {headline}", "", *[f"- [ ] **{a}, {b.lower()}** ({d}): {c}" for a, b, c, d in rows]]) + "\n", "utf-8")
        return Result(headline, [("Languages checked", str(len(others))), ("Screens compared", str(len(pictures))), *[(TITLES[k], str(sum(f["kind"] == k for f in found))) for k in TITLES if any(f["kind"] == k for f in found)]], doubts,
                      ["problems.md", "problems.json", "report.html", *[f"screen-{c}.png" for c, _ in pictures]], data={"problems": found})

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        truth = json.loads((ASSETS / "held-out" / "truth.json").read_text())
        ours, plain = [0, 0, 0], [0, 0, 0]
        for name, want in truth.items():
            files = self._shipped(work / name, f"held-out/{name}")
            result = self.execute(files, work / name / "out", {}, ctx)
            base, other = files["screens"]
            naive = [f["kind"] for f in compare_strings(*map(strings, files["strings"]))]
            changed = np.abs(cv2.imread(str(base)).astype(int) - cv2.imread(str(other)).astype(int)).max(axis=2) > 40
            blobs = cv2.connectedComponents(cv2.dilate(changed.astype("uint8"), np.ones((9, 25))))[0] - 1
            for tally, got, noise in ((ours, [f["kind"] for f in result.data["problems"]], 0), (plain, naive, blobs)):
                tally[0] += len(want)
                hit = sum(min(want.count(k), got.count(k)) for k in set(want))
                tally[1] += hit
                tally[2] += len(got) - hit + noise
        show = lambda t: {"mistakes_found": f"{t[1]} of {t[0]}", "false_alarms": t[2]}
        return {"what": "Twelve generated screen pairs in six languages with random mistakes, new colours and small shifts. The first try found 9 of 11, because white icons were taken for background.", "localewitness": show(ours),
                "baseline": {"method": "Compare placeholders, and mark every place where the two pictures differ", **show(plain)}}
