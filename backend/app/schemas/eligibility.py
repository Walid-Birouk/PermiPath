"""Schemas of `POST /eligibility/check`: machine-readable eligibility verdicts (Phase 3, D-030).

The request is strict (`extra="forbid"`): it is a B2B contract, so unknown fields are rejected
instead of silently ignored. Salary is required (at least one of annual/monthly) and normalised
to an annual gross figure; figures are never invented by the endpoint (AGENTS.md, rule 6) —
every threshold in the response comes from the deterministic tools or a cited source.

Permit ids (`recommended_permit`) are the canonical rules-table ids (`cst_salarie`,
`cst_travailleur_temporaire`, `cr_salarie`, `talent_salarie_qualifie`,
`carte_bleue_europeenne`), never new names.
"""

from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from guardrails.injection import detect_injection, normalise_text
from guardrails.scope import IMMUTABLE_REFUSE

Lang = Literal["fr", "en"]
Verdict = Literal["eligible", "conditional", "ineligible", "needs_review"]
CheckName = Literal["salary", "tension", "employer", "local_office"]
CheckStatus = Literal["pass", "fail", "not_listed", "unavailable", "skipped"]
Exclusivity = Literal["general", "complete", "partial", "eu_free_movement"]

NationalityCode = Annotated[str, Field(pattern=r"^[A-Za-z]{2}$")]
RomeCode = Annotated[str | None, Field(default=None, pattern=r"^[A-Na-n]\d{4}$")]
Siren = Annotated[str | None, Field(default=None, pattern=r"^\d{9}$")]


class EligibilityRequest(BaseModel):
    """One structured eligibility check: a job offer held by a foreign national in France."""

    model_config = ConfigDict(extra="forbid")

    nationality: NationalityCode = Field(description="ISO-3166 alpha-2 country code.")
    current_status: Literal["student", "rece", "abroad", "other"] = Field(
        description="Current situation: student permit, job-search/business permit (RECE),"
        " still abroad (recruitment from abroad), other."
    )
    contract_type: Literal["cdi", "cdd"] | None = Field(
        default=None,
        description="Type of the work contract: CDI (open-ended) or CDD (fixed-term);"
        " a CDD under general CESEDA points at `cst_travailleur_temporaire`.",
    )
    diploma_level: Literal["licence", "master", "doctorate", "other"] | None = None
    gross_salary_annual: float | None = Field(
        default=None, gt=0, le=5_000_000, description="Gross annual salary in EUR."
    )
    gross_salary_monthly: float | None = Field(
        default=None, gt=0, le=500_000, description="Gross monthly salary in EUR."
    )
    job_title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)
    ]
    rome_code: RomeCode = Field(default=None, description="Optional 5-character ROME code.")
    location: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)
    ] = Field(description="French city, postal code or region where the applicant lives.")
    employer_siren: Siren = Field(default=None, description="Optional 9-digit employer SIREN.")
    lang: Lang = "fr"

    @field_validator("job_title", "location")
    @classmethod
    def _reject_injection(cls, value: str) -> str:
        """Free-text fields are screened at validation (rule 10): prompt injection and
        immutable-refuse patterns are rejected with a 422 before `guard.admit`, before any
        deterministic tool or DB query, and before any model call."""
        normalised = normalise_text(value)
        if detect_injection(normalised).flagged:
            raise ValueError("prompt injection detected")
        for pattern in IMMUTABLE_REFUSE.values():
            if pattern.search(normalised):
                raise ValueError("disallowed request content")
        return value

    @model_validator(mode="after")
    def _require_salary(self) -> "EligibilityRequest":
        if self.gross_salary_annual is None and self.gross_salary_monthly is None:
            raise ValueError(
                "at least one of gross_salary_annual or gross_salary_monthly is required"
            )
        return self

    @property
    def salary_annual_eur(self) -> float:
        """The offer normalised to an annual gross figure; an explicit annual value wins over
        a monthly one (no cross-field error: the caller may send a rounded monthly figure)."""
        if self.gross_salary_annual is not None:
            return round(self.gross_salary_annual, 2)
        assert self.gross_salary_monthly is not None  # enforced by the validator above
        return round(self.gross_salary_monthly * 12.0, 2)


class RegimeOut(BaseModel):
    code: str = Field(description="Regime id from `sources/regimes.yaml` (e.g. `algerian_1968`).")
    label: str
    treaty_override: Exclusivity = Field(
        description="How the regime overrides CESEDA: complete/partial treaty exclusivity, EU"
        " free movement, or the general CESEDA regime."
    )


class CheckOut(BaseModel):
    name: CheckName
    status: CheckStatus
    data: dict[str, Any] = Field(
        default_factory=dict,
        description="Quarantined deterministic-tool payload behind this check (never raw"
        " upstream responses).",
    )


class CitationOut(BaseModel):
    n: int
    ref: str = Field(description="Article-level source reference, e.g. `treaty:...:article-7`.")
    title: str
    url: str
    source_type: str
    authority: str
    in_force_date: str = Field(description="Date the cited texts were taken as in force.")
    checked_at: str | None = None
    rule: str | None = Field(default=None, description="Rules-table row behind this source.")


class SummarySentenceOut(BaseModel):
    text: str = Field(
        description="One citation-gated summary sentence, verbatim (no citation markers)."
    )
    citations: list[int] = Field(
        default_factory=list,
        description="1-based numbers of the entries in `citations` supporting this"
        " sentence, in citation order; the UI renders them as inline badges.",
    )


class EligibilityResponse(BaseModel):
    regime: RegimeOut
    verdict: Verdict
    recommended_permit: str | None = Field(
        default=None,
        description="Canonical permit id from the rules table, or null when no CESEDA permit"
        " applies (EU free movement) or the requested permit has no treaty equivalent.",
    )
    non_applicable_permits: list[str] = Field(
        default_factory=list,
        description="CESEDA permits the offer would qualify for but that the governing"
        " treaty has no equivalent for (e.g. `talent_salarie_qualifie` for an Algerian"
        " national): named explicitly, never put in `recommended_permit`.",
    )
    caveats: list[str] = Field(
        default_factory=list,
        description="Factual caveats qualifying the verdict, e.g. that a bilateral"
        " agreement between France and the applicant's country exists but is not indexed"
        " in PermiPath's sources, so the verdict relies on the general CESEDA rules"
        " (D-033). Never legal advice and never a clause of an unindexed agreement.",
    )
    checks: list[CheckOut] = Field(min_length=4, max_length=4)
    summary: str = Field(
        description="Citation-gated grounded summary with inline `[n]` citation markers"
        " (numbers matching `citations`); empty when no supported sentence could be"
        " produced. Kept for backwards compatibility — prefer `summary_sentences`."
    )
    summary_sentences: list[SummarySentenceOut] = Field(
        default_factory=list,
        description="The same grounded summary, sentence by sentence, each with the"
        " 1-based numbers of its sources in `citations`.",
    )
    citations: list[CitationOut] = Field(description="Sources of `summary`, article level.")
    in_force_as_of: str
    disclaimer: str
