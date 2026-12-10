"""`POST /eligibility/check`: structured, machine-readable eligibility verdicts (D-030).

One engine, two surfaces: this endpoint reuses the same building blocks as `POST /ask` —
regime resolution from `sources/regimes.yaml`, the same deterministic zero-auth tools, the same
hybrid retrieval with data-driven precedence and the same citation gating — but returns a
schema-stable verdict instead of a conversational answer.

Privacy (AGENTS.md, rule 5): nothing of the request is ever logged. The operational log row and
the `log.info` line carry only `brand_id`, the governing regime, the verdict, latency and token
counts — never the SIREN, the salary, the location, the job title or the raw payload.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from functools import cache
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request

from app.ask import (
    CircuitBreaker,
    QueryLogger,
    api_engine,
    client_ip,
    get_breaker,
    get_guard,
    get_query_logger,
)
from app.brands import Brand, get_brand
from app.config import get_settings
from app.limits import Guard
from app.locations import (
    LocationSearcher,
    ResolvedLocation,
    get_location_searcher,
    resolve_location_text,
)
from app.schemas.eligibility import (
    CheckOut,
    CitationOut,
    EligibilityRequest,
    EligibilityResponse,
    RegimeOut,
    SummarySentenceOut,
    Verdict,
)
from guardrails.pii import scrub_pii
from guardrails.texts import notice
from ingestion.annuaire.client import LocalOffice
from rag.answer import Answerer
from rag.citations import AnswerSentence, CheckedAnswer, check
from rag.faithfulness import citable_texts
from rag.graph import EmployerToolProto, SalaryToolProto, TensionToolProto
from rag.local_office import LocalOfficeLookup, office_to_dict
from rag.precedence import RegimeSpec, get_regime, regime_for_iso, unindexed_agreement_for_iso
from rag.retrieval import RetrievedChunk
from rag.rules import RuleRow, RulesLookup, scoped_lookup
from rag.search import Retriever, search
from tools.employer import EmployerLookupInput
from tools.runtime import ToolFact, ToolOutput
from tools.salary import SalaryThresholdInput
from tools.tension import JobTensionInput

log = logging.getLogger(__name__)
router = APIRouter()

_INTENT_FR = {
    "student": "changement de statut vers salarié",
    "rece": "changement de statut vers salarié",
    "abroad": "embauche depuis l'étranger d'un salarié étranger, autorisation de travail",
    "other": "changement de statut vers salarié",
}
"""What the check is about: a hire from abroad is an introduction, not a change of status."""

_STATUS_FR = {
    "student": "étudiant en changement de statut vers salarié",
    "rece": "titulaire de la carte de recherche d'emploi / création d'entreprise",
    "abroad": "ressortissant étranger à recruter depuis l'étranger",
    "other": "ressortissant étranger",
}
"""Retrieval is French (`french` tsvector config), so the internal query is French too."""

_TALENT_PERMITS = ("master", "doctorate")
"""Diploma levels that, with a qualifying salary, point at `talent - salarié qualifié`."""

_BLUE_CARD_DIPLOMAS = ("licence", "master", "doctorate")
"""Diploma levels standing for at least 3 years of higher education, the academic route to
the EU Blue Card (F16922: "diplôme sanctionnant au moins 3 années d'études supérieures");
the 5-year professional-experience route cannot be verified from the request."""

_UNINDEXED_CAVEAT: dict[Literal["fr", "en"], str] = {
    "fr": (
        "Un accord bilatéral entre la France et votre pays ({agreement}) existe mais n'est "
        "pas indexé dans les sources de PermiPath : ce verdict repose sur les règles "
        "générales du CESEDA, sans vérification des éventuelles dispositions de cet accord."
    ),
    "en": (
        "A bilateral agreement between France and your country ({agreement}) exists but is "
        "not indexed in PermiPath's sources: this verdict relies on the general CESEDA "
        "rules, without checking possible provisions of that agreement."
    ),
}
"""Factual caveat for a non-indexed Franco-bilateral agreement (D-033): states the
agreement's existence and that it was not checked — never a clause, figure or deadline
(AGENTS.md, rule 6)."""


@dataclass(frozen=True)
class EligibilityDeps:
    """Injectable dependencies; every path is testable with fakes (like `rag.graph.Deps`)."""

    retriever: Retriever
    answerer: Answerer
    fallback_answerer: Answerer | None = None
    """Optional fallback answerer used when the primary one raises (D-033)."""
    rules: RulesLookup | None = None
    salary_tool: SalaryToolProto | None = None
    employer_tool: EmployerToolProto | None = None
    tension_tool: TensionToolProto | None = None
    local_office: LocalOfficeLookup | None = None
    location_searcher: LocationSearcher | None = None


@dataclass(frozen=True)
class CheckResult:
    response: EligibilityResponse
    prompt_tokens: int
    completion_tokens: int
    chunk_ids: list[str]
    """Retrieved chunk ids, for the metadata-only query log (never any request text)."""
    embedding_tokens: int = 0
    model: str | None = None


class EligibilityEngine:
    def __init__(self, deps: EligibilityDeps) -> None:
        self.deps = deps

    def check(self, request: EligibilityRequest, on: date) -> CheckResult:
        return run_check(self.deps, request, on)


def _safe[T](fn: Callable[[], T | None]) -> T | None:
    """Run one deterministic tool; an upstream outage degrades to `None` (status
    `unavailable`), never a failed request — the tools carry their own breakers."""
    try:
        return fn()
    except Exception:
        return None


def _retrieval_query(request: EligibilityRequest, regime: RegimeSpec) -> str:
    """A figure-free French retrieval query built from the structured input. `EligibilityRequest`
    already rejects prompt-injection and immutable-refuse patterns at validation, before any
    model call; this query is scrubbed for PII (`scrub_pii`) like any free-text input (rule 5)."""
    parts = [
        _INTENT_FR[request.current_status],
        _STATUS_FR[request.current_status],
        request.job_title,
        request.location,
    ]
    if request.contract_type == "cdd":
        parts.append("contrat à durée déterminée (CDD), travailleur temporaire")
    elif request.contract_type == "cdi":
        parts.append("contrat à durée indéterminée (CDI)")
    if regime.exclusivity in ("complete", "partial"):
        parts.append(regime.label)
    return scrub_pii(", ".join(p for p in parts if p)).text


def _salary_check(out: ToolOutput | None) -> CheckOut:
    if out is None:
        return CheckOut(name="salary", status="unavailable", data={})
    meets_smic = bool(out.card["thresholds"]["smic_salarie"]["meets"])
    return CheckOut(name="salary", status="pass" if meets_smic else "fail", data=dict(out.card))


def _tension_check(request: EligibilityRequest, out: ToolOutput | None) -> CheckOut:
    if out is None:
        return CheckOut(name="tension", status="unavailable", data={})
    card = out.card
    in_tension = (
        bool(card.get("in_tension"))
        if card.get("mode") == "exact_rome"
        else int(card.get("match_count", 0)) > 0
    )
    # `fail` is reserved for hard disqualifiers (below-SMIC salary, inactive employer); a
    # job simply absent from the shortage list is `not_listed`, not a disqualification.
    return CheckOut(name="tension", status="pass" if in_tension else "not_listed", data=dict(card))


def _employer_check(request: EligibilityRequest, out: ToolOutput | None) -> CheckOut:
    if request.employer_siren is None:
        return CheckOut(name="employer", status="skipped", data={})
    if out is None:
        return CheckOut(name="employer", status="unavailable", data={})
    if out.card.get("found") is False:
        # Valid HTTP 200 with no SIRENE match: a distinct outcome from an outage
        # (`unavailable`) — the SIREN is simply not in the registry.
        return CheckOut(
            name="employer",
            status="not_listed",
            data={k: v for k, v in out.card.items() if v is not None},
        )
    is_active = bool(out.card.get("is_active"))
    return CheckOut(name="employer", status="pass" if is_active else "fail", data=dict(out.card))


def _office_check(resolved: ResolvedLocation | None, office: LocalOffice | None) -> CheckOut:
    if resolved is None or resolved.commune_code is None:
        return CheckOut(name="local_office", status="skipped", data={})
    if office is None:
        return CheckOut(name="local_office", status="unavailable", data={})
    return CheckOut(name="local_office", status="pass", data=office_to_dict(office))


def _qualifies_talent(request: EligibilityRequest, salary: CheckOut) -> bool:
    """A talent - salarié qualifié recommendation needs both the qualifying salary AND a
    master/doctorate-level diploma — a high salary alone is not enough."""
    thresholds = salary.data.get("thresholds", {})
    meets_talent = bool(thresholds.get("talent_salarie_qualifie", {}).get("meets"))
    return meets_talent and request.diploma_level in _TALENT_PERMITS


def _qualifies_blue_card(request: EligibilityRequest, salary: CheckOut) -> bool:
    """The EU Blue Card needs the qualifying salary AND a diploma standing for at least
    3 years of higher education (F16922); the professional-experience route is not
    verifiable from the request, so it never upgrades the recommendation."""
    thresholds = salary.data.get("thresholds", {})
    meets_blue_card = bool(thresholds.get("carte_bleue_europeenne", {}).get("meets"))
    return meets_blue_card and request.diploma_level in _BLUE_CARD_DIPLOMAS


def _recommended_permit(
    regime: RegimeSpec, request: EligibilityRequest, salary: CheckOut
) -> str | None:
    """Canonical rules-table permit id (AGENTS.md, rule 6: no invented names or figures)."""
    if regime.exclusivity == "eu_free_movement":
        return None
    if regime.exclusivity == "complete":
        # Franco-Algerian agreement: only agreement titles exist, so the recommendation is
        # always the agreement's `cr_salarie`; a CESEDA permit with no agreement equivalent
        # is named as such (never transposed) in `non_applicable_permits`.
        return "cr_salarie"
    if _qualifies_blue_card(request, salary):
        return "carte_bleue_europeenne"
    if _qualifies_talent(request, salary):
        return "talent_salarie_qualifie"
    if request.contract_type == "cdd":
        # Under general CESEDA a fixed-term contract maps to the `travailleur temporaire`
        # card (F15898); treaty regimes keep their own title above.
        return "cst_travailleur_temporaire"
    return "cst_salarie"


def _non_applicable_permits(
    regime: RegimeSpec, request: EligibilityRequest, salary: CheckOut
) -> list[str]:
    """CESEDA permits the offer qualifies for but the treaty has no equivalent for; named
    explicitly, never put in `recommended_permit` (AGENTS.md, bilateral regimes)."""
    if regime.exclusivity != "complete":
        return []
    qualifying = []
    if _qualifies_blue_card(request, salary):
        qualifying.append("carte_bleue_europeenne")
    if _qualifies_talent(request, salary):
        qualifying.append("talent_salarie_qualifie")
    return [p for p in qualifying if p in regime.non_applicable_permits]


def _verdict(
    regime: RegimeSpec,
    request: EligibilityRequest,
    recommended_permit: str | None,
    checks: dict[str, CheckOut],
    non_applicable: list[str],
) -> Verdict:
    """Deterministic mapping from the check outcomes to the verdict; conservative by design."""
    if regime.exclusivity == "eu_free_movement":
        # Free movement needs no permit, but the applicable hard checks still gate the
        # verdict: the response must never pair `eligible` with a `fail` check.
        if checks["salary"].status == "fail":
            return "ineligible"
        if checks["employer"].status == "fail":
            return "ineligible"
        if checks["salary"].status == "unavailable":
            return "needs_review"
        return "eligible"
    if request.current_status == "other":
        # An unclassifiable situation cannot be evaluated deterministically.
        return "needs_review"
    # A hire from abroad (`abroad`) is evaluated by the same deterministic ladder as a
    # change of status: Blue Card / talent thresholds, shortage job, SMIC, active employer.
    if non_applicable:
        # e.g. `talent` or the Blue Card for an Algerian national: the agreement has no
        # equivalent; the case needs a human/advisor review, never a silent CESEDA
        # transposition.
        return "needs_review"
    if checks["salary"].status == "fail":
        return "ineligible"
    if checks["employer"].status == "fail":
        return "ineligible"
    if checks["salary"].status == "unavailable":
        return "needs_review"
    if regime.exclusivity in ("complete", "partial"):
        # A bilateral agreement governs residence rights; the deterministic CESEDA-based
        # checks cannot conclude alone, so the verdict stays conditional on the agreement's
        # own conditions, as retrieved and cited in the summary.
        return "conditional"
    if checks["tension"].status == "pass":
        return "eligible"
    thresholds = checks["salary"].data.get("thresholds", {})
    if request.current_status == "rece" and thresholds.get("rece_master_exemption", {}).get(
        "meets"
    ):
        # General CESEDA regime: a RECE holder who meets the master-exemption threshold is
        # admissible to `salarié` without a shortage job.
        return "eligible"
    if _qualifies_blue_card(request, checks["salary"]):
        # The Blue Card conditions are fully met: qualifying salary and a diploma of at
        # least 3 years of higher education (F16922) — no shortage job is required.
        return "eligible"
    if _qualifies_talent(request, checks["salary"]):
        # A qualifying salary alone is not enough: the talent threshold also requires a
        # master/doctorate-level diploma.
        return "eligible"
    return "conditional"


def _cited_summary(
    checked: CheckedAnswer,
    chunks: list[RetrievedChunk],
    rules: list[RuleRow],
    tool_outputs: list[ToolOutput],
    on: date,
) -> tuple[list[CitationOut], list[SummarySentenceOut], str]:
    """Article-level sources of the kept sentences, numbered in order of first citation,
    plus the per-sentence structure (`text` + the 1-based numbers of its sources) and the
    flat `summary` with matching inline `[n]` markers for backwards compatibility —
    every number maps 1:1 to `citations`, so the UI can render clickable badges."""
    by_id = {c.id: c for c in chunks}
    by_rule = {r.ref: r for r in rules}
    tool_by_fact = {f"tool:{f.id}": (f, o.tool_name) for o in tool_outputs for f in o.facts}
    numbers: dict[str, int] = {}
    out: list[CitationOut] = []
    sentence_numbers: list[list[int]] = []
    for sentence in checked.kept:
        seen_in_sentence: dict[int, None] = {}
        for cited in sentence.chunk_ids:
            rule = by_rule.get(cited)
            tool_entry = tool_by_fact.get(cited)
            chunk = by_id.get(cited)
            if rule is not None:
                ref, title, url, source_type = (
                    rule.source_ref,
                    rule.source_title,
                    rule.url,
                    rule.source_type,
                )
                checked_at = (
                    rule.source_checked_at.date().isoformat() if rule.source_checked_at else None
                )
                rule_id: str | None = rule.id
            elif tool_entry is not None:
                fact, tool_name = tool_entry
                ref = f"tool:{tool_name}"
                title, url, source_type = fact.source_name, fact.source_url, "tool"
                checked_at = fact.fetched_at
                rule_id = None
            elif chunk is not None:
                ref, title, url, source_type = (
                    chunk.source_ref,
                    chunk.title,
                    chunk.url,
                    chunk.source_type,
                )
                checked_at = chunk.fetched_at.date().isoformat() if chunk.fetched_at else None
                rule_id = None
            else:
                continue
            if ref not in numbers:
                numbers[ref] = len(numbers) + 1
                out.append(
                    CitationOut(
                        n=numbers[ref],
                        ref=ref,
                        title=title,
                        url=url,
                        source_type=source_type,
                        authority="official",
                        in_force_date=on.isoformat(),
                        checked_at=checked_at,
                        rule=rule_id,
                    )
                )
            seen_in_sentence[numbers[ref]] = None
        sentence_numbers.append(sorted(seen_in_sentence))
    sentences = [
        SummarySentenceOut(text=sentence.text, citations=nums)
        for sentence, nums in zip(checked.kept, sentence_numbers, strict=True)
    ]
    parts = [
        f"{s.text} {markers}".rstrip()
        if (markers := "".join(f"[{n}]" for n in s.citations))
        else s.text
        for s in sentences
    ]
    return out, sentences, " ".join(parts)


def _tool_fact_fallback(tool_facts: list[ToolFact]) -> list[AnswerSentence]:
    """Figure-safe grounded sentences built from the deterministic tool facts, mirroring the
    `/ask` fallback: tool data still reaches the caller when the model returns no sentence."""
    return [
        AnswerSentence(
            text=f"{fact.label} : {fact.value}.",
            chunk_ids=(f"tool:{fact.id}",),
            style="bullet",
        )
        for fact in tool_facts[:3]
    ]


def run_check(deps: EligibilityDeps, request: EligibilityRequest, on: date) -> CheckResult:
    """The full eligibility flow: regime -> tools -> retrieval -> cited answer -> verdict."""
    regime = regime_for_iso(request.nationality) or get_regime("general")
    algerian = regime.nationality_scope == "algerian"
    # Outside the indexed DZ/TN/MA and EU/EEA/CH regimes, the country may still have a
    # non-indexed Franco-bilateral agreement (D-033): the CESEDA-based checks cannot
    # verify it, so it is carried as a caveat on the verdict and the summary prompt.
    unindexed_agreement = (
        unindexed_agreement_for_iso(request.nationality)
        if regime.exclusivity == "general"
        else None
    )

    resolved = (
        resolve_location_text(request.location, deps.location_searcher)
        if deps.location_searcher is not None
        else None
    )
    region_code = resolved.region_code if resolved is not None else None

    salary_out: ToolOutput | None = None
    if deps.salary_tool is not None:
        salary_tool = deps.salary_tool
        salary_out = _safe(
            lambda: salary_tool.execute(
                SalaryThresholdInput(
                    gross_amount=request.salary_annual_eur,
                    period="annual",
                    # The resolved regime drives threshold applicability: under a complete
                    # bilateral regime (e.g. algerian_1968) CESEDA-only thresholds (talent,
                    # Blue Card, RECE) are flagged `applicable: false`, never transposed.
                    regime_id=regime.id,
                )
            )
        )
    employer_out: ToolOutput | None = None
    if request.employer_siren is not None and deps.employer_tool is not None:
        employer_tool = deps.employer_tool
        employer_out = _safe(
            lambda: employer_tool.execute(EmployerLookupInput(query=request.employer_siren))
        )
    tension_out: ToolOutput | None = None
    if deps.tension_tool is not None:
        tension_tool = deps.tension_tool
        tension_params = (
            JobTensionInput(rome_code=request.rome_code.upper(), region_code=region_code)
            if request.rome_code is not None
            else JobTensionInput(
                mode="search_job", job_query=request.job_title, region_code=region_code
            )
        )
        tension_out = _safe(lambda: tension_tool.execute(tension_params))
    office: LocalOffice | None = None
    if (
        deps.local_office is not None
        and resolved is not None
        and (commune_code := resolved.commune_code) is not None
    ):
        local_office = deps.local_office
        # Same contract as the other tools: an Annuaire outage degrades the check to
        # `unavailable` instead of failing the whole request with a 503.
        office = _safe(lambda: local_office.lookup(commune_code))

    checks = {
        "salary": _salary_check(salary_out),
        "tension": _tension_check(request, tension_out),
        "employer": _employer_check(request, employer_out),
        "local_office": _office_check(resolved, office),
    }
    recommended = _recommended_permit(regime, request, checks["salary"])
    non_applicable = _non_applicable_permits(regime, request, checks["salary"])
    verdict = _verdict(regime, request, recommended, checks, non_applicable)
    caveats: list[str] = []
    if unindexed_agreement is not None:
        caveats.append(_UNINDEXED_CAVEAT[request.lang].format(agreement=unindexed_agreement))
        if verdict == "eligible":
            # An unindexed bilateral agreement may deviate from CESEDA on points the
            # indexed sources cannot verify, so a deterministic `eligible` is
            # conservatively downgraded to `conditional` (D-033).
            verdict = "conditional"

    # Grounded summary: same retrieval, same precedence, same citation gate as `/ask`.
    query = _retrieval_query(request, regime)
    found = search(
        deps.retriever,
        query,
        algerian,
        on,
        regime_id=regime.id if regime.id != "general" else None,
        nationality_iso=request.nationality,
    )
    rules = (
        scoped_lookup(deps.rules, query, algerian, regime.nationality_scope)
        if deps.rules is not None
        else []
    )
    # A `not_listed` employer carries no citable fact: keep it out of the summary's
    # tool outputs so it cannot inject an empty citation or card into the answer.
    tool_outputs = [
        o
        for o in (salary_out, employer_out, tension_out)
        if o is not None and o.card.get("found", True)
    ]
    tool_facts = [f for o in tool_outputs for f in o.facts]
    try:
        draft = deps.answerer.answer(
            query, request.lang, found.chunks, found.decision, rules, (), tool_facts
        )
    except Exception:
        if deps.fallback_answerer is None:
            raise
        log.warning("primary answerer failed; using fallback answerer")
        draft = deps.fallback_answerer.answer(
            query, request.lang, found.chunks, found.decision, rules, (), tool_facts
        )
    citable = citable_texts(found.chunks, rules, request.lang, tool_facts)
    checked = check(draft.sentences, citable)
    if not checked.kept and tool_facts and not draft.declined:
        checked = check(_tool_fact_fallback(tool_facts), citable)

    citations, summary_sentences, summary = _cited_summary(
        checked, found.chunks, rules, tool_outputs, on
    )
    if regime.exclusivity != "eu_free_movement" and verdict != "needs_review" and not citations:
        # No uncited legal determination is ever returned (rule 2): if the model declined
        # or the citation gate dropped every sentence, whatever verdict the deterministic
        # checks produced (`eligible`, `conditional` or `ineligible`) abstains to
        # `needs_review` — the same insufficient-evidence discipline as `/ask`.
        verdict = "needs_review"
    response = EligibilityResponse(
        regime=RegimeOut(code=regime.id, label=regime.label, treaty_override=regime.exclusivity),
        verdict=verdict,
        recommended_permit=recommended,
        non_applicable_permits=non_applicable,
        caveats=caveats,
        checks=[checks["salary"], checks["tension"], checks["employer"], checks["local_office"]],
        summary=summary,
        summary_sentences=summary_sentences,
        citations=citations,
        in_force_as_of=on.isoformat(),
        disclaimer=notice("not_legal_advice", request.lang),
    )
    return CheckResult(
        response=response,
        prompt_tokens=draft.prompt_tokens,
        completion_tokens=draft.completion_tokens,
        chunk_ids=[c.id for c in found.chunks],
        embedding_tokens=found.embedding_tokens,
        model=draft.model or None,
    )


@cache
def _default_engine() -> EligibilityEngine:
    """The API's engine, wired to the database, Mistral and the same tools as `/ask`."""
    from ingestion.annuaire.client import AnnuaireClient
    from rag.answer import MistralAnswerer
    from rag.embeddings import MistralEmbedder
    from rag.local_office import LocalOfficeTool, PostgresOfficeCache
    from rag.retrieval import HybridRetriever
    from rag.rules import RulesTool
    from tools.employer import EmployerLookupTool
    from tools.runtime import PostgresToolCache
    from tools.salary import SalaryThresholdTool, load_salary_thresholds
    from tools.tension import JobTensionTool, PostgresTensionStore

    settings = get_settings()
    if settings.mistral_api_key is None:
        raise RuntimeError("MISTRAL_API_KEY is not set")
    key = settings.mistral_api_key.get_secret_value()
    engine = api_engine()
    tool_cache = PostgresToolCache(engine)
    fallback_answerer = None
    if settings.fallback_answer_model == "deepseek" and settings.deepseek_api_key is not None:
        from rag.answer import DeepSeekAnswerer

        fallback_answerer = DeepSeekAnswerer(settings.deepseek_api_key.get_secret_value())
    deps = EligibilityDeps(
        retriever=HybridRetriever(engine, MistralEmbedder(key)),
        answerer=MistralAnswerer(key),
        fallback_answerer=fallback_answerer,
        rules=RulesTool(engine),
        salary_tool=SalaryThresholdTool(
            cache=tool_cache, thresholds=load_salary_thresholds(engine)
        ),
        employer_tool=EmployerLookupTool(cache=tool_cache),
        tension_tool=JobTensionTool(store=PostgresTensionStore(engine), cache=tool_cache),
        local_office=LocalOfficeTool(AnnuaireClient(), cache=PostgresOfficeCache(engine)),
        location_searcher=get_location_searcher(),
    )
    return EligibilityEngine(deps)


def get_eligibility_engine() -> EligibilityEngine:
    return _default_engine()


def _log_entry(brand_id: str, result: CheckResult, latency_ms: int) -> dict[str, Any]:
    """Metadata-only log row (rule 5): brand, regime, verdict, latency, tokens — nothing else."""
    return {
        "journey_stage": "job_offer",
        "retrieved_chunk_ids": result.chunk_ids,
        "latency_ms": latency_ms,
        "prompt_tokens": result.prompt_tokens or None,
        "completion_tokens": result.completion_tokens or None,
        "eval_flags": {
            "kind": "eligibility",
            "brand_id": brand_id,
            "regime": result.response.regime.code,
            "verdict": result.response.verdict,
            "recommended_permit": result.response.recommended_permit,
            "model": result.model,
            "embedding_tokens": result.embedding_tokens,
        },
    }


@router.post(
    "/eligibility/check",
    response_model=EligibilityResponse,
    responses={
        401: {"description": "Missing or invalid `X-API-Key` (`BRAND_API_KEYS` configured)."},
        403: {
            "description": (
                "Brand auth not configured (`BRAND_API_KEYS` unset or empty; fail closed)."
            )
        },
        429: {"description": "Daily question limit reached for this brand and IP (`Retry-After`)."},
        503: {
            "description": (
                "Monthly spend cap reached (`spend_cap`) or an upstream provider/database call"
                " failed (`upstream_unavailable`); retry after `Retry-After`."
            )
        },
    },
)
def eligibility_check(
    request: EligibilityRequest,
    http_request: Request,
    brand: Annotated[Brand, Depends(get_brand)],
    engine: Annotated[EligibilityEngine, Depends(get_eligibility_engine)],
    guard: Annotated[Guard, Depends(get_guard)],
    breaker: Annotated[CircuitBreaker, Depends(get_breaker)],
    query_logger: Annotated[QueryLogger, Depends(get_query_logger)],
) -> EligibilityResponse:
    admission = guard.admit(client_ip(http_request), brand=brand.brand_id)
    if admission.outcome != "ok":
        status = 429 if admission.outcome == "rate_limited" else 503
        raise HTTPException(
            status, admission.outcome, headers={"Retry-After": str(admission.retry_after_s)}
        )
    if retry_after := breaker.retry_after():
        raise HTTPException(503, "upstream_unavailable", headers={"Retry-After": str(retry_after)})
    started = time.perf_counter()
    try:
        result = engine.check(request, datetime.now(UTC).date())
    except Exception as exc:
        breaker.record_failure()
        # Only the error class, never the payload (AGENTS.md, rule 5).
        log.error("eligibility check failed: %s", type(exc).__name__)
        raise HTTPException(503, "upstream_unavailable", headers={"Retry-After": "30"}) from None
    breaker.record_success()
    latency_ms = int((time.perf_counter() - started) * 1000)
    log.info(
        "eligibility check: brand=%s regime=%s verdict=%s latency_ms=%d",
        brand.brand_id,
        result.response.regime.code,
        result.response.verdict,
        latency_ms,
    )
    try:
        query_logger(_log_entry(brand.brand_id, result, latency_ms))
    except Exception:  # logging must not fail the check
        log.exception("query log write failed")
    return result.response
