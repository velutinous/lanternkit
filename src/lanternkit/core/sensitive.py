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
    r"account (?:no|number)|date of birth|dob|"
    r"customer|contact|requester|reported by|opened by|raised by|created by|submitted by|assigned to|assignee|owner|account holder|card holder|cardholder|"
    r"caller|patient|employee|manager|full name|address|passport(?: no)?|"
    r"recovery code)\b\s*(?:is|:|=|#)\s*(?P<value>\S.*)$",
    re.IGNORECASE,
)
BARE_LABEL = re.compile(
    r"^\W*(password|passcode|pin|one[- ]time code|verification code|security code|api key|token|account (?:no|number)|"
    r"date of birth|dob|customer|contact|requester|reported by|opened by|raised by|created by|submitted by|assigned to|assignee|account holder|cardholder|"
    r"caller|patient|employee|full name|address|recovery code)\W*$", re.IGNORECASE)
PERSON = r"customer|contact|requester|(?:reported|opened|raised|created|submitted|closed|requested) by|assigned to|assignee|account holder|card ?holder|caller|patient|employee|full name"
PERSON_LABEL = re.compile(rf"\b(?:{PERSON})\b", re.I)
# "Opened by Ana Silva" with no colon: only a run of capitalised words straight after counts
BY_PERSON = re.compile(rf"\b(?i:{PERSON}|spoke (?:with|to)|call(?:ed)? from|signed|regards,?|thanks,?)\s*:?\s+((?:[A-Z][\w'’-]+)(?:\s+[A-Z][\w'’-]+){{1,3}})")
RANDOM = re.compile(r"(?<![\w/.])[A-Za-z0-9_+/-]{16,}={0,2}(?![\w/])")
NOT_NAMES = {"support", "customer", "ticket", "reply", "status", "open", "closed", "priority", "agent", "inbox", "team",
             "tel", "phone", "mobile", "email", "mail", "api", "key", "token", "iban", "password", "address", "firefox", "chrome", "windows",
             "safari", "edge", "outlook", "teams", "excel", "word", "linux", "android", "user"}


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


def sort_of(char: str) -> str:
    return "digit" if char.isdigit() else "upper" if char.isupper() else "lower" if char.islower() else "other"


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
        if re.search(r"\b[0O]x[0-9a-f]*$", text[: match.start()], re.I):
            continue  # an error code such as 0x80070057, which text reading can turn into Ox80070057
        if re.search(r"\b(?:build|version|release|v)\W{0,2}$", text[: match.start()], re.I) and re.fullmatch(r"\d+(?:\.\d+){1,3}", match.group()):
            continue
        if digits >= 7 and not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}(?::\d{2})*)?", match.group().strip()):
            _add(hits, Hit("Long number", match.start(), match.end(), False, "Long enough to be a phone, account or ID number"))
    for match in RANDOM.finditer(text):
        word = match.group()
        shifts = sum(sort_of(a) != sort_of(b) for a, b in zip(word, word[1:]))
        if re.search(r"\d", word) and re.search(r"[A-Za-z]", word) and shifts >= len(word) / 4:
            _add(hits, Hit("Access key", match.start(), match.end(), False, "A long run of mixed letters and digits, like a key"))
    for match in BY_PERSON.finditer(text):
        _add(hits, Hit("Name", match.start(1), match.end(1), False, "Capitalised words after a phrase that introduces a person"))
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
