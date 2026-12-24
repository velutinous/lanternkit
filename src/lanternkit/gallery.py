"""Runs every demo for real and keeps the results as a static page that works without a server."""
from __future__ import annotations

import json
import shutil
import tempfile
import time
from pathlib import Path

from . import registry
from .core import report as r
from .core.tool import Ctx, Result


def bundled() -> Path:
    return Path(__file__).parent / "web" / "samples"


def build(out: Path, only: list[str] | None, on_step) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for tool in registry.every():
        if only and tool.slug not in only:
            continue
        with tempfile.TemporaryDirectory(prefix="lanternkit-") as temp:
            work = Path(temp)
            started = time.perf_counter()
            result = tool.execute(tool.fixture(work / "sample-input"), work, tool.sample_options, Ctx(on_step))
            seconds = time.perf_counter() - started
            target = out / tool.slug
            shutil.rmtree(target, ignore_errors=True)
            target.mkdir()
            for name in {*result.files, result.view}:
                (target / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(work / name, target / name)
            result.data = {"seconds": round(seconds, 1)}
            result.save(target)
        print(f"{tool.slug}: {seconds:.1f}s, {result.headline}")
    cards = []
    for tool in registry.every():
        folder = out / tool.slug
        if not (folder / "result.json").exists():
            continue
        result = Result.load(folder)
        links = r.join([r.el("li", r.el("a", n, href=f"{tool.slug}/{n}")) for n in result.files])
        cards.append(r.el("section", r.el("h2", tool.name), r.el("p", tool.tagline),
                          r.el("p", r.el("b", "Sample: "), tool.sample), r.el("p", r.el("b", "Result: "), result.headline),
                          r.el("ul", links), r.el("pre", f"lanternkit {tool.slug} demo")))
    r.write(out / "index.html", "LanternKit demo gallery", r.el("h1", "LanternKit demo gallery"),
            r.el("p", "Each result below was recorded by running that tool's demo command on made-up data. "
                 "Nothing on this page is live; run the command to reproduce it."), *cards)
    (out / "about.json").write_text(json.dumps({"recorded": True, "tools": len(cards)}))
