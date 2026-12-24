"""Total: 14.00 after choosing “Add to basket”

Written by ReproCut from a recording. Read it before you run it. It only opens pages on this computer:

    pip install pytest playwright && playwright install chromium
    REPRO_URL=http://localhost:3000/ pytest test_repro.py
"""
import os
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

EXPECTED = "Total: 32.00"  # what should be on the page at the end


def is_local(url):
    return urlsplit(url).scheme in ("file", "data", "blob", "about") or urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1")


def test_repro():
    url = os.environ.get("REPRO_URL", "")
    if not url:
        pytest.skip("Set REPRO_URL to a copy of the app on this computer")
    assert is_local(url), "This test refuses to run against a live service"
    if not EXPECTED:
        pytest.skip("Fill in EXPECTED with what should have happened")
    with sync_playwright() as p:
        page = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH")).new_page()
        page.set_default_timeout(5000)
        page.route("**/*", lambda route: route.continue_() if is_local(route.request.url) else route.abort())
        page.goto(url)
        page.get_by_label("Number of kits", exact=True).fill("3")
        page.get_by_label("Express delivery", exact=True).check()
        page.get_by_role("button", name="Add to basket", exact=True).click()
        expect(page.get_by_text(EXPECTED, exact=True)).to_be_visible()
