"""Check an explanation written by a model against the events it cites.

What this proves: every cited event is real, and numbers in a claim appear in the events it cites or are flagged.
What it can't prove: that the reasoning is right. The report says so next to every model explanation.
"""
from __future__ import annotations

import re
from typing import Any

import jsonschema

from .tool import UserError

KINDS = {"cause": "Likely cause", "sequence": "What happened", "impact": "Effect", "against": "Evidence against", "fix": "What helped"}
SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["claims", "unknowns"],
    "properties": {
        "claims": {
            "type": "array", "minItems": 1, "maxItems": 12,
            "items": {
                "type": "object", "additionalProperties": False, "required": ["kind", "text", "event_ids"],
                "properties": {
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "text": {"type": "string", "minLength": 1, "maxLength": 600},
                    "event_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 8},
                },
            },
        },
        "unknowns": {"type": "array", "items": {"type": "string", "maxLength": 400}, "maxItems": 8,
                     "description": "What the evidence doesn't settle. Use an empty list only if nothing is open."},
    },
}


def check(explanation: dict[str, Any], evidence: dict[str, dict[str, str]], cause_unknown: bool) -> dict[str, Any]:
    """Return the explanation with a list of flags on each claim, or refuse all of it."""
    wrong = next(iter(jsonschema.Draft202012Validator(SCHEMA).iter_errors(explanation)), None)
    if wrong:
        place = ".".join(str(p) for p in wrong.absolute_path) or "the explanation"
        raise UserError(f"The explanation wasn't saved. It doesn't have the required shape at {place}: {wrong.message[:200]}")
    invented = sorted({i for c in explanation["claims"] for i in c["event_ids"] if i not in evidence})
    if invented:
        shown = ", ".join(i[:40] for i in invented[:5])
        raise UserError(f"The explanation wasn't saved. It cites events that aren't in this run: {shown}.")
    claims = []
    for claim in explanation["claims"]:
        source = " ".join(f"{evidence[i]['text']} {evidence[i]['time_utc']}" for i in claim["event_ids"])
        numbers = set(re.findall(r"\d+(?:[.:,]\d+)*", re.sub(r"EV-[0-9a-f]{12}", "", claim["text"])))
        absent = sorted(n for n in numbers if not re.search(rf"(?<!\d){re.escape(n)}(?!\d)", source))
        flags = [f"Not in the cited events: {', '.join(absent[:6])}."] if absent else []
        loose = [i for i in re.findall(r"EV-[0-9a-f]+", claim["text"]) if i not in claim["event_ids"]]
        if loose:
            raise UserError(f"The explanation wasn't saved. A claim mentions {loose[0][:40]} without citing it.")
        if claim["kind"] == "cause" and cause_unknown:
            flags.append("OutageLoom's own check found no clear cause, so treat this as a guess.")
        claims.append({**claim, "event_ids": list(dict.fromkeys(claim["event_ids"])), "flags": flags})
    return {"claims": claims, "unknowns": explanation["unknowns"]}
