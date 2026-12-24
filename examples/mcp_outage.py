"""A complete MCP client: start LanternKit, analyse a made-up outage, add a cited explanation and read the report.

    python examples/mcp_outage.py

No account, key or network connection is used. The explanation is written by this script, not by a model.
"""
import sys

import anyio
from mcp import Client, Implementation, StdioServerParameters


async def main() -> None:
    server = StdioServerParameters(command=sys.executable, args=["-m", "lanternkit.cli", "mcp"])
    async with Client(server, client_info=Implementation(name="mcp_outage.py example script", version="1")) as client:
        methods = (await client.list_tools()).tools
        listed = (await client.call_tool("lantern_tools", {})).structured_content
        print(f"Connected to {client.server_info.name} {client.server_info.version}")
        print(f"Working applications: {len(listed['tools'])} of {listed['planned']} planned ({', '.join(t['name'] for t in listed['tools'])})")
        print(f"MCP methods: {len(methods)}. These are the calls a client can make, not separate applications.\n")

        run = (await client.call_tool("outageloom_sample", {"wait_seconds": 50})).structured_content
        top = run["result"]["ideas"][0]
        print(f"outageloom_sample: {run['state']} in {run['seconds']} s\n{run['headline']}\n  cites {top['event']} ({top['cite']})")
        for side in ("for", "against"):
            for reason in top[side]:
                print(f"  {side}: {reason['text']} [{reason['event']}, {reason['cite']}]")

        def explanation(event: str, text: str = "The db pool was cut from 40 to 4.") -> dict:
            return {"run_id": run["run_id"], "unknowns": ["Whether anyone reviewed the change"], "claims": [{"kind": "cause", "text": text, "event_ids": [event]}]}

        fake = await client.call_tool("outageloom_add_explanation", explanation("EV-000000000000"))
        print(f"\nFabricated event, refused={fake.is_error}: {fake.content[0].text}")
        off = await client.call_tool("outageloom_add_explanation", explanation(top["event"], "A customer spilled coffee on a laptop."))
        print(f"Real but unrelated event: {off.structured_content['result']['explanation']['claims'][0]}")
        real = await client.call_tool("outageloom_add_explanation", explanation(top["event"]))
        print(f"Related event: {real.structured_content['result']['explanation']['claims'][0]}")

        report = (await client.call_tool("lantern_read_export", {"run_id": run["run_id"], "name": "incident.md", "limit": 20000})).structured_content
        print(f"\nincident.md, {report['total_characters']} characters:\n\n{report['text']}")


anyio.run(main)
