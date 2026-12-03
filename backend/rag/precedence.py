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

The topic is `rights` unless the question carries an explicit procedural marker; when in doubt
a bilateral agreement is presented first, never silently replaced by a CESEDA rule.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field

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
    r"\b(o[ùu]|where|en ligne|online|anef|internet|t[ée]l[ée]service|d[ée]poser|submit|"
    r"documents?|pi[èe]ces|justificatifs?|co[ûu]t|fees?|timbres?|tax(e|es)?|"
    r"rendez-vous|appointment|which office|quel(le)? (pr[ée]fecture|guichet))\b",
    re.IGNORECASE,
)

AGREEMENT_FIRST = ("treaty", "case_law")
GOVERNING_CANDIDATES = 3
CASE_LAW_CANDIDATES = 1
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


class RegimesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int = Field(ge=1)
    regimes: tuple[RegimeSpec, ...]


@lru_cache(maxsize=1)
def load_regimes(path: Path = REGIMES_PATH) -> dict[str, RegimeSpec]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    config = RegimesConfig.model_validate(data)
    return {r.id: r for r in config.regimes}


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


def topic_of(question: str) -> Topic:
    return "procedure" if _PROCEDURE.search(question) else "rights"


def decide(
    question: str,
    algerian: bool = False,
    *,
    regime_id: str | None = None,
) -> PrecedenceDecision:
    resolved_id = (
        regime_id if regime_id is not None else ("algerian_1968" if algerian else "general")
    )
    regime = get_regime(resolved_id)
    if regime.exclusivity == "general":
        return PrecedenceDecision("general", None, regime.id, regime.nationality_scope)
    topic = topic_of(question)
    if regime.exclusivity in ("complete", "partial"):
        governing: Governing = "agreement" if topic == "rights" else "general"
        return PrecedenceDecision(governing, topic, regime.id, regime.nationality_scope)
    # eu_free_movement: EU/EEA rules and directives govern without a bilateral treaty fetch.
    return PrecedenceDecision("general", topic, regime.id, regime.nationality_scope)


def _priority(chunk: Ranked, decision: PrecedenceDecision) -> int:
    if decision.topic is None:
        return 0
    scope = decision.nationality_scope
    if decision.governing == "agreement":
        if chunk.source_type in AGREEMENT_FIRST:
            return 0
        return 1 if chunk.nationality_scope == scope else 2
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
