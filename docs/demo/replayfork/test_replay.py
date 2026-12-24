"""Checks a recorded run against expectations.json. It reads files and calls nothing.

Record a new run, save it next to this file as trace.jsonl (or set REPLAYFORK_TRACE), then run: pytest test_replay.py
"""
import os
from pathlib import Path

from lanternkit.tools.replayfork import check

HERE = Path(__file__).parent


def test_run_matches_reference():
    problems = check(HERE / "expectations.json", Path(os.environ.get("REPLAYFORK_TRACE", HERE / "trace.jsonl")))
    assert not problems, "\n".join(problems)
