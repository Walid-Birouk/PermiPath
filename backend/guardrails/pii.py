"""Deterministic PII redaction before user text crosses external API boundaries (CLAUDE.md, rule 5).

Masks structured personal identifiers (email addresses, IBANs, French NIR social-security numbers,
AGDREF foreign-national numbers, and French phone numbers) with typed placeholders before
embedding or generation calls. Designed for zero latency and zero false positives on legal figures
(hour limits, euro thresholds, dates, CESEDA article numbers, Conseil d'État decision numbers).
"""

import re
from dataclasses import dataclass

_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "email",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[EMAIL]",
    ),
    (
        "iban",
        re.compile(r"\b[A-Z]{2}\d{2}(?:[\s-]?[A-Z0-9]{4}){3,7}(?:[\s-]?[A-Z0-9]{1,4})?\b"),
        "[IBAN]",
    ),
    (
        "nir",
        re.compile(
            r"\b[12][\s.-]?\d{2}[\s.-]?(?:0[1-9]|1[0-2]|20)[\s.-]?"
            r"(?:\d{2}|2[AB])[\s.-]?\d{3}[\s.-]?\d{3}(?:[\s.-]?\d{2})?\b"
        ),
        "[NIR]",
    ),
    (
        "agdref",
        re.compile(
            r"\b99\d{8}\b|\b(?:agdref|num[ée]ro\s+[ée]tranger)\s*(?:n[°o]\s*)?[:#]?\s*\d{9,10}\b",
            re.IGNORECASE,
        ),
        "[AGDREF]",
    ),
    (
        "phone",
        re.compile(r"(?<!\d)(?:\+33|0033|0)[\s.-]?[1-9](?:[\s.-]?\d{2}){4}(?!\d)"),
        "[PHONE]",
    ),
)


@dataclass(frozen=True)
class ScrubResult:
    text: str
    redacted: tuple[str, ...] = ()
    """Distinct PII categories masked in `text`, in detection order."""


def scrub_pii(text: str) -> ScrubResult:
    """Replace structured PII in `text` with bracketed placeholders."""
    cleaned = text
    found: list[str] = []
    for category, pattern, token in _PATTERNS:
        updated, count = pattern.subn(token, cleaned)
        if count:
            cleaned = updated
            found.append(category)
    return ScrubResult(cleaned, tuple(found))
