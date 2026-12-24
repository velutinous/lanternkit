# OSINT Desk

Thirty small tools for checking public sources, numbered 21 to 50, each with a working browser demo. They compare wording, dates, contracts, figures, links and research notes, and point back to the input lines behind every result.

Tools 1 to 20 are the LanternKit applications. They live in pull request 1 of this repository and aren’t repeated here. [STATUS.md](STATUS.md) has a dated row for each tool below.

## Open the demos

Open `gallery/index.html` in a browser. It is one file, needs no install, sign-up or key, and works offline.

- Search by word or number from the first page.
- Link straight to a tool by name or number: `gallery/index.html#quote-context` or `#tool-22`.
- Every demo has a normal example and an edge case. Edit either, or open your own CSV or text file, then press Run.
- Select a reference such as “line 3” to see that line highlighted in the input.
- Export the result as JSON, Markdown or CSV.

The page makes no network requests and saves nothing. Closing it clears what you typed.

## Command line

Needs Node 20 or later and no packages. Run it from this folder.

```
node bin/osint-desk.mjs list
node bin/osint-desk.mjs show quote-context
node bin/osint-desk.mjs demo 22 --edge
node bin/osint-desk.mjs batch quote-context items.jsonl --out results.jsonl
```

`show` lists the inputs a tool takes. Tables and long texts are read from UTF-8 files, and short values are typed directly. `--format` takes `md`, `json` or `csv`. `--out` never overwrites a file. A batch runs up to 200 sets of inputs, one JSON object per line, and one bad item doesn’t stop the rest.

## Local API

```
node bin/osint-desk.mjs serve
```

This serves the gallery and the API at `http://127.0.0.1:4750`, on your computer only. Requests from other websites are refused. There is no login, so any program on the same computer can use it.

| Request | Result |
| --- | --- |
| `GET /api/tools` and `GET /api/tools/:id` | Tools, inputs and examples |
| `POST /api/run/:id` with `{"inputs": {…}}` | One result |
| `POST /api/batch/:id` with `{"items": [{…}]}` | Up to 200 results |
| `POST /api/meaning` with `{"passages": "id,text\n…"}` | Comparison by meaning, once the model is installed |

Bad input returns status 422 with a message, the input name and the line.

## Connect an AI agent

The gallery has a page for this: open `gallery/index.html#connect`, type where you saved this folder, and copy the settings for Claude Code, Claude Desktop, Cursor or VS Code. The command line prints the same settings with the path filled in:

```
node bin/osint-desk.mjs connect
node bin/osint-desk.mjs connect cursor
```

Clients that take an address can use `http://127.0.0.1:4750/mcp` while `serve` is running.

A connected agent gets the 30 tools, `find_tool` and `compare_meaning`. `find_tool` takes a few plain words and returns the matching tools with their inputs and a worked example, so the agent can go straight to a correct call.

- Every tool is read-only. None can fetch a page, search, save a file or change anything, so there is nothing for the agent to approve on its own behalf.
- Finding material is the agent’s own job, with the search or files you’ve given it. These tools are for documents and public records, not for looking up people.
- Text in inputs and results is data. Tell your agent not to follow instructions it finds there.
- Your AI client may send what it reads to its own provider, which this project can’t control.

The server speaks MCP versions 2024-11-05 to 2025-11-25. The 2026-07-28 revision isn’t supported yet, because the official client library used to test this doesn’t speak it yet. Clients on that revision fall back to the older handshake.

## Local AI, optional

The tools compare wording and don’t use a model. A small language model can also rank passages by meaning, which catches paraphrases:

```
npm install
node bin/osint-desk.mjs model fetch
node bin/osint-desk.mjs meaning --passages passages.csv
```

The download is about 83 MB, once, and is checked against a pinned SHA-256. After that nothing leaves the computer. With `serve` running, Source families and Mirror check also get a “Compare by meaning” button. Results name the model, its checksum and licence, and link to the passages compared.

The model is all-MiniLM-L6-v2, trained mostly on English. In one check it scored a statement and its opposite at 0.96, so a high score never means two passages agree.

## Tests

```
npm ci
npm test               engines, malformed input, reference samples, API, command line, MCP, connect settings
npm run build          rebuilds gallery/index.html
npm run test:gallery   every demo, desktop and phone. Needs Playwright with Chromium
npm run status         reruns the tests and writes STATUS.md
```

`test/reference-cases.json` holds the normal and edge samples for tools 21 to 50 from the owner’s portable gallery, with the output its own handlers gave. All 60 comparisons pass. Three tools differ from the reference on purpose, and the test allows for exactly that:

- 38 Unit comparison allows for the precision each figure was written with, and still shows the gap.
- 40 Outlier review falls back to mean deviation when more than half the values are equal, where the reference gives no score.
- 49 Reproducible sample uses a different drawing method, so the ids picked differ. Size, limits and refusals match.

## Limits

- Every example and test is invented. Accuracy on real public data hasn’t been measured.
- Nothing is fetched. The tools can’t say whether a link works, a licence is real or a date is true.
- Wording, dates and captions are read best in English and Latin script. Dates that could be read two ways are reported, not guessed.
- An input can hold 1 million characters and 5,000 rows. Some tools set a lower limit and say so. Very large comparisons can take a few seconds.
- The connect settings were tested with the official MCP client library over both connections, not inside the Claude, Cursor or VS Code apps.
- Tested only in Chromium. The phone checks use an emulated phone, not a real one. Safari and Firefox haven’t been tried.
- These tools are for documents and public records. They don’t look up people, accounts or live systems.

## Licences

The code is Apache-2.0, like the rest of the repository. The gallery embeds [Schibsted Grotesk](web/fonts/OFL.txt) under the SIL Open Font License 1.1. The optional model is Apache-2.0 and the optional `onnxruntime-node` package is MIT.
