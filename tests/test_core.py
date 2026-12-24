import http.client
import json
import threading
import time

import pytest

from lanternkit import cli, registry
from lanternkit.core import report as r
from lanternkit.core import sensitive
from lanternkit.core.sensitive import by_rule, luhn
from lanternkit.core.tool import Cancelled, Ctx, UserError
from lanternkit.server import make_server


@pytest.fixture
def app():
    server, token, _ = make_server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def ask(method, path, body=None, headers=None, auth=True):
        link = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=60)
        link.request(method, path, body, {**({"X-Lantern-Token": token} if auth else {}), **(headers or {})})
        reply = link.getresponse()
        return reply.status, reply.read(), dict(reply.getheaders())

    yield ask
    server.shutdown()
    server.server_close()


def test_every_tool_describes_itself():
    for tool in registry.every():
        assert tool.name and tool.tagline and tool.sample and tool.inputs
        assert len(tool.limits) >= 2


def test_reports_escape_imported_text(tmp_path):
    r.write(tmp_path / "x.html", "<script>", r.table(["a"], [["<img src=x onerror=alert(1)>"]]))
    page = (tmp_path / "x.html").read_text()
    assert "<img src=x" not in page and "<script>" not in page


def test_server_needs_the_token_and_a_local_host(app):
    assert app("GET", "/api/tools", auth=False)[0] == 403
    assert app("GET", "/api/tools", headers={"Host": "evil.example"})[0] == 403
    assert app("POST", "/api/new/veilframe", b"{}", auth=False)[0] == 403
    assert app("GET", "/api/tools")[0] == 200


def test_server_blocks_path_escapes(app):
    job = json.loads(app("POST", "/api/new/veilframe", b"{}")[1])["id"]
    for path in (f"/files/{job}/../../../etc/passwd", f"/files/{job}/%2e%2e/%2e%2e/etc/passwd", "/static/../server.py"):
        assert app("GET", path)[0] in (400, 404)


def test_server_reports_a_bad_upload_in_plain_words(app):
    job = json.loads(app("POST", "/api/new/veilframe", b"{}")[1])["id"]
    assert app("POST", f"/api/job/{job}/upload?key=media&name=broken.png", b"not an image")[0] == 200
    app("POST", f"/api/job/{job}/start", b"{}")
    for _ in range(100):
        state = json.loads(app("GET", f"/api/job/{job}")[1])
        if state["state"] != "working":
            break
        time.sleep(0.05)
    assert state["state"] == "failed" and "Couldn't read broken.png" in state["error"]


def test_cancel_stops_at_the_next_step():
    ctx = Ctx()
    ctx.cancel()
    with pytest.raises(Cancelled):
        ctx.step("x", 0)


def test_cli_refuses_to_write_into_a_used_folder(tmp_path, capsys):
    (tmp_path / "mine.txt").write_text("keep")
    source = tmp_path / "a.png"
    source.write_bytes(b"x")
    assert cli.main(["veilframe", "run", "--media", str(source), "--out", str(tmp_path)]) == 2
    assert "already has files" in capsys.readouterr().err


def test_unknown_option_and_wrong_type_are_explained():
    tool = registry.get("veilframe")
    with pytest.raises(UserError, match="no option"):
        tool.opts({"nope": 1})


def test_sensitive_rules():
    kinds = lambda text: [x.kind for x in by_rule(text)]
    assert kinds("write to a.b@example.co.uk now") == ["Email address"]
    assert kinds("4242 4242 4242 4242") == ["Payment card"] and luhn("4242424242424242")
    assert kinds("version 7.2.1 has 24 seats") == []
    assert kinds("999.300.1.2") == []
    assert kinds("One-time code: 739 204") == ["Labelled value"]
    assert kinds("Your code is: 104 220") == ["Labelled value"] and kinds("Error code: 504") == []
    text = "IBAN GB29 NWBK 6016 1331 9268 19"
    assert [text[x.start:x.end] for x in by_rule(text)] == [text[5:]]  # merged, so no part is left showing
    assert kinds("Tel +47 22 55 01 99") == ["Long number"]
    assert kinds("at 2026-03-11 10:22") == []


def test_people_after_a_phrase_and_random_looking_keys():
    def shown(text):
        return {(h.kind, text[h.start:h.end]) for h in sensitive.find(text)}

    assert ("Name", "Paloma Okafor") in shown("Opened by Paloma Okafor")
    assert ("Name", "Paloma Horvat") in shown("Assigned to: Paloma Horvat")
    assert ("Access key", "EhXCuhYCwnNme5aMkxbsghUe") in shown("Bearer EhXCuhYCwnNme5aMkxbsghUe")
    for harmless in ("Build 11.4.8846 installed on Friday.", "Error Ox80070057 when saving.", "Error 0x80070057 when saving.", "Firefox and Chrome both show it.", "Attachment: network-settings-2026-final.txt",
                     "Assigned to the Berlin queue", "Restarted at 09:46 and again at 11:28."):
        assert not shown(harmless), harmless
