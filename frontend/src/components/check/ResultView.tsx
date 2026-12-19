"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import type { ReactNode } from "react";

import type { EligibilityResponse, Lang, Verdict } from "../../lib/eligibility";
import { isInternalCitationRef, summarySegments } from "../../lib/eligibility";
import { safeHref } from "../../lib/safe-href";
import { WarningTriangleIcon } from "../icons";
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

const VERDICT_STYLES: Record<Verdict, { tint: string; icon: string }> = {
  eligible: {
    tint: "bg-emerald-50/70 dark:bg-emerald-500/10",
    icon: "bg-emerald-600 dark:bg-emerald-400",
  },
  conditional: {
    tint: "bg-amber-50/70 dark:bg-amber-500/10",
    icon: "bg-amber-600 dark:bg-amber-400",
  },
  ineligible: {
    tint: "bg-red-50/70 dark:bg-red-500/10",
    icon: "bg-red-600 dark:bg-red-400",
  },
  needs_review: {
    tint: "bg-[#E8F0FE]/70 dark:bg-[#1A56DB]/10",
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

/** Amber warning callout (`role="alert"`) with the shared warning-triangle icon. */
function WarningCallout({ children }: { children: ReactNode }) {
  return (
    <div
      role="alert"
      className="flex items-start gap-3 rounded-2xl border border-amber-200 bg-amber-50/70 p-4 dark:border-amber-500/30 dark:bg-amber-500/10"
    >
      <WarningTriangleIcon className="mt-0.5 h-5 w-5 shrink-0 text-amber-600 dark:text-amber-400" />
      {children}
    </div>
  );
}

/**
 * Inline `[n]` citation pills in the exact style of the /ask turn cards
 * (`turn-card.tsx::renderCitations`): 18px mono pills, anchored to their numbered source
 * in SOURCES OFFICIELLES below. Only numbers that exist in `citations` become pills.
 */
function isModifiedClick(e: React.MouseEvent): boolean {
  return e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0;
}

function CitationPills({
  numbers,
  citationsByNumber,
  copy,
}: {
  numbers: number[];
  citationsByNumber: Map<number, { url: string; title: string }>;
  copy: CheckCopy;
}) {
  const shown = numbers.filter((n) => citationsByNumber.has(n));
  if (shown.length === 0) return null;
  return (
    <span className="ml-1 inline-flex flex-wrap items-center gap-0.5 align-baseline">
      {shown.map((n) => {
        const cite = citationsByNumber.get(n);
        const href = cite ? safeHref(cite.url) : null;
        return (
          <a
            key={n}
            href={href ?? `#check-cite-${n}`}
            target={href ? "_blank" : undefined}
            rel={href ? "noopener noreferrer" : undefined}
            title={cite?.title || copy.citationsHeading}
            aria-label={`Source ${n}`}
            onClick={(e) => {
              if (!href || isModifiedClick(e)) return;
              e.preventDefault();
              document
                .getElementById(`check-cite-${n}`)
                ?.scrollIntoView({ behavior: "smooth", block: "center" });
            }}
            className="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-slate-200/80 px-1 font-mono text-[10px] font-semibold leading-none text-slate-700 no-underline transition-colors hover:bg-primary-100 hover:text-primary-800 dark:bg-zinc-800 dark:text-zinc-300 dark:hover:bg-primary-950 dark:hover:text-primary-300"
          >
            {n}
          </a>
        );
      })}
    </span>
  );
}

/**
 * Grounded summary with inline citation pills. Preferred source: the backend's structured
 * `summary_sentences` (per-sentence citation numbers, 1:1 with SOURCES OFFICIELLES).
 * Fallback for older backends: parse the `[n]` markers embedded in `summary`; unknown
 * bracketed text stays verbatim so nothing is silently altered.
 */
function CitedSummary({
  response,
  copy,
}: {
  response: EligibilityResponse;
  copy: CheckCopy;
}) {
  const citationsByNumber = new Map(
    response.citations.map((c) => [c.n, { url: c.url, title: c.title }]),
  );
  return (
    <p className="text-sm leading-relaxed text-[#3c4043] dark:text-zinc-300">
      {response.summary_sentences?.length ? (
        response.summary_sentences.map((sentence, index) => (
          <span key={index}>
            {index > 0 ? " " : ""}
            {sentence.text}
            <CitationPills
              numbers={sentence.citations}
              citationsByNumber={citationsByNumber}
              copy={copy}
            />
          </span>
        ))
      ) : (
        summarySegments(response.summary).map((segment, index) =>
          segment.n !== null && citationsByNumber.has(segment.n) ? (
            <CitationPills
              key={index}
              numbers={[segment.n]}
              citationsByNumber={citationsByNumber}
              copy={copy}
            />
          ) : (
            <span key={index}>{segment.text}</span>
          ),
        )
      )}
    </p>
  );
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
      {/* Verdict & regime card — white/zinc-900 card with a 1px hairline, a subtle
          tinted verdict banner on top, and a clean 2-column regime/permit row. */}
      <div className="overflow-hidden rounded-2xl border border-black/[0.08] bg-white dark:border-zinc-800 dark:bg-zinc-900">
        <div className={`flex items-start gap-4 border-b border-black/[0.06] p-5 sm:p-6 dark:border-zinc-800 ${style.tint}`}>
          <span
            className={`inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-lg font-bold text-white ${style.icon}`}
            aria-hidden="true"
          >
            {VERDICT_GLYPHS[response.verdict]}
          </span>
          <div className="flex min-w-0 flex-col gap-1.5">
            <h2 className="text-xl font-semibold tracking-tight text-[#1F1F1F] dark:text-zinc-50">
              {copy.verdictLabels[response.verdict]}
            </h2>
            <p className="text-sm leading-relaxed text-[#3c4043] dark:text-zinc-300">
              {copy.verdictNotes[response.verdict]}
            </p>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-x-8 gap-y-5 p-5 sm:grid-cols-2 sm:p-6">
          <div className="flex min-w-0 flex-col gap-1.5">
            <span className="text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
              {copy.regimeLabel}
            </span>
            <span className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-[#1F1F1F] dark:text-zinc-100">
                {response.regime.label}
              </span>
              {isTreaty && (
                <span className="rounded-full bg-emerald-100 px-2.5 py-0.5 text-xs font-medium text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300">
                  {copy.fields.treatyBadge}
                </span>
              )}
            </span>
            <p className="text-xs leading-relaxed text-[#5F6368] dark:text-zinc-400">
              {copy.overrideNotes[treatyOverride]}
            </p>
          </div>

          <div className="flex min-w-0 flex-col gap-1.5">
            <span className="text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
              {copy.recommendedPermit}
            </span>
            <span className="font-semibold text-[#1F1F1F] dark:text-zinc-100">
              {response.recommended_permit
                ? permitLabel(response.recommended_permit, lang)
                : "N/A"}
            </span>
          </div>
        </div>
      </div>

      {/* Non-applicable permits warning callout */}
      {response.non_applicable_permits.length > 0 && (
        <WarningCallout>
          <p className="text-sm leading-relaxed text-amber-800 dark:text-amber-200">
            {copy.nonApplicableWarning(
              response.non_applicable_permits.map((p) => permitLabel(p, lang)).join(" ; "),
            )}
          </p>
        </WarningCallout>
      )}

      {/* Regime / unindexed bilateral agreement caveats */}
      {response.caveats && response.caveats.length > 0 && (
        <WarningCallout>
          <ul className="flex flex-col gap-1 text-sm leading-relaxed text-amber-800 dark:text-amber-200">
            {response.caveats.map((caveat, idx) => (
              <li key={idx}>{caveat}</li>
            ))}
          </ul>
        </WarningCallout>
      )}

      <DeterministicChecks response={response} copy={copy} lang={lang} />

      {/* Grounded summary + citations */}
      <div className="flex flex-col gap-4 rounded-2xl border border-black/[0.08] bg-white p-5 sm:p-6 dark:border-zinc-800 dark:bg-zinc-900">
        <h3 className="text-sm font-semibold tracking-tight text-[#1F1F1F] dark:text-zinc-100">
          {copy.summaryHeading}
        </h3>
        {response.summary ? (
          <CitedSummary response={response} copy={copy} />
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
                <li key={c.n} id={`check-cite-${c.n}`} className="flex scroll-mt-24 flex-col gap-0.5 text-xs">
                  <a
                    href={safeHref(c.url) ?? undefined}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="font-medium text-[#1A56DB] underline decoration-[#1A56DB]/30 underline-offset-2 hover:decoration-[#1A56DB] dark:text-[#8AB4F8] dark:decoration-[#8AB4F8]/30"
                  >
                    [{c.n}] {c.title} ↗
                  </a>
                  <span className="text-[#5F6368] dark:text-zinc-500">
                    {/* Internal storage ids (treaty:…, fact_sheet:…, tool:…) are never shown. */}
                    {!isInternalCitationRef(c.ref) && <>{c.ref} · </>}
                    {copy.inForceDate} {c.in_force_date}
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
        <Link
          href="/check"
          prefetch={false}
          onClick={(e) => {
            if (isModifiedClick(e)) return;
            e.preventDefault();
            onReset();
          }}
          className="inline-flex h-10 items-center justify-center rounded-xl px-4 text-sm font-medium text-[#5F6368] no-underline transition-colors hover:bg-black/[0.04] hover:text-[#1F1F1F] dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
        >
          + {copy.newCheck}
        </Link>
      </div>
    </section>
  );
}
