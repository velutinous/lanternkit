"""Connection checks and model calls. Keys are made up, hosted replies are mocked, and local servers are stand-ins on this computer.

The first group is adapted from LanternCheck's own tests. Nothing here contacts a provider or measures a real model.
"""
import json
import os
import ssl
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock, patch

import httpx2
import pytest

from lanternkit import cli
from lanternkit.ai import check, explain, keys, profile, providers
from lanternkit.core.tool import Ctx, UserError
from lanternkit.service import Service

SENTINEL = "TEST_VALUE_DO_NOT_PRINT_327"
ROWS = {"models": [{"name": "sample:1", "digest": "12345"}]}


@pytest.fixture(autouse=True)
def clean(tmp_path, monkeypatch):
    monkeypatch.setenv("LANTERNKIT_STATE", str(tmp_path / "state"))
    monkeypatch.setattr(keys, "_store", lambda: None)
    for name in keys.VARIABLES.values():
        monkeypatch.setenv(name, SENTINEL)


@pytest.fixture
def run(capsys):
    def go(*args):
        code = cli.main(["connections", "--json", *args])
        shown = capsys.readouterr()
        assert SENTINEL not in shown.out + shown.err
        return code, shown.out, shown.err
    return go


def connection(status=200, data=None):
    client = MagicMock()
    reply = client.getresponse.return_value
    reply.status = status
    reply.read.return_value = json.dumps(data if data is not None else {"data": [{"id": "sample"}]}).encode()
    return client


def https(client):
    return patch.object(check.http, "HTTPSConnection", return_value=client)


# --- adapted from LanternCheck ---------------------------------------------------------------
def test_status_makes_no_request_and_calls_nothing_verified(run):
    with patch("socket.socket", side_effect=AssertionError("no socket expected")):
        code, out, _ = run()
    report = json.loads(out)
    assert code == 0 and report["network"] == "no requests"
    assert all(k["found"] == "environment" and k["verified"] is False for k in report["keys"].values())


def test_missing_and_malformed_keys_send_nothing(run, monkeypatch):
    with https(connection()) as opened:
        for bad in ("", "abc\nfoo", "has space", "x" * 5000, "clé"):
            monkeypatch.setenv("OPENAI_API_KEY", bad)
            assert run("check", "openai")[0] == 2
        opened.assert_not_called()


def test_hidden_prompt_needs_a_terminal_and_saves_nothing(run, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY")
    with https(connection()) as opened, patch("sys.stdin.isatty", return_value=False):
        assert run("check", "openai", "--prompt-key")[0] == 2
        opened.assert_not_called()
    with https(connection()), patch("sys.stdin.isatty", return_value=True), patch.object(keys.getpass, "getpass", return_value=SENTINEL):
        assert run("check", "openai", "--prompt-key")[0] == 0
    assert "OPENAI_API_KEY" not in os.environ and keys.where("openai") == "not set"


def test_a_key_typed_as_an_option_is_not_repeated(capsys):
    for args in (["connections", "check", "openai", SENTINEL], ["connections", SENTINEL], ["connections", "check", SENTINEL]):
        with pytest.raises(SystemExit):
            cli.main(args)
        shown = capsys.readouterr()
        assert SENTINEL not in shown.out + shown.err


@pytest.mark.parametrize("name,host,path", [("openai", "api.openai.com", "/v1/models"), ("anthropic", "api.anthropic.com", "/v1/models"),
                                            ("gemini", "generativelanguage.googleapis.com", "/v1beta/models")])
def test_catalogue_contracts(run, name, host, path):
    client = connection(data={"models": [{"name": "models/example"}]} if name == "gemini" else None)
    with https(client) as opened:
        code, out, _ = run("check", name)
    report = json.loads(out)
    assert code == 0 and report["status"] == "key accepted" and report["inference"] == "not tested"
    assert opened.call_args.args[0] == host and opened.call_args.kwargs["context"].check_hostname
    assert client.request.call_args.args == ("GET", path) and client.request.call_args.kwargs["body"] is None
    sent = client.request.call_args.kwargs["headers"]
    if name == "gemini":
        assert sent["x-goog-api-key"] == SENTINEL and "Authorization" not in sent
    else:
        assert sent["Authorization"] == f"Bearer {SENTINEL}"
    assert ("anthropic-version" in sent) == (name == "anthropic")
    client.close.assert_called_once()


@pytest.mark.parametrize("status", [301, 302, 307, 400, 401, 403, 404, 429, 500])
def test_errors_are_plain_not_retried_and_redirects_refused(run, status):
    client = connection(status, {"error": SENTINEL})
    with https(client):
        code, _, err = run("check", "anthropic")
    assert code == 2 and str(status) in err
    client.request.assert_called_once()
    client.getresponse.return_value.read.assert_not_called()


def test_timeouts_and_tls_errors_do_not_leak(run):
    for error in (TimeoutError(SENTINEL), ssl.SSLError(SENTINEL), OSError(SENTINEL)):
        client = connection()
        client.request.side_effect = error
        with https(client):
            assert run("check", "gemini")[0] == 2
        client.close.assert_called_once()


def test_malformed_replies(run):
    for value in (b"{}", b"[]", b"X" * (check.LIMIT + 1), b"invalid", b'{"data":[42]}', b'{"data":[{"id":""}]}'):
        client = connection()
        client.getresponse.return_value.read.return_value = value
        with https(client):
            assert run("check", "openai")[0] == 2


def test_local_servers_never_get_a_key(run):
    for service in check.LOCAL:
        client = connection(data=ROWS if service == "ollama" else {"data": [{"id": "model"}]})
        with patch.object(check.http, "HTTPConnection", return_value=client) as opened:
            assert run("check", service)[0] == 0
        assert opened.call_args.args[0] == "127.0.0.1"
        assert SENTINEL not in str(client.request.call_args) and "Authorization" not in client.request.call_args.kwargs["headers"]


def test_probe_needs_confirmation_and_an_installed_local_model(run):
    with patch.object(check, "inventory") as inventory:
        assert run("probe", "ollama", "sample:1")[0] == 2
        inventory.assert_not_called()
    for name, row in (("sample:1", {}), ("remote-cloud", {"digest": "x"}), ("sample:1", {"digest": "t", "remote_host": "example.com"})):
        with patch.object(check, "inventory", return_value={name: row}), patch.object(check, "ask") as ask:
            assert run("probe", "ollama", name, "--confirm-local")[0] == 2
            ask.assert_not_called()


def test_invented_repeated_or_extra_answers_are_invalid():
    for answer in ({"ids": ["X"]}, {"ids": ["A", "A"]}, {"ids": ["A"], "comment": "bad"}, {"ids": "A"}, {"ids": [{}]}):
        with patch.object(check, "loopback", return_value={"done": True, "message": {"content": json.dumps(answer)}}), pytest.raises(check.BadAnswer):
            check.ask("ollama", "sample:1", "question", {"A": "observation"})


def test_wrong_answers_exit_one(run):
    with patch.object(check, "inventory", return_value={"sample:1": {"digest": "demo"}}), patch.object(check, "ask", return_value=[]):
        code, out, _ = run("probe", "ollama", "sample:1", "--confirm-local")
    assert code == 1 and json.loads(out)["passed"] == 1


# --- a stand-in local server ------------------------------------------------------------------
@pytest.fixture
def stand_in(monkeypatch):
    """Answers like Ollama. `reply` decides what the “model” says; it is a script, not a model."""
    seen, box = [], {"reply": None}

    class Server(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send(self, value):
            body = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            seen.append((self.path, dict(self.headers), None))
            self.send(ROWS)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, dict(self.headers), body))
            self.send({"model": "sample:1", "message": {"content": json.dumps(box["reply"](body))}, "done": True, "prompt_eval_count": 10, "eval_count": 5})

    server = HTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setitem(check.LOCAL, "ollama", (server.server_port, "/api/tags", "models", "name"))
    yield seen, box
    server.shutdown()
    server.server_close()


def test_probe_end_to_end_over_loopback_marks_inference(run, stand_in):
    seen, box = stand_in
    answers = {question: expected for _, question, _, expected in check.CASES}
    box["reply"] = lambda body: {"ids": answers[json.loads(body["messages"][1]["content"])["question"]]}
    assert run("use", "ollama", "sample:1")[0] == 0
    assert profile.load()["level"] == "found" and profile.load()["inference"] is None
    code, out, _ = run("probe", "ollama", "sample:1", "--confirm-local")
    assert code == 0 and json.loads(out)["passed"] == 5 and profile.load()["level"] == "inference verified"
    assert SENTINEL not in str(seen)


def test_explanation_from_a_connected_model_is_checked_and_labelled(run, stand_in):
    seen, box = stand_in
    run("use", "ollama", "sample:1")
    service = Service()
    first = service.call("outageloom_sample", {})
    event = first["result"]["ideas"][0]["event"]
    box["reply"] = lambda body: {"claims": [{"kind": "cause", "text": "The db pool was cut from 40 to 4.", "event_ids": [event]}], "unknowns": []}
    kept = service.call("outageloom_explain", {"run_id": first["run_id"]})["result"]["explanation"]
    assert kept["origin"]["kind"] == "inference" and kept["origin"]["model"] == "sample:1" and kept["claims"][0]["status"] == "not verified"
    asked = seen[-1][2]
    assert event in json.dumps(asked["format"]) and "EV-000000000000" not in json.dumps(asked)
    box["reply"] = lambda body: {"claims": [{"kind": "cause", "text": "Invented.", "event_ids": ["EV-000000000000"]}], "unknowns": []}
    with pytest.raises(UserError, match="aren't in this run"):
        service.call("outageloom_explain", {"run_id": first["run_id"]})
    box["reply"] = lambda body: {"answer": "no shape"}
    with pytest.raises(UserError, match="shape"):
        service.call("outageloom_explain", {"run_id": first["run_id"]})


def test_an_ai_client_cannot_start_a_paid_model():
    profile.state.save(profile.state.home() / "connection.json", {"provider": "openai", "model": "m", "place": "cloud", "limits": profile.DEFAULT_LIMITS})
    service = Service()
    first = service.call("outageloom_sample", {})
    with pytest.raises(UserError, match="hosted"):
        service.call("outageloom_explain", {"run_id": first["run_id"]})


# --- hosted providers through their own libraries, with mocked transport -----------------------
SCHEMA = {"type": "object", "properties": {"ids": {"type": "array", "items": {"type": "string"}, "maxItems": 3}}, "required": ["ids"], "additionalProperties": False}
GOOD = {
    "openai": {"id": "r", "object": "response", "created_at": 0, "status": "completed", "model": "model-a-2026", "parallel_tool_calls": False, "tool_choice": "auto", "tools": [],
               "output": [{"type": "message", "id": "m", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": '{"ids":[]}', "annotations": []}]}],
               "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15, "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}}},
    "anthropic": {"id": "m", "type": "message", "role": "assistant", "model": "model-a-2026", "stop_reason": "end_turn", "stop_sequence": None, "content": [{"type": "text", "text": '{"ids":[]}'}],
                  "usage": {"input_tokens": 10, "output_tokens": 5}},
    "gemini": {"candidates": [{"content": {"role": "model", "parts": [{"text": '{"ids":[]}'}]}, "finishReason": "STOP"}], "modelVersion": "model-a-2026",
               "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5, "totalTokenCount": 15}},
}
HOSTS = {"openai": ("api.openai.com", "/v1/responses"), "anthropic": ("api.anthropic.com", "/v1/messages"), "gemini": ("generativelanguage.googleapis.com", "/v1/models/model-a:generateContent")}


def mocked(monkeypatch, answer):
    seen = []

    def handle(request):
        seen.append(request)
        got = answer(request)
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr(providers, "_http", lambda seconds: httpx2.Client(transport=httpx2.MockTransport(handle), follow_redirects=False, timeout=seconds))
    return seen


def meter(**given):
    return providers.Meter(**{"spend": 1.0, "price_in": 1.0, "price_out": 5.0, "max_output": 500, **given})


@pytest.mark.parametrize("provider", GOOD)
def test_hosted_contract_goes_to_the_fixed_host_with_structured_output(monkeypatch, provider):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://evil.example/v1")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://evil.example")
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "http://evil.example")
    monkeypatch.setenv("GOOGLE_API_KEY", "a-different-key")
    seen = mocked(monkeypatch, lambda request: httpx2.Response(200, json=GOOD[provider]))
    limits = meter()
    reply = providers.generate(provider, "model-a", "system words", "user words", SCHEMA, limits)
    assert reply == providers.Reply('{"ids":[]}', provider, "model-a-2026", "cloud", 10, 5)
    assert limits.spent == pytest.approx((10 * 1 + 5 * 5) / 1e6)
    assert len(seen) == 1 and seen[0].url.scheme == "https" and (seen[0].url.host, seen[0].url.path) == HOSTS[provider]
    assert SENTINEL not in str(seen[0].url)
    secrets = [v for k, v in seen[0].headers.items() if SENTINEL in v]
    assert len(secrets) == 1 and "a-different-key" not in str(seen[0].headers)
    body = seen[0].content.decode()
    assert "user words" in body and "additionalProperties" in body and "maxItems" not in body and SENTINEL not in body
    if provider == "openai":
        assert json.loads(body)["store"] is False
    if provider == "anthropic":
        assert "fallbacks" not in body


@pytest.mark.parametrize("provider", GOOD)
@pytest.mark.parametrize("status", [302, 400, 401, 403, 404, 429, 500])
def test_hosted_errors_are_sent_once_and_hide_everything(monkeypatch, provider, status):
    seen = mocked(monkeypatch, lambda request: httpx2.Response(status, json={"error": {"message": SENTINEL, "code": status}}, headers={"location": "https://evil.example/"}))
    with pytest.raises(UserError) as caught:
        providers.generate(provider, "model-a", "s", "u", SCHEMA, meter())
    assert len(seen) == 1 and SENTINEL not in str(caught.value) and "evil" not in str(caught.value)
    assert caught.value.__suppress_context__
    if status != 302:
        assert str(status) in str(caught.value)


@pytest.mark.parametrize("provider", GOOD)
def test_hosted_timeouts_are_sent_once(monkeypatch, provider):
    seen = mocked(monkeypatch, lambda request: httpx2.ReadTimeout(SENTINEL, request=request))
    with pytest.raises(UserError) as caught:
        providers.generate(provider, "model-a", "s", "u", SCHEMA, meter())
    assert len(seen) == 1 and SENTINEL not in str(caught.value)


@pytest.mark.parametrize("provider,change", [("openai", {"status": "incomplete"}), ("anthropic", {"stop_reason": "max_tokens"}), ("anthropic", {"stop_reason": "refusal"}),
                                             ("anthropic", {"stop_reason": "schema_enforcement_failed"}), ("gemini", {"candidates": [{"finishReason": "SAFETY"}]})])
def test_unfinished_or_refused_answers_are_not_used(monkeypatch, provider, change):
    mocked(monkeypatch, lambda request: httpx2.Response(200, json={**GOOD[provider], **change}))
    with pytest.raises(check.BadAnswer):
        providers.generate(provider, "model-a", "s", "u", SCHEMA, meter())


def test_limits_stop_requests_before_they_are_sent(monkeypatch):
    seen = mocked(monkeypatch, lambda request: httpx2.Response(500, json={}))
    ask = lambda limits: providers.generate("openai", "model-a", "s", "u", SCHEMA, limits)
    with pytest.raises(UserError, match="Paid requests are off"):
        ask(profile.meter({"limits": profile.DEFAULT_LIMITS}))
    with pytest.raises(UserError, match="won't guess"):
        ask(meter(price_in=None))
    with pytest.raises(UserError, match="Nothing was sent"):
        ask(meter(spend=0.0001))
    assert seen == []
    once = meter()
    with pytest.raises(UserError, match="500"):
        ask(once)
    assert once.spent > 0  # a failed request may still be charged, so it counts
    with pytest.raises(UserError, match="retries included"):
        ask(once)
    assert len(seen) == 1


def test_offline_mode_refuses_hosted_models(monkeypatch):
    seen = mocked(monkeypatch, lambda request: httpx2.Response(200, json=GOOD["openai"]))
    monkeypatch.setattr(providers.offline, "active", lambda: True)
    with pytest.raises(UserError, match="offline"):
        providers.generate("openai", "model-a", "s", "u", SCHEMA, meter())
    assert seen == []


# --- keys -------------------------------------------------------------------------------------
class Store:
    def __init__(self):
        self.held = {}

    def get_password(self, service, name):
        return self.held.get(name)

    def set_password(self, service, name, value):
        self.held[name] = value

    def delete_password(self, service, name):
        del self.held[name]


def test_saving_replacing_and_removing_a_key(run, monkeypatch, tmp_path):
    store = Store()
    monkeypatch.setattr(keys, "_store", lambda: store)
    monkeypatch.delenv("OPENAI_API_KEY")
    with patch("sys.stdin.isatty", return_value=True), patch.object(keys.getpass, "getpass", return_value=SENTINEL):
        assert run("key", "set", "openai")[0] == 0
    assert keys.where("openai") == "system store" and keys.get("openai") == SENTINEL
    code, out, _ = run("key", "remove", "openai")
    assert code == 0 and "revoke" in out and keys.where("openai") == "not set"


def test_no_trusted_store_means_nothing_is_saved():
    with pytest.raises(UserError, match="nothing was saved"):
        keys.save("openai", SENTINEL)


def test_the_key_never_reaches_a_file_log_report_or_export(monkeypatch, tmp_path, capsys):
    mocked(monkeypatch, lambda request: httpx2.Response(401, json={"error": {"message": f"bad key {SENTINEL}"}}))
    service = Service()
    first = service.call("outageloom_sample", {})
    record = {"provider": "openai", "model": "model-a", "place": "cloud", "level": "key accepted", "limits": {**profile.DEFAULT_LIMITS, "spend": 1.0, "price_in": 1.0, "price_out": 1.0}}
    profile.state.save(profile.state.home() / "connection.json", record)
    assert cli.main(["explain", first["run_id"]]) == 2
    with pytest.raises(UserError):
        explain.explain(cli.registry.get("outageloom"), service.runs.path(first["run_id"]) / "out", record, Ctx())
    shown = capsys.readouterr()
    assert SENTINEL not in shown.out + shown.err
    for path in tmp_path.rglob("*"):
        assert not path.is_file() or SENTINEL.encode() not in path.read_bytes(), path
