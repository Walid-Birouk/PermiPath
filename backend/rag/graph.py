"""The PermiPath agent as a LangGraph `StateGraph` (diagram in docs/architecture.md).

    route ──out of scope──▶ refuse
      │  ──handoff───────▶ handoff
      ▼
    clarify ──vague renewal, permit type unknown──▶ orient
      │
      ▼
    eligibility ─▶ retrieve ──nothing found──▶ abstain
                  │
                  ▼
                answer ─▶ check_citations ──no supported sentence──▶ abstain
                                 │
                                 ▼
                              respond

Decision logic lives in project modules (`guardrails.scope`, `guardrails.nationality`,
`rag.search`, `rag.rules`, `rag.citations`, `rag.abstain`); the nodes only wire them. The
model, the retriever and the rules tool are injected (`Deps`), so every path is tested with
fakes. `eligibility` looks up verified rows of the rules table (D-019); the model may cite
them like sources. Every response carries the "not legal advice" notice.
"""

import logging
import re
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, Protocol, TypedDict, cast

from langgraph.graph import END, START, StateGraph

from app.locations import (
    LocationSearcher,
    ResolvedLocation,
    match_region_in_text,
    resolve_location_text,
)
from guardrails import texts
from guardrails.nationality import detect_nationality, detect_regime, detect_unindexed_iso
from guardrails.pii import scrub_pii
from guardrails.scope import ScopeDecision, classify, detect_history_injection
from ingestion.annuaire.client import LocalOffice
from rag.abstain import abstain_reason
from rag.answer import MISSING_CONTEXT_KEYS, Answerer, DraftAnswer
from rag.citations import AnswerSentence, CheckedAnswer, DroppedSentence, check
from rag.dossier import Dossier, merge_dossier
from rag.entailment import TwoTierEntailmentGate
from rag.extract import IntentExtractor
from rag.faithfulness import citable_texts
from rag.jev_router import (
    EXTRACT_SKIP_THRESHOLD,
    JEV_TOPIC_MIN_CONFIDENCE,
    MISSING_CONTEXT_THRESHOLD,
    RERANK_THRESHOLD,
    JevRouting,
    classify_routing_sync,
    dual_regimes,
    handoff_override_allowed,
    rerank_chunks_sync,
)
from rag.jev_router import enabled as jev_enabled
from rag.jev_router import rerank_opted_in as jev_rerank_opted_in
from rag.local_office import LocalOfficeLookup, office_to_dict
from rag.precedence import Topic, get_regime, order, regime_for_iso, regime_governs_domain
from rag.regime_pack import REGIME_PACKS, RegimePackSource, merge_pack, pack_context
from rag.retrieval import RetrievedChunk
from rag.rules import RuleRow, RulesLookup, scoped_lookup
from rag.search import Retriever, SearchResult, search
from rag.tracing import NOOP, Tracer, text
from tools.employer import EmployerLookupInput
from tools.runtime import ToolFact, ToolOutput
from tools.salary import SalaryThresholdInput
from tools.tension import JobTensionInput, _normalize_label

Kind = Literal["answer", "refuse", "handoff", "abstain"]
Nationality = Literal["algerian", "tunisian", "moroccan", "other", "unknown"]
MissingContext = Literal["nationality", "permit_type", "city"]

log = logging.getLogger(__name__)

# Fixed display order: the most decisive variable first (prompt priority: permit type,
# then nationality, then city).
_MISSING_CONTEXT_ORDER: tuple[MissingContext, ...] = ("permit_type", "nationality", "city")

_NATIONALITY_REGIME: dict[Nationality, str] = {
    "algerian": "algerian_1968",
    "tunisian": "tunisian_1988",
    "moroccan": "moroccan_1987",
}
"""Explicit `nationality` request field -> regime id from `sources/regimes.yaml`."""

_REGIME_NATIONALITY: dict[str, Nationality] = {v: k for k, v in _NATIONALITY_REGIME.items()}

# Deterministic guard: job/tension intent is only merged when the CURRENT question is
# job-related. Prevents a job mention in the conversation history (previous turn) from
# re-firing the tension tool on an unrelated follow-up question.
_JOB_INTENT_HINT_RE = re.compile(
    r"m[ée]tier|boulot|poste|emploi|tension|rome|\bjob|\bwork|offer|hire",
    re.IGNORECASE,
)
_LIST_INTENT_RE = re.compile(
    r"liste|tous les|quels sont les|quel sont les|recense|lister|\ball (jobs|occupations)\b",
    re.IGNORECASE,
)

# A salary/SMIC question without a stated amount still fires the salary tool in reference
# mode (live SMIC + applicable sourced thresholds), e.g. « quel est le SMIC ? » or a turn-2
# « et le salaire minimum ? ».
_SALARY_REFERENCE_HINT_RE = re.compile(
    r"smic|salaire (minimum|minimal|brut minimum)|r[ée]mun[ée]ration minimale|"
    r"seuil de salaire|combien (faut-il|dois-je) gagner|minimum (salary|wage)|"
    r"salary threshold",
    re.IGNORECASE,
)

# Vague renewal questions ("comment renouveler mon titre ?") route to the `orient` node, which
# answers with the general principle and one follow-up question instead of dumping every
# permit-type procedure at once.
_RENEWAL_INTENT_RE = re.compile(
    r"renouvel|prolong|extend|renew|\bextend\b|\bprolongation\b",
    re.IGNORECASE,
)

_STAGE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("renewing", re.compile(r"renouvel|prolong|\brenew|\bextend\b|prolongation", re.IGNORECASE)),
    (
        "job_offer",
        re.compile(
            r"offre d'emploi|promesse d'embauche|\bembauche|\bhire|job offer|\bcdi\b|\bcdd\b|"
            r"changement de statut|change of status|nouvel employeur|\brecrut",
            re.IGNORECASE,
        ),
    ),
    (
        "working",
        re.compile(
            r"travail\w* (en|pendant)|\btravaille|\bworking\b|heures de travail|mi-temps|"
            r"employeur actuel|contrat de travail en cours",
            re.IGNORECASE,
        ),
    ),
    (
        "finishing",
        re.compile(
            r"fini(s)? (mes|ses) [ée]tudes|dipl[ôo]m|diploma|graduat|recherche d'emploi|"
            r"cherche un emploi|looking for a job|cr[ée]ation d'entreprise|job[- ]search",
            re.IGNORECASE,
        ),
    ),
    (
        "arriving",
        re.compile(
            r"\barriv|visa de long s[ée]jour|\bvalid(er|ation)\b|premi[èe]re (demande|entr[éee])",
            re.IGNORECASE,
        ),
    ),
    (
        "settling",
        re.compile(
            r"\b10 ans\b|\bdix ans\b|longue dur[ée]e|carte de r[ée]sident|10-year",
            re.IGNORECASE,
        ),
    ),
)
"""Deterministic journey-stage fallback when the LLM extractor is disabled or missed it.
Checked in order: a renewal mention wins over a job-offer mention (a renewal question that
also names the current employer is still a renewal)."""


def _detect_stage(*texts: str) -> str | None:
    blob = " ".join(t for t in texts if t)
    for value, pattern in _STAGE_PATTERNS:
        if pattern.search(blob):
            return value
    return None


_PERMIT_TYPE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("student", re.compile(r"\b(étudiant|etudiant|student)\b", re.IGNORECASE)),
    ("employee", re.compile(r"\b(salari[ée]|employee|worker)\b", re.IGNORECASE)),
    ("pluriannual", re.compile(r"pluriannuel|pluri-annuel|pluriannual|multi-year", re.IGNORECASE)),
    ("visitor", re.compile(r"\bvisiteur\b|\bvisitor\b", re.IGNORECASE)),
    ("private_family", re.compile(r"vie priv[ée]e et familiale|private and family", re.IGNORECASE)),
    ("receipt", re.compile(r"r[ée]c[ée]piss[ée]\b|\breceipt\b", re.IGNORECASE)),
)

_ORIENT_QUERY: dict[Literal["fr", "en"], str] = {
    "fr": "renouvellement d'un titre de séjour : procédure générale selon le type de carte",
    "en": "renewing a residence permit: general procedure depending on the permit type",
}

_ORIENT_SENTENCES: dict[Literal["fr", "en"], tuple[str, ...]] = {
    "fr": (
        "La procédure de renouvellement dépend du type de titre de séjour que vous détenez : "
        "étudiant, salarié ou pluriannuel.",
        "Les démarches, les délais et les documents demandés ne sont pas les mêmes selon le "
        "type de carte.",
    ),
    "en": (
        "The renewal procedure depends on the type of residence permit you hold: student, "
        "employee or multi-year.",
        "The steps, deadlines and required documents differ depending on the permit type.",
    ),
}

_ORIENT_QUESTION: dict[Literal["fr", "en"], str] = {
    "fr": "Quel type de titre de séjour détenez-vous : étudiant, salarié ou pluriannuel ?",
    "en": "What type of residence permit do you hold: student, employee or multi-year?",
}


def _detect_permit_type(*texts: str) -> str | None:
    """Deterministic permit-type fallback when the LLM extractor is disabled or missed it."""
    blob = " ".join(t for t in texts if t)
    for value, pattern in _PERMIT_TYPE_PATTERNS:
        if pattern.search(blob):
            return value
    return None


_PERMIT_TYPE_LABELS: dict[str, dict[Literal["fr", "en"], str]] = {
    "student": {"fr": "titre de séjour étudiant", "en": "student residence permit"},
    "employee": {"fr": "titre de séjour salarié", "en": "employee residence permit"},
    "pluriannual": {"fr": "carte de séjour pluriannuelle", "en": "multi-year residence permit"},
    "visitor": {"fr": "titre de séjour visiteur", "en": "visitor residence permit"},
    "private_family": {
        "fr": "titre de séjour vie privée et familiale",
        "en": "private and family life residence permit",
    },
    "receipt": {
        "fr": "récépissé de demande de titre de séjour",
        "en": "residence permit application receipt (récépissé)",
    },
    # "other" is deliberately absent: its label is too generic to help retrieval.
}
"""Localized labels of the request-panel permit types, appended to the retrieval query when
the question text does not already mention the permit. `"other"` maps to no label (None), so
a generic selection never pollutes the retrieval query."""


def _question_mentions_permit_type(question: str, permit_type: str | None) -> bool:
    """True when the question text already names the given permit type (via the deterministic
    patterns); permit ids without a pattern are treated as not mentioned."""
    if not permit_type:
        return True
    for value, pattern in _PERMIT_TYPE_PATTERNS:
        if value == permit_type:
            return bool(pattern.search(question))
    return False


def _enrich_query_with_permit_type(
    query: str, question: str, permit_type: str | None, lang: Literal["fr", "en"]
) -> str:
    """Append the localized label of an explicitly selected `permit_type` to the retrieval
    search query (BM25 + vector embedding) when the question text does not already mention it,
    so relaunching e.g. "je renouvle, comment ?" with `student` selected retrieves the student
    renewal sheets (F2231, Annexe 10 point 25) instead of generic pluriannuelle/entrepreneur
    sheets. The same enriched text is passed to the answer prompt as context."""
    if not permit_type:
        return query
    labels = _PERMIT_TYPE_LABELS.get(permit_type)
    if not labels or _question_mentions_permit_type(question, permit_type):
        return query
    return f"{query} {labels[lang]}"


_CIVIL_STATUS_DOMAIN_RE = re.compile(
    r"naturalisation|nationalit[ée] fran[çc]aise|acquisition de la nationalit[ée]",
    re.IGNORECASE,
)


def _detect_domain(*texts: str) -> str | None:
    """Deterministic domain fallback: civil_status markers only. The bilateral/EU regimes
    govern immigration and labor, so civil_status is the only domain that changes which
    regime governs (and it must not trigger the `settling` stage boost on residence cards)."""
    blob = " ".join(t for t in texts if t)
    if _CIVIL_STATUS_DOMAIN_RE.search(blob):
        return "civil_status"
    return None


_NEXT_QUESTION_LOCATION: dict[Literal["fr", "en"], str] = {
    "fr": (
        "Dans quelle ville ou quel code postal résidez-vous ? Cela me permet d'afficher votre "
        "préfecture compétente (adresse, horaires et lien de rendez-vous) et de préciser vos "
        "prochaines démarches."
    ),
    "en": (
        "Which French city or postal code do you live in? Sharing it lets me show your competent "
        "prefecture (address, opening hours, and booking link) and tailor your next steps."
    ),
}


class AskState(TypedDict, total=False):
    # Request
    question: str
    lang: Literal["fr", "en"]
    fallback_lang: Literal["fr", "en"]
    lang_detected: bool
    nationality: Nationality
    nationality_code: str | None
    regime_id: str
    domains: tuple[str, ...] | None
    domain: str | None
    """Content domain of the question (LLM-extracted, with a civil_status regex fallback);
    gates treaty regimes via `regime.governed_domains` in `precedence.decide`."""
    commune_code: str | None
    salary_gross: float | None
    salary_period: Literal["monthly", "annual"]
    salary_cadre: bool
    employer_query: str | None
    rome_code: str | None
    region_code: str | None
    job_query: str | None
    tension_mode: Literal["exact_rome", "search_job", "list_region"] | None
    permit_type: str | None
    """Residence permit type stated by the user (question or history); drives the orient branch."""
    on: date
    history: list[tuple[str, str]]
    stage: str | None
    """Journey stage from the request (`AskRequest.stage`): softly boosts matching chunks."""
    search_query_fr: str | None
    """Standalone French retrieval query from the extractor; overrides the question text sent
    to the retriever, never the question `precedence.decide` runs on."""
    intent_topic: str | None
    """LLM-extracted question topic ("rights" / "procedure"); replaces the regex topic
    fallback in `precedence.decide` via `search(topic_override=...)`."""
    # Filled by the nodes
    scope: ScopeDecision
    jev: JevRouting | None
    """Jev routing signals; None when the router is disabled or fell back."""
    rules: list[RuleRow]
    search: SearchResult
    local_office: LocalOffice | None
    tool_outputs: list[ToolOutput]
    tools_invoked: list[str]
    draft: DraftAnswer
    checked: CheckedAnswer
    abstain_reason: str
    response: dict[str, Any]
    dual_regime_ids: list[str]
    """Regimes retrieved in parallel when the Jev regime distribution is ambiguous (D-040)."""
    retrieval_retried: bool
    """True when the bounded 1-retry evidence gate fired with widened filters (D-040)."""
    reranker_kept_count: int
    """How many chunks survived the post-retrieval Jev Score reranker (D-040, opt-in via
    `JEV_RERANK_ENABLED`). Equals the full chunk count when the reranker is off (default,
    D-040 addendum)."""
    extract_skipped: bool
    """True when the `extract` LLM call was skipped because Jev's `needs_slot_extraction`
    was below `EXTRACT_SKIP_THRESHOLD` (D-040)."""
    jev_missing_fields: list[str]
    """Missing-context keys flagged by Jev's lazy-prompt triage (D-040), merged into the
    response's `missing_context` chips."""
    dossier: Dossier | None
    """Persistent structured profile (nationality, regime, permit, stage, city, occupation,
    salary) carried across turns by the client; merged deterministically in `route`/`clarify`
    without clobbering known facts. Legacy per-request fields stay authoritative."""
    regime_pack_chunk_ids: list[str]
    """Ids of Regime Pack (CAG) chunks merged into `search` beyond hybrid retrieval."""
    explicit_regime_set: bool
    """True when the request explicitly set `nationality` or `regime_id` (captured in `route`
    before `clarify` overwrites them from inferred signals). Drives the soft-union rule:
    explicit = hard filter, inferred = union with `general`."""


def _retrieval_query(question: str, history: Sequence[tuple[str, str]]) -> str:
    """Enrich short follow-up questions with the previous turn's question for retrieval."""
    if not history or len(question) >= 120:
        return question
    prev_q = history[-1][0].strip()
    return f"{prev_q} {question}" if prev_q else question


def _route_dossier(state: AskState) -> tuple[Dossier, dict[str, Any]]:
    """Merge the incoming client dossier with this request's explicit fields.

    Returns the merged `Dossier` plus legacy `AskState` back-fills: a fact known in the
    dossier but omitted from this turn's request fields is restored into the legacy keys
    (`nationality`, `regime_id`, ...) so downstream nodes see it. Explicit request fields
    always win over the dossier.
    """
    dossier = merge_dossier(state.get("dossier"), Dossier.from_state(state))
    backfill: dict[str, Any] = {}
    for key, value in dossier.to_state_updates().items():
        # `regime_id` is derived, not a stored leaf: it is always re-resolved in `clarify`
        # from the (possibly dossier-restored) nationality, so never back-fill it here —
        # otherwise a stale dossier regime would override an explicit new nationality.
        if key == "regime_id":
            continue
        current = state.get(key)
        if current is None or current == "" or current == "unknown":
            backfill[key] = value
    return dossier, backfill


def _missing_context(
    state: AskState, flagged: Sequence[str] = (), forced: Sequence[str] = ()
) -> list[str]:
    """Context variables the UI should offer to collect inline. The state is ground truth for
    what the user already provided (explicit request fields, extraction, history detection):
    a variable flagged by the model, Jev lazy-prompt triage, or the orient branch but already
    present is never asked for again. `forced` adds candidates regardless of the model."""
    provided = {
        "nationality": state.get("nationality", "unknown") != "unknown",
        "permit_type": bool(state.get("permit_type")),
        "city": bool(state.get("commune_code")),
    }
    jev_flagged = state.get("jev_missing_fields") or []
    wanted = {k for k in (*flagged, *forced, *jev_flagged) if k in MISSING_CONTEXT_KEYS}
    return [k for k in _MISSING_CONTEXT_ORDER if k in wanted and not provided[k]]


def _clarify_question(state: AskState) -> str:
    """Profile-aware clarifying question on a model-declined abstain: never asks for a field
    the state already knows (nationality, permit type, salary, job); when the profile is
    already complete, asks for the specific missing factual element instead. With nothing
    known, the wording is the historical default (type de poste, salaire, nationalité)."""
    fr = state["lang"] == "fr"
    items: list[str] = []
    if (
        state.get("salary_gross") is None
        and not state.get("job_query")
        and not state.get("rome_code")
    ):
        items.append("type de poste" if fr else "type of job")
        items.append("salaire" if fr else "salary")
    if state.get("nationality", "unknown") == "unknown":
        items.append("nationalité" if fr else "nationality")
    if not state.get("permit_type"):
        items.append("type de titre de séjour" if fr else "residence permit type")
    if not items:
        items = (
            ["type de contrat", "intitulé du poste", "démarche visée", "préfecture de résidence"]
            if fr
            else ["contract type", "job title", "target procedure", "prefecture"]
        )
    listed = ", ".join(items)
    if fr:
        return (
            "Pouvez-vous préciser ce que vous cherchez exactement "
            f"({listed}) ? Je vous orienterai alors vers la source officielle adaptée."
        )
    return (
        "Could you clarify what you are looking for "
        f"({listed})? I will then point you to the right official source."
    )


def _group_blocks(
    sentences: Sequence[tuple[str | None, Literal["prose", "bullet"], dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Group consecutive verified sentences with the same (section, style) into UI blocks.

    A section heading is rendered at most once: when the model reuses a heading (typical when
    a prose sentence and a bullet list share the same title, e.g. "Documents à fournir"),
    later blocks keep their items and position but drop the duplicate heading.

    A heading demoted to None by that dedup is not the same list as a genuinely unsectioned
    (`section: null`) run: an unsectioned run following a demoted block starts a new block
    instead of silently absorbing into it, so a second permit's list (whose own heading was
    dropped, e.g. by the unverified-figure rule) never merges into the previous section's
    bullet block.
    """
    blocks: list[dict[str, Any]] = []
    seen_headings: set[str] = set()
    # Original (pre-dedup) heading key of each block; None when the sentences were truly
    # unsectioned. Tracked in parallel so the blocks themselves stay response-shaped.
    origins: list[str | None] = []
    for section, style, item in sentences:
        block_style = "list" if style == "bullet" else "prose"
        heading = section
        origin: str | None = None
        if heading is not None:
            origin = " ".join(heading.split()).casefold()
            if origin in seen_headings:
                heading = None
            else:
                seen_headings.add(origin)
        if (
            blocks
            and blocks[-1]["heading"] == heading
            and blocks[-1]["style"] == block_style
            and (heading is not None or origins[-1] is None or origins[-1] == origin)
        ):
            blocks[-1]["items"].append(item)
        else:
            blocks.append({"heading": heading, "style": block_style, "items": [item]})
            origins.append(origin)
    return blocks


class SalaryToolProto(Protocol):
    def execute(self, params: SalaryThresholdInput) -> ToolOutput | None: ...


class EmployerToolProto(Protocol):
    def execute(self, params: EmployerLookupInput) -> ToolOutput | None: ...


class TensionToolProto(Protocol):
    def execute(self, params: JobTensionInput) -> ToolOutput | None: ...


class JevLookup(Protocol):
    """Sync Jev routing call; returns None on any error (fallback)."""

    def classify(
        self, question: str, previous_question: str | None = None
    ) -> JevRouting | None: ...


class _DefaultJevLookup:
    """Production Jev lookup: calls TypeSafe when enabled, returns None on any failure."""

    def classify(self, question: str, previous_question: str | None = None) -> JevRouting | None:
        if not jev_enabled():
            return None
        try:
            return classify_routing_sync(question, previous_question)
        except Exception:
            return None


@dataclass(frozen=True)
class Deps:
    retriever: Retriever
    answerer: Answerer
    rules: RulesLookup | None = None
    """None: no rules table (the `eligibility` node returns no row)."""
    tracer: Tracer = NOOP
    """One typed observation per node (D-021); text recorded only when `tracer.capture`."""
    jev: JevLookup | None = None
    """None: use the default (env-gated) Jev lookup. Inject a fake in tests."""
    local_office: LocalOfficeLookup | None = None
    """Optional DINUM API Géo + Annuaire lookup; None disables local prefecture cards."""
    enabled_topics: frozenset[str] = frozenset()
    """Optional `OUT_OF_SCOPE` topics unlocked once their official sources are indexed (D-029)."""
    salary_tool: SalaryToolProto | None = None
    employer_tool: EmployerToolProto | None = None
    tension_tool: TensionToolProto | None = None
    extractor: IntentExtractor | None = None
    """Optional silent intent extractor; None disables conversational entity extraction."""

    location_searcher: LocationSearcher | None = None
    """Optional API Géo searcher used to resolve extracted location mentions deterministically."""
    fallback_answerer: Answerer | None = None
    """Optional fallback answerer used when the primary one raises (D-033); built only when
    `FALLBACK_ANSWER_MODEL` is set, so production behaviour is unchanged."""
    pack_source: RegimePackSource | None = None
    """Optional Regime Pack (CAG) source: when set, deterministic high-priority regime chunks
    are merged into the hybrid retrieval result in `retrieve` (dedup by chunk id). None
    disables the pack layer (default; tests and offline evals unchanged)."""
    entailment_gate: TwoTierEntailmentGate | None = None
    """Optional two-tier faithfulness gate applied to kept claim sentences in
    `check_citations`. None (default) keeps the live pipeline judge-free, exactly as before."""


def _notices(state: AskState, *names: str) -> list[str]:
    return [texts.notice(n, state["lang"]) for n in ("not_legal_advice", *names)]


def _source(chunk: RetrievedChunk, number: int, on: date) -> dict[str, Any]:
    return {
        "n": number,
        "ref": chunk.source_ref,
        "title": chunk.title,
        "url": chunk.url,
        "source_type": chunk.source_type,
        "authority": chunk.authority,
        "in_force_on": on.isoformat(),
        "in_force_from": chunk.in_force_from.isoformat() if chunk.in_force_from else None,
        "checked_at": chunk.fetched_at.date().isoformat() if chunk.fetched_at else None,
        "rule": None,
    }


def _rule_source(rule: RuleRow, number: int, on: date) -> dict[str, Any]:
    """A cited rule is shown as the official source it quotes."""
    checked = rule.source_checked_at
    return {
        "n": number,
        "ref": rule.source_ref,
        "title": rule.source_title,
        "url": rule.url,
        "source_type": rule.source_type,
        "authority": "official",
        "in_force_on": on.isoformat(),
        "in_force_from": None,
        "checked_at": checked.date().isoformat() if checked else None,
        "rule": rule.id,
    }


def _tool_source(fact: ToolFact, tool_name: str, number: int, on: date) -> dict[str, Any]:
    """A cited deterministic tool fact shown as an official API source."""
    return {
        "n": number,
        "ref": f"tool:{tool_name}",
        "title": fact.source_name,
        "url": fact.source_url,
        "source_type": "tool",
        "authority": "official",
        "in_force_on": on.isoformat(),
        "in_force_from": None,
        "checked_at": fact.fetched_at,
        "rule": None,
    }


def _collect_tool_facts(outputs: Sequence[ToolOutput]) -> list[ToolFact]:
    return [fact for out in outputs for fact in out.facts]


def _non_office_facts(outputs: Sequence[ToolOutput]) -> list[ToolFact]:
    """Tool facts that answer a lookup question (salary, employer, job tension), unlike
    `lookup_local_office` facts, which only name the competent prefecture."""
    return [fact for out in outputs if out.tool_name != "lookup_local_office" for fact in out.facts]


def _tool_fact_fallback(draft: DraftAnswer, tool_facts: Sequence[ToolFact]) -> DraftAnswer:
    """Minimal grounded answer built from deterministic tool facts (cited as T*), used when the
    model returns no sentence, or when its sentences are all dropped — so tool data still
    reaches the user. A model decline is only rescued by facts that answer a lookup question.
    The result still goes through `check_citations`."""
    return DraftAnswer(
        declined=False,
        sentences=[
            AnswerSentence(
                text=f"{fact.label} : {fact.value}.",
                chunk_ids=(f"tool:{fact.id}",),
                style="bullet",
            )
            for fact in tool_facts[:3]
        ],
        prompt_tokens=draft.prompt_tokens,
        completion_tokens=draft.completion_tokens,
        model=draft.model,
        prompt=draft.prompt,
        prompt_version=draft.prompt_version,
    )


def _office_tool_output(office: LocalOffice) -> ToolOutput:
    """Project a quarantined, citable `ToolFact` from `LocalOffice` so the LLM can name and
    cite the competent prefecture when asked, while the full card stays in `local_office`."""
    source_name = "Annuaire des services publics (DILA)"
    source_url = (
        office.service_public_url or office.website_url or "https://lannuaire.service-public.fr/"
    )
    fetched_date = (office.fetched_at or "")[:10]
    fact_value = (
        f"{office.office_name} (commune {office.commune_name}, code {office.commune_code}, "
        f"département {office.department})"
    )
    return ToolOutput(
        tool_name="lookup_local_office",
        card=office_to_dict(office),
        facts=(
            ToolFact(
                id="tool:lookup_local_office:0",
                label=f"Préfecture compétente ({office.commune_name})",
                value=fact_value,
                source_name=source_name,
                source_url=source_url,
                fetched_at=fetched_date,
            ),
        ),
        source_name=source_name,
        source_url=source_url,
        fetched_at=fetched_date,
    )


def _invoke_answerer(
    answerer: Answerer,
    state: AskState,
    found: SearchResult,
    history: Sequence[tuple[str, str]],
    tool_facts: Sequence[ToolFact],
    question: str | None = None,
) -> DraftAnswer:
    # `question` defaults to the raw user question; the `answer` node passes the
    # permit-type-enriched text so the selected permit is visible in the prompt context.
    q = question if question is not None else state["question"]
    if tool_facts:
        return answerer.answer(
            q,
            state["lang"],
            found.chunks,
            found.decision,
            state.get("rules", []),
            history,
            tool_facts,
        )
    if history:
        return answerer.answer(
            q,
            state["lang"],
            found.chunks,
            found.decision,
            state.get("rules", []),
            history,
        )
    return answerer.answer(
        q,
        state["lang"],
        found.chunks,
        found.decision,
        state.get("rules", []),
    )


def build_graph(deps: Deps) -> Any:
    tracer = deps.tracer
    jev_lookup = deps.jev if deps.jev is not None else _DefaultJevLookup()

    def route(state: AskState) -> dict[str, Any]:
        # Returns a plain dict: besides the typed `AskState` keys it may carry the
        # dossier back-fill of legacy keys, which is not expressible as a TypedDict
        # literal with ** expansion.
        dossier, dossier_backfill = _route_dossier(state)
        scrubbed = scrub_pii(state["question"])
        raw_history = state.get("history") or []
        clean_history = [(scrub_pii(q).text, scrub_pii(a).text) for q, a in raw_history[-6:]]
        with tracer.observe(
            "classify-scope", "guardrail", input=text(tracer, scrubbed.text)
        ) as obs:
            scope = classify(scrubbed.text, enabled_topics=deps.enabled_topics)
            # H6: screen every client-supplied history turn (question AND answer) before the
            # graph may proceed to extract/answer. A history-borne injection takes the same
            # refusal path as a question-borne one; scope.py stays the source of truth.
            history_injection = detect_history_injection(clean_history)
            if history_injection is not None:
                scope = ScopeDecision("out_of_scope", "prompt_injection", scope.personal)
            # Jev routing: refine handoff only when scope.py already flagged it as handoff
            # via refusal_appeal (regex) and Jev disagrees, or when Jev detects an active
            # personal refusal that regex missed. scope.py remains the source of truth for
            # out_of_scope and injection.
            jev: JevRouting | None = None
            try:
                prev_q = clean_history[-1][0] if clean_history else None
                jev = jev_lookup.classify(scrubbed.text, prev_q)
            except Exception:
                jev = None
            if jev is not None and jev.handoff and scope.route == "in_scope":
                # Jev detected an active personal refusal/OQTF that regex missed → handoff,
                # but only when the handoff Noul clears the strict override threshold. No
                # text regexes: Jev's own `handoff` criteria already exclude routine
                # renewal/prolongation/API contexts without an urgent marker (v3_004).
                if handoff_override_allowed(jev.confidences.get("handoff", 0.0)):
                    scope = ScopeDecision("handoff", "jev_refusal_appeal", scope.personal)
            elif (
                jev is not None
                and not jev.handoff
                and scope.route == "handoff"
                and scope.reason == "refusal_appeal"
            ):
                # Abstract "what are the appeals?" question (regex over-triggered)
                # → back to in_scope
                scope = ScopeDecision("in_scope", None, scope.personal)
            explicit_lang = state.get("lang")
            if explicit_lang:
                lang: Literal["fr", "en"] = explicit_lang
                lang_detected = True
            else:
                fallback: Literal["fr", "en"] = state.get("fallback_lang", "fr")
                lang, lang_detected = texts.detect_lang_with_confidence(scrubbed.text, fallback)
            obs.update(
                output={"route": scope.route, "reason": scope.reason},
                metadata={
                    "route": scope.route,
                    "reason": scope.reason,
                    "personal": scope.personal,
                    "lang": lang,
                    "lang_detected": lang_detected,
                    "pii_redacted": list(scrubbed.redacted),
                    "history_turns": len(clean_history),
                    "history_injection": history_injection.category if history_injection else None,
                    "jev_domain": jev.domain if jev else None,
                    "jev_regime": jev.regime if jev else None,
                    "jev_topic": jev.topic if jev else None,
                    "jev_stage": jev.stage if jev else None,
                    "jev_handoff_noul": jev.confidences.get("handoff") if jev else None,
                    "jev_needs_slot_extraction": (jev.needs_slot_extraction if jev else None),
                    "jev_missing_critical_context": (jev.missing_critical_context if jev else None),
                    "jev_missing_field": jev.missing_field if jev else None,
                    "jev_regime_probabilities": (jev.regime_probabilities if jev else None),
                },
            )
        return {
            "question": scrubbed.text,
            "history": clean_history,
            "scope": scope,
            "lang": lang,
            "lang_detected": lang_detected,
            "jev": jev,
            # Persistent dossier: incoming client dossier merged with explicit request
            # fields; `clarify` later merges the inferred/extracted values on top.
            "dossier": dossier,
            **dossier_backfill,
            # Captured before `clarify` overwrites nationality/regime_id from inferred
            # signals: explicit request fields are hard filters, inferred ones soft-union.
            "explicit_regime_set": bool(state.get("regime_id"))
            or state.get("nationality", "unknown") != "unknown",
        }

    def after_route(state: AskState) -> str:
        return {"out_of_scope": "refuse", "handoff": "handoff"}.get(state["scope"].route, "extract")

    def extract_entities(state: AskState) -> AskState:
        """Silent extraction of explicitly stated facts; explicit `AskRequest` fields always win.

        When Jev is active and its `needs_slot_extraction` Noul is below `EXTRACT_SKIP_THRESHOLD`
        and no explicit tool-triggering request fields are set, the `mistral-small-2506` extract
        LLM call is skipped entirely to cut p50 latency and token spend (D-040). The skip never
        fires for English questions or multi-turn follow-ups: `search_query_fr` (the standalone
        French retrieval query) must always be generated then, because the raw question text does
        not lexically match the French sources in those cases.
        """
        if deps.extractor is None:
            return {}
        jev = state.get("jev")
        explicit_tool_fields = any(
            state.get(k) is not None
            for k in ("salary_gross", "employer_query", "commune_code", "job_query", "rome_code")
        )
        # A renewal question whose permit type cannot be detected deterministically must
        # still run the extractor: without any `permit_type` the orient gate (`after_clarify`)
        # would misroute a specific question like "renouveler la RECE une deuxième fois ?"
        # to the generic orientation answer (golden v2_009 regression in the triage-only
        # ablation). The extractor naming any permit type keeps the answer-first path.
        renewal_without_permit = bool(
            _RENEWAL_INTENT_RE.search(state["question"])
            and _detect_permit_type(state["question"]) is None
        )
        if (
            jev is not None
            and jev.needs_slot_extraction < EXTRACT_SKIP_THRESHOLD
            and not explicit_tool_fields
            and not renewal_without_permit
            and state.get("lang", "fr") == "fr"
            and not state.get("history")
        ):
            return {"extract_skipped": True}
        with tracer.observe("extract-intent", "tool", input=text(tracer, state["question"])) as obs:
            try:
                intent = deps.extractor.extract(state["question"], state.get("history") or ())
            except Exception:
                intent = None
            obs.update(
                metadata={"hit": intent is not None and bool(intent.model_dump(exclude_none=True))}
            )
        if intent is None:
            return {}
        updates: AskState = {}
        if state.get("nationality", "unknown") == "unknown" and intent.nationality_iso:
            iso = intent.nationality_iso.upper()
            updates["nationality_code"] = iso
            regime = regime_for_iso(iso)
            if regime is not None:
                if not state.get("regime_id"):
                    updates["regime_id"] = regime.id
                nat_label = _REGIME_NATIONALITY.get(regime.id)
                if nat_label is not None:
                    updates["nationality"] = nat_label
                else:
                    # EU/EEA/Swiss: the free-movement regime resolves but has no treaty
                    # nationality label; the nationality is known, so the Algerian
                    # disclaimer must not fire.
                    updates["nationality"] = "other"
            else:
                # Known nationality outside the three treaty regimes: not "unknown" anymore,
                # so the Algerian disclaimer must not fire.
                updates["nationality"] = "other"
        # Merge order per field: explicit AskRequest > LLM extraction > deterministic region
        # fallback (pure lookup, only fills what the LLM left null).
        # The fallback also applies when the LLM-extracted location fails to resolve (e.g. the
        # LLM heard "ma région" while the question text names "Île-de-France").
        resolved: ResolvedLocation | None = None
        if "commune_code" not in state and "region_code" not in state:
            if intent.location_query and deps.location_searcher is not None:
                resolved = resolve_location_text(intent.location_query, deps.location_searcher)
            if resolved is None:
                history = state.get("history") or ()
                prev_q = history[-1][0] if history else ""
                region_fallback = match_region_in_text(f"{state['question']} {prev_q}")
                if region_fallback is not None:
                    if deps.location_searcher is not None:
                        resolved = resolve_location_text(region_fallback[1], deps.location_searcher)
                    else:
                        resolved = ResolvedLocation(
                            commune_code=None,
                            department=None,
                            region_code=region_fallback[0],
                            region_name=region_fallback[1],
                        )
            if resolved is not None:
                if resolved.commune_code:
                    updates["commune_code"] = resolved.commune_code
                if resolved.region_code:
                    updates["region_code"] = resolved.region_code
        if state.get("salary_gross") is None and intent.salary_gross is not None:
            updates["salary_gross"] = intent.salary_gross
            updates["salary_period"] = intent.salary_period or "annual"
            if intent.salary_cadre is not None:
                updates["salary_cadre"] = intent.salary_cadre
        if not state.get("employer_query") and intent.employer_query:
            updates["employer_query"] = intent.employer_query
        if not state.get("permit_type") and intent.permit_type:
            updates["permit_type"] = intent.permit_type
        if intent.search_query_fr:
            updates["search_query_fr"] = intent.search_query_fr.strip()
        if intent.intent_topic is not None:
            updates["intent_topic"] = intent.intent_topic
        if not state.get("domain") and intent.domain:
            updates["domain"] = intent.domain
        if not state.get("stage") and intent.journey_stage:
            updates["stage"] = intent.journey_stage
        question_norm = _normalize_label(state["question"])
        job_in_question = bool(
            _JOB_INTENT_HINT_RE.search(state["question"])
            or (intent.job_query and _normalize_label(intent.job_query) in question_norm)
        )
        if not state.get("rome_code") and job_in_question:
            if intent.job_query:
                updates["job_query"] = intent.job_query
                updates["tension_mode"] = "search_job"
            elif intent.tension_mode == "list_region" and _LIST_INTENT_RE.search(state["question"]):
                # list_region only when the question actually asks for the list of jobs;
                # a single-job question ("X est-il en tension ?") must not list the region.
                updates["tension_mode"] = "list_region"
        return updates

    def clarify(state: AskState) -> AskState:
        given = state.get("nationality", "unknown")
        jev = state.get("jev")
        regime_id = state.get("regime_id")
        nationality_code = state.get("nationality_code")
        # Lazy-prompt triage (D-040): when Jev says the question is underspecified, surface
        # the most important missing field as a clarification chip.
        jev_missing: list[str] = []
        if jev is not None and jev.missing_critical_context >= MISSING_CONTEXT_THRESHOLD:
            field_map = {
                "nationality": "nationality",
                "permit_type": "permit_type",
                "salary_or_diploma": "permit_type",  # closest UI chip
            }
            mapped = field_map.get(jev.missing_field)
            if mapped:
                jev_missing.append(mapped)
        # Precedence: explicit panel > Jev regime (non-general) > regex nationality detection.
        # A Jev "general" never erases a deterministic treaty hit: when the classifier
        # falls back to its default label, detect_regime runs on the question text and
        # its verdict wins before the generic fallback applies.
        if not regime_id and given == "unknown" and jev is not None and jev.regime != "general":
            regime_id = jev.regime
        if not regime_id:
            regime_id = _NATIONALITY_REGIME.get(given) or detect_regime(
                state["question"], nationality_code
            )
        # Dossier fallback: a follow-up that names no nationality (e.g. "changer de
        # statut vers salarié") would otherwise resolve to "general" and pull the
        # common-law work pack + tension list; the regime established on an earlier
        # turn (persisted in the dossier) still governs. An explicit nationality or
        # regime in this request always wins (resolved above / captured in route).
        dossier_regime = getattr(state.get("dossier"), "regime_id", None)
        if (
            regime_id in (None, "general")
            and given == "unknown"
            and not state.get("explicit_regime_set")
            and dossier_regime
        ):
            regime_id = dossier_regime
        if (
            regime_id == "general"
            and not nationality_code
            and (detected_iso := detect_unindexed_iso(state["question"]))
        ):
            nationality_code = detected_iso
        if given == "unknown":
            if regime_id in _REGIME_NATIONALITY:
                given = _REGIME_NATIONALITY[regime_id]
            elif regime_id == "eu_eea_swiss":
                # Text-detected EU/EEA/Swiss citizen: nationality known, free-movement
                # regime — not "unknown", so no Algerian disclaimer or intake flag.
                given = "other"
            elif detect_nationality(state["question"]) == "algerian":
                given = "algerian"
            elif nationality_code:
                given = "other"
        updates: AskState = {"nationality": given, "regime_id": regime_id}
        if jev_missing:
            updates["jev_missing_fields"] = jev_missing
        if nationality_code and not state.get("nationality_code"):
            updates["nationality_code"] = nationality_code
        if not state.get("permit_type"):
            history = state.get("history") or ()
            prev_q = history[-1][0] if history else ""
            fallback = _detect_permit_type(state["question"], prev_q)
            if fallback is not None:
                updates["permit_type"] = fallback
        if not state.get("stage"):
            # Deterministic fallback for the inferred journey stage: an explicit
            # `AskRequest.stage` and the LLM extraction always win over this.
            history = state.get("history") or ()
            prev_q = history[-1][0] if history else ""
            stage_fallback = _detect_stage(state["question"], prev_q)
            if stage_fallback is not None:
                updates["stage"] = stage_fallback
        if not state.get("domain"):
            history = state.get("history") or ()
            prev_q = history[-1][0] if history else ""
            domain_fallback = _detect_domain(state["question"], prev_q)
            if domain_fallback is not None:
                updates["domain"] = domain_fallback
        # Persist the resolved profile into the dossier: extracted + inferred + explicit
        # facts merge on top of the incoming dossier; a follow-up that omits a field never
        # clobbers the fact established on an earlier turn.
        merged_view = {**state, **updates}
        updates["dossier"] = merge_dossier(state.get("dossier"), Dossier.from_state(merged_view))
        return updates

    def after_clarify(state: AskState) -> str:
        """Vague renewal question with no known permit type: orient instead of dumping all types."""
        if state.get("permit_type"):
            return "eligibility"
        jev = state.get("jev")
        if (
            jev is not None
            and jev.confidences.get("personal", 0.0) >= 0.75
            and jev.missing_critical_context >= 0.85
            and jev.missing_field == "permit_type"
            and len(state["question"].split()) <= 10
        ):
            # Truly underspecified short personal fragment (Jev): ask the user to pick their
            # permit via the picker instead of dumping a generic multi-permit answer. Generic
            # or long questions keep the answer-first path.
            return "orient"
        # Only the CURRENT question decides: a renewal mention in the previous turn must not
        # hijack an unrelated follow-up into the orient branch.
        if _RENEWAL_INTENT_RE.search(state["question"]):
            return "orient"
        return "eligibility"

    def orient(state: AskState) -> AskState:
        """Short orientation answer: general principle + the permit types + one follow-up question.

        Uses a narrow retrieval only to attach a citable official source; the sentences are
        fixed, figure-free templates (rule 6), so no generation or citation check is needed.
        """
        lang = state["lang"]
        with tracer.observe(
            "orient-permit-type", "guardrail", input=text(tracer, state["question"])
        ) as obs:
            found = search(
                deps.retriever,
                _ORIENT_QUERY[lang],
                state["nationality"] == "algerian",
                state["on"],
                depth=2,
                regime_id=state.get("regime_id"),
                domains=state.get("domains"),
            )
            obs.update(
                output=text(
                    tracer, [{"id": c.id, "score": round(c.score, 4)} for c in found.chunks]
                ),
                metadata={"retrieved_chunk_ids": [c.id for c in found.chunks]},
            )
        # The fixed orientation sentences must never appear without a citable official
        # source (rule 2): with no retrieved chunk there is nothing to cite, so abstain.
        if not found.chunks:
            response = _fixed(state, "abstain", None)
            response["abstain_reason"] = "no_retrieval"
            response["next_question"] = _ORIENT_QUESTION[lang]
            response["missing_context"] = _missing_context(state, forced=_MISSING_CONTEXT_ORDER)
            return {"response": response, "search": found}
        sources = [_source(c, i + 1, state["on"]) for i, c in enumerate(found.chunks[:2])]
        refs = list(range(1, len(sources) + 1))
        sentences = [{"text": t, "sources": refs} for t in _ORIENT_SENTENCES[lang]]
        extra = ["algerian_rules_differ"] if state["nationality"] == "unknown" else []
        response = {
            "kind": "answer",
            "lang": lang,
            "lang_detected": state.get("lang_detected", True),
            "model": None,
            "sentences": sentences,
            "blocks": [{"heading": None, "style": "prose", "items": sentences}],
            "follow_ups": [],
            "missing_context": _missing_context(state, forced=_MISSING_CONTEXT_ORDER),
            "next_question": _ORIENT_QUESTION[lang],
            "local_office": None,
            "tool_cards": [],
            "sources": sources,
            "governing": found.decision.governing,
            "regime_id": found.decision.regime_id,
            "notices": _notices(state, *extra),
            "reason": "vague_renewal",
        }
        return {"response": response, "search": found}

    def eligibility(state: AskState) -> AskState:
        if deps.rules is None:
            return {"rules": []}
        query = _retrieval_query(state["question"], state.get("history") or ())
        # Regime-aware scoping (D-032): the rules table holds tunisian / moroccan / eu_eea
        # rows alongside the algerian and general ones. `scoped_lookup` falls back to the
        # legacy two-argument call for a tool (or test fake) that ignores the scope.
        regime = get_regime(state.get("regime_id") or "general")
        if not regime_governs_domain(regime, state.get("domain")):
            # The question's domain is outside the regime's governed_domains (e.g.
            # civil_status under a bilateral residence agreement): the rules table is
            # scoped as under the general regime.
            regime = get_regime("general")
        scope = regime.nationality_scope
        with tracer.observe("lookup-rules", "tool", input=text(tracer, query)) as obs:
            rows = scoped_lookup(
                deps.rules,
                query,
                state["nationality"] == "algerian",
                scope,
                stage=state.get("stage"),
            )
            obs.update(
                output=text(tracer, [{"id": r.id, "value": r.value} for r in rows]),
                metadata={"rule_ids": [r.id for r in rows], "nationality_scope": scope},
            )
        return {"rules": rows}

    def _lookup_office(commune_code: str | None) -> LocalOffice | None:
        if not commune_code or deps.local_office is None:
            return None
        with tracer.observe("lookup-local-office", "tool") as obs:
            office = deps.local_office.lookup(commune_code)
            obs.update(
                metadata={
                    "hit": office is not None,
                    "office_type": office.office_type if office else None,
                }
            )
        return office

    def _run_tool(name: str, fn: Any) -> ToolOutput | None:
        with tracer.observe(f"tool-{name}", "tool") as obs:
            try:
                out: ToolOutput | None = fn()
            except Exception:
                out = None
            obs.update(
                metadata={
                    "tool_name": name,
                    "hit": out is not None,
                    "facts": len(out.facts) if out else 0,
                }
            )
        return out

    def _planned_tools(state: AskState) -> list[tuple[str, Any]]:
        tasks: list[tuple[str, Any]] = []
        salary_gross = state.get("salary_gross")
        if deps.salary_tool is not None and (
            salary_gross is not None or _SALARY_REFERENCE_HINT_RE.search(state["question"])
        ):
            salary_params = SalaryThresholdInput(
                # No stated amount but a salary/SMIC question: reference mode (gross None).
                gross_amount=float(salary_gross) if salary_gross is not None else None,
                period=state.get("salary_period", "annual"),
                cadre=bool(state.get("salary_cadre", False)),
                regime_id=state.get("regime_id") or "general",
            )
            salary_tool = deps.salary_tool
            tasks.append(("compute_salary_thresholds", lambda: salary_tool.execute(salary_params)))
        if deps.employer_tool is not None and state.get("employer_query"):
            clean_emp = scrub_pii(str(state["employer_query"])).text
            if len(clean_emp) >= 2:
                emp_params = EmployerLookupInput(query=clean_emp[:120])
                employer_tool = deps.employer_tool
                tasks.append(("lookup_employer", lambda: employer_tool.execute(emp_params)))
        if deps.tension_tool is not None:
            rome_code = state.get("rome_code")
            job_query = state.get("job_query")
            tension_mode = state.get("tension_mode")
            region_code = state.get("region_code")
            tension_regime_id = state.get("regime_id") or "general"
            tension_params: JobTensionInput | None = None
            if rome_code:
                tension_params = JobTensionInput(
                    rome_code=str(rome_code), region_code=region_code, regime_id=tension_regime_id
                )
            elif tension_mode == "list_region" and region_code:
                tension_params = JobTensionInput(
                    mode="list_region", region_code=region_code, regime_id=tension_regime_id
                )
            elif job_query:
                tension_params = JobTensionInput(
                    mode="search_job",
                    job_query=str(job_query)[:80],
                    region_code=region_code,
                    regime_id=tension_regime_id,
                )
            if tension_params is not None:
                tension_tool = deps.tension_tool
                tasks.append(("lookup_job_tension", lambda: tension_tool.execute(tension_params)))
        return tasks

    def retrieve(state: AskState) -> AskState:
        query = _enrich_query_with_permit_type(
            _retrieval_query(state["question"], state.get("history") or ()),
            state["question"],
            state.get("permit_type"),
            state["lang"],
        )
        commune_code = state.get("commune_code")
        tool_tasks = _planned_tools(state)
        # A standalone French question already lexically matches the French sources; the
        # extractor's French query is only forwarded for English questions or follow-ups
        # whose resolved context the raw question text does not carry.
        search_query_fr = state.get("search_query_fr")
        retrieval_query = (
            search_query_fr
            if search_query_fr and (state["lang"] != "fr" or bool(state.get("history")))
            else None
        )
        # Validate `AskState.intent_topic` against the two literals; else fall back to regex.
        # When the extract call was skipped, a confident Jev `topic` stands in for it —
        # `topic` also drives `governing` for treaty regimes in `precedence.decide`, so this
        # keeps governing-source ranking right without the extractor (JEV_TOPIC_MIN_CONFIDENCE).
        jev_state = state.get("jev")
        raw_topic = cast(Topic | None, state.get("intent_topic"))
        if (
            raw_topic is None
            and jev_state is not None
            and jev_state.confidences.get("topic", 0.0) >= JEV_TOPIC_MIN_CONFIDENCE
        ):
            raw_topic = jev_state.topic
        topic_override: Topic | None = None
        if raw_topic == "rights" or raw_topic == "procedure":
            topic_override = raw_topic

        # Soft-routing rule (D-040 update): explicit request fields (nationality, regime_id)
        # are HARD filters — only that regime is searched. An INFERRED regime (Jev or regex
        # fallback) is a SOFT label: it unions with "general" so no inferred classifier
        # label can erase valid general CESEDA evidence before reranking, but the fan-out
        # is capped at 2 non-general regimes + "general" (never 4 parallel searches):
        # the deterministic detect_regime() hit is prioritised FIRST, then Jev's top
        # non-general regimes in probability order. `precedence.py` still enforces treaty
        # superiority / governing_source_cited_first on the merged pool; the Jev Score
        # reranker is OFF by default (D-040 addendum, `JEV_RERANK_ENABLED` opt-in) and,
        # when on, prunes irrelevant chunks on top of that order.
        jev = state.get("jev")
        explicit_regime = bool(state.get("explicit_regime_set"))
        primary_regime = state.get("regime_id") or "general"
        regime_ids_to_try: list[str] = []
        if explicit_regime:
            regime_ids_to_try = [primary_regime]
        else:
            non_general: list[str] = []
            # Deterministic detect_regime joins the soft union first: a treaty regime
            # detected in the question text is never erased by a Jev "general" label —
            # its bucket stays in the retrieval pool ahead of the Jev picks.
            detected = detect_regime(state["question"], state.get("nationality_code"))
            if detected != "general":
                non_general.append(detected)
            # Jev-driven fan-out only when Jev's ARGMAX regime is non-general: when the
            # argmax is "general", a secondary regime sitting at the 0.25 threshold (e.g.
            # eu_eea_swiss on a Blue-Card question, golden v2_022) pollutes the merged pool
            # with a wrong-regime bucket and costs governing-first / figure recall.
            jev_dual = (
                dual_regimes(jev)
                if jev is not None and jev.regime != "general" and jev.regime_probabilities
                else []
            )
            for r in jev_dual:
                if r != "general" and r not in non_general and len(non_general) < 2:
                    non_general.append(r)
            if (
                primary_regime != "general"
                and primary_regime not in non_general
                and len(non_general) < 2
            ):
                non_general.append(primary_regime)
            # Soft union: inferred non-general regimes always include "general", last.
            regime_ids_to_try = [*non_general[:2], "general"]
        # Deduplicate while preserving order.
        seen: set[str] = set()
        dual_regime_ids: list[str] = []
        for r in regime_ids_to_try:
            if r not in seen:
                seen.add(r)
                dual_regime_ids.append(r)

        def _do_search(regime_id: str | None = None, drop_domain: bool = False) -> SearchResult:
            with tracer.observe("retrieve-sources", "retriever", input=text(tracer, query)) as obs:
                found = search(
                    deps.retriever,
                    query,
                    state["nationality"] == "algerian",
                    state["on"],
                    regime_id=regime_id,
                    domains=None if drop_domain else state.get("domains"),
                    nationality_iso=state.get("nationality_code"),
                    stage=state.get("stage"),
                    retrieval_query=retrieval_query,
                    topic_override=topic_override,
                    domain=None if drop_domain else state.get("domain"),
                )
                obs.update(
                    output=text(
                        tracer,
                        [
                            {
                                "id": c.id,
                                "title": c.title,
                                "score": round(c.score, 4),
                                "text": c.text,
                            }
                            for c in found.chunks
                        ],
                    ),
                    metadata={
                        "retrieved_chunk_ids": [c.id for c in found.chunks],
                        "governing": found.decision.governing,
                        "regime_id": found.decision.regime_id,
                        "topic": found.decision.topic,
                        "unindexed_agreement": found.decision.unindexed_agreement is not None,
                        "embedding_tokens": found.embedding_tokens,
                        "search_regime": regime_id,
                        "drop_domain": drop_domain,
                    },
                )
            return found

        def _merge_searches(results: list[SearchResult]) -> SearchResult:
            """Merge multiple SearchResults: combine chunks, keep the first decision."""
            if len(results) == 1:
                return results[0]
            all_chunks: list[RetrievedChunk] = []
            seen_ids: set[str] = set()
            for r in results:
                for c in r.chunks:
                    if c.id not in seen_ids:
                        seen_ids.add(c.id)
                        all_chunks.append(c)
            # Sort by score descending for a stable merged order, then re-apply the
            # deterministic precedence order so governing treaty chunks always rank
            # ahead of general CESEDA chunks in the merged pool.
            all_chunks.sort(key=lambda c: -c.score)
            ordered = order(all_chunks, results[0].decision)
            tokens = sum(r.embedding_tokens for r in results)
            return SearchResult(
                chunks=ordered,
                decision=results[0].decision,
                embedding_tokens=tokens,
                pool_chunks=tuple(all_chunks),
            )

        def _do_all_searches() -> SearchResult:
            """Run search for each dual regime in parallel threads and merge."""
            if len(dual_regime_ids) <= 1:
                return _do_search(dual_regime_ids[0] if dual_regime_ids else primary_regime)
            with ThreadPoolExecutor(max_workers=len(dual_regime_ids)) as pool:
                futs = [pool.submit(_do_search, rid) for rid in dual_regime_ids]
                return _merge_searches([f.result() for f in futs])

        def _apply_reranker(found: SearchResult) -> tuple[SearchResult, int]:
            """Post-retrieval Jev Score reranker (D-040, OPT-IN via `JEV_RERANK_ENABLED`,
            default OFF — D-040 addendum): score top candidates on the 4-level rubric, keep
            those above RERANK_THRESHOLD. Falls back to un-reranked order on timeout/error.
            When the flag is off the hybrid BM25 + vector + `precedence.order` result is
            returned untouched and `kept` is the full chunk count (no retry fires)."""
            if jev is None or not jev_rerank_opted_in() or not found.chunks:
                return found, len(found.chunks)
            top = found.chunks[:20]
            reranked = rerank_chunks_sync(query, top, threshold=RERANK_THRESHOLD)
            kept_count = len(reranked)
            if reranked:
                # Below-threshold chunks inside the top-20 are dropped (not re-appended);
                # only the un-reranked tail beyond the top slice survives, after the
                # kept ones. Precedence order is re-applied so a governing treaty chunk
                # still ranks ahead of general CESEDA chunks after Jev reranking.
                merged_chunks = reranked + found.chunks[len(top) :]
                merged = SearchResult(
                    chunks=order(merged_chunks, found.decision),
                    decision=found.decision,
                    embedding_tokens=found.embedding_tokens,
                    pool_chunks=found.pool_chunks,
                )
                return merged, kept_count
            return found, 0

        def _do_search_with_rerank() -> tuple[SearchResult, int, bool]:
            """Full retrieval pipeline: search → optional rerank (off by default,
            `JEV_RERANK_ENABLED`) → optional 1-retry with widened filters if the reranker
            is on and zero chunks pass its threshold."""
            found = _do_all_searches()
            reranked, kept = _apply_reranker(found)
            retried = False
            if kept == 0 and jev is not None and jev_rerank_opted_in():
                # Bounded 1-retry: widen filters (drop domain, broaden regime to general).
                widened = _do_search(regime_id="general", drop_domain=True)
                reranked2, kept2 = _apply_reranker(widened)
                retried = True  # the retry fired, regardless of its outcome
                if kept2 > 0:
                    reranked, kept = reranked2, kept2
            return reranked, kept, retried

        want_office = bool(commune_code and deps.local_office is not None)
        if want_office or tool_tasks:
            with ThreadPoolExecutor(max_workers=4) as pool:
                search_fut = pool.submit(_do_search_with_rerank)
                office_fut = pool.submit(_lookup_office, commune_code) if want_office else None
                tool_futs = [(name, pool.submit(_run_tool, name, fn)) for name, fn in tool_tasks]
                found, reranker_kept, retried = search_fut.result()
                office = office_fut.result() if office_fut is not None else None
                tool_outputs = [
                    out
                    for _, fut in tool_futs
                    if (out := fut.result()) is not None
                    # A valid "not in Sirene" employer lookup carries no citable fact or
                    # useful card: drop it, so /ask behaves exactly as before the
                    # negative-lookup distinction (no empty tool card or fake citation).
                    and not (out.tool_name == "lookup_employer" and out.card.get("found") is False)
                ]
        else:
            found, reranker_kept, retried = _do_search_with_rerank()
            office = None
            tool_outputs = []
        if office is not None:
            tool_outputs = [*tool_outputs, _office_tool_output(office)]
        # Regime Pack (CAG layer): deterministically merge the active regime's high-priority
        # grounded chunks into the hybrid result, deduplicated by chunk id, so governing
        # sources (treaty article 7, F2733, F2215, R. 5221-20, arrete 2021-04-01) survive
        # even when hybrid top-k retrieval misses them. Off when `deps.pack_source` is None.
        pack_ids: list[str] = []
        if deps.pack_source is not None:
            pack_regime = state.get("regime_id") or "general"
            if pack_regime in REGIME_PACKS:
                context = pack_context(state.get("stage"), state.get("domain"))
                pack = deps.pack_source.pack_chunks(pack_regime, context, state["on"])
                if pack:
                    found, pack_ids = merge_pack(found, pack)
        invoked = [o.tool_name for o in tool_outputs]
        return {
            "search": found,
            "local_office": office,
            "tool_outputs": tool_outputs,
            "tools_invoked": invoked,
            "dual_regime_ids": dual_regime_ids,
            "retrieval_retried": retried,
            "reranker_kept_count": reranker_kept,
            "regime_pack_chunk_ids": pack_ids,
        }

    def after_retrieve(state: AskState) -> str:
        has_tools = bool(_collect_tool_facts(state.get("tool_outputs", [])))
        return "answer" if (state["search"].chunks or has_tools) else "abstain"

    def answer(state: AskState) -> AskState:
        found = state["search"]
        history = state.get("history") or []
        tool_facts = _collect_tool_facts(state.get("tool_outputs", []))
        # The answer prompt sees the same permit-type-enriched question as retrieval, so an
        # explicitly selected permit (request panel) is part of the prompt context even when
        # the question text alone does not mention it.
        prompt_question = _enrich_query_with_permit_type(
            state["question"], state["question"], state.get("permit_type"), state["lang"]
        )
        with tracer.observe("generate-answer", "generation") as obs:
            try:
                draft = _invoke_answerer(
                    deps.answerer, state, found, history, tool_facts, question=prompt_question
                )
            except Exception:
                if deps.fallback_answerer is None:
                    raise
                log.warning("primary answerer failed; using fallback answerer")
                draft = _invoke_answerer(
                    deps.fallback_answerer,
                    state,
                    found,
                    history,
                    tool_facts,
                    question=prompt_question,
                )
                obs.update(metadata={"fallback_answerer": True})
            obs.update(
                model=draft.model or None,
                input=text(tracer, [{"role": "user", "content": draft.prompt}]),
                output=text(
                    tracer,
                    {
                        "declined": draft.declined,
                        "sentences": [
                            {"text": s.text, "source_ids": list(s.chunk_ids)}
                            for s in draft.sentences
                        ],
                    },
                ),
                usage_details={
                    "input_tokens": draft.prompt_tokens,
                    "output_tokens": draft.completion_tokens,
                },
                metadata={"prompt_version": draft.prompt_version},
            )
        # Tool data should still reach the user: when the model returns no sentence, fall back
        # to a minimal grounded answer built from the deterministic tool facts (still validated
        # by check_citations before the user sees it). When the model declined, only facts that
        # answer a lookup question (salary, employer, job tension) may rescue the answer:
        # local-office facts (a prefecture's address or contact details) are tangential to the
        # question asked and must never turn a considered decline into an answer — g031, a
        # question about processing delays no official source states.
        if tool_facts and not draft.sentences:
            rescuable = (
                tool_facts
                if not draft.declined
                else _non_office_facts(state.get("tool_outputs", []))
            )
            if rescuable:
                draft = _tool_fact_fallback(draft, rescuable)
        return {"draft": draft}

    def check_citations(state: AskState) -> AskState:
        tool_facts = _collect_tool_facts(state.get("tool_outputs", []))
        citable = citable_texts(
            state["search"].chunks, state.get("rules", []), state["lang"], tool_facts
        )
        with tracer.observe(
            "check-citations",
            "guardrail",
            input=text(
                tracer,
                [
                    {"text": s.text, "source_ids": list(s.chunk_ids)}
                    for s in state["draft"].sentences
                ],
            ),
        ) as obs:
            checked = check(state["draft"].sentences, citable)
            # Same grounded fallback when the model answered but every sentence was dropped:
            # tool facts are citable, so answer from them instead of abstaining.
            if not checked.kept and tool_facts and not state["draft"].declined:
                fallback = _tool_fact_fallback(state["draft"], tool_facts)
                checked = check(fallback.sentences, citable)
            # Optional two-tier entailment gate (off by default): a fast System 1 Noul per
            # kept claim sentence drops clearly unsupported ones; mid-band probabilities
            # escalate to the LLM judge inside the gate. `unsupported` drops feed the same
            # abstain gate as citation drops.
            if deps.entailment_gate is not None and any(s.role == "claim" for s in checked.kept):
                judged = deps.entailment_gate.check(state["question"], checked.kept, citable)
                bad = {id(v.sentence): v for v in judged.verdicts if v.verdict == "unsupported"}
                if bad:
                    # Never strand a governing citation: when an unsupported sentence is the
                    # last kept carrier of a treaty/statute chunk or of a regime-pack chunk,
                    # the sentence stays (with its citation) instead of being dropped —
                    # dropping it would silently lose the governing/expected source from the
                    # answer (seen on v2_027 treaty art. 11 and v3_006 F2651).
                    survivors = [s for s in checked.kept if id(s) not in bad]
                    carried: dict[str, int] = {}
                    for s in survivors:
                        for cid in s.chunk_ids:
                            carried[cid] = carried.get(cid, 0) + 1
                    by_chunk = {c.id: c for c in state["search"].chunks}
                    pack_ids = set(state.get("regime_pack_chunk_ids") or [])
                    protected: set[int] = set()
                    for s in checked.kept:
                        if id(s) not in bad:
                            continue
                        if any(
                            carried.get(cid, 0) == 0
                            and cid in by_chunk
                            and (
                                by_chunk[cid].source_type in ("treaty", "law") or cid in pack_ids
                            )
                            for cid in s.chunk_ids
                        ):
                            protected.add(id(s))
                    drop = {k for k in bad if k not in protected}
                    kept = [s for s in checked.kept if id(s) not in drop]
                    dropped = [
                        *checked.dropped,
                        *[
                            DroppedSentence(s, "unsupported", bad[id(s)].reason)
                            for s in checked.kept
                            if id(s) in drop
                        ],
                    ]
                    checked = CheckedAnswer(kept, dropped)
            evidence_count = len(state["search"].chunks) + len(tool_facts)
            reason = abstain_reason(evidence_count, state["draft"].declined, checked)
            obs.update(
                output=text(
                    tracer,
                    {
                        "removed": [
                            {"text": d.sentence.text, "reason": d.reason, "detail": d.detail}
                            for d in checked.dropped
                        ]
                    },
                ),
                metadata={
                    "kept_sentences": len(checked.kept),
                    "removed_sentences": len(checked.dropped),
                    "removed_reasons": [d.reason for d in checked.dropped],
                    "abstain_reason": reason,
                },
            )
        return {"checked": checked, "abstain_reason": reason or ""}

    def after_check(state: AskState) -> str:
        return "abstain" if state.get("abstain_reason") else "respond"

    def respond(state: AskState) -> AskState:
        found, checked = state["search"], state["checked"]
        by_id = {c.id: c for c in found.chunks}
        rules = {r.ref: r for r in state.get("rules", [])}
        tool_outputs = state.get("tool_outputs", [])
        tool_by_id = {
            f"tool:{fact.id}": (fact, out.tool_name) for out in tool_outputs for fact in out.facts
        }
        numbers: dict[str, int] = {}
        sources: list[dict[str, Any]] = []
        sentences = []
        block_inputs: list[tuple[str | None, Literal["prose", "bullet"], dict[str, Any]]] = []
        for sentence in checked.kept:
            refs = []
            for cited in sentence.chunk_ids:
                rule = rules.get(cited)
                tool_entry = tool_by_id.get(cited)
                if rule:
                    ref = rule.source_ref
                elif tool_entry:
                    ref = f"tool:{tool_entry[1]}"
                else:
                    ref = by_id[cited].source_ref
                if ref not in numbers:
                    numbers[ref] = len(numbers) + 1
                    if rule:
                        sources.append(_rule_source(rule, numbers[ref], state["on"]))
                    elif tool_entry:
                        sources.append(
                            _tool_source(tool_entry[0], tool_entry[1], numbers[ref], state["on"])
                        )
                    else:
                        sources.append(_source(by_id[cited], numbers[ref], state["on"]))
                refs.append(numbers[ref])
            item = {"text": sentence.text, "sources": sorted(set(refs))}
            sentences.append(item)
            block_inputs.append((sentence.section, sentence.style, item))
        extra = []
        # Only the Algerian agreement carries the notice (`notice_key` in regimes.yaml):
        # Tunisian and Moroccan agreements govern partially, without that wording.
        if (
            found.decision.governing == "agreement"
            and get_regime(found.decision.regime_id).notice_key == "algerian_agreement"
        ):
            extra.append("agreement_governs")
        if state["nationality"] == "unknown":
            extra.append("algerian_rules_differ")
        if state["scope"].personal:
            extra.append("personal")
        # D-033: a non-indexed Franco-bilateral agreement (SN, CI, ...) never changes which
        # sources govern, but the answer must carry the caveat as a deterministic notice —
        # never as a model sentence, which the citation gate would drop (`no_citation`).
        unindexed_agreement = found.decision.unindexed_agreement
        office = state.get("local_office")
        # With the conversational extractor active, the advisor prompt already asks its own
        # prose follow-up — don't double-ask the hardcoded location question.
        next_question = (
            None
            if state.get("commune_code") or deps.extractor is not None
            else _NEXT_QUESTION_LOCATION[state["lang"]]
        )
        return {
            "response": {
                "kind": "answer",
                "lang": state["lang"],
                "lang_detected": state.get("lang_detected", True),
                "model": state["draft"].model or None,
                "sentences": sentences,
                "blocks": _group_blocks(block_inputs),
                # Never suggest a follow-up the system cannot deliver: keep only questions
                # the deterministic scope classifier routes as in_scope.
                "follow_ups": [
                    fu
                    for fu in state["draft"].follow_ups
                    if classify(scrub_pii(fu).text, enabled_topics=deps.enabled_topics).route
                    == "in_scope"
                ],
                "missing_context": _missing_context(state, state["draft"].missing_context),
                "next_question": next_question,
                "local_office": office_to_dict(office) if office else None,
                "tool_cards": [
                    o.card for o in tool_outputs if o.tool_name != "lookup_local_office"
                ],
                "sources": sources,
                "links": [],
                "governing": found.decision.governing,
                "regime_id": found.decision.regime_id,
                "notices": _notices(state, *extra)
                + (
                    [texts.unindexed_agreement_notice(state["lang"], unindexed_agreement)]
                    if unindexed_agreement
                    else []
                ),
            }
        }

    def refuse(state: AskState) -> AskState:
        return {"response": _fixed(state, "refuse", state["scope"].reason)}

    def handoff(state: AskState) -> AskState:
        response = _fixed(state, "handoff", state["scope"].reason)
        response["links"] = texts.handoff_links(state["scope"].reason, state["lang"])
        office = _lookup_office(state.get("commune_code"))
        if office is not None:
            response["local_office"] = office_to_dict(office)
        return {"response": response}

    def abstain(state: AskState) -> AskState:
        response = _fixed(state, "abstain", None)
        found = state.get("search")
        if found and found.chunks:
            top = found.chunks[0]
            response["sources"] = [_source(top, 1, state["on"])]
        office = state.get("local_office")
        if office is not None:
            response["local_office"] = office_to_dict(office)
        tool_outputs = [
            o for o in state.get("tool_outputs", []) if o.tool_name != "lookup_local_office"
        ]
        if tool_outputs:
            response["tool_cards"] = [o.card for o in tool_outputs]
        response["abstain_reason"] = state.get("abstain_reason") or "no_retrieval"
        response["missing_context"] = _missing_context(state, forced=_MISSING_CONTEXT_ORDER)
        # Conversational advisor: even when no source answers, ask one clarifying question
        # that never re-asks a profile field already known.
        if response["abstain_reason"] == "model_declined":
            response["next_question"] = _clarify_question(state)
        return {"response": response}

    graph = StateGraph(AskState)
    graph.add_node("route", route)
    graph.add_node("extract", extract_entities)
    graph.add_node("clarify", clarify)
    graph.add_node("orient", orient)
    graph.add_node("eligibility", eligibility)
    graph.add_node("retrieve", retrieve)
    graph.add_node("answer", answer)
    graph.add_node("check_citations", check_citations)
    graph.add_node("respond", respond)
    graph.add_node("refuse", refuse)
    graph.add_node("handoff", handoff)
    graph.add_node("abstain", abstain)
    graph.add_edge(START, "route")
    graph.add_conditional_edges("route", after_route, ["refuse", "handoff", "extract"])
    graph.add_edge("extract", "clarify")
    graph.add_conditional_edges("clarify", after_clarify, ["orient", "eligibility"])
    graph.add_edge("orient", END)
    graph.add_edge("eligibility", "retrieve")
    graph.add_conditional_edges("retrieve", after_retrieve, ["answer", "abstain"])
    graph.add_edge("answer", "check_citations")
    graph.add_conditional_edges("check_citations", after_check, ["respond", "abstain"])
    for terminal in ("respond", "refuse", "handoff", "abstain"):
        graph.add_edge(terminal, END)
    return graph.compile()


def _fixed(state: AskState, kind: Kind, topic: str | None) -> dict[str, Any]:
    return {
        "kind": kind,
        "lang": state["lang"],
        "lang_detected": state.get("lang_detected", True),
        "model": None,
        "sentences": [{"text": texts.response(kind, state["lang"], topic), "sources": []}],
        "blocks": [],
        "follow_ups": [],
        "missing_context": [],
        "next_question": None,
        "local_office": None,
        "tool_cards": [],
        "sources": [],
        "links": [],
        "governing": None,
        "regime_id": None,
        "notices": _notices(state),
        "reason": topic,
    }
