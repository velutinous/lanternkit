"""Pattern, checksum, label and name-model checks for text that people usually hide before sharing."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Hit:
    kind: str
    start: int
    end: int
    sure: bool
    why: str


PATTERNS: list[tuple[str, str]] = [
    ("Email address", r"[\w.+%-]+\s?@\s?[\w-]+(?:\s?\.\s?[\w-]+)+"),
    ("Access key", r"\b(?:sk|pk|rk|ghp|gho|xox[abp]|AKIA|key|tok)[-_][A-Za-z0-9_-]{10,}|\bAKIA[0-9A-Z]{12,}|\beyJ[\w-]{10,}\.[\w-]+"),
    ("IP address", r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
    ("National ID", r"\b\d{3}-\d{2}-\d{4}\b"),
    ("IBAN", r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}(?:\s?[A-Z0-9]{1,3})?\b"),
    ("Phone number", r"(?:\+\d{1,3}\s?)?\(\d{2,4}\)\s?\d{3,4}[\s.-]?\d{3,4}(?!\w)|(?<![\w.])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,4})[\s.-]\d{3,4}[\s.-]?\d{3,4}(?![\w])|\+\d{8,14}\b"),
    ("Street address", r"\b\d{1,5}\s+(?:[A-Z][\w'-]+\s+){1,3}(?:Street|St|Road|Rd|Avenue|Ave|Lane|Ln|Row|Drive|Dr|Court|Ct|Way|Close|Place|Pl|Square|Boulevard|Blvd)\b\.?"),
]
LONG_NUMBER = re.compile(r"\+?\(?\d(?:[\s().:/-]{0,2}\d){6,}")
CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
LABEL = re.compile(
    r"\b(?P<label>pass(?:word|code|phrase)|pin|(?<!error )(?<!status )(?<!exit )(?:one[- ]time |verification |security |login |access |your )?code|otp|secret|api key|token|"
    r"account (?:no|number)|date of birth|dob|customer|contact|requester|reported by|full name|address|passport(?: no)?|"
    r"recovery code)\b\s*(?:is|:|=|#)\s*(?P<value>\S.*)$",
    re.IGNORECASE,
)
BARE_LABEL = re.compile(
    r"^\W*(password|passcode|pin|one[- ]time code|verification code|security code|api key|token|account (?:no|number)|"
    r"date of birth|dob|customer|contact|requester|reported by|full name|address|recovery code)\W*$", re.IGNORECASE)
PERSON_LABEL = re.compile(r"\b(customer|contact|requester|reported by|full name)\b", re.I)
NOT_NAMES = {"support", "customer", "ticket", "reply", "status", "open", "closed", "priority", "agent", "inbox", "team",
             "tel", "phone", "mobile", "email", "mail", "api", "key", "token", "iban", "password", "address"}


def luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _add(hits: list[Hit], new: Hit) -> None:
    """Overlapping finds are merged into one that covers both, so a narrow match can't leave part of a number showing."""
    for index, old in enumerate(hits):
        if new.start < old.end and old.start < new.end:
            hits[index] = Hit(old.kind, min(old.start, new.start), max(old.end, new.end), old.sure, old.why)
            return
    hits.append(new)


def by_rule(text: str) -> list[Hit]:
    hits: list[Hit] = []
    for match in CARD.finditer(text):
        digits = re.sub(r"\D", "", match.group())
        if 13 <= len(digits) <= 19 and digits[0] in "23456":
            ok = luhn(digits)
            hits.append(Hit("Payment card", match.start(), match.end(), ok,
                            "Card number with a valid check digit" if ok else "Card-shaped number, check digit doesn't match"))
    for kind, pattern in PATTERNS:
        for match in re.finditer(pattern, text):
            if kind == "IP address" and any(int(p) > 255 for p in match.group().split(".")):
                continue
            _add(hits, Hit(kind, match.start(), match.end(), True, f"Matches the {kind.lower()} pattern"))
    for match in LONG_NUMBER.finditer(text):
        digits = len(re.sub(r"\D", "", match.group()))
        if re.fullmatch(r"\d+(?:\.\d+){3}", match.group()):
            continue  # an impossible IP address or a build number
        if digits >= 7 and not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}(?::\d{2})*)?", match.group().strip()):
            _add(hits, Hit("Long number", match.start(), match.end(), False, "Long enough to be a phone, account or ID number"))
    labelled = LABEL.search(text)
    if labelled and not any(h.start < labelled.end("value") and labelled.start("value") < h.end for h in hits):
        hits.append(Hit("Labelled value", labelled.start("value"), labelled.end("value"), True,
                        f"Follows the label “{labelled['label']}”"))
    return hits


def by_model(text: str) -> list[Hit]:
    from ..models import nlp

    hits = []
    for entity in nlp(text).ents:
        words = {w.lower() for w in re.findall(r"\w+", entity.text)}
        capitals = all(w[0].isupper() for w in re.findall(r"[A-Za-z]{4,}", entity.text))
        if entity.label_ == "PERSON" and capitals and not words & NOT_NAMES and re.search(r"[A-Za-z]{3}", entity.text):
            hits.append(Hit("Name", entity.start_char, entity.end_char, False, "The name model thinks this is a person"))
    return hits


def find(text: str) -> list[Hit]:
    rules = by_rule(text)
    return rules + [m for m in by_model(text) if not any(m.start < r.end and r.start < m.end for r in rules)]
