"""Speech on this computer: read audio, find where someone talks, and time given words against the sound."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import numpy as np

from .tool import UserError

RATE = 16000
LETTERS = [("tion", "SH AH N"), ("sch", "SH"), ("tch", "CH"), ("igh", "AY"), ("eau", "OW"), ("que", "K"), ("qu", "K W"), ("ch", "CH"), ("sh", "SH"), ("th", "TH"), ("ph", "F"), ("ck", "K"), ("ng", "NG"), ("gh", "G"), ("wh", "W"), ("ee", "IY"), ("ea", "IY"), ("oo", "UW"), ("ou", "AW"), ("ow", "OW"),
           ("oi", "OY"), ("oy", "OY"), ("ai", "EY"), ("ay", "EY"), ("au", "AO"), ("aw", "AO"), ("ar", "AA R"), ("er", "ER"), ("ir", "ER"), ("or", "AO R"), ("ur", "ER"), ("a", "AE"), ("b", "B"), ("c", "K"), ("d", "D"), ("e", "EH"), ("f", "F"), ("g", "G"), ("h", "HH"), ("i", "IH"), ("j", "JH"), ("k", "K"),
           ("l", "L"), ("m", "M"), ("n", "N"), ("o", "AA"), ("p", "P"), ("r", "R"), ("s", "S"), ("t", "T"), ("u", "AH"), ("v", "V"), ("w", "W"), ("x", "K S"), ("y", "IY"), ("z", "Z")]
NAMES = dict(zip("abcdefghijklmnopqrstuvwxyz", "EY|B IY|S IY|D IY|IY|EH F|JH IY|EY CH|AY|JH EY|K EY|EH L|EH M|EH N|OW|P IY|K Y UW|AA R|EH S|T IY|Y UW|V IY|D AH B AH L Y UW|EH K S|W AY|Z IY".split("|")))
DIGITS = dict(zip("0123456789", "zero one two three four five six seven eight nine".split()))
VOWELS = {"AA", "AE", "AH", "AO", "AW", "AY", "EH", "ER", "EY", "IH", "IY", "OW", "OY", "UH", "UW"}
NEAR = [{"P", "B"}, {"T", "D"}, {"K", "G"}, {"F", "V"}, {"S", "Z"}, {"SH", "ZH", "CH", "JH"}, {"TH", "DH"}, {"M", "N", "NG"}, {"ER", "R"}, {"W", "UW"}, {"Y", "IY"}]


def load(path: Path, longest: int = 3 * 3600) -> np.ndarray:
    """Mono sound at 16 kHz, from any audio or video file."""
    import av

    try:
        with av.open(str(path)) as box:
            if not box.streams.audio:
                raise UserError(f"{path.name} has no sound.")
            resample, parts, size = av.AudioResampler(format="s16", layout="mono", rate=RATE), [], 0
            for frame in box.decode(box.streams.audio[0]):
                for piece in resample.resample(frame):
                    parts.append(piece.to_ndarray()[0].copy())
                    size += len(parts[-1])
                if size > longest * RATE:
                    raise UserError(f"{path.name} is longer than {longest // 3600} hours. Split it first.")
    except UserError:
        raise
    except Exception as error:
        raise UserError(f"Couldn't read {path.name}. It may be damaged or an unsupported format.") from error
    if not parts:
        raise UserError(f"{path.name} has no sound.")
    return np.concatenate(parts)


def talking(sound: np.ndarray, step: float = 0.01) -> np.ndarray:
    """For each hundredth of a second, whether the sound stands clear of the background."""
    size = int(RATE * step)
    count = len(sound) // size
    loud = 20 * np.log10(np.sqrt(np.mean(sound[: count * size].reshape(count, size).astype(float) ** 2, axis=1)) + 1)
    loud = np.convolve(loud, np.ones(5) / 5, "same")
    quiet, high = np.percentile(loud, 10), np.percentile(loud, 97)
    if high - quiet < 8:
        return np.zeros(count, bool)
    on = loud > quiet + max(6, 0.3 * (high - quiet))
    out = on.copy()
    edges = np.flatnonzero(np.diff(np.concatenate([[0], on.astype(int), [0]])))
    for a, b in zip(edges[1:-1:2], edges[2::2]):  # short gaps belong to the same phrase
        if b - a < 35:
            out[a:b] = True
    edges = np.flatnonzero(np.diff(np.concatenate([[0], out.astype(int), [0]])))
    for a, b in zip(edges[::2], edges[1::2]):
        if b - a < 12:
            out[a:b] = False
    return out


def spans(on: np.ndarray, step: float = 0.01) -> list[tuple[float, float]]:
    edges = np.flatnonzero(np.diff(np.concatenate([[0], on.astype(int), [0]])))
    return [(a * step, b * step) for a, b in zip(edges[::2], edges[1::2])]


@lru_cache(1)
def _ear():
    import pocketsphinx

    return pocketsphinx.Decoder(loglevel="FATAL")


def words(text: str) -> list[str]:
    text = re.sub(r"\d", lambda m: f" {DIGITS[m[0]]} ", text.lower().replace("’", "'"))
    return [w.strip("'") for w in re.findall(r"[a-z][a-z']*", text) if w.strip("'")]


def phones(word: str) -> list[str]:
    """From the pronouncing dictionary, or spelled out by rule if the word isn't in it."""
    known = _ear().lookup_word(word.lower())
    if known:
        return known.split()
    if len(word) < 6 and not re.search("[aeiouy]", word.lower()):
        return " ".join(NAMES[c] for c in word.lower() if c in NAMES).split()
    out, rest = [], re.sub(r"(?<=[^aeiou])e$", "", re.sub(r"(.)\1", r"\1", word.lower()))
    while rest:
        letters, sound = next(((a, b) for a, b in LETTERS if rest.startswith(a)), (rest[0], ""))
        out += sound.split()
        rest = rest[len(letters) :]
    return out


def apart(a: list[str], b: list[str]) -> float:
    """How different two words sound, from 0 (the same) to 1."""
    def cost(x: str, y: str) -> float:
        return 0.0 if x == y else 0.35 if x in VOWELS and y in VOWELS else 0.4 if any(x in s and y in s for s in NEAR) else 1.0
    row = list(np.arange(len(b) + 1.0))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], float(i)
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 0.8, row[j - 1] + 0.8, last + cost(x, y))
    return row[-1] / max(1, len(a), len(b))


def align(sound: np.ndarray, text: str, says: dict[str, list[str]] | None = None) -> tuple[list[tuple[str, float, float]], float] | None:
    """When each word is said, and how well the sound fits (nearer 0 is better). None if it doesn't fit at all."""
    ear, wanted = _ear(), words(text)
    if not wanted or len(sound) < RATE // 5:
        return None
    for word in wanted:
        if ear.lookup_word(word) is None:
            ear.add_word(word, " ".join((says or {}).get(word) or phones(word)), True)
    raw = sound.astype("<i2").tobytes()

    def listen() -> None:
        ear.start_utt()
        ear.process_raw(raw, full_utt=True)
        ear.end_utt()
    ear.set_align_text(" ".join(wanted))
    try:
        listen()
    except RuntimeError:
        return None
    found = [(s.word, s.start_frame / 100, (s.end_frame + 1) / 100) for s in ear.seg() or [] if not s.word.startswith(("<", "["))]
    if [re.sub(r"\(\d+\)", "", w) for w, _, _ in found] != wanted:
        return None
    # A second pass goes sound by sound, which gives a score that can be compared between two texts.
    try:
        ear.set_alignment()
        listen()
        close = ear.get_alignment()
    except RuntimeError:
        close = None
    return found, float(sum(w.score for w in close.words())) if close else float("-inf")
