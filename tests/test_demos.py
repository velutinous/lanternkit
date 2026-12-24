"""Every demo in the gallery, through the same web server the pages use. New tools are picked up from the registry."""
import http.client
import json
import re
import threading
import time

import pytest

from lanternkit import registry
from lanternkit.server import make_server

CASES = [(t.slug, c) for t in registry.every() for c in t.cases]
# Shapes of real credentials. Made-up ones in the samples use none of these.
SECRETS = re.compile(rb"sk-ant-[\w-]{20}|sk-proj-[\w-]{20}|sk_live_\w{10}|AKIA[0-9A-Z]{16}|gh[pousr]_\w{30}|AIza[\w-]{30}|xox[bap]-\w{10}|-----BEGIN [A-Z ]*PRIVATE KEY")


@pytest.fixture(scope="module")
def web():
    server, token, _ = make_server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def ask(path, body=None):
        link = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=90)
        link.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), {"X-Lantern-Token": token})
        reply = link.getresponse()
        data = reply.read()
        return reply.status, data
    yield ask
    server.shutdown()
    server.server_close()


def prepare(web, slug, case):
    job = json.loads(web(f"/api/new/{slug}", {})[1])["id"]
    status, data = web(f"/api/job/{job}/case", {"case": case})
    assert status == 200, data
    return job, json.loads(data)["files"]


def run(web, job, options):
    assert web(f"/api/job/{job}/start", {"options": options})[0] == 200
    end = time.time() + 100
    while time.time() < end:
        now = json.loads(web(f"/api/job/{job}")[1])
        if now["state"] != "working":
            return now
        time.sleep(0.1)
    raise AssertionError("still working after 100 seconds")


def said(result):
    return "\n".join([result["headline"], *(f"{a}: {b}" for a, b in result["facts"]), *result["uncertain"]])


def test_all_twenty_are_listed_once(web):
    listed = json.loads(web("/api/planned")[1])
    assert len(listed) == len({t["slug"] for t in listed}) == 20
    assert [t["slug"] for t in listed if t["built"]] == registry.slugs()
    for t in listed:
        assert web(f"/t/{t['slug']}")[0] == 200


@pytest.mark.parametrize("slug", registry.slugs())
def test_each_tool_has_what_a_demo_needs(slug):
    tool = registry.get(slug)
    assert [c.key for c in tool.cases[:2]] == ["sample", "tricky"]
    assert tool.edit or len(tool.cases) >= 3, "needs an editable example or a third set of files"


@pytest.mark.parametrize("slug,case", CASES, ids=[f"{s}-{c.key}" for s, c in CASES])
def test_example_runs_and_exports(web, slug, case):
    job, files = prepare(web, slug, case.key)
    assert files
    for f in files:
        status, data = web(f"/inputs/{job}/{f['key']}/{f['number']}")
        assert status == 200 and data and not SECRETS.search(data)
    tool = registry.get(slug)
    now = run(web, job, {**(tool.sample_options if case.key == "sample" else {}), **case.options})
    if case.stops:
        assert now["state"] == "failed" and re.search(case.expect, now["error"], re.M), now
        assert "went wrong inside" not in now["error"]
        return
    assert now["state"] == "done", now["error"]
    result = now["result"]
    assert re.search(case.expect, said(result), re.M), said(result)
    assert result["files"]
    for name in {*result["files"], result["view"]}:
        status, data = web(f"/files/{job}/{name}?download")
        assert status == 200 and data and not SECRETS.search(data), name
    page = web(f"/files/{job}/{result['view']}")[1].decode()
    assert "<script" not in page.lower()
    for link in re.findall(r'(?:src|href)="(?!data:|#|https?:|mailto:)([^"]+)"', page):
        assert web(f"/files/{job}/{link.split('#')[0]}")[0] == 200, link


@pytest.mark.parametrize("slug", [t.slug for t in registry.every() if t.edit])
def test_a_changed_input_changes_the_answer(web, slug):
    tool = registry.get(slug)
    job, files = prepare(web, slug, "sample")
    target = next(f for f in files if f["key"] == tool.edit.input and f["number"] == tool.edit.number)
    assert tool.edit.find in target["text"]
    before = run(web, job, tool.sample_options)["result"]
    assert not re.search(tool.edit.expect, said(before), re.M), "the original already gives this answer"
    job, _ = prepare(web, slug, "sample")
    assert web(f"/api/job/{job}/text", {"key": target["key"], "number": target["number"], "text": target["text"].replace(tool.edit.find, tool.edit.replace, 1)})[0] == 200
    after = run(web, job, tool.sample_options)
    assert after["state"] == "done", after["error"]
    assert re.search(tool.edit.expect, said(after["result"]), re.M), said(after["result"])


def test_recorded_previews_are_real_files(web):
    for tool in json.loads(web("/api/tools")[1]):
        assert tool["recorded"], f"{tool['slug']}: run lanternkit gallery"
        for name in {*tool["recorded"]["files"], tool["recorded"]["view"]}:
            status, data = web(f"/samples/{tool['slug']}/{name}")
            assert status == 200 and not SECRETS.search(data)
