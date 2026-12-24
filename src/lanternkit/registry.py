"""Every finished tool, in build order. A tool is listed here only once it runs end to end."""
from __future__ import annotations

from importlib import import_module

from .core.tool import Tool, UserError

PLANNED = 20
_TOOLS = {
    "veilframe": ("lanternkit.tools.veilframe", "VeilFrame"),
    "gridstitch": ("lanternkit.tools.gridstitch", "GridStitch"),
    "outageloom": ("lanternkit.tools.outageloom", "OutageLoom"),
    "reprocut": ("lanternkit.tools.reprocut", "ReproCut"),
}


def slugs() -> list[str]:
    return list(_TOOLS)


def get(slug: str) -> Tool:
    if slug not in _TOOLS:
        raise UserError(f"There's no tool called “{slug}”. Run: lanternkit list")
    module, name = _TOOLS[slug]
    return getattr(import_module(module), name)()


def every() -> list[Tool]:
    return [get(s) for s in _TOOLS]
