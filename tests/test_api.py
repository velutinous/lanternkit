import http.client
import json
import threading

import pytest

from lanternkit import api
from lanternkit.core import tokens
from lanternkit.core.tool import UserError


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("LANTERNKIT_STATE", str(tmp_path / "state"))
    http_server, _ = api.make_api(0, [])
    threading.Thread(target=http_server.serve_forever, daemon=True).start()
    yield http_server.server_port
    http_server.shutdown()
    http_server.server_close()


def ask(port, path, token=None, body=None, **headers):
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    sent = {**({"Authorization": f"Bearer {token}"} if token else {}), **{k.replace("_", "-"): v for k, v in headers.items()}}
    link.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), sent)
    reply = link.getresponse()
    return reply.status, json.loads(reply.read())


def test_outage_over_http_matches_the_other_routes(server):
    token, _ = tokens.create("test", ["read", "run"], [], 1)
    status, run = ask(server, "/v1/operations/outageloom_sample", token, {})
    assert status == 200 and "CHG-2041" in run["headline"]
    status, page = ask(server, "/v1/operations/lantern_read_export", token, {"run_id": run["run_id"], "name": "incident.md"})
    assert status == 200 and run["result"]["ideas"][0]["event"] in page["text"]
    assert ask(server, "/v1/operations/outageloom_sample", token, {"x": 1})[0] == 400
    assert ask(server, "/v1/operations/nope", token, {})[0] == 404


def test_missing_wrong_expired_and_revoked_tokens(server):
    token, record = tokens.create("test", ["read"], [], 1)
    assert ask(server, "/v1/operations", token)[0] == 200
    for bad in (None, "x", token[:-1] + ("a" if token[-1] != "a" else "b"), f"lk_{record['id']}_"):
        assert ask(server, "/v1/operations", bad)[0] == 401
    old, _ = tokens.create("old", ["read"], [], 1e-9)
    assert ask(server, "/v1/operations", old)[0] == 401
    tokens.revoke(record["id"])
    status, said = ask(server, "/v1/operations", token)
    assert status == 401 and token not in str(said)


def test_scopes_and_tool_limits(server):
    read, _ = tokens.create("reader", ["read"], [], 1)
    grid, _ = tokens.create("grid", ["read", "run"], ["gridstitch"], 1)
    both, _ = tokens.create("all", ["read", "run"], [], 1)
    assert ask(server, "/v1/operations/outageloom_sample", read, {})[0] == 403
    assert ask(server, "/v1/operations/outageloom_sample", grid, {})[0] == 403
    assert ask(server, "/v1/operations/gridstitch_sample", grid, {})[0] == 200
    run = ask(server, "/v1/operations/outageloom_sample", both, {})[1]["run_id"]
    assert ask(server, "/v1/operations/lantern_run_status", grid, {"run_id": run})[0] == 403
    assert ask(server, "/v1/operations/lantern_request_export", both, {"run_id": run, "files": ["incident.md"], "folder": "x"})[0] == 403
    names = {o["name"] for o in ask(server, "/v1/operations", grid)[1]["operations"]}
    assert "gridstitch_run" in names and "outageloom_run" not in names


def test_web_pages_other_hosts_and_guessing_are_refused(server):
    token, _ = tokens.create("test", ["read"], [], 1)
    assert ask(server, "/v1/operations", token, Origin="https://evil.example")[0] == 403
    assert ask(server, "/v1/operations", token, Host="evil.example")[0] == 403
    codes = [ask(server, "/v1/operations", "guess")[0] for _ in range(22)]
    assert codes[0] == 401 and codes[-1] == 429


def test_only_a_verifier_is_stored(server, tmp_path):
    token, _ = tokens.create("test", ["read"], [], 1)
    assert token.split("_", 2)[2] not in (tmp_path / "state" / "tokens.json").read_text()
    with pytest.raises(UserError):
        tokens.create("too long", ["read"], [], 365)


def test_openapi_lists_every_operation_with_its_real_schema(server):
    token, _ = tokens.create("test", ["read"], [], 1)
    status, doc = ask(server, "/v1/openapi.json", token)
    assert status == 200 and doc["openapi"] == "3.1.0"
    ran = doc["paths"]["/v1/operations/outageloom_run"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    assert ran["required"] == ["files"] and ran["additionalProperties"] is False
