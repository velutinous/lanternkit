# Let your AI use LanternKit

LanternKit can act as a local MCP server. Your AI client starts it as a program on your computer. It opens no port and needs no key.

What leaves your computer: LanternKit itself sends nothing. But your AI client reads the results it asks for, and if that client uses a hosted model, those results go to that provider. Try the made-up samples first.

## Claude Code

```sh
claude mcp add --scope user lanternkit -- lanternkit mcp --workspace ~/incidents
```

Then start `claude`, and ask: “Use LanternKit to analyse the OutageLoom sample and cite the event IDs.” Leave out `--workspace` to allow only the made-up samples.

## Any other MCP client

Most clients take this in their MCP settings file:

```json
{"mcpServers": {"lanternkit": {"command": "lanternkit", "args": ["mcp", "--workspace", "/path/to/incidents"]}}}
```

If the client can't find `lanternkit`, use the full path from `which lanternkit` (`where lanternkit` on Windows).

To check LanternKit's side without any AI account, run `lanternkit mcp --test`. It starts the server the way a client would, lists the methods and runs a made-up outage. For a complete client in about 40 lines, see `examples/mcp_outage.py`.

## What a client can and can't do

| It can | It can't |
|---|---|
| Run every sample | Read outside the folders you name, follow links out of them, or read hidden files |
| Run tools on copies of files in those folders | Change or overwrite your files |
| Look up events and read exports | Connect to other computers. LanternKit blocks that in its own process |
| Attach an explanation whose cited event IDs all exist | Save an explanation with a made-up event ID |
| Ask to save exports to your folder | Approve its own request |

You answer requests on the Requests screen (`lanternkit serve`), or with `lanternkit approvals` in your own terminal. An AI that can also type into your terminal could answer there, so don't give it that.

Runs are kept in `~/.lanternkit` for 7 days.
