"use client";

import { useEffect, useState } from "react";

import {
  AnswerBlock,
  AnswerSentence,
  AskResponse,
  CommuneOption,
  COPY,
  INLINE_NATIONALITY_ORDER,
  INLINE_PERMIT_TYPES,
  isTreatyNationality,
  JourneyStage,
  Lang,
  Nationality,
  PermitType,
  SourceItem,
} from "./i18n";
import { LocationPicker } from "./location-picker";

import { safeHref } from "../lib/safe-href";
import { ToolCards } from "./tool-cards";

export interface ThreadTurn {
  id: string;
  question: string;
  nationality: Nationality;
  stage: JourneyStage | "";
  location?: CommuneOption | null;
  permitType?: PermitType | "";
  lang: Lang;
  status: "loading" | "done" | "error";
  response?: AskResponse;
  error?: string;
  /** Thumbs feedback the user gave on this turn's answer (POST /feedback). */
  feedback?: "up" | "down" | null;
}

/** Context the user picked in the inline missing-context panel (values default to the
 *  turn's own context, so an untouched field re-sends what was already sent). */
export interface ContextPatch {
  nationality: Nationality;
  permitType: PermitType | "";
  location: CommuneOption | null;
}

const SOURCE_TYPE_DOT: Record<string, string> = {
  law: "bg-primary-500",
  treaty: "bg-emerald-500",
  case_law: "bg-teal-500",
  fact_sheet: "bg-sky-500",
  prefecture: "bg-amber-500",
  tool: "bg-primary-500",
};

const SOURCE_BADGE_STYLES: Record<string, string> = {
  law: "bg-primary-50 text-primary-800 border-primary-200/80 dark:bg-primary-950/60 dark:text-primary-300 dark:border-primary-900/70",
  treaty:
    "bg-emerald-50 text-emerald-800 border-emerald-200/80 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-900/70",
  case_law:
    "bg-teal-50 text-teal-800 border-teal-200/80 dark:bg-teal-950/60 dark:text-teal-300 dark:border-teal-900/70",
  fact_sheet:
    "bg-sky-50 text-sky-800 border-sky-200/80 dark:bg-sky-950/60 dark:text-sky-300 dark:border-sky-900/70",
  prefecture:
    "bg-amber-50 text-amber-800 border-amber-200/80 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-900/70",
  tool: "bg-primary-50 text-primary-800 border-primary-200/80 dark:bg-primary-950/60 dark:text-primary-300 dark:border-primary-900/70",
};

function shortHost(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return "";
  }
}

function capitalizeFirst(text: string): string {
  if (!text) return text;
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Split a source title into its main document name and trailing provision clause
 *  (e.g. "CESEDA, article L421-1" → main "CESEDA", provision "Article L421-1"). */
function splitSourceTitle(title: string): { main: string; provision: string | null } {
  const match = /,\s*((?:protocole,\s*)?(?:(?:article|titre|annexe)\b|art\.).+)$/i.exec(title);
  if (!match) return { main: title, provision: null };
  return {
    main: title.slice(0, match.index).trim(),
    provision: capitalizeFirst(match[1].trim()),
  };
}

function formatCopyText(question: string, res: AskResponse): string {
  const lines: string[] = [`# ${question}`, ""];
  const blocks =
    res.blocks && res.blocks.length > 0
      ? res.blocks
      : [{ heading: null, style: "prose" as const, items: res.sentences }];

  for (const block of blocks) {
    if (block.heading) {
      lines.push(`## ${block.heading}`);
    }
    if (block.style === "list") {
      for (const s of block.items) {
        const cites = s.sources.map((n) => `[${n}]`).join("");
        lines.push(`- ${s.text}${cites ? ` ${cites}` : ""}`);
      }
      lines.push("");
    } else {
      const paragraph = block.items
        .map((s) => {
          const cites = s.sources.map((n) => `[${n}]`).join("");
          return `${s.text}${cites ? ` ${cites}` : ""}`;
        })
        .join(" ");
      lines.push(paragraph, "");
    }
  }

  if (res.sources.length > 0) {
    lines.push("---", "Sources:");
    for (const src of res.sources) {
      lines.push(`[${src.n}] ${src.title} — ${src.url} (${src.in_force_on})`);
    }
  }

  if ((res.links?.length ?? 0) > 0) {
    lines.push("---", COPY[res.lang].handoffLinksHeading);
    for (const link of res.links ?? []) {
      lines.push(`- ${link.label} — ${link.url}`);
    }
  }
  return lines.join("\n").trim();
}

interface TurnCardProps {
  turn: ThreadTurn;
  isLatest: boolean;
  disabled: boolean;
  collapseOfficeCard?: boolean;
  onFollowUp: (question: string) => void;
  onRetry: (turn: ThreadTurn) => void;
  onRerunWithContext: (turn: ThreadTurn, patch: ContextPatch) => void;
  onFeedback?: (turn: ThreadTurn, value: "up" | "down") => void;
}

/** One clickable chip row used by the missing-context panel. */
function ContextChips<T extends string>({
  values,
  selected,
  labels,
  disabled,
  onPick,
}: {
  values: T[];
  selected: T | "";
  labels: Record<T, string>;
  disabled: boolean;
  onPick: (value: T) => void;
}) {
  return (
    <div className="flex flex-wrap gap-1">
      {values.map((value) => {
        const active = selected === value;
        return (
          <button
            key={value}
            type="button"
            disabled={disabled}
            onClick={() => onPick(value)}
            className={`rounded-full px-2.5 py-0.5 text-[11px] transition-colors disabled:opacity-50 ${
              active
                ? "bg-[#E8F0FE] font-medium text-[#174EA6] dark:bg-[#1A56DB]/20 dark:text-[#8AB4F8]"
                : "bg-white text-[#5F6368] hover:bg-black/[0.04] dark:bg-zinc-950 dark:text-zinc-300 dark:hover:bg-zinc-800"
            }`}
          >
            {labels[value]}
          </button>
        );
      })}
    </div>
  );
}

/**
 * Structured context collection: one-click chips that re-run the SAME question with the
 * selected context — no broken intake-question loop. Mounted with a `key` derived from
 * the turn's context, so an in-place re-run (same turn id, new context) remounts the
 * panel and the chips start from the newly provided values.
 */
function MissingContextPanel({
  turn,
  missing,
  disabled,
  uiLang,
  onRerun,
}: {
  turn: ThreadTurn;
  missing: string[];
  disabled: boolean;
  uiLang: Lang;
  onRerun: (patch: ContextPatch) => void;
}) {
  const t = COPY[uiLang];
  const [ctxNationality, setCtxNationality] = useState<Nationality>(turn.nationality);
  const [ctxPermitType, setCtxPermitType] = useState<PermitType | "">(turn.permitType ?? "");
  const [ctxLocation, setCtxLocation] = useState<CommuneOption | null>(turn.location ?? null);

  const rerunReady =
    (missing.includes("nationality") &&
      ctxNationality !== "unknown" &&
      ctxNationality !== turn.nationality) ||
    (missing.includes("permit_type") &&
      ctxPermitType !== "" &&
      ctxPermitType !== (turn.permitType ?? "")) ||
    (missing.includes("city") &&
      (ctxLocation?.code ?? null) !== (turn.location?.code ?? null));

  return (
    <section
      aria-label={t.missingContextHeading}
      className="flex flex-col gap-3 rounded-2xl border border-primary-200/80 bg-primary-50/40 p-4 dark:border-primary-900/60 dark:bg-primary-950/20"
    >
      <div className="flex flex-col gap-1">
        <span className="text-xs font-semibold text-primary-900 dark:text-primary-200">
          {t.missingContextHeading}
        </span>
        <span className="text-[11px] leading-relaxed text-slate-700 dark:text-zinc-400">
          {t.missingContextHint}
        </span>
      </div>

      {missing.includes("permit_type") && (
        <div className="flex flex-col gap-1.5">
          <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
            {t.permitTypeLabel}
          </span>
          <ContextChips
            values={INLINE_PERMIT_TYPES}
            selected={ctxPermitType}
            labels={t.permitTypeOptions}
            disabled={disabled}
            onPick={(pt) => setCtxPermitType((prev) => (prev === pt ? "" : pt))}
          />
        </div>
      )}

      {missing.includes("nationality") && (
        <div className="flex flex-col gap-1.5">
          <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
            {t.nationalityLabel}
          </span>
          {/* "unknown" is excluded: it would re-run the same underspecified query. */}
          <ContextChips
            values={INLINE_NATIONALITY_ORDER}
            selected={ctxNationality === "unknown" ? "" : ctxNationality}
            labels={t.nationalityOptions}
            disabled={disabled}
            onPick={setCtxNationality}
          />
        </div>
      )}

      {missing.includes("city") && (
        <div className="flex flex-col gap-1.5">
          <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
            {t.cityLabel}
          </span>
          <LocationPicker
            lang={uiLang}
            value={ctxLocation}
            disabled={disabled}
            onChange={setCtxLocation}
          />
        </div>
      )}

      <div>
        <button
          type="button"
          onClick={() =>
            onRerun({
              nationality: ctxNationality,
              permitType: ctxPermitType,
              location: ctxLocation,
            })
          }
          disabled={disabled || !rerunReady}
          className="inline-flex items-center gap-1.5 rounded-lg bg-[#1A56DB] px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-[#1E40AF] disabled:cursor-not-allowed disabled:bg-black/[0.06] disabled:text-[#5F6368] dark:disabled:bg-zinc-800 dark:disabled:text-zinc-600"
        >
          <svg
            xmlns="http://www.w3.org/2000/svg"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            className="h-3.5 w-3.5"
            aria-hidden="true"
          >
            <path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" />
            <path d="M3 3v5h5" />
          </svg>
          {t.rerunButton}
        </button>
      </div>
    </section>
  );
}

export function TurnCard({
  turn,
  isLatest,
  disabled,
  collapseOfficeCard = false,
  onFollowUp,
  onRetry,
  onRerunWithContext,
  onFeedback,
}: TurnCardProps) {
  const [activeSource, setActiveSource] = useState<number | null>(null);
  const [showAllSources, setShowAllSources] = useState(false);
  const [copied, setCopied] = useState(false);
  const [loadingStep, setLoadingStep] = useState(0);
  const [slowLoading, setSlowLoading] = useState(false);
  const [officeExpanded, setOfficeExpanded] = useState(false);
  const [noticesOpen, setNoticesOpen] = useState(false);

  const isLoading = turn.status === "loading";

  useEffect(() => {
    if (!isLoading) {
      return;
    }
    const t1 = window.setTimeout(() => setLoadingStep(1), 450);
    const t2 = window.setTimeout(() => setLoadingStep(2), 1200);
    const tSlow = window.setTimeout(() => setSlowLoading(true), 3500);
    return () => {
      window.clearTimeout(t1);
      window.clearTimeout(t2);
      window.clearTimeout(tSlow);
    };
  }, [isLoading]);

  const res = turn.response;
  const uiLang: Lang = res?.lang ?? turn.lang;
  const t = COPY[uiLang];

  const blocks: AnswerBlock[] =
    res && res.blocks && res.blocks.length > 0
      ? res.blocks
      : res
        ? [{ heading: null, style: "prose", items: res.sentences }]
        : [];

  const inspectedSource: SourceItem | undefined =
    activeSource !== null && res ? res.sources.find((s) => s.n === activeSource) : undefined;

  // Official recourse links on handoff cards: strictly https only.
  const recourseLinks = (res?.links ?? []).filter((link) => link.url.startsWith("https://"));

  const followUps: string[] = (() => {
    if (!res || res.kind !== "answer") return [];
    const fromApi = (res.follow_ups ?? []).filter(
      (q) => q.trim().toLowerCase() !== turn.question.trim().toLowerCase(),
    );
    if (fromApi.length > 0) return fromApi.slice(0, 3);
    const stageKey = turn.stage || "default";
    return COPY[res.lang].fallbackFollowUps[stageKey]
      .filter((q) => q.trim().toLowerCase() !== turn.question.trim().toLowerCase())
      .slice(0, 3);
  })();

  // Structured context collection: shown only when the backend says decisive context is
  // missing. Replaces the prose next-question box (both ask for the same thing).
  const missing: string[] = res?.missing_context ?? [];
  const showContextPanel = isLatest && res?.kind === "answer" && missing.length > 0;
  // Remount the panel when the turn's context changes (in-place re-run): the chips then
  // start from the newly provided values.
  const contextKey = `${turn.nationality}|${turn.permitType ?? ""}|${turn.location?.code ?? ""}`;

  function handleCitationClick(n: number) {
    setActiveSource((prev) => (prev === n ? null : n));
  }

  async function handleCopy() {
    if (!res) return;
    try {
      await navigator.clipboard.writeText(formatCopyText(turn.question, res));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard may be unavailable in restricted contexts.
    }
  }

  function renderCitations(sentence: AnswerSentence) {
    if (sentence.sources.length === 0) return null;
    return (
      <span className="ml-1 inline-flex flex-wrap items-center gap-0.5 align-baseline">
        {sentence.sources.map((n) => {
          const selected = activeSource === n;
          return (
            <button
              key={n}
              type="button"
              onClick={() => handleCitationClick(n)}
              aria-label={`Source ${n}`}
              className={`inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full px-1 font-mono text-[10px] font-semibold leading-none transition-colors ${
                selected
                  ? "bg-primary-700 text-white dark:bg-primary-400 dark:text-zinc-950"
                  : "bg-slate-200/80 text-slate-700 hover:bg-primary-100 hover:text-primary-800 dark:bg-zinc-800 dark:text-zinc-300 dark:hover:bg-primary-950 dark:hover:text-primary-300"
              }`}
            >
              {n}
            </button>
          );
        })}
      </span>
    );
  }

  return (
    <article className="animate-turn-in flex flex-col gap-5 border-b border-slate-300/85 pb-8 last:border-b-0 dark:border-zinc-800/70">
      {/* User query heading (Perplexity style) */}
      <header className="flex flex-col gap-2">
        <h2 className="text-xl font-semibold leading-snug tracking-tight text-slate-950 sm:text-2xl dark:text-zinc-50">
          {turn.question}
        </h2>
        {(turn.nationality !== "unknown" ||
          turn.stage !== "" ||
          turn.location ||
          turn.permitType) && (
          <div className="flex flex-wrap items-center gap-1.5">
            {turn.nationality !== "unknown" && (
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                  isTreatyNationality(turn.nationality)
                    ? "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900/70 dark:bg-emerald-950/50 dark:text-emerald-300"
                    : "border-slate-300 bg-white text-slate-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300"
                }`}
              >
                {t.nationalityShort[turn.nationality]}
              </span>
            )}
            {turn.stage !== "" && (
              <span className="inline-flex items-center rounded-full border border-slate-300 bg-white px-2.5 py-0.5 text-[11px] font-medium text-slate-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300">
                {t.stages[turn.stage]}
              </span>
            )}
            {turn.permitType && (
              <span className="inline-flex items-center rounded-full border border-slate-300 bg-white px-2.5 py-0.5 text-[11px] font-medium text-slate-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300">
                {t.permitTypeOptions[turn.permitType]}
              </span>
            )}
            {turn.location && (
              <span className="inline-flex items-center rounded-full border border-primary-200 bg-primary-50 px-2.5 py-0.5 text-[11px] font-medium text-primary-800 dark:border-primary-900/70 dark:bg-primary-950/50 dark:text-primary-300">
                {turn.location.name} ({turn.location.department})
              </span>
            )}
          </div>
        )}
      </header>

      {/* Loading progress rail */}
      {isLoading && (
        <div
          role="status"
          aria-busy="true"
          className="flex flex-col gap-4 rounded-2xl border border-slate-300/90 bg-white p-5 dark:border-zinc-800/80 dark:bg-zinc-900/60"
        >
          <ol className="flex flex-col gap-2.5">
            {t.loadingSteps.map((label, idx) => {
              const done = idx < loadingStep;
              const current = idx === loadingStep;
              return (
                <li
                  key={label}
                  className={`flex items-center gap-2.5 text-xs transition-opacity duration-300 ${
                    done
                      ? "text-slate-700 dark:text-zinc-400"
                      : current
                        ? "font-medium text-slate-900 dark:text-zinc-100"
                        : "text-slate-700 opacity-50 dark:text-zinc-600"
                  }`}
                >
                  <span
                    className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[10px] ${
                      done
                        ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300"
                        : current
                          ? "bg-primary-100 text-primary-700 dark:bg-primary-950 dark:text-primary-300"
                          : "bg-slate-100 text-slate-700 dark:bg-zinc-800 dark:text-zinc-600"
                    }`}
                    aria-hidden="true"
                  >
                    {done ? (
                      "✓"
                    ) : current ? (
                      <span className="relative flex h-2 w-2">
                        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-primary-400 opacity-70" />
                        <span className="relative inline-flex h-2 w-2 rounded-full bg-primary-600 dark:bg-primary-400" />
                      </span>
                    ) : (
                      "•"
                    )}
                  </span>
                  <span>{label}</span>
                </li>
              );
            })}
          </ol>
          {slowLoading && (
            <p className="text-[11px] text-slate-700 dark:text-zinc-400">{t.loadingSlowNote}</p>
          )}
          <div className="flex flex-col gap-2 pt-1">
            <div className="h-2.5 w-11/12 animate-pulse rounded-full bg-slate-200/80 dark:bg-zinc-800" />
            <div className="h-2.5 w-4/5 animate-pulse rounded-full bg-slate-200/80 dark:bg-zinc-800" />
            <div className="h-2.5 w-3/5 animate-pulse rounded-full bg-slate-200/80 dark:bg-zinc-800" />
          </div>
        </div>
      )}

      {/* Error alert */}
      {turn.status === "error" && turn.error && (
        <div
          role="alert"
          className="flex flex-col gap-3 rounded-2xl border border-red-200 bg-red-50/90 p-4 text-sm text-red-900 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-200"
        >
          <p>{turn.error}</p>
          <div>
            <button
              type="button"
              onClick={() => onRetry(turn)}
              disabled={disabled}
              className="rounded-lg border border-red-300 bg-white px-3 py-1.5 text-xs font-medium text-red-800 transition-colors hover:bg-red-100 disabled:opacity-50 dark:border-red-800 dark:bg-red-950 dark:text-red-200 dark:hover:bg-red-900"
            >
              {t.errors.retryButton}
            </button>
          </div>
        </div>
      )}

      {/* Completed answer */}
      {turn.status === "done" && res && (
        <div className="flex flex-col gap-5">
          {res.lang_detected === false && (
            <div
              role="status"
              className="flex items-start gap-2.5 rounded-xl border border-amber-200/80 bg-amber-50/70 px-3.5 py-2.5 text-xs leading-relaxed text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200"
            >
              <svg
                xmlns="http://www.w3.org/2000/svg"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600 dark:text-amber-400"
                aria-hidden="true"
              >
                <circle cx="12" cy="12" r="10" />
                <path d="M12 16v-4" />
                <path d="M12 8h.01" />
              </svg>
              <span>{t.langFallbackNotice}</span>
            </div>
          )}

          {/* Top Sources Strip (Perplexity style) */}
          {res.sources.length > 0 && (
            <section className="flex flex-col gap-2.5" aria-label={t.sourcesHeading}>
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-xs font-semibold text-slate-700 dark:text-zinc-300">
                  <svg
                    xmlns="http://www.w3.org/2000/svg"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    className="h-3.5 w-3.5 text-primary-500"
                    aria-hidden="true"
                  >
                    <path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H19a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H6.5a1 1 0 0 1 0-5H20" />
                  </svg>
                  <span>{t.sourcesHeading}</span>
                  <span className="rounded-full bg-slate-200/80 px-1.5 py-0.5 font-mono text-[10px] font-medium text-slate-700 dark:bg-zinc-800 dark:text-zinc-400">
                    {res.sources.length}
                  </span>
                </div>
                {res.sources.length > 4 && (
                  <button
                    type="button"
                    onClick={() => setShowAllSources((v) => !v)}
                    className="text-xs font-medium text-primary-600 hover:text-primary-700 dark:text-primary-400 dark:hover:text-primary-300"
                  >
                    {showAllSources ? t.hideSources : t.showAllSources(res.sources.length)}
                  </button>
                )}
              </div>

              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
                {(showAllSources ? res.sources : res.sources.slice(0, 4)).map((src) => {
                  const selected = activeSource === src.n;
                  const dotColor = SOURCE_TYPE_DOT[src.source_type] ?? "bg-slate-400";
                  const { main, provision } = splitSourceTitle(src.title);
                  return (
                    <button
                      key={src.n}
                      type="button"
                      onClick={() => handleCitationClick(src.n)}
                      className={`group flex flex-col justify-between gap-2 rounded-xl border p-3 text-left transition-all ${
                        selected
                          ? "border-primary-500 bg-primary-50/70 ring-2 ring-primary-500/20 dark:border-primary-400 dark:bg-primary-950/40"
                          : "border-slate-300 bg-white hover:border-slate-300 hover:bg-white dark:border-zinc-800 dark:bg-zinc-900/70 dark:hover:border-zinc-700 dark:hover:bg-zinc-900"
                      }`}
                    >
                      {provision ? (
                        <>
                          <p className="truncate text-xs font-semibold text-slate-900 dark:text-zinc-100">
                            {provision}
                          </p>
                          <p className="line-clamp-1 text-[11px] leading-snug text-slate-600 dark:text-zinc-400">
                            {main}
                          </p>
                        </>
                      ) : (
                        <p className="line-clamp-2 text-xs font-medium leading-snug text-slate-900 dark:text-zinc-100">
                          {src.title}
                        </p>
                      )}
                      <div className="flex items-center justify-between gap-1.5 text-[11px] text-slate-700 dark:text-zinc-400">
                        <span className="inline-flex items-center gap-1.5 truncate">
                          <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${dotColor}`} aria-hidden="true" />
                          <span className="truncate">
                            {t.sourceTypes[src.source_type] ?? src.source_type}
                          </span>
                        </span>
                        <span className="shrink-0 rounded bg-slate-100 px-1 py-0.5 font-mono text-[10px] font-semibold text-slate-700 dark:bg-zinc-800 dark:text-zinc-300">
                          {src.n}
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>

              {/* Inline Source Inspector when a citation or card is selected */}
              {inspectedSource && (
                <div className="flex flex-col gap-2 rounded-xl border border-primary-200 bg-primary-50/50 p-3.5 text-xs dark:border-primary-900/70 dark:bg-primary-950/30">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-start gap-2">
                      <span className="mt-0.5 shrink-0 rounded-md bg-primary-700 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-white dark:bg-primary-600">
                        {inspectedSource.n}
                      </span>
                      <a
                        href={safeHref(inspectedSource.url) ?? undefined}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="font-semibold leading-snug text-primary-800 underline-offset-2 hover:underline dark:text-primary-300"
                      >
                        {inspectedSource.title}
                        <span className="ml-1 text-[10px] opacity-75" aria-hidden="true">
                          ↗
                        </span>
                      </a>
                    </div>
                    <button
                      type="button"
                      onClick={() => setActiveSource(null)}
                      aria-label="Close source details"
                      className="rounded-md p-1 text-slate-700 hover:bg-primary-100 hover:text-slate-700 dark:hover:bg-primary-900/50 dark:hover:text-zinc-200"
                    >
                      <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="h-4 w-4" aria-hidden="true"><path d="M18 6 6 18" /><path d="m6 6 12 12" /></svg>
                    </button>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-700 dark:text-zinc-400">
                    <span
                      className={`rounded-md border px-1.5 py-0.5 font-medium ${
                        SOURCE_BADGE_STYLES[inspectedSource.source_type] ??
                        "border-slate-300 bg-white text-slate-700 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
                      }`}
                    >
                      {t.sourceTypes[inspectedSource.source_type] ?? inspectedSource.source_type}
                    </span>
                    {inspectedSource.authority === "secondary" && (
                      <span className="rounded-md bg-amber-100 px-1.5 py-0.5 font-medium text-amber-900 dark:bg-amber-950 dark:text-amber-200">
                        {t.secondaryBadge}
                      </span>
                    )}
                    {inspectedSource.rule && (
                      <span className="rounded-md bg-emerald-100 px-1.5 py-0.5 font-medium text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200">
                        {t.verifiedRuleBadge}
                      </span>
                    )}
                    <span>{shortHost(inspectedSource.url)}</span>
                    <span>
                      · {t.inForceOn} {inspectedSource.in_force_on}
                    </span>
                    {inspectedSource.checked_at && (
                      <span>
                        · {t.checkedAt} {inspectedSource.checked_at}
                      </span>
                    )}
                  </div>
                </div>
              )}
            </section>
          )}

          {/* Answer Body */}
          <section
            className={`flex flex-col gap-4 ${
              res.kind === "handoff"
                ? "rounded-2xl border border-amber-300/90 bg-amber-50/70 p-5 dark:border-amber-800/80 dark:bg-amber-950/25"
                : res.kind !== "answer"
                  ? "rounded-2xl border border-slate-300 bg-white p-5 dark:border-zinc-800 dark:bg-zinc-900/50"
                  : ""
            }`}
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-700 dark:text-zinc-300">
                <span
                  className={`h-2 w-2 rounded-full ${
                    res.kind === "answer"
                      ? "bg-primary-500"
                      : res.kind === "handoff"
                        ? "bg-amber-500"
                        : "bg-slate-400"
                  }`}
                  aria-hidden="true"
                />
                {res.kind === "answer" ? t.answerHeading : t.kindLabels[res.kind]}
              </span>
              {res.governing === "agreement" && (
                <span className="rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-800 dark:border-emerald-900/70 dark:bg-emerald-950/60 dark:text-emerald-300">
                  {(res.regime_id && t.governingAgreements[res.regime_id]) || t.governingAgreement}
                </span>
              )}
              {res.model && (
                <span className="rounded-full border border-slate-300/90 bg-slate-50 px-2 py-0.5 font-mono text-[10px] font-medium text-slate-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
                  {res.model}
                </span>
              )}
            </div>

            <div className="flex flex-col gap-4 text-[15px] leading-[1.7] text-slate-800 dark:text-zinc-200">
              {blocks.map((block, bIdx) => (
                <div key={bIdx} className="flex flex-col gap-2">
                  {block.heading && (
                    <h3 className="text-sm font-semibold tracking-tight text-slate-950 dark:text-zinc-50">
                      {block.heading}
                    </h3>
                  )}
                  {block.style === "list" ? (
                    <ul className="flex flex-col gap-2 pl-1">
                      {block.items.map((sentence, sIdx) => (
                        <li key={sIdx} className="flex items-start gap-2.5">
                          <span
                            className="mt-2.5 h-1.5 w-1.5 shrink-0 rounded-full bg-primary-500/80 dark:bg-primary-400/80"
                            aria-hidden="true"
                          />
                          <span>
                            {sentence.text}
                            {renderCitations(sentence)}
                          </span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p>
                      {block.items.map((sentence, sIdx) => (
                        <span key={sIdx}>
                          {sIdx > 0 ? " " : ""}
                          {sentence.text}
                          {renderCitations(sentence)}
                        </span>
                      ))}
                    </p>
                  )}
                </div>
              ))}
            </div>

            {/* Official recourse links (urgent handoffs): maintainer-approved
                institutional resources, https only. */}
            {recourseLinks.length > 0 && (
              <div className="flex flex-col gap-2 rounded-xl border border-amber-300/80 bg-amber-100/50 p-3.5 dark:border-amber-800/70 dark:bg-amber-950/40">
                <span className="text-xs font-semibold text-amber-900 dark:text-amber-200">
                  {t.handoffLinksHeading}
                </span>
                <ul className="flex flex-col gap-1.5 text-[13px] leading-snug">
                  {recourseLinks.map((link) => (
                    <li key={link.url}>
                      <a
                        href={safeHref(link.url) ?? undefined}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="font-medium text-amber-900 underline-offset-2 hover:underline dark:text-amber-200"
                      >
                        {link.label} ↗
                      </a>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {/* Action bar */}
            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => void handleCopy()}
                  className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100 hover:text-slate-900 dark:text-zinc-400 dark:hover:bg-zinc-800/80 dark:hover:text-zinc-100"
                >
                  <svg
                    xmlns="http://www.w3.org/2000/svg"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    className="h-3.5 w-3.5"
                    aria-hidden="true"
                  >
                    <rect width="14" height="14" x="8" y="8" rx="2" ry="2" />
                    <path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" />
                  </svg>
                  {copied ? t.copied : t.copyAnswer}
                </button>
                {res.sources.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setShowAllSources((v) => !v)}
                    className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100 hover:text-slate-900 dark:text-zinc-400 dark:hover:bg-zinc-800/80 dark:hover:text-zinc-100"
                  >
                    {showAllSources ? t.hideSources : t.showAllSources(res.sources.length)}
                  </button>
                )}
                {/* Thumbs feedback on the logged query (POST /feedback) — first vote wins */}
                {onFeedback && res.query_log_id != null && (
                  <>
                    <button
                      type="button"
                      onClick={() => onFeedback(turn, "up")}
                      disabled={disabled || Boolean(turn.feedback)}
                      aria-label={t.feedbackUp}
                      title={t.feedbackUp}
                      aria-pressed={turn.feedback === "up"}
                      className={`inline-flex items-center rounded-lg px-2 py-1 transition-colors hover:bg-slate-100 disabled:cursor-default dark:hover:bg-zinc-800/80 ${
                        turn.feedback === "up"
                          ? "text-[#1A56DB] dark:text-[#8AB4F8]"
                          : "text-slate-500 hover:text-slate-900 dark:text-zinc-500 dark:hover:text-zinc-100"
                      }`}
                    >
                      <svg
                        xmlns="http://www.w3.org/2000/svg"
                        viewBox="0 0 24 24"
                        fill={turn.feedback === "up" ? "currentColor" : "none"}
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        className="h-3.5 w-3.5"
                        aria-hidden="true"
                      >
                        <path d="M7 10v12" />
                        <path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z" />
                      </svg>
                    </button>
                    <button
                      type="button"
                      onClick={() => onFeedback(turn, "down")}
                      disabled={disabled || Boolean(turn.feedback)}
                      aria-label={t.feedbackDown}
                      title={t.feedbackDown}
                      aria-pressed={turn.feedback === "down"}
                      className={`inline-flex items-center rounded-lg px-2 py-1 transition-colors hover:bg-slate-100 disabled:cursor-default dark:hover:bg-zinc-800/80 ${
                        turn.feedback === "down"
                          ? "text-[#1A56DB] dark:text-[#8AB4F8]"
                          : "text-slate-500 hover:text-slate-900 dark:text-zinc-500 dark:hover:text-zinc-100"
                      }`}
                    >
                      <svg
                        xmlns="http://www.w3.org/2000/svg"
                        viewBox="0 0 24 24"
                        fill={turn.feedback === "down" ? "currentColor" : "none"}
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        className="h-3.5 w-3.5"
                        aria-hidden="true"
                      >
                        <path d="M17 14V2" />
                        <path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z" />
                      </svg>
                    </button>
                  </>
                )}
              </div>
              {res.kind === "answer" && res.sources[0]?.in_force_on && (
                <span className="font-mono text-[11px] text-slate-700 dark:text-zinc-500">
                  {t.inForceOn} {res.sources[0].in_force_on}
                </span>
              )}
            </div>

            {/* Expandable full source list with full official metadata (Rule 3) */}
            {showAllSources && res.sources.length > 0 && (
              <ol className="grid grid-cols-1 gap-2 rounded-xl border border-slate-300/90 bg-white/80 p-3 text-xs sm:grid-cols-2 dark:border-zinc-800 dark:bg-zinc-900/50">
                {res.sources.map((src) => (
                  <li
                    key={src.n}
                    className="flex flex-col justify-between gap-1.5 rounded-lg border border-slate-200 bg-slate-50/70 p-3 dark:border-zinc-800/80 dark:bg-zinc-950/50"
                  >
                    <div className="flex items-start gap-2">
                      <span className="mt-0.5 shrink-0 rounded bg-slate-200/80 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-800 dark:bg-zinc-800 dark:text-zinc-200">
                        {src.n}
                      </span>
                      <a
                        href={safeHref(src.url) ?? undefined}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="font-medium leading-snug text-primary-700 hover:underline dark:text-primary-400"
                      >
                        {src.title} ↗
                      </a>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-700 dark:text-zinc-400">
                      <span>{t.sourceTypes[src.source_type] ?? src.source_type}</span>
                      {src.authority === "secondary" && (
                        <span className="rounded bg-amber-100 px-1.5 py-0.5 text-amber-900 dark:bg-amber-950 dark:text-amber-200">
                          {t.secondaryBadge}
                        </span>
                      )}
                      {res.kind === "answer" && (
                        <span>
                          · {t.inForceOn} {src.in_force_on}
                        </span>
                      )}
                      {src.checked_at && (
                        <span>
                          · {t.checkedAt} {src.checked_at}
                        </span>
                      )}
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </section>

          {/* Structured official tool verification cards (Stage 4A) */}
          {res.tool_cards && res.tool_cards.length > 0 && (
            <ToolCards cards={res.tool_cards} lang={uiLang} />
          )}

          {/* Local Prefecture Card (deterministic DINUM API Géo + Annuaire lookup) */}
          {res.local_office && collapseOfficeCard && !officeExpanded && (
            <section
              aria-label={t.localOfficeHeading}
              className="flex items-center justify-between gap-2 rounded-xl border border-primary-200/80 bg-primary-50/40 px-3 py-2 dark:border-primary-900/60 dark:bg-primary-950/20"
            >
              <div className="flex min-w-0 items-center gap-2">
                <span className="shrink-0 rounded-full border border-primary-200 bg-white px-2 py-0.5 text-[10px] font-semibold text-primary-700 dark:border-primary-800 dark:bg-primary-950 dark:text-primary-300">
                  {t.officeTypes[res.local_office.office_type]}
                </span>
                <span className="truncate text-xs font-medium text-slate-950 dark:text-zinc-100">
                  {res.local_office.office_name}
                </span>
                <span className="hidden shrink-0 font-mono text-[10px] text-slate-700 dark:text-zinc-400 sm:inline">
                  {res.local_office.commune_name} ({res.local_office.department})
                </span>
              </div>
              <button
                type="button"
                onClick={() => setOfficeExpanded(true)}
                className="shrink-0 rounded-lg px-2.5 py-1 text-xs font-medium text-primary-700 transition-colors hover:bg-primary-100 dark:text-primary-300 dark:hover:bg-primary-950/50"
              >
                {t.showOfficeDetails}
              </button>
            </section>
          )}
          {res.local_office && (!collapseOfficeCard || officeExpanded) && (
            <section
              aria-label={t.localOfficeHeading}
              className="flex flex-col gap-3 rounded-2xl border border-primary-200/80 bg-primary-50/40 p-4 dark:border-primary-900/60 dark:bg-primary-950/20"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs font-semibold text-primary-900 dark:text-primary-200">
                    {t.localOfficeHeading}
                  </span>
                  <span className="rounded-full border border-primary-200 bg-white px-2 py-0.5 text-[10px] font-semibold text-primary-700 dark:border-primary-800 dark:bg-primary-950 dark:text-primary-300">
                    {t.officeTypes[res.local_office.office_type]}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="font-mono text-[10px] text-slate-700 dark:text-zinc-400">
                    {res.local_office.commune_name} ({res.local_office.department})
                  </span>
                  {collapseOfficeCard && (
                    <button
                      type="button"
                      onClick={() => setOfficeExpanded(false)}
                      className="text-xs font-medium text-primary-700 transition-colors hover:text-primary-800 dark:text-primary-300 dark:hover:text-primary-200"
                    >
                      {t.hideOfficeDetails}
                    </button>
                  )}
                </div>
              </div>

              <div className="flex flex-col gap-1.5 text-xs text-slate-700 dark:text-zinc-300">
                <p className="text-sm font-semibold text-slate-950 dark:text-zinc-50">
                  {res.local_office.office_name}
                </p>
                {res.local_office.address && <p>{res.local_office.address}</p>}
                {res.local_office.phone && (
                  <p className="font-mono text-[11px] text-slate-700 dark:text-zinc-400">
                    {res.local_office.phone}
                  </p>
                )}
                {res.local_office.opening_hours.length > 0 && (
                  <ul className="mt-1 flex flex-col gap-0.5 text-[11px] text-slate-700 dark:text-zinc-400">
                    {res.local_office.opening_hours.map((line) => (
                      <li key={line}>{line}</li>
                    ))}
                  </ul>
                )}
                {res.local_office.opening_hours_note && (
                  <p className="text-[11px] italic text-amber-800 dark:text-amber-300">
                    {res.local_office.opening_hours_note}
                  </p>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2 pt-0.5">
                {res.local_office.appointment_url && (
                  <a
                    href={safeHref(res.local_office.appointment_url) ?? undefined}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 rounded-lg bg-primary-700 px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-primary-800 dark:bg-primary-600 dark:hover:bg-primary-500"
                  >
                    {t.officeAppointment} ↗
                  </a>
                )}
                {res.local_office.website_url && (
                  <a
                    href={safeHref(res.local_office.website_url) ?? undefined}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-50 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:bg-zinc-800"
                  >
                    {t.officeWebsite} ↗
                  </a>
                )}
                <a
                  href={safeHref(res.local_office.service_public_url) ?? undefined}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-primary-700 transition-colors hover:bg-slate-50 dark:border-zinc-700 dark:bg-zinc-900 dark:text-primary-300 dark:hover:bg-zinc-800"
                >
                  {t.officeServicePublic} ↗
                </a>
                {res.local_office.fallback_prefecture && (
                  <a
                    href={
                      safeHref(res.local_office.fallback_prefecture.service_public_url) ?? undefined
                    }
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-[11px] font-medium text-slate-700 underline-offset-2 hover:underline dark:text-zinc-400"
                  >
                    {t.officeFallbackLabel}: {res.local_office.fallback_prefecture.name} ↗
                  </a>
                )}
              </div>

              <p className="text-[10px] text-slate-700 dark:text-zinc-500">
                {t.officeAttribution} · {t.checkedAt} {res.local_office.fetched_at}
              </p>
            </section>
          )}

          {/* Structured missing-context panel: one-click chips that re-run the same
              question with the selected context (no broken intake-question loop). */}
          {showContextPanel && (
            <MissingContextPanel
              key={contextKey}
              turn={turn}
              missing={missing}
              disabled={disabled}
              uiLang={uiLang}
              onRerun={(patch) => onRerunWithContext(turn, patch)}
            />
          )}

          {/* Conversational next-step prompt: hidden when the structured context panel
              already collects the missing variables (no double question). */}
          {isLatest && !res.local_office && res.next_question && !showContextPanel && (
            <div className="rounded-xl border border-primary-200/70 bg-primary-50/40 px-4 py-3 text-xs text-slate-700 dark:border-primary-900/60 dark:bg-primary-950/20 dark:text-zinc-300">
              <p className="leading-relaxed">{res.next_question}</p>
            </div>
          )}

          {/* Legal notices (incl. the "not legal advice" disclaimer, always present
              per Rule 1) collapsed behind a disclosure so they don't repeat visually
              after every message */}
          {res.notices.length > 0 && (
            <div>
              <button
                type="button"
                onClick={() => setNoticesOpen((v) => !v)}
                aria-expanded={noticesOpen}
                className="flex items-center gap-1.5 rounded-full px-2 py-1 text-[11px] font-medium text-slate-500 transition-colors hover:bg-black/[0.04] hover:text-slate-800 dark:text-zinc-500 dark:hover:bg-white/[0.06] dark:hover:text-zinc-200"
              >
                <svg
                  xmlns="http://www.w3.org/2000/svg"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className="h-3.5 w-3.5 shrink-0"
                  aria-hidden="true"
                >
                  <circle cx="12" cy="12" r="10" />
                  <path d="M12 16v-4" />
                  <path d="M12 8h.01" />
                </svg>
                <span>{t.noticesHeading}</span>
                <svg
                  xmlns="http://www.w3.org/2000/svg"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className={`h-3 w-3 shrink-0 transition-transform duration-200 ${noticesOpen ? "rotate-180" : ""}`}
                  aria-hidden="true"
                >
                  <path d="m6 9 6 6 6-6" />
                </svg>
              </button>
              {noticesOpen && (
                <aside className="mt-1 flex items-start gap-2.5 rounded-xl border border-slate-300/85 bg-slate-100 px-3.5 py-2.5 text-xs leading-relaxed text-slate-700 dark:border-zinc-800/70 dark:bg-zinc-900/40 dark:text-zinc-400">
                  <ul className="flex flex-col gap-1">
                    {res.notices.map((notice, idx) => (
                      <li key={idx}>{notice}</li>
                    ))}
                  </ul>
                </aside>
              )}
            </div>
          )}

          {/* Related / Follow-up Questions (Perplexity signature) */}
          {isLatest && followUps.length > 0 && (
            <section className="flex flex-col gap-2 pt-1" aria-label={t.relatedHeading}>
              <div className="flex items-center gap-2 text-xs font-semibold text-slate-700 dark:text-zinc-300">
                <svg
                  xmlns="http://www.w3.org/2000/svg"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className="h-3.5 w-3.5 text-primary-500"
                  aria-hidden="true"
                >
                  <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
                </svg>
                <span>{t.relatedHeading}</span>
              </div>
              <div className="divide-y divide-slate-200/70 rounded-xl border border-slate-300/90 bg-white dark:divide-zinc-800/70 dark:border-zinc-800 dark:bg-zinc-900/50">
                {followUps.map((q) => (
                  <button
                    key={q}
                    type="button"
                    disabled={disabled}
                    onClick={() => onFollowUp(q)}
                    className="group flex w-full items-center justify-between gap-3 px-4 py-3 text-left text-sm text-slate-700 transition-colors first:rounded-t-xl last:rounded-b-xl hover:bg-slate-50 hover:text-primary-700 disabled:opacity-50 dark:text-zinc-300 dark:hover:bg-zinc-800/60 dark:hover:text-primary-300"
                  >
                    <span>{q}</span>
                    <span
                      className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-slate-700 transition-colors group-hover:bg-primary-50 group-hover:text-primary-600 dark:text-zinc-500 dark:group-hover:bg-primary-950 dark:group-hover:text-primary-400"
                      aria-hidden="true"
                    >
                      +
                    </span>
                  </button>
                ))}
              </div>
            </section>
          )}
        </div>
      )}
    </article>
  );
}
