"""Record a keyboard-only walk through a page on this computer, for FocusTrail to read.

    pip install playwright && playwright install chromium
    python -m lanternkit.tools.focustrail_record page.html --keys "Tab*8 Enter Tab*4" --out my-walk

It opens local files and addresses on this computer only. Requests to anywhere else are blocked.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

KEYS = {"Tab", "Shift+Tab", "Enter", "Space", "Escape", "ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight", "Home", "End"}
SHOWN = {"button", "link", "textbox", "checkbox", "radio", "combobox", "slider", "tab", "menuitem", "switch", "searchbox", "spinbutton", "listbox", "option"}


def spell(keys: str) -> list[str]:
    """“Tab*3 Enter” becomes Tab, Tab, Tab, Enter."""
    out = []
    for part in keys.split():
        key, _, times = part.partition("*")
        if key not in KEYS or times and not times.isdigit():
            raise SystemExit(f"“{part}” isn't a key this can press. Use: {', '.join(sorted(KEYS))}.")
        out += [key] * int(times or 1)
    if not 1 <= len(out) <= 200:
        raise SystemExit("Give between 1 and 200 key presses.")
    return out


def here(url: str) -> bool:
    parts = urlparse(url)
    return parts.scheme in ("file", "data", "blob", "about") or parts.scheme in ("http", "https") and parts.hostname in ("127.0.0.1", "localhost", "::1")


def look(page, cdp) -> tuple[dict | None, list[dict]]:
    """The browser's own accessibility tree, and what has the focus."""
    tree, focus = [], None
    nodes = cdp.send("Accessibility.getFullAXTree")["nodes"]
    parents = {child: n["nodeId"] for n in nodes for child in n.get("childIds", [])}
    modal = {n["nodeId"] for n in nodes if any(p["name"] == "modal" and p["value"].get("value") for p in n.get("properties", []))}
    for node in nodes:
        role = node.get("role", {}).get("value", "")
        if node.get("ignored") or role not in SHOWN or "backendDOMNodeId" not in node:
            continue
        has = {p["name"]: p["value"].get("value") for p in node.get("properties", [])}
        try:
            quad = cdp.send("DOM.getBoxModel", {"backendNodeId": node["backendDOMNodeId"]})["model"]["border"]
        except Exception:
            continue
        up, inside = node["nodeId"], False
        while up in parents:
            up = parents[up]
            inside = inside or up in modal
        item = {"id": node["backendDOMNodeId"], "role": role, "name": node.get("name", {}).get("value", ""), "focusable": bool(has.get("focusable")), "disabled": bool(has.get("disabled")),
                "modal": inside, "box": [round(min(quad[::2])), round(min(quad[1::2])), round(max(quad[::2])), round(max(quad[1::2]))]}
        tree.append(item)
        if has.get("focused"):
            focus = item["id"]
    return focus, tree


def record(target: str, keys: list[str], out: Path, size: tuple[int, int] = (720, 560), browser=None) -> Path:
    from playwright.sync_api import sync_playwright

    path = Path(target)
    url = path.resolve().as_uri() if path.exists() else target
    if not here(url):
        raise SystemExit("FocusTrail only opens files and addresses on this computer.")
    out.mkdir(parents=True, exist_ok=True)

    def go(browser) -> None:
        page = browser.new_page(viewport={"width": size[0], "height": size[1]})
        page.route(re.compile(".*"), lambda route: route.continue_() if here(route.request.url) else route.abort())
        page.goto(url)
        cdp = page.context.new_cdp_session(page)
        cdp.send("DOM.enable")
        cdp.send("Accessibility.enable")
        steps = []
        for n, key in enumerate(["", *keys]):
            if key:
                page.keyboard.press(key)
                page.wait_for_timeout(60)
            focus, tree = look(page, cdp)
            name = f"step-{n:02}.png"
            page.screenshot(path=out / name)
            steps.append({"step": n, "key": key, "focus": focus, "scroll": page.evaluate("Math.round(scrollY)"), "screenshot": name, "controls": tree})
        (out / "walk.json").write_text(json.dumps({"format": "focustrail/1", "page": page.title(), "recorded_with": f"Chromium {browser.version}", "steps": steps}, ensure_ascii=False, separators=(",", ":")).replace('{"step"', '\n{"step"'), "utf-8")
        page.close()

    if browser:
        go(browser)
    else:
        with sync_playwright() as p:
            own = "/opt/pw-browsers/chromium"
            started = p.chromium.launch(executable_path=own if os.path.exists(own) else None)
            go(started)
            started.close()
    return out / "walk.json"


def main() -> None:
    ask = argparse.ArgumentParser(prog="python -m lanternkit.tools.focustrail_record", description=__doc__.split("\n")[0])
    ask.add_argument("page", help="a local HTML file, or an address such as http://localhost:3000")
    ask.add_argument("--keys", default="Tab*15", help='for example "Tab*8 Enter Tab*4"')
    ask.add_argument("--out", type=Path, default=Path("walk"))
    given = ask.parse_args()
    try:
        print(f"Saved {record(given.page, spell(given.keys), given.out)}. Now give this folder's files to FocusTrail.")
    except ModuleNotFoundError:
        sys.exit("Recording needs Playwright: pip install playwright, then playwright install chromium.")


if __name__ == "__main__":
    main()
