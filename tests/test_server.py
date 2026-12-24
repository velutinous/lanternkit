"""The AI connections and Requests screens, over the same HTTP calls the pages make."""
import http.client
import json
import threading

import pytest

from lanternkit.ai import keys
from lanternkit.core.workspace import Workspace
from lanternkit.server import make_server
from lanternkit.service import Service

SENTINEL = "TEST_VALUE_DO_NOT_PRINT_731"


class Store(dict):
    def __bool__(self):
        return True

    def get_password(self, _, name):
        return self.get(name)

    def set_password(self, _, name, value):
        self[name] = value

    def delete_password(self, _, name):
        del self[name]


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("LANTERNKIT_STATE", str(tmp_path / "state"))
    for name in keys.VARIABLES.values():
        monkeypatch.delenv(name, raising=False)
    server, token, _ = make_server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def ask(path, body=None, token=token):
        link = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=90)
        link.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), {"X-Lantern-Token": token})
        reply = link.getresponse()
        return reply.status, reply.read().decode()
    yield ask
    server.shutdown()
    server.server_close()


def test_a_typed_key_goes_to_the_store_and_never_comes_back(app, tmp_path, monkeypatch):
    store = Store()
    monkeypatch.setattr(keys, "_store", lambda: store)
    status, text = app("/api/connections/key", {"provider": "openai", "key": SENTINEL})
    assert status == 200 and store == {"openai": SENTINEL} and SENTINEL not in text
    assert json.loads(text)["keys"]["openai"]["found"] == "system store"
    assert SENTINEL not in app("/api/connections")[1]
    status, text = app("/api/connections/key", {"provider": "openai", "key": SENTINEL + " x"})
    assert status == 400 and SENTINEL not in text
    assert not any(SENTINEL.encode() in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    assert app("/api/connections/remove", {"provider": "openai"})[0] == 200 and dict(store) == {}


def test_without_a_store_the_key_is_not_kept(app, monkeypatch):
    monkeypatch.setattr(keys, "_store", lambda: None)
    status, text = app("/api/connections/key", {"provider": "gemini", "key": SENTINEL})
    assert status == 400 and "GEMINI_API_KEY" in text and SENTINEL not in text


def test_hosted_models_are_never_asked_test_questions(app):
    status, text = app("/api/connections/probe", {"provider": "openai", "model": "any", "confirmed": True})
    assert status == 400 and "could charge" in text
    assert app("/api/connections/check", {"provider": "example.com"})[0] == 400


def test_screens_need_the_page_token(app):
    assert app("/api/connections", token="wrong")[0] == 403
    assert app("/api/requests/000000000000", {"yes": True}, token="wrong")[0] == 403


def test_a_person_answers_a_request_once(app, tmp_path):
    folder = tmp_path / "shared"
    folder.mkdir()
    service = Service(Workspace([folder]))
    run = service.call("outageloom_sample", {})
    for name in ("yes", "no"):
        service.call("lantern_request_export", {"run_id": run["run_id"], "files": ["incident.md"], "folder": f"shared/{name}"})
    waiting = json.loads(app("/api/requests")[1])["waiting"]
    assert len(waiting) == 2 and not list(folder.iterdir())
    for a in waiting:
        assert app(f"/api/requests/{a['id']}", {"yes": a["preview"]["to"].endswith("yes")})[0] == 200
    assert (folder / "yes" / "incident.md").exists() and not (folder / "no").exists()
    assert app(f"/api/requests/{waiting[0]['id']}", {"yes": True})[0] == 400
    assert not json.loads(app("/api/requests")[1])["waiting"]


def test_the_client_check_runs_a_real_sample(app, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", SENTINEL)
    status, text = app("/api/connections/mcp", {})
    found = json.loads(text)
    assert status == 200 and found["ok"] and [s["ok"] for s in found["steps"]] == [True] * 4
    assert "EV-" in found["steps"][3]["detail"] and SENTINEL not in text
