"""Data-driven source precedence (D-009, D-029) and ordering of retrieved sources.

Regimes are declared in `sources/regimes.yaml` (e.g. `general`, `algerian_1968`, `tunisian_1988`,
`moroccan_1987`, `eu_eea_swiss`). For a treaty regime:

- residence rights (which permit, conditions, work rights, duration) are governed by the
  applicable bilateral agreement (complete exclusivity for Algeria under the 1968 agreement and
  Conseil d'État, 2 March 2026, n° 500835; partial exclusivity for Tunisia 1988 / Morocco 1987):
  treaty and case law come first, then regime-specific fact sheets, then general sources;
- general procedure (where and how to apply, online service, documents, fees, deadlines not set
  by the agreement) follows the general rules: regime-specific and general fact sheets and CESEDA
  come first.

`unindexed_bilateral_agreements` (D-033) lists countries with a Franco-bilateral residence/work
agreement that PermiPath does NOT index (outside DZ/TN/MA and EU/EEA/CH): for those, the general
CESEDA sources govern and the decision carries the agreement's factual label so answers and
verdicts state the caveat instead of assuming CESEDA applies unchanged. No clause of an unindexed
agreement is ever stated (AGENTS.md, rule 6).

The topic is `rights` unless the question carries an explicit procedural marker — or the
LLM-extracted `intent_topic` overrides the regex fallback via `decide(topic_override=...)`;
when in doubt a bilateral agreement is presented first, never silently replaced by a CESEDA
rule.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

Topic = Literal["rights", "procedure"]
Governing = Literal["agreement", "general"]
Exclusivity = Literal["general", "complete", "partial", "eu_free_movement"]


def _default_regimes_path() -> Path:
    here = Path(__file__).resolve()
    for parent in (here.parents[1], here.parents[2]):
        candidate = parent / "sources" / "regimes.yaml"
        if candidate.is_file():
            return candidate
    return here.parents[2] / "sources" / "regimes.yaml"


REGIMES_PATH = _default_regimes_path()

_PROCEDURE = re.compile(
    r"\b(où|ou\s+(?:d[ée]poser|faire|demander|envoyer|s['\u2019]adresser|aller|prendre|retirer|"
    r"valider|trouver)|where|en ligne|online|anef|internet|t[ée]l[ée]service|d[ée]poser|submit|"
    r"documents?|pi[èe]ces|justificatifs?|co[ûu]t|fees?|timbres?|tax(e|es)?|"
    r"rendez-vous|appointment|which office|quel(le)? (pr[ée]fecture|guichet))\b",
    re.IGNORECASE,
)

_NON_APPLICABLE_PATTERNS: dict[str, re.Pattern[str]] = {
    "talent": re.compile(r"\btalent\b", re.IGNORECASE),
    "talent_salarie_qualifie": re.compile(r"\btalent\b", re.IGNORECASE),
    "talent_chercheur": re.compile(
        r"\btalent\b|\bchercheurs?\b(?!\s+d['\u2019]emploi)|\bresearcher\b"
        r"|convention d['\u2019]accueil|hosting agreement",
        re.IGNORECASE,
    ),
    "talent_famille": re.compile(
        r"\btalent\b|famille accompagnante",
        re.IGNORECASE,
    ),
    "carte_bleue_europeenne": re.compile(r"carte bleue|blue card", re.IGNORECASE),
    "rece": re.compile(
        r"\brece\b|recherche d['\u2019]emploi|cr[ée]ation d['\u2019]entreprise|job[- ]search",
        re.IGNORECASE,
    ),
    "csp_etudiant": re.compile(r"pluriannuel|multi-year|\bcsp\b", re.IGNORECASE),
    "csp_salarie": re.compile(r"pluriannuel|multi-year|\bcsp\b", re.IGNORECASE),
    "cr_ld_ue": re.compile(
        r"longue dur[ée]e\s*[-\u2011\u2013]?\s*ue\b"
        r"|carte de r[ée]sident[^\n.;?!]{0,40}longue dur[ée]e"
        r"|long-term(?:\s+eu)?\s+residen"
        r"|\b(?:c?r)?ld-?ue\b",
        re.IGNORECASE,
    ),
}


GOVERNING_CANDIDATES = 3
CASE_LAW_CANDIDATES = 2
PARTIAL_TREATY_CANDIDATES = 20
"""When a bilateral agreement governs, the best chunks of the agreement (`treaty`) and `case_law`
are retrieved separately and merged, so neither crowds out the other and both are in the pool even
when the hybrid ranking misses them."""


class RegimeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    label: str
    nationality_scope: str = Field(pattern=r"^[a-z0-9_]+$")
    exclusivity: Exclusivity
    iso_codes: tuple[str, ...] = ()
    treaty_source_ids: tuple[str, ...] = ()
    non_applicable_permits: tuple[str, ...] = ()
    notice_key: str | None = None
    residual_clause_source_id: str | None = None
    governed_domains: tuple[str, ...] = ()
    """Content domains the regime governs (`immigration`, `labor`, `civil_status`, ...).
    Empty = all domains. When the runtime-inferred question `domain` is outside this list,
    the regime does not govern and precedence falls back to `general` (Batch 3)."""


class RegimesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int = Field(ge=1)
    regimes: tuple[RegimeSpec, ...]
    unindexed_bilateral_agreements: dict[str, str] = Field(default_factory=dict)
    """ISO alpha-2 code -> factual label of a France-<country> bilateral residence/work
    agreement that is NOT indexed in PermiPath's sources (D-033)."""

    @field_validator("unindexed_bilateral_agreements")
    @classmethod
    def _iso_alpha2_keys(cls, value: dict[str, str]) -> dict[str, str]:
        checked: dict[str, str] = {}
        for code, label in value.items():
            if not re.fullmatch(r"[A-Za-z]{2}", code):
                raise ValueError(f"not an ISO alpha-2 code: {code!r}")
            if not label.strip():
                raise ValueError(f"empty agreement label for {code!r}")
            checked[code.upper()] = label
        return checked


@lru_cache(maxsize=1)
def _load_regimes_config(path: Path = REGIMES_PATH) -> RegimesConfig:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return RegimesConfig.model_validate(data)


@lru_cache(maxsize=1)
def load_regimes(path: Path = REGIMES_PATH) -> dict[str, RegimeSpec]:
    return {r.id: r for r in _load_regimes_config(path).regimes}


def get_regime(regime_id: str) -> RegimeSpec:
    regimes = load_regimes()
    return regimes.get(regime_id, regimes["general"])


def regime_for_iso(iso_code: str) -> RegimeSpec | None:
    code = iso_code.strip().upper()
    if len(code) != 2:
        return None
    for regime in load_regimes().values():
        if code in regime.iso_codes:
            return regime
    return None


def regime_governs_domain(regime: RegimeSpec, domain: str | None) -> bool:
    """False when `domain` is set and the regime declares a non-empty `governed_domains`
    list that does not contain it (empty list = the regime governs all domains)."""

    return domain is None or not regime.governed_domains or domain in regime.governed_domains


def unindexed_agreement_for_iso(iso: str | None) -> str | None:
    """Factual label of the France-<country> bilateral residence/work agreement that is NOT
    indexed in PermiPath's sources, or None. Only countries outside the indexed DZ/TN/MA
    and EU/EEA/CH regimes carry one (`sources/regimes.yaml`, D-033)."""
    if not iso:
        return None
    code = iso.strip().upper()
    if len(code) != 2 or regime_for_iso(code) is not None:
        return None
    return _load_regimes_config().unindexed_bilateral_agreements.get(code)


class Ranked(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def source_type(self) -> str: ...

    @property
    def nationality_scope(self) -> str: ...


@dataclass(frozen=True)
class PrecedenceDecision:
    governing: Governing
    topic: Topic | None
    """None when the question falls under the general CESEDA regime."""
    regime_id: str = "general"
    nationality_scope: str = "all"
    unindexed_agreement: str | None = None
    """Factual label of a France-<country> bilateral residence/work agreement that is not
    indexed in PermiPath's sources (D-033); set only under the general regime, so answers
    state the caveat instead of silently applying CESEDA unchanged."""
    asks_non_applicable: bool = False
    """True when the question names a CESEDA permit category the regime's agreement does not
    provide (e.g. RECE or passeport talent for an Algerian national): residence rights then
    always govern, even if the phrasing uses procedural words."""
    exclusivity: Literal["complete", "partial", "none"] = "none"
    """Treaty exclusivity of the matched regime (from `sources/regimes.yaml`): "complete"
    (e.g. Algerian 1968), "partial" (Tunisian 1988 / Moroccan 1987), or "none" when no treaty
    regime governs. Drives the per-treaty cap in `rag.search.diversify`."""


def topic_of(question: str) -> Topic:
    return "procedure" if _PROCEDURE.search(question) else "rights"


def _asks_non_applicable_permit(question: str, regime: RegimeSpec) -> bool:
    """True when the question names a CESEDA permit listed in `regime.non_applicable_permits`."""
    return any(
        (pat := _NON_APPLICABLE_PATTERNS.get(permit)) is not None and pat.search(question)
        for permit in regime.non_applicable_permits
    )


def decide(
    question: str,
    algerian: bool = False,
    *,
    regime_id: str | None = None,
    nationality_iso: str | None = None,
    topic_override: Topic | None = None,
    domain: str | None = None,
) -> PrecedenceDecision:
    """`topic_override` (the LLM-extracted `intent_topic`) replaces the regex `topic_of`
    fallback; a complete-exclusivity `non_applicable_permits` question still forces
    `"rights"` so an absent CESEDA permit is answered from the agreement.

    `domain` (the runtime-inferred question domain) gates the regime: when the regime
    declares a non-empty `governed_domains` list that does not contain `domain`, the
    regime does not govern and precedence falls back to `general` (e.g. a naturalisation
    question under the Algerian agreement, which governs only immigration/labor)."""
    resolved_id = (
        regime_id if regime_id is not None else ("algerian_1968" if algerian else "general")
    )
    regime = get_regime(resolved_id)
    if not regime_governs_domain(regime, domain):
        return PrecedenceDecision("general", None, "general", "all")
    if regime.exclusivity == "general":
        # Outside the indexed regimes, an unindexed bilateral agreement never changes which
        # sources govern; it only adds the caveat carried on the decision (D-033).
        return PrecedenceDecision(
            "general",
            None,
            regime.id,
            regime.nationality_scope,
            unindexed_agreement_for_iso(nationality_iso),
        )
    # Complete exclusivity: when a question asks about a CESEDA permit with no treaty
    # equivalent (e.g. RECE or passeport talent for an Algerian national), residence rights
    # under the agreement always govern, even if the phrasing uses procedural words.
    non_applicable = regime.exclusivity == "complete" and _asks_non_applicable_permit(
        question, regime
    )
    topic: Topic = "rights" if non_applicable else (topic_override or topic_of(question))
    if regime.exclusivity in ("complete", "partial"):
        governing: Governing = "agreement" if topic == "rights" else "general"
        return PrecedenceDecision(
            governing,
            topic,
            regime.id,
            regime.nationality_scope,
            asks_non_applicable=non_applicable,
            exclusivity=regime.exclusivity,
        )
    # eu_free_movement: EU/EEA rules and directives govern without a bilateral treaty fetch.
    return PrecedenceDecision("general", topic, regime.id, regime.nationality_scope)


def _priority(chunk: Ranked, decision: PrecedenceDecision) -> int:
    if decision.topic is None:
        return 0
    scope = decision.nationality_scope
    if decision.governing == "agreement":
        if chunk.source_type == "treaty":
            return 0
        if chunk.source_type == "case_law":
            return 1
        return 2 if chunk.nationality_scope == scope else 3
    if decision.regime_id == "eu_eea_swiss":
        if chunk.source_type == "eu_directive" or chunk.nationality_scope == scope:
            return 0
        return 1 if chunk.source_type == "fact_sheet" else 2
    # procedure under a treaty regime: regime-specific sheets, then general sheets and CESEDA,
    # then the agreement (still shown: it sets which title is requested).
    if chunk.source_type == "fact_sheet":
        return 0 if chunk.nationality_scope == scope else 1
    return 2 if chunk.source_type == "law" else 3


def merge[T: Ranked](chunks: Sequence[T], extra: Sequence[T]) -> list[T]:
    """`chunks` followed by the chunks of `extra` not already present (by id)."""
    seen = {c.id for c in chunks}
    return [*chunks, *(c for c in extra if c.id not in seen)]


def order[T: Ranked](chunks: Sequence[T], decision: PrecedenceDecision) -> list[T]:
    """Stable reorder by precedence priority; retrieval order is kept within a priority."""
    return [
        c for _, c in sorted(enumerate(chunks), key=lambda p: (_priority(p[1], decision), p[0]))
    ]
