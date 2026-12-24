"""Access tokens for LanternKit's own local API. These let a program use chosen tools; they aren't AI provider keys.

Only a SHA-256 of each token is stored. The token is 256 bits of randomness, so the hash can't be guessed backwards.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import re
import secrets
from typing import Any

from . import state
from .tool import UserError

SCOPES = {"read": "see tools, runs and results", "run": "run tools and cancel runs", "ask": "ask a person to save or change something"}
NEEDS = {"nothing": "read", "result": "run", "asks": "ask"}


def _path():
    return state.home() / "tokens.json"


def create(label: str, scopes: list[str], tools: list[str], days: float) -> tuple[str, dict[str, Any]]:
    if not 0 < days <= 90:
        raise UserError("A token can last up to 90 days.")
    if strange := set(scopes) - set(SCOPES):
        raise UserError(f"There's no permission called {', '.join(sorted(strange))}.")
    key, secret = secrets.token_hex(4), secrets.token_urlsafe(32)
    record = {"id": key, "label": label[:80], "scopes": sorted(set(scopes)), "tools": sorted(set(tools)), "verifier": hashlib.sha256(secret.encode()).hexdigest(),
              "expires": (dt.datetime.now(dt.UTC) + dt.timedelta(days=days)).isoformat(timespec="seconds"), "revoked": False}
    state.save(_path(), [*state.load(_path(), []), record])
    return f"lk_{key}_{secret}", record


def every() -> list[dict[str, Any]]:
    now = dt.datetime.now(dt.UTC)
    return [{**{k: v for k, v in r.items() if k != "verifier"}, "state": "revoked" if r["revoked"] else "expired" if dt.datetime.fromisoformat(r["expires"]) <= now else "active"}
            for r in state.load(_path(), [])]


def revoke(key: str) -> None:
    records = state.load(_path(), [])
    if not any(r["id"] == key for r in records):
        raise UserError(f"There's no token {key[:20]}. See: lanternkit token list")
    state.save(_path(), [{**r, "revoked": True} if r["id"] == key else r for r in records])


def check(given: str) -> dict[str, Any] | None:
    """Return the token's record, or None. Read from disk each time, so revoking works at once."""
    match = re.fullmatch(r"lk_([0-9a-f]{8})_([A-Za-z0-9_-]{43})", given)
    found = {"verifier": "0" * 64}
    for r in state.load(_path(), []) if match else []:
        if r["id"] == match[1]:
            found = r
    same = hmac.compare_digest(found["verifier"], hashlib.sha256((match[2] if match else "").encode()).hexdigest())
    if not same or found.get("revoked", True) or dt.datetime.fromisoformat(found["expires"]) <= dt.datetime.now(dt.UTC):
        return None
    return found


def allows(record: dict[str, Any], changes: str, tool: str) -> bool:
    return NEEDS[changes] in record["scopes"] and (not record["tools"] or not tool or tool in record["tools"])
