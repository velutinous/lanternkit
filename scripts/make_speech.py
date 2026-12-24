"""Make the synthetic speech that ships with CaptionMend, with subtitles damaged in known ways.

Needs `pip install espeakng-loader` (GPL-3.0, used only here) and ffmpeg. The voice is a computer's, reading made-up sentences.
"""
import ctypes
import json
import random
import subprocess
import tempfile
import wave
from pathlib import Path

import espeakng_loader
import numpy as np

HOME = Path(__file__).parent.parent / "src" / "lanternkit" / "assets" / "captionmend"
lib = ctypes.CDLL(espeakng_loader.get_library_path())
RATE = lib.espeak_Initialize(2, 0, espeakng_loader.get_data_path().encode(), 0)
heard: list = []
Callback = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p)


def _keep(sound, count, events):
    if count > 0 and sound:
        heard.append(np.ctypeslib.as_array(sound, (count,)).copy())
    return 0


keep = Callback(_keep)
lib.espeak_SetSynthCallback(keep)


def say(text: str, voice: str, speed: int) -> np.ndarray:
    heard.clear()
    lib.espeak_SetVoiceByName(voice.encode())
    lib.espeak_SetParameter(1, speed, 0)
    raw = text.encode()
    lib.espeak_Synth(raw, len(raw) + 1, 0, 0, 0, 1, None, None)
    lib.espeak_Synchronize()
    sound = np.concatenate(heard).astype(float)
    loud = np.nonzero(np.abs(sound) > 300)[0]
    sound = sound[loud[0] : loud[-1]]
    return np.interp(np.arange(int(len(sound) * 16000 / RATE)) * RATE / 16000, np.arange(len(sound)), sound)


def clock(seconds: float) -> str:
    ms = round(max(0, seconds) * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def make(name: str, lines: list, voice: str, speed: int, late: float, rate: float, ghost: tuple | None, seed: int, long_gap: int = -1) -> dict:
    """lines: (what is said, what the subtitles wrongly say or None). ghost: a subtitle in a silent stretch."""
    rng = random.Random(seed)
    parts, cues, at = [np.zeros(int(16000 * 1.2))], [], 1.2
    for n, (spoken, written) in enumerate(lines):
        sound = say(spoken, voice, speed)
        cues.append({"start": at, "end": at + len(sound) / 16000, "text": spoken, "written": written or spoken})
        rest = 5.0 if n == long_gap else rng.uniform(0.7, 1.4)
        parts += [sound, np.zeros(int(16000 * rest))]
        at += len(sound) / 16000 + len(parts[-1]) / 16000
    sound = np.concatenate(parts)
    sound = sound / np.abs(sound).max() * 13000 + np.random.default_rng(seed).normal(0, 60, len(sound))
    HOME.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        with wave.open(f"{work}/a.wav", "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(sound.clip(-32000, 32000).astype("<i2").tobytes())
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", f"{work}/a.wav", "-b:a", "48k", "-map_metadata", "-1", str(HOME / f"{name}.mp3")], check=True)
    wrong = lambda t: late + rate * t + rng.uniform(-0.08, 0.08)
    damaged = [(wrong(c["start"]), wrong(c["end"]), c["written"]) for c in cues]
    if ghost:
        quiet = cues[long_gap]["end"]
        damaged.append((wrong(quiet + 1.4), wrong(quiet + 3.4), ghost))
    (HOME / f"{name}.srt").write_text("\n".join(f"{n}\n{clock(a)} --> {clock(b)}\n{t}\n" for n, (a, b, t) in enumerate(sorted(damaged), 1)), "utf-8")
    return {"cues": [{k: round(v, 3) if isinstance(v, float) else v for k, v in c.items()} for c in cues], "ghost": ghost or ""}


truth = {}
truth["garden"] = make("garden", [
    ("Welcome to the garden show.", None), ("Today we are building a small greenhouse monitor.", None), ("You need a Raspberry Pi and one temperature sensor.", "You need a rasp berry pie and one temperature sensor."),
    ("Connect the red wire to the first pin.", None), ("Now water the tomatoes and wait for a minute.", None), ("The screen shows the temperature inside.", None), ("Thank you for listening, and happy planting.", None)], "en-us", 150, 0.6, 1.045, "Please subscribe to my channel.", 1, 4)
sets = [
    [("Good morning and welcome to the workshop.", None), ("We will set up a Kubernetes cluster today.", "We will set up a cooper netties cluster today."), ("Open the window on the left side.", None), ("Type your name and press the green button.", None), ("The answer appears after a few seconds.", None)],
    [("This is the evening news from the harbor.", None), ("The new ferry leaves at seven in the morning.", None), ("Engineers fixed the gyroscope during the night.", "Engineers fixed the giant scope during the night."), ("Passengers can bring one bicycle each.", None), ("The weather will be cold and dry.", None)],
    [("Let us look at the kitchen first.", None), ("Put two spoons of flour in the bowl.", None), ("Add the turmeric and stir slowly.", "Add the tumor rick and stir slowly."), ("Leave it to rest under a clean cloth.", None), ("Bake the bread for forty minutes.", None)],
    [("The library opens a new reading room.", None), ("Children can borrow three books at a time.", None), ("The catalog runs on PostgreSQL now.", "The catalog runs on post grass queue well now."), ("Ask at the desk if you need help.", None), ("We are closed on Sunday.", None)],
]
for n, lines in enumerate(sets):
    rng = random.Random(40 + n)
    truth[f"held-out-{n}"] = make(f"held-out-{n}", lines, ["en-us", "en-gb"][n % 2], rng.choice([140, 155, 165]), rng.uniform(-0.9, 1.4), rng.uniform(0.95, 1.05), "Thanks for watching!" if n % 2 == 0 else None, 40 + n, 2 if n % 2 == 0 else -1)
(HOME / "truth.json").write_text(json.dumps(truth, indent=1, ensure_ascii=False) + "\n", "utf-8")
(HOME / "garden-glossary.txt").write_text("Raspberry Pi\ngreenhouse\n", "utf-8")
