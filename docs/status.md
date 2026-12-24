# Status

Built from the code and `results/*.json` by `python scripts/status.py`. All data is synthetic and made for these tests, so expect lower scores on real files. Each result file says how it was measured.

None of these tools needs a hosted model. Only OutageLoom can use one, and it's off until you connect it. No live provider has been tested.

**Planned** means there is nothing to run. **Runs locally** means its demo passed the automatic checks on a computer: every example, a changed input, exports, links, a search for leaked keys and a 390-pixel screen. **On the public web:** none. The demo links work on your own computer after you run `lanternkit demo`.

| # | Tool | Demo | Local models, and rules | MCP and API calls | Tests | Measured on held-out examples | Simple baseline, same examples | Not tested |
|---|---|---|---|---|---|---|---|---|
| 1 | [VeilFrame](../src/lanternkit/tools/veilframe.py) | Runs locally. `lanternkit demo`, then [/t/veilframe](http://127.0.0.1:8760/t/veilframe) | Reads text and finds people's names. Rules: patterns and labels, tracking between frames, masks, export checks | `veilframe_sample`<br>`veilframe_run` | [8 tests](../tests/test_veilframe.py) | [sensitive regions missed: 0 of 47<br>one frame popups missed: 0 of 6<br>false positives: 9 of 79 harmless regions hidden<br>first round before any fix: missed 7 of 47, false positives 14 of 79](../results/veilframe.json) | Regex on the first frame's text, fixed masks, no tracking<br>sensitive regions missed: 47 of 47<br>one frame popups missed: 6 of 6<br>false positives: 29 of 79 harmless regions hidden | Real recordings. Handwriting, faces and logos aren't looked for |
| 2 | [GridStitch](../src/lanternkit/tools/gridstitch.py) | Runs locally. `lanternkit demo`, then [/t/gridstitch](http://127.0.0.1:8760/t/gridstitch) | Matches column names by meaning. Rules: type checks, weighted row matching, undo log | `gridstitch_sample`<br>`gridstitch_run`<br>`gridstitch_suggest_columns`<br>`gridstitch_propose_columns`<br>`gridstitch_propose_rows` | [9 tests](../tests/test_gridstitch.py) | [auto join precision: 1.0<br>auto join recall: 1.0<br>tricky rows sent to review: 24 of 24<br>tricky rows joined silently: 0<br>columns matched: 7 of 8](../results/gridstitch.json) | Join on similar-looking header names and identical IDs<br>auto join precision: 1.0<br>auto join recall: 0.268<br>tricky rows sent to review: 0 of 24<br>tricky rows joined silently: 0<br>columns matched: 1 of 8 | Real company exports, and files over 20,000 rows |
| 3 | [OutageLoom](../src/lanternkit/tools/outageloom.py) | Runs locally. `lanternkit demo`, then [/t/outageloom](http://127.0.0.1:8760/t/outageloom) | Groups similar lines and links claims to events. Rules: clock correction, ranking, citations | `outageloom_sample`<br>`outageloom_run`<br>`outageloom_events`<br>`outageloom_add_explanation` | [7 tests](../tests/test_outageloom.py) | [event pairs in true order pct: 97.4<br>cause or unknown correct: 6 of 6](../results/outageloom.json) | Sort by the printed time; blame the last change before the first error<br>event pairs in true order pct: 94.7<br>cause or unknown correct: 3 of 6 | Real incidents, and an explanation from a trained language model |
| 4 | [ReproCut](../src/lanternkit/tools/reprocut.py) | Runs locally. `lanternkit demo`, then [/t/reprocut](http://127.0.0.1:8760/t/reprocut) | Reads names, typed text and results from the picture when there's no accessibility snapshot. Rules: pointer tracking, change detection, cutting steps that lead back to the same screen | `reprocut_sample`<br>`reprocut_run`<br>`reprocut_edit` | [7 tests](../tests/test_reprocut.py) | [steps exactly right: 16 of 16<br>extra steps: 0<br>clips cut to the shortest steps: 3 of 3<br>seconds per clip: 0.4](../results/reprocut.json) | Every visible change is a click on the nearest text<br>steps exactly right: 2 of 16<br>extra steps: 114<br>clips cut to the shortest steps: 0 of 3 | Recordings of real apps, scrolling pages, drag and drop, keyboard-only use and mobile |
| 5 | CellTether | Planned | | | | | | |
| 6 | ManualDiff | Planned | | | | | | |
| 7 | DecisionTape | Planned | | | | | | |
| 8 | FolderLineage | Planned | | | | | | |
| 9 | CaseCompass | Planned | | | | | | |
| 10 | FocusTrail | Planned | | | | | | |
| 11 | ChartNarrator | Planned | | | | | | |
| 12 | LocaleWitness | Planned | | | | | | |
| 13 | CaptionMend | Planned | | | | | | |
| 14 | GuideRail | Planned | | | | | | |
| 15 | ImportDrift | Planned | | | | | | |
| 16 | ContextParcel | Planned | | | | | | |
| 17 | ReplayFork | Planned | | | | | | |
| 18 | RetrievalLab | Planned | | | | | | |
| 19 | SmallestFit | Planned | | | | | | |
| 20 | SpecWitness | Planned | | | | | | |
