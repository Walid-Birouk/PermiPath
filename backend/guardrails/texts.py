"""Fixed user-facing texts (`texts.yaml`) and the answer language."""

import re
import string
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

Lang = Literal["fr", "en"]
TEXTS_PATH = Path(__file__).with_name("texts.yaml")
_FORMATTER = string.Formatter()


def _placeholders(template: str) -> set[str]:
    return {field for _, field, _, _ in _FORMATTER.parse(template) if field is not None}


class BilingualText(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fr: str = Field(min_length=1)
    en: str = Field(min_length=1)

    @model_validator(mode="after")
    def _matching_placeholders(self) -> "BilingualText":
        fr_fields = _placeholders(self.fr)
        en_fields = _placeholders(self.en)
        if fr_fields != en_fields:
            raise ValueError(
                f"mismatched placeholders between fr {sorted(fr_fields)} and en {sorted(en_fields)}"
            )
        return self

    def for_lang(self, lang: Lang) -> str:
        return (self.fr if lang == "fr" else self.en).strip()


class HandoffLinkEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str = Field(pattern=r"^https://\S+$")
    fr: str = Field(min_length=1)
    en: str = Field(min_length=1)

    def label(self, lang: Lang) -> str:
        return (self.fr if lang == "fr" else self.en).strip()


class NoticesMap(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    not_legal_advice: BilingualText
    personal: BilingualText
    algerian_rules_differ: BilingualText
    agreement_governs: BilingualText
    tunisian_agreement_governs: BilingualText
    moroccan_agreement_governs: BilingualText
    unindexed_bilateral_agreement: BilingualText


class ResponsesMap(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    refuse: BilingualText
    handoff: BilingualText
    abstain: BilingualText


class TextsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["approved", "draft"]
    approved_by: str = Field(min_length=1)
    approved_at: date
    notices: NoticesMap
    responses: ResponsesMap
    topics: dict[str, BilingualText]
    handoff_links: dict[str, tuple[HandoffLinkEntry, ...]]

    @model_validator(mode="after")
    def _required_keys_and_placeholders(self) -> "TextsConfig":
        if "default" not in self.handoff_links:
            raise ValueError("handoff_links must define a 'default' entry")
        if _placeholders(self.notices.unindexed_bilateral_agreement.fr) != {"agreement"}:
            raise ValueError("unindexed_bilateral_agreement must contain only {agreement}")
        for kind in ("refuse", "handoff"):
            entry: BilingualText = getattr(self.responses, kind)
            if _placeholders(entry.fr) != {"topic"}:
                raise ValueError(f"responses.{kind} must contain only {{topic}}")
        return self


_FRENCH_WORDS = re.compile(
    r"\b(je|j'|tu|il|elle|nous|vous|mon|ma|mes|votre|notre|le|la|les|un|une|des|du|au|aux|"
    r"est|suis|sont|peut|peux|puis|dois|faut|quel|quelle|quels|quelles|comment|combien|quand|"
    r"pourquoi|pour|avec|sans|dans|chez|après|avant|pendant|titre|séjour|carte|étudiant|"
    r"étudiante|travailler|travail|renouveler|renouvellement|algérien|algérienne|marocain|"
    r"marocaine|tunisien|tunisienne)\b",
    re.IGNORECASE,
)
_FRENCH_DIACRITIC_WORD = re.compile(r"\b\w*[àâçéèêëîïôûùüÿœ]\w*\b", re.IGNORECASE)
_ENGLISH_WORDS = re.compile(
    r"\b(i|my|your|the|a|an|is|am|are|was|were|be|been|do|does|did|can|could|may|might|must|"
    r"should|would|will|have|has|had|which|what|how|when|where|why|who|if|for|with|without|"
    r"after|before|during|by|as|from|about|into|need|want|apply|eligible|eligibility|count|"
    r"require|required|allowed|valid|expired|permit|residence|card|student|work|working|hours|"
    r"renew|renewal|documents|algerian|moroccan|tunisian|study|studying)\b",
    re.IGNORECASE,
)
_OTHER_SCRIPT_OR_DIACRITIC = re.compile(
    r"[¿¡ñáíóúäößãõğşłńśźżąćę"
    r"\u0400-\u04FF\u0600-\u06FF\u0900-\u097F\u3040-\u30FF\u4E00-\u9FFF\uAC00-\uD7AF]",
    re.IGNORECASE,
)


def detect_lang_with_confidence(question: str, default: Lang = "fr") -> tuple[Lang, bool]:
    """Detect French or English from prompt markers.

    Grammar/domain words carry weight 2, while French diacritic-only tokens carry weight 1
    (once per word, not per character) so English questions quoting accented French legal
    terms (e.g. *Diplôme d'ingénieur*, *salarié qualifié*, *récépissé*) still resolve as EN.
    When no clear FR/EN signal is found (another language or a bare acronym), returns
    `(default, False)`.
    """
    if _OTHER_SCRIPT_OR_DIACRITIC.search(question):
        return default, False
    fr_word_matches = list(_FRENCH_WORDS.finditer(question))
    fr_spans = {(m.start(), m.end()) for m in fr_word_matches}
    fr_diacritic_extra = sum(
        1 for m in _FRENCH_DIACRITIC_WORD.finditer(question) if (m.start(), m.end()) not in fr_spans
    )
    french = 2 * len(fr_word_matches) + fr_diacritic_extra
    english = 2 * len(_ENGLISH_WORDS.findall(question))
    if french == 0 and english == 0:
        return default, False
    if english > french:
        return "en", True
    if french > english:
        return "fr", True
    return default, False


@cache
def load_texts() -> TextsConfig:
    raw = yaml.safe_load(TEXTS_PATH.read_text(encoding="utf-8")) or {}
    return TextsConfig.model_validate(raw)


@cache
def texts() -> dict[str, Any]:
    return load_texts().model_dump(mode="python")


def notice(name: str, lang: Lang) -> str:
    entry: BilingualText = getattr(load_texts().notices, name)
    return entry.for_lang(lang)


def unindexed_agreement_notice(lang: Lang, agreement: str) -> str:
    """D-033 caveat for a non-indexed Franco-bilateral agreement (SN, CI, ...): the agreement
    label comes from `unindexed_bilateral_agreements` in `sources/regimes.yaml`. Rendered as a
    deterministic notice so it never goes through the citation gate."""
    template = load_texts().notices.unindexed_bilateral_agreement.for_lang(lang)
    return template.format(agreement=agreement)


def response(kind: str, lang: Lang, topic: str | None = None) -> str:
    cfg = load_texts()
    entry: BilingualText = getattr(cfg.responses, kind)
    template = entry.for_lang(lang)
    topic_entry = cfg.topics.get(topic or "")
    label = topic_entry.for_lang(lang) if topic_entry is not None else (topic or "")
    return template.format(topic=label)


def handoff_links(topic: str | None, lang: Lang) -> list[dict[str, str]]:
    """Official institutional recourse links shown on urgent handoffs: topic-specific
    entries first (when the topic has any), then the shared default ones, deduplicated
    by URL while preserving order."""
    cfg_links = load_texts().handoff_links
    entries: list[HandoffLinkEntry] = []
    for key in (topic, "default"):
        if key and key in cfg_links:
            entries.extend(cfg_links[key])
    links: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in entries:
        if entry.url in seen:
            continue
        seen.add(entry.url)
        links.append({"label": entry.label(lang), "url": entry.url})
    return links
