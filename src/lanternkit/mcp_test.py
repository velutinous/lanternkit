"""Check the route an AI client takes: start LanternKit's MCP server as a separate program, list its methods and run one real sample.

Needs no account, key or network connection, and asks no model anything.
"""
from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Callable
from typing import Any

import anyio
from mcp import Client, Implementation, StdioServerParameters

from . import registry


def check(say: Callable[[str], None] = lambda text: None) -> dict[str, Any]:
    """Each step reports what really happened. The first failure stops the rest."""
    steps: list[dict[str, Any]] = []

    def step(name: str, ok: bool, detail: str) -> bool:
        steps.append({"step": name, "ok": ok, "detail": detail})
        say(f"{'ok  ' if ok else 'FAIL'}  {name}: {detail}")
        return ok

    async def go(state: str) -> None:
        # Only what a program needs to start. Provider keys in this environment are not handed on.
        keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "TEMP", "TMPDIR", "LANG", "LANTERNKIT_HOME", "VIRTUAL_ENV")}
        server = StdioServerParameters(command=sys.executable, args=["-m", "lanternkit.cli", "mcp"], env={**keep, "LANTERNKIT_STATE": state})
        with anyio.fail_after(80):
            async with Client(server, client_info=Implementation(name="LanternKit's own test", version="1")) as client:
                if not step("Start and connect", True, f"{client.server_info.name} {client.server_info.version} answered over stdio"):
                    return
                names = {t.name for t in (await client.list_tools()).tools}
                missing = [s for s in registry.slugs() if f"{s}_sample" not in names]
                if not step("Find the methods", not missing, f"{len(names)} methods" + (f", but none for {', '.join(missing)}" if missing else "")):
                    return
                reply = await client.call_tool("outageloom_sample", {"wait_seconds": 50})
                run = reply.structured_content or {}
                done = not reply.is_error and run.get("state") == "done"
                if not step("Run a made-up outage", done, run.get("headline") or run.get("state") or "no result"):
                    return
                event = run["result"]["ideas"][0]["event"]
                report = await client.call_tool("lantern_read_export", {"run_id": run["run_id"], "name": "incident.md", "limit": 20000})
                step("Read the report", not report.is_error and event in report.structured_content["text"], f"it cites event {event}")

    with tempfile.TemporaryDirectory(prefix="lanternkit-test-", ignore_cleanup_errors=True) as state:
        try:
            anyio.run(go, state)
        except TimeoutError:
            step("Finish in time", False, "no answer within 80 seconds")
        except Exception as error:
            step("Start and connect" if not steps else "Stay connected", False, f"the server stopped ({type(error).__name__}). Run “lanternkit mcp” in a terminal to see why")
    return {"ok": len(steps) == 4 and all(s["ok"] for s in steps), "steps": steps,
            "note": "This tested LanternKit's side with its own client. It doesn't show that your AI client is set up. Ask that client to run the OutageLoom sample."}
