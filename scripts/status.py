"""Rebuild docs/status.md from the measured results, so the table can't drift from the evidence."""
import json
import re
from pathlib import Path

from lanternkit import registry

root = Path(__file__).parent.parent
PLANNED = list(registry.PLAN)


def short(measured: dict) -> str:
    return "<br>".join(f"{k.replace('_', ' ')}: {v}" for k, v in measured.items() if not isinstance(v, (dict, list)) and k != "method")


rows = []
for number, name in enumerate(PLANNED, 1):
    slug = name.lower()
    if slug not in registry.slugs():
        rows.append(f"| {number} | {name} | Planned | | | | | | |")
        continue
    tool = registry.get(slug)
    tests = (root / "tests" / f"test_{slug}.py").read_text("utf-8")
    path = root / "results" / f"{slug}.json"
    data = json.loads(path.read_text("utf-8")) if path.exists() else {}
    base = data.get("baseline", {})
    calls = [f"`{slug}_sample`", f"`{slug}_run`", *(f"`{slug}_{a.key}`" for a in tool.actions if a.kind != "person")]
    rows.append(f"| {number} | [{name}](../src/lanternkit/tools/{slug}.py) | Runs locally. `lanternkit demo`, then [/t/{slug}](http://127.0.0.1:8760/t/{slug}) | {tool.method[0]}. Rules: {tool.method[1][0].lower() + tool.method[1][1:]} | {'<br>'.join(calls)} | "
                f"[{len(re.findall(r'^def test_', tests, re.M))} tests](../tests/test_{slug}.py) | [{short(data.get(slug, {}))}](../results/{slug}.json) | {base.get('method', '')}<br>{short(base)} | {tool.untested} |")
(root / "docs" / "status.md").write_text(
    "# Status\n\nBuilt from the code and `results/*.json` by `python scripts/status.py`. All data is synthetic and made for these tests, so expect lower scores on real files. Each result file says how it was measured.\n\n"
    "None of these tools needs a hosted model. Only OutageLoom can use one, and it's off until you connect it. No live provider has been tested.\n\n"
    "**Planned** means there is nothing to run. **Runs locally** means its demo passed the automatic checks on a computer: every example, a changed input, exports, links, a search for leaked keys and a 390-pixel screen. **On the public web:** none. The demo links work on your own computer after you run `lanternkit demo`.\n\n"
    "| # | Tool | Demo | Local models, and rules | MCP and API calls | Tests | Measured on held-out examples | Simple baseline, same examples | Not tested |\n|---|---|---|---|---|---|---|---|---|\n" + "\n".join(rows) + "\n", "utf-8")
print(sum(n.lower() in registry.slugs() for n in PLANNED), "of", len(PLANNED), "built")
