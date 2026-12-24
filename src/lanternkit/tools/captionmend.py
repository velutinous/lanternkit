"""CaptionMend: put subtitles back in time with the speech, and fix names the captioner misheard."""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from ..core import report as r
from ..core import speech
from ..core.tool import Case, Ctx, Edit, Files, Input, Option, Result, Tool, UserError

ASSETS = Path(__file__).parent.parent / "assets" / "captionmend"
TIME = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")
GAP = 0.08


@dataclass
class Cue:
    start: float
    end: float
    text: str
    number: int
    old: tuple[float, float] = (0, 0)
    was: str = ""
    notes: list[str] = field(default_factory=list)
    spoken: list[tuple[str, float, float]] = field(default_factory=list)
    silent: bool = False


def read_cues(path: Path) -> list[Cue]:
    try:
        text = path.read_text("utf-8-sig")
    except UnicodeDecodeError:
        text = path.read_text("cp1252", "replace")
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        lines = block.strip().split("\n")
        at = next((i for i, x in enumerate(lines) if TIME.search(x)), None)
        if at is None:
            continue
        g = [int(x or 0) for x in TIME.search(lines[at]).groups()]
        part = TIME.search(lines[at])
        start, end = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 10 ** len(part[4]), g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 10 ** len(part[8])
        words = " ".join(re.sub(r"<[^>]*>|\{\\[^}]*\}", "", x).strip() for x in lines[at + 1 :]).strip()
        if words and end > start:
            cues.append(Cue(start, end, words, len(cues) + 1, (start, end), words))
    if not cues:
        raise UserError(f"{path.name} has no subtitles in it. It should be an SRT or VTT file.")
    return sorted(cues, key=lambda c: c.start)


def read_glossary(path: Path | None) -> dict[str, list[str]]:
    """One name or term on each line. “Kubernetes: koo ber net eez” says how it sounds."""
    out = {}
    for line in path.read_text("utf-8-sig").splitlines() if path else []:
        term, _, sounds = line.partition(":")
        if term.strip() and not line.lstrip().startswith("#"):
            out[term.strip()] = [p for w in speech.words(sounds or term) for p in speech.phones(w)]
    return out


def drift(cues: list[Cue], on: np.ndarray) -> tuple[float, float]:
    """The shift and speed that lay the subtitles best over the talking."""
    step = 5
    talk = np.concatenate([[0], np.cumsum(np.where(on[::step], 1.0, -1.0))])
    starts, ends = np.array([c.start for c in cues]) * 100 / step, np.array([c.end for c in cues]) * 100 / step

    def fit(shift: float, rate: float) -> float:
        a, b = (np.clip(((t * step / 100 - shift) / rate) * 100 / step, 0, len(talk) - 1).astype(int) for t in (starts, ends))
        return float((talk[b] - talk[a]).sum()) - 0.02 * abs(shift) - 0.5 * abs(rate - 1)
    options = [(fit(s, q), s, q) for q in np.arange(0.92, 1.0801, 0.005) for s in np.arange(-6, 6.01, 0.1)]
    _, shift, rate = max(options)
    return shift, rate


def mend_words(cue: Cue, sound: np.ndarray, terms: dict[str, list[str]]) -> None:
    """Swap in a glossary term where the caption sounds like it, but only if the recording fits the term as well."""
    for term, sounds in terms.items():
        tokens = list(re.finditer(r"[\w'’-]+", cue.text))
        if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", cue.text):
            continue
        best = None
        for i in range(len(tokens)):
            for j in range(i + 1, min(len(tokens), i + 6) + 1):
                phrase = cue.text[tokens[i].start() : tokens[j - 1].end()]
                if re.search(r"[.!?;:]", phrase):
                    break
                far = speech.apart([p for w in speech.words(phrase) for p in speech.phones(w)], sounds)
                if best is None or far < best[0]:
                    best = (far, tokens[i].start(), tokens[j - 1].end())
        if not best or best[0] > 0.45:
            continue
        far, a, b = best
        phrase, fixed = cue.text[a:b], cue.text[:a] + term + cue.text[b:]
        if phrase.lower() == term.lower():
            cue.text = fixed
            cue.notes.append(f"“{phrase}” is written “{term}” in the glossary")
            continue
        says = dict(zip(speech.words(term), [speech.phones(w) for w in speech.words(term)])) if len(speech.words(term)) > 1 else {w: sounds for w in speech.words(term)}
        now, then = speech.align(sound, cue.text), speech.align(sound, fixed, says)
        if not then:
            continue
        # For each sound in the term, it has to fit at least about as well as what was written.
        scored = now is not None and np.isfinite([now[1], then[1]]).all()
        if scored and (now[1] - then[1]) / max(1, len(sounds)) < 50:
            cue.text = fixed
            cue.notes.append(f"“{phrase}” became “{term}”: it sounds alike and fits the recording as well")
        elif not scored and far <= 0.2:
            cue.text = fixed
            cue.notes.append(f"“{phrase}” became “{term}” because it sounds alike. The recording couldn't settle it, so listen to check")
        elif far <= 0.35:
            cue.notes.append(f"“{phrase}” resembles “{term}”, but the recording fits what was written, so it stays")


def lay_out(cues: list[Cue], speed: float, width: int) -> list[Cue]:
    """Split long cues at their spoken words, then give each enough time to read without touching the next one."""
    out = []
    for cue in cues:
        parts = _lines(cue.text, width)
        if len(parts) <= 2 or not cue.spoken:
            cue.text = "\n".join(parts[:2]) if len(parts) <= 2 else "\n".join(parts)
            out.append(cue)
            continue
        used = 0
        for n in range(0, len(parts), 2):
            text = " ".join(parts[n : n + 2])
            size = len(speech.words(text))
            said = cue.spoken[used : used + size]
            used += size
            if said:
                out.append(Cue(said[0][1] - 0.05, said[-1][2] + 0.12, "\n".join(parts[n : n + 2]), cue.number, cue.old, cue.was if n == 0 else "", cue.notes + ["Long subtitle split in two"] if n == 0 else [], said))
    for n, cue in enumerate(out):
        after = out[n + 1].start - GAP if n + 1 < len(out) else cue.end + 5
        need = len(cue.text.replace("\n", " ")) / speed
        cue.end = max(cue.start + 0.5, min(max(cue.end, cue.start + need), after))
        if len(cue.text.replace("\n", " ")) / (cue.end - cue.start) > speed * 1.05:
            cue.notes.append("Too fast to read comfortably, and the next one follows straight away")
    return out


def _lines(text: str, width: int) -> list[str]:
    if len(text) <= width:
        return [text]
    words, lines = text.split(), [""]
    for word in words:
        if lines[-1] and len(lines[-1]) + 1 + len(word) > width:
            lines.append("")
        lines[-1] = f"{lines[-1]} {word}".strip()
    if len(lines) == 2:  # even halves are easier to read
        best = min(range(1, len(words)), key=lambda k: max(len(" ".join(words[:k])), len(" ".join(words[k:]))))
        lines = [" ".join(words[:best]), " ".join(words[best:])]
    return lines


def clock(seconds: float, mark: str = ",") -> str:
    ms = round(max(0.0, seconds) * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}{mark}{ms % 1000:03}"


def repair(sound: np.ndarray, cues: list[Cue], terms: dict[str, list[str]], ctx: Ctx) -> tuple[list[Cue], list[Cue], tuple[float, float], list[tuple[float, float]]]:
    on = speech.talking(sound)
    if not on.any():
        raise UserError("There's no speech in this recording, or it's as quiet as the background.")
    shift, rate = drift(cues, on)
    for turn in range(2):
        fits = []
        for n, cue in enumerate(cues):
            ctx.step(f"Listening for subtitle {n + 1} of {len(cues)}", 0.2 + 0.35 * (turn + n / len(cues)))
            a, b = (cue.old[0] - shift) / rate, (cue.old[1] - shift) / rate
            # The nearest stretch of talking that this subtitle overlaps, with a little room.
            i, j = int(max(0, a) * 100), int(max(0, b) * 100)
            cue.silent = on[i:j].mean() < 0.25 if j > i and i < len(on) else True
            if cue.silent:
                continue
            near = [(p, q) for p, q in speech.spans(on) if min(q, b) - max(p, a) > 0.3 * min(q - p, b - a)]
            from_, to = (max(0, min(p for p, _ in near) - 0.25), max(q for _, q in near) + 0.25) if near else (max(0, a - 0.4), b + 0.4)
            piece = sound[int(from_ * speech.RATE) : int(to * speech.RATE)]
            if turn == 1:
                mend_words(cue, piece, terms)
            got = speech.align(piece, cue.text, {w: p for t, p in terms.items() if len(speech.words(t)) == 1 for w in speech.words(t)})
            if not got:
                cue.start, cue.end, cue.spoken = max(0, a), b, []
                if turn:
                    cue.notes.append("The words don't fit the recording here. Timed from its neighbours")
                continue
            cue.spoken = [(w, x + from_, y + from_) for w, x, y in got[0]]
            cue.start, cue.end = max(0, cue.spoken[0][1] - 0.05), cue.spoken[-1][2] + 0.12
            fits.append((cue.old[0], cue.spoken[0][1]))
        if turn == 0 and len(fits) >= 3:
            old, new = np.array(fits).T
            pairs = [(old[q] - old[p]) / (new[q] - new[p]) for p in range(len(old)) for q in range(p + 1, len(old)) if new[q] - new[p] > 1]
            rate = float(np.median(pairs)) if pairs else rate
            shift = float(np.median(old - rate * new))
    kept, dropped = [c for c in cues if not c.silent], [c for c in cues if c.silent]
    covered = np.zeros(len(on), bool)
    for c in kept:
        covered[int(max(0, c.start - 0.3) * 100) : int((c.end + 0.3) * 100)] = True
    bare = [(a, b) for a, b in speech.spans(on & ~covered) if b - a > 0.6]
    return sorted(kept, key=lambda c: c.start), dropped, (shift, rate), bare


class CaptionMend(Tool):
    slug = "captionmend"
    name = "CaptionMend"
    tagline = "Fix late subtitles and misheard names."
    sample = "Thirty seconds of computer-made speech, with subtitles that drift and one misheard name"
    method = ("Matches each word to the recording (PocketSphinx, on this computer)", "Drift is worked out from all the subtitles together. Reading speed and line length are fixed limits")
    untested = "Real voices, music, noise, several speakers and languages other than English"
    inputs = [Input("audio", "Recording", ".wav,.mp3,.m4a,.ogg,.flac,.mp4,.mov,.webm,.mkv", "Audio or video with speech."), Input("subtitles", "Subtitles", ".srt,.vtt"),
              Input("glossary", "Names and terms", ".txt", "One on each line. You can add how it sounds: “Kubernetes: koo ber net eez”.", required=False)]
    options = [Option("speed", "Fastest reading speed", "number", 17, help="Letters a second. 17 is a common limit for adults."), Option("width", "Longest line", "number", 42, help="In letters.")]
    cases = [
        Case("sample", "Subtitles that drift", "They start 0.6 seconds late and get later. “Rasp berry pie” should be “Raspberry Pi”, and one subtitle appears where nobody speaks.", r"7 subtitles.*\n(.*\n)*Words corrected: 1"),
        Case("tricky", "A recording with no speech", "There's only background hiss. It should stop and not make words up.", r"no speech in this recording", stops=True),
    ]
    edit = Edit("glossary", "Raspberry Pi", "Python", "Replace the glossary entry with a word nobody says. Nothing should be forced in.", r"Words corrected: 0")
    limits = ["It corrects timing and glossary terms only. Other wrong words stay as they are.", "It never adds text. Speech without a subtitle is reported, so you can type it.", "English only."]

    def fixture(self, folder: Path) -> Files:
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("garden.mp3", "garden.srt", "garden-glossary.txt"):
            (folder / name).write_bytes((ASSETS / name).read_bytes())
        return {"audio": [folder / "garden.mp3"], "subtitles": [folder / "garden.srt"], "glossary": [folder / "garden-glossary.txt"]}

    def case(self, folder: Path, key: str) -> Files:
        import wave

        files = self.fixture(folder)
        with wave.open(str(folder / "hiss.wav"), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(8000)
            out.writeframes(np.random.default_rng(4).normal(0, 90, 8000 * 8).astype("<i2").tobytes())
        return {**files, "audio": [folder / "hiss.wav"]}

    def run(self, files: Files, out: Path, opts: dict[str, Any], ctx: Ctx) -> Result:
        if not 5 <= opts["speed"] <= 40 or not 15 <= opts["width"] <= 80:
            raise UserError("Use a reading speed from 5 to 40 and a line length from 15 to 80.")
        cues = read_cues(files["subtitles"][0])
        terms = read_glossary((files.get("glossary") or [None])[0])
        ctx.step("Reading the recording", 0.1)
        sound = speech.load(files["audio"][0])
        kept, dropped, (shift, rate), bare = repair(sound, cues, terms, ctx)
        if not kept:
            raise UserError("None of these subtitles fall on speech. Check that they belong to this recording.")
        ctx.step("Laying out the subtitles", 0.95)
        done = lay_out(kept, opts["speed"], int(opts["width"]))
        fixed = sum("became" in x or "glossary" in x for c in done for x in c.notes)
        doubts = [f"Nobody speaks at {clock(c.old[0])}, where “{c.text}” was shown. It was left out." for c in dropped]
        doubts += [f"Someone speaks from {clock(a)} to {clock(b)} without a subtitle. Type what they say, because this tool won't guess." for a, b in bare[:10]]
        doubts += [f"Subtitle {c.number}: {x}." for c in done for x in c.notes if x.startswith(("Too fast", "The words don't")) or "listen to check" in x]
        moved = [abs(c.start - c.old[0]) for c in done if c.was]
        (out / "subtitles.srt").write_text("\n".join(f"{n}\n{clock(c.start)} --> {clock(c.end)}\n{c.text}\n" for n, c in enumerate(done, 1)), "utf-8")
        (out / "subtitles.vtt").write_text("WEBVTT\n\n" + "\n".join(f"{clock(c.start, '.')} --> {clock(c.end, '.')}\n{html.escape(c.text, quote=False)}\n" for c in done), "utf-8")
        data = [{"start": round(c.start, 3), "end": round(c.end, 3), "text": c.text, "was": {"start": c.old[0], "end": c.old[1], "text": c.was}, "notes": c.notes} for c in done]
        (out / "changes.json").write_text(json.dumps({"subtitles": data, "left_out": [{"start": c.old[0], "text": c.text} for c in dropped], "speech_without_subtitles": bare}, indent=1, ensure_ascii=False), "utf-8")
        headline = f"{len(done)} subtitles are back in time with the speech."
        facts = [("They started", f"{abs(shift):.1f} seconds {'late' if shift > 0 else 'early'}"), ("They ran", f"{abs(rate - 1) * 100:.1f}% {'slow' if rate > 1 else 'fast'}"), ("Largest correction", f"{max(moved):.1f} seconds"), ("Words corrected", str(fixed)), ("Left out, nobody speaking", str(len(dropped)))]
        length = len(sound) / speech.RATE
        strip = lambda items, y, colour: "".join(f'<rect x="{100 * a / length:.2f}%" y="{y}" width="{max(0.2, 100 * (b - a) / length):.2f}%" height="16" fill="{colour}"/>' for a, b in items)
        bars = r.Html(f'<svg width="100%" height="96" role="img" aria-label="Speech, old subtitles and new subtitles along the recording"><g font-size="12" fill="currentColor"><text x="0" y="10">Speech</text><text x="0" y="42">Before</text><text x="0" y="74">After</text></g>{strip(speech.spans(speech.talking(sound)), 14, "#7a8294")}{strip([c.old for c in cues], 46, "#c2571a")}{strip([(c.start, c.end) for c in done], 78, "#1f5fbf")}</svg>')
        r.write(out / "report.html", "CaptionMend result", r.el("h1", headline), r.doubts(doubts), bars,
                r.table(["Now", "Text", "Before", "What changed"], [[f"{clock(c.start)} to {clock(c.end)}", c.text, r.join([r.el("p", f"{clock(c.old[0])} to {clock(c.old[1])}"), r.el("p", c.was) if c.was.split() != c.text.split() else ""]) if c.was else "", "; ".join(c.notes) or "Timing"] for c in done], "Every subtitle"))
        return Result(headline, facts, doubts, ["subtitles.srt", "subtitles.vtt", "changes.json", "report.html"], data={"subtitles": data})

    def bench(self, work: Path, ctx: Ctx) -> dict[str, Any]:
        truth = json.loads((ASSETS / "truth.json").read_text())
        terms = {"held-out-0": "Kubernetes: koo ber net eez", "held-out-1": "gyroscope", "held-out-2": "turmeric", "held-out-3": "PostgreSQL: post grass cue ell"}
        before, after, naive, fixed, ghosts, gone = [], [], [], 0, 0, 0
        for name, term in terms.items():
            known = truth[name]
            work.mkdir(exist_ok=True)
            (work / "g.txt").write_text(term, "utf-8")
            sound, cues = speech.load(ASSETS / f"{name}.mp3"), read_cues(ASSETS / f"{name}.srt")
            first = speech.spans(speech.talking(sound))[0][0] - cues[0].start
            real = {c["written"]: c for c in known["cues"]}
            for c in cues:
                if c.text in real:
                    before.append(abs(c.start - real[c.text]["start"]))
                    naive.append(abs(c.start + first - real[c.text]["start"]))
            done, dropped, _, _ = repair(sound, cues, read_glossary(work / "g.txt"), ctx)
            after += [abs(c.start + 0.05 - real[c.was]["start"]) for c in done if c.was in real]
            fixed += any(term.split(":")[0] in c.text and real.get(c.was, {}).get("text") == c.text for c in done)
            ghosts += bool(known["ghost"])
            gone += [c.text for c in dropped] == [known["ghost"]] if known["ghost"] else 0
        show = lambda e: f"{np.mean(e):.2f} s on average, {max(e):.2f} s at worst"
        return {"what": "Four held-out recordings with two computer voices. Subtitles were shifted, stretched and jittered, and each has one misheard term. The times are known from when the speech was made.",
                "captionmend": {"start_time_error": show(after), "misheard_terms_fixed": f"{fixed} of {len(terms)}", "subtitles_over_silence_removed": f"{gone} of {ghosts}"},
                "baseline": {"method": "Shift everything so that the first subtitle meets the first sound", "start_time_error": show(naive), "misheard_terms_fixed": f"0 of {len(terms)}", "subtitles_over_silence_removed": f"0 of {ghosts}"},
                "untouched_subtitles": {"start_time_error": show(before)}}
