"use client";

import { useState } from "react";

import {
  validateCheckForm,
  type CheckFormErrorValue,
  type CheckFormErrors,
  type CheckFormValues,
  type CurrentStatus,
  type DiplomaLevel,
  type Lang,
} from "../../lib/eligibility";
import type { CheckCopy } from "./check-i18n";
import { NationalitySelect } from "./NationalitySelect";

export const EMPTY_FORM: CheckFormValues = {
  nationality: "",
  current_status: "student",
  diploma_level: null,
  salary_mode: "annual",
  salary_amount: "",
  job_title: "",
  rome_code: "",
  location: "",
  employer_siren: "",
};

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

function fieldClasses(invalid: boolean): string {
  return `pp-field w-full rounded-xl border bg-white px-3 py-2 text-sm text-[#1F1F1F] placeholder:text-[#5F6368] focus:ring-[3px] focus:ring-[#1A56DB]/25 focus:outline-none dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder:text-zinc-500 ${
    invalid ? "border-red-500/70" : "border-black/[0.07] dark:border-zinc-700"
  }`;
}

function Label({ text }: { text: string }) {
  return (
    <span className="text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
      {text}
    </span>
  );
}

/**
 * Structured offer form. Client-side validation mirrors the backend field rules
 * (salary > 0, `^\d{9}$` SIREN, `^[A-Na-n]\d{4}$` ROME) so a 422 never surprises the user.
 * Nothing typed here is persisted anywhere (AGENTS.md, rule 5).
 */
export function CheckForm({ lang, copy, disabled, onSubmit }: CheckFormProps) {
  const [values, setValues] = useState<CheckFormValues>(EMPTY_FORM);
  const [errors, setErrors] = useState<CheckFormErrors>({});

  function set<K extends keyof CheckFormValues>(key: K, value: CheckFormValues[K]) {
    setValues((prev) => ({ ...prev, [key]: value }));
    setErrors((prev) => ({ ...prev, [key]: undefined }));
  }

  function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (disabled) return;
    const found = validateCheckForm(values);
    setErrors(found);
    if (Object.keys(found).length === 0) {
      onSubmit(values);
    }
  }

  return (
    <form
      onSubmit={handleSubmit}
      noValidate
      className="flex flex-col gap-5 rounded-2xl border border-black/[0.07] bg-white/80 p-5 shadow-sm backdrop-blur-md sm:p-6 dark:border-zinc-800 dark:bg-zinc-900/70"
    >
      <h2 className="text-sm font-semibold tracking-tight text-[#1F1F1F] dark:text-zinc-100">
        {copy.formHeading}
      </h2>

      {/* Nationality + current status */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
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
          <select
            value={values.current_status}
            disabled={disabled}
            onChange={(e) => set("current_status", e.target.value as CurrentStatus)}
            className={fieldClasses(false)}
          >
            {(Object.keys(copy.fields.currentStatusOptions) as CurrentStatus[]).map((s) => (
              <option key={s} value={s}>
                {copy.fields.currentStatusOptions[s]}
              </option>
            ))}
          </select>
        </label>
      </div>

      {/* Diploma + salary */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <label className="flex flex-col gap-1.5">
          <Label text={copy.fields.diplomaLevel} />
          <select
            value={values.diploma_level ?? "none"}
            disabled={disabled}
            onChange={(e) =>
              set("diploma_level", e.target.value === "none" ? null : (e.target.value as DiplomaLevel))
            }
            className={fieldClasses(false)}
          >
            {(["none", "licence", "master", "doctorate", "other"] as const).map((d) => (
              <option key={d} value={d}>
                {copy.fields.diplomaOptions[d]}
              </option>
            ))}
          </select>
        </label>

        <div className="flex flex-col gap-1.5">
          <Label text={copy.fields.salary} />
          <div className="flex items-stretch gap-0">
            <input
              type="text"
              inputMode="decimal"
              value={values.salary_amount}
              disabled={disabled}
              onChange={(e) => set("salary_amount", e.target.value)}
              placeholder={copy.fields.salaryPlaceholder}
              aria-label={copy.fields.salary}
              className={`${fieldClasses(Boolean(errors.salary))} rounded-r-none`}
            />
            <div
              role="group"
              aria-label={copy.fields.salary}
              className="inline-flex shrink-0 items-center rounded-r-xl border border-l-0 border-black/[0.07] bg-black/[0.03] p-0.5 dark:border-zinc-700 dark:bg-zinc-900"
            >
              {(["annual", "monthly"] as const).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  disabled={disabled}
                  aria-pressed={values.salary_mode === mode}
                  onClick={() => set("salary_mode", mode)}
                  className={`rounded-lg px-2.5 py-1.5 text-xs font-semibold transition-colors ${
                    values.salary_mode === mode
                      ? "bg-white text-[#1F1F1F] shadow-xs dark:bg-zinc-800 dark:text-zinc-50"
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
      </div>

      {/* Job title + ROME */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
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
      </div>

      {/* Location + SIREN */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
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
          <FieldError copy={copy} error={errors.employer_siren} />
        </label>
      </div>

      <button
        type="submit"
        disabled={disabled}
        className="inline-flex h-11 items-center justify-center rounded-xl bg-[#1A56DB] text-sm font-semibold text-white shadow-xs transition-all hover:bg-[#1E40AF] disabled:cursor-not-allowed disabled:bg-black/[0.06] disabled:text-[#5F6368] dark:disabled:bg-zinc-800 dark:disabled:text-zinc-600"
      >
        {disabled ? copy.submitting : copy.submit}
      </button>
    </form>
  );
}
