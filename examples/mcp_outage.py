"""A complete MCP client: start LanternKit, analyse a made-up outage, add a cited explanation and read the report.

    python examples/mcp_outage.py

No account, key or network connection is used. The explanation is written by this script, not by a model.
"""
import sys

import anyio
from mcp import Client, StdioServerParameters


async def main() -> None:
    server = StdioServerParameters(command=sys.executable, args=["-m", "lanternkit.cli", "mcp"])
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
        print(f"Connected to {client.server_info.name} {client.server_info.version}, {len(tools)} tools\n")

        run = (await client.call_tool("outageloom_sample", {"wait_seconds": 50})).structured_content
        top = run["result"]["ideas"][0]
        print(f"outageloom_sample: {run['state']} in {run['seconds']} s\n{run['headline']}\n  cites {top['event']} ({top['cite']})")
        for side in ("for", "against"):
            for reason in top[side]:
                print(f"  {side}: {reason['text']} [{reason['event']}, {reason['cite']}]")

        def explanation(event: str) -> dict:
            return {"run_id": run["run_id"], "unknowns": ["Whether anyone reviewed the change"],
                    "claims": [{"kind": "cause", "text": "The db pool was cut from 40 to 4.", "event_ids": [event]}]}

        fake = await client.call_tool("outageloom_add_explanation", explanation("EV-000000000000"))
        print(f"\nFabricated event, refused={fake.is_error}: {fake.content[0].text}")
        real = await client.call_tool("outageloom_add_explanation", explanation(top["event"]))
        print(f"Real event, refused={real.is_error}: {real.structured_content['result']['explanation']['claims'][0]}")

        report = (await client.call_tool("lantern_read_export", {"run_id": run["run_id"], "name": "incident.md", "limit": 20000})).structured_content
        print(f"\nincident.md, {report['total_characters']} characters:\n\n{report['text']}")


anyio.run(main)
