"""Pure turn-state & execution compiler (Phase 1).

This module is the single place where a multi-turn request is compiled into an
executable plan. It is deliberately **pure and dependency-light**: no DB, no LLM,
no HTTP calls — only Pydantic models plus `rag.precedence` (data-driven regimes),
`ingestion.manifest.JourneyStage` and `rag.dossier.Dossier`.

Import-cycle rule: `rag/*` modules must NOT import `app.ask` or `rag.graph`
(app.ask -> app.locations would drag the whole API layer into the RAG package), so the
canonical `AllowedPermitType` / `Domain` Literals are defined here and
`DEPARTMENT_TO_REGION` is copied locally from `app.locations` (kept in sync by
`tests/test_turn_state.py`).

Flow per turn:
1. `ingest_request` — accept either a full `ConversationState` (multi-turn chat) or a
   legacy single-turn `/ask` payload (flat fields + optional `dossier`).
2. `reduce_turn_state` — merge ui_edits, then the extractor `TurnDelta` (chat wins
   over ui_edits), then the topic frame (zero carryover on pivot).
3. `derive_profile` — resolve regime, nationality label and geo codes (never accepted
   as input).
4. `compile_turn_plan` — build the `TurnPlan` (retrieval queries, regimes, regime pack
   key, active tools) consumed by eligibility/retrieve/regime_pack/answer/tools.
5. `to_legacy_dossier` — project back to `rag.dossier.Dossier` so `AskResponse.dossier`
   stays backward compatible.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ingestion.manifest import JourneyStage
from rag.dossier import Dossier
from rag.precedence import get_regime, load_regimes, regime_for_iso, regime_governs_domain

# ---------------------------------------------------------------------------
# Canonical Literal types (defined HERE, never imported from app.ask — import cycle).
# ---------------------------------------------------------------------------

AllowedPermitType = Literal[
    "student", "employee", "pluriannual", "visitor", "private_family", "receipt", "other"
]
Domain = Literal["immigration", "labor", "civil_status", "other"]
NationalityLabel = Literal["algerian", "tunisian", "moroccan", "eu_eea", "other", "unknown"]
SalaryPeriod = Literal["monthly", "annual"]
IntentTopic = Literal["rights", "procedure"]
TurnRelation = Literal["continue", "pivot", "correction"]
TensionMode = Literal["exact_rome", "search_job", "list_region"]
RequestedTool = Literal["salary", "employer", "tension", "local_office"]

CLEAR = "CLEAR"
"""Sentinel value in `TurnDelta.profile_patch`: clears the field instead of setting it."""

# ---------------------------------------------------------------------------
# Local geo mapping (copy of app.locations.DEPARTMENT_TO_REGION).
# ---------------------------------------------------------------------------
# app.locations imports app.ask at module level, and app.ask lazily imports rag.graph;
# importing it from rag/* would create an import cycle once the graph consumes this
# module. The mapping is small and stable (INSEE codes), so it is copied here and a
# test asserts it matches app.locations exactly.
DEPARTMENT_TO_REGION: dict[str, str] = {
    **{d: "84" for d in ("01", "03", "07", "15", "26", "38", "42", "43", "63", "69", "73", "74")},
    **{d: "32" for d in ("02", "59", "60", "62", "80")},
    **{d: "44" for d in ("08", "10", "51", "52", "54", "55", "57", "67", "68", "88")},
    **{d: "28" for d in ("14", "27", "50", "61", "76")},
    **{d: "24" for d in ("18", "28", "36", "37", "41", "45")},
    **{d: "75" for d in ("16", "17", "19", "23", "24", "33", "40", "47", "64", "79", "86", "87")},
    **{d: "27" for d in ("21", "25", "39", "58", "70", "71", "89", "90")},
    **{d: "53" for d in ("22", "29", "35", "56")},
    **{d: "52" for d in ("44", "49", "53", "72", "85")},
    **{
        d: "76"
        for d in ("09", "11", "12", "30", "31", "32", "34", "46", "48", "65", "66", "81", "82")
    },
    **{d: "93" for d in ("04", "05", "06", "13", "83", "84")},
    "2A": "94",
    "2B": "94",
    **{d: "11" for d in ("75", "77", "78", "91", "92", "93", "94", "95")},
    "971": "01",
    "972": "02",
    "973": "03",
    "974": "04",
    "976": "06",
}

# Regime id -> nationality label (mirrors `nationality_scope` in sources/regimes.yaml).
_REGIME_TO_NATIONALITY_LABEL: dict[str, NationalityLabel] = {
    "algerian_1968": "algerian",
    "tunisian_1988": "tunisian",
    "moroccan_1987": "moroccan",
    "eu_eea_swiss": "eu_eea",
}

# Subject permits that carry a salary threshold (drive the "work" regime pack and can
# activate the salary tool when the question is about salary/eligibility).
SALARY_THRESHOLD_PERMITS: frozenset[str] = frozenset({"employee", "pluriannual", "other"})

# Journey stages in which the user is (or is becoming) a worker.
WORK_STAGES: frozenset[str] = frozenset({"job_offer", "working", "finishing"})

# Local copy of the salary/SMIC reference regex (rag.graph._SALARY_REFERENCE_HINT_RE);
# rag.graph must not be imported from rag/* (import-cycle rule).
_SALARY_REFERENCE_HINT_RE = re.compile(
    r"smic|salaire (minimum|minimal|brut minimum)|r[ée]mun[ée]ration minimale|"
    r"seuil de salaire|combien (faut-il|dois-je) gagner|minimum (salary|wage)|"
    r"salary threshold",
    re.IGNORECASE,
)

# Broader salary mention used for the "salary-threshold permit + salary/eligibility
# intent" tool trigger.
_SALARY_MENTION_RE = re.compile(r"salaire|salary|smic|revenu|threshold|seuil", re.IGNORECASE)

# Profile fields settable through ui_edits / profile_patch (CaseProfile field names).
_PROFILE_FIELDS: frozenset[str] = frozenset(
    {
        "nationality_iso",
        "commune_code",
        "current_permit",
        "salary_gross",
        "salary_period",
        "salary_cadre",
        "occupation",
        "rome_code",
        "employer_query",
    }
)

# TopicFrame fields settable through ui_edits / delta / jev.
_FRAME_FIELDS: frozenset[str] = frozenset(
    {"domain", "subject_permit", "stage", "intent_topic", "topic_summary_fr"}
)

# Legacy flat /ask request fields treated as ui_edits when non-default, mapped to the
# profile/frame key they edit. `region_code` is derived from the commune, not stored.
_LEGACY_UI_EDIT_KEYS: tuple[tuple[str, str], ...] = (
    ("nationality_code", "nationality_iso"),
    ("commune_code", "commune_code"),
    ("permit_type", "current_permit"),
    ("salary_gross", "salary_gross"),
    ("employer_query", "employer_query"),
    ("rome_code", "rome_code"),
    ("region_code", "region_code"),
    ("stage", "stage"),
)

# Legacy dossier keys mapped into the profile/frame (department -> region_code is derived,
# not stored).
_LEGACY_DOSSIER_PROFILE_KEYS: dict[str, str] = {
    "permit": "current_permit",
    "city": "commune_code",
    "occupation": "occupation",
    "salary_eur": "salary_gross",
}

_JEV_CONFIDENCE_THRESHOLD = 0.8
"""Jev topic changes below this confidence are not trusted on continue/correction turns."""

_SHORT_ANAPHORIC_CHARS = 120
"""A follow-up question shorter than this is treated as anaphoric and may be prefixed
with the frame's topic summary."""


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class CaseProfile(BaseModel):
    """Durable ground-truth case facts (persist across the conversation)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    nationality_iso: str | None = None
    commune_code: str | None = None
    current_permit: AllowedPermitType | None = None
    salary_gross: float | None = None
    salary_period: SalaryPeriod = "annual"
    salary_cadre: bool = False
    occupation: str | None = None
    rome_code: str | None = None
    employer_query: str | None = None


class TopicFrame(BaseModel):
    """Ephemeral topic intent for the current topic (zero carryover on pivot)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    domain: Domain = "immigration"
    subject_permit: AllowedPermitType | None = None
    stage: JourneyStage | None = None
    intent_topic: IntentTopic = "rights"
    topic_summary_fr: str | None = None


class ConversationState(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    profile: CaseProfile = Field(default_factory=CaseProfile)
    frame: TopicFrame | None = None


class DerivedProfile(BaseModel):
    """Derived values — NEVER accepted as input, always computed by `derive_profile`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    nationality_label: NationalityLabel
    profile_regime_id: str
    effective_regime_id: str
    commune_name: str | None = None
    department_code: str | None = None
    region_code: str | None = None


class TurnDelta(BaseModel):
    """Extractor output for one turn: only what was stated/changed/negated this turn."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    profile_patch: dict[str, Any] = Field(default_factory=dict)
    """Only fields stated/changed/negated this turn. Value `"CLEAR"` clears the field;
    may include `location_query` (resolved by the location resolver, not here)."""
    domain: Domain | None = None
    subject_permit: AllowedPermitType | None = None
    stage: JourneyStage | None = None
    intent_topic: IntentTopic | None = None
    search_query_fr: str | None = None
    requested_tools: list[RequestedTool] = Field(default_factory=list)
    tension_mode: TensionMode | None = None


class TurnPlan(BaseModel):
    """Compiled plan consumed by eligibility/retrieve/regime_pack/answer/tools."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    effective_state: ConversationState
    derived: DerivedProfile
    retrieval_query: str
    lexical_query: str | None
    retrieval_regimes: list[str]
    regime_pack_key: tuple[str, str] | None
    active_tools: list[str]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _iso_for_nationality_label(label: str | None) -> str | None:
    """Inverse of `regime_for_iso` restricted to the labelled regimes: the nationality
    label stored in the legacy dossier ("algerian", ...) -> ISO alpha-2 code."""
    if not label:
        return None
    wanted = label.strip().lower()
    for regime in load_regimes().values():
        if regime.nationality_scope == wanted and regime.iso_codes:
            return regime.iso_codes[0]
    return None


def unparsed_ui_edit_keys(ui_edits: Mapping[str, Any]) -> list[str]:
    """ui_edits keys that are neither profile nor frame fields — raw text the extractor
    must still parse (e.g. `location_query`, `job_query`). Their presence means the turn
    carries unparsed location/text, so the extractor LLM call must not be skipped."""
    return [k for k in ui_edits if k not in _PROFILE_FIELDS and k not in _FRAME_FIELDS]


def _split_ui_edits(ui_edits: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split ui_edits into (profile_edits, frame_edits); unknown keys are ignored."""
    profile: dict[str, Any] = {}
    frame: dict[str, Any] = {}
    for key, value in ui_edits.items():
        if key in _PROFILE_FIELDS:
            profile[key] = value
        elif key in _FRAME_FIELDS:
            frame[key] = value
    return profile, frame


def _apply_profile_patch(
    profile: CaseProfile, patch: Mapping[str, Any], *, none_clears: bool = False
) -> CaseProfile:
    """Apply a profile patch to the profile.

    - `"CLEAR"` always clears the field (reset to the field default).
    - With `none_clears=True` (ui_edits), an explicit None also clears the field.
    - With `none_clears=False` (extractor `profile_patch`), None means "not stated this
      turn" and leaves the field unchanged; any other non-null value overwrites
      unconditionally. Unknown keys (e.g. `location_query`, resolved later by the
      location resolver) are ignored."""
    clear_defaults: dict[str, Any] = {"salary_period": "annual", "salary_cadre": False}
    updates: dict[str, Any] = {}
    for key, value in patch.items():
        if key not in _PROFILE_FIELDS:
            continue
        if value is None:
            if none_clears:
                updates[key] = clear_defaults.get(key)
            continue
        if value == CLEAR:
            updates[key] = clear_defaults.get(key)
        else:
            updates[key] = value
    if not updates:
        return profile
    return profile.model_copy(update=updates)


def _confident_jev_topic(jev: Mapping[str, Any] | None) -> dict[str, Any]:
    """Extract topic changes from the Jev routing output; only changes with confidence
    >= 0.8 are trusted (lower-confidence guesses never overwrite the frame)."""
    if not jev:
        return {}
    topic = jev.get("topic")
    if not isinstance(topic, Mapping):
        return {}
    confidence = topic.get("confidence", 1.0)
    if not isinstance(confidence, (int, float)) or confidence < _JEV_CONFIDENCE_THRESHOLD:
        return {}
    return {
        k: topic[k]
        for k in ("domain", "subject_permit", "stage", "intent_topic")
        if topic.get(k) is not None
    }


def _frame_from_sources(
    delta: TurnDelta,
    jev: Mapping[str, Any] | None,
    fallbacks: Mapping[str, Any] | None,
    ui_frame_edits: Mapping[str, Any],
) -> TopicFrame:
    """Brand-new TopicFrame (pivot / first turn): zero carryover from any prior frame.

    Precedence (lowest to highest): model defaults < fallbacks < confident Jev topic
    < extractor delta < explicit ui_frame_edits."""
    values: dict[str, Any] = {}
    for source in (fallbacks or {}, _confident_jev_topic(jev)):
        for key in _FRAME_FIELDS:
            if source.get(key) is not None:
                values[key] = source[key]
    for key in _FRAME_FIELDS:
        delta_value = getattr(delta, key, None)  # TurnDelta has no topic_summary_fr
        if delta_value is not None:
            values[key] = delta_value
    for key, value in ui_frame_edits.items():
        if value is not None:
            values[key] = value
    return TopicFrame(**values)


def _continue_frame(
    prior: TopicFrame,
    delta: TurnDelta,
    jev: Mapping[str, Any] | None,
    ui_frame_edits: Mapping[str, Any],
) -> TopicFrame:
    """Continue/correction: start from the prior frame and apply only non-null updates
    from confident Jev topic changes, extractor delta, and explicit ui_frame_edits
    (lowest to highest precedence, matching `_frame_from_sources`)."""
    values: dict[str, Any] = {}
    delta_dump = delta.model_dump()
    for source in (_confident_jev_topic(jev), delta_dump, ui_frame_edits):
        for key in _FRAME_FIELDS:
            if key in source and source[key] is not None:
                values[key] = source[key]
    if not values:
        return prior
    return prior.model_copy(update=values)


def _department_code_of(commune_code: str) -> str:
    """INSEE commune code (5 chars) -> department code: DOM "97x" -> 3 chars, Corsica
    "2A"/"2B" -> 2 chars (numeric Corsican postal codes "20xxx" map to 2A below 20200,
    else 2B, e.g. 20100 Ajaccio -> "2A"), otherwise the first 2 digits."""
    code = commune_code.strip().upper()
    if code.startswith("97"):
        return code[:3]
    if code.startswith("2A"):
        return "2A"
    if code.startswith("2B"):
        return "2B"
    if code.startswith("20") and code.isdigit():
        return "2A" if code < "20200" else "2B"
    return code[:2]


# ---------------------------------------------------------------------------
# 1. ingest_request
# ---------------------------------------------------------------------------


def ingest_request(request_dict: Mapping[str, Any]) -> tuple[ConversationState, dict[str, Any]]:
    """Normalise an incoming request into `(prior_state, ui_edits)`.

    - Multi-turn chat: the request carries a full `"state"` (ConversationState or its
      dict form); ui_edits come from `"ui_edits"` (default {}).
    - Legacy single-turn `/ask` / evals: no `"state"`; the prior is rebuilt from the
      legacy `"dossier"` (nationality label -> ISO via the inverse regime lookup,
      permit -> current_permit, journey_stage -> frame.stage, city -> commune_code,
      occupation -> occupation, salary_eur -> salary_gross; department -> region_code
      is NOT stored, it is derived) and every non-default flat field (nationality,
      nationality_code, commune_code, permit_type, stage, salary_gross, employer_query,
      rome_code, region_code) becomes a ui_edit.
    """
    raw_state = request_dict.get("state")
    if raw_state is not None:
        state = (
            raw_state
            if isinstance(raw_state, ConversationState)
            else ConversationState.model_validate(raw_state)
        )
        ui_edits_raw = request_dict.get("ui_edits") or {}
        return state, dict(ui_edits_raw)

    # Legacy path: rebuild the prior from the legacy dossier, if any.
    profile_values: dict[str, Any] = {}
    frame_values: dict[str, Any] = {}
    dossier = request_dict.get("dossier") or {}
    if isinstance(dossier, Mapping):
        label = dossier.get("nationality")
        iso = _iso_for_nationality_label(label if isinstance(label, str) else None)
        if iso:
            profile_values["nationality_iso"] = iso
        for legacy_key, profile_key in _LEGACY_DOSSIER_PROFILE_KEYS.items():
            value = dossier.get(legacy_key)
            if value is not None and value != "":
                profile_values[profile_key] = value
        stage = dossier.get("journey_stage")
        if stage is not None:
            frame_values["stage"] = stage
    profile = CaseProfile(**profile_values)
    frame = TopicFrame(**frame_values) if frame_values else None
    state = ConversationState(profile=profile, frame=frame)

    # Non-default flat fields become ui_edits.
    ui_edits: dict[str, Any] = {}
    nationality = request_dict.get("nationality")
    if isinstance(nationality, str) and nationality not in ("", "unknown"):
        iso = _iso_for_nationality_label(nationality)
        if iso:
            ui_edits["nationality_iso"] = iso
    for legacy_key, target_key in _LEGACY_UI_EDIT_KEYS:
        value = request_dict.get(legacy_key)
        if value is not None:
            ui_edits[target_key] = value
    return state, ui_edits


# ---------------------------------------------------------------------------
# 2. reduce_turn_state
# ---------------------------------------------------------------------------


def reduce_turn_state(
    prior: ConversationState,
    ui_edits: Mapping[str, Any] | None,
    delta: TurnDelta,
    jev: Mapping[str, Any] | None,
    turn_relation: TurnRelation,
    fallbacks: Mapping[str, Any] | None = None,
) -> ConversationState:
    """Reduce one turn into the new `ConversationState`.

    Profile: apply ui_edits first (explicit None clears the field), then
    `delta.profile_patch` (`"CLEAR"` clears; non-null overwrites unconditionally), so
    chat-stated facts always win over ui_edits in the same turn.

    Frame: on the first turn or a pivot, build a brand-new TopicFrame from
    (delta, jev, fallbacks, ui_frame_edits) with zero carryover; on continue/correction,
    start from the prior frame and apply only non-null updates from (delta,
    ui_frame_edits) plus confident Jev topic changes.
    """
    profile_edits, frame_edits = _split_ui_edits(ui_edits or {})

    profile = prior.profile
    if profile_edits:
        profile = _apply_profile_patch(profile, profile_edits, none_clears=True)
    profile = _apply_profile_patch(profile, delta.profile_patch)

    if prior.frame is None or turn_relation == "pivot":
        frame = _frame_from_sources(delta, jev, fallbacks, frame_edits)
    else:
        frame = _continue_frame(prior.frame, delta, jev, frame_edits)

    return ConversationState(profile=profile, frame=frame)


# ---------------------------------------------------------------------------
# 3. derive_profile
# ---------------------------------------------------------------------------


def derive_profile(
    state: ConversationState,
    jev_regime: str | None = None,
    regex_regime: str | None = None,
) -> DerivedProfile:
    """Derive the runtime profile (never accepted as input).

    `profile_regime_id` comes from the stated nationality ISO when it maps to a regime,
    else from the Jev routing, else the regex fallback, else "general". The
    `effective_regime_id` falls back to "general" when the regime does not govern the
    current frame's domain (e.g. naturalisation / civil_status under a bilateral
    residence agreement)."""
    profile = state.profile
    regime = regime_for_iso(profile.nationality_iso) if profile.nationality_iso else None
    profile_regime_id = (
        regime.id if regime is not None else (jev_regime or regex_regime or "general")
    )

    if regime is not None:
        nationality_label: NationalityLabel = _REGIME_TO_NATIONALITY_LABEL.get(regime.id, "other")
    elif profile.nationality_iso:
        nationality_label = "other"
    else:
        nationality_label = "unknown"

    domain = state.frame.domain if state.frame is not None else None
    if regime_governs_domain(get_regime(profile_regime_id), domain):
        effective_regime_id = profile_regime_id
    else:
        effective_regime_id = "general"

    department_code: str | None = None
    region_code: str | None = None
    if profile.commune_code:
        department_code = _department_code_of(profile.commune_code)
        region_code = DEPARTMENT_TO_REGION.get(department_code)

    return DerivedProfile(
        nationality_label=nationality_label,
        profile_regime_id=profile_regime_id,
        effective_regime_id=effective_regime_id,
        commune_name=None,  # resolved elsewhere (API Géo); not derivable here
        department_code=department_code,
        region_code=region_code,
    )


# ---------------------------------------------------------------------------
# 4. compile_turn_plan
# ---------------------------------------------------------------------------


def _retrieval_regimes(effective_regime_id: str, intent_topic: IntentTopic) -> list[str]:
    """Retrieval regime list driven by `sources/regimes.yaml` exclusivity: complete
    (algerian_1968) retrieves only the treaty on rights, treaty+general on procedure;
    partial (moroccan_1987 / tunisian_1988) ALWAYS unions general; eu_free_movement
    retrieves only its regime; general retrieves only general."""
    exclusivity = get_regime(effective_regime_id).exclusivity
    if exclusivity == "complete":
        return (
            [effective_regime_id] if intent_topic == "rights" else [effective_regime_id, "general"]
        )
    if exclusivity == "partial":
        return [effective_regime_id, "general"]
    return [effective_regime_id]


def _regime_pack_key(effective_regime_id: str, frame: TopicFrame | None) -> tuple[str, str] | None:
    """`(regime_id, context)` for the regime pack, or None when the general regime (or a
    regime that does not govern the frame's domain) applies. Context is "work" for labor
    domains / work stages / salary-threshold permits — but NEVER for a student who is
    still arriving ("core")."""
    domain = frame.domain if frame is not None else None
    if effective_regime_id == "general" or not regime_governs_domain(
        get_regime(effective_regime_id), domain
    ):
        return None
    if frame is None:
        return (effective_regime_id, "core")
    if frame.subject_permit == "student" and frame.stage == "arriving":
        return (effective_regime_id, "core")
    if (
        frame.domain == "labor"
        or frame.stage in WORK_STAGES
        or (frame.subject_permit is not None and frame.subject_permit in SALARY_THRESHOLD_PERMITS)
    ):
        return (effective_regime_id, "work")
    return (effective_regime_id, "core")


def _active_tools(
    state: ConversationState,
    delta: TurnDelta,
    ui_edits: Mapping[str, Any] | None,
    question: str,
) -> list[str]:
    """Tools active THIS turn. Tool memory is decoupled from tool triggers: a remembered
    fact (e.g. a salary from turn 1) never re-fires a tool on an unrelated follow-up; a
    tool fires only on a same-turn trigger (changed field, explicit request, regex match,
    tension mode, or a relevant frame + question)."""
    changed_keys = set(delta.profile_patch.keys()) | set((ui_edits or {}).keys())
    frame = state.frame

    tools: list[str] = []
    salary = (
        "salary_gross" in changed_keys
        or "salary" in delta.requested_tools
        or bool(_SALARY_REFERENCE_HINT_RE.search(question))
        or (
            frame is not None
            and frame.subject_permit is not None
            and frame.subject_permit in SALARY_THRESHOLD_PERMITS
            and bool(_SALARY_MENTION_RE.search(question))
        )
    )
    if salary:
        tools.append("salary")
    if "employer_query" in changed_keys or "employer" in delta.requested_tools:
        tools.append("employer")
    if (
        "rome_code" in changed_keys
        or "occupation" in changed_keys
        or "tension" in delta.requested_tools
        or delta.tension_mode is not None
    ):
        tools.append("tension")
    if state.profile.commune_code is not None and (
        (frame is not None and frame.domain in ("immigration", "civil_status"))
        or "commune_code" in changed_keys
    ):
        tools.append("local_office")
    return tools


def compile_turn_plan(
    state: ConversationState,
    derived: DerivedProfile,
    question: str,
    lang: str,
    turn_relation: TurnRelation,
    delta: TurnDelta,
    ui_edits: Mapping[str, Any] | None = None,
) -> TurnPlan:
    """Compile the executable `TurnPlan` for this turn.

    `retrieval_query` never concatenates raw history: on pivot/first turn it is the
    extractor's French search query for non-French questions, else the question itself;
    on continue/correction it is the search query when present, else the frame topic
    summary + question only when the question is short/anaphoric (< 120 chars), else
    the question alone."""
    frame = state.frame
    first_or_pivot = turn_relation == "pivot" or frame is None
    if first_or_pivot:
        retrieval_query = (
            delta.search_query_fr if (delta.search_query_fr and lang != "fr") else question
        )
    elif delta.search_query_fr:
        retrieval_query = delta.search_query_fr
    elif frame is not None and frame.topic_summary_fr and len(question) < _SHORT_ANAPHORIC_CHARS:
        retrieval_query = f"{frame.topic_summary_fr} {question}"
    else:
        retrieval_query = question

    intent_topic: IntentTopic = frame.intent_topic if frame is not None else "rights"
    return TurnPlan(
        effective_state=state,
        derived=derived,
        retrieval_query=retrieval_query,
        lexical_query=delta.search_query_fr,
        retrieval_regimes=_retrieval_regimes(derived.effective_regime_id, intent_topic),
        regime_pack_key=_regime_pack_key(derived.effective_regime_id, frame),
        active_tools=_active_tools(state, delta, ui_edits, question),
    )


# ---------------------------------------------------------------------------
# 5. to_legacy_dossier
# ---------------------------------------------------------------------------


def to_legacy_dossier(state: ConversationState, derived: DerivedProfile) -> Dossier:
    """Project the new state back to the legacy `Dossier` so `AskResponse.dossier` stays
    backward compatible with existing clients."""
    profile = state.profile
    frame = state.frame
    return Dossier(
        # Legacy dossier semantics: "unknown" means "not known" (None).
        nationality=None if derived.nationality_label == "unknown" else derived.nationality_label,
        regime_id=derived.effective_regime_id,
        permit=profile.current_permit,
        journey_stage=frame.stage if frame is not None else None,
        city=profile.commune_code,
        department=derived.region_code,
        occupation=profile.occupation,
        salary_eur=profile.salary_gross,
    )
