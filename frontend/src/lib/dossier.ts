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
