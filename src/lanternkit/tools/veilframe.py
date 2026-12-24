"""VeilFrame: suggest, review and burn in opaque masks before a screenshot or recording is shared."""
from __future__ import annotations

import difflib
import json
import re
import shutil
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .. import models
from ..core import report as r
from ..core.sensitive import BARE_LABEL, PERSON_LABEL, Hit, by_rule, find
from ..core.tool import Case, Ctx, Files, Input, Option, Result, Tool, UserError

IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
FILL = (17, 24, 39)
PAD, SIDE = 4, 8  # word edges from the reader can be a few pixels short


# --- reading and writing media ------------------------------------------------
class Media:
    """Frames of an image or video, decoded one at a time so long recordings don't fill memory."""

    def __init__(self, path: Path):
        self.path, self.still = path, path.suffix.lower() in IMAGES
        try:
            if self.still:
                with Image.open(path) as image:
                    self.image = np.asarray(ImageOps.exif_transpose(image).convert("RGB"))
                self.height, self.width = self.image.shape[:2]
                self.fps, self.count = 1.0, 1
            else:
                import av

                with av.open(str(path)) as box:
                    if not box.streams.video:
                        raise UserError(f"{path.name} has no video in it.")
                    stream = box.streams.video[0]
                    self.fps = float(stream.average_rate or 25)
                    self.had_audio = bool(box.streams.audio)
                    self.count = sum(1 for _ in box.decode(stream))
                    self.width, self.height = stream.codec_context.width, stream.codec_context.height
        except UserError:
            raise
        except Exception as error:
            raise UserError(f"Couldn't read {path.name}. It may be damaged or an unsupported format.") from error
        if not self.count:
            raise UserError(f"{path.name} has no frames.")

    def frames(self):
        if self.still:
            yield 0, 0.0, self.image
            return
        import av

        with av.open(str(self.path)) as box:
            for index, frame in enumerate(box.decode(video=0)):
                yield index, frame.time if frame.time is not None else index / self.fps, frame.to_ndarray(format="rgb24")


def write_video(path: Path, frames, fps: float, title: str | None = None, tone: bool = False) -> None:
    """H.264 with timestamps kept. Only the sample generator passes a title or a tone."""
    from fractions import Fraction

    import av

    with av.open(str(path), "w", options={"fflags": "+bitexact", "movflags": "+faststart"}) as box:
        if title:
            box.metadata["title"] = title
            box.metadata["comment"] = "recorded on test-laptop-07"
        stream = None
        sound = box.add_stream("aac", rate=22050, layout="mono") if tone else None
        last = -1
        for when, rgb in frames:
            if stream is None:
                height, width = rgb.shape[:2]
                stream = box.add_stream("libx264", rate=Fraction(fps).limit_denominator(1001))
                codec = stream.codec_context
                codec.width, codec.height, codec.pix_fmt = width + width % 2, height + height % 2, "yuv420p"
                codec.options = {"crf": "18", "preset": "fast"}
                codec.time_base = Fraction(1, 90000)
            if rgb.shape[0] % 2 or rgb.shape[1] % 2:
                rgb = np.pad(rgb, ((0, rgb.shape[0] % 2), (0, rgb.shape[1] % 2), (0, 0)), mode="edge")
            frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb), format="rgb24")
            frame.pts = last = max(last + 1, round(when * 90000))
            frame.time_base = Fraction(1, 90000)
            box.mux(stream.encode(frame))
        if sound:
            wave = (0.05 * np.sin(np.arange(22050) * 2 * np.pi * 440 / 22050)).astype("float32")
            for start in range(0, 22050, 1024):
                part = wave[start : start + 1024]
                note = av.AudioFrame.from_ndarray(part[None, :], format="fltp", layout="mono")
                note.sample_rate, note.pts = 22050, start
                box.mux(sound.encode(note))
            box.mux(sound.encode())
        box.mux(stream.encode())


# --- finding things to hide ---------------------------------------------------
def _span_box(line: models.Line, start: int, end: int) -> tuple[float, float, float, float]:
    """Box of a character range. Falls back to the whole line when word positions don't add up."""
    cursor, boxes = 0, []
    for word in line.words:
        at = line.text.find(word.text, cursor)
        if at < 0:
            return line.box
        cursor = at + len(word.text)
        if at < end and start < cursor:
            boxes.append(word.box)
    if not boxes:
        return line.box
    return min(b[0] for b in boxes), min(line.box[1], *(b[1] for b in boxes)), max(b[2] for b in boxes), max(
        line.box[3], *(b[3] for b in boxes))


def unread(grey: np.ndarray, lines: list[models.Line]) -> list[list[int]]:
    """Rows that look like a line of writing but that the reader returned nothing for, such as blurred text."""
    detail = cv2.morphologyEx(grey, cv2.MORPH_GRADIENT, np.ones((5, 5)))
    joined = cv2.morphologyEx((detail > 45).astype("uint8"), cv2.MORPH_CLOSE, np.ones((3, 25)))
    found = []
    for x, y, w, h, _ in cv2.connectedComponentsWithStats(joined)[2][1:]:
        if not (12 <= h <= 90 and w >= 4 * h):
            continue
        area = detail[y : y + h, x : x + w] > 45
        # Writing has many separate strokes along its length. Boxes, rules and photos don't.
        strokes = int((np.diff((grey[y + h // 2 - 2 : y + h // 2 + 3, x : x + w].mean(axis=0) < np.median(grey[max(0, y - 3) : y + h + 3, x : x + w]) - 18).astype(int)) == 1).sum())
        if not 0.25 < area.mean() < 0.98 or strokes < max(4, w / (3 * h)):
            continue
        covered = sum(max(0, min(q.box[2], x + w) - max(q.box[0], x)) for q in lines if min(q.box[3], y + h) - max(q.box[1], y) > 0.3 * h)
        if covered < 0.3 * w:
            found.append([int(x), int(y), int(x + w), int(y + h)])
    return found


def _same_row(a: models.Line, b: models.Line) -> bool:
    overlap = min(a.box[3], b.box[3]) - max(a.box[1], b.box[1])
    return overlap > 0.5 * min(a.box[3] - a.box[1], b.box[3] - b.box[1])


def _scan(lines: list[models.Line], known: set[str], use_model: bool) -> list[dict[str, Any]]:
    found = []
    for line in lines:
        hits = find(line.text) if use_model else by_rule(line.text)
        labels = [o for o in lines if o is not line and o.box[2] <= line.box[0] + 4 and _same_row(o, line)
                  and BARE_LABEL.match(o.text)]
        if labels and not any(h.start == 0 and h.end >= len(line.text) for h in hits):
            hits = [Hit("Labelled value", 0, len(line.text), True, f"Sits beside the label “{labels[-1].text.strip(' :')}”")]
        for name in known:
            for match in re.finditer(rf"\b{re.escape(name)}\b", line.text, re.IGNORECASE):
                if not any(h.start < match.end() and match.start() < h.end for h in hits):
                    hits.append(Hit("Name", match.start(), match.end(), False, "Same name as elsewhere in this file"))
        for hit in hits:
            sure = hit.sure and line.score >= 0.85
            found.append({"kind": hit.kind, "text": line.text[hit.start:hit.end], "box": _span_box(line, hit.start, hit.end),
                          "sure": sure, "why": hit.why if line.score >= 0.85 else hit.why + "; the text was hard to read"})
        if line.score < 0.6 and not hits and (line.box[2] - line.box[0]) > 20:
            found.append({"kind": "Unreadable text", "text": "", "box": line.box, "sure": False,
                          "why": "Text is here but couldn't be read"})
    return found


def _names(all_lines: list[list[models.Line]]) -> set[str]:
    names: set[str] = set()
    for text in {line.text for lines in all_lines for line in lines}:
        for hit in find(text):
            person = hit.kind == "Labelled value" and PERSON_LABEL.search(text[: hit.start]) and not re.search(r"[\d@]", text[hit.start:hit.end])
            if hit.kind == "Name" or person:
                parts = re.findall(r"[A-Za-z][A-Za-z'-]{2,}", text[hit.start:hit.end])
                if len(parts) >= 2:
                    names.update(p for p in parts)
    return names


def _alike(a: str, b: str) -> bool:
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() > 0.6


def _still_there(crop: np.ndarray, frame: np.ndarray, x0: int, y0: int, guess: float, speed: float) -> int | None:
    """Look for any part of a known piece of text near where it should be, even if half of it is hidden."""
    busy = crop.std(axis=1) > 10
    best = (2, None)
    reach = int(abs(speed)) + 6
    for shift in sorted(range(round(guess) - reach, round(guess) + reach + 1), key=lambda s: abs(s - guess)):
        top, bottom = max(0, -(y0 + shift)), min(len(crop), frame.shape[0] - y0 - shift)
        if bottom - top < 3:
            continue
        there = frame[y0 + shift + top : y0 + shift + bottom, x0 : x0 + crop.shape[1]]
        same = (np.abs(there.astype(int) - crop[top:bottom]).mean(axis=1) < 9) & busy[top:bottom]
        if same.sum() > best[0]:
            best = (int(same.sum()), shift)
    return best[1]


def track(per_frame: list[list[dict[str, Any]]], width: int, height: int, look=None) -> list[dict[str, Any]]:
    """Follow each finding through time, fill short gaps, and extend it to cover partly visible text.

    `look(index)` returns a greyscale frame. With it, a mask stays on as long as any part of its text can still be seen.
    """
    active: list[dict[str, Any]] = []
    for index, found in enumerate(per_frame):
        free = list(found)
        for item in active:
            frames = sorted(item["boxes"])
            last = frames[-1]
            if index - last > 4:
                continue
            speed = 0.0
            if len(frames) > 1:
                speed = (item["boxes"][last][1] - item["boxes"][frames[-2]][1]) / (last - frames[-2])
            box = item["boxes"][last]
            guess = box[1] + speed * (index - last)
            near = [(abs(d["box"][1] - guess), i) for i, d in enumerate(free)
                    if d["kind"] == item["kind"] and abs(d["box"][0] - box[0]) < 30
                    and abs(d["box"][1] - guess) < height * 0.12 and _alike(d["text"], item["text"])]
            if near:
                match = free.pop(min(near)[1])
                item["boxes"][index] = match["box"]
                item["sure"] = item["sure"] or match["sure"]
        for extra in free:
            active.append({**extra, "boxes": {index: extra["box"]}})
    total = len(per_frame)
    for number, item in enumerate(active):
        boxes = item["boxes"]
        seen = sorted(boxes)
        inferred = set()
        for a, b in zip(seen, seen[1:]):
            for middle in range(a + 1, b):
                t = (middle - a) / (b - a)
                boxes[middle] = tuple(boxes[a][i] * (1 - t) + boxes[b][i] * t for i in range(4))
                inferred.add(middle)
        for edge, step in ((seen[0], -1), (seen[-1], 1)):
            inner = [f for f in seen if 0 < (f - edge) * -step <= 4]
            speed = (boxes[edge][1] - boxes[inner[0 if step > 0 else -1]][1]) / (edge - inner[0 if step > 0 else -1]) if inner else 0
            x0, y0, x1, y1 = boxes[edge]
            crop, shift, beyond = None, 0.0, 0
            row = sorted([edge, *inner], key=lambda f: -f * step)[:5]  # nearest the end first
            if inner:
                pace = [float(np.median([(boxes[p][i] - boxes[q][i]) / (p - q) for p, q in zip(row, row[1:])])) for i in range(4)]
                if abs(pace[2] - pace[0]) > 0.4:  # zooming: the text changes size, so carry the box on instead of matching pixels
                    ends = {f: boxes[f] for f in row[:2]}  # the last box can be cut short by the edge of the screen, so start from the one before it too
                    for n in range(13):
                        frame = edge + step * n
                        if not 0 <= frame < total or n and frame in boxes:
                            break
                        ahead = ahead_from(ends, pace, frame)
                        moved = (min(x[0] for x in ahead) - n / 2, min(x[1] for x in ahead) - n / 2, max(x[2] for x in ahead) + n, max(x[3] for x in ahead) + n / 2)
                        if moved[3] < 0 or moved[1] > height:
                            break
                        boxes[frame] = moved
                        if n:
                            inferred.add(frame)
                    continue
            if look:
                left, up = max(0, int(x0)), max(0, int(y0))
                crop = look(edge)[up : int(y1) + 1, left : int(x1) + 1]
            for n in range(1, total):
                frame = edge + step * n
                if not 0 <= frame < total or frame in boxes:
                    break
                shift += speed * step
                found = _still_there(crop, look(frame), left, up, shift, speed) if crop is not None and beyond == 0 else None
                if found is not None:
                    speed, shift = (found - shift + speed * step) * step, found
                else:
                    beyond += 1  # nothing recognisable: cover a little longer in case it is fading or blurred
                    if beyond > (2 if crop is not None else 12 if abs(speed) > 0.5 else 2):
                        break
                if y1 + shift < 0 or y0 + shift > height:
                    break
                boxes[frame] = (x0, y0 + shift, x1, y1 + shift)
                inferred.add(frame)
        item["boxes"] = {str(f): [max(0, round(b[0] - SIDE)), max(0, round(b[1] - PAD)), min(width, round(b[2] + SIDE)),
                                  min(height, round(b[3] + PAD))] for f, b in sorted(boxes.items())}
        item.update(id=f"m{number + 1}", on=True, inferred=sorted(inferred), seen=len(seen))
        item.pop("box")
        text = item.pop("text")
        item["hint"] = (text[:2] + "•••") if text else ""
        if 1 <= len(seen) <= 2 and total > 2:
            item["why"] += f"; only visible for {len(seen)} frame{'s' if len(seen) > 1 else ''}"
    return active


def ahead_from(ends: dict[int, tuple], pace: list[float], frame: int) -> list[tuple]:
    return [tuple(box[i] + pace[i] * (frame - f) for i in range(4)) for f, box in ends.items()]


def _changed(a: np.ndarray, b: np.ndarray) -> bool:
    delta = cv2.absdiff(cv2.blur(a, (3, 3)), cv2.blur(b, (3, 3)))
    return int(delta.max()) > 12


def draw(rgb: np.ndarray, masks: list[dict[str, Any]], index: int) -> np.ndarray:
    out = rgb.copy()
    for mask in masks:
        box = mask["boxes"].get(str(index))
        if mask["on"] and box:
            x0, y0, x1, y1 = box
            out[y0:y1, x0:x1] = FILL
    return out


class VeilFrame(Tool):
    slug = "veilframe"
    name = "VeilFrame"
    tagline = "Hide names, emails, card numbers and keys in a screenshot or screen recording before you share it."
    sample = "A made-up support ticket that scrolls, with a one-time code that pops up for a third of a second."
    models = ("ocr", "ner")
    method = ("Reads text and finds people's names", "Patterns and labels, tracking between frames, masks, export checks")
    untested = "Real recordings. Handwriting, faces and logos aren't looked for"
    inputs = [Input("media", "Screenshot or screen recording", ".png,.jpg,.jpeg,.webp,.bmp,.mp4,.mov,.mkv,.webm",
                    "Up to 3,000 frames. The file stays on this computer.")]
    options = [Option("names", "Look for people's names", "bool", True, help="Uses the English name model.")]
    limits = [
        "It suggests masks. It can miss things, so watch the whole export before you share it.",
        "It reads text only. Faces, logos, reflections and handwriting need masks you draw yourself.",
        "The name model is English and makes mistakes in both directions.",
        "Hiding text doesn't hide context. Layout, timing or a job title can still identify someone.",
    ]

    cases = [
        Case("sample", "A support ticket recording", "The page scrolls and a sign-in code pops up for a third of a second. Check that the code is covered.", r"masks? applied"),
        Case("tricky", "A blurred screenshot", "The account number is too blurred to read, so VeilFrame can't tell that it's private. It should ask you to look, not stay silent.", r"hard to read|couldn't be read"),
        Case("other", "A staff list screenshot", "Different names and numbers, in a still picture.", r"masks? applied"),
    ]

    # sample ------------------------------------------------------------------
    def case(self, folder: Path, key: str) -> Files:
        path = folder / f"{key}.png"
        page = Image.new("RGB", (900, 420), "white")
        pen = ImageDraw.Draw(page)
        rows = (["Account changes", "Customer: Priya Raman", "Account number: 5520 1187 3304", "Status: waiting for a reply"] if key == "tricky" else
                ["Service desk rota", "Marcus Oyelaran   marcus.oyelaran@example.com", "Elena Petrova   +44 20 7946 0991", "Desk phone is in the cupboard"])
        for n, text in enumerate(rows):
            pen.text((40, 40 + 90 * n), text, fill="black", font=ImageFont.load_default(30))
        if key == "tricky":
            small = page.crop((0, 205, 900, 275)).resize((130, 10)).resize((900, 70))
            page.paste(small, (0, 205))
        page.save(path)
        return {"media": [path]}

    def fixture(self, folder: Path) -> Files:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "support-ticket.mp4"
        frames, truth = scrolling_ticket()
        write_video(path, ((i / 12, f) for i, f in enumerate(frames)), 12, title="Ticket for Dana Whitfield", tone=True)
        (folder / "support-ticket.truth.json").write_text(json.dumps(truth, indent=1))
        return {"media": [path]}

    # pipeline ----------------------------------------------------------------
    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        source = files["media"][0]
        media = Media(source)
        if media.count > 3000:
            raise UserError(f"This recording has {media.count:,} frames. Trim it to 3,000 or fewer first.")
        private = out / "private"
        shutil.rmtree(private, ignore_errors=True)
        (private / "frames").mkdir(parents=True)
        shutil.copyfile(source, private / f"source{source.suffix.lower()}")
        lines: list[list[models.Line]] = []
        previous, read = None, 0
        for index, _, rgb in media.frames():
            ctx.step(f"Reading frame {index + 1} of {media.count}", 0.75 * index / media.count)
            cv2.imwrite(str(private / "frames" / f"{index:05d}.jpg"), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR),
                        [cv2.IMWRITE_JPEG_QUALITY, 82])
            if previous is not None and not _changed(previous, rgb):
                lines.append(lines[-1])
                continue
            lines.append(models.read_text(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)))
            previous, read = rgb, read + 1
        ctx.step("Looking for names and numbers", 0.76)
        known = _names(lines) if opts["names"] else set()
        cache: dict[int, list] = {}
        per_frame = []
        for found in lines:
            if id(found) not in cache:
                cache[id(found)] = _scan(found, known, opts["names"])
                ctx.step("Looking for names and numbers", 0.76 + 0.1 * len(per_frame) / len(lines))
            per_frame.append(cache[id(found)])
        ctx.step("Following each one through the recording", 0.86)

        @lru_cache(64)
        def look(index: int) -> np.ndarray:
            return cv2.imread(str(private / "frames" / f"{index:05d}.jpg"), cv2.IMREAD_GRAYSCALE)

        masks = track(per_frame, media.width, media.height, look)
        blurred = []
        for index in sorted({0, media.count // 2, media.count - 1}):
            for box in unread(look(index), lines[index]):
                if not any(abs(box[1] - b["box"][1]) < 12 and abs(box[0] - b["box"][0]) < 40 for b in blurred):
                    blurred.append({"frame": index, "box": box})
        state = {"source": f"source{source.suffix.lower()}", "still": media.still, "frames": media.count, "fps": media.fps,
                 "width": media.width, "height": media.height, "frames_read": read, "masks": masks, "blurred": blurred, "edited": False}
        return self._export(out, state, ctx)

    def act(self, out: Path, action: str, payload: dict[str, Any], ctx: Ctx) -> Result:
        if action != "apply":
            raise UserError(f"Unknown action “{action}”.")
        state = json.loads((out / "private" / "state.json").read_text("utf-8"))
        clean = []
        for number, mask in enumerate(payload.get("masks", [])):
            boxes = {}
            for frame, box in dict(mask.get("boxes", {})).items():
                if not str(frame).isdigit() or not 0 <= int(frame) < state["frames"] or len(box) != 4:
                    raise UserError("A mask points outside the recording.")
                x0, y0, x1, y1 = (int(round(float(v))) for v in box)
                x0, x1 = sorted((max(0, min(state["width"], x0)), max(0, min(state["width"], x1))))
                y0, y1 = sorted((max(0, min(state["height"], y0)), max(0, min(state["height"], y1))))
                boxes[str(int(frame))] = [x0, y0, x1, y1]
            clean.append({"id": f"m{number + 1}", "kind": str(mask.get("kind", "Drawn by you"))[:40], "on": bool(mask.get("on", True)),
                          "sure": bool(mask.get("sure", True)), "why": str(mask.get("why", "Drawn by you"))[:160],
                          "hint": str(mask.get("hint", ""))[:8], "seen": int(mask.get("seen", len(boxes))),
                          "inferred": [int(f) for f in mask.get("inferred", [])], "boxes": boxes})
        state.update(masks=clean, edited=True)
        return self._export(out, state, ctx).save(out)

    def _export(self, out: Path, state: dict[str, Any], ctx: Ctx) -> Result:
        media = Media(out / "private" / state["source"])
        masks = state["masks"]
        name = "redacted.png" if media.still else "redacted.mp4"
        target = out / name
        picks = sorted({round(i * (media.count - 1) / 5) for i in range(6)} | {
            int(sorted(m["boxes"], key=int)[len(m["boxes"]) // 2]) for m in masks if m["boxes"] and m["seen"] <= 6})[:12]
        shots = []

        def flattened():
            for index, when, rgb in media.frames():
                ctx.step(f"Writing frame {index + 1} of {media.count}", 0.87 + 0.1 * index / media.count)
                done = draw(rgb, masks, index)
                if index in picks:
                    shot = out / "private" / f"shot-{index:05d}.jpg"
                    Image.fromarray(done).resize((640, round(640 * media.height / media.width))).save(shot, quality=80)
                    shots.append((index, when, shot))
                yield when, done

        if media.still:
            Image.fromarray(next(flattened())[1]).save(target)
        else:
            write_video(target, flattened(), media.fps)
        ctx.step("Checking the export", 0.98)
        proof = verify(target, masks, media.count)
        (out / "private" / "state.json").write_text(json.dumps(state), "utf-8")
        record = {"tool": "VeilFrame", "checks": proof, "masks": [
            {"id": m["id"], "kind": m["kind"], "on": m["on"], "sure": m["sure"], "why": m["why"], "boxes": m["boxes"]} for m in masks]}
        (out / "masks.json").write_text(json.dumps(record, indent=1, ensure_ascii=False), "utf-8")
        live = [m for m in masks if m["on"]]
        doubtful = [f"There may be text at {b['box'][0]}, {b['box'][1]} (pixels from the top left)" + ("" if media.still else f" on frame {b['frame'] + 1}") + " that couldn't be read. Look closer, and draw a mask if it matters."
                    for b in state.get("blurred", [])]
        for m in live:
            first = int(min(m["boxes"], key=int)) if m["boxes"] else 0
            where = "" if media.still else f" at {first / media.fps:.1f}s"
            if not m["sure"]:
                doubtful.append(f"{m['kind']}{where}: {m['why']}.")
            elif m["inferred"] and m["seen"] <= 6:
                doubtful.append(f"{m['kind']}{where}: brief, so {len(m['inferred'])} frames around it were masked by guesswork.")
        facts = [("Masks applied", str(len(live))), ("Frames checked", f"{media.count} of {media.count}"),
                 ("Audio in the export", "None" if not proof["audio_streams"] else "Present"),
                 ("Metadata in the export", "None" if not proof["metadata"] else ", ".join(proof["metadata"])),
                 ("Masks solid in the export", "Yes, on every frame" if proof["solid"] else "No, don't share this file")]
        r.write(out / "report.html", "VeilFrame result",
                r.el("h1", f"{len(live)} masks applied. Watch it through before you share it."),
                r.el("p", "These frames come from the finished export. VeilFrame can miss things, and it can't promise the result is anonymous."),
                r.doubts(doubtful),
                r.el("h2", "Frames from the export"),
                r.el("div", *[r.image(p, f"Redacted frame {i + 1}", f"Frame {i + 1}" + ("" if media.still else f", {w:.2f} seconds"))
                              for i, w, p in shots], class_="pair"),
                r.el("h2", "What was masked and why"),
                r.table(["Kind", "Frames", "Confidence", "Reason"],
                        [[m["kind"], len(m["boxes"]), "Pattern or label" if m["sure"] else "Check this one", m["why"]] for m in live]))
        for _, _, shot in shots:
            shot.unlink()
        kinds: dict[str, int] = {}
        for m in live:
            kinds[m["kind"]] = kinds.get(m["kind"], 0) + 1
        headline = "Nothing was masked. Check the file yourself before sharing it." if not live else (
            f"{len(live)} mask{'s' if len(live) != 1 else ''} applied: " + ", ".join(f"{n} {k.lower()}" for k, n in sorted(kinds.items(), key=lambda x: -x[1])))
        return Result(headline, facts, doubtful, [name, "masks.json", "report.html"], data={
            k: state[k] for k in ("still", "frames", "fps", "width", "height", "frames_read", "masks")},
            warning="VeilFrame misses things. " + (f"{len(doubtful)} places need a closer look, and there may be others it didn't notice. " if doubtful else "There may be details it didn't notice. ")
                    + ("Look over the whole picture before you share it." if media.still else "Watch the finished recording from start to end, including single frames, before you share it."))

    # measurement -------------------------------------------------------------
    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        """Six short recordings, one per kind of movement, each with a pop-up on screen for a single frame."""
        from . import veilframe_clips as clips

        tally = {"veilframe": Counter(), "baseline": Counter()}
        missed, hidden, seconds, frames = [], [], 0.0, 0
        for seed in clips.LATEST:
            motion = clips.MOTIONS[seed % len(clips.MOTIONS)]
            shots, truth = clips.make(seed, motion)
            folder = work / str(seed)
            folder.mkdir(parents=True)
            write_video(folder / "clip.mp4", ((i / 12, f) for i, f in enumerate(shots)), 12)
            started = time.perf_counter()
            result = self.execute({"media": [folder / "clip.mp4"]}, folder / "out", {}, ctx)
            seconds, frames = seconds + time.perf_counter() - started, frames + len(shots)
            for key, masks in (("veilframe", result.data["masks"]), ("baseline", regex_only_first_frame(folder / "clip.mp4"))):
                got = clips.score(masks, truth, len(shots))
                wrong = {side: [g for g in got[side] if g["wrong_frames"]] for side in got}
                tally[key] += Counter(sensitive=len(got["sensitive"]), ever_showing=len(wrong["sensitive"]), popups=sum(g["popup"] for g in got["sensitive"]),
                                      popups_showing=sum(g["popup"] for g in wrong["sensitive"]), harmless=len(got["harmless"]), hidden=len(wrong["harmless"]))
                if key == "veilframe":
                    missed += [{"motion": motion, "kind": g["kind"], "frames_showing": len(g["wrong_frames"]), "of": g["frames"]} for g in wrong["sensitive"]]
                    hidden += [{"motion": motion, "text": g["text"], "frames_hidden": len(g["wrong_frames"]), "of": g["frames"]} for g in wrong["harmless"]]

        def shown(c):
            return {"sensitive_regions_missed": f"{c['ever_showing']} of {c['sensitive']}", "one_frame_popups_missed": f"{c['popups_showing']} of {c['popups']}",
                    "false_positives": f"{c['hidden']} of {c['harmless']} harmless regions hidden"}
        return {"what": "A sensitive region counts as missed if any part of it shows on any frame (less than 95% covered). A harmless one counts as hidden if over 30% is covered on any frame.",
                "read_this_first": "These clips are made by a generator, and its misses were fixed between rounds. Real recordings are harder. The first round is the fairest guess for something new.",
                "veilframe": {**shown(tally["veilframe"]), "first_round_before_any_fix": "missed {sensitive_regions_missed}, false positives {false_positives}".format(**clips.ROUNDS[0])}, "baseline": {"method": "Regex on the first frame's text, fixed masks, no tracking", **shown(tally["baseline"])},
                "missed": missed, "false_positives": hidden, "seconds_per_frame": round(seconds / frames, 2), "rounds": clips.ROUNDS}


def verify(target: Path, masks: list[dict[str, Any]], expected: int) -> dict[str, Any]:
    """Re-open the export and look: frame count, sound, metadata and whether each mask is a flat colour."""
    solid, count = True, 0
    for index, _, rgb in Media(target).frames():
        count += 1
        for mask in masks:
            box = mask["boxes"].get(str(index))
            if mask["on"] and box and box[2] - box[0] > 8 and box[3] - box[1] > 8:
                inner = rgb[box[1] + 3 : box[3] - 3, box[0] + 3 : box[2] - 3].astype(int)
                if np.abs(inner - np.array(FILL)).max(initial=0) > 24:
                    solid = False
    if target.suffix == ".png":
        with Image.open(target) as image:
            return {"frames": count, "frames_expected": expected, "audio_streams": 0, "metadata": sorted(image.info), "solid": solid}
    import av

    with av.open(str(target)) as box:
        boring = {"major_brand", "minor_version", "compatible_brands", "encoder", "handler_name", "vendor_id", "language"}
        tags = set(box.metadata) | {k for s in box.streams for k in s.metadata}
        return {"frames": count, "frames_expected": expected, "audio_streams": len(box.streams.audio),
                "metadata": sorted(tags - boring), "solid": solid}


def regex_only_first_frame(path: Path) -> list[dict[str, Any]]:
    media = Media(path)
    _, _, rgb = next(iter(media.frames()))
    found = []
    for line in models.read_text(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)):
        for hit in by_rule(line.text):
            x0, y0, x1, y1 = _span_box(line, hit.start, hit.end)
            box = [round(x0 - PAD), round(y0 - PAD), round(x1 + PAD), round(y1 + PAD)]
            found.append({"on": True, "boxes": {str(i): box for i in range(media.count)}})
    return found


def score(masks: list[dict[str, Any]], truth: list[dict[str, Any]], count: int) -> tuple[int, int, int, int]:
    covered = total = wrong = innocent = 0
    for index in range(count):
        canvas = np.zeros((540, 960), bool)
        for mask in masks:
            box = mask["boxes"].get(str(index))
            if mask["on"] and box:
                canvas[max(0, box[1]):box[3], max(0, box[0]):box[2]] = True
        for item in truth:
            box = item["boxes"].get(str(index))
            if not box:
                continue
            share = canvas[box[1]:box[3], box[0]:box[2]].mean()
            if item["sensitive"]:
                total += 1
                covered += share >= 0.95
            else:
                innocent += 1
                wrong += share > 0.3
    return covered, total, wrong, innocent


# --- synthetic recordings -----------------------------------------------------
# Each row is a list of (text, sensitive) pieces. Every person, number and key here is made up.
TICKET = [
    [("Customer: ", 0), ("Dana Whitfield", 1)], [("Email: ", 0), ("dana.whitfield@example.com", 1)],
    [("Phone: ", 0), ("+1 415 555 0134", 1)], [("Plan: Business, 24 seats", 0)],
    [("Subject: Laptop won't join the office network", 0)], [("Hi team, my laptop drops off the network every morning.", 0)],
    [("It started after the update on Tuesday.", 0)], [("The router page shows ", 0), ("203.0.113.42", 1), (" for my machine.", 0)],
    [("I tried the test key ", 0), ("sk_test_4eC39HqLyjWDarjtT1", 1)], [("but the portal still says access denied.", 0)],
    [("Card on file: ", 0), ("4242 4242 4242 4242", 1)], [("Please ship the dock to ", 0), ("14 Alder Row", 1)],
    [("Thanks, ", 0), ("Dana", 1)], [("Reply from support: we're checking the switch logs.", 0)],
    [("Next update is due before lunch.", 0)], [("Attachment: network-settings.txt", 0)],
    [("Status changed to waiting on hardware.", 0)], [("Dock ordered, arriving on Friday.", 0)],
]
def scrolling_ticket(rows=None, popup=None, count: int = 60, speed: int = 6, dark: bool = False,
                     popup_at: tuple[int, int] = (30, 34), size: int = 20):
    rows = rows or TICKET
    popup = popup or [("One-time code: ", 0), ("739 204", 1)]
    width, height, top, pitch = 960, 540, 64, 44
    font = ImageFont.load_default(size)
    paper, ink, bar = ((30, 34, 44), (226, 230, 238), (50, 56, 72)) if dark else ((250, 251, 252), (32, 38, 50), (28, 74, 92))
    truth: dict[str, dict[str, Any]] = {}

    def pieces(draw, x, y, parts, key, index, clip_top):
        for number, (text, hot) in enumerate(parts):
            draw.text((x, y), text, font=font, fill=ink)
            x0, y0, x1, y1 = draw.textbbox((x, y), text.strip(), font=font)
            advance = draw.textlength(text, font=font)
            y0, y1 = max(int(y0), clip_top), min(int(y1) + 1, height)
            if y1 - y0 >= 3 and text.strip():
                item = truth.setdefault(f"{key}.{number}", {"text": text.strip(), "sensitive": bool(hot), "boxes": {}})
                item["boxes"][str(index)] = [int(x0), y0, int(x1) + 1, y1]
            x += advance

    frames = []
    longest = max(0, len(rows) * pitch + 24 - (height - top))
    for index in range(count):
        image = Image.new("RGB", (width, height), paper)
        draw = ImageDraw.Draw(image)
        offset = min(longest, max(0, index - 6) * speed)
        for number, parts in enumerate(rows):
            y = top + 20 + number * pitch - offset
            if -pitch < y - top + pitch and y < height:
                pieces(draw, 48, y, parts, f"row{number}", index, top)
        draw.rectangle([0, 0, width, top - 1], fill=bar)
        draw.text((24, 20), "Help desk   Ticket 48213", font=font, fill=(255, 255, 255))
        if popup_at[0] <= index < popup_at[1]:
            box = (520, 400, 930, 480)
            for item in truth.values():  # the popup hides whatever is underneath it
                under = item["boxes"].get(str(index))
                if under and under[2] > box[0] and under[3] > box[1] and under[1] < box[3]:
                    under[2] = min(under[2], box[0])
                    if under[2] <= under[0]:
                        del item["boxes"][str(index)]
            draw.rectangle(box, fill=paper, outline=(140, 120, 40), width=3)
            pieces(draw, 540, 428, popup, "popup", index, 0)
        frames.append(np.asarray(image))
    return frames, list(truth.values())
