# Status

Built from `results/*.json` by `python scripts/status.py`. The numbers come from synthetic held-out examples, which are easier than real files.

| # | Tool | State | Acceptance test | Measured on held-out examples | Simple baseline on the same examples |
|---|---|---|---|---|---|
| 1 | [VeilFrame](../src/lanternkit/tools/veilframe.py) | Runs end to end | `test_acceptance_every_sensitive_area_on_every_frame` | sensitive boxes checked: 811<br>fully covered: 811<br>coverage pct: 100.0<br>innocent text boxes checked: 1336<br>innocent boxes masked: 56 | Regex on the first frame's text, fixed masks, no tracking<br>sensitive boxes checked: 811<br>fully covered: 174<br>coverage pct: 21.45<br>innocent text boxes checked: 1336<br>innocent boxes masked: 230 |
| 2 | [GridStitch](../src/lanternkit/tools/gridstitch.py) | Runs end to end | `test_acceptance_join` | auto join precision: 1.0<br>auto join recall: 1.0<br>tricky rows sent to review: 24 of 24<br>tricky rows joined silently: 0<br>columns matched: 7 of 8 | Join on similar-looking header names and identical IDs<br>auto join precision: 1.0<br>auto join recall: 0.268<br>tricky rows sent to review: 0 of 24<br>tricky rows joined silently: 0<br>columns matched: 1 of 8 |
| 3 | [OutageLoom](../src/lanternkit/tools/outageloom.py) | Runs end to end | `test_acceptance_order_clock_and_cause` | event pairs in true order pct: 97.4<br>cause or unknown correct: 6 of 6 | Sort by the printed time; blame the last change before the first error<br>event pairs in true order pct: 94.7<br>cause or unknown correct: 3 of 6 |
| 4 | ReproCut | Not built yet | | | |
| 5 | CellTether | Not built yet | | | |
| 6 | ManualDiff | Not built yet | | | |
| 7 | DecisionTape | Not built yet | | | |
| 8 | FolderLineage | Not built yet | | | |
| 9 | CaseCompass | Not built yet | | | |
| 10 | FocusTrail | Not built yet | | | |
| 11 | ChartNarrator | Not built yet | | | |
| 12 | LocaleWitness | Not built yet | | | |
| 13 | CaptionMend | Not built yet | | | |
| 14 | GuideRail | Not built yet | | | |
| 15 | ImportDrift | Not built yet | | | |
| 16 | ContextParcel | Not built yet | | | |
| 17 | ReplayFork | Not built yet | | | |
| 18 | RetrievalLab | Not built yet | | | |
| 19 | SmallestFit | Not built yet | | | |
| 20 | SpecWitness | Not built yet | | | |
