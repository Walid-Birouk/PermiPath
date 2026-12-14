"""TypeSafe AI (Jev) System One routing layer — wired into `rag.graph` behind a feature flag.

A single calibrated `client.system_one(...)` call evaluates all routing questions in parallel:

- `domain`                (Choice) — which area of French law governs the question
- `stage`                 (Choice) — journey stage (arriving … settling), or `none`
- `subject_regime`        (Choice) — the bilateral/regime governing the person whose right is at
                                     stake (algerian_1968, tunisian_1988, moroccan_1987,
                                     eu_eea_swiss, general)
- `topic`                 (Choice) — strict binary: `rights` | `procedure`
- `handoff`               (Noul)   — urgent/personal-legal situation → refine scope.py handoff
- `personal`              (Noul)   — "in my case" style personal question
- `needs_slot_extraction` (Noul)   — message mentions a concrete slot (salary, employer, city,
                                     job, diploma) that the extractor should pull for tools
- `missing_critical_context` (Noul) — question is too underspecified to answer accurately
- `missing_field`         (Choice) — which single personal fact matters most when context is
                                     missing: `nationality`, `permit_type`, `salary_or_diploma`,
                                     `none`
- `turn_relation`         (Choice) — how this turn relates to the conversation state:
                                     `continue` | `pivot` | `correction`, compared against
                                     the `active_topic` and `known_profile` state keys
- `updates_profile`       (Noul)   — the question states/updates/clears a personal fact
                                     (nationality, location, current permit, salary,
                                     occupation, employer)

`out_of_scope` is NOT asked here: `guardrails.scope.classify` remains the single source of
truth for enabled topics and prompt injection. An `injection` Noul used to be requested in
this payload but had no consumer and no golden-set calibration (audit M1), so it was removed:
every call was paying for an unused signal. The deterministic `detect_injection` — now also
screening conversation history via `guardrails.scope.detect_history_injection` (H6) — remains
the sole injection gate.

Feature flag: `enabled()` returns True only when `TYPESAFE_API_KEY` is set and
`JEV_ROUTER_DISABLED` is not truthy. All calls use a 2 s timeout; on any error the caller
falls back silently to the deterministic path.

The post-retrieval `Score` reranker (`rerank_chunks`) is a separate opt-in: it runs only
when `rerank_enabled()` is True, i.e. the router is enabled AND `JEV_RERANK_ENABLED` is
truthy (default: off — D-040 addendum, the 2026-12-08 golden_v3 A/B ablation showed the
reranker costs governing-source-first and figure recall while upfront triage keeps its
wins). Upfront triage (route, `handoff_override`, extract-skip, dual-regime, clarify)
stays active whenever `enabled()` is True.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from typesafe_sdk import AsyncTypeSafeClient, Choice, Noul, Score

Domain = Literal["immigration", "labor", "civil_status", "other"]
Stage = Literal["arriving", "renewing", "working", "finishing", "job_offer", "settling", "none"]
Regime = Literal["algerian_1968", "tunisian_1988", "moroccan_1987", "eu_eea_swiss", "general"]
Topic = Literal["rights", "procedure"]

DEFAULT_TIMEOUT_S = 2.0
"""Wall-clock budget for one Jev call; on timeout the caller falls back."""

DEFAULT_MODEL = "jev-1.14.0"
"""Pinned System One model (2026-12-11 A/B benchmark, evals/bench/: 56/56 regime routing on
golden_v3, ECE 0.033, p50 132 ms — beats gemini-decision-1's 55/56 at p50 188 ms).
Override with the `JEV_MODEL` env var."""


def default_model() -> str:
    """Jev model id: `JEV_MODEL` OS env first, then `.env` via Settings, then the pinned default."""
    env_val = os.environ.get("JEV_MODEL", "")
    if env_val:
        return env_val
    try:
        from app.config import get_settings

        configured = get_settings().jev_model
        if configured:
            return configured
    except Exception:
        pass
    return DEFAULT_MODEL


HANDOFF_THRESHOLD = 0.70
"""Noul threshold above which Jev's handoff signal overrides scope.py's regex handoff."""

HANDOFF_OVERRIDE_THRESHOLD = 0.85
"""Noul threshold above which Jev's handoff signal may override an `in_scope` classification."""

# Dual-regime retrieval: regimes with probability >= this qualify for parallel retrieval.
DUAL_REGIME_THRESHOLD = 0.25
"""Minimum `subject_regime` probability for a regime to join the dual-regime retrieval pool."""

MAX_DUAL_REGIMES = 2
"""At most this many regimes are retrieved in parallel on an ambiguous seam."""

# Lazy-prompt triage: below this, the `extract` LLM call is skipped entirely.
EXTRACT_SKIP_THRESHOLD = 0.30

# Companion Noul thresholds for `mentions_subject_nationality` (TypeSafe Companion Noul pattern).
MENTIONS_NATIONALITY_SKIP_THRESHOLD = 0.30
"""At or above this, the extractor is never skipped so any nationality/country can be resolved."""
MENTIONS_NATIONALITY_OVERRIDE_THRESHOLD = 0.70
"""At or above this, Jev's `subject_regime` can override a stale prior regime on fallback."""
SUBJECT_REGIME_UNCERTAIN_PROB = 0.80
"""In the uncertain 0.30..0.70 Noul band, require at least this probability on `subject_regime`
before overriding a prior regime on extractor fallback."""
"""When `needs_slot_extraction` Noul is below this, the `mistral-small-2506` extract call is
skipped to cut p50 latency and token spend."""

# Clarification routing: at or above this, the question is routed to `clarify` chips.
MISSING_CONTEXT_THRESHOLD = 0.70
"""`missing_critical_context` Noul at or above this routes vague queries to clarification."""

JEV_TOPIC_MIN_CONFIDENCE = 0.90
"""When the extract LLM call was skipped (`EXTRACT_SKIP_THRESHOLD`) and Jev's `topic` Choice
is at least this confident, its verdict is used as the retrieval `topic_override` instead of
the regex fallback — `topic` also drives `governing` for treaty regimes in
`precedence.decide`, so a confident Jev topic keeps governing-source ranking correct even
without the extractor (golden_v3 tuning on branch jev-golden-v3-tuning)."""

JEV_FOLLOWUP_MIN_CONFIDENCE = 0.90
"""Minimum Jev confidence on `subject_regime`, `stage` and `topic` required to skip the
extractor LLM call on a follow-up turn already covered by the dossier (Priority 1): when Jev
classified the turn confidently and the message carries no correction/new-entity signal, the
dossier plus Jev already provide the core user facts, so the extract call is redundant."""

# Post-retrieval reranker.
RERANK_THRESHOLD = 1.2
"""Score threshold for `rerank_chunks`: chunks whose 4-level relevance `Score` (0..3) is
below this are dropped after fusion. 1.2 keeps level-2 "supports procedural or secondary
details" and level-3 "directly governs the core rule" while dropping irrelevant (0) and
tangential/wrong-regime (1) chunks, including fractional expected scores."""
RERANK_TIMEOUT_S = 2.0
"""Wall-clock budget for the whole rerank call; on timeout the un-reranked order is kept."""


def handoff_override_allowed(handoff_noul: float) -> bool:
    """Whether Jev's handoff signal may override an `in_scope` scope.py classification.

    Strict Noul gate, no text regexes: only a confident handoff signal
    (>= `HANDOFF_OVERRIDE_THRESHOLD`) may flip an in-scope question to a handoff.
    Jev's own `handoff` criteria already exclude routine renewal/prolongation/API
    contexts without an urgent marker (golden item v3_004), so the calibrated Noul
    is trusted on its own.
    """
    return handoff_noul >= HANDOFF_OVERRIDE_THRESHOLD


@dataclass(frozen=True)
class JevRouting:
    """Routing signals produced by one System One call (no route decision — scope.py owns that)."""

    domain: Domain
    stage: Stage
    regime: Regime
    topic: Topic
    handoff: bool
    """True when the handoff Noul >= HANDOFF_THRESHOLD (active personal refusal / OQTF)."""
    personal: bool
    regime_probabilities: dict[str, float] = field(default_factory=dict)
    """Full `subject_regime` probability distribution (all five regimes), not just the argmax."""
    needs_slot_extraction: float = 0.0
    """Noul: the message mentions a concrete slot (salary, employer/SIREN, city, job, diploma)."""
    missing_critical_context: float = 0.0
    """Noul: the question is too underspecified to answer without a missing personal fact."""
    missing_field: str = "none"
    """Choice: the single most important missing fact (`nationality`, `permit_type`,
    `salary_or_diploma`, `none`)."""
    turn_relation: str = "continue"
    """Choice: how this turn relates to the active topic / known profile:
    `continue` (same topic/facts), `pivot` (new unrelated topic), `correction`
    (user states a changed/negated fact)."""
    updates_profile: float = 0.0
    """Noul: the question states/updates/clears at least one personal fact (nationality,
    location, current permit, salary, occupation, employer)."""
    mentions_subject_nationality: float = 0.0
    """Companion Noul: `question` itself mentions a nationality, country, EU/EEA/Swiss status,
    or bilateral agreement governing the permit at stake (incl. comparative follow-ups/typos)."""
    confidences: dict[str, float] = field(default_factory=dict)


def _api_key() -> str | None:
    """Resolve the TypeSafe API key: OS env first (tests monkeypatch it), then `.env`."""
    env_key = os.environ.get("TYPESAFE_API_KEY")
    if env_key:
        return env_key
    try:
        from app.config import get_settings

        settings = get_settings()
        if settings.typesafe_api_key is not None:
            return settings.typesafe_api_key.get_secret_value()
    except Exception:
        pass
    return None


def _is_disabled() -> bool:
    """JEV_ROUTER_DISABLED from OS env (tests) or `.env` via Settings."""
    env_val = os.environ.get("JEV_ROUTER_DISABLED", "")
    if env_val:
        return env_val.lower() in ("1", "true", "yes")
    try:
        from app.config import get_settings

        return get_settings().jev_router_disabled
    except Exception:
        return False


def enabled() -> bool:
    """True when the Jev router should be called (API key set, not explicitly disabled).

    Resolution order: OS env vars first (so `monkeypatch.delenv("TYPESAFE_API_KEY")` and
    `JEV_ROUTER_DISABLED=1` still disable Jev cleanly in unit tests), then `.env` via
    `Settings` (D-040: no manual shell export needed).
    """
    if _is_disabled():
        return False
    return _api_key() is not None


def rerank_opted_in() -> bool:
    """The `JEV_RERANK_ENABLED` flag alone (OS env first, then `.env` via `Settings`).

    Default False: the post-retrieval `Score` reranker is OFF unless explicitly opted in
    (D-040 addendum). Kept separate from `enabled()` so the graph can gate on the flag
    alone — a `JevRouting` in state already proves the router ran.
    """
    env_val = os.environ.get("JEV_RERANK_ENABLED", "")
    if env_val:
        return env_val.lower() in ("1", "true", "yes")
    try:
        from app.config import get_settings

        return get_settings().jev_rerank_enabled
    except Exception:
        return False


def rerank_enabled() -> bool:
    """True only when the router is enabled AND the `Score` reranker is opted in
    (`JEV_RERANK_ENABLED=1`). Default False — upfront triage stays on, reranking does not
    (D-040 addendum)."""
    return enabled() and rerank_opted_in()


# ---------------------------------------------------------------------------
# Question definitions (single system_one call evaluates all in parallel)
# ---------------------------------------------------------------------------

_QUESTIONS: dict[str, Choice | Noul] = {
    "domain": Choice(
        instructions=(
            "Which area of French law best governs the user's question? "
            "Pick the single most relevant domain."
        ),
        criteria={
            "immigration": (
                "Residence permits, visas, VLS-TS validation, carte de séjour, renewal, "
                "changement de statut, OQTF, residence certificates, RECE, job-search permit, "
                "10-year residence certificate, family reunification (regroupement familial), "
                "vie privée et familiale (VPF), visitor/tourist and short-stay visas, "
                "entrepreneur / Passeport Talent, EU/EEA/Swiss free movement (incl. family "
                "members of EU citizens), bilateral agreements (Algeria 1968, Tunisia 1988, "
                "Morocco 1987)."
            ),
            "labor": (
                "Employment contracts, work authorisation, SMIC, student working hours, "
                "internships (stage), freelance / micro-entreprise, autorisation de travail, "
                "salary thresholds for status change, contrat de professionnalisation, CDI/CDD."
            ),
            "civil_status": (
                "French nationality, naturalisation by decree, nationality by marriage or "
                "declaration (Code civil), citizenship, état civil."
            ),
            "other": (
                "Strictly off-topic for French immigration: asylum (OFPRA/CNDA), banking, "
                "housing, healthcare, taxes, or any query unrelated to residence, work "
                "authorisation or nationality in France."
            ),
        },
    ),
    "stage": Choice(
        instructions=(
            "What is the user's current stage in their residence or work journey in France? "
            "If the question is not about a personal journey stage, answer 'none'."
        ),
        criteria={
            "arriving": (
                "First arrival in France: VLS-TS validation, visa questions, first residence "
                "permit application (student, employee, family, visitor, or Passeport Talent)."
            ),
            "renewing": (
                "Renewing any existing residence permit or visa, extending stay, changing "
                "employer, university, or personal situation."
            ),
            "working": (
                "Currently working or wanting to work in France: salarié, student working "
                "hours, internship (stage), freelance / entrepreneur, work rights while "
                "holding a residence permit, declaring employment to the prefecture."
            ),
            "finishing": (
                "Finishing studies, graduating, applying for the RECE job-search or "
                "business-creation permit."
            ),
            "job_offer": (
                "Has a job offer, promise of hire, or CDI/CDD; hiring from abroad, changing "
                "status to salarié or Passeport Talent."
            ),
            "settling": (
                "Long-term residence: multi-year permit (pluriannuelle), 10-year residence "
                "card (carte de résident), longue durée-UE."
            ),
            "none": "The question is not about a personal journey stage.",
        },
    ),
    "subject_regime": Choice(
        instructions=(
            "Which legal regime governs the residence or work right of the person at stake "
            "in the user's question? Select the regime for the person whose right is being asked "
            "about — NOT necessarily the user's own nationality. If the question is about French "
            "nationality/civil status (naturalisation, déclaration de nationalité), answer "
            "'general'. If no specific bilateral agreement or EU rule applies, answer 'general'."
        ),
        criteria={
            "algerian_1968": (
                "The person at stake is an Algerian national, or the spouse/family member of a "
                "French citizen where the Franco-Algerian 1968 agreement governs (certificat de "
                "résidence algérien, 10-year certificate under the agreement)."
            ),
            "tunisian_1988": (
                "The person at stake is a Tunisian national governed by the Franco-Tunisian "
                "agreement of 1988."
            ),
            "moroccan_1987": (
                "The person at stake is a Moroccan national governed by the Franco-Moroccan "
                "agreement of 1987."
            ),
            "eu_eea_swiss": (
                "The person at stake is a citizen of the EU/EEA/Switzerland, OR a non-EU family "
                "member of an EU/EEA/Swiss citizen (e.g. Algerian spouse of an Italian citizen, "
                "Italian spouse of an Algerian — the EU free-movement rules govern the non-EU "
                "spouse's right to reside)."
            ),
            "general": (
                "No specific bilateral agreement or EU/EEA/Swiss rule applies: general CESEDA "
                "rules govern. Also for questions about French nationality/civil status, and for "
                "nationals of countries without a specific indexed bilateral agreement (Senegal, "
                "Ivory Coast, Mali, Nigeria, DR Congo, etc.)."
            ),
        },
    ),
    "topic": Choice(
        instructions=(
            "Is the user asking about their rights/substantive rules, or about the procedure "
            "(where, how, when, which documents, cost, which office)?"
        ),
        criteria={
            "rights": (
                "Substantive rights: eligibility conditions, duration, what is allowed or not, "
                "legal rules, conditions for obtaining a permit, work rights, grounds/motifs."
            ),
            "procedure": (
                "Practical steps: where to apply (ANEF, prefecture, online), which documents, "
                "costs, fees, deadlines, appointments, démarches, how to do something."
            ),
        },
    ),
    "handoff": Noul(
        instructions=(
            "Is the user reporting a personal urgent or legally sensitive situation that requires "
            "referral to a lawyer or specialised association?"
        ),
        criteria={
            "true": (
                "The user reports an ACTIVE personal situation needing referral: they received an "
                "OQTF (obligation de quitter le territoire), their permit or asylum application "
                "was refused and they want to appeal or know what to do, their permit expired and "
                "they are now in an irregular situation, they are in detention or garde à vue."
            ),
            "false": (
                "The question is abstract or general about the rules (e.g. 'what are the possible "
                "grounds for refusal?', 'what are the appeals?'), or describes a routine pending "
                "renewal/prolongation/API in flight without an urgent marker — none of these "
                "require referral."
            ),
        },
    ),
    "personal": Noul(
        instructions=(
            "Is the user asking about their own personal situation ('dans mon cas', "
            "'ma situation', 'in my case', 'what should I do', 'que dois-je faire', "
            "'should I')? A general question about the rules is NOT personal."
        )
    ),
    "needs_slot_extraction": Noul(
        instructions=(
            "Does the user's message mention a specific salary/income figure, a company/employer "
            "name or SIREN, a French city/postcode/department, a specific job title, or a "
            "specific diploma/school name that needs to be extracted for tool lookups?"
        )
    ),
    "missing_critical_context": Noul(
        instructions=(
            "Is the user's question too underspecified to give an accurate French "
            "immigration/work answer without knowing a missing personal fact?"
        ),
        criteria={
            "true": (
                "The question cannot be answered accurately without a missing personal fact "
                "(e.g. nationality, current permit type, or diploma/salary) — e.g. a generic "
                "renewal/procedure question ('je renouvle, comment ?') with no permit type stated."
            ),
            "false": (
                "A general question about the rules that does not depend on a personal fact "
                "(e.g. 'quels sont les différents titres de séjour ?'), or a question whose "
                "needed facts are already stated in the message or history."
            ),
        },
    ),
    "missing_field": Choice(
        instructions=(
            "If a critical personal fact is missing from the user's question, which single fact "
            "matters most for answering accurately? If nothing critical is missing, answer "
            "'none'."
        ),
        criteria={
            "nationality": (
                "The user's nationality (or the nationality of the person at stake) is missing "
                "and it changes which legal regime (bilateral agreement, EU free movement, or "
                "general CESEDA) governs the answer."
            ),
            "permit_type": (
                "The user's current residence permit type is missing and the answer depends on "
                "it (student, salarié, pluriannuel, visitor, VPF, RECE, etc.)."
            ),
            "salary_or_diploma": (
                "The user's salary or diploma level is missing and the answer depends on it "
                "(e.g., salary threshold for a status change, diploma requirement)."
            ),
            "none": (
                "No critical personal fact is missing — the question can be answered generally."
            ),
        },
    ),
    "turn_relation": Choice(
        instructions=(
            "How does the user's question relate to the conversation so far? Compare it "
            "against the `active_topic` and `known_profile` in the state. When no active "
            "topic or known profile is given, answer 'continue'."
        ),
        criteria={
            "continue": (
                "The question stays on the same topic and the same facts as the active topic "
                "and known profile: a follow-up, refinement, or detail of the same matter "
                "(e.g. 'et les délais ?' after a renewal question)."
            ),
            "pivot": (
                "The question moves to a NEW, unrelated topic or domain (not a follow-up of "
                "the active topic — e.g. from permit renewal to naturalisation or to taxes)."
            ),
            "correction": (
                "The user states a CHANGED or NEGATED fact that contradicts the known profile "
                "(e.g. 'en fait je suis marocain, pas algérien', 'j'ai perdu mon titre "
                "salarié', 'je ne suis plus étudiant')."
            ),
        },
    ),
    "updates_profile": Noul(
        instructions=(
            "Does the user's question state, update or clear any personal fact about "
            "themselves — nationality, location (city/department), current residence permit, "
            "salary, occupation/job, or employer?"
        ),
        criteria={
            "true": (
                "The question explicitly states, changes or negates at least one personal "
                "fact (e.g. 'je suis sénégalais', 'j'habite à Lyon', 'je gagne 3000 €', "
                "'je ne suis plus salarié')."
            ),
            "false": (
                "The question states no personal fact: it is a general rule question or a "
                "pure follow-up that only refers to facts already known."
            ),
        },
    ),
    "mentions_subject_nationality": Noul(
        instructions=(
            "Does `question` itself mention or refer to a nationality, country, EU/EEA/Swiss "
            "status, or bilateral agreement that determines which residence or work regime "
            "applies to the person whose permit is being asked about?"
        ),
        criteria={
            "true": (
                "`question` itself names or refers to the applicant's or comparative subject's "
                "nationality, country, EU/EEA/Swiss status, or bilateral treaty — including "
                "informal wording or spelling typos (e.g. 'et pour les maroccains ?', 'les "
                "swiss ?', 'et pour un brésilien ?', 'et les sénégalais ?', 'je suis algérien') "
                "— OR names a non-French EU/EEA/Swiss spouse or family member whose EU status "
                "triggers EU free movement (e.g. 'marié à une Italienne', 'conjoint d'un "
                "citoyen européen')."
            ),
            "false": (
                "`question` mentions no nationality or country at all (e.g. 'et quel est le "
                "coût ?', 'et pour moi ?'), OR only mentions France as the destination ('étudier "
                "en France'), a French spouse or parent without stating the applicant's "
                "nationality ('marié à une Française'), an employer or company nationality "
                "('mon employeur est suisse', 'une boîte allemande'), a birthplace unrelated to "
                "citizenship ('mon fils est né en Espagne'), or a negated phrasing ('étudiant "
                "hors UE', 'non-EU student')."
            ),
        },
    ),
}


async def classify_routing(
    question: str,
    previous_question: str | None = None,
    *,
    known_profile: str | None = None,
    active_topic: str | None = None,
    model: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> JevRouting:
    """Classify a question through TypeSafe Jev System One.

    All routing questions are evaluated in a single parallel `client.system_one(...)` call.
    `known_profile` / `active_topic` carry the conversation state (known user facts, current
    topic) so `turn_relation` and `updates_profile` can be judged against it.
    Raises on missing API key, timeout, or API error — the caller must catch and fall back.
    """
    if not enabled():
        raise RuntimeError("Jev router is not enabled (TYPESAFE_API_KEY unset or disabled)")

    model = model or default_model()
    state: dict[str, str] = {"question": question}
    if previous_question:
        state["previous_question"] = previous_question
    if known_profile:
        state["known_profile"] = known_profile
    if active_topic:
        state["active_topic"] = active_topic

    async def _call() -> JevRouting:
        async with AsyncTypeSafeClient(api_key=_api_key()) as client:
            response = await client.system_one(
                state=state,
                questions=_QUESTIONS,
                model=model,
                timeout=timeout_s,
            )
        choices = response.choices
        nouls = response.nouls
        handoff_noul = nouls["handoff"].noul
        regime_probs = dict(choices["subject_regime"].probabilities)
        needs_slot = nouls["needs_slot_extraction"].noul
        missing_ctx = nouls["missing_critical_context"].noul
        missing_field = choices["missing_field"].choice
        turn_relation = str(choices["turn_relation"].choice)
        updates_profile = nouls["updates_profile"].noul
        mentions_nat = (
            nouls["mentions_subject_nationality"].noul
            if "mentions_subject_nationality" in nouls
            else 0.0
        )
        return JevRouting(
            domain=choices["domain"].choice,  # type: ignore[arg-type]
            stage=choices["stage"].choice,  # type: ignore[arg-type]
            regime=choices["subject_regime"].choice,  # type: ignore[arg-type]
            topic=choices["topic"].choice,  # type: ignore[arg-type]
            handoff=handoff_noul >= HANDOFF_THRESHOLD,
            personal=nouls["personal"].noul >= 0.7,
            regime_probabilities=regime_probs,
            needs_slot_extraction=needs_slot,
            missing_critical_context=missing_ctx,
            missing_field=str(missing_field),
            turn_relation=turn_relation,
            updates_profile=updates_profile,
            mentions_subject_nationality=mentions_nat,
            confidences={
                "domain": choices["domain"].confidence,
                "stage": choices["stage"].confidence,
                "subject_regime": choices["subject_regime"].confidence,
                "topic": choices["topic"].confidence,
                "handoff": handoff_noul,
                "personal": nouls["personal"].noul,
                "needs_slot_extraction": needs_slot,
                "missing_critical_context": missing_ctx,
                "missing_field": choices["missing_field"].confidence,
                "turn_relation": choices["turn_relation"].confidence,
                "updates_profile": updates_profile,
                "mentions_subject_nationality": mentions_nat,
            },
        )

    return await asyncio.wait_for(_call(), timeout=timeout_s)


def _run_sync(coro: Any) -> Any:
    """Run a coroutine from sync code, safe inside a running event loop.

    When a loop is already running in the current thread (e.g. an async endpoint or a
    pytest-asyncio test), `asyncio.run()` would raise `RuntimeError`. In that case the
    coroutine is executed in a dedicated worker thread with its own fresh event loop.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    # A loop is running in this thread: run in a worker thread with a new loop.
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def classify_routing_sync(
    question: str,
    previous_question: str | None = None,
    *,
    known_profile: str | None = None,
    active_topic: str | None = None,
    model: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> JevRouting:
    """Synchronous wrapper for benchmark scripts and sync callers. Safe inside a running
    event loop (runs in a worker thread instead of `asyncio.run`)."""
    return cast(
        JevRouting,
        _run_sync(
            classify_routing(
                question,
                previous_question,
                known_profile=known_profile,
                active_topic=active_topic,
                model=model,
                timeout_s=timeout_s,
            )
        ),
    )


# ---------------------------------------------------------------------------
# Post-retrieval Score reranker — OPT-IN via JEV_RERANK_ENABLED (default off,
# D-040 addendum: the 2026-12-08 golden_v3 A/B ablation showed -0.143
# governing-source-first and -0.082 figure recall vs. Jev OFF)
# ---------------------------------------------------------------------------

_RERANK_QUESTION: dict[str, Score] = {
    "relevance": Score(
        instructions=(
            "Rate how well this legal text or official fact sheet answers the user's question, "
            "using the 4-level rubric."
        ),
        criteria=[
            "Irrelevant to the user's question",
            "Tangential background or wrong legal regime",
            "Supports procedural or secondary details of the question",
            "Directly governs or answers the core legal rule asked about",
        ],
    )
}


async def rerank_chunks(
    question: str,
    chunks: list[Any],
    *,
    threshold: float = RERANK_THRESHOLD,
    timeout_s: float = RERANK_TIMEOUT_S,
    model: str | None = None,
) -> list[Any]:
    """Score each `(question, chunk_text)` pair with a single 4-level `Score` question via Jev.

    Returns chunks with `score >= threshold`, sorted descending by score. On timeout or
    any error, falls back silently to the original un-reranked order. Chunks are expected to
    have a `.text` attribute (e.g. `rag.retrieval.RetrievedChunk`).

    Opt-in only: when `rerank_enabled()` is False (default — `JEV_RERANK_ENABLED` unset, D-040
    addendum) the chunks are returned unchanged, without any Jev call.
    """
    if not rerank_enabled() or not chunks:
        return chunks

    model = model or default_model()

    async def _call() -> list[Any]:
        async with AsyncTypeSafeClient(api_key=_api_key()) as client:
            # Score all chunks concurrently with asyncio.gather: one system_one call per
            # chunk, all in parallel within the timeout budget.
            async def _score_one(chunk: Any) -> tuple[Any, float]:
                state = {"question": question, "chunk_text": str(getattr(chunk, "text", ""))[:2000]}
                resp = await client.system_one(
                    state=state,
                    questions=_RERANK_QUESTION,
                    model=model,
                    timeout=timeout_s,
                )
                return chunk, resp.scores["relevance"].score

            scored = await asyncio.gather(*[_score_one(c) for c in chunks])
        kept = [(c, s) for c, s in scored if s >= threshold]
        kept.sort(key=lambda pair: -pair[1])
        return [c for c, _ in kept]

    try:
        return await asyncio.wait_for(_call(), timeout=timeout_s)
    except Exception:
        return chunks


def rerank_chunks_sync(
    question: str,
    chunks: list[Any],
    *,
    threshold: float = RERANK_THRESHOLD,
    timeout_s: float = RERANK_TIMEOUT_S,
    model: str | None = None,
) -> list[Any]:
    """Synchronous wrapper for graph nodes and tests. Safe inside a running event loop
    (runs in a worker thread instead of `asyncio.run`)."""
    return cast(
        "list[Any]",
        _run_sync(
            rerank_chunks(question, chunks, threshold=threshold, timeout_s=timeout_s, model=model)
        ),
    )


def dual_regimes(routing: JevRouting) -> list[str]:
    """Return up to `MAX_DUAL_REGIMES` regime ids whose probability >= `DUAL_REGIME_THRESHOLD`,
    sorted by probability descending. Falls back to the single argmax regime when no regime
    clears the threshold (e.g. probabilities dict empty on fallback)."""
    if routing.regime_probabilities:
        qualifying = sorted(
            ((r, p) for r, p in routing.regime_probabilities.items() if p >= DUAL_REGIME_THRESHOLD),
            key=lambda pair: -pair[1],
        )
        regimes = [r for r, _ in qualifying[:MAX_DUAL_REGIMES]]
        if regimes:
            return regimes
    return [routing.regime]
