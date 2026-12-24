"""VeilFrame: suggest, review and burn in opaque masks before a screenshot or recording is shared."""
from __future__ import annotations

import difflib
import json
import random
import re
import shutil
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .. import models
from ..core import report as r
from ..core.sensitive import BARE_LABEL, PERSON_LABEL, Hit, by_rule, find
from ..core.tool import Ctx, Files, Input, Option, Result, Tool, UserError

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
    inputs = [Input("media", "Screenshot or screen recording", ".png,.jpg,.jpeg,.webp,.bmp,.mp4,.mov,.mkv,.webm",
                    "Up to 3,000 frames. The file stays on this computer.")]
    options = [Option("names", "Look for people's names", "bool", True, help="Uses the English name model.")]
    limits = [
        "It suggests masks. It can miss things, so watch the whole export before you share it.",
        "It reads text only. Faces, logos, reflections and handwriting need masks you draw yourself.",
        "The name model is English and makes mistakes in both directions.",
        "Hiding text doesn't hide context. Layout, timing or a job title can still identify someone.",
    ]

    # sample ------------------------------------------------------------------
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
        state = {"source": f"source{source.suffix.lower()}", "still": media.still, "frames": media.count, "fps": media.fps,
                 "width": media.width, "height": media.height, "frames_read": read, "masks": masks, "edited": False}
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
        doubtful = []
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
            f"{len(live)} masks applied: " + ", ".join(f"{n} {k.lower()}" for k, n in sorted(kinds.items(), key=lambda x: -x[1])))
        return Result(headline, facts, doubtful, [name, "masks.json", "report.html"], data={
            k: state[k] for k in ("still", "frames", "fps", "width", "height", "frames_read", "masks")})

    # measurement -------------------------------------------------------------
    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        return {**self._measure(work / "new", HELD_OUT, ctx),
                "coverage_pct_first_time_on_unseen_clips": FIRST_LOOKS,
                "read_this_first": "The clips measured here have since been used to fix a miss. The honest figure for new clips is the last first-time one.", "earlier_clips_used_for_fixes": self._measure(work / "seen", SEEN, ctx)["veilframe"]}

    def _measure(self, work: Path, clips: list[dict[str, Any]], ctx: Ctx) -> dict[str, Any]:
        rows, seconds = {"veilframe": [0, 0, 0, 0], "baseline": [0, 0, 0, 0]}, 0.0
        for number, case in enumerate(clips):
            frames, truth = scrolling_ticket(**case)
            folder = work / f"held-out-{number + 1}"
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / "clip.mp4"
            write_video(path, ((i / 12, f) for i, f in enumerate(frames)), 12)
            started = time.perf_counter()
            result = self.execute({"media": [path]}, folder / "out", {}, ctx)
            seconds += time.perf_counter() - started
            plain = regex_only_first_frame(path)
            for key, masks in (("veilframe", result.data["masks"]), ("baseline", plain)):
                got = score(masks, truth, len(frames))
                rows[key] = [int(a + b) for a, b in zip(rows[key], got)]
        def summary(v):
            return {"sensitive_boxes_checked": v[1], "fully_covered": v[0], "coverage_pct": round(100 * v[0] / v[1], 2),
                    "innocent_text_boxes_checked": v[3], "innocent_boxes_masked": v[2]}
        return {"what": "Every sensitive box on every frame, against the generator's ground truth. A box counts as covered at 95% of its visible area.",
                "held_out_clips": len(clips), "frames": sum(c["count"] for c in clips),
                "veilframe": summary(rows["veilframe"]),
                "baseline": {"method": "Regex on the first frame's text, fixed masks, no tracking", **summary(rows["baseline"])},
                "seconds_per_frame": round(seconds / sum(c["count"] for c in clips), 2)}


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
SEEN = [  # earlier held-out clips; their misses led to fixes, so they now only guard against regressions

    {"rows": [
        [("Reported by: ", 0), ("Marcus Oyelaran", 1)], [("Reach me at ", 0), ("m.oyelaran@mail.example.org", 1)],
        [("or call ", 0), ("+44 20 7946 0958", 1)], [("Printer on the third floor jams on every second page.", 0)],
        [("Queue address is ", 0), ("198.51.100.23", 1)], [("I replaced the toner yesterday.", 0)],
        [("Refund to ", 0), ("5555 5555 5555 4444", 1)], [("Office is at ", 0), ("220 Harbour Street", 1)],
        [("Regards, ", 0), ("Marcus", 1)], [("Support: part ordered, no action needed today.", 0)],
        [("The old unit goes back to the depot.", 0)], [("Ticket paused until the part arrives.", 0)],
        [("Last check found no other faults.", 0)], [("Closing notes will follow.", 0)]],
     "popup": [("Verification code: ", 0), ("518 902", 1)], "count": 44, "speed": 5, "dark": True, "popup_at": (20, 23), "size": 19},
    {"rows": [
        [("Contact: ", 0), ("Elena Petrova", 1)], [("Mail ", 0), ("elena_p@example.net", 1), (" for updates", 0)],
        [("Password reset loops back to the sign-in page.", 0)], [("Temporary token: ", 0), ("tok_9fJ2mQx7LpZ4vB81", 1)],
        [("Seen on version 7.2 and version 7.3.", 0)], [("Backup phone ", 0), ("(212) 555-0187", 1)],
        [("Account number: ", 0), ("0048 2217 9035", 1)], [("Clearing the cache made no difference.", 0)],
        [("Tested on two browsers with the same result.", 0)], [("Priority raised to high.", 0)],
        [("Engineer assigned, waiting for logs.", 0)], [("Elena", 1), (" confirmed the logs were sent.", 0)],
        [("Fix is planned for the next release.", 0)], [("Workaround shared with the desk.", 0)]],
     "popup": [("New message from ", 0), ("elena_p@example.net", 1)], "count": 44, "speed": 9, "dark": False, "popup_at": (9, 12), "size": 21},
    {"rows": [
        [("Requester: ", 0), ("Aisha Rahmani", 1)], [("Send the invoice to ", 0), ("accounts@rahmani-studio.example", 1)],
        [("Mobile ", 0), ("+61 412 555 019", 1)], [("The projector in room four shows a blue screen.", 0)],
        [("Swapping the cable did not help.", 0)], [("Remote session from ", 0), ("192.0.2.77", 1)],
        [("Door ", 0), ("PIN: ", 0), ("80417", 1)], [("Paid with ", 0), ("6011 1111 1111 1117", 1)],
        [("Deliver to ", 0), ("9 Quarry Lane", 1), (" before noon", 0)], [("Lamp hours are over the limit.", 0)],
        [("New lamp is in stock.", 0)], [("Aisha", 1), (" will be on site on Monday.", 0)],
        [("Room is booked until four.", 0)], [("Ticket stays open until tested.", 0)], [("No other rooms are affected.", 0)]],
     "popup": [("Recovery code: ", 0), ("KD7-22M-9QX", 1)], "count": 40, "speed": 7, "dark": False, "popup_at": (14, 17), "size": 18},
    {"rows": [
        [("Full name: ", 0), ("Joaquim Teles", 1)], [("jteles@post.example.com", 1), (" is the login", 0)],
        [("Calls go to ", 0), ("020 7946 0321", 1)], [("Shared drive is read only since this morning.", 0)],
        [("Token ", 0), ("ghp_a8Xk2Lm94QzT7vBn3", 1), (" was revoked", 0)], [("Quota shows ninety percent used.", 0)],
        [("Date of birth: ", 0), ("04/11/1988", 1)], [("Server answered from ", 0), ("198.51.100.200", 1)],
        [("Tax ID ", 0), ("536-22-8145", 1)], [("Joaquim", 1), (" tried again after lunch.", 0)],
        [("Storage team moved two old folders.", 0)], [("Writing works again for most people.", 0)],
        [("One folder is still locked.", 0)], [("Waiting for a restart tonight.", 0)]],
     "popup": [("Message from ", 0), ("Joaquim Teles", 1)], "count": 40, "speed": 4, "dark": True, "popup_at": (25, 29), "size": 20},
    {"rows": [
        [("Customer: ", 0), ("Birgit Solberg", 1)], [("Please use ", 0), ("birgit@solberg-keramikk.example", 1)],
        [("Tel ", 0), ("+47 22 55 01 99", 1)], [("The scanner saves every page upside down.", 0)],
        [("It began after the desk was moved.", 0)], [("Scanner address: ", 0), ("203.0.113.9", 1)],
        [("Passcode: ", 0), ("44-91-07", 1)], [("Old card ", 0), ("3782 822463 10005", 1), (" has expired", 0)],
        [("Pickup from ", 0), ("71 Mill Road", 1)], [("Rotating the page by hand works.", 0)],
        [("Driver was updated last week.", 0)], [("Spoke to ", 0), ("Birgit", 1), (" and she will retry.", 0)],
        [("Glass was cleaned as well.", 0)], [("No change after the restart.", 0)], [("Passed to the hardware desk.", 0)]],
     "popup": [("Security code: ", 0), ("662 18", 1)], "count": 40, "speed": 8, "dark": True, "popup_at": (18, 21), "size": 21},
    {"rows": [
        [("Reported by: ", 0), ("Tunde Bakare", 1)], [("Copy ", 0), ("t.bakare@office.example.net", 1), (" on replies", 0)],
        [("Home line ", 0), ("(646) 555-0173", 1)], [("Video calls freeze after ten minutes.", 0)],
        [("Wired network behaves the same way.", 0)], [("API key: ", 0), ("pk_live_7Hq2ZxT9mNc4Rw8K", 1)],
        [("Client IP ", 0), ("192.0.2.145", 1)], [("Camera light stays on.", 0)],
        [("IBAN ", 0), ("GB29 NWBK 6016 1331 9268 19", 1)], [("Send the headset to ", 0), ("305 Birch Avenue", 1)],
        [("Tunde", 1), (" is away until Thursday.", 0)], [("Another laptop works in the same room.", 0)],
        [("Trying a clean profile next.", 0)], [("Result expected this afternoon.", 0)]],
     "popup": [("Reply from ", 0), ("t.bakare@office.example.net", 1)], "count": 40, "speed": 6, "dark": False, "popup_at": (28, 31), "size": 19},
]


def random_ticket(seed: int) -> dict[str, Any]:
    """A held-out clip put together by chance: formats from several countries, in random order, size, colour and speed."""
    rng = random.Random(seed)
    d = lambda pattern: re.sub("#", lambda _: str(rng.randrange(10)), pattern)
    first = rng.choice(["Oluwaseun", "Mireille", "Kenji", "Anneliese", "Rafael", "Zanele", "Callum", "Ines"])
    last = rng.choice(["Achterberg", "Nakamura", "Dlamini", "Ferreira", "O'Connell", "Lefebvre", "Haugen", "Castellanos"])
    key = "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789") for _ in range(18))
    hot = [
        [(rng.choice(["Customer: ", "Contact: ", "Requester: "]), 0), (f"{first} {last}", 1)],
        [(rng.choice(["Reply to ", "Login is ", "Copy to "]), 0), (f"{first.lower()}.{rng.randrange(10, 99)}@{rng.choice(['mail', 'post', 'work'])}.example.{rng.choice(['com', 'org', 'net'])}", 1)],
        [(rng.choice(["Call ", "Desk phone ", "Reach them on "]), 0), (d(rng.choice(["+49 30 ########", "+33 1 ## ## ## ##", "+81 3-####-####", "0## #### ####", "(5##) 555-01##", "+351 9## ### ###"])), 1)],
        [(rng.choice(["Connected from ", "Host ", "Gateway is "]), 0), (d(rng.choice(["192.0.2.1#", "198.51.100.2#", "203.0.113.1#"])), 1)],
        [(rng.choice(["Password: ", "Token: ", "API key: "]), 0), (key, 1)],
        [(rng.choice(["Charged to ", "Card "]), 0), (rng.choice(["4111 1111 1111 1111", "5105 1051 0510 5100", "3714 496353 98431"]), 1)],
        [(rng.choice(["Send it to ", "Office at "]), 0), (f"{rng.randrange(2, 400)} {rng.choice(['Lindenhof', 'Station', 'Orchard', 'Chapel'])} {rng.choice(['Road', 'Lane', 'Avenue', 'Street'])}", 1)],
        [(first, 1), (rng.choice([" will test it again tomorrow.", " says it still happens.", " asked for a call back."]), 0)],
    ]
    cold = [[(t, 0)] for t in rng.sample([
        "The keyboard types two letters at once.", "Battery drains in under an hour.", "Screen flickers when the lid moves.", "The badge reader needs two tries.",
        "Update finished without errors.", "Someone unplugged the switch.", "Sound cuts out on long calls.", "The spare unit works fine.",
        "Folder sync stopped on Monday.", "Two people see the same message."], 6)]
    rows = [hot[0], *rng.sample(hot[1:] + cold, len(hot) + len(cold) - 1)]
    start = rng.randrange(8, 32)
    return {"rows": rows, "popup": [("Your code is: ", 0), (d("### ###"), 1)] if rng.random() < 0.5 else [("Sent to ", 0), hot[1][1]], "count": 40,
            "speed": rng.randrange(3, 10), "dark": rng.random() < 0.5, "popup_at": (start, start + 3), "size": rng.randrange(18, 23)}


# Coverage the first time each batch of unseen clips was run, oldest first. Each batch's misses were then fixed.
FIRST_LOOKS = [77.1, 95.7, 87.8, 98.9]
HELD_OUT = [random_ticket(9001), random_ticket(9002), random_ticket(9003)]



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
