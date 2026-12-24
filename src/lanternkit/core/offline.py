"""Block outbound network connections from this process. On by default for the MCP server and the local API."""
from __future__ import annotations

import ipaddress
import sys

_on = False
_hooked = False


class Blocked(OSError):
    pass


def _loopback(host: object) -> bool:
    if host in ("localhost", "", None, b"localhost"):
        return True
    try:
        return ipaddress.ip_address(host.decode() if isinstance(host, bytes) else str(host).split("%")[0]).is_loopback
    except ValueError:
        return False


def _watch(event: str, args: tuple) -> None:
    if not _on or not event.startswith("socket."):
        return
    if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        address = args[1]
        if isinstance(address, tuple) and not _loopback(address[0]):
            raise Blocked(f"LanternKit is offline, so it didn't connect to {address[0]}.")
    elif event in ("socket.getaddrinfo", "socket.gethostbyname") and not _loopback(args[0]):
        raise Blocked(f"LanternKit is offline, so it didn't look up {args[0]}.")


def enable() -> None:
    """An audit hook sees every connection Python code makes, whichever library asks. Native code isn't covered."""
    global _on, _hooked
    _on = True
    if not _hooked:
        sys.addaudithook(_watch)
        _hooked = True


def disable() -> None:
    global _on
    _on = False


def active() -> bool:
    return _on
