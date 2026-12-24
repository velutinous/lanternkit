"""The demo pages in a real browser at phone width: 390 px, as a visitor would use them."""
import os
import re
import threading

import pytest

from lanternkit import registry
from lanternkit.server import make_server

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def base():
    server, _, _ = make_server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def browser():
    path = "/opt/pw-browsers/chromium"
    with sync_api.sync_playwright() as p:
        yield p.chromium.launch(executable_path=path if os.path.exists(path) else None)


@pytest.fixture
def page(browser):
    page = browser.new_page(viewport={"width": 390, "height": 844})
    page.set_default_timeout(100_000)
    page.problems = []
    page.on("pageerror", lambda e: page.problems.append(str(e)))
    page.on("console", lambda m: page.problems.append(m.text) if m.type == "error" else None)
    page.on("request", lambda r: page.problems.append(f"left this computer: {r.url}") if not re.match(r"(http://127\.0\.0\.1:|data:|blob:)", r.url) else None)
    yield page
    assert not page.problems
    page.close()


def settle(target):
    """Chromium needs a moment after a scroll, or the click goes to the report frame that was there before."""
    target.scroll_into_view_if_needed()
    target.page.wait_for_timeout(250)
    return target


def fits(page):
    assert page.evaluate("document.documentElement.scrollWidth") <= 390


def test_gallery_search_and_planned_tools(base, page):
    page.goto(base)
    page.wait_for_selector(".tools li")
    assert page.locator(".tools li").count() == 20
    assert page.locator(".tools a").count() == len(registry.slugs())
    page.get_by_label("Search the tools").fill("spreadsheet")
    assert page.locator(".tools li:visible b").all_inner_texts() == ["GridStitch"]
    page.get_by_label("Search the tools").fill("zebra")
    assert "No tool matches" in page.inner_text("main")
    fits(page)


@pytest.mark.parametrize("slug", registry.slugs())
def test_demo_page(base, page, slug):
    """Opens by its own link, runs the tricky example, resets, then shows the sample's inputs again."""
    tool = registry.get(slug)
    page.goto(f"{base}/t/{slug}")
    demo = page.locator("#demo")
    demo.locator(".files > *").first.wait_for()
    fits(page)
    if tool.edit:
        demo.get_by_role("button", name="Make this change").click()
        assert tool.edit.replace in demo.locator("textarea").evaluate_all("(all) => all.map(a => a.value).join('\\n')")
    for case in (tool.cases[1], tool.cases[0] if tool.edit else tool.cases[-1]):
        settle(demo.get_by_label(case.title)).check()
        settle(demo.get_by_role("button", name="Run", exact=True).and_(page.locator(":enabled"))).click()
        if case.stops:
            page.locator("[role=alert] .error").wait_for()
        else:
            page.get_by_role("region", name="Your result").wait_for()
            assert page.locator("iframe[title^='Your result']").count() == 1
            page.wait_for_timeout(300)
        fits(page)
    settle(demo.get_by_role("button", name="Reset")).click()
    page.get_by_role("region", name="Your result").wait_for(state="detached")
    demo.get_by_label(tool.cases[0].title).check()
    demo.locator(".files > *").first.wait_for()


def test_keyboard_reaches_run(base, page):
    page.goto(f"{base}/t/gridstitch")
    page.locator("#demo .files > *").first.wait_for()
    page.get_by_label("Laptop inventory and warranty export").focus()
    for _ in range(12):
        page.keyboard.press("Tab")
        if page.evaluate("document.activeElement.textContent") == "Run":
            break
    page.keyboard.press("Enter")
    page.get_by_role("region", name="Your result").wait_for()
    with page.expect_download() as got:
        page.get_by_role("region", name="Your result").get_by_role("link", name="joined.csv").click()
    assert got.value.suggested_filename == "joined.csv"
