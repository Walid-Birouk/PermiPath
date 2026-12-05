"use client";

import dynamic from "next/dynamic";

import type { EligibilityResponse, Lang, Verdict } from "../../lib/eligibility";
import { CHECK_COPY, permitLabel, type CheckCopy } from "./check-i18n";
import { DeterministicChecks } from "./CheckCards";

// 100% client-side: `@react-pdf/renderer` never runs on the server, and no offer data
// ever leaves the browser (AGENTS.md, rule 5).
const CompliancePdfButton = dynamic(() => import("./CompliancePdf"), {
  ssr: false,
  loading: () => <PdfButtonSkeleton />,
});

function PdfButtonSkeleton() {
  return <span className="inline-block h-10 w-64 animate-pulse rounded-xl bg-black/[0.06] dark:bg-zinc-800" />;
}

const VERDICT_STYLES: Record<Verdict, { banner: string; icon: string }> = {
  eligible: {
    banner: "border-emerald-300 bg-emerald-50 dark:border-emerald-500/30 dark:bg-emerald-500/10",
    icon: "bg-emerald-600 dark:bg-emerald-400",
  },
  conditional: {
    banner: "border-amber-300 bg-amber-50 dark:border-amber-500/30 dark:bg-amber-500/10",
    icon: "bg-amber-600 dark:bg-amber-400",
  },
  ineligible: {
    banner: "border-red-300 bg-red-50 dark:border-red-500/30 dark:bg-red-500/10",
    icon: "bg-red-600 dark:bg-red-400",
  },
  needs_review: {
    banner: "border-[#1A56DB]/30 bg-[#E8F0FE]/60 dark:border-[#1A56DB]/40 dark:bg-[#1A56DB]/10",
    icon: "bg-[#1A56DB] dark:bg-[#8AB4F8]",
  },
};

const VERDICT_GLYPHS: Record<Verdict, string> = {
  eligible: "✓",
  conditional: "!",
  ineligible: "✕",
  needs_review: "?",
};

interface ResultViewProps {
  response: EligibilityResponse;
  lang: Lang;
  onReset: () => void;
}

/**
 * The compliance brief: verdict banner with the governing regime (bilateral treaty
 * overrides highlighted), the recommended permit, an explicit warning whenever CESEDA
 * permits have no treaty equivalent, the 4 deterministic check cards, the grounded
 * summary with numbered article-level citations, and the verbatim disclaimer.
 * Nothing here is persisted (zero storage, AGENTS.md rule 5).
 */
export function ResultView({ response, lang, onReset }: ResultViewProps) {
  const copy: CheckCopy = CHECK_COPY[lang];
  const style = VERDICT_STYLES[response.verdict];
  const treatyOverride = response.regime.treaty_override;
  const isTreaty = treatyOverride === "complete" || treatyOverride === "partial";

  return (
    <section aria-label={copy.resultHeading} className="flex flex-col gap-6">
      {/* Verdict banner */}
      <div className={`rounded-2xl border p-5 sm:p-6 ${style.banner}`}>
        <div className="flex items-start gap-4">
          <span
            className={`inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-lg font-bold text-white ${style.icon}`}
            aria-hidden="true"
          >
            {VERDICT_GLYPHS[response.verdict]}
          </span>
          <div className="flex min-w-0 flex-col gap-2">
            <h2 className="text-xl font-semibold tracking-tight text-[#1F1F1F] dark:text-zinc-50">
              {copy.verdictLabels[response.verdict]}
            </h2>
            <p className="text-sm leading-relaxed text-[#3c4043] dark:text-zinc-300">
              {copy.verdictNotes[response.verdict]}
            </p>
          </div>
        </div>

        <div className="mt-4 flex flex-col gap-2 border-t border-black/[0.07] pt-4 dark:border-zinc-700/60">
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-sm">
            <span className="text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
              {copy.regimeLabel}
            </span>
            <span className="font-semibold text-[#1F1F1F] dark:text-zinc-100">
              {response.regime.label}
            </span>
            {isTreaty && (
              <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-semibold text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300">
                {copy.fields.treatyBadge}
              </span>
            )}
          </div>
          <p className="text-xs leading-relaxed text-[#5F6368] dark:text-zinc-400">
            {copy.overrideNotes[treatyOverride]}
          </p>

          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-sm">
            <span className="text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
              {copy.recommendedPermit}
            </span>
            <span className="font-semibold text-[#1F1F1F] dark:text-zinc-100">
              {response.recommended_permit
                ? permitLabel(response.recommended_permit, lang)
                : "—"}
            </span>
          </div>
        </div>
      </div>

      {/* Non-applicable permits warning callout */}
      {response.non_applicable_permits.length > 0 && (
        <div
          role="alert"
          className="flex items-start gap-3 rounded-2xl border border-amber-300 bg-amber-50 p-4 dark:border-amber-500/30 dark:bg-amber-500/10"
        >
          <svg
            xmlns="http://www.w3.org/2000/svg"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            className="mt-0.5 h-5 w-5 shrink-0 text-amber-600 dark:text-amber-400"
            aria-hidden="true"
          >
            <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" />
            <path d="M12 9v4" />
            <path d="M12 17h.01" />
          </svg>
          <p className="text-sm leading-relaxed text-amber-800 dark:text-amber-200">
            {copy.nonApplicableWarning(
              response.non_applicable_permits.map((p) => permitLabel(p, lang)).join(" ; "),
            )}
          </p>
        </div>
      )}

      <DeterministicChecks response={response} copy={copy} lang={lang} />

      {/* Grounded summary + citations */}
      <div className="flex flex-col gap-4 rounded-2xl border border-black/[0.07] bg-white/80 p-5 backdrop-blur-md sm:p-6 dark:border-zinc-800 dark:bg-zinc-900/70">
        <h3 className="text-sm font-semibold tracking-tight text-[#1F1F1F] dark:text-zinc-100">
          {copy.summaryHeading}
        </h3>
        {response.summary ? (
          <p className="text-sm leading-relaxed text-[#3c4043] dark:text-zinc-300">{response.summary}</p>
        ) : (
          <p className="text-sm leading-relaxed text-[#5F6368] dark:text-zinc-500">{copy.emptySummary}</p>
        )}

        {response.citations.length > 0 && (
          <div className="flex flex-col gap-3 border-t border-black/[0.05] pt-4 dark:border-zinc-800">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-[#5F6368] dark:text-zinc-500">
              {copy.citationsHeading}
            </h4>
            <ol className="flex flex-col gap-2.5">
              {response.citations.map((c) => (
                <li key={c.n} className="flex flex-col gap-0.5 text-xs">
                  <a
                    href={c.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="font-medium text-[#1A56DB] underline decoration-[#1A56DB]/30 underline-offset-2 hover:decoration-[#1A56DB] dark:text-[#8AB4F8] dark:decoration-[#8AB4F8]/30"
                  >
                    [{c.n}] {c.title} ↗
                  </a>
                  <span className="text-[#5F6368] dark:text-zinc-500">
                    {c.ref} · {copy.inForceDate} {c.in_force_date}
                    {c.checked_at && ` · ${copy.checkedAt} ${c.checked_at}`}
                  </span>
                </li>
              ))}
            </ol>
          </div>
        )}

        <p className="text-[11px] text-[#5F6368] dark:text-zinc-500">
          {copy.checkedOn} {response.in_force_as_of}
        </p>

        {/* Verbatim official disclaimer (never reworded, AGENTS.md rule 1) */}
        <p className="rounded-xl bg-black/[0.03] p-3 text-[11px] leading-relaxed text-[#5F6368] dark:bg-zinc-800/60 dark:text-zinc-400">
          {response.disclaimer}
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <CompliancePdfButton response={response} lang={lang} />
        <button
          type="button"
          onClick={onReset}
          className="inline-flex h-10 items-center justify-center rounded-xl px-4 text-sm font-medium text-[#5F6368] transition-colors hover:bg-black/[0.04] hover:text-[#1F1F1F] dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
        >
          + {copy.newCheck}
        </button>
      </div>
    </section>
  );
}
