"""Fixed user-facing texts (`texts.yaml`) and the answer language."""

import re
from functools import cache
from pathlib import Path
from typing import Any, Literal

import yaml

Lang = Literal["fr", "en"]
TEXTS_PATH = Path(__file__).with_name("texts.yaml")

_FRENCH = re.compile(
    r"[àâçéèêëîïôûùüÿœ]|\b(je|j'|mon|ma|mes|le|la|les|un|une|des|du|est|suis|peut|quel|quelle|"
    r"quels|quelles|comment|combien|quand|pour|avec|dans|après|titre|séjour|carte|étudiant|"
    r"étudiante|travailler|travail|renouveler|renouvellement|algérien|algérienne)\b",
    re.IGNORECASE,
)
_ENGLISH = re.compile(
    r"\b(i|my|the|a|an|is|am|are|can|could|which|what|how|when|where|why|if|for|with|after|"
    r"permit|residence|card|do|does|student|work|working|hours|renew|renewal|documents|"
    r"algerian|study|studying)\b",
    re.IGNORECASE,
)
_OTHER_SCRIPT_OR_DIACRITIC = re.compile(
    r"[¿¡ñáíóúäößãõğşłńśźżąćę"
    r"\u0400-\u04FF\u0600-\u06FF\u0900-\u097F\u3040-\u30FF\u4E00-\u9FFF\uAC00-\uD7AF]",
    re.IGNORECASE,
)


def detect_lang_with_confidence(question: str, default: Lang = "fr") -> tuple[Lang, bool]:
    """Detect French or English from prompt markers.

    Returns `(lang, detected)`. When no clear FR/EN signal is found (for example another language
    or a bare acronym), returns `(default, False)`.
    """
    if _OTHER_SCRIPT_OR_DIACRITIC.search(question):
        return default, False
    french, english = len(_FRENCH.findall(question)), len(_ENGLISH.findall(question))
    if french == 0 and english == 0:
        return default, False
    if english > french:
        return "en", True
    if french > english:
        return "fr", True
    return default, False


def detect_lang(question: str) -> Lang:
    """French unless English markers clearly outnumber French ones."""
    lang, _ = detect_lang_with_confidence(question, "fr")
    return lang


@cache
def texts() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(TEXTS_PATH.read_text(encoding="utf-8"))
    return data


def notice(name: str, lang: Lang) -> str:
    return str(texts()["notices"][name][lang]).strip()


def unindexed_agreement_notice(lang: Lang, agreement: str) -> str:
    """D-033 caveat for a non-indexed Franco-bilateral agreement (SN, CI, ...): the agreement
    label comes from `unindexed_bilateral_agreements` in `sources/regimes.yaml`. Rendered as a
    deterministic notice so it never goes through the citation gate."""
    template = str(texts()["notices"]["unindexed_bilateral_agreement"][lang]).strip()
    return template.format(agreement=agreement)


def response(kind: str, lang: Lang, topic: str | None = None) -> str:
    template = str(texts()["responses"][kind][lang]).strip()
    label = texts()["topics"].get(topic or "", {}).get(lang, topic or "")
    return template.format(topic=label)


def handoff_links(topic: str | None, lang: Lang) -> list[dict[str, str]]:
    """Official institutional recourse links shown on urgent handoffs: topic-specific
    entries first (when the topic has any), then the shared default ones, deduplicated
    by URL while preserving order."""
    entries: list[dict[str, Any]] = []
    for key in (topic, "default"):
        if key and key in texts().get("handoff_links", {}):
            entries.extend(texts()["handoff_links"][key])
    links: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in entries:
        url = str(entry["url"])
        if url in seen:
            continue
        seen.add(url)
        links.append({"label": str(entry[lang]), "url": url})
    return links
