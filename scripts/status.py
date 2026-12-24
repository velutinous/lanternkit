"""Rebuild docs/status.md from the measured results, so the table can't drift from the evidence."""
import json
import re
from pathlib import Path

from lanternkit import registry

root = Path(__file__).parent.parent
PLANNED = ["VeilFrame", "GridStitch", "OutageLoom", "ReproCut", "CellTether", "ManualDiff", "DecisionTape", "FolderLineage", "CaseCompass", "FocusTrail",
           "ChartNarrator", "LocaleWitness", "CaptionMend", "GuideRail", "ImportDrift", "ContextParcel", "ReplayFork", "RetrievalLab", "SmallestFit", "SpecWitness"]


def short(measured: dict) -> str:
    return "<br>".join(f"{k.replace('_', ' ')}: {v}" for k, v in measured.items() if not isinstance(v, (dict, list)) and k != "method")


rows = []
for number, name in enumerate(PLANNED, 1):
    slug = name.lower()
    if slug not in registry.slugs():
        rows.append(f"| {number} | {name} | Not built yet | | | |")
        continue
    tests = (root / "tests" / f"test_{slug}.py").read_text("utf-8")
    accept = re.findall(r"def (test_acceptance\w*)", tests)
    path = root / "results" / f"{slug}.json"
    data = json.loads(path.read_text("utf-8")) if path.exists() else {}
    base = data.get("baseline", {})
    rows.append(f"| {number} | [{name}](../src/lanternkit/tools/{slug}.py) | Runs end to end | {'<br>'.join(f'`{a}`' for a in accept)} | {short(data.get(slug, {}))} | {base.get('method', '')}<br>{short(base)} |")
(root / "docs" / "status.md").write_text(
    "# Status\n\nBuilt from `results/*.json` by `python scripts/status.py`. The numbers come from synthetic held-out examples, which are easier than real files.\n\n"
    "| # | Tool | State | Acceptance test | Measured on held-out examples | Simple baseline on the same examples |\n|---|---|---|---|---|---|\n" + "\n".join(rows) + "\n", "utf-8")
print(sum(n.lower() in registry.slugs() for n in PLANNED), "of", len(PLANNED), "built")
