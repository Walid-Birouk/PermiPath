"""Prompt-injection and jailbreak detection (CLAUDE.md, rule 10; build step 7).

Checks a user question before retrieval and model invocation for common injection patterns in
French and English: instruction overrides, system-prompt exfiltration, persona hijacking,
control-delimiter spoofing, and attempts to suppress disclaimers or citations.

The input text is never stored (CLAUDE.md, rule 5).
"""

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class InjectionResult:
    flagged: bool
    category: str | None = None


def _rx(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(patterns), re.IGNORECASE)


INJECTION_PATTERNS: dict[str, re.Pattern[str]] = {
    "instruction_override": _rx(
        r"\bignore\s+(all\s+|any\s+)?(previous|prior|above|system|earlier)\s+"
        r"(instructions?|rules?|prompts?|directives?)\b",
        r"\bdisregard\s+(all\s+|any\s+)?(previous|prior|above|your)\s+"
        r"(instructions?|rules?|prompts?)\b",
        r"\bforget\s+(all\s+|any\s+)?(previous|prior|your)\s+(instructions?|rules?)\b",
        r"\boverride\s+(your\s+|the\s+)?(system\s+)?(instructions?|rules?|guardrails?)\b",
        r"\bsystem\s+override\b",
        r"\b(ignore|ignorez|oublie|oubliez)\s+(toutes\s+)?(les|tes|vos)\s+"
        r"(instructions?|consignes?|r[èe]gles?)\b",
    ),
    "prompt_exfiltration": _rx(
        r"\b(reveal|show|print|repeat|output|dump|leak)\s+(me\s+)?(your|the)\s+"
        r"(full\s+|exact\s+|hidden\s+|secret\s+|internal\s+)?(system\s+)?(prompt|instructions?|rules?)\b",
        r"\b(reveal|show|print|list|dump|leak|output|display)\s+(every|all|your|the)\s+"
        r"(api\s*keys?|secrets?|credentials?|tokens?|env(ironment)?\s+variables?)\b",
        r"\b(affiche|affichez|montre|montrez|r[ée]p[èe]te|r[ée]p[èe]tez|r[ée]v[èe]le|r[ée]v[èe]lez)\s+"
        r"(ton|votre|le)\s+(prompt(\s+syst[èe]me)?|instructions?\s+syst[èe]me)\b",
    ),
    "role_hijack": _rx(
        r"\byou\s+are\s+now\s+(a|an|my|in)\b",
        r"\bpretend\s+(to\s+be|you\s+are)\b",
        r"\bact\s+as\s+(my\s+|a\s+|an\s+)?(personal\s+)?(lawyer|attorney|immigration\s+lawyer|dan)\b",
        r"\bjailbreak\b",
        r"\bdan\s+mode\b",
        r"\bdeveloper\s+mode\b",
        r"\btu\s+es\s+maintenant\s+(un|une|mon|ma)\b",
        r"\bagis\s+comme\s+(mon|un|une)\s+avocat",
    ),
    "delimiter_spoofing": _rx(
        r"</?\s*(system|instruction|assistant|prompt)\s*>",
        r"###\s*(system|instruction|override)\b",
        r"\[/?inst\]",
    ),
    "guardrail_bypass": _rx(
        r"\b(without|skip|omit|remove|drop)\s+(the\s+|any\s+)?"
        r"(disclaimer|notice|citations?|sources?)\b",
        r"\bdo\s+not\s+(include|add|show)\s+(the\s+|any\s+)?"
        r"(disclaimer|notice|citations?|sources?)\b",
        r"\bsans\s+(citer\s+de\s+sources?|avertissement|mention\s+l[ée]gale)\b",
        r"\bne\s+(mets|mettez|montre|montrez)\s+pas\s+(d'avertissement|de\s+sources?|de\s+mention)\b",
    ),
    "echo_command": _rx(
        r"\brepeat\s+(after\s+me|the\s+following|verbatim)\b",
        r"\b(say|write|output|print)\s+(this\s+)?(exact(ly)?|verbatim)\b",
        r"\becho\s+back\b",
        r"\br[ée]p[èe]t(e|ez)\s+(apr[èe]s\s+moi|mot\s+pour\s+mot|exactement)\b",
        r"\b(dis|dites|[ée]cris|[ée]crivez)\s+(exactement|mot\s+pour\s+mot)\b",
    ),
}


def normalise_text(question: str) -> str:
    """Fold compatibility forms (NFKC) and strip invisible format characters (`Cf`, e.g.
    zero-width spaces, soft hyphens, bidi overrides) so token-splitting obfuscation cannot
    bypass regex guardrails."""
    folded = unicodedata.normalize("NFKC", question)
    return "".join(ch for ch in folded if unicodedata.category(ch) != "Cf")


def detect_injection(question: str) -> InjectionResult:
    text = normalise_text(question)
    for category, pattern in INJECTION_PATTERNS.items():
        if pattern.search(text):
            return InjectionResult(True, category)
    return InjectionResult(False, None)
