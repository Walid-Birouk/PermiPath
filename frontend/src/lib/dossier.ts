/** Persistent `Dossier`: the client-side view of the cross-turn profile the backend
 *  keeps in `backend/rag/dossier.py` and round-trips through `AskRequest.dossier` /
 *  `AskResponse.dossier` on `POST /ask`.
 *
 * Every field is optional; `null`/absent means "not known yet". The merge is
 *  deterministic and mirrors the backend `Dossier.merged`: only non-empty update
 *  fields win, so a follow-up turn that omits a fact never clobbers it.
 *
 * Field names match the backend exactly (they are the JSON keys on the wire):
 *  `permit` <-> `permit_type`, `journey_stage` <-> `stage`, `city` <-> `commune_code`,
 *  `department` <-> `region_code`, `occupation` <-> `job_query`, `salary_eur` <-> `salary_gross`.
 */
export interface Dossier {
  nationality?: string | null;
  regime_id?: string | null;
  permit?: string | null;
  journey_stage?: string | null;
  city?: string | null;
  department?: string | null;
  occupation?: string | null;
  salary_eur?: number | null;
}

/** Every dossier field, in stable display order (used by the status strip). */
export const DOSSIER_FIELDS = [
  "nationality",
  "regime_id",
  "permit",
  "journey_stage",
  "city",
  "department",
  "occupation",
  "salary_eur",
] as const;

export type DossierField = (typeof DOSSIER_FIELDS)[number];

function isEmptyValue(value: string | number | null | undefined): value is null | undefined | "" {
  return value === null || value === undefined || value === "";
}

/** True when the dossier carries no known fact (nothing to send, nothing to show). */
export function isEmptyDossier(dossier: Dossier | null | undefined): boolean {
  if (!dossier) return true;
  return DOSSIER_FIELDS.every((field) => isEmptyValue(dossier[field]));
}

/** Deterministic merge mirroring backend `Dossier.merged`: only non-empty update
 *  fields win; known facts are preserved across partial follow-up turns. Returns
 *  `null` when the merged result carries no fact. */
export function mergeDossier(
  current: Dossier | null | undefined,
  updates: Dossier | null | undefined,
): Dossier | null {
  const merged: Dossier = { ...(current ?? {}) };
  // Written through a wide record view: `merged[field]` with a union key would
  // otherwise require the value to satisfy every field type at once.
  const target = merged as Record<string, string | number | null | undefined>;
  for (const field of DOSSIER_FIELDS) {
    const incoming = updates?.[field];
    if (!isEmptyValue(incoming)) {
      target[field] = incoming;
    }
  }
  return isEmptyDossier(merged) ? null : merged;
}

/** Add `dossier` to a `/ask` request body when the conversation has one, so known
 *  facts are sent on every turn (including follow-ups). An empty dossier is
 *  omitted entirely, keeping first-turn payloads unchanged. */
export function withDossier<T extends Record<string, unknown>>(
  body: T,
  dossier: Dossier | null | undefined,
): T & { dossier?: Dossier } {
  if (isEmptyDossier(dossier)) return body;
  return { ...body, dossier: dossier as Dossier };
}

/** Non-empty entries of a dossier, for the status strip (field + display value). */
export function dossierEntries(
  dossier: Dossier | null | undefined,
): { field: DossierField; value: string | number }[] {
  if (!dossier) return [];
  const entries: { field: DossierField; value: string | number }[] = [];
  for (const field of DOSSIER_FIELDS) {
    const value = dossier[field];
    if (!isEmptyValue(value)) entries.push({ field, value });
  }
  return entries;
}

/** Localized display label for a raw dossier value (enum values like `algerian_1968`
 *  or `job_offer` map to FR/EN labels; anything else — city, salary — shows raw).
 *  Purely presentational: `/ask` payloads keep the raw values (see `withDossier`). */
export function dossierValueLabel(
  labels: Partial<Record<DossierField, Record<string, string>>> | undefined,
  field: DossierField,
  value: string | number,
): string {
  const raw = String(value);
  return labels?.[field]?.[raw] ?? raw;
}

// ---------------------------------------------------------------------------
// Phase 4: single-source-of-truth multi-turn state (backend `rag.turn_state`).
// ---------------------------------------------------------------------------

/** Mirrors backend `rag.turn_state.NationalityLabel`. */
export type NationalityLabel =
  | "algerian"
  | "tunisian"
  | "moroccan"
  | "eu_eea"
  | "other"
  | "unknown";

/** Mirrors backend `rag.turn_state.SalaryPeriod`. */
export type SalaryPeriod = "monthly" | "annual";

/** Mirrors backend `rag.turn_state.Domain`. */
export type FrameDomain = "immigration" | "labor" | "civil_status" | "other";

/** Mirrors backend `rag.turn_state.IntentTopic`. */
export type IntentTopic = "rights" | "procedure";

/** Durable ground-truth case facts (backend `CaseProfile`). Field names match the
 *  JSON keys on the wire exactly. Permit/stage values are the backend literals
 *  (`AllowedPermitType` / `JourneyStage`) but typed as plain strings here to keep
 *  this lib free of app-layer imports (i18n imports this module). */
export interface CaseProfile {
  nationality_iso?: string | null;
  regime_override?: string | null;
  commune_code?: string | null;
  current_permit?: string | null;
  salary_gross?: number | null;
  salary_period?: SalaryPeriod | null;
  salary_cadre?: boolean | null;
  occupation?: string | null;
  rome_code?: string | null;
  employer_query?: string | null;
}

/** Ephemeral per-topic intent (backend `TopicFrame`); zero carryover on pivot. */
export interface TopicFrame {
  domain?: FrameDomain | null;
  subject_permit?: string | null;
  subject_nationality_iso?: string | null;
  subject_regime_override?: string | null;
  stage?: string | null;
  intent_topic?: IntentTopic | null;
  topic_summary_fr?: string | null;
}

/** The authoritative multi-turn conversation state (backend `ConversationState`):
 *  sent as `AskRequest.state`, returned as `AskResponse.state`. */
export interface ConversationState {
  profile: CaseProfile;
  frame: TopicFrame | null;
}

/** Server-computed derived values (backend `DerivedProfile`) — never accepted as
 *  input, returned as `AskResponse.derived`. */
export interface DerivedProfile {
  nationality_label: NationalityLabel;
  profile_regime_id: string;
  effective_regime_id: string;
  commune_name?: string | null;
  department_code?: string | null;
  region_code?: string | null;
}

/** `CaseProfile` keys settable through `ui_edits` (backend `_PROFILE_FIELDS`). */
export const PROFILE_FIELDS = [
  "nationality_iso",
  "regime_override",
  "commune_code",
  "current_permit",
  "salary_gross",
  "salary_period",
  "salary_cadre",
  "occupation",
  "rome_code",
  "employer_query",
] as const;

/** `TopicFrame` keys settable through `ui_edits` (backend `_FRAME_FIELDS`). */
export const FRAME_FIELDS = [
  "domain",
  "subject_permit",
  "subject_nationality_iso",
  "subject_regime_override",
  "stage",
  "intent_topic",
  "topic_summary_fr",
] as const;

/** Treaty nationality label -> ISO-3166 alpha-2 code (backend `_iso_for_nationality_label`
 *  inverse, restricted to the labelled regimes). */
export const NATIONALITY_LABEL_TO_ISO: Record<string, string> = {
  algerian: "DZ",
  tunisian: "TN",
  moroccan: "MA",
};

/** ISO-3166 alpha-2 codes covered by EU/EEA/Swiss free movement (`sources/regimes.yaml`). */
export const EU_EEA_SWISS_ISO: ReadonlySet<string> = new Set([
  "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "DE",
  "GR", "HU", "IS", "IE", "IT", "LV", "LI", "LT", "LU", "MT",
  "NL", "NO", "PL", "PT", "RO", "SK", "SI", "ES", "SE", "CH",
]);

function isEmptyStateValue(value: unknown): value is null | undefined | "" {
  return value === null || value === undefined || value === "";
}

/** A blank conversation state: nothing known, no active topic frame. */
export function emptyState(): ConversationState {
  return { profile: {}, frame: null };
}

/** True when the state carries no known fact and no frame. */
export function isEmptyState(state: ConversationState | null | undefined): boolean {
  if (!state) return true;
  const profileEmpty = PROFILE_FIELDS.every((field) =>
    isEmptyStateValue((state.profile ?? {})[field as keyof CaseProfile]),
  );
  const frameEmpty =
    !state.frame || FRAME_FIELDS.every((f) => isEmptyStateValue(state.frame?.[f as keyof TopicFrame]));
  return profileEmpty && frameEmpty;
}

/** Optimistic local merge of `ui_edits` onto a state, mirroring the backend
 *  (`_apply_profile_patch` with `none_clears=True` + frame edits): an explicit
 *  `null` (or `""`) CLEARS the field; any other value overwrites it. Unknown keys
 *  (`location_query`, `job_query`, ...) are raw text for the extractor and are not
 *  previewed. Used to render sidebar controls and the dossier strip while a turn is
 *  in flight; the authoritative result is always the next `AskResponse.state`. */
export function applyUiEditsPreview(
  state: ConversationState | null | undefined,
  pending: Record<string, unknown> | null | undefined,
): ConversationState {
  const profile: CaseProfile = { ...(state?.profile ?? {}) };
  let frame: TopicFrame | null = state?.frame ? { ...state.frame } : null;
  for (const [key, value] of Object.entries(pending ?? {})) {
    if ((PROFILE_FIELDS as readonly string[]).includes(key)) {
      const target = profile as Record<string, unknown>;
      target[key] = isEmptyStateValue(value) ? null : value;
    } else if ((FRAME_FIELDS as readonly string[]).includes(key)) {
      if (isEmptyStateValue(value)) {
        if (frame) (frame as Record<string, unknown>)[key] = null;
      } else {
        if (!frame) frame = {};
        (frame as Record<string, unknown>)[key] = value;
      }
    }
  }
  return { profile, frame };
}

/** Migrate a legacy flat `Dossier` (v1 sessions / older backends' `AskResponse.dossier`)
 *  into a `ConversationState` (backend `_LEGACY_DOSSIER_PROFILE_KEYS` mapping:
 *  permit->current_permit, city->commune_code, occupation, salary_eur->salary_gross;
 *  journey_stage->frame.stage; the treaty nationality label->ISO; regime_id and
 *  department are derived server-side and therefore dropped). */
export function stateFromLegacyDossier(dossier: Dossier | null | undefined): ConversationState {
  const profile: CaseProfile = {};
  let frame: TopicFrame | null = null;
  if (dossier) {
    const iso = dossier.nationality ? (NATIONALITY_LABEL_TO_ISO[dossier.nationality] ?? null) : null;
    if (iso) profile.nationality_iso = iso;
    if (!isEmptyValue(dossier.permit)) profile.current_permit = dossier.permit;
    if (!isEmptyValue(dossier.city)) profile.commune_code = dossier.city;
    if (!isEmptyValue(dossier.occupation)) profile.occupation = dossier.occupation;
    if (!isEmptyValue(dossier.salary_eur)) profile.salary_gross = dossier.salary_eur;
    if (!isEmptyValue(dossier.journey_stage)) frame = { stage: dossier.journey_stage };
  }
  return { profile, frame };
}

/** Shape of a v1 persisted thread (flat context fields + legacy dossier). */
export interface LegacyThreadSnapshot {
  nationality?: string | null;
  stage?: string | null;
  permitType?: string | null;
  location?: { code: string } | null;
  dossier?: Dossier | null;
}

/** Migrate a v1 persisted thread into the new `ConversationState` shape: the legacy
 *  dossier becomes the base state, then the flat UI selections are applied on top as
 *  ui_edits (explicit wins over extracted). `derived` is left null — it is recomputed
 *  by the backend on the next turn. */
export function stateFromLegacyThread(legacy: LegacyThreadSnapshot): ConversationState {
  const edits: Record<string, unknown> = {};
  if (legacy.nationality && legacy.nationality !== "unknown") {
    // "other" has no ISO code: clearing the ISO lets the backend re-derive the label.
    edits.nationality_iso = NATIONALITY_LABEL_TO_ISO[legacy.nationality] ?? null;
  }
  if (legacy.permitType) edits.current_permit = legacy.permitType;
  if (legacy.stage) edits.stage = legacy.stage;
  if (legacy.location?.code) edits.commune_code = legacy.location.code;
  return applyUiEditsPreview(stateFromLegacyDossier(legacy.dossier), edits);
}

/** One summary pill of the conversation state (dossier strip). Values stay raw
 *  (enum ids / codes); localization happens in the component via i18n labels. */
export interface StatePill {
  key: "nationality" | "regime" | "permit" | "stage" | "city" | "occupation" | "salary";
  value: string | number;
}

export interface PendingCityHint {
  code: string;
  name: string;
  department?: string;
}

/** Non-empty pills of a (possibly preview-merged) state, in stable display order.
 *  The nationality label is recomputed from `nationality_iso` when set (so pending
 *  edits preview correctly) and falls back to the server-derived label. */
export function buildStatePills(
  state: ConversationState | null | undefined,
  derived: DerivedProfile | null | undefined,
  pendingCity?: PendingCityHint | null,
): StatePill[] {
  const pills: StatePill[] = [];
  if (!state) return pills;
  const iso = state.profile?.nationality_iso ? state.profile.nationality_iso.toUpperCase() : null;
  const profOverride = state.profile?.regime_override ?? null;
  const label: NationalityLabel = iso
    ? iso === "DZ"
      ? "algerian"
      : iso === "TN"
        ? "tunisian"
        : iso === "MA"
          ? "moroccan"
          : EU_EEA_SWISS_ISO.has(iso)
            ? "eu_eea"
            : "other"
    : profOverride === "eu_eea_swiss"
      ? "eu_eea"
      : profOverride === "algerian_1968"
        ? "algerian"
        : profOverride === "tunisian_1988"
          ? "tunisian"
          : profOverride === "moroccan_1987"
            ? "moroccan"
            : profOverride === "general"
              ? "other"
              : (derived?.nationality_label ?? "unknown");
  if (label !== "unknown") pills.push({ key: "nationality", value: label });
  // Keep top Dossier bar pinned to the user's sticky profile regime when a comparative
  // frame focus is active; the per-turn pill shows the comparative turn's regime.
  const hasComparative = Boolean(
    state.frame?.subject_nationality_iso || state.frame?.subject_regime_override,
  );
  const profileRegime =
    profOverride ??
    (iso === "DZ"
      ? "algerian_1968"
      : iso === "TN"
        ? "tunisian_1988"
        : iso === "MA"
          ? "moroccan_1987"
          : iso && EU_EEA_SWISS_ISO.has(iso)
            ? "eu_eea_swiss"
            : iso
              ? "general"
              : null);
  const regime = hasComparative
    ? profileRegime
    : (profOverride ?? derived?.effective_regime_id ?? derived?.profile_regime_id ?? null);
  if (regime && regime !== "general") pills.push({ key: "regime", value: regime });
  if (state.profile?.current_permit) {
    pills.push({ key: "permit", value: state.profile.current_permit });
  }
  if (state.frame?.stage) pills.push({ key: "stage", value: state.frame.stage });
  const communeCode = state.profile?.commune_code ?? null;
  if (communeCode) {
    const matchesPending = pendingCity && pendingCity.code === communeCode;
    const name = matchesPending ? pendingCity.name : derived?.commune_name;
    const dept = matchesPending
      ? (pendingCity.department || derived?.department_code)
      : derived?.department_code;
    const region = matchesPending ? undefined : derived?.region_code;
    const place = [name ?? communeCode, dept, region].filter(Boolean).join(" · ");
    pills.push({ key: "city", value: place });
  }
  if (state.profile?.occupation) {
    pills.push({ key: "occupation", value: state.profile.occupation });
  }
  if (typeof state.profile?.salary_gross === "number") {
    pills.push({ key: "salary", value: state.profile.salary_gross });
  }
  return pills;
}
