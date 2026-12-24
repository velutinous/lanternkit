"""Run a made-up outage through LanternKit's local API and print its report. Start the API first: lanternkit api"""
import json
import urllib.request
from pathlib import Path

HEADER = (Path.home() / ".lantern-header").read_text().strip().split(": ", 1)[1]


def call(operation: str, **given) -> dict:
    request = urllib.request.Request(f"http://127.0.0.1:8770/v1/operations/{operation}", json.dumps(given).encode(),
                                     {"Authorization": HEADER, "Content-Type": "application/json"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=90) as reply:
        return json.load(reply)


run = call("outageloom_sample", wait_seconds=50)
print(run["state"], run["headline"], sep="\n")
print(call("lantern_read_export", run_id=run["run_id"], name="incident.md")["text"])
