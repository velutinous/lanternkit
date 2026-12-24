"""Where LanternKit keeps its own files: run results, requests waiting for a person, and settings."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def home() -> Path:
    path = Path(os.environ.get("LANTERNKIT_STATE") or Path.home() / ".lanternkit")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def folder(name: str) -> Path:
    path = home() / name
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def save(path: Path, value: Any) -> None:
    """Replace the file in one step, so another process never reads half of it."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".", suffix=".tmp")  # created readable by this user only
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, indent=1)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def load(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return default
