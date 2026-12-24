# Status of tools 21 to 50

Checked on 2026-12-24 (gallery) and 2026-12-24 (engines).

- Engine, API, command line and MCP tests: 182 passed, 0 failed, 0 skipped.
- Gallery checks in Chromium 159.0.8154.112: 585 of 585 passed. Desktop is 1360 × 900, light. Phone is 390 × 844, touch, dark; also 320 px wide.

What the columns mean:

- **Browser demo.** “Working” means the demo passed on both sizes: link, run, source references, export, edit and rerun, malformed input, reset, edge case and accessibility. Phone also checks the 320 px layout.
- **Finished tool.** “Yes” means the tool also runs on your own files in the page, the command line, the local API and MCP, and its tests pass. The capabilities around the tools (command line, API, MCP and agent connection, batch, exports, local model) aren’t counted as tools.
- **Not verified.** Nobody has tried this yet. Every example and test uses invented material, so accuracy on real public data is unmeasured for all 30.
- **Released link.** Nothing has been published or deployed. The demo links here open the file in this folder.

| No. | Tool | Browser demo | Finished tool | Not verified | Released link |
| --- | --- | --- | --- | --- | --- |
| 21 | Source families | [Working](gallery/index.html#source-families) | Yes | Real press releases and news text; languages without spaces between words | None |
| 22 | Quote context | [Working](gallery/index.html#quote-context) | Yes | Long scanned or machine-transcribed sources | None |
| 23 | Claim matrix | [Working](gallery/index.html#claim-matrix) | Yes | Large claim sets from several researchers | None |
| 24 | Citation loops | [Working](gallery/index.html#citation-loops) | Yes | Citation lists exported from reference managers | None |
| 25 | First mention | [Working](gallery/index.html#first-mention) | Yes | Large real document sets | None |
| 26 | Timeline | [Working](gallery/index.html#timeline) | Yes | Historic time-zone changes against an outside reference | None |
| 27 | Archive gaps | [Working](gallery/index.html#archive-gaps) | Yes | Real exports from web archives | None |
| 28 | Revision tracker | [Working](gallery/index.html#revision-tracker) | Yes | Notices copied from PDFs with broken lines | None |
| 29 | Deadline shifts | [Working](gallery/index.html#deadline-shifts) | Yes | Public holidays, which aren’t counted | None |
| 30 | Chronology check | [Working](gallery/index.html#chronology-check) | Yes | Real document registers | None |
| 31 | Supplier aliases | [Working](gallery/index.html#supplier-aliases) | Yes | Accuracy on real company registers; names outside Latin script | None |
| 32 | Award shares | [Working](gallery/index.html#award-shares) | Yes | Real spending data; mixed currencies | None |
| 33 | Duplicate awards | [Working](gallery/index.html#duplicate-awards) | Yes | Real procurement exports | None |
| 34 | Tender windows | [Working](gallery/index.html#tender-windows) | Yes | Legal minimum periods in any country | None |
| 35 | Budget variance | [Working](gallery/index.html#budget-variance) | Yes | Real budget publications | None |
| 36 | Percentage audit | [Working](gallery/index.html#percentage-audit) | Yes | Published statistics | None |
| 37 | Denominator check | [Working](gallery/index.html#denominator-check) | Yes | Published statistics | None |
| 38 | Unit comparison | [Working](gallery/index.html#unit-comparison) | Yes | Units outside the built-in list | None |
| 39 | Total check | [Working](gallery/index.html#total-check) | Yes | Real published tables | None |
| 40 | Outlier review | [Working](gallery/index.html#outlier-review) | Yes | Real skewed or seasonal data | None |
| 41 | Link cleaner | [Working](gallery/index.html#link-cleaner) | Yes | Whether a cleaned link still opens, since nothing is fetched | None |
| 42 | Mirror check | [Working](gallery/index.html#mirror-check) | Yes | Real page copies with menus and adverts | None |
| 43 | Caption comparison | [Working](gallery/index.html#caption-comparison) | Yes | Real agency captions; languages other than English | None |
| 44 | Licence review | [Working](gallery/index.html#licence-review) | Yes | Whether a stated licence is true | None |
| 45 | Timestamp consistency | [Working](gallery/index.html#timestamp-consistency) | Yes | Real camera metadata exports | None |
| 46 | Evidence inventory | [Working](gallery/index.html#evidence-inventory) | Yes | Real evidence logs | None |
| 47 | Reference coverage | [Working](gallery/index.html#reference-coverage) | Yes | Citation styles beyond the ones shown | None |
| 48 | Dataset overlap | [Working](gallery/index.html#dataset-overlap) | Yes | Real registers with inconsistent ids | None |
| 49 | Reproducible sample | [Working](gallery/index.html#reproducible-sample) | Yes | Repeating the draw in software other than this | None |
| 50 | Research handover | [Working](gallery/index.html#research-handover) | Yes | Handover between two real people | None |

Tools 1 to 20 are the LanternKit applications in pull request 1 and aren’t covered here.
