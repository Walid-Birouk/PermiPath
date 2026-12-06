/**
 * Typed contract of `POST /eligibility/check` (Phase 4, PLAN.md; backend D-030).
 *
 * These types mirror `backend/app/schemas/eligibility.py` exactly — the request is strict
 * (`extra="forbid"`) on the backend, so the proxy and the form must never add fields.
 * Figures in the response come exclusively from the deterministic tools / cited sources
 * (AGENTS.md, rule 6): the UI never computes or hardcodes a legal number.
 */

export type Lang = "fr" | "en";
export type CurrentStatus = "student" | "rece" | "abroad" | "other";
export type ContractType = "cdi" | "cdd";
export type DiplomaLevel = "licence" | "master" | "doctorate" | "other";
export type Verdict = "eligible" | "conditional" | "ineligible" | "needs_review";
export type CheckName = "salary" | "tension" | "employer" | "local_office";
export type CheckStatus = "pass" | "fail" | "not_listed" | "unavailable" | "skipped";
export type TreatyOverride = "general" | "complete" | "partial" | "eu_free_movement";

/** Strict request body (backend `EligibilityRequest`, `extra="forbid"`). */
export interface EligibilityRequest {
  nationality: string; // ISO-3166 alpha-2
  current_status: CurrentStatus;
  contract_type: ContractType | null; // CDI (open-ended) or CDD (fixed-term)
  diploma_level: DiplomaLevel | null;
  gross_salary_annual: number | null; // EUR, > 0
  gross_salary_monthly: number | null; // EUR, > 0
  job_title: string; // 2–120 chars
  rome_code: string | null; // ^[A-Na-n]\d{4}$ when set
  location: string; // 2–80 chars
  employer_siren: string | null; // ^\d{9}$ when set
  lang: Lang;
}

export interface RegimeOut {
  code: string;
  label: string;
  treaty_override: TreatyOverride;
}

export interface CheckOut {
  name: CheckName;
  status: CheckStatus;
  data: Record<string, unknown>;
}

export interface CitationOut {
  n: number;
  ref: string;
  title: string;
  url: string;
  source_type: string;
  authority: string;
  in_force_date: string;
  checked_at: string | null;
  rule: string | null;
}

/** One grounded summary sentence with the 1-based numbers of its sources in `citations`. */
export interface SummarySentence {
  text: string;
  citations: number[];
}

export interface EligibilityResponse {
  regime: RegimeOut;
  verdict: Verdict;
  recommended_permit: string | null;
  non_applicable_permits: string[];
  caveats?: string[];
  checks: CheckOut[]; // exactly 4, in salary/tension/employer/local_office order
  summary: string;
  // Optional because an older backend may not send it yet; the UI then falls back to
  // parsing the `[n]` markers embedded in `summary`.
  summary_sentences?: SummarySentence[];
  citations: CitationOut[];
  in_force_as_of: string;
  disclaimer: string;
}

// ---------------------------------------------------------------------------
// Client-side validation — mirrors the backend field rules so users never hit 422
// ---------------------------------------------------------------------------

export const ROME_RE = /^[A-Na-n]\d{4}$/;
export const SIREN_RE = /^\d{9}$/;
export const ISO2_RE = /^[A-Za-z]{2}$/;

export interface CheckFormValues {
  nationality: string;
  current_status: CurrentStatus;
  contract_type: ContractType | null;
  diploma_level: DiplomaLevel | null;
  salary_mode: "annual" | "monthly";
  salary_amount: string;
  job_title: string;
  rome_code: string;
  location: string;
  employer_siren: string;
}

/** Field-level error keys; empty when the field is valid. */
export type CheckFormErrorValue = "required" | "invalid" | "too_short";
export type CheckFormErrors = Partial<
  Record<
    "nationality" | "salary" | "job_title" | "rome_code" | "location" | "employer_siren",
    CheckFormErrorValue
  >
>;

export function validateCheckForm(values: CheckFormValues): CheckFormErrors {
  const errors: CheckFormErrors = {};

  if (!ISO2_RE.test(values.nationality)) errors.nationality = "required";

  const amount = Number(values.salary_amount.replace(",", "."));
  if (!values.salary_amount.trim() || !Number.isFinite(amount) || amount <= 0) {
    errors.salary = "invalid";
  } else if (
    values.salary_mode === "monthly" ? amount > 500_000 : amount > 5_000_000
  ) {
    errors.salary = "invalid";
  }

  const title = values.job_title.trim();
  if (title.length < 2) errors.job_title = title.length === 0 ? "required" : "too_short";

  const rome = values.rome_code.trim();
  if (rome && !ROME_RE.test(rome)) errors.rome_code = "invalid";

  const location = values.location.trim();
  if (location.length < 2) errors.location = location.length === 0 ? "required" : "too_short";

  const siren = values.employer_siren.trim();
  if (siren && !SIREN_RE.test(siren)) errors.employer_siren = "invalid";

  return errors;
}

/** Build the strict API payload from the form values; assumes `validateCheckForm` passed. */
export function toCheckRequest(values: CheckFormValues, lang: Lang): EligibilityRequest {
  const amount = Number(values.salary_amount.replace(",", "."));
  return {
    nationality: values.nationality.toUpperCase(),
    current_status: values.current_status,
    contract_type: values.contract_type,
    diploma_level: values.diploma_level,
    gross_salary_annual: values.salary_mode === "annual" ? amount : null,
    gross_salary_monthly: values.salary_mode === "monthly" ? amount : null,
    job_title: values.job_title.trim().slice(0, 120),
    rome_code: values.rome_code.trim() ? values.rome_code.trim().toUpperCase() : null,
    location: values.location.trim().slice(0, 80),
    employer_siren: values.employer_siren.trim() ? values.employer_siren.trim() : null,
    lang,
  };
}

// ---------------------------------------------------------------------------
// Nationality picker data (ISO-3166 alpha-2)
// ---------------------------------------------------------------------------

export interface NationalityOption {
  code: string;
  fr: string;
  en: string;
  /** Bilateral treaty regime (DZ/TN/MA) — shown as a badge in the picker. */
  treaty?: "DZ" | "TN" | "MA";
  /** EU/EEA/Swiss free movement — shown as a badge in the picker. */
  eu?: boolean;
}

/**
 * Curated ISO-2 list: the three bilateral-treaty states, the 30 EU/EEA/Swiss codes of
 * `sources/regimes.yaml` (regime `eu_eea_swiss`), and the most common non-EU origins of
 * international students in France. Any other ISO-2 code is still accepted by the
 * backend (pattern `^[A-Za-z]{2}$`) — the picker just offers no label for it.
 */
export const NATIONALITIES: NationalityOption[] = [
  { code: "DZ", fr: "Algérie", en: "Algeria", treaty: "DZ" },
  { code: "TN", fr: "Tunisie", en: "Tunisia", treaty: "TN" },
  { code: "MA", fr: "Maroc", en: "Morocco", treaty: "MA" },
  { code: "AT", fr: "Autriche", en: "Austria", eu: true },
  { code: "BE", fr: "Belgique", en: "Belgium", eu: true },
  { code: "BG", fr: "Bulgarie", en: "Bulgaria", eu: true },
  { code: "HR", fr: "Croatie", en: "Croatia", eu: true },
  { code: "CY", fr: "Chypre", en: "Cyprus", eu: true },
  { code: "CZ", fr: "Tchéquie", en: "Czechia", eu: true },
  { code: "DK", fr: "Danemark", en: "Denmark", eu: true },
  { code: "EE", fr: "Estonie", en: "Estonia", eu: true },
  { code: "FI", fr: "Finlande", en: "Finland", eu: true },
  { code: "DE", fr: "Allemagne", en: "Germany", eu: true },
  { code: "GR", fr: "Grèce", en: "Greece", eu: true },
  { code: "HU", fr: "Hongrie", en: "Hungary", eu: true },
  { code: "IS", fr: "Islande", en: "Iceland", eu: true },
  { code: "IE", fr: "Irlande", en: "Ireland", eu: true },
  { code: "IT", fr: "Italie", en: "Italy", eu: true },
  { code: "LV", fr: "Lettonie", en: "Latvia", eu: true },
  { code: "LI", fr: "Liechtenstein", en: "Liechtenstein", eu: true },
  { code: "LT", fr: "Lituanie", en: "Lithuania", eu: true },
  { code: "LU", fr: "Luxembourg", en: "Luxembourg", eu: true },
  { code: "MT", fr: "Malte", en: "Malta", eu: true },
  { code: "NL", fr: "Pays-Bas", en: "Netherlands", eu: true },
  { code: "NO", fr: "Norvège", en: "Norway", eu: true },
  { code: "PL", fr: "Pologne", en: "Poland", eu: true },
  { code: "PT", fr: "Portugal", en: "Portugal", eu: true },
  { code: "RO", fr: "Roumanie", en: "Romania", eu: true },
  { code: "SK", fr: "Slovaquie", en: "Slovakia", eu: true },
  { code: "SI", fr: "Slovénie", en: "Slovenia", eu: true },
  { code: "ES", fr: "Espagne", en: "Spain", eu: true },
  { code: "SE", fr: "Suède", en: "Sweden", eu: true },
  { code: "CH", fr: "Suisse", en: "Switzerland", eu: true },
  { code: "CM", fr: "Cameroun", en: "Cameroon" },
  { code: "CN", fr: "Chine", en: "China" },
  { code: "CI", fr: "Côte d’Ivoire", en: "Ivory Coast" },
  { code: "US", fr: "États-Unis", en: "United States" },
  { code: "IN", fr: "Inde", en: "India" },
  { code: "SN", fr: "Sénégal", en: "Senegal" },
  { code: "BR", fr: "Brésil", en: "Brazil" },
  { code: "CA", fr: "Canada", en: "Canada" },
  { code: "CO", fr: "Colombie", en: "Colombia" },
  { code: "TR", fr: "Turquie", en: "Turkey" },
  { code: "VN", fr: "Viêt Nam", en: "Vietnam" },
  { code: "GE", fr: "Géorgie", en: "Georgia" },
  { code: "LB", fr: "Liban", en: "Lebanon" },
  { code: "MG", fr: "Madagascar", en: "Madagascar" },
  { code: "ML", fr: "Mali", en: "Mali" },
  { code: "PK", fr: "Pakistan", en: "Pakistan" },
  { code: "RU", fr: "Russie", en: "Russia" },
  { code: "CD", fr: "RD Congo", en: "DR Congo" },
  { code: "GB", fr: "Royaume-Uni", en: "United Kingdom" },
  { code: "JP", fr: "Japon", en: "Japan" },
  { code: "KR", fr: "Corée du Sud", en: "South Korea" },
  { code: "MX", fr: "Mexique", en: "Mexico" },
  { code: "IR", fr: "Iran", en: "Iran" },
];

/** Common-name lookup for a picked ISO-2 code (null for codes outside the curated list). */
export function nationalityLabel(code: string, lang: Lang): string | null {
  const entry = NATIONALITIES.find((n) => n.code === code.toUpperCase());
  return entry ? (lang === "fr" ? entry.fr : entry.en) : null;
}

// ---------------------------------------------------------------------------
// Small display helpers
// ---------------------------------------------------------------------------

/** `42500` -> `"42 500 €"` (fr-FR grouping, EUR). Display only — never a legal figure. */
export function formatEur(amount: number, lang: Lang): string {
  return new Intl.NumberFormat(lang === "fr" ? "fr-FR" : "en-IE", {
    style: "currency",
    currency: "EUR",
    maximumFractionDigits: 2,
  }).format(amount);
}

/** Read a possibly-nested check payload field without trusting its type. */
export function checkDataString(check: CheckOut, key: string): string | null {
  const value = check.data[key];
  return typeof value === "string" && value ? value : null;
}

export function checkDataNumber(check: CheckOut, key: string): number | null {
  const value = check.data[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

export function checkDataBool(check: CheckOut, key: string): boolean | null {
  const value = check.data[key];
  return typeof value === "boolean" ? value : null;
}

/** One salary threshold row from `check.data.thresholds` (backend `tools/salary.py`). */
export interface ThresholdRow {
  key: string;
  requiredMonthlyEur: number | null;
  requiredAnnualEur: number | null;
  meets: boolean | null;
}

export function thresholdRows(check: CheckOut): ThresholdRow[] {
  const raw = check.data["thresholds"];
  if (typeof raw !== "object" || raw === null) return [];
  const rows: ThresholdRow[] = [];
  for (const [key, value] of Object.entries(raw as Record<string, unknown>)) {
    if (typeof value !== "object" || value === null) continue;
    const row = value as Record<string, unknown>;
    const meets = typeof row["meets"] === "boolean" ? (row["meets"] as boolean) : null;
    rows.push({
      key,
      requiredMonthlyEur: typeof row["required_monthly_eur"] === "number" ? (row["required_monthly_eur"] as number) : null,
      requiredAnnualEur: typeof row["required_annual_eur"] === "number" ? (row["required_annual_eur"] as number) : null,
      meets,
    });
  }
  return rows;
}

/** Named jobs list of a tension card (`jobs` / `closest_matches` rows have `job_label`). */
export function tensionJobs(check: CheckOut, key: "jobs" | "closest_matches"): string[] {
  const raw = check.data[key];
  if (!Array.isArray(raw)) return [];
  const labels: string[] = [];
  for (const row of raw) {
    if (typeof row === "object" && row !== null) {
      const label = (row as Record<string, unknown>)["job_label"];
      if (typeof label === "string" && label) labels.push(label);
    }
  }
  return labels;
}

// ---------------------------------------------------------------------------
// Summary citation markers & source-ref display (backend `_cited_summary`)
// ---------------------------------------------------------------------------

/**
 * True for internal citation refs (`treaty:…`, `fact_sheet:…`, `tool:…`, `rule:…`) —
 * raw storage ids that must never be shown to users, only the clean title is.
 */
export function isInternalCitationRef(ref: string): boolean {
  return /^[a-z][a-z_]*:/.test(ref);
}

export interface SummarySegment {
  /** Citation number when this segment is a `[n]` marker, else `null`. */
  n: number | null;
  text: string;
}

const CITATION_MARKER_RE = /\[(\d+)\]/g;

/**
 * Split a grounded summary into text segments and `[n]` citation markers; the numbers
 * map 1:1 onto `citations[].n`, so each marker can be rendered as an inline badge
 * linking to its source in the list below.
 */
export function summarySegments(summary: string): SummarySegment[] {
  const segments: SummarySegment[] = [];
  let last = 0;
  for (const match of summary.matchAll(CITATION_MARKER_RE)) {
    const idx = match.index ?? 0;
    if (idx > last) segments.push({ n: null, text: summary.slice(last, idx) });
    segments.push({ n: Number(match[1]), text: match[0] });
    last = idx + match[0].length;
  }
  if (last < summary.length) segments.push({ n: null, text: summary.slice(last) });
  return segments;
}
