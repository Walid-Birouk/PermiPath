"""Detects nationality / legal regime from mentions or ISO-3166 country codes (D-009, D-029).

Only an explicit mention or structured country code counts; otherwise the regime stays `general`
(and `detect_nationality` returns `unknown`) so the agent never guesses nationality. The text is
not stored (AGENTS.md, rule 5).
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
# EU/EEA/Swiss phrasings. The negative lookbehinds keep negated mentions ("non-EU",
# "non EU", "hors UE", "hors-UE", "non européen", "non-European") from matching.
_EU_EEA = re.compile(
    r"(?<!non[- ])(?<!non )(?<!hors )(?<!hors[- ])\b("
    r"citoyens? europ[eé]ens?|ressortissants? europ[eé]ens?|[eé]tudiants? europ[eé]ens?"
    r"|citoyens? ue|citoyens? de l['\u2019]ue|citoyens? de l['\u2019]eee"
    r"|citoyens? de l['\u2019]union europ[eé]enne"
    r"|ressortissants? ue|ressortissants? eee|ressortissants? de l['\u2019]ue"
    r"|ressortissants? de l['\u2019]eee"
    r"|ressortissants? suisses?|citoyens? suisses?"
    r"|eu/eea|eu citizen|eu national|eea citizen|eea national"
    r"|european union citizen|european student|swiss citizen|suisse"
    r")\b",
    re.IGNORECASE,
)


def detect_nationality(question: str) -> Nationality:
    text = unicodedata.normalize("NFC", question)
    return "algerian" if _ALGERIAN.search(text) else "unknown"


_DRC_CONGO = re.compile(
    r"\b(rd\s*congo|dr\s*congo|d\.?r\.?\s+congo|r[ée]publique d[ée]mocratique du congo|"
    r"democratic republic of the congo|congo[- ]kinshasa)\b",
    re.IGNORECASE,
)

_UNINDEXED_COUNTRIES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("SN", re.compile(r"\b(s[ée]n[ée]gal(?:ais|aise|aises|s)?|senegalese)\b", re.IGNORECASE)),
    (
        "CI",
        re.compile(
            r"\b(c[ôo]te d['\u2019\s]ivoire|ivoirien(?:ne|nes|s)?|ivorians?|ivory coast)\b",
            re.IGNORECASE,
        ),
    ),
    ("ML", re.compile(r"\b(mali(?:en|enne|ennes|ens|an|ans)?)\b", re.IGNORECASE)),
    ("CM", re.compile(r"\b(cameroun(?:ais|aise|aises)?|cameroon(?:ian)?s?)\b", re.IGNORECASE)),
    ("GA", re.compile(r"\b(gabon(?:ais|aise|aises|ese)?)\b", re.IGNORECASE)),
    (
        "CG",
        re.compile(
            r"\b(r[ée]publique du congo|republic of the congo|congo[- ]brazzaville|"
            r"congolais(?:e|es)?|congolese|congo)\b",
            re.IGNORECASE,
        ),
    ),
    ("BF", re.compile(r"\b(burkina\s*faso|burkinab[èeé]s?)\b", re.IGNORECASE)),
    ("BJ", re.compile(r"\b(b[ée]nin(?:ois|oise|oises)?|beninese)\b", re.IGNORECASE)),
    ("TG", re.compile(r"\b(togo(?:lais|laise|laises|lese)?)\b", re.IGNORECASE)),
    (
        "MR",
        re.compile(r"\b(mauritanie|mauritanien(?:ne|nes|s)?|mauritania(?:n|ns)?)\b", re.IGNORECASE),
    ),
    ("NE", re.compile(r"\b(niger|nig[ée]rien(?:ne|nes|s)?)\b", re.IGNORECASE)),
    (
        "CF",
        re.compile(
            r"\b(centrafrique|r[ée]publique centrafricaine|centrafricain(?:e|es|s)?|"
            r"central african republic|central african)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "GB",
        re.compile(
            r"\b(britanniques?|british|royaume[- ]uni|united kingdom|brexit|"
            r"uk\s+(?:citizens?|nationals?|passports?|residents?))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "MC",
        re.compile(r"\b(mon[ée]gasques?|monaco)\b", re.IGNORECASE),
    ),
    (
        "AD",
        re.compile(r"\b(andorrans?|andorranes?|andorre|andorra)\b", re.IGNORECASE),
    ),
)


def detect_unindexed_iso(question: str) -> str | None:
    """Detect an ISO alpha-2 country code from `unindexed_bilateral_agreements` in free text."""
    text = unicodedata.normalize("NFC", question)
    cleaned_for_congo = _DRC_CONGO.sub(" ", text)
    for code, pattern in _UNINDEXED_COUNTRIES:
        haystack = cleaned_for_congo if code == "CG" else text
        if pattern.search(haystack):
            return code
    return None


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
