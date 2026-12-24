# Status

Built from the code and `results/*.json` by `python scripts/status.py`. All data is synthetic and made for these tests, so expect lower scores on real files. Each result file says how it was measured.

None of these tools needs a hosted model. Only OutageLoom can use one, and it's off until you connect it. No live provider has been tested.

| # | Tool | Try it | Local models, and rules | MCP and API calls | Tests | Measured on held-out examples | Simple baseline, same examples | Not tested |
|---|---|---|---|---|---|---|---|---|
| 1 | [VeilFrame](../src/lanternkit/tools/veilframe.py) | `lanternkit veilframe demo` | Reads text and finds people's names. Rules: patterns and labels, tracking between frames, masks, export checks | `veilframe_sample`<br>`veilframe_run` | [8 tests](../tests/test_veilframe.py) | [sensitive regions missed: 0 of 47<br>one frame popups missed: 0 of 6<br>false positives: 9 of 79 harmless regions hidden<br>first round before any fix: missed 7 of 47, false positives 14 of 79](../results/veilframe.json) | Regex on the first frame's text, fixed masks, no tracking<br>sensitive regions missed: 47 of 47<br>one frame popups missed: 6 of 6<br>false positives: 29 of 79 harmless regions hidden | Real recordings. Handwriting, faces and logos aren't looked for |
| 2 | [GridStitch](../src/lanternkit/tools/gridstitch.py) | `lanternkit gridstitch demo` | Matches column names by meaning. Rules: type checks, weighted row matching, undo log | `gridstitch_sample`<br>`gridstitch_run`<br>`gridstitch_suggest_columns`<br>`gridstitch_propose_columns`<br>`gridstitch_propose_rows` | [9 tests](../tests/test_gridstitch.py) | [auto join precision: 1.0<br>auto join recall: 1.0<br>tricky rows sent to review: 24 of 24<br>tricky rows joined silently: 0<br>columns matched: 7 of 8](../results/gridstitch.json) | Join on similar-looking header names and identical IDs<br>auto join precision: 1.0<br>auto join recall: 0.268<br>tricky rows sent to review: 0 of 24<br>tricky rows joined silently: 0<br>columns matched: 1 of 8 | Real company exports, and files over 20,000 rows |
| 3 | [OutageLoom](../src/lanternkit/tools/outageloom.py) | `lanternkit outageloom demo` | Groups similar lines and links claims to events. Rules: clock correction, ranking, citations | `outageloom_sample`<br>`outageloom_run`<br>`outageloom_events`<br>`outageloom_add_explanation` | [7 tests](../tests/test_outageloom.py) | [event pairs in true order pct: 97.4<br>cause or unknown correct: 6 of 6](../results/outageloom.json) | Sort by the printed time; blame the last change before the first error<br>event pairs in true order pct: 94.7<br>cause or unknown correct: 3 of 6 | Real incidents, and an explanation from a trained language model |
| 4 | [ReproCut](../src/lanternkit/tools/reprocut.py) | `lanternkit reprocut demo` | Reads names, typed text and results from the picture when there's no accessibility snapshot. Rules: pointer tracking, change detection, cutting steps that lead back to the same screen | `reprocut_sample`<br>`reprocut_run`<br>`reprocut_edit` | [7 tests](../tests/test_reprocut.py) | [steps exactly right: 16 of 16<br>extra steps: 0<br>clips cut to the shortest steps: 3 of 3<br>seconds per clip: 0.4](../results/reprocut.json) | Every visible change is a click on the nearest text<br>steps exactly right: 2 of 16<br>extra steps: 114<br>clips cut to the shortest steps: 0 of 3 | Recordings of real apps, scrolling pages, drag and drop, keyboard-only use and mobile |
| 5 | CellTether | Not built yet | | | | | | |
| 6 | ManualDiff | Not built yet | | | | | | |
| 7 | DecisionTape | Not built yet | | | | | | |
| 8 | FolderLineage | Not built yet | | | | | | |
| 9 | CaseCompass | Not built yet | | | | | | |
| 10 | FocusTrail | Not built yet | | | | | | |
| 11 | ChartNarrator | Not built yet | | | | | | |
| 12 | LocaleWitness | Not built yet | | | | | | |
| 13 | CaptionMend | Not built yet | | | | | | |
| 14 | GuideRail | Not built yet | | | | | | |
| 15 | ImportDrift | Not built yet | | | | | | |
| 16 | ContextParcel | Not built yet | | | | | | |
| 17 | ReplayFork | Not built yet | | | | | | |
| 18 | RetrievalLab | Not built yet | | | | | | |
| 19 | SmallestFit | Not built yet | | | | | | |
| 20 | SpecWitness | Not built yet | | | | | | |
