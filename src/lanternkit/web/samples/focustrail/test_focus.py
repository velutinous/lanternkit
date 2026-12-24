"""Replays a FocusTrail walk and checks its findings again. Made from a fixed template: the only thing filled in is DATA.

    pip install pytest playwright && playwright install chromium
    PAGE=http://localhost:3000/booking python -m pytest test_focus.py

Only addresses on this computer and local files are opened.
"""
import json
import os
from pathlib import Path
from urllib.parse import urlparse

import pytest
from playwright.sync_api import sync_playwright

DATA = json.loads('{"keys": ["Tab", "Tab", "Tab", "Tab", "Enter", "Tab", "Tab", "Tab", "Tab", "Tab", "Tab", "Tab", "Tab"], "lost": [5], "traps": [[8, 13, 3]]}')
FOCUS = "(() => { const e = document.activeElement; return !e || e === document.body ? null : (e.getAttribute('aria-label') || e.innerText || (e.labels && e.labels[0] && e.labels[0].innerText) || e.tagName).trim(); })()"


@pytest.fixture(scope="module")
def walk():
    page_address = os.environ["PAGE"]
    if Path(page_address).exists():
        page_address = Path(page_address).resolve().as_uri()
    parts = urlparse(page_address)
    assert parts.scheme == "file" or parts.hostname in ("127.0.0.1", "localhost", "::1"), "Use a page on this computer"
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None)
        page = browser.new_page(viewport={"width": 720, "height": 560})
        page.goto(page_address)
        seen = [page.evaluate(FOCUS)]
        for key in DATA["keys"]:
            page.keyboard.press(key)
            page.wait_for_timeout(60)
            seen.append(page.evaluate(FOCUS))
        yield seen
        browser.close()


@pytest.mark.parametrize("step", DATA["lost"])
def test_focus_goes_somewhere_after_using_a_control(walk, step):
    assert walk[step] is not None, f"Nothing has the focus after step {step}"


@pytest.mark.parametrize("first,last,size", DATA["traps"])
def test_tab_gets_out(walk, first, last, size):
    assert len(set(walk[first:last + 1])) > size, f"Tab only ever reaches {sorted(set(map(str, walk[first:last + 1])))}"
