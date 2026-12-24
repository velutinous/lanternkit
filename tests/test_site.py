"""The public gallery in docs/: current, complete, labelled as recorded, and usable on a phone."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from lanternkit import registry

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"


def test_site_is_current_and_every_tool_has_a_labelled_page():
    done = subprocess.run([sys.executable, str(ROOT / "scripts" / "site.py"), "--check"], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    front = (DOCS / "index.html").read_text("utf-8")
    assert "Recorded results." in front and (DOCS / ".nojekyll").exists()
    for slug in registry.slugs():
        assert f'href="demo/{slug}/"' in front
        page = (DOCS / "demo" / slug / "index.html").read_text("utf-8")
        assert "Recorded results." in page and f"lanternkit {slug} demo" in page
        for link in re.findall(r'(?:href|src)="([^"#]+)"', page):
            if not link.startswith(("http", "data:")):
                assert (DOCS / "demo" / slug / link).exists(), f"{slug}: {link}"


def test_site_has_no_absolute_links_scripts_from_elsewhere_or_key_shapes():
    for path in [DOCS / "index.html", *DOCS.glob("demo/*/index.html")]:
        text = path.read_text("utf-8")
        assert not re.search(r'(?:href|src)="/', text), path
        assert not re.search(r"<script[^>]+src=|sk-[A-Za-z0-9]{20}|AIza[0-9A-Za-z_-]{30}", text), path


def test_site_works_at_phone_width():
    sync_api = pytest.importorskip("playwright.sync_api")
    path = "/opt/pw-browsers/chromium"
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=path if os.path.exists(path) else None)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        away, errors = [], []
        page.on("request", lambda r: away.append(r.url) if not r.url.startswith(("file:", "data:")) else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto((DOCS / "index.html").as_uri())
        assert page.locator(".tools li:visible").count() == 20
        page.get_by_label("Search the tools").fill("spreadsheet")
        assert page.locator(".tools li:visible h2").all_inner_texts() == ["GridStitch"]
        page.get_by_label("Search the tools").fill("zzzz")
        assert "No tool matches" in page.inner_text("#count")
        assert page.evaluate("document.documentElement.scrollWidth") <= 390
        for slug in registry.slugs():
            page.goto((DOCS / "demo" / slug / "index.html").as_uri())
            page.wait_for_selector("iframe")
            assert page.evaluate("document.documentElement.scrollWidth") <= 390, slug
        assert not away and not errors
        browser.close()
