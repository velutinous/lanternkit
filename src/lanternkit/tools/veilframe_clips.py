"""Harder made-up recordings for measuring VeilFrame: one-frame pop-ups, zooming and scrolling in both directions.

The wording, names and number formats differ from every clip VeilFrame was tuned on.
"""
from __future__ import annotations

import random
import re
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

MOTIONS = ("zoom in", "zoom out", "scroll", "scroll back", "zoom and scroll", "still")
Part = tuple[str, str]  # text, kind of sensitive value ("" when it's harmless)


def content(rng: random.Random) -> tuple[list[list[Part]], list[Part]]:
    d = lambda pattern: re.sub("#", lambda _: str(rng.randrange(1, 10)), pattern)
    first = rng.choice(["Siobhan", "Thabo", "Yuki", "Henrik", "Paloma", "Farid", "Greta", "Emeka", "Noemi", "Viktor"])
    last = rng.choice(["Brennan", "Mokoena", "Takahashi", "Lindqvist", "Iglesias", "Karimi", "Baumann", "Okafor", "Marchetti", "Horvat"])
    mail = f"{first[0].lower()}{last.lower()}{rng.randrange(3, 90)}@{rng.choice(['staff', 'home', 'desk'])}.example.{rng.choice(['com', 'net', 'org'])}"
    secret = "".join(rng.choice("abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(24))
    hot: list[list[Part]] = [
        [(rng.choice(["Opened by ", "Assigned to: ", "Account holder: ", "Spoke with "]), ""), (f"{first} {last}", "name")],
        [(rng.choice(["Work email ", "Send logs to ", "User "]), ""), (mail, "email")],
        [(rng.choice(["Cell: ", "Ring ", "Callback number "]), ""), (d(rng.choice(["+1 (6##) 555-01##", "+44 7### ######", "+27 8# ### ####", "+39 3## ### ####", "555-01##"])), "phone")],
        [(rng.choice(["Last seen at ", "Device IP: ", "Ping from "]), ""), (d(rng.choice(["203.0.113.2#", "198.51.100.1#", "10.#.1#.2#"])), "ip")],
        [(rng.choice(["Secret: ", "Access key ", "Bearer "]), ""), (rng.choice([secret, "AKIA" + secret[:16].upper()]), "key")],
        [(rng.choice(["Payment card ", "Paid by card "]), ""), (rng.choice(["4000 0566 5566 5556", "5200 8282 8282 8210", "6011 0009 9013 9424"]), "card")],
        [(rng.choice(["Return to ", "Lives at ", "Courier to "]), ""), (f"{rng.randrange(3, 300)} {rng.choice(['Willow', 'Castle', 'Harcourt', 'Juniper'])} {rng.choice(['Road', 'Street', 'Drive', 'Close'])}", "address")],
        [(first, "name"), (rng.choice([" wants an answer by noon.", " sent the logs.", " can't reproduce it now."]), "")],
    ]
    cold = [[(t, "")] for t in rng.sample([
        d("Build 11.4.#### installed on Friday."), d("Order of ## headsets arrived."), "Error 0x80070057 when saving.", "Room 204 has two free desks.",
        d("Restarted at 09:4# and again at 11:2#."), "Windows Hello stopped working.", "Firefox and Chrome both show it.", d("Free space is ### GB of 512 GB."),
        "Moved to the Berlin queue.", "Ticket 77120 looks similar.", "Resolution is 1920 by 1080.", "March invoice is not affected."], 7)]
    rows = [hot[0], *rng.sample(hot[1:] + cold, len(hot) + len(cold) - 1)]
    popup = rng.choice([[("Sign-in code: ", ""), (d("### ###"), "code")], [("New mail from ", ""), (mail, "email")], [("Incoming call ", ""), (d("+1 (6##) 555-01##"), "phone")]])
    return rows, popup


def make(seed: int, motion: str, count: int = 24) -> tuple[list[np.ndarray], list[dict[str, Any]]]:
    rng = random.Random(seed)
    rows, popup = content(rng)
    dark, size, speed, flash = rng.random() < 0.5, rng.randrange(17, 22), rng.randrange(4, 14), rng.randrange(5, count - 4)
    width, height, top, pitch = 960, 540, 56, 42
    paper, ink, bar = ((24, 27, 33), (222, 226, 232), (60, 40, 70)) if dark else ((255, 255, 255), (28, 30, 36), (30, 90, 60))
    corner = (rng.randrange(20, 480), rng.randrange(90, 420))
    truth: dict[str, dict[str, Any]] = {}
    frames = []
    for index in range(count):
        t = index / (count - 1)
        zoom = {"zoom in": 1 + 0.6 * t, "zoom out": 1.6 - 0.6 * t, "zoom and scroll": 1 + 0.35 * t}.get(motion, 1.0)
        offset = {"scroll": speed * index, "scroll back": speed * (index if index < count / 2 else count - index), "zoom and scroll": speed * index * 0.7}.get(motion, 0.0)
        image = Image.new("RGB", (width, height), paper)
        pen = ImageDraw.Draw(image)

        def write(x: float, y: float, parts: list[Part], key: str, font, clip: int) -> None:
            for n, (text, kind) in enumerate(parts):
                pen.text((x, y), text, font=font, fill=ink)
                x0, y0, x1, y1 = pen.textbbox((x, y), text.strip(), font=font)
                y0, y1, x1 = max(int(y0), clip), min(int(y1) + 1, height), min(int(x1) + 1, width)
                if y1 - y0 >= 3 and x1 - x0 >= 3:
                    item = truth.setdefault(f"{key}.{n}", {"text": text.strip(), "kind": kind, "sensitive": bool(kind), "popup": key == "popup", "boxes": {}})
                    item["boxes"][str(index)] = [int(x0), y0, x1, y1]
                x += pen.textlength(text, font=font)

        font = ImageFont.load_default(size * zoom)
        for number, parts in enumerate(rows):
            y = top + (16 + number * pitch) * zoom - offset
            if top - pitch * zoom < y < height:
                write(40 * zoom, y, parts, f"row{number}", font, top)
        pen.rectangle([0, 0, width, top - 1], fill=bar)
        pen.text((24, 16), "Service desk", font=ImageFont.load_default(20), fill=(255, 255, 255))
        if index == flash:
            box = (corner[0], corner[1], corner[0] + 440, corner[1] + 74)
            for item in truth.values():  # what's under the pop-up can't be seen
                under = item["boxes"].get(str(index))
                if under and under[2] > box[0] and under[0] < box[2] and under[3] > box[1] and under[1] < box[3]:
                    if under[0] < box[0] - 6 and under[2] <= box[2]:
                        under[2] = box[0]
                    elif under[0] >= box[0] and under[2] <= box[2] and under[1] >= box[1] and under[3] <= box[3]:
                        del item["boxes"][str(index)]
                    else:
                        item["boxes"].pop(str(index))  # partly covered from another side: not scored on this frame
            pen.rectangle(box, fill=paper, outline=(150, 110, 30), width=3)
            write(corner[0] + 16, corner[1] + 24, popup, "popup", ImageFont.load_default(size), 0)
        frames.append(np.asarray(image))
    return frames, [i for i in truth.values() if i["boxes"]]


def score(masks: list[dict[str, Any]], truth: list[dict[str, Any]], count: int) -> dict[str, list[dict[str, Any]]]:
    """Which sensitive regions were ever showing, and which harmless ones were hidden."""
    canvas = np.zeros((count, 540, 960), bool)
    for mask in masks:
        for frame, (x0, y0, x1, y1) in mask["boxes"].items():
            if mask["on"]:
                canvas[int(frame), max(0, y0):y1, max(0, x0):x1] = True
    regions = []
    for item in truth:
        shares = {int(f): float(canvas[int(f), b[1]:b[3], b[0]:b[2]].mean()) for f, b in item["boxes"].items()}
        wrong = [f for f, s in shares.items() if (s < 0.95 if item["sensitive"] else s > 0.3)]
        regions.append({"text": item["text"], "kind": item["kind"], "popup": item["popup"], "sensitive": item["sensitive"], "frames": len(shares), "wrong_frames": sorted(wrong)})
    return {"sensitive": [g for g in regions if g["sensitive"]], "harmless": [g for g in regions if not g["sensitive"]]}


# Each round used clips VeilFrame hadn't been run on. Misses were then fixed, so later rounds aren't a fair guess for new kinds of recording.
ROUNDS = [
    {"clips": "1200 to 1205", "sensitive_regions_missed": "7 of 47", "one_frame_popups_missed": "0 of 6", "false_positives": "14 of 79", "then": "fixed names after phrases like “Opened by”, and keys without a known prefix"},
    {"clips": "1300 to 1305", "sensitive_regions_missed": "2 of 47", "one_frame_popups_missed": "0 of 6", "false_positives": "6 of 78", "then": "fixed text half off the screen while zooming"},
    {"clips": "1400 to 1404 and 1410", "sensitive_regions_missed": "3 of 49", "one_frame_popups_missed": "0 of 6", "false_positives": "4 of 78", "then": "fixed the last frame of a zoom"},
    {"clips": "1500 to 1504 and 1510", "sensitive_regions_missed": "0 of 47", "one_frame_popups_missed": "0 of 6", "false_positives": "9 of 79", "then": "nothing changed since"},
]
LATEST = (1500, 1501, 1502, 1503, 1504, 1510)
