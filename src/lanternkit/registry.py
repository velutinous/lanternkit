"""Every finished tool, in build order. A tool is listed here only once it runs end to end."""
from __future__ import annotations

from importlib import import_module

from .core.tool import Tool, UserError

PLAN = {  # the full suite, in build order. A tool that isn't in _TOOLS below is planned, not built.
    "VeilFrame": "Hide private details in screenshots and recordings",
    "GridStitch": "Join two messy spreadsheets, with undo",
    "OutageLoom": "Turn logs and notes into an incident timeline",
    "ReproCut": "Turn a screen recording into a bug report and a test",
    "CellTether": "Get tables out of scanned pages, with every cell linked to its place",
    "ManualDiff": "Find what really changed between two editions of a manual",
    "DecisionTape": "List decisions, owners and follow-ups from a transcript",
    "FolderLineage": "Work out which copy of a file is the latest",
    "CaseCompass": "Find a solved ticket whose fix fits this one",
    "FocusTrail": "Find keyboard traps and lost focus in a web page",
    "ChartNarrator": "Describe a chart in words, with checked numbers",
    "LocaleWitness": "Spot translation and layout faults across languages",
    "CaptionMend": "Repair subtitle timing and terms",
    "GuideRail": "Turn a recording into an illustrated how-to",
    "ImportDrift": "Explain what changed in the latest data import",
    "ContextParcel": "Pick the smallest useful set of code for a task",
    "ReplayFork": "Find where two AI agent runs went different ways",
    "RetrievalLab": "Work out why document search gave a bad answer",
    "SmallestFit": "Choose the smallest model that meets your target",
    "SpecWitness": "Turn written requirements into checks",
}
PLANNED = len(PLAN)
_TOOLS = {
    "veilframe": ("lanternkit.tools.veilframe", "VeilFrame"),
    "gridstitch": ("lanternkit.tools.gridstitch", "GridStitch"),
    "outageloom": ("lanternkit.tools.outageloom", "OutageLoom"),
    "reprocut": ("lanternkit.tools.reprocut", "ReproCut"),
    "celltether": ("lanternkit.tools.celltether", "CellTether"),
    "manualdiff": ("lanternkit.tools.manualdiff", "ManualDiff"),
    "decisiontape": ("lanternkit.tools.decisiontape", "DecisionTape"),
    "folderlineage": ("lanternkit.tools.folderlineage", "FolderLineage"),
    "casecompass": ("lanternkit.tools.casecompass", "CaseCompass"),
    "focustrail": ("lanternkit.tools.focustrail", "FocusTrail"),
    "chartnarrator": ("lanternkit.tools.chartnarrator", "ChartNarrator"),
    "localewitness": ("lanternkit.tools.localewitness", "LocaleWitness"),
    "captionmend": ("lanternkit.tools.captionmend", "CaptionMend"),
    "guiderail": ("lanternkit.tools.guiderail", "GuideRail"),
    "importdrift": ("lanternkit.tools.importdrift", "ImportDrift"),
    "contextparcel": ("lanternkit.tools.contextparcel", "ContextParcel"),
    "replayfork": ("lanternkit.tools.replayfork", "ReplayFork"),
    "retrievallab": ("lanternkit.tools.retrievallab", "RetrievalLab"),
    "smallestfit": ("lanternkit.tools.smallestfit", "SmallestFit"),
    "specwitness": ("lanternkit.tools.specwitness", "SpecWitness"),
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
