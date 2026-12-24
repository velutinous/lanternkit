"""Provider keys. Read from the environment or the system's own credential store, and never written anywhere else."""
from __future__ import annotations

import getpass
import os
import sys
import warnings

from ..core.tool import UserError

VARIABLES = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}
SERVICE = "lanternkit"
TRUSTED = ("keyring.backends.macOS", "keyring.backends.Windows", "keyring.backends.SecretService", "keyring.backends.kwallet")


def _store():
    """The operating system's store, or None. File-based stores are refused because they can hold keys in plain text."""
    try:
        import keyring

        backend = keyring.get_keyring()
        for one in getattr(backend, "backends", [backend]):
            if type(one).__module__.startswith(TRUSTED) and one.priority > 0:
                return one
    except Exception:
        pass
    return None


def where(provider: str) -> str:
    """Say where a key is without reading it out: environment | system store | not set."""
    if os.environ.get(VARIABLES[provider]):
        return "environment"
    store = _store()
    try:
        return "system store" if store and store.get_password(SERVICE, provider) else "not set"
    except Exception:
        return "not set"


def valid(key: str) -> str:
    if not key or len(key) > 4096 or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise UserError("That doesn't look like a key. It has a space, a line break or an unexpected character. Nothing was sent or saved.")
    return key


def get(provider: str) -> str:
    key = os.environ.get(VARIABLES[provider], "")
    if not key and (store := _store()):
        try:
            key = store.get_password(SERVICE, provider) or ""
        except Exception:
            raise UserError("The system's credential store is locked or refused access. Unlock it and try again.") from None
    if not key:
        raise UserError(f"No key is set up. Set {VARIABLES[provider]} in your environment, or run: lanternkit connections key set {provider}")
    return valid(key)


def ask(provider: str) -> str:
    """Hidden input on a real terminal only, so the key never reaches the command history or a pipe."""
    if not sys.stdin.isatty():
        raise UserError("Enter a key only in your own private terminal. Nothing was sent or saved.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return valid(getpass.getpass(f"Paste your {provider} key (it stays hidden): "))
    except (EOFError, OSError, getpass.GetPassWarning):
        raise UserError("This terminal can't hide what you type, so the key wasn't read.") from None


def save(provider: str, key: str) -> None:
    store = _store()
    if not store:
        raise UserError(f"This computer has no credential store that LanternKit trusts, so nothing was saved. Set {VARIABLES[provider]} in your environment instead.")
    try:
        store.set_password(SERVICE, provider, valid(key))
    except UserError:
        raise
    except Exception:
        raise UserError("The system's credential store refused to save the key.") from None


def remove(provider: str) -> bool:
    store = _store()
    try:
        if store and store.get_password(SERVICE, provider):
            store.delete_password(SERVICE, provider)
            return True
    except Exception:
        raise UserError("The system's credential store refused to remove the key.") from None
    return False
