"""The PermiPath agent as a LangGraph `StateGraph` (diagram in docs/architecture.md).

    route ──out of scope──▶ refuse
      │  ──handoff───────▶ handoff
      ▼
    extract ─▶ clarify ──vague renewal, permit type unknown──▶ orient
                │
                ▼
            eligibility ─▶ retrieve ──nothing found──▶ abstain
                          │
                          ▼
                        answer ─▶ check_citations ──no supported sentence──▶ abstain
                                     │
                                     ▼
                                  respond

Phase 3 wiring: the per-turn state machine lives in `rag.turn_state`. `route`
normalises the request with `ingest_request` (full `ConversationState` or legacy flat
`/ask` fields), scrubs PII, classifies scope (with history-injection screening) and runs
the state-aware Jev router (`known_profile` / `active_topic` built from the prior state).
`extract` calls the injected `IntentExtractor` for a `TurnDelta` — skipped automatically on
a French `continue` turn already covered by the prior frame when Jev is confident and no
slot/profile update or unparsed ui_edit is present. `clarify` reduces the turn
(`reduce_turn_state` + `derive_profile` + `compile_turn_plan`) and `eligibility` /
`retrieve` / regime pack / tools consume the `TurnPlan` exclusively. The legacy
per-request `AskState` keys stay populated for compatibility and evals; the structured
`conv_state` / `derived` / `plan` / `turn_delta` keys are the new authoritative state.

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

from guardrails import texts
from guardrails.nationality import detect_regime, detect_unindexed_iso
from guardrails.pii import scrub_pii
from guardrails.scope import ScopeDecision, classify, detect_history_injection
from ingestion.annuaire.client import LocalOffice
from rag.abstain import abstain_reason
from rag.answer import MISSING_CONTEXT_KEYS, Answerer, DraftAnswer
from rag.citations import (
    AnswerSentence,
    CheckedAnswer,
    DroppedSentence,
    check,
    sanitise_summary,
)
from rag.dossier import Dossier
from rag.entailment import TwoTierEntailmentGate
from rag.extract import ExtractedIntent, IntentExtractor
from rag.faithfulness import citable_texts
from rag.jev_router import (
    EXTRACT_SKIP_THRESHOLD,
    JEV_TOPIC_MIN_CONFIDENCE,
    MENTIONS_NATIONALITY_OVERRIDE_THRESHOLD,
    MENTIONS_NATIONALITY_SKIP_THRESHOLD,
    MISSING_CONTEXT_THRESHOLD,
    RERANK_THRESHOLD,
    SUBJECT_REGIME_UNCERTAIN_PROB,
    JevRouting,
    classify_routing_sync,
    handoff_override_allowed,
    rerank_chunks_sync,
)
from rag.jev_router import enabled as jev_enabled
from rag.jev_router import rerank_opted_in as jev_rerank_opted_in
from rag.local_office import LocalOfficeLookup, office_to_dict
from rag.locations import (
    LocationSearcher,
    ResolvedLocation,
    match_region_in_text,
    resolve_location_text,
)
from rag.precedence import Topic, get_regime, order, regime_for_iso, regime_governs_domain
from rag.regime_pack import RegimePackSource, merge_pack
from rag.retrieval import RetrievedChunk
from rag.rules import RuleRow, RulesLookup, scoped_lookup
from rag.search import Retriever, SearchResult, search
from rag.tracing import NOOP, Tracer, text
from rag.turn_state import (
    AllowedPermitType,
    CaseProfile,
    ConversationState,
    DerivedProfile,
    NationalityLabel,
    TopicFrame,
    TurnDelta,
    TurnPlan,
    TurnRelation,
    active_nationality_iso,
    active_permit,
    compile_turn_plan,
    derive_profile,
    has_comparative_focus,
    ingest_request,
    reduce_turn_state,
    to_legacy_dossier,
    unparsed_ui_edit_keys,
)
from tools.employer import EmployerLookupInput
from tools.runtime import ToolFact, ToolOutput
from tools.salary import SalaryThresholdInput
from tools.tension import JobTensionInput, _normalize_label

Kind = Literal["answer", "refuse", "handoff", "abstain"]
Nationality = Literal["algerian", "tunisian", "moroccan", "other", "unknown"]
MissingContext = Literal["nationality", "permit_type", "stage", "city"]

log = logging.getLogger(__name__)

# Fixed display order: the most decisive variable first (prompt priority: permit type,
# then nationality, then city).
_MISSING_CONTEXT_ORDER: tuple[MissingContext, ...] = (
    "permit_type",
    "nationality",
    "stage",
    "city",
)

# Extractor-skip gate (Phase 3): on a French `continue` turn already covered by a prior
# frame, the extract LLM call is skipped only when Jev is confident the turn neither updates
# the profile nor needs slot extraction, no ui_edit carries unparsed location/text, and
# the question is not a vague renewal (whose permit type the orient gate depends on).
_TURN_RELATION_SKIP_CONFIDENCE = 0.85
"""Minimum Jev `turn_relation` confidence for the extractor skip to fire."""
_UPDATES_PROFILE_SKIP_THRESHOLD = 0.30
"""Jev `updates_profile` Noul below this means the turn states no personal fact."""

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

# Vague renewal questions ("comment renouveler mon titre ?") route to the `orient` node, which
# answers with the general principle and one follow-up question instead of dumping every
# permit-type procedure at once.
_RENEWAL_INTENT_RE = re.compile(
    r"renouvel|prolong|extend|renew|\bextend\b|\bprolongation\b",
    re.IGNORECASE,
)

_STAGE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "renewing",
        re.compile(r"renouvel|renouvl|prolong|\brenew|\bextend\b|prolongation", re.IGNORECASE),
    ),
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
    (
        "resident",
        re.compile(
            r"carte de r[ée]sident|certificat de r[ée]sidence de (?:10|dix) ans|"
            r"titre de s[ée]jour de (?:10|dix) ans|10-year resi|ten-year resi|"
            r"long-term (?:eu )?resident",
            re.IGNORECASE,
        ),
    ),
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
    "resident": {"fr": "carte de résident de 10 ans", "en": "10-year resident card"},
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


def _mentioned_permit_types(question: str) -> list[AllowedPermitType]:
    """All permit types literally named in `question`, in `_PERMIT_TYPE_PATTERNS` order."""
    return [
        cast(AllowedPermitType, value)
        for value, pattern in _PERMIT_TYPE_PATTERNS
        if pattern.search(question)
    ]


def _ground_subject_permit(question: str, delta: TurnDelta) -> TurnDelta:
    """Generic grounding check for `delta.subject_permit` against `_PERMIT_TYPE_PATTERNS`.

    If the extractor emits a `subject_permit` that is NOT mentioned in `question`, while
    `question` literally names another permit type, prefer the permit literally named in
    `question` (excluding `delta.profile_patch.get("current_permit")` when another permit is
    also named, so cross-permit questions keep their target permit).
    """
    extracted = delta.subject_permit
    if extracted is None or _question_mentions_permit_type(question, extracted):
        return delta
    mentioned = _mentioned_permit_types(question)
    if not mentioned:
        return delta
    current = delta.profile_patch.get("current_permit")
    candidates = [p for p in mentioned if p != current] or mentioned
    return delta.model_copy(update={"subject_permit": candidates[0]})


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
    """Content domain of the question (from the topic frame, with a civil_status regex
    fallback); gates treaty regimes via `regime.governed_domains` in `precedence.decide`."""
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
    """Residence permit type of the current topic frame; drives the orient branch."""
    on: date
    history: list[tuple[str, str]]
    stage: str | None
    """Journey stage of the current topic frame; softly boosts matching chunks."""
    search_query_fr: str | None
    """Standalone French retrieval query from the extractor (the plan's `lexical_query`)."""
    intent_topic: str | None
    """Explicitly determined question topic ("rights" / "procedure"); replaces the regex topic
    fallback in `precedence.decide` via `search(topic_override=...)`."""
    state: dict[str, Any] | None
    """Optional full `ConversationState` JSON carried by a multi-turn request."""
    ui_edits: dict[str, Any]
    """Explicit UI edits for this turn (from `"ui_edits"` or legacy flat request fields)."""
    # Filled by the nodes
    scope: ScopeDecision
    jev: JevRouting | None
    """Jev routing signals; None when the router is disabled or fell back."""
    conv_state: ConversationState | None
    """The reduced `ConversationState` for this turn (Phase 1 `rag.turn_state`)."""
    derived: DerivedProfile | None
    """Derived runtime profile (regime, geo codes) — never accepted as input."""
    turn_delta: TurnDelta | None
    """The extractor's `TurnDelta` for this turn (empty when the extractor was skipped)."""
    plan: TurnPlan | None
    """The compiled `TurnPlan` consumed exclusively by eligibility/retrieve/regime pack/tools."""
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
    """Mirror of `plan.retrieval_regimes` (the regimes retrieved for this turn)."""
    retrieval_retried: bool
    """True when the bounded 1-retry evidence gate fired with widened filters (D-040)."""
    reranker_kept_count: int
    """How many chunks survived the post-retrieval Jev Score reranker (D-040, opt-in via
    `JEV_RERANK_ENABLED`). Equals the full chunk count when the reranker is off (default,
    D-040 addendum)."""
    extract_skipped: bool
    """True when the `extract` LLM call was skipped by the Phase-3 state-aware gate."""
    jev_missing_fields: list[str]
    """Missing-context keys flagged by Jev's lazy-prompt triage (D-040), merged into the
    response's `missing_context` chips."""
    dossier: Dossier | None
    """Legacy projection of `conv_state`/`derived` (`turn_state.to_legacy_dossier`), kept for
    backward compatibility; new logic uses `conv_state`/`plan`."""
    regime_pack_chunk_ids: list[str]
    """Ids of Regime Pack (CAG) chunks merged into `search` beyond hybrid retrieval."""


def _missing_context(
    state: AskState, flagged: Sequence[str] = (), forced: Sequence[str] = ()
) -> list[str]:
    """Context variables the UI should offer to collect inline. The state is ground truth for
    what the user already provided (explicit request fields, extraction, history detection):
    a variable flagged by the model, Jev lazy-prompt triage, or the orient branch but already
    present is never asked for again. `forced` adds candidates regardless of the model."""
    plan = state.get("plan")
    frame = plan.effective_state.frame if plan is not None else None
    provided = {
        "nationality": state.get("nationality", "unknown") != "unknown",
        "permit_type": bool(
            (plan.effective_permit if plan is not None else None) or state.get("permit_type")
        ),
        "stage": bool((frame.stage if frame is not None else None) or state.get("stage")),
        "city": bool(
            (plan.effective_state.profile.commune_code if plan is not None else None)
            or state.get("commune_code")
        ),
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
        self,
        question: str,
        previous_question: str | None = None,
        *,
        known_profile: str = "",
        active_topic: str = "",
    ) -> JevRouting | None: ...


class _DefaultJevLookup:
    """Production Jev lookup: calls TypeSafe when enabled, returns None on any failure."""

    def classify(
        self,
        question: str,
        previous_question: str | None = None,
        *,
        known_profile: str = "",
        active_topic: str = "",
    ) -> JevRouting | None:
        if not jev_enabled():
            return None
        try:
            return classify_routing_sync(
                question,
                previous_question,
                known_profile=known_profile,
                active_topic=active_topic,
            )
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
    """Optional silent intent extractor (returns a `TurnDelta`); None disables extraction."""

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
    # `dossier` and `pack_chunk_ids` drive the prefix-cache-friendly prompt layout in the
    # answerer: regime-pack block right after the static system block, dossier summary and
    # trimmed history after it.
    q = question if question is not None else state["question"]
    dossier = state.get("dossier")
    pack_chunk_ids = state.get("regime_pack_chunk_ids") or ()
    if tool_facts:
        return answerer.answer(
            q,
            state["lang"],
            found.chunks,
            found.decision,
            state.get("rules", []),
            history,
            tool_facts,
            dossier=dossier,
            pack_chunk_ids=pack_chunk_ids,
        )
    if history:
        return answerer.answer(
            q,
            state["lang"],
            found.chunks,
            found.decision,
            state.get("rules", []),
            history,
            dossier=dossier,
            pack_chunk_ids=pack_chunk_ids,
        )
    return answerer.answer(
        q,
        state["lang"],
        found.chunks,
        found.decision,
        state.get("rules", []),
        dossier=dossier,
        pack_chunk_ids=pack_chunk_ids,
    )


# ---------------------------------------------------------------------------
# Phase 3 turn-state helpers
# ---------------------------------------------------------------------------


def _known_profile_text(profile: CaseProfile) -> str:
    """Plain-text summary of the known profile facts, fed to the state-aware Jev router
    and the extractor (`known_profile`)."""
    values = profile.model_dump(exclude_none=True)
    parts = [
        f"{key}={value}"
        for key, value in values.items()
        if value is not None and value is not False and value != ""
    ]
    return ", ".join(parts) if parts else "none"


def _active_topic_text(frame: TopicFrame | None) -> str:
    """Plain-text summary of the active topic frame, fed to the state-aware Jev router and
    the extractor (`active_topic`)."""
    if frame is None:
        return "none"
    values = frame.model_dump(exclude_none=True)
    parts = [f"{key}={value}" for key, value in values.items() if value is not None and value != ""]
    return ", ".join(parts) if parts else "none"


def _state_summaries(state: ConversationState) -> tuple[str, str]:
    """`(known_profile, active_topic)` text summaries of the prior conversation state."""
    return _known_profile_text(state.profile), _active_topic_text(state.frame)


def _to_turn_delta(raw: Any) -> TurnDelta:
    """Normalise the extractor output to a `TurnDelta`.

    The Phase-2 `IntentExtractor` protocol returns a `TurnDelta`; the legacy
    `MistralIntentExtractor` (still wired as the no-DeepSeek-key fallback and in tests)
    returns an `ExtractedIntent`, which is mapped field-by-field here. Anything else
    (failure, unexpected shape) fails open to an empty delta."""
    if isinstance(raw, TurnDelta):
        return raw
    if isinstance(raw, ExtractedIntent):
        patch: dict[str, Any] = {}
        if raw.nationality_iso:
            patch["nationality_iso"] = raw.nationality_iso.upper()
        if raw.location_query:
            patch["location_query"] = raw.location_query
        if raw.salary_gross is not None:
            patch["salary_gross"] = raw.salary_gross
            patch["salary_period"] = raw.salary_period or "annual"
            if raw.salary_cadre is not None:
                patch["salary_cadre"] = raw.salary_cadre
        if raw.employer_query:
            patch["employer_query"] = raw.employer_query
        if raw.job_query:
            patch["occupation"] = raw.job_query
        return TurnDelta(
            profile_patch=patch,
            domain=raw.domain,
            subject_permit=raw.permit_type,
            stage=raw.journey_stage,
            intent_topic=raw.intent_topic,
            search_query_fr=raw.search_query_fr.strip() if raw.search_query_fr else None,
            tension_mode=raw.tension_mode,
        )
    return TurnDelta()


def _jev_frame_map(jev: JevRouting | None) -> dict[str, Any] | None:
    """Project a `JevRouting` onto the `{"topic": {...}}` mapping `reduce_turn_state` reads:
    domain/stage/intent_topic changes, gated on the minimum of their confidences."""
    if jev is None:
        return None
    confidence = min(
        jev.confidences.get("domain", 0.0),
        jev.confidences.get("stage", 0.0),
        jev.confidences.get("topic", 0.0),
    )
    topic: dict[str, Any] = {"confidence": confidence, "intent_topic": jev.topic}
    if jev.domain != "other":
        topic["domain"] = jev.domain
    if jev.stage != "none":
        topic["stage"] = jev.stage
    return {"topic": topic}


# Service-Public sheets covering CESEDA permits absent from complete-exclusivity treaties
# (e.g. algerian_1968). Used only to avoid spurious figure-matching auto-appends in
# `rag.citations.check`: explicit LLM citations remain untouched.
_NON_APPLICABLE_PERMIT_SHEETS: dict[str, tuple[str, ...]] = {
    "talent": ("F16922",),
    "talent_salarie_qualifie": ("F16922",),
    "talent_chercheur": ("F16922",),
    "talent_famille": ("F35792",),
    "carte_bleue_europeenne": ("F16922",),
    "rece": ("F17319",),
    "csp_etudiant": ("F35799",),
    "csp_salarie": ("F35799",),
    "cr_ld_ue": ("F17359",),
}

_REGIME_LABELS_EN: dict[str, str] = {
    "general": "General Regime (CESEDA)",
    "algerian_1968": "Franco-Algerian Agreement of 27 December 1968",
    "tunisian_1988": "Franco-Tunisian Agreement of 17 March 1988",
    "moroccan_1987": "Franco-Moroccan Agreement of 9 October 1987",
    "eu_eea_swiss": "EU / EEA / Swiss Free Movement",
}

_BRIEF_THRESHOLD_LABELS: dict[str, dict[Literal["fr", "en"], str]] = {
    "smic_salarie": {"fr": "Seuil SMIC (salarié)", "en": "SMIC floor (salarié)"},
    "rece_master_exemption": {
        "fr": "Seuil dispense opposable (RECE/Master)",
        "en": "Labour-test exemption (RECE/Master)",
    },
    "talent_salarie_qualifie": {
        "fr": "Seuil Talent salarié qualifié",
        "en": "Talent qualified employee threshold",
    },
    "carte_bleue_europeenne": {
        "fr": "Seuil Carte bleue européenne",
        "en": "EU Blue Card threshold",
    },
}


def _excluded_fallback_ids(chunks: Sequence[RetrievedChunk], regime_id: str) -> set[str]:
    """Chunk ids of non-applicable CESEDA permit sheets for complete-exclusivity regimes."""
    regime = get_regime(regime_id)
    if regime.exclusivity != "complete" or not regime.non_applicable_permits:
        return set()
    blocked_sheets: set[str] = set()
    for permit in regime.non_applicable_permits:
        blocked_sheets.update(_NON_APPLICABLE_PERMIT_SHEETS.get(permit, ()))
    return {c.id for c in chunks if c.source_type == "fact_sheet" and c.source_id in blocked_sheets}


def _fmt_eur(amount: Any, lang: Literal["fr", "en"]) -> str:
    val = float(amount)
    if lang == "fr":
        formatted = f"{val:,.2f}".replace(",", " ").replace(".", ",")
        if formatted.endswith(",00"):
            formatted = formatted[:-3]
        return f"{formatted} €"
    formatted = f"{val:,.2f}"
    if formatted.endswith(".00"):
        formatted = formatted[:-3]
    return f"€{formatted}"


def build_legal_brief(
    regime_id: str,
    lang: Literal["fr", "en"],
    rules: Sequence[RuleRow],
    tool_outputs: Sequence[ToolOutput],
    sources: Sequence[dict[str, Any]],
    local_office: LocalOffice | None,
    *,
    cited_rule_refs: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Build a deterministic `LegalBriefOut` payload from verified runtime artifacts only.

    Zero LLM-generated text or figures enter this object. Used both by `respond()` and by
    the `/ask/stream` early `brief` SSE frame.
    """
    regime = get_regime(regime_id)
    fr = lang == "fr"
    source_num_by_ref = {
        str(s.get("ref")): int(s["n"]) for s in sources if s.get("ref") and s.get("n")
    }
    facts: list[dict[str, Any]] = []

    for out in tool_outputs:
        card = out.card or {}
        tool_src = source_num_by_ref.get(f"tool:{out.tool_name}")
        if out.tool_name == "compute_salary_thresholds":
            monthly_gross = card.get("monthly_gross_eur")
            monthly_net = card.get("estimated_monthly_net_eur")
            if monthly_gross is not None:
                val = (
                    f"{_fmt_eur(monthly_gross, lang)} brut/mois"
                    if fr
                    else f"{_fmt_eur(monthly_gross, lang)} gross/mo"
                )
                if monthly_net is not None:
                    val += f" (~{_fmt_eur(monthly_net, lang)} net)"
                facts.append(
                    {
                        "label": "Salaire évalué (URSSAF)" if fr else "Salary evaluated (URSSAF)",
                        "value": val,
                        "status": "info",
                        "source": tool_src,
                    }
                )
            thresholds = card.get("thresholds")
            if isinstance(thresholds, dict):
                for key in (
                    "smic_salarie",
                    "talent_salarie_qualifie",
                    "rece_master_exemption",
                    "carte_bleue_europeenne",
                ):
                    entry = thresholds.get(key)
                    if not isinstance(entry, dict):
                        continue
                    applicable = entry.get("applicable", True)
                    meets = entry.get("meets")
                    req_annual = entry.get("required_annual_eur")
                    req_monthly = entry.get("required_monthly_eur")
                    if req_annual is not None:
                        req_text = (
                            f"{_fmt_eur(req_annual, lang)}/an"
                            if fr
                            else f"{_fmt_eur(req_annual, lang)}/yr"
                        )
                    elif req_monthly is not None:
                        req_text = (
                            f"{_fmt_eur(req_monthly, lang)}/mois"
                            if fr
                            else f"{_fmt_eur(req_monthly, lang)}/mo"
                        )
                    else:
                        continue
                    status: Literal["meets", "fails", "not_applicable", "info"]
                    if not applicable:
                        status = "not_applicable"
                    elif meets is True:
                        status = "meets"
                    elif meets is False:
                        status = "fails"
                    else:
                        status = "info"
                    # Keep applicable checks and notable non-applicable checks (talent/rece for DZ).
                    if status == "not_applicable" and key not in (
                        "talent_salarie_qualifie",
                        "rece_master_exemption",
                    ):
                        continue
                    label = _BRIEF_THRESHOLD_LABELS[key][lang]
                    facts.append(
                        {
                            "label": label,
                            "value": req_text,
                            "status": status,
                            "source": tool_src,
                        }
                    )
        elif out.tool_name == "lookup_job_tension":
            if card.get("applicable") is False:
                facts.append(
                    {
                        "label": "Métiers en tension" if fr else "Shortage occupation list",
                        "value": (
                            "Non applicable sous ce régime"
                            if fr
                            else "Not applicable under this regime"
                        ),
                        "status": "not_applicable",
                        "source": tool_src,
                    }
                )
            elif card.get("in_tension") is True:
                facts.append(
                    {
                        "label": "Métier en tension" if fr else "Shortage occupation",
                        "value": str(card.get("job_label") or ("Oui" if fr else "Yes")),
                        "status": "meets",
                        "source": tool_src,
                    }
                )
        elif out.tool_name == "lookup_employer" and card.get("name"):
            active = card.get("active")
            facts.append(
                {
                    "label": "Employeur (DINUM)" if fr else "Employer (DINUM)",
                    "value": str(card["name"]),
                    "status": (
                        "meets" if active is True else ("fails" if active is False else "info")
                    ),
                    "source": tool_src,
                }
            )

    allowed_rules = set(cited_rule_refs) if cited_rule_refs is not None else None
    seen_rule_vals: set[str] = set()
    for rule in rules:
        if len(facts) >= 6:
            break
        if allowed_rules is not None and rule.ref not in allowed_rules:
            continue
        r_label = rule.label_fr if fr else rule.label_en
        if rule.value in seen_rule_vals:
            continue
        seen_rule_vals.add(rule.value)
        facts.append(
            {
                "label": r_label,
                "value": rule.display_value(lang),
                "status": "info",
                "source": source_num_by_ref.get(rule.source_ref),
            }
        )

    portals: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    if local_office is not None:
        office_url = (
            local_office.appointment_url
            or local_office.website_url
            or local_office.service_public_url
        )
        if office_url and office_url not in seen_urls:
            seen_urls.add(office_url)
            portals.append({"label": local_office.office_name, "url": office_url})
    for s in sources:
        if len(portals) >= 4:
            break
        url = str(s.get("url") or "")
        title = str(s.get("title") or "")
        if url and title and url not in seen_urls:
            seen_urls.add(url)
            portals.append({"label": title, "url": url})

    return {
        "governing_regime": {
            "id": regime.id,
            "label": regime.label if fr else _REGIME_LABELS_EN.get(regime.id, regime.label),
            "exclusivity": regime.exclusivity,
        },
        "verified_facts": facts[:6],
        "official_portals": portals[:4],
    }


def build_graph(deps: Deps) -> Any:
    tracer = deps.tracer
    jev_lookup = deps.jev if deps.jev is not None else _DefaultJevLookup()

    def route(state: AskState) -> dict[str, Any]:
        # Normalise the request into (prior ConversationState, ui_edits): a multi-turn chat
        # carries a full "state", a legacy single-turn /ask payload is rebuilt from the
        # dossier + non-default flat fields.
        prior, ui_edits = ingest_request(state)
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
            # State-aware Jev routing: refine handoff only when scope.py already flagged it as
            # handoff via refusal_appeal (regex) and Jev disagrees, or when Jev detects an
            # active personal refusal that regex missed. scope.py remains the source of truth
            # for out_of_scope and injection. `known_profile`/`active_topic` carry the prior
            # conversation state so `turn_relation`/`updates_profile` are judged against it.
            jev: JevRouting | None = None
            try:
                prev_q = clean_history[-1][0] if clean_history else None
                known_profile, active_topic = _state_summaries(prior)
                jev = jev_lookup.classify(
                    scrubbed.text,
                    prev_q,
                    known_profile=known_profile,
                    active_topic=active_topic,
                )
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
                    "jev_turn_relation": jev.turn_relation if jev else None,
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
            # Phase 3 turn state: prior conversation state + this turn's ui_edits.
            "conv_state": prior,
            "ui_edits": ui_edits,
            # Legacy dossier projection of the prior state, kept for backward compat.
            "dossier": to_legacy_dossier(prior, derive_profile(prior)),
        }

    def after_route(state: AskState) -> str:
        return {"out_of_scope": "refuse", "handoff": "handoff"}.get(state["scope"].route, "extract")

    def extract_entities(state: AskState) -> dict[str, Any]:
        """Silent extraction of the turn's `TurnDelta` via the injected extractor.

        The extractor is skipped automatically when ALL of: the question is French, a prior
        topic frame exists, Jev classified the turn as `continue` with confidence >= 0.85,
        `updates_profile` < 0.30, `needs_slot_extraction` < `EXTRACT_SKIP_THRESHOLD`, no
        ui_edit carries unparsed location/text, and the question is not a vague renewal (whose
        permit type the orient gate depends on). On any failure the delta fails open empty.
        """
        prior = state.get("conv_state") or ConversationState()
        ui_edits = state.get("ui_edits") or {}
        jev = state.get("jev")
        lang = state.get("lang", "fr")
        question = state["question"]
        history = state.get("history") or ()
        frame = prior.frame
        vague_renewal = bool(
            _RENEWAL_INTENT_RE.search(question)
            and _detect_permit_type(question) is None
            and active_permit(prior) is None
        )
        # Never skip extraction while a comparative focus is active (so snap-back turns
        # like "Et pour moi ?" can clear `frame.subject_nationality_iso`) or whenever
        # Jev's Companion Noul flags a subject nationality/country mention (>= 0.30).
        comparative_focus_active = has_comparative_focus(prior)
        mentions_nationality = (
            jev.mentions_subject_nationality >= MENTIONS_NATIONALITY_SKIP_THRESHOLD
            if jev is not None
            else (
                detect_regime(question, None) != "general"
                or detect_unindexed_iso(question) is not None
            )
        )
        skip = (
            deps.extractor is not None
            and lang == "fr"
            and frame is not None
            and jev is not None
            and jev.turn_relation == "continue"
            and jev.confidences.get("turn_relation", 0.0) >= _TURN_RELATION_SKIP_CONFIDENCE
            and jev.updates_profile < _UPDATES_PROFILE_SKIP_THRESHOLD
            and jev.needs_slot_extraction < EXTRACT_SKIP_THRESHOLD
            and not unparsed_ui_edit_keys(ui_edits)
            and not vague_renewal
            and not mentions_nationality
            and not comparative_focus_active
        )
        if deps.extractor is None:
            return {"turn_delta": TurnDelta()}
        if skip:
            return {"turn_delta": TurnDelta(), "extract_skipped": True}
        known_profile, active_topic = _state_summaries(prior)
        with tracer.observe("extract-intent", "tool", input=text(tracer, question)) as obs:
            try:
                raw = deps.extractor.extract(question, history, known_profile, active_topic)
            except Exception:
                raw = None
            delta_probe = _to_turn_delta(raw)
            obs.update(
                metadata={
                    "hit": bool(delta_probe.model_dump(exclude_none=True, exclude_defaults=True))
                }
            )
        delta = _to_turn_delta(raw)
        # Resolve an extracted location mention deterministically (API Géo); the
        # deterministic region fallback fills what the extractor missed.
        updates: dict[str, Any] = {"turn_delta": delta}
        patch = dict(delta.profile_patch)
        location_query = patch.pop("location_query", None)
        resolved: ResolvedLocation | None = None
        if location_query and deps.location_searcher is not None:
            resolved = resolve_location_text(str(location_query), deps.location_searcher)
        if resolved is None:
            prev_q = history[-1][0] if history else ""
            region_fallback = match_region_in_text(f"{question} {prev_q}")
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
                patch["commune_code"] = resolved.commune_code
            if resolved.region_code and not resolved.commune_code:
                # Region-only resolution: keep the legacy key (the new profile derives the
                # region from the commune code in `derive_profile`).
                updates["region_code"] = resolved.region_code
        if patch != delta.profile_patch:
            delta = delta.model_copy(update={"profile_patch": patch})
            updates["turn_delta"] = delta
        return updates

    def clarify(state: AskState) -> AskState:
        """Reduce the turn into the new `ConversationState`, derive the profile and compile
        the `TurnPlan`; legacy per-request `AskState` keys are synced from the plan for
        compatibility (evals, `_missing_context`, the answerer's dossier prompt)."""
        prior = state.get("conv_state") or ConversationState()
        ui_edits = state.get("ui_edits") or {}
        question = state["question"]
        delta = _ground_subject_permit(question, state.get("turn_delta") or TurnDelta())
        jev = state.get("jev")
        lang = state.get("lang", "fr")
        history = state.get("history") or ()
        prev_q = history[-1][0] if history else ""
        raw_relation = jev.turn_relation if jev is not None else "continue"
        turn_relation = (
            cast(TurnRelation, raw_relation)
            if raw_relation in ("continue", "pivot", "correction")
            else "continue"
        )
        if prior.frame is None:
            # First turn of the conversation: always a pivot (zero frame carryover), even
            # when Jev was unavailable and defaulted to "continue".
            turn_relation = "pivot"
        # Deterministic frame fallbacks (only fill what the extractor/Jev/ui left null).
        fallbacks: dict[str, Any] = {}
        stage_fallback = _detect_stage(question, prev_q)
        if stage_fallback is not None:
            fallbacks["stage"] = stage_fallback
        permit_fallback = _detect_permit_type(question, prev_q)
        if permit_fallback is None:
            # An explicit request `permit_type` (a legacy ui_edit on `current_permit`) or a
            # permit carried in the prior profile still drives the frame's subject_permit
            # (and the orient gate), exactly like the legacy `permit_type` state key.
            permit_fallback = ui_edits.get("current_permit") or prior.profile.current_permit
        if permit_fallback is not None:
            fallbacks["subject_permit"] = permit_fallback
        domain_fallback = _detect_domain(question, prev_q)
        if domain_fallback is not None:
            fallbacks["domain"] = domain_fallback
        if prior.frame is None or turn_relation == "pivot":
            summary = (delta.search_query_fr or question).strip()
            if summary:
                fallbacks["topic_summary_fr"] = summary[:160]
        conv_state = reduce_turn_state(
            prior, ui_edits, delta, _jev_frame_map(jev), turn_relation, fallbacks
        )
        # Turn-level subject nationality / regime fallback when neither `ui_edits` nor
        # the structured extractor set/cleared nationality or regime on THIS turn:
        #   - Primary path (Jev active): use the `mentions_subject_nationality` Companion
        #     Noul + `subject_regime` truth table to set `frame.subject_regime_override`
        #     (keeping `profile.nationality_iso` untouched; actively overrides prior treaty
        #     state even when `jev.regime == "general"`).
        #   - Degraded offline fallback (`jev is None` only): minimal regex detection into
        #     `frame.subject_nationality_iso` (still never mutating `profile`).
        explicit_nat_this_turn = (
            "nationality_iso" in delta.profile_patch
            or "regime_override" in delta.profile_patch
            or "nationality_iso" in ui_edits
            or "regime_override" in ui_edits
            or delta.subject_nationality_iso is not None
            or delta.subject_regime_override is not None
            or "subject_nationality_iso" in ui_edits
            or "subject_regime_override" in ui_edits
        )
        cur_frame = conv_state.frame
        if not explicit_nat_this_turn and cur_frame is not None:
            use_offline_fallback = jev is None or (
                deps.extractor is None
                and jev.mentions_subject_nationality < MENTIONS_NATIONALITY_SKIP_THRESHOLD
            )
            if not use_offline_fallback and jev is not None:
                prior_active_iso = active_nationality_iso(conv_state)
                prior_reg_obj = regime_for_iso(prior_active_iso) if prior_active_iso else None
                prior_reg_id = (
                    cur_frame.subject_regime_override
                    or (prior_reg_obj.id if prior_reg_obj is not None else None)
                    or conv_state.profile.regime_override
                    or "general"
                )
                noul_val = jev.mentions_subject_nationality
                jev_reg_prob = jev.regime_probabilities.get(
                    jev.regime, jev.confidences.get("subject_regime", 0.0)
                )
                should_override = noul_val >= MENTIONS_NATIONALITY_OVERRIDE_THRESHOLD or (
                    noul_val >= MENTIONS_NATIONALITY_SKIP_THRESHOLD
                    and jev.regime != prior_reg_id
                    and jev_reg_prob >= SUBJECT_REGIME_UNCERTAIN_PROB
                )
                if should_override:
                    conv_state = conv_state.model_copy(
                        update={
                            "frame": cur_frame.model_copy(
                                update={
                                    "subject_nationality_iso": None,
                                    "subject_regime_override": jev.regime,
                                }
                            )
                        }
                    )
            else:
                offline_iso = detect_unindexed_iso(question)
                if offline_iso is None:
                    detected = detect_regime(question, None)
                    if detected != "general":
                        spec = get_regime(detected)
                        if spec.iso_codes:
                            offline_iso = spec.iso_codes[0]
                if offline_iso is not None and offline_iso != active_nationality_iso(conv_state):
                    conv_state = conv_state.model_copy(
                        update={
                            "frame": cur_frame.model_copy(
                                update={
                                    "subject_nationality_iso": offline_iso,
                                    "subject_regime_override": None,
                                }
                            )
                        }
                    )
        # Regime precedence: frame focus > stated profile ISO/override > explicit panel
        # label > non-general Jev regime > regex fallback; explicit request `regime_id` wins.
        jev_regime = jev.regime if (jev is not None and jev.regime != "general") else None
        explicit_nat = state.get("nationality", "unknown")
        if (
            explicit_nat not in ("unknown", "")
            and conv_state.profile.nationality_iso is None
            and conv_state.profile.regime_override is None
        ):
            # Explicit non-treaty panel label ("other", ...): beats Jev's regime guess.
            jev_regime = None
        active_iso = active_nationality_iso(conv_state)
        regex_regime = detect_regime(question, active_iso)
        derived = derive_profile(conv_state, jev_regime=jev_regime, regex_regime=regex_regime)
        request_regime = state.get("regime_id")
        if request_regime and request_regime != derived.profile_regime_id:
            domain = conv_state.frame.domain if conv_state.frame is not None else None
            effective = (
                request_regime
                if regime_governs_domain(get_regime(request_regime), domain)
                else "general"
            )
            derived = derived.model_copy(
                update={"profile_regime_id": request_regime, "effective_regime_id": effective}
            )
        plan = compile_turn_plan(
            conv_state, derived, question, lang, turn_relation, delta, ui_edits
        )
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
        profile = conv_state.profile
        frame = conv_state.frame
        # Active turn nationality for notices, missing-context checks, and legacy callers:
        # reflects comparative frame focus when set, else sticky profile label, else regime.
        if frame is not None and frame.subject_nationality_iso:
            subj_reg = regime_for_iso(frame.subject_nationality_iso)
            label: NationalityLabel = (
                cast(
                    "NationalityLabel",
                    {
                        "algerian_1968": "algerian",
                        "tunisian_1988": "tunisian",
                        "moroccan_1987": "moroccan",
                        "eu_eea_swiss": "eu_eea",
                    }.get(subj_reg.id, "other"),
                )
                if subj_reg is not None
                else "other"
            )
        elif frame is not None and frame.subject_regime_override is not None:
            label = cast(
                "NationalityLabel",
                {
                    "algerian_1968": "algerian",
                    "tunisian_1988": "tunisian",
                    "moroccan_1987": "moroccan",
                    "eu_eea_swiss": "eu_eea",
                }.get(frame.subject_regime_override, "other"),
            )
        else:
            label = derived.nationality_label
        if label == "unknown":
            # No stated ISO code: fall back to the detected regime / explicit request label
            # so a known nationality never shows as "unknown" (nor fires the disclaimer).
            regime_label = cast(
                "NationalityLabel | None",
                {
                    "algerian_1968": "algerian",
                    "tunisian_1988": "tunisian",
                    "moroccan_1987": "moroccan",
                    "eu_eea_swiss": "other",
                }.get(derived.profile_regime_id),
            )
            request_nat = state.get("nationality", "unknown")
            if regime_label is not None:
                label = regime_label
            elif request_nat not in ("unknown", "") and request_nat in (
                "algerian",
                "tunisian",
                "moroccan",
                "other",
            ):
                label = cast(NationalityLabel, request_nat)
        legacy_nationality: Nationality = "other" if label == "eu_eea" else label
        explicit_topic = delta.intent_topic or ui_edits.get("intent_topic") or None
        updates: AskState = {
            "conv_state": conv_state,
            "derived": derived,
            "turn_delta": delta,
            "plan": plan,
            # Legacy keys synced from the plan (compatibility for evals and downstream nodes).
            "nationality": legacy_nationality,
            "regime_id": derived.profile_regime_id,
            "nationality_code": plan.effective_nationality_iso,
            "permit_type": plan.effective_permit,
            "stage": frame.stage if frame is not None else None,
            "domain": frame.domain if frame is not None else None,
            "commune_code": profile.commune_code,
            "region_code": derived.region_code or state.get("region_code"),
            "salary_gross": profile.salary_gross,
            "salary_period": profile.salary_period,
            "salary_cadre": profile.salary_cadre,
            "employer_query": profile.employer_query,
            "rome_code": profile.rome_code,
            "job_query": profile.occupation,
            "search_query_fr": delta.search_query_fr,
            "intent_topic": explicit_topic,
            "tension_mode": delta.tension_mode,
            "dossier": to_legacy_dossier(conv_state, derived),
        }
        if jev_missing:
            updates["jev_missing_fields"] = jev_missing
        return updates

    def after_clarify(state: AskState) -> str:
        """Vague renewal question with no known permit type: orient instead of dumping all types."""
        plan = state.get("plan")
        if plan is not None and plan.effective_permit is not None:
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
        plan = cast(TurnPlan, state["plan"])
        with tracer.observe(
            "orient-permit-type", "guardrail", input=text(tracer, state["question"])
        ) as obs:
            found = search(
                deps.retriever,
                _ORIENT_QUERY[lang],
                plan.derived.nationality_label == "algerian",
                state["on"],
                depth=2,
                retrieval_regimes=plan.retrieval_regimes,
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
        plan = cast(TurnPlan, state["plan"])
        query = plan.retrieval_query
        # Regime-aware scoping (D-032): the rules table holds tunisian / moroccan / eu_eea
        # rows alongside the algerian and general ones. The effective regime already fell
        # back to "general" when it does not govern the frame's domain. `scoped_lookup` falls
        # back to the legacy two-argument call for a tool (or test fake) that ignores the scope.
        regime = get_regime(plan.derived.effective_regime_id)
        scope = regime.nationality_scope
        frame = plan.effective_state.frame
        stage = frame.stage if frame is not None else None
        algerian = plan.derived.effective_regime_id == "algerian_1968"
        with tracer.observe("lookup-rules", "tool", input=text(tracer, query)) as obs:
            rows = scoped_lookup(deps.rules, query, algerian, scope, stage=stage)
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
        """Tools planned for this turn, consumed from the `TurnPlan` exclusively: a tool runs
        only when its name is in `plan.active_tools`; its arguments come from
        `plan.effective_state.profile` (and `plan.derived` for regime/geo)."""
        plan = cast(TurnPlan, state.get("plan"))
        if plan is None:
            return []
        profile = plan.effective_state.profile
        active = set(plan.active_tools)
        regime_id = plan.derived.effective_regime_id
        tasks: list[tuple[str, Any]] = []
        if "salary" in active and deps.salary_tool is not None:
            salary_params = SalaryThresholdInput(
                # No stated amount but a salary/SMIC question: reference mode (gross None).
                gross_amount=profile.salary_gross,
                period=profile.salary_period,
                cadre=profile.salary_cadre,
                regime_id=regime_id,
            )
            salary_tool = deps.salary_tool
            tasks.append(("compute_salary_thresholds", lambda: salary_tool.execute(salary_params)))
        if "employer" in active and deps.employer_tool is not None and profile.employer_query:
            clean_emp = scrub_pii(str(profile.employer_query)).text
            if len(clean_emp) >= 2:
                emp_params = EmployerLookupInput(query=clean_emp[:120])
                employer_tool = deps.employer_tool
                tasks.append(("lookup_employer", lambda: employer_tool.execute(emp_params)))
        if "tension" in active and deps.tension_tool is not None:
            rome_code = profile.rome_code
            job_query = profile.occupation
            tension_mode = state.get("tension_mode")
            region_code = plan.derived.region_code or state.get("region_code")
            # Job/tension intent only fires when the CURRENT question is job-related (a job
            # mention in the history must not re-fire the tool on an unrelated follow-up), and
            # list_region only when the question actually asks for the list of jobs.
            question_norm = _normalize_label(state["question"])
            job_in_question = bool(
                _JOB_INTENT_HINT_RE.search(state["question"])
                or (job_query and _normalize_label(str(job_query)) in question_norm)
            )
            tension_params: JobTensionInput | None = None
            if rome_code:
                tension_params = JobTensionInput(
                    rome_code=str(rome_code), region_code=region_code, regime_id=regime_id
                )
            elif (
                tension_mode == "list_region"
                and region_code
                and _LIST_INTENT_RE.search(state["question"])
            ):
                tension_params = JobTensionInput(
                    mode="list_region", region_code=region_code, regime_id=regime_id
                )
            elif job_query and job_in_question:
                tension_params = JobTensionInput(
                    mode="search_job",
                    job_query=str(job_query)[:80],
                    region_code=region_code,
                    regime_id=regime_id,
                )
            if tension_params is not None:
                tension_tool = deps.tension_tool
                tasks.append(("lookup_job_tension", lambda: tension_tool.execute(tension_params)))
        return tasks

    def retrieve(state: AskState) -> AskState:
        plan = cast(TurnPlan, state["plan"])
        profile = plan.effective_state.profile
        frame = plan.effective_state.frame
        lang = state["lang"]
        algerian = plan.derived.effective_regime_id == "algerian_1968"
        history = state.get("history") or ()
        # The retriever always runs `precedence.decide` and the vector ranking on the raw
        # question text; the plan's `retrieval_query` only replaces it on short anaphoric
        # follow-ups, where it carries the resolved topic context. The plan's `lexical_query`
        # (the extractor's French query) goes to the lexical side only.
        base_query = (
            plan.retrieval_query
            if (history and plan.retrieval_query != state["question"])
            else state["question"]
        )
        query = _enrich_query_with_permit_type(
            base_query,
            state["question"],
            plan.effective_permit,
            lang,
        )
        tool_tasks = _planned_tools(state)
        commune_code = profile.commune_code
        want_office = (
            "local_office" in plan.active_tools
            and bool(commune_code)
            and deps.local_office is not None
        )
        # A standalone French question already lexically matches the French sources; the
        # plan's lexical query (the extractor's French query) is only forwarded for English
        # questions or follow-ups whose resolved context the raw question text does not carry.
        lexical_query = (
            plan.lexical_query if (plan.lexical_query and (lang != "fr" or history)) else None
        )
        # Validate `AskState.intent_topic` against the two literals; else fall back to regex.
        # When the extract call was skipped, a confident Jev `topic` stands in for it —
        # `topic` also drives `governing` for treaty regimes in `precedence.decide`, so this
        # keeps governing-source ranking right without the extractor (JEV_TOPIC_MIN_CONFIDENCE).
        jev = state.get("jev")
        raw_topic = cast(Topic | None, state.get("intent_topic"))
        if (
            raw_topic is None
            and jev is not None
            and jev.confidences.get("topic", 0.0) >= JEV_TOPIC_MIN_CONFIDENCE
        ):
            raw_topic = jev.topic
        topic_override: Topic | None = None
        if raw_topic == "rights" or raw_topic == "procedure":
            topic_override = raw_topic

        def _do_search(retrieval_regimes: Sequence[str], drop_domain: bool = False) -> SearchResult:
            with tracer.observe("retrieve-sources", "retriever", input=text(tracer, query)) as obs:
                found = search(
                    deps.retriever,
                    query,
                    algerian,
                    state["on"],
                    retrieval_regimes=list(retrieval_regimes),
                    domains=None if drop_domain else state.get("domains"),
                    nationality_iso=plan.effective_nationality_iso,
                    stage=frame.stage if frame is not None else None,
                    retrieval_query=lexical_query,
                    topic_override=topic_override,
                    domain=None if drop_domain else (frame.domain if frame is not None else None),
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
                        "retrieval_regimes": list(retrieval_regimes),
                        "drop_domain": drop_domain,
                    },
                )
            return found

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
            """Full retrieval pipeline: plan-driven search → optional rerank (off by default,
            `JEV_RERANK_ENABLED`) → optional 1-retry with widened filters if the reranker
            is on and zero chunks pass its threshold."""
            found = _do_search(plan.retrieval_regimes)
            reranked, kept = _apply_reranker(found)
            retried = False
            if kept == 0 and jev is not None and jev_rerank_opted_in():
                # Bounded 1-retry: widen filters (drop domain, broaden regime to general).
                widened = _do_search(["general"], drop_domain=True)
                reranked2, kept2 = _apply_reranker(widened)
                retried = True  # the retry fired, regardless of its outcome
                if kept2 > 0:
                    reranked, kept = reranked2, kept2
            return reranked, kept, retried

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
        # even when hybrid top-k retrieval misses them. The pack key comes from the plan
        # (`plan.regime_pack_key`), which never selects the "work" pack for a student who is
        # still arriving. Off when `deps.pack_source` is None.
        pack_ids: list[str] = []
        if deps.pack_source is not None and plan.regime_pack_key is not None:
            pack_regime, pack_context_key = plan.regime_pack_key
            pack = deps.pack_source.pack_chunks(pack_regime, pack_context_key, state["on"])
            if pack:
                found, pack_ids = merge_pack(found, pack)
        invoked = [o.tool_name for o in tool_outputs]
        return {
            "search": found,
            "local_office": office,
            "tool_outputs": tool_outputs,
            "tools_invoked": invoked,
            "dual_regime_ids": list(plan.retrieval_regimes),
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
            excluded_fb = _excluded_fallback_ids(
                state["search"].chunks, state["search"].decision.regime_id
            )
            checked = check(state["draft"].sentences, citable, excluded_fallback_ids=excluded_fb)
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
                            and (by_chunk[cid].source_type in ("treaty", "law") or cid in pack_ids)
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
            item = {"text": sentence.text, "sources": sorted(set(refs)), "role": sentence.role}
            sentences.append(item)
            block_inputs.append((sentence.section, sentence.style, item))
        extra = []
        regime_notice_map = {
            "algerian_agreement": "agreement_governs",
            "tunisian_agreement": "tunisian_agreement_governs",
            "moroccan_agreement": "moroccan_agreement_governs",
        }
        regime_notice_key = get_regime(found.decision.regime_id).notice_key
        if found.decision.governing == "agreement" and regime_notice_key in regime_notice_map:
            extra.append(regime_notice_map[regime_notice_key])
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
        kept_claim_ids = {
            cid for sent in checked.kept if sent.role == "claim" for cid in sent.chunk_ids
        }
        all_citable = citable_texts(
            found.chunks, state.get("rules", []), state["lang"], _collect_tool_facts(tool_outputs)
        )
        kept_citable = {cid: txt for cid, txt in all_citable.items() if cid in kept_claim_ids}
        clean_summary = sanitise_summary(
            state["draft"].summary,
            kept_citable,
            has_claims=bool(kept_claim_ids),
        )
        return {
            "response": {
                "kind": "answer",
                "lang": state["lang"],
                "lang_detected": state.get("lang_detected", True),
                "model": state["draft"].model or None,
                "summary": clean_summary,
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
                "brief": build_legal_brief(
                    found.decision.regime_id,
                    state["lang"],
                    state.get("rules", []),
                    tool_outputs,
                    sources,
                    office,
                    cited_rule_refs=[
                        cid for sent in checked.kept for cid in sent.chunk_ids if cid in rules
                    ],
                ),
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

    _HANDOFF_GENERAL_HEADING: dict[Literal["fr", "en"], str] = {
        "fr": "Règles générales (à titre informatif)",
        "en": "General rules (for information only)",
    }
    _HANDOFF_GENERAL_PROFILES: dict[str, tuple[str, str, str, str | None]] = {
        "expired_permit": (
            "renouvellement tardif titre de séjour expiré délai six mois visa de régularisation "
            "admission exceptionnelle au séjour difficultés préfecture ANEF",
            "Quelles sont les règles générales et démarches officielles en cas de renouvellement "
            "tardif, d'expiration d'un titre de séjour ou de régularisation exceptionnelle ? "
            "(Règles générales uniquement, sans conseil personnel.)",
            "What are the general official rules and procedures for a late renewal, expired "
            "residence permit, or exceptional admission to residence? (General rules only, no "
            "personal legal advice.)",
            None,
        ),
        "oqtf": (
            "obligation de quitter le territoire français OQTF délai 30 jours sans délai "
            "recours tribunal administratif délai recours aide juridictionnelle",
            "Quelles sont les règles générales et délais légaux applicables à une obligation de "
            "quitter le territoire français (OQTF) et aux recours devant le tribunal "
            "administratif ? "
            "(Procédure générale uniquement, sans stratégie ni conseil personnel.)",
            "What are the general official rules and statutory deadlines for an order to leave "
            "French territory (OQTF) and administrative court appeals? (General procedure only, "
            "no personal legal advice or litigation strategy.)",
            None,
        ),
        "refusal_appeal": (
            "refus titre de séjour recours gracieux hiérarchique contentieux délai 90 jours "
            "rejet implicite commission du titre de séjour difficultés préfecture",
            "Quelles sont les règles générales, types de recours et délais légaux en cas de refus "
            "ou de rejet implicite d'une demande de titre de séjour ? (Procédure générale "
            "uniquement, sans stratégie ni conseil personnel.)",
            "What are the general official rules, appeal types, and statutory deadlines for a "
            "residence permit refusal or implicit rejection? (General procedure only, no personal "
            "legal advice or litigation strategy.)",
            None,
        ),
        "jev_refusal_appeal": (
            "refus titre de séjour recours gracieux hiérarchique contentieux délai 90 jours "
            "rejet implicite commission du titre de séjour difficultés préfecture",
            "Quelles sont les règles générales, types de recours et délais légaux en cas de refus "
            "ou de rejet implicite d'une demande de titre de séjour ? (Procédure générale "
            "uniquement, sans stratégie ni conseil personnel.)",
            "What are the general official rules, appeal types, and statutory deadlines for a "
            "residence permit refusal or implicit rejection? (General procedure only, no personal "
            "legal advice or litigation strategy.)",
            None,
        ),
    }

    def handoff(state: AskState) -> AskState:
        reason = state["scope"].reason
        response = _fixed(state, "handoff", reason)
        response["links"] = texts.handoff_links(reason, state["lang"])
        office = _lookup_office(state.get("commune_code"))
        if office is not None:
            response["local_office"] = office_to_dict(office)
        # AGENTS.md Scope ("Inform + Protect"): when general official procedure is indexed
        # (expired permit, OQTF via F18362/L6xx, refusal/appeal via F31969/L432/R432), attach
        # <=4 strictly cited general-rule claims below the urgent lawyer handoff. Active
        # detention stays an immediate zero-retrieval handoff.
        profile = _HANDOFF_GENERAL_PROFILES.get(reason or "")
        if profile is not None:
            query, prompt_fr, prompt_en, handoff_stage = profile
            try:
                found = search(
                    deps.retriever,
                    query,
                    algerian=state.get("nationality") == "algerian",
                    on=state["on"],
                    regime_id="general",
                    stage=handoff_stage,
                    topic_override="procedure",
                )
                if found.chunks:
                    handoff_q = prompt_fr if state["lang"] == "fr" else prompt_en
                    draft = _invoke_answerer(
                        deps.answerer, state, found, [], [], question=handoff_q
                    )
                    citable = citable_texts(found.chunks, [], state["lang"], [])
                    checked = check(draft.sentences, citable)
                    claims = [s for s in checked.kept if s.role == "claim"]
                    if claims and not draft.declined:
                        by_id = {c.id: c for c in found.chunks}
                        numbers: dict[str, int] = {}
                        sources: list[dict[str, Any]] = []
                        info_items: list[dict[str, Any]] = []
                        for sent in claims[:4]:
                            refs: list[int] = []
                            for cid in sent.chunk_ids:
                                ref = by_id[cid].source_ref
                                if ref not in numbers:
                                    numbers[ref] = len(numbers) + 1
                                    sources.append(_source(by_id[cid], numbers[ref], state["on"]))
                                refs.append(numbers[ref])
                            info_items.append(
                                {
                                    "text": sent.text,
                                    "sources": sorted(set(refs)),
                                    "role": "claim",
                                }
                            )
                        urgent_item = {**response["sentences"][0], "role": "claim"}
                        response["sentences"] = [urgent_item, *info_items]
                        response["blocks"] = [
                            {"heading": None, "style": "prose", "items": [urgent_item]},
                            {
                                "heading": _HANDOFF_GENERAL_HEADING[state["lang"]],
                                "style": "prose",
                                "items": info_items,
                            },
                        ]
                        response["sources"] = sources
                        response["brief"] = build_legal_brief(
                            "general",
                            state["lang"],
                            [],
                            [],
                            sources,
                            office,
                        )
            except Exception:
                log.warning("%s grounded handoff lookup failed; using canned handoff", reason)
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
