# Workflows, evidence search and model comparison

These three commands build on the 20 tools. They run on this computer, need no account, and their samples use made-up files.

Each one also has a screen in the web app. Run `lanternkit serve` and open:

- `/workflows` runs a recipe, shows each step's files, and exports only after you press Approve on that page.
- `/evidence` searches files you add, with a citation for each match. Removing a file takes it out of the results.
- `/compare` scores recorded answers. It never calls a model. Asking models live stays in the terminal, where the limits are checked first.

## Workflows

A workflow runs several tools in a row. It saves a checkpoint after every step, stops for you before anything is exported, and never sends anything anywhere.

```sh
lanternkit workflow list
lanternkit workflow run support --out runs/support-1     # made-up sample files
lanternkit workflow status runs/support-1
lanternkit workflow approve runs/support-1               # asks you to type a code, at a terminal
lanternkit workflow resume runs/support-1                # after a failure
```

Use your own files with `--input`, once for each input:

```sh
lanternkit workflow run scans --out runs/order-5518 --input scans=order.pdf --input catalogue=catalogue.csv --input earlier=last-quarter.csv
```

| Workflow | Steps |
| --- | --- |
| `support` | Mask personal details on this computer, look for solved tickets like it (CaseCompass), build a timeline from the logs (OutageLoom), write a draft that cites ticket and event IDs, wait for you, export |
| `scans` | Read the table from a scan (CellTether), join it to a catalogue (GridStitch), keep the rows that joined, compare with earlier orders (ImportDrift), wait for you, export |

What it guarantees, and the test that checks each one (`tests/test_flows.py`):

- Steps are typed. A recipe is checked before it starts, so a step can't ask for a file that nothing provides.
- Only steps that write inside their own folder can be retried. An export or an approval can't.
- The originals are never changed. Each run works on copies in its own folder.
- Approval is typed by a person at a terminal. The MCP server and the local API don't offer it.
- Resuming after a failure doesn't repeat finished steps.
- An export happens once. If the program stops after the files are written and before the checkpoint is saved, the next run finds the same files and doesn't write them again.

Limits: there are two built-in recipes. The screen runs them but can't build new ones yet. Recipes are Python data in `src/lanternkit/flows.py`.

## Evidence search

A small index of your own files, searched by words and by meaning, answered with the file and the line, row or page.

```sh
lanternkit evidence index docs/ notes/handbook.md
lanternkit evidence search "how many days of leave can I carry over"
lanternkit evidence status
```

- It reads `.md`, `.txt`, `.log`, `.rst`, `.csv` and `.pdf`. Table rows are cited by row and PDF text by page.
- Running `index` again reads only files that changed. A file that is gone from the folders you name is removed from the index, along with its saved text and vectors.
- When nothing is close enough it says so, and still lists the nearest passages.
- It uses the same cutting and searching as RetrievalLab and the same keyword scoring as CaseCompass, so RetrievalLab's measurements describe it.

Limits: up to 20 MB of files, English, no scanned PDFs (run CellTether first).

## Model and prompt comparison

Runs every model and prompt version on the same cases and reports how many were right, typical and slow response times (p50 and p95), tokens, failures, and exactly which answers changed between prompt versions.

```sh
lanternkit compare --sample --out runs/compare-sample                       # made-up recorded answers, no model called
lanternkit compare --recorded my-answers.csv --out runs/compare-1           # answers you recorded, no model called
lanternkit compare --cases cases.csv --prompts prompts.json --model ollama:NAME --model lmstudio:NAME --out runs/compare-2
```

- The whole plan is checked before the first request: number of requests with retries included, and for hosted models the worst-case cost.
- Hosted models are refused until you set a spending limit and your provider's prices with `lanternkit connections limit`. The default limit is zero. LanternKit never guesses a price.
- Requests run one at a time unless you raise `--at-once` (4 at most). `--minutes` stops new requests after that long.
- `runs.csv` in the output folder is in the layout SmallestFit reads, so measured results can train its router.

Limits: “right” means the expected answer appears in the reply. No live model was called when this was built: the tests use stand-in callers, and the sample is labelled as made up.
