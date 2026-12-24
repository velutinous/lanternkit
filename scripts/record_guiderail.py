"""Record the made-up tasks that ship with GuideRail, from pages written here. Needs Playwright with Chromium."""
import io
import json
import os
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

from lanternkit.tools.veilframe import write_video

HOME = Path(__file__).parent.parent / "src" / "lanternkit" / "assets" / "guiderail"
ARROW = [(0, 0), (0, 17), (4, 13), (7, 20), (10, 19), (7, 12), (13, 12)]
STYLE = ('body{font:18px/1.5 Arial,"Liberation Sans","DejaVu Sans",sans-serif;margin:0;background:#fff;color:#1d2733}main{padding:24px 40px;max-width:640px}h1{font-size:26px;margin:0 0 10px}label{display:block;margin:10px 0 4px}'
         'input[type=text]{font:inherit;padding:8px 10px;width:300px;border:2px solid #667;caret-color:transparent;outline:none}input[type=checkbox]{width:20px;height:20px;vertical-align:-4px}button{font:inherit;padding:8px 18px;margin:12px 10px 0 0;border:2px solid #234;background:#e7eef5}.out{margin-top:14px;font-weight:700}')


def page(title, fields, box, buttons, script):
    rows = "".join(f'<label for="{k}">{v}</label><input id="{k}" type="text">' for k, v in fields)
    tick = f'<p><label><input id="{box[0]}" type="checkbox"> {box[1]}</label></p>' if box else ""
    keys = "".join(f'<button id="{k}">{v}</button>' for k, v in buttons)
    return f'<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title><style>{STYLE}</style><main id="one"><h1>{title}</h1>{rows}{tick}{keys}<p class="out" id="out"></p></main><script>const $=id=>document.getElementById(id);let n=0;{script}</script>'


TASKS = {
    "badge": (page("Print a visitor badge", [("who", "Visitor name"), ("mail", "Email")], ("park", "Needs parking"), [("add", "Add a guest"), ("go", "Print badge")], "$('add').onclick=()=>$('out').textContent='Guests: '+ ++n;$('go').onclick=()=>$('out').textContent='Badge ready for '+$('who').value"),
              [("fill", "who", "Priya Nair"), ("fill", "mail", "priya.nair@example.com"), ("click", "add"), ("again", "add"), ("again", "add"), ("check", "park"), ("click", "go")]),
    "desk": (page("Book a desk", [("day", "Day")], None, [("go", "Find desks")], "$('go').onclick=()=>$('out').textContent='4 desks are free'"),
             [("fill", "day", "Tuesday"), ("click", "go"), ("jump", "document.querySelector('#one').innerHTML='<h1>Desk 12</h1><p>By the window, second floor.</p><button id=ok>Confirm</button><p class=out id=out></p>';$('ok').onclick=()=>$('out').textContent='Booked'"), ("click", "ok")]),
    "held-out/refund": (page("Refund an order", [("order", "Order number"), ("phone", "Phone number")], ("mail", "Send a receipt"), [("minus", "One less"), ("go", "Refund")], "$('minus').onclick=()=>$('out').textContent='Items: '+(9-++n);$('go').onclick=()=>$('out').textContent='Refund sent'"),
                        [("fill", "order", "5512"), ("fill", "phone", "020 7946 0018"), ("click", "minus"), ("again", "minus"), ("click", "go")]),
    "held-out/room": (page("Add a meeting room", [("room", "Room name"), ("host", "Contact email")], ("screen", "Has a screen"), [("seat", "Add a chair"), ("go", "Save room")], "$('seat').onclick=()=>$('out').textContent='Chairs: '+ ++n;$('go').onclick=()=>$('out').textContent='Room saved'"),
                      [("fill", "room", "Maple"), ("check", "screen"), ("click", "seat"), ("again", "seat"), ("again", "seat"), ("again", "seat"), ("fill", "host", "ola.berg@example.org"), ("click", "go")]),
    "held-out/label": (page("Make a parcel label", [("to", "Recipient name"), ("town", "Town")], ("fast", "Next day"), [("go", "Make label")], "$('go').onclick=()=>$('out').textContent='Label ready'"),
                       [("fill", "to", "Tomas Lind"), ("jump", "$('town').value='Leeds';$('fast').checked=true;document.querySelector('h1').textContent='Check the label details'"), ("click", "go")]),
}


def record(view, name, html, flow):
    with tempfile.TemporaryDirectory() as work:
        Path(work, "page.html").write_text(html, "utf-8")
        view.goto(Path(work, "page.html").as_uri())
        names = view.evaluate("() => Object.fromEntries([...document.querySelectorAll('[id]')].map(e => [e.id, (e.labels && e.labels[0] ? e.labels[0].innerText : e.innerText).trim()]))")
        frames, mouse, clock, truth = [], [600, 440], 0, []

        def shot(count=1):
            nonlocal clock
            clean = Image.open(io.BytesIO(view.screenshot())).convert("RGB")
            ImageDraw.Draw(clean).polygon([(mouse[0] + x, mouse[1] + y) for x, y in ARROW], fill="black", outline="white")
            for _ in range(count):
                frames.append((clock / 10, np.asarray(clean)))
                clock += 1
        shot(5)
        for step in flow:
            if step[0] == "jump":
                view.evaluate(step[1] + ";0")  # ends in a value, or Playwright would call the handler
                truth.append(["missing"])
                continue
            if step[0] == "again":
                view.locator("#" + step[1]).click()
                truth[-1][2] += 1
                shot(5)
                continue
            b = view.locator("#" + step[1]).bounding_box()
            goal, start = [b["x"] + min(b["width"] / 2, 60), b["y"] + b["height"] / 2], list(mouse)
            for k in range(1, 7):
                mouse[:] = [round(start[i] + (goal[i] - start[i]) * k / 6) for i in (0, 1)]
                shot()
            shot(3)
            view.locator("#" + step[1]).click()
            for char in step[2] if step[0] == "fill" else "":
                view.keyboard.type(char)
                shot()
            shot(5)
            truth.append([step[0], names.get(step[1], "Confirm"), step[2] if step[0] == "fill" else 1])
        write_video(HOME / f"{name}.mp4", frames, 10)
        (HOME / f"{name}.truth.json").write_text(json.dumps({"steps": truth}, indent=1) + "\n")


(HOME / "held-out").mkdir(parents=True, exist_ok=True)
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
    view = browser.new_page(viewport={"width": 720, "height": 480})
    for key, (html, flow) in TASKS.items():
        record(view, key, html, flow)
        print(key)
    browser.close()
