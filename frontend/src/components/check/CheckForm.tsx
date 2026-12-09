"use client";

import { useState } from "react";

import {
  validateCheckForm,
  type CheckFormErrorValue,
  type CheckFormErrors,
  type CheckFormValues,
  type ContractType,
  type CurrentStatus,
  type DiplomaLevel,
  type Lang,
} from "../../lib/eligibility";
import type { CheckCopy } from "./check-i18n";
import { NationalitySelect } from "./NationalitySelect";
import { Select } from "../ui/select";

export const EMPTY_FORM: CheckFormValues = {
  nationality: "",
  current_status: "student",
  contract_type: null,
  diploma_level: null,
  salary_mode: "annual",
  salary_amount: "",
  job_title: "",
  rome_code: "",
  location: "",
  employer_siren: "",
};

/**
 * One-click example offers so a recruiter can see the full engine output in a
 * single click. These are obviously fake demo inputs (AGENTS.md, rule 6): the
 * salaries are round made-up figures, never a legal threshold from a text.
 */
interface Preset {
  id: string;
  label: Record<Lang, string>;
  nationality: string;
  current_status: CurrentStatus;
  contract_type: ContractType | null;
  diploma_level: DiplomaLevel;
  salary_amount: string;
  job_title: Record<Lang, string>;
  location: string;
}

const PRESETS: Preset[] = [
  {
    id: "dz-paris",
    label: { fr: "Étudiant algérien → CDI · 42 k€ · Paris", en: "Algerian student → CDI · €42k · Paris" },
    nationality: "DZ",
    current_status: "student",
    contract_type: "cdi",
    diploma_level: "master",
    salary_amount: "42000",
    job_title: { fr: "Développeur web", en: "Web developer" },
    location: "Paris",
  },
  {
    id: "in-bordeaux",
    label: { fr: "Candidat à l'étranger · CDI · 60 k€ · Bordeaux", en: "Candidate abroad · CDI · €60k · Bordeaux" },
    nationality: "IN",
    current_status: "abroad",
    contract_type: "cdi",
    diploma_level: "master",
    salary_amount: "60000",
    job_title: { fr: "Ingénieur logiciel", en: "Software engineer" },
    location: "Bordeaux",
  },
  {
    id: "ma-lyon",
    label: { fr: "CDD marocain · 30 k€ · Lyon", en: "Moroccan CDD · €30k · Lyon" },
    nationality: "MA",
    current_status: "other",
    contract_type: "cdd",
    diploma_level: "licence",
    salary_amount: "30000",
    job_title: { fr: "Data analyst", en: "Data analyst" },
    location: "Lyon",
  },
];

interface CheckFormProps {
  lang: Lang;
  copy: CheckCopy;
  disabled: boolean;
  onSubmit: (values: CheckFormValues) => void;
}

function FieldError({ copy, error }: { copy: CheckCopy; error: CheckFormErrorValue | undefined }) {
  if (!error) return null;
  const message =
    error === "required"
      ? copy.errors.required
      : error === "too_short"
        ? copy.errors.tooShort
        : copy.errors.invalid;
  return (
    <p className="text-xs text-red-600 dark:text-red-400" role="alert">
      {message}
    </p>
  );
}

/** One shared shape for every control: same height, same `rounded-xl` radius,
 *  1px hairline border, crisp blue focus ring. */
function fieldClasses(invalid: boolean): string {
  return `pp-field h-11 w-full rounded-xl border bg-white px-3 text-sm text-[#1F1F1F] placeholder:text-[#5F6368] focus:border-[#1A56DB] focus:ring-[3px] focus:ring-[#1A56DB]/25 focus:outline-none dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder:text-zinc-500 ${
    invalid ? "border-red-500/70" : "border-black/[0.08] dark:border-white/10"
  }`;
}

/** Google-style field label: sentence case, 14px medium, above the control. */
function Label({ text }: { text: string }) {
  return (
    <span className="text-sm font-medium text-[#1F1F1F] dark:text-zinc-200">{text}</span>
  );
}

/**
 * Structured offer form. Client-side validation mirrors the backend field rules
 * (salary > 0, `^\d{9}$` SIREN, `^[A-Na-n]\d{4}$` ROME) so a 422 never surprises the user.
 * The technical optional fields (ROME, SIREN) live behind a disclosure so the
 * default view shows only what a recruiter actually knows off-hand.
 * Nothing typed here is persisted anywhere (AGENTS.md, rule 5).
 */
export function CheckForm({ lang, copy, disabled, onSubmit }: CheckFormProps) {
  const [values, setValues] = useState<CheckFormValues>(EMPTY_FORM);
  const [errors, setErrors] = useState<CheckFormErrors>({});
  const [advancedOpen, setAdvancedOpen] = useState(false);

  function set<K extends keyof CheckFormValues>(key: K, value: CheckFormValues[K]) {
    setValues((prev) => ({ ...prev, [key]: value }));
    setErrors((prev) => ({ ...prev, [key]: undefined }));
  }

  function applyPreset(preset: Preset) {
    setValues({
      ...EMPTY_FORM,
      nationality: preset.nationality,
      current_status: preset.current_status,
      contract_type: preset.contract_type,
      diploma_level: preset.diploma_level,
      salary_mode: "annual",
      salary_amount: preset.salary_amount,
      job_title: preset.job_title[lang],
      location: preset.location,
    });
    setErrors({});
  }

  function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (disabled) return;
    const found = validateCheckForm(values);
    setErrors(found);
    // Never hide a field the user must fix: surface the technical section if
    // one of its values is rejected.
    if (found.rome_code || found.employer_siren) setAdvancedOpen(true);
    if (Object.keys(found).length === 0) {
      onSubmit(values);
    }
  }

  return (
    <form
      onSubmit={handleSubmit}
      noValidate
      className="flex flex-col gap-6 rounded-2xl border border-black/[0.06] bg-white p-6 shadow-sm sm:p-8 dark:border-zinc-800 dark:bg-zinc-900"
    >
      <h2 className="text-base font-semibold tracking-tight text-[#1F1F1F] dark:text-zinc-100">
        {copy.formHeading}
      </h2>

      {/* One-click demo offers: compact pills, set apart from the fields by a
          hairline divider */}
      <div className="flex flex-col gap-2.5 border-b border-black/[0.06] pb-6 dark:border-zinc-800">
        <span className="text-xs font-medium text-[#5F6368] dark:text-zinc-400">
          {copy.presetsLabel}
        </span>
        <div className="flex flex-wrap gap-2">
          {PRESETS.map((preset) => (
            <button
              key={preset.id}
              type="button"
              disabled={disabled}
              onClick={() => applyPreset(preset)}
              className="rounded-full border border-black/[0.08] bg-black/[0.02] px-3 py-1 text-xs font-medium whitespace-nowrap text-[#5F6368] transition-colors hover:border-[#1A56DB]/40 hover:bg-[#E8F0FE] hover:text-[#174EA6] disabled:cursor-not-allowed disabled:opacity-50 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-400 dark:hover:border-[#8AB4F8]/40 dark:hover:bg-[#1A56DB]/15 dark:hover:text-[#8AB4F8]"
            >
              {preset.label[lang]}
            </button>
          ))}
        </div>
      </div>

      {/* Nationality + current status */}
      <div className="grid grid-cols-1 gap-x-6 gap-y-5 sm:grid-cols-2">
        <label className="flex flex-col gap-1.5">
          <Label text={copy.fields.nationality} />
          <NationalitySelect
            lang={lang}
            copy={copy}
            value={values.nationality}
            invalid={Boolean(errors.nationality)}
            onChange={(code) => set("nationality", code)}
          />
          <FieldError copy={copy} error={errors.nationality} />
        </label>

        <label className="flex flex-col gap-1.5">
          <Label text={copy.fields.currentStatus} />
          <Select
            value={values.current_status}
            options={(Object.keys(copy.fields.currentStatusOptions) as CurrentStatus[]).map((s) => ({
              value: s,
              label: copy.fields.currentStatusOptions[s],
            }))}
            ariaLabel={copy.fields.currentStatus}
            disabled={disabled}
            onChange={(v) => set("current_status", v as CurrentStatus)}
          />
        </label>
      </div>

      {/* Diploma + contract type */}
      <div className="grid grid-cols-1 gap-x-6 gap-y-5 sm:grid-cols-2">
        <label className="flex flex-col gap-1.5">
          <Label text={copy.fields.diplomaLevel} />
          <Select
            value={values.diploma_level ?? "none"}
            options={(["none", "licence", "master", "doctorate", "other"] as const).map((d) => ({
              value: d,
              label: copy.fields.diplomaOptions[d],
            }))}
            ariaLabel={copy.fields.diplomaLevel}
            disabled={disabled}
            onChange={(v) => set("diploma_level", v === "none" ? null : (v as DiplomaLevel))}
          />
        </label>

        <label className="flex flex-col gap-1.5">
          <Label text={copy.fields.contractType} />
          <Select
            value={values.contract_type ?? "none"}
            options={(["none", "cdi", "cdd"] as const).map((c) => ({
              value: c,
              label: copy.fields.contractTypeOptions[c],
            }))}
            ariaLabel={copy.fields.contractType}
            disabled={disabled}
            onChange={(v) => set("contract_type", v === "none" ? null : (v as ContractType))}
          />
        </label>
      </div>

      {/* Salary + job title */}
      <div className="grid grid-cols-1 gap-x-6 gap-y-5 sm:grid-cols-2">
        <div className="flex flex-col gap-1.5">
          <Label text={copy.fields.salary} />
          <div
            className={`pp-field flex h-11 items-center rounded-xl border bg-white pl-3 pr-1 focus-within:border-[#1A56DB] focus-within:ring-[3px] focus-within:ring-[#1A56DB]/25 focus-within:outline-none dark:bg-zinc-950 ${
              errors.salary ? "border-red-500/70" : "border-black/[0.08] dark:border-white/10"
            }`}
          >
            <input
              type="text"
              inputMode="decimal"
              value={values.salary_amount}
              disabled={disabled}
              onChange={(e) => set("salary_amount", e.target.value)}
              placeholder={copy.fields.salaryPlaceholder}
              aria-label={copy.fields.salary}
              className="h-full min-w-0 flex-1 bg-transparent text-sm text-[#1F1F1F] placeholder:text-[#5F6368] focus:outline-none dark:text-zinc-100 dark:placeholder:text-zinc-500"
            />
            <div
              role="group"
              aria-label={copy.fields.salary}
              className="inline-flex shrink-0 items-center gap-0.5 rounded-full bg-black/[0.04] p-0.5 dark:bg-zinc-800"
            >
              {(["annual", "monthly"] as const).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  disabled={disabled}
                  aria-pressed={values.salary_mode === mode}
                  onClick={() => set("salary_mode", mode)}
                  className={`whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-medium transition-colors ${
                    values.salary_mode === mode
                      ? "bg-white text-[#1F1F1F] shadow-xs dark:bg-zinc-700 dark:text-zinc-50"
                      : "text-[#5F6368] hover:text-[#1F1F1F] dark:text-zinc-400 dark:hover:text-zinc-100"
                  }`}
                >
                  {mode === "annual" ? copy.fields.salaryAnnual : copy.fields.salaryMonthly}
                </button>
              ))}
            </div>
          </div>
          <FieldError copy={copy} error={errors.salary} />
        </div>

        <label className="flex flex-col gap-1.5">
          <Label text={copy.fields.jobTitle} />
          <input
            type="text"
            value={values.job_title}
            disabled={disabled}
            onChange={(e) => set("job_title", e.target.value)}
            placeholder={copy.fields.jobTitlePlaceholder}
            className={fieldClasses(Boolean(errors.job_title))}
          />
          <FieldError copy={copy} error={errors.job_title} />
        </label>
      </div>

      {/* Location */}
      <label className="flex flex-col gap-1.5">
        <Label text={copy.fields.location} />
        <input
          type="text"
          value={values.location}
          disabled={disabled}
          onChange={(e) => set("location", e.target.value)}
          placeholder={copy.fields.locationPlaceholder}
          className={fieldClasses(Boolean(errors.location))}
        />
        <FieldError copy={copy} error={errors.location} />
      </label>

      {/* Collapsed technical optionals: ROME + SIREN */}
      <div className="flex flex-col gap-3">
        <button
          type="button"
          onClick={() => setAdvancedOpen((v) => !v)}
          aria-expanded={advancedOpen}
          className="inline-flex w-fit items-center gap-1.5 rounded-lg px-1 py-1 text-xs font-medium text-[#1A56DB] transition-colors hover:bg-[#E8F0FE]/60 dark:text-[#8AB4F8] dark:hover:bg-[#1A56DB]/10"
        >
          <span
            className={`inline-flex h-4 w-4 items-center justify-center rounded-full border border-current text-[10px] leading-none transition-transform duration-200 ${
              advancedOpen ? "rotate-45" : ""
            }`}
            aria-hidden="true"
          >
            +
          </span>
          {copy.advancedToggle}
        </button>

        {advancedOpen && (
          <div className="grid grid-cols-1 gap-x-6 gap-y-5 sm:grid-cols-2">
            <label className="flex flex-col gap-1.5">
              <Label text={copy.fields.romeCode} />
              <input
                type="text"
                value={values.rome_code}
                disabled={disabled}
                onChange={(e) => set("rome_code", e.target.value.toUpperCase())}
                placeholder="M1805"
                className={fieldClasses(Boolean(errors.rome_code))}
              />
              {errors.rome_code ? (
                <FieldError copy={copy} error={errors.rome_code} />
              ) : (
                <span className="text-[11px] text-[#5F6368] dark:text-zinc-500">
                  {copy.fields.romeHint}
                </span>
              )}
            </label>

            <label className="flex flex-col gap-1.5">
              <Label text={copy.fields.employerSiren} />
              <input
                type="text"
                inputMode="numeric"
                value={values.employer_siren}
                disabled={disabled}
                onChange={(e) => set("employer_siren", e.target.value.replace(/[^\d]/g, "").slice(0, 9))}
                placeholder="123456789"
                className={fieldClasses(Boolean(errors.employer_siren))}
              />
              {errors.employer_siren ? (
                <FieldError copy={copy} error={errors.employer_siren} />
              ) : (
                <span className="text-[11px] text-[#5F6368] dark:text-zinc-500">
                  {copy.fields.sirenHint}
                </span>
              )}
            </label>
          </div>
        )}
      </div>

      <button
        type="submit"
        disabled={disabled}
        className="inline-flex h-12 w-full items-center justify-center rounded-full bg-[#1A56DB] px-8 text-sm font-semibold text-white shadow-xs transition-all hover:bg-[#1E40AF] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1A56DB] disabled:cursor-not-allowed disabled:bg-black/[0.06] disabled:text-[#5F6368] sm:w-auto dark:disabled:bg-zinc-800 dark:disabled:text-zinc-600"
      >
        {disabled ? copy.submitting : copy.submit}
      </button>
    </form>
  );
}
