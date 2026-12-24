"""A real MCP client starting the real server as a separate process and talking to it over stdio."""
import json
import os
import shutil
import subprocess
import sys

import anyio
import pytest
from mcp import Client, StdioServerParameters

from lanternkit.core import offline
from lanternkit.core.tool import UserError
from lanternkit.core.workspace import Workspace
from lanternkit.service import Approvals, Runs, Service, bound
from lanternkit.tools import outageloom as o


@pytest.fixture(autouse=True)
def private_state(tmp_path, monkeypatch):
    monkeypatch.setenv("LANTERNKIT_STATE", str(tmp_path / "state"))


def talk(script, *folders, prefix=()):
    """Run `script(client)` against `lanternkit mcp`."""
    command = [*prefix, sys.executable, "-m", "lanternkit.cli", "mcp"]
    for folder in folders:
        command += ["--workspace", str(folder)]

    async def go():
        with anyio.fail_after(90):
            async with Client(StdioServerParameters(command=command[0], args=command[1:], env=dict(os.environ))) as client:
                return await script(client)

    return anyio.run(go)


def test_outage_through_mcp_with_cited_events_and_a_report(tmp_path):
    async def script(client):
        steps = []

        async def progress(done, total, message):
            steps.append(message)

        names = {t.name for t in (await client.list_tools()).tools}
        run = await client.call_tool("outageloom_sample", {}, progress_callback=progress)
        run = run.structured_content
        top = run["result"]["ideas"][0]
        cited = [top["event"], *[x["event"] for x in top["for"]]]
        looked = (await client.call_tool("outageloom_events", {"run_id": run["run_id"], "event_ids": cited})).structured_content
        report = (await client.call_tool("lantern_read_export", {"run_id": run["run_id"], "name": "incident.md"})).structured_content
        return names, run, top, looked["events"], report["text"], steps

    names, run, top, events, report, steps = talk(script)
    assert {"lantern_tools", "outageloom_sample", "outageloom_run", "outageloom_add_explanation", "gridstitch_sample"} <= names
    assert run["state"] == "done" and "CHG-2041" in run["headline"]
    assert "CHG-2041" in events[top["event"]]["text"] and events[top["event"]]["where"].startswith("changes.csv:")
    assert top["event"] in report and "report.html" in run["exports"]
    assert "Finished" in steps


def claim(run, **change):
    top = run["result"]["ideas"][0]
    return {"run_id": run["run_id"], "unknowns": ["Why nobody noticed the change"],
            "claims": [{"kind": "cause", "text": "The orders-api pool was cut from 40 to 4.", "event_ids": [top["event"]], **change}]}


def test_a_grounded_explanation_is_kept_and_a_fabricated_event_is_refused(tmp_path):
    async def script(client):
        run = (await client.call_tool("outageloom_sample", {})).structured_content
        page = {"run_id": run["run_id"], "name": "report.html", "limit": 20000}
        before = (await client.call_tool("lantern_read_export", page)).structured_content["text"]
        fake = await client.call_tool("outageloom_add_explanation", claim(run, event_ids=[run["result"]["ideas"][0]["event"], "EV-000000000000"]))
        after = (await client.call_tool("lantern_read_export", page)).structured_content["text"]
        good = await client.call_tool("outageloom_add_explanation", claim(run))
        wrong_number = await client.call_tool("outageloom_add_explanation", claim(run, text="The pool was cut from 90 to 4."))
        return before, fake, after, good, wrong_number

    before, fake, after, good, wrong_number = talk(script)
    assert fake.is_error and "EV-000000000000" in fake.content[0].text
    assert before == after  # nothing from the refused explanation was saved
    kept = good.structured_content["result"]["explanation"]
    assert not good.is_error and kept["claims"][0]["flags"] == []
    assert "90" in wrong_number.structured_content["result"]["explanation"]["claims"][0]["flags"][0]


def test_own_files_ids_are_stable_and_originals_untouched(tmp_path):
    shared = tmp_path / "incident"
    paths, truth = o.scenario(shared, 41, **o.HELD_OUT["expired certificate"])
    before = {p: p.read_bytes() for p in paths}

    async def script(client):
        listed = (await client.call_tool("lantern_files", {})).structured_content["files"]
        files = [f["path"] for f in listed if f["path"].endswith((".log", ".csv", ".md"))]
        return [(await client.call_tool("outageloom_run", {"files": files})).structured_content for _ in range(2)]

    first, second = talk(script, shared)
    assert first["result"]["ideas"][0]["cite"] == truth["cause"]
    assert [e["event"] for e in first["result"]["events"]] == [e["event"] for e in second["result"]["events"]]
    assert before == {p: p.read_bytes() for p in paths}


def test_export_waits_for_a_person_and_never_overwrites(tmp_path):
    shared = tmp_path / "work"
    shared.mkdir()

    async def script(client):
        run = (await client.call_tool("outageloom_sample", {})).structured_content
        ask = {"run_id": run["run_id"], "files": ["incident.md", "report.html"], "folder": "work/out"}
        one = (await client.call_tool("lantern_request_export", ask)).structured_content
        two = (await client.call_tool("lantern_request_export", ask)).structured_content
        names = {t.name for t in (await client.list_tools()).tools}
        return one, two, names

    one, two, names = talk(script, shared)
    assert one["state"] == "waiting" and one["request_id"] == two["request_id"]
    assert not (shared / "out").exists()
    assert not [n for n in names if "approve" in n or "answer" in n]
    approvals = Approvals(Runs())
    assert approvals.answer(one["request_id"], True)["state"] == "approved"
    assert "CHG-2041" in (shared / "out" / "incident.md").read_text()
    with pytest.raises(UserError, match="already approved"):
        approvals.answer(one["request_id"], True)
    again = approvals.ask("export", one["run_id"], {"files": ["incident.md"], "root": str(shared), "inside": ["out"]}, {}, "test")
    assert "overwritten" in approvals.answer(again["id"], True)["error"]


def test_a_result_that_changed_after_the_request_is_not_exported(tmp_path):
    service = Service(Workspace([tmp_path]))
    run = service.call("outageloom_sample", {})
    asked = service.call("lantern_request_export", {"run_id": run["run_id"], "files": ["incident.md"], "folder": f"{tmp_path.name}/out"})
    service.call("outageloom_add_explanation", claim(run))
    assert "changed after" in service.approvals.answer(asked["request_id"], True)["error"]
    assert not (tmp_path / "out").exists()


def test_approving_needs_a_terminal(tmp_path):
    service = Service(Workspace([tmp_path]))
    run = service.call("outageloom_sample", {})
    service.call("lantern_request_export", {"run_id": run["run_id"], "files": ["incident.md"], "folder": tmp_path.name})
    done = subprocess.run([sys.executable, "-m", "lanternkit.cli", "approvals"], input="1234\n", text=True, capture_output=True)
    assert done.returncode == 2 and "needs a person at a terminal" in done.stderr
    assert not (tmp_path / "incident.md").exists()


def test_paths_stay_inside_the_shared_folder(tmp_path):
    shared, secret = tmp_path / "shared", tmp_path / "secret.log"
    shared.mkdir()
    secret.write_text("2026-03-11T09:00:00Z ERROR private\n")
    (shared / "link.log").symlink_to(secret)
    (shared / "folder").symlink_to(tmp_path)
    (shared / ".env").write_text("KEY=1")
    service = Service(Workspace([shared]))
    for bad in ("shared/../secret.log", "shared/link.log", "shared/folder/secret.log", str(secret), "shared/.env", "other/x.log", "shared", "shared/missing.log"):
        with pytest.raises(UserError):
            service.call("outageloom_run", {"files": [bad]})
    assert service.call("lantern_files", {})["files"] == []
    with pytest.raises(UserError, match="link"):
        run = service.call("outageloom_sample", {})
        service.call("lantern_request_export", {"run_id": run["run_id"], "files": ["incident.md"], "folder": "shared/folder"})
    with pytest.raises(UserError, match="too broad"):
        Workspace([os.path.expanduser("~") and __import__("pathlib").Path.home()])


def test_bad_input_is_refused_before_anything_runs():
    service = Service()
    for name, given in (("outageloom_sample", {"surprise": 1}), ("outageloom_run", {}), ("lantern_run_status", {"run_id": "../../etc"}), ("rm", {})):
        with pytest.raises(UserError):
            service.call(name, given)
    assert not list(service.runs.root.iterdir())


def test_cancel_and_bounded_replies():
    service = Service()
    run = service.call("veilframe_sample", {"wait_seconds": 0})
    assert run["state"] == "working"
    stopped = service.call("lantern_run_cancel", {"run_id": run["run_id"]})
    assert service.call("lantern_run_status", {"run_id": stopped["run_id"], "wait_seconds": 50})["state"] == "cancelled"
    big = bound({"run_id": "x", "result": {"events": [{"text": "y" * 100}] * 5000}})
    assert len(json.dumps(big)) < 45_000 and "result.events" in big["left_out"]


OUTAGE = """
import json, sys
from lanternkit.core import offline
from lanternkit.service import Service
{setup}
run = Service().call("outageloom_sample", {{}})
print(json.dumps([run["state"], run["headline"]]))
"""


def test_offline_guard_refuses_other_computers_and_the_outage_still_runs():
    code = OUTAGE.format(setup="""
import socket, urllib.request
offline.enable()
for attempt in (lambda: socket.create_connection(("1.1.1.1", 443), 3), lambda: socket.getaddrinfo("example.com", 443), lambda: urllib.request.urlopen("http://192.0.2.1/", timeout=3)):
    try:
        attempt()
    except OSError as error:
        assert "offline" in str(error), error
    else:
        raise SystemExit("connected")
""")
    env = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    state, headline = json.loads(done.stdout)
    assert state == "done" and "CHG-2041" in headline
    assert not offline.active()  # only the child process was offline


def isolated():
    return shutil.which("unshare") and subprocess.run(["unshare", "-rn", "true"], capture_output=True).returncode == 0


@pytest.mark.skipif(not isolated(), reason="this system doesn't allow a network-free sandbox")
def test_outage_over_mcp_with_no_network_at_all():
    async def script(client):
        return (await client.call_tool("outageloom_sample", {})).structured_content

    proof = subprocess.run(["unshare", "-rn", sys.executable, "-c", "import socket; socket.create_connection(('1.1.1.1', 443), 3)"], capture_output=True, text=True)
    assert "unreachable" in proof.stderr
    run = talk(script, prefix=("unshare", "-rn"))
    assert run["state"] == "done" and "CHG-2041" in run["headline"]
