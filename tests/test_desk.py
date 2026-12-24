"""The workflow, evidence and comparison screens, through the same local API the pages use."""
import http.client
import json
import threading
import time

import pytest

from lanternkit.server import make_server


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("LANTERNKIT_STATE", str(tmp_path / "state"))
    server, token, _ = make_server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def ask(path, body=None, token=token, raw=False):
        link = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=120)
        link.request("GET" if body is None else "POST", path, None if body is None else body if raw else json.dumps(body), {"X-Lantern-Token": token})
        reply = link.getresponse()
        text = reply.read().decode("utf-8", "replace")
        return reply.status, json.loads(text) if reply.getheader("Content-Type", "").startswith("application/json") else text
    yield ask
    server.shutdown()
    server.server_close()


def settle(app, run):
    for _ in range(600):
        status, seen = app(f"/api/workflows/{run}")
        if not seen["busy"]:
            return seen
        time.sleep(0.2)
    raise AssertionError("the workflow never stopped")


def test_a_workflow_stops_for_a_person_and_exports_once(app):
    run = app("/api/workflows/new", {"recipe": "support"})[1]["id"]
    assert app(f"/api/workflows/{run}/approve", {})[0] == 400, "nothing to approve before it has run"
    assert app(f"/api/workflows/{run}/start", {"sample": True})[0] == 200
    seen = settle(app, run)
    assert seen["state"] == "waiting for a person" and seen["exported"] == []
    assert app(f"/flowfiles/{run}/export/draft.md")[0] == 404, "nothing is exported before approval"
    draft = next(f for s in seen["steps"] for f in s["files"] if f["name"] == "draft.md")
    assert "T-190" in draft["text"]
    assert app(f"/api/workflows/{run}/approve", {}, token="wrong")[0] == 403
    assert app(f"/api/workflows/{run}/approve", {})[0] == 200
    seen = settle(app, run)
    assert seen["state"] == "finished" and seen["exported"] == ["draft.md", "incident.md", "suggested-fixes.md"]
    assert seen["steps"][4]["by"] == "a person in the web app"
    status, text = app(f"/flowfiles/{run}/export/draft.md")
    assert status == 200 and "T-190" in text
    assert app(f"/api/workflows/{run}/approve", {})[0] == 400, "a second yes does nothing"
    assert app(f"/flowfiles/{run}/flow.json")[0] == 404 and app(f"/flowfiles/{run}/steps/../flow.json")[0] == 404


def test_a_workflow_with_a_missing_input_says_which(app):
    run = app("/api/workflows/new", {"recipe": "support"})[1]["id"]
    assert app(f"/api/workflows/{run}/upload?key=ticket&name=t.txt", b"The printer is on fire.", raw=True)[0] == 200
    assert app(f"/api/workflows/{run}/upload?key=nonsense&name=t.txt", b"x", raw=True)[0] == 400
    assert app(f"/api/workflows/{run}/upload?key=ticket&name=..", b"x", raw=True)[0] == 400
    app(f"/api/workflows/{run}/start", {"sample": False})
    seen = settle(app, run)
    assert "solved" in seen["error"] and "logs" in seen["error"]
    assert app("/api/workflows/new", {"recipe": "nope"})[0] == 400


def test_evidence_cites_a_line_declines_and_forgets_a_removed_file(app):
    assert app("/api/evidence")[1]["files"] == []
    assert app("/api/evidence")[1]["files"] == [], "an empty index can be opened twice"
    loaded = app("/api/evidence/sample", {})[1]
    assert "equipment.md" in loaded["files"] and loaded["last"]["added"] == 5
    found = app("/api/evidence/search", {"question": "How often do I get a new laptop?"})[1]
    assert found["answered"] and found["results"][0]["citation"] == "equipment.md, line 5" and "path" not in found["results"][0]
    assert not app("/api/evidence/search", {"question": "What is the capital of Mongolia?"})[1]["answered"]
    gone = app("/api/evidence/remove", {"name": "equipment.md"})[1]
    assert gone["last"]["removed"] == 1 and "equipment.md" not in gone["files"]
    again = app("/api/evidence/search", {"question": "How often do I get a new laptop?"})[1]
    assert all(r["file"] != "equipment.md" for r in again["results"])
    added = app("/api/evidence/add?name=parking.md", b"# Parking\n\nThe car park barrier code changes on the first Monday of each month.\n", raw=True)[1]
    assert "parking.md" in added["files"]
    assert app("/api/evidence/search", {"question": "When does the car park code change?"})[1]["results"][0]["citation"] == "parking.md, line 3"
    assert app("/api/evidence/add?name=run.exe", b"x", raw=True)[0] == 400
    assert app("/api/evidence/remove", {"name": "../index/index.json"})[0] == 400


def test_comparison_scores_recorded_answers_and_says_no_model_ran(app):
    got = app("/api/compare/sample", {})[1]
    assert "No model was called" in got["source"] and len(got["table"]) == 4
    small = next(t for t in got["table"] if t["model"] == "ollama:pretend-small" and t["prompt"] == "v2")
    assert small["right"] == 7 and small["estimated_cost"].startswith("No API charge")
    assert len(got["changes"]) == 4
    status, text = app(f"/compared/{got['id']}/summary.csv")
    assert status == 200 and "pretend-large" in text
    mine = b"model,prompt,input,expected,output,seconds\nopenai:x,v1,2+2,4,It is 4,1.5\nopenai:x,v1,3+3,6,Seven,2.5\n"
    own = app("/api/compare/recorded", mine, raw=True)[1]
    assert own["table"][0]["right"] == 1 and own["table"][0]["estimated_cost"] == "Unknown: no prices entered"
    assert app("/api/compare/recorded", b"a,b\n1,2\n", raw=True)[0] == 400
