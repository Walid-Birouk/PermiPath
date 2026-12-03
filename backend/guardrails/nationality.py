"""Detects nationality / legal regime from mentions or ISO-3166 country codes (D-009, D-029).

Only an explicit mention or structured country code counts; otherwise the regime stays `general`
(and `detect_nationality` returns `unknown`) so the agent never guesses nationality. The text is
not stored (CLAUDE.md, rule 5).
"""

import re
import unicodedata
from typing import Literal

Nationality = Literal["algerian", "unknown"]

_ALGERIAN = re.compile(
    r"\b(alg[eé]rien(ne)?s?|algerian?s?|alg[eé]rie|algeria|certificats? de r[eé]sidence"
    r"|residence certificates?)\b",
    re.IGNORECASE,
)
_TUNISIAN = re.compile(
    r"\b(tunisien(ne)?s?|tunisians?|tunisie|tunisia|accord franco[- ]tunisien)\b",
    re.IGNORECASE,
)
_MOROCCAN = re.compile(
    r"\b(marocain(e)?s?|moroccans?|maroc|morocco|accord franco[- ]marocain)\b",
    re.IGNORECASE,
)
_EU_EEA = re.compile(
    r"\b(citoyens? europ[eé]ens?|ressortissants? europ[eé]ens?|[eé]tudiants? europ[eé]ens?"
    r"|eu/eea|eu citizen|eea citizen|european union citizen"
    r"|citoyen de l['\u2019]union europ[eé]enne"
    r"|ressortissant de l['\u2019]ue|suisse|swiss citizen)\b",
    re.IGNORECASE,
)


def detect_nationality(question: str) -> Nationality:
    text = unicodedata.normalize("NFC", question)
    return "algerian" if _ALGERIAN.search(text) else "unknown"


def detect_regime(question: str, nationality_code: str | None = None) -> str:
    """Resolve a legal regime id from `sources/regimes.yaml` via ISO code or explicit mention."""
    if nationality_code:
        from rag.precedence import regime_for_iso

        resolved = regime_for_iso(nationality_code)
        if resolved is not None:
            return resolved.id
    text = unicodedata.normalize("NFC", question)
    if _ALGERIAN.search(text):
        return "algerian_1968"
    if _TUNISIAN.search(text):
        return "tunisian_1988"
    if _MOROCCAN.search(text):
        return "moroccan_1987"
    if _EU_EEA.search(text):
        return "eu_eea_swiss"
    return "general"
