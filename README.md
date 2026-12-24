# LanternKit

A set of local-first AI tools that show the evidence behind each answer and say when they aren't sure. One install, one command per tool, no account, no telemetry and no paid API.

This is early software. [docs/status.md](docs/status.md) lists what is built and what has been measured.

## Set up

You need Python 3.11 to 3.13 and about 1 GB of disk space.

```
pip install -e .
lanternkit models fetch     # 96 MB, once. Shows each model's licence.
lanternkit serve            # opens the web app on this computer only
```

## Try a demo

Every tool has a sample made of invented data.

```
lanternkit list
lanternkit gridstitch demo
lanternkit gridstitch run --left inventory.csv --right warranty.xlsx --out joined/
```

Finished demo results are in [src/lanternkit/web/samples](src/lanternkit/web/samples/index.html). They were recorded by running the demo commands; open `index.html` in a browser.

## Connect AI, if you want to

- **Let your AI use these tools.** Claude Code and other MCP clients can run them with no key: [docs/connect-your-ai.md](docs/connect-your-ai.md). Check it first with `lanternkit mcp --test`.
- **Let the tools use a language model.** Ollama and LM Studio are free of API charges. OpenAI, Anthropic and Gemini use your own key, and paid use is off until you set a limit: [docs/connections.md](docs/connections.md).
- **Call the tools from a script.** [docs/local-api.md](docs/local-api.md) has curl, Python and TypeScript examples.

## How it treats your files

- Files are read on your computer. By default the only network request is `lanternkit models fetch`, and it sends nothing about you or your files. If you connect a hosted model or AI client, [this page](docs/connections.md#what-leaves-your-computer) lists what is sent.
- Originals are never changed. Results go in a new folder, and the web app deletes its working files when you stop it.
- Text inside your files is treated as data. It is never run or followed as instructions.

## Check the numbers yourself

```
pytest
lanternkit gridstitch bench     # writes results/gridstitch.json
python scripts/status.py        # rebuilds the status table
```

The held-out examples are synthetic. Expect lower scores on real files.

## Licence

Apache-2.0 is proposed for the code and is waiting for the owner's review. Models and libraries are listed in [docs/licences.md](docs/licences.md).
