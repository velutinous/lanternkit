# LanternKit

A set of local-first AI tools that show the evidence behind each answer and say when they aren't sure. One install, one command per tool, no account, no telemetry and no paid API.

This is early software. [docs/status.md](docs/status.md) lists what is built and what has been measured.

## Set up

You need Python 3.11 to 3.13 and about 1 GB of disk space.

```
pip install -e .
lanternkit demo
```

The last command downloads the local models once (96 MB), then opens the demo gallery on this computer only. Each tool has its own page, such as `http://127.0.0.1:8760/t/gridstitch`, with made-up examples you can run, change, reset and export. No account, key or payment is needed. After the first time you can use `lanternkit serve`.

## Try a demo

Every tool has a sample made of invented data.

```
lanternkit list
lanternkit gridstitch demo
lanternkit gridstitch run --left inventory.csv --right warranty.xlsx --out joined/
```

Recorded previews, which aren't live, are in [src/lanternkit/web/samples](src/lanternkit/web/samples/index.html). They were saved by running the demo commands. Open `index.html` in a browser.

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

## Workflows, evidence search and model comparison

`lanternkit workflow`, `lanternkit evidence` and `lanternkit compare` chain the tools, search your own files with citations, and compare models within hard limits. Each has a screen in the web app at `/workflows`, `/evidence` and `/compare`. See [docs/workflows.md](docs/workflows.md).

## Recorded results gallery

See it at https://velutinous.github.io/lanternkit/. `docs/index.html` is a static gallery of recorded results for all 20 tools, built by `python scripts/site.py` for GitHub Pages. It is labelled as recorded on every page and runs no tool. The live demos are the ones on your own computer.
