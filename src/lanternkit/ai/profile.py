"""The one saved choice of model that every tool uses. Holds no key."""
from __future__ import annotations

import datetime as dt
from typing import Any

from ..core import state
from ..core.tool import UserError
from . import check, keys
from .providers import CAN, Meter

DEFAULT_LIMITS = {"max_output": 2000, "seconds": 90, "spend": 0.0, "price_in": None, "price_out": None}


def load() -> dict[str, Any] | None:
    return state.load(state.home() / "connection.json")


def use(provider: str, model: str) -> dict[str, Any]:
    """Save a choice after confirming the model is really on offer. Local stays local: nothing here switches provider."""
    if provider in check.LOCAL:
        found = check.inventory(provider)
        if model not in found or check.runs_elsewhere(provider, model, found[model]):
            raise UserError(f"{model} isn't installed on this computer. Installed: {', '.join(check.local(provider)['models'][:10]) or 'none'}.")
        level = "found"
    else:
        listed = check.catalogue(provider)["models"]
        if model not in listed:
            raise UserError(f"{check.NAMES[provider]} didn't list {model[:80]} for this key. Listed: {', '.join(listed[:8])}.")
        level = "key accepted"
    old = load() or {}
    record = {"provider": provider, "model": model, "place": "local" if provider in check.LOCAL else "cloud", "level": level, "inference": None, "saved": stamp(),
              "limits": old.get("limits", DEFAULT_LIMITS) if old.get("provider") == provider else dict(DEFAULT_LIMITS)}
    state.save(state.home() / "connection.json", record)
    return record


def stamp() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def note_inference(provider: str, model: str, passed: int, total: int, answered: bool) -> None:
    record = load()
    if record and (record["provider"], record["model"]) == (provider, model) and answered:
        record.update(level="inference verified", inference={"passed": passed, "total": total, "at": stamp()})
        state.save(state.home() / "connection.json", record)


def limit(**given: float | None) -> dict[str, Any]:
    record = needed()
    for name, value in given.items():
        if value is not None:
            if not 0 <= value < 1e6:
                raise UserError("Limits must be zero or more.")
            record["limits"][name] = int(value) if name == "max_output" else value
    state.save(state.home() / "connection.json", record)
    return record


def forget() -> bool:
    path = state.home() / "connection.json"
    there = path.exists()
    path.unlink(missing_ok=True)
    return there


def needed() -> dict[str, Any]:
    record = load()
    if not record:
        raise UserError("No model is connected. The tools work without one. To connect one, run: lanternkit connections")
    return record


def meter(record: dict[str, Any], requests: int = 1) -> Meter:
    return Meter(max_requests=requests, **record["limits"])


def overview() -> dict[str, Any]:
    """Everything the screen and the command show. No network request and no key."""
    return {**check.status(), "saved": load(), "providers": [
        {"id": p, "name": check.NAMES[p], "place": "local" if p in check.LOCAL else "cloud", "can": {k: v is True for k, v in CAN[p].items()},
         "why_not": {k: v for k, v in CAN[p].items() if v is not True}, "variable": keys.VARIABLES.get(p)} for p in (*check.LOCAL, *check.CLOUD)]}
