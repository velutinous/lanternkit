"""Re-record the ReproCut sample clips from the bundled local pages. Needs: pip install playwright && playwright install chromium."""
import io
import json
import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

from lanternkit.tools.veilframe import write_video

HOME = Path(__file__).parent.parent / "src" / "lanternkit" / "assets" / "reprocut"
FLOWS = {
    "order-form": ("order-buggy.html", [("click", "help"), ("click", "help"), ("fill", "qty", "3"), ("check", "fast"), ("click", "add")]),
    "held-out/signup": ("held-out/signup.html", [("fill", "mail", "sam@example.com"), ("click", "terms"), ("click", "terms"), ("check", "ok"), ("click", "go")]),
    "held-out/search": ("held-out/search.html", [("fill", "q", "7"), ("click", "find"), ("click", "clear"), ("fill", "q", "0417"), ("click", "find")]),
    "held-out/booking": ("held-out/booking.html", [("click", "map"), ("click", "map"), ("fill", "who", "Harbour"), ("fill", "seats", "12"), ("check", "screen"), ("click", "book")]),
}
ELEMENTS = """() => [...document.querySelectorAll('button,input,p.out,aside,h1')].filter(e => e.offsetParent).map(e => {
  const b = (e.type === 'checkbox' ? e.closest('label') : e).getBoundingClientRect();
  return {role: e.tagName === 'BUTTON' ? 'button' : e.type === 'checkbox' ? 'checkbox' : e.tagName === 'INPUT' ? 'textbox' : e.tagName === 'H1' ? 'heading' : 'text',
    name: (e.labels && e.labels[0] ? e.labels[0].innerText : e.innerText).trim(), value: e.type === 'checkbox' ? String(e.checked) : (e.value || ''), box: [b.left, b.top, b.right, b.bottom].map(Math.round)}})"""
ARROW = [(0, 0), (0, 17), (4, 13), (7, 20), (10, 19), (7, 12), (13, 12)]


def record(page, name, source, steps):
    page.goto((HOME / source).as_uri())
    frames, snaps, mouse, clock = [], [], [560, 430], 0

    def shot(count=1):
        nonlocal clock
        clean = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
        ImageDraw.Draw(clean).polygon([(mouse[0] + x, mouse[1] + y) for x, y in ARROW], fill="black", outline="white")
        for _ in range(count):
            frames.append((clock / 10, np.asarray(clean)))
            clock += 1

    def snap():
        snaps.append({"time": round(clock / 10, 2), "elements": page.evaluate(ELEMENTS)})

    snap()
    shot(5)
    for step in steps:
        b = page.locator("#" + step[1]).bounding_box()
        goal = [b["x"] + min(b["width"] / 2, 60), b["y"] + b["height"] / 2]
        start = list(mouse)
        for k in range(1, 7):
            mouse[:] = [round(start[i] + (goal[i] - start[i]) * k / 6) for i in (0, 1)]
            shot()
        shot(3)
        page.locator("#" + step[1]).click()
        snap()
        if step[0] == "fill":
            for char in step[2]:
                page.keyboard.type(char)
                shot()
            snap()
        shot(5)
    write_video(HOME / f"{name}.mp4", frames, 10)
    (HOME / f"{name}.a11y.json").write_text(json.dumps({"snapshots": snaps}, indent=1))
    labels = {s["id"]: s["name"] for s in page.evaluate("() => [...document.querySelectorAll('[id]')].map(e => ({id: e.id, name: (e.labels && e.labels[0] ? e.labels[0].innerText : e.innerText).trim()}))")}
    (HOME / f"{name}.truth.json").write_text(json.dumps({"steps": [[s[0], labels[s[1]], *s[2:]] for s in steps]}, indent=1))


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
    view = browser.new_page(viewport={"width": 720, "height": 480})
    for key, (html, flow) in FLOWS.items():
        record(view, key, html, flow)
        print(key)
    browser.close()
