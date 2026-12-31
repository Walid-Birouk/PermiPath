"use client";

import { memo, useEffect, useId, useState } from "react";
import dynamic from "next/dynamic";

import {
  AnswerBlock,
  AnswerSentence,
  AskResponse,
  LegalBrief,
  CommuneOption,
  COPY,
  INLINE_NATIONALITY_ORDER,
  INLINE_PERMIT_TYPES,
  INLINE_STAGES,
  isTreatyNationality,
  JourneyStage,
  Lang,
  nationalityUiEdits,
  Nationality,
  PermitType,
  SourceItem,
} from "./i18n";
import { LocationPicker } from "./location-picker";

import { choicesOverlapStructuredOptions, extractClarifyChoices, formatClarifyReply } from "../lib/orientation";
import { safeHref } from "../lib/safe-href";
import {
  AlertCircleIcon,
  ArrowUpIcon,
  BookOpenIcon,
  CheckIcon,
  ChevronDownIcon,
  CloseIcon,
  CopyIcon,
  MessageSquareIcon,
  ScaleIcon,
  ThumbsDownIcon,
  ThumbsUpIcon,
} from "../components/icons";
import { ToolCards } from "./tool-cards";
import type { StreamBriefEvent, StreamStageEvent } from "../lib/sse";

const BriefPdfButton = dynamic(() => import("../components/BriefPdf"), { ssr: false });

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
  /** The `ui_edits` this turn was run with, so a retry re-sends the same explicit
   *  UI context (profile/frame keys; explicit null clears). */
  uiEdits?: Record<string, unknown>;
  /** Live SSE stage progress while loading (non-persisted). */
  streamStage?: StreamStageEvent;
  /** Deterministic legal brief + tool cards streamed before LLM prose completes. */
  streamBrief?: StreamBriefEvent;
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

function splitNoticeLead(text: string): { lead: string | null; body: string } {
  const match = /[.:](?=\s)/.exec(text);
  if (!match) return { lead: null, body: text };
  const cut = match.index + 1;
  if (cut < 12 || cut > 64) return { lead: null, body: text };
  const rest = text.slice(cut);
  if (rest.trim().length < 16) return { lead: null, body: text };
  return { lead: text.slice(0, cut), body: rest };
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

/** Strip stray trailing slashes so titles like `article 6/` or `France/` render cleanly.
 *  Slash lookalikes (U+2215, U+2044, U+FF0F) are normalised first, and the strip runs after
 *  a trim so trailing whitespace after the slash cannot shield it. */
function cleanSourceTitle(title: string): string {
  return title
    .replace(/[\u2215\u2044\uff0f]/g, "/")
    .trim()
    .replace(/[\s/]+$/, "")
    .trim();
}

function formatCopyText(question: string, res: AskResponse): string {
  const lines: string[] = [`# ${question}`, ""];
  if (res.kind === "answer" && res.summary) {
    for (const para of res.summary
      .split(/\n+/)
      .map((p) => p.trim())
      .filter(Boolean)) {
      lines.push(para, "");
    }
  }
  const blocks =
    res.blocks && res.blocks.length > 0
      ? res.blocks
      : [{ heading: null, style: "prose" as const, items: res.sentences }];

  for (const block of blocks) {
    const items = block.items.filter((s) => s.role !== "clarify");
    if (items.length === 0) continue;
    if (block.heading) {
      lines.push(`## ${block.heading}`);
    }
    if (block.style === "list") {
      for (const s of items) {
        const cites = s.sources.map((n) => `[${n}]`).join("");
        lines.push(`- ${s.text}${cites ? ` ${cites}` : ""}`);
      }
      lines.push("");
    } else {
      const paragraph = items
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
      lines.push(`[${src.n}] ${cleanSourceTitle(src.title)} — ${src.url} (${src.in_force_on})`);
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
  onFollowUp: (
    question: string,
    uiEdits?: Record<string, unknown>,
    pickedLocation?: CommuneOption | null,
  ) => void;
  onRetry: (turn: ThreadTurn) => void;
  onFeedback?: (turn: ThreadTurn, value: "up" | "down") => void;
}

/** Amber "prompt language not detected" notice (lang fallback) shown above the answer. */
function LangFallbackNotice({ text }: { text: string }) {
  return (
    <div
      role="status"
      className="flex items-start gap-2.5 rounded-xl border border-amber-200/80 bg-amber-50/70 px-3.5 py-2.5 text-xs leading-relaxed text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200"
    >
      <AlertCircleIcon className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600 dark:text-amber-400" />
      <span>{text}</span>
    </div>
  );
}

/** Thumbs feedback on the logged query (POST /feedback) — first vote wins. */
function FeedbackButton({
  turn,
  disabled,
  labels,
  onFeedback,
}: {
  turn: ThreadTurn;
  disabled: boolean;
  labels: { up: string; down: string };
  onFeedback: (turn: ThreadTurn, value: "up" | "down") => void;
}) {
  return (
    <>
      <button
        type="button"
        onClick={() => onFeedback(turn, "up")}
        disabled={disabled || Boolean(turn.feedback)}
        aria-label={labels.up}
        title={labels.up}
        aria-pressed={turn.feedback === "up"}
        className={`inline-flex items-center rounded-lg px-2 py-1 transition-colors hover:bg-slate-100 disabled:cursor-default dark:hover:bg-zinc-800/80 ${
          turn.feedback === "up"
            ? "text-[#1A56DB] dark:text-[#8AB4F8]"
            : "text-slate-500 hover:text-slate-900 dark:text-zinc-500 dark:hover:text-zinc-100"
        }`}
      >
        <ThumbsUpIcon
          fill={turn.feedback === "up" ? "currentColor" : "none"}
          className="h-3.5 w-3.5"
        />
      </button>
      <button
        type="button"
        onClick={() => onFeedback(turn, "down")}
        disabled={disabled || Boolean(turn.feedback)}
        aria-label={labels.down}
        title={labels.down}
        aria-pressed={turn.feedback === "down"}
        className={`inline-flex items-center rounded-lg px-2 py-1 transition-colors hover:bg-slate-100 disabled:cursor-default dark:hover:bg-zinc-800/80 ${
          turn.feedback === "down"
            ? "text-[#1A56DB] dark:text-[#8AB4F8]"
            : "text-slate-500 hover:text-slate-900 dark:text-zinc-500 dark:hover:text-zinc-100"
        }`}
      >
        <ThumbsDownIcon
          fill={turn.feedback === "down" ? "currentColor" : "none"}
          className="h-3.5 w-3.5"
        />
      </button>
    </>
  );
}

const OPTION_PILL_CLASS =
  "inline-flex items-center gap-1 rounded-full border border-slate-200/90 bg-white px-3 py-1 text-xs font-medium text-slate-700 transition-colors hover:border-primary-300 hover:bg-primary-50/70 hover:text-primary-800 disabled:opacity-50 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:border-primary-700 dark:hover:bg-primary-950/60 dark:hover:text-primary-300";

const OPTION_PILL_SELECTED_CLASS =
  "inline-flex items-center gap-1 rounded-full border border-primary-500 bg-primary-50 px-3 py-1 text-xs font-semibold text-primary-800 ring-1 ring-primary-500/20 transition-colors disabled:opacity-50 dark:border-primary-400 dark:bg-primary-950/70 dark:text-primary-200 dark:ring-primary-400/25";

/**
 * Unified orientation panel placed at the end of the latest turn.
 * Handles clarifying questions and structured missing-context prompts
 * (permit type, nationality, journey stage, city). When only one option group
 * is shown, clicking a pill submits immediately; when two or more groups are
 * shown, selections are staged so the user can combine multiple answers before
 * sending.
 */
function OrientationPanel({
  clarifyQuestion,
  missing,
  disabled,
  uiLang,
  onFollowUp,
}: {
  clarifyQuestion: string | null;
  missing: string[];
  disabled: boolean;
  uiLang: Lang;
  onFollowUp: (
    question: string,
    uiEdits?: Record<string, unknown>,
    pickedLocation?: CommuneOption | null,
  ) => void;
}) {
  const t = COPY[uiLang];
  const [replyText, setReplyText] = useState("");
  const [selectedChoice, setSelectedChoice] = useState<string | null>(null);
  const [selectedPermit, setSelectedPermit] = useState<PermitType | null>(null);
  const [selectedNationality, setSelectedNationality] = useState<Nationality | null>(null);
  const [selectedStage, setSelectedStage] = useState<JourneyStage | null>(null);
  const [selectedCity, setSelectedCity] = useState<CommuneOption | null>(null);

  const rawChoices = clarifyQuestion ? extractClarifyChoices(clarifyQuestion) : [];
  const hasMissing = missing.length > 0;
  const structuredLabels: string[] = [
    ...(missing.includes("permit_type")
      ? INLINE_PERMIT_TYPES.map((pt) => t.permitTypeOptions[pt])
      : []),
    ...(missing.includes("nationality")
      ? INLINE_NATIONALITY_ORDER.map((nat) => t.nationalityOptions[nat])
      : []),
    ...(missing.includes("stage")
      ? INLINE_STAGES.map((st) => t.stages[st])
      : []),
  ];
  const choices = choicesOverlapStructuredOptions(rawChoices, structuredLabels) ? [] : rawChoices;

  const hasPermitGroup = missing.includes("permit_type");
  const hasNationalityGroup = missing.includes("nationality");
  const hasStageGroup = missing.includes("stage");
  const hasCityGroup = missing.includes("city");
  const groupCount =
    (choices.length > 0 ? 1 : 0) +
    (hasPermitGroup ? 1 : 0) +
    (hasNationalityGroup ? 1 : 0) +
    (hasStageGroup ? 1 : 0) +
    (hasCityGroup ? 1 : 0);
  const isMultiGroup = groupCount > 1;

  const promptText =
    clarifyQuestion ??
    (missing.length === 1 && missing[0] === "nationality"
      ? t.missingContextPrompts.nationality
      : missing.length === 1 && missing[0] === "permit_type"
        ? t.missingContextPrompts.permit_type
        : missing.length === 1 && missing[0] === "stage"
          ? t.missingContextPrompts.stage
          : missing.length === 1 && missing[0] === "city"
            ? t.missingContextPrompts.city
            : t.missingContextPrompts.multi);

  const showGroupLabels = choices.length > 0 || missing.length > 1;

  const selectedCount =
    (selectedChoice ? 1 : 0) +
    (selectedPermit ? 1 : 0) +
    (selectedNationality ? 1 : 0) +
    (selectedStage ? 1 : 0) +
    (selectedCity ? 1 : 0);

  function resetSelections() {
    setReplyText("");
    setSelectedChoice(null);
    setSelectedPermit(null);
    setSelectedNationality(null);
    setSelectedStage(null);
    setSelectedCity(null);
  }

  function submitChoice(
    label: string,
    uiEdits?: Record<string, unknown>,
    pickedLocation?: CommuneOption | null,
  ) {
    const extra = replyText.trim();
    const combined = extra ? `${label} · ${extra}` : label;
    const formatted = formatClarifyReply(combined, t.clarifyPrefix, true);
    if (!formatted || disabled) return;
    resetSelections();
    onFollowUp(formatted, uiEdits, pickedLocation);
  }

  function submitStaged() {
    if (disabled) return;
    const labels: string[] = [];
    const edits: Record<string, unknown> = {};
    if (selectedChoice) {
      labels.push(selectedChoice);
    }
    if (selectedPermit) {
      labels.push(t.permitTypeOptions[selectedPermit]);
      edits.current_permit = selectedPermit;
    }
    if (selectedNationality) {
      labels.push(t.nationalityOptions[selectedNationality]);
      Object.assign(edits, nationalityUiEdits(selectedNationality));
    }
    if (selectedStage) {
      labels.push(t.stages[selectedStage]);
      edits.stage = selectedStage;
    }
    if (selectedCity) {
      labels.push(`${selectedCity.name} (${selectedCity.department})`);
      edits.commune_code = selectedCity.code;
    }
    const extra = replyText.trim();
    if (extra) {
      labels.push(extra);
    }
    if (labels.length === 0) return;
    const raw = labels.join(" · ");
    const formatted = formatClarifyReply(raw, t.clarifyPrefix, selectedCount > 0);
    if (!formatted) return;
    const picked = selectedCity;
    resetSelections();
    onFollowUp(formatted, Object.keys(edits).length > 0 ? edits : undefined, picked ?? undefined);
  }

  const canSubmit = !disabled && (selectedCount > 0 || replyText.trim().length > 0);

  return (
    <section
      aria-label={t.clarifyLabel}
      className="flex flex-col gap-3 rounded-xl border border-primary-200/75 bg-gradient-to-b from-primary-50/35 to-white p-4 dark:border-primary-900/50 dark:from-primary-950/20 dark:to-zinc-900/40"
    >
      <div className="flex items-center gap-2">
        <span
          className="h-1.5 w-1.5 shrink-0 rounded-full bg-primary-500 dark:bg-primary-400"
          aria-hidden="true"
        />
        <span className="text-xs font-semibold text-slate-900 dark:text-zinc-100">
          {t.clarifyLabel}
        </span>
      </div>

      <p className="text-[13.5px] leading-relaxed text-slate-800 dark:text-zinc-200">
        {promptText}
      </p>

      {choices.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {choices.map((choice) => {
            const active = isMultiGroup && selectedChoice === choice;
            return (
              <button
                key={choice}
                type="button"
                disabled={disabled}
                aria-pressed={isMultiGroup ? active : undefined}
                onClick={() => {
                  if (isMultiGroup) {
                    setSelectedChoice((prev) => (prev === choice ? null : choice));
                  } else {
                    submitChoice(choice);
                  }
                }}
                className={active ? OPTION_PILL_SELECTED_CLASS : OPTION_PILL_CLASS}
              >
                {active && <CheckIcon className="h-3 w-3 shrink-0" />}
                {choice}
              </button>
            );
          })}
        </div>
      )}

      {hasMissing && (
        <div
          className={`flex flex-col gap-2.5 ${
            choices.length > 0
              ? "border-t border-slate-200/70 pt-2.5 dark:border-zinc-800/70"
              : ""
          }`}
        >
          {hasPermitGroup && (
            <div className="flex flex-col gap-1.5">
              {showGroupLabels && (
                <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
                  {t.permitTypeLabel}
                </span>
              )}
              <div className="flex flex-wrap gap-1.5">
                {INLINE_PERMIT_TYPES.map((pt) => {
                  const active = isMultiGroup && selectedPermit === pt;
                  return (
                    <button
                      key={pt}
                      type="button"
                      disabled={disabled}
                      aria-pressed={isMultiGroup ? active : undefined}
                      onClick={() => {
                        if (isMultiGroup) {
                          setSelectedPermit((prev) => (prev === pt ? null : pt));
                        } else {
                          submitChoice(t.permitTypeOptions[pt], { current_permit: pt });
                        }
                      }}
                      className={active ? OPTION_PILL_SELECTED_CLASS : OPTION_PILL_CLASS}
                    >
                      {active && <CheckIcon className="h-3 w-3 shrink-0" />}
                      {t.permitTypeOptions[pt]}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {hasNationalityGroup && (
            <div className="flex flex-col gap-1.5">
              {showGroupLabels && (
                <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
                  {t.nationalityLabel}
                </span>
              )}
              <div className="flex flex-wrap gap-1.5">
                {INLINE_NATIONALITY_ORDER.map((nat) => {
                  const active = isMultiGroup && selectedNationality === nat;
                  return (
                    <button
                      key={nat}
                      type="button"
                      disabled={disabled}
                      aria-pressed={isMultiGroup ? active : undefined}
                      onClick={() => {
                        if (isMultiGroup) {
                          setSelectedNationality((prev) => (prev === nat ? null : nat));
                        } else {
                          submitChoice(t.nationalityOptions[nat], nationalityUiEdits(nat));
                        }
                      }}
                      className={active ? OPTION_PILL_SELECTED_CLASS : OPTION_PILL_CLASS}
                    >
                      {active && <CheckIcon className="h-3 w-3 shrink-0" />}
                      {t.nationalityOptions[nat]}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {hasStageGroup && (
            <div className="flex flex-col gap-1.5">
              {showGroupLabels && (
                <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
                  {t.stageLabel}
                </span>
              )}
              <div className="flex flex-wrap gap-1.5">
                {INLINE_STAGES.map((st) => {
                  const active = isMultiGroup && selectedStage === st;
                  return (
                    <button
                      key={st}
                      type="button"
                      disabled={disabled}
                      aria-pressed={isMultiGroup ? active : undefined}
                      onClick={() => {
                        if (isMultiGroup) {
                          setSelectedStage((prev) => (prev === st ? null : st));
                        } else {
                          submitChoice(t.stages[st], { stage: st });
                        }
                      }}
                      className={active ? OPTION_PILL_SELECTED_CLASS : OPTION_PILL_CLASS}
                    >
                      {active && <CheckIcon className="h-3 w-3 shrink-0" />}
                      {t.stages[st]}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {hasCityGroup && (
            <div className="flex flex-col gap-1.5">
              {showGroupLabels && (
                <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
                  {t.cityLabel}
                </span>
              )}
              <LocationPicker
                lang={uiLang}
                value={isMultiGroup ? selectedCity : null}
                disabled={disabled}
                onChange={(commune) => {
                  if (isMultiGroup) {
                    setSelectedCity(commune);
                  } else if (commune) {
                    submitChoice(
                      `${commune.name} (${commune.department})`,
                      { commune_code: commune.code },
                      commune,
                    );
                  }
                }}
              />
            </div>
          )}
        </div>
      )}

      {isMultiGroup && selectedCount === 0 && (
        <p className="text-[11px] text-slate-500 dark:text-zinc-400">{t.clarifyMultiHint}</p>
      )}

      {isMultiGroup && selectedCount > 0 && (
        <div className="flex items-center justify-end">
          <button
            type="button"
            disabled={disabled}
            onClick={submitStaged}
            className="inline-flex items-center gap-1.5 rounded-lg bg-primary-600 px-3 py-1.5 text-xs font-medium text-white shadow-xs transition-colors hover:bg-primary-700 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-primary-500 dark:hover:bg-primary-400"
          >
            <span>{t.clarifySubmitSelected(selectedCount)}</span>
            <ArrowUpIcon className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      <form
        onSubmit={(e) => {
          e.preventDefault();
          submitStaged();
        }}
        className="pp-field flex items-center gap-1.5 rounded-lg border border-slate-200/90 bg-white px-2.5 py-1.5 transition-all focus-within:border-[#1A56DB] focus-within:ring-[3px] focus-within:ring-[#1A56DB]/15 dark:border-zinc-700/80 dark:bg-zinc-950/70 dark:focus-within:border-[#8AB4F8]/70 dark:focus-within:ring-[#8AB4F8]/20"
      >
        <input
          type="text"
          value={replyText}
          onChange={(e) => setReplyText(e.target.value)}
          disabled={disabled}
          placeholder={t.clarifyReplyPlaceholder}
          aria-label={t.clarifyReplyPlaceholder}
          className="min-w-0 flex-1 bg-transparent text-xs text-slate-900 placeholder:text-slate-400 focus:outline-none disabled:opacity-50 dark:text-zinc-100 dark:placeholder:text-zinc-500"
        />
        <button
          type="submit"
          disabled={!canSubmit}
          aria-label={t.clarifySend}
          title={t.clarifySend}
          className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-primary-600 text-white transition-colors hover:bg-primary-700 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-400 dark:bg-primary-500 dark:hover:bg-primary-400 dark:disabled:bg-zinc-800 dark:disabled:text-zinc-600"
        >
          <ArrowUpIcon className="h-3.5 w-3.5" />
        </button>
      </form>
    </section>
  );
}


/** True when the user triggers native link opening (middle-click / Mouse 3, Ctrl/Cmd/Shift/Alt+click). */
function isModifiedClick(e: React.MouseEvent): boolean {
  return e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0;
}

const BRIEF_STATUS_BADGE: Record<string, string> = {
  meets:
    "bg-emerald-100 text-emerald-800 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-900/70",
  fails:
    "bg-rose-100 text-rose-800 border-rose-200 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-900/70",
  not_applicable:
    "bg-slate-100 text-slate-600 border-slate-200 dark:bg-zinc-800 dark:text-zinc-400 dark:border-zinc-700",
  info: "bg-primary-50 text-primary-800 border-primary-200 dark:bg-primary-950/50 dark:text-primary-300 dark:border-primary-900/60",
};

function LegalBriefStrip({
  brief,
  lang,
  defaultOpen = true,
  sources,
  onSelectSource,
}: {
  brief: LegalBrief;
  lang: Lang;
  defaultOpen?: boolean;
  sources?: SourceItem[];
  onSelectSource?: (n: number) => void;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const factsPanelId = useId();
  const t = COPY[lang];
  const hasFacts = brief.verified_facts.length > 0;
  if (!hasFacts && brief.governing_regime.exclusivity === "general") {
    return null;
  }
  const regimeLabel =
    t.governingAgreements[brief.governing_regime.id] ?? brief.governing_regime.label;

  return (
    <section
      aria-label={t.briefHeading}
      className="flex flex-col gap-2 rounded-xl border border-slate-200/80 bg-slate-50/50 p-2.5 sm:gap-2.5 sm:p-3 dark:border-zinc-800/75 dark:bg-zinc-900/35"
    >
      {hasFacts ? (
        <>
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            aria-controls={factsPanelId}
            className="flex w-full items-center justify-between gap-2 text-left"
          >
            <div className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-1">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-700 dark:text-zinc-300">
                {t.briefHeading}
              </span>
              <span className="text-[11px] text-slate-500 dark:text-zinc-400">
                · {t.briefFactCount(brief.verified_facts.length)}
              </span>
              <span className="rounded-full border border-emerald-200/80 bg-emerald-50/80 px-2 py-0.5 text-[10.5px] font-medium text-emerald-800 dark:border-emerald-900/70 dark:bg-emerald-950/50 dark:text-emerald-300">
                {regimeLabel}
              </span>
            </div>
            <span className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium text-slate-500 dark:text-zinc-400">
              <span>{open ? t.collapseLabel : t.expandLabel}</span>
              <ChevronDownIcon
                className={`h-3.5 w-3.5 transition-transform duration-200 ${
                  open ? "rotate-180" : ""
                }`}
              />
            </span>
          </button>
          {open && (
            <div id={factsPanelId} className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {brief.verified_facts.map((fact, idx) => (
                <div
                  key={`${fact.label}-${idx}`}
                  className="flex items-start justify-between gap-2 rounded-lg border border-slate-200/75 bg-white px-3 py-2 text-xs dark:border-zinc-800/80 dark:bg-zinc-900/70"
                >
                  <div className="flex min-w-0 flex-col gap-0.5">
                    <span className="text-[11px] text-slate-600 dark:text-zinc-400">
                      {fact.label}
                    </span>
                    <span className="font-semibold text-slate-900 dark:text-zinc-100">
                      {fact.value}
                    </span>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <span
                      className={`rounded-md border px-1.5 py-0.5 text-[10px] font-semibold ${
                        BRIEF_STATUS_BADGE[fact.status] ?? BRIEF_STATUS_BADGE.info
                      }`}
                    >
                      {t.briefStatusLabels[fact.status] ?? fact.status}
                    </span>
                    {fact.source != null && onSelectSource && (() => {
                      const src = sources?.find((s) => s.n === fact.source);
                      const href = src ? safeHref(src.url) : null;
                      const badgeClass =
                        "rounded bg-slate-100 px-1 py-0.5 font-mono text-[10px] font-semibold text-slate-700 no-underline hover:bg-primary-100 hover:text-primary-800 dark:bg-zinc-800 dark:text-zinc-300";
                      if (href) {
                        return (
                          <a
                            href={href}
                            target="_blank"
                            rel="noopener noreferrer"
                            title={src ? cleanSourceTitle(src.title) : undefined}
                            onClick={(e) => {
                              if (isModifiedClick(e)) return;
                              e.preventDefault();
                              onSelectSource(fact.source!);
                            }}
                            className={badgeClass}
                          >
                            {fact.source}
                          </a>
                        );
                      }
                      return (
                        <button
                          type="button"
                          onClick={() => onSelectSource(fact.source!)}
                          className={badgeClass}
                        >
                          {fact.source}
                        </button>
                      );
                    })()}
                  </div>
                </div>
              ))}
            </div>
          )}
        </>
      ) : (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-600 dark:text-zinc-400">
            {t.briefHeading}
          </span>
          <span className="rounded-full border border-emerald-200/80 bg-emerald-50/80 px-2.5 py-0.5 text-[11px] font-medium text-emerald-800 dark:border-emerald-900/70 dark:bg-emerald-950/50 dark:text-emerald-300">
            {regimeLabel}
          </span>
        </div>
      )}
    </section>
  );
}

const STREAM_PROGRESS: Record<StreamStageEvent["step"], number> = {
  routing: 22,
  extracting: 42,
  retrieving: 64,
  drafting: 82,
  verifying: 94,
};

/** Live progress card while a turn is running or waiting on a Render cold start. */
function TurnLoadingCard({
  uiLang,
  streamStage,
  streamBrief,
}: {
  uiLang: Lang;
  streamStage?: StreamStageEvent;
  streamBrief?: StreamBriefEvent;
}) {
  const [loadingStep, setLoadingStep] = useState(0);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const t = COPY[uiLang];

  useEffect(() => {
    const t1 = window.setTimeout(() => setLoadingStep(1), 900);
    const t2 = window.setTimeout(() => setLoadingStep(2), 2400);
    const t3 = window.setTimeout(() => setLoadingStep(3), 4200);
    const tick = window.setInterval(() => setElapsedSeconds((s) => s + 1), 1000);
    return () => {
      window.clearTimeout(t1);
      window.clearTimeout(t2);
      window.clearTimeout(t3);
      window.clearInterval(tick);
    };
  }, []);

  const progressPct = streamStage
    ? STREAM_PROGRESS[streamStage.step]
    : [18, 36, 54, 70][Math.min(loadingStep, 3)];
  const showColdStartHint = elapsedSeconds >= 6 && !streamBrief;
  const tipIndex = Math.floor(Math.max(0, elapsedSeconds - 6) / 6) % t.loadingTips.length;

  return (
    <div
      role="status"
      aria-busy="true"
      className="flex flex-col gap-3 rounded-2xl border border-slate-200/80 bg-white/85 px-4 py-3.5 sm:px-5 sm:py-4 dark:border-zinc-800/80 dark:bg-zinc-900/50"
    >
      <div
        className="h-1 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-zinc-800"
        aria-hidden="true"
      >
        <div
          className="h-full rounded-full bg-primary-500/80 transition-[width] duration-700 ease-out dark:bg-primary-400/80"
          style={{ width: `${progressPct}%` }}
        />
      </div>
      <div className="flex items-center justify-between gap-2 text-sm text-slate-700 dark:text-zinc-300">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="relative flex h-2.5 w-2.5 shrink-0" aria-hidden="true">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-primary-400 opacity-70" />
            <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-primary-600 dark:bg-primary-400" />
          </span>
          <span className="truncate font-medium">
            {streamStage
              ? `${t.streamStages[streamStage.step]}${
                  streamStage.regime_label ? ` (${streamStage.regime_label})` : ""
                }`
              : t.loadingSteps[Math.min(loadingStep, t.loadingSteps.length - 1)]}
          </span>
        </div>
        {elapsedSeconds >= 3 && (
          <span className="shrink-0 font-mono text-[11px] text-slate-400 dark:text-zinc-500">
            {elapsedSeconds}s
          </span>
        )}
      </div>
      {showColdStartHint && (
        <div className="flex flex-col gap-1.5 rounded-xl border border-slate-200/75 bg-slate-50/75 px-3 py-2 text-xs leading-relaxed dark:border-zinc-800/75 dark:bg-zinc-950/40">
          <p className="font-medium text-amber-800 dark:text-amber-300">{t.loadingSlowNote}</p>
          <p className="text-slate-600 dark:text-zinc-400">{t.loadingTips[tipIndex]}</p>
        </div>
      )}
      {streamBrief && (
        <div className="flex flex-col gap-2.5 pt-1">
          <LegalBriefStrip brief={streamBrief.brief} lang={uiLang} defaultOpen={true} />
          {streamBrief.tool_cards.length > 0 && (
            <ToolCards cards={streamBrief.tool_cards} lang={uiLang} />
          )}
        </div>
      )}
      <div className="flex flex-col gap-2 pt-0.5">
        <div className="h-2 w-11/12 animate-pulse rounded-full bg-slate-200/70 dark:bg-zinc-800" />
        <div className="h-2 w-3/4 animate-pulse rounded-full bg-slate-200/70 dark:bg-zinc-800" />
      </div>
    </div>
  );
}

export const TurnCard = memo(function TurnCard({
  turn,
  isLatest,
  disabled,
  collapseOfficeCard = false,
  onFollowUp,
  onRetry,
  onFeedback,
}: TurnCardProps) {
  const [activeSource, setActiveSource] = useState<number | null>(null);
  const [showAllSources, setShowAllSources] = useState(false);
  const [mobileSourcesOpen, setMobileSourcesOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const [officeExpanded, setOfficeExpanded] = useState(false);
  const [noticesOpen, setNoticesOpen] = useState(false);
  const [legalBasisOpen, setLegalBasisOpen] = useState(true);
  const mobileSourcesId = useId();
  const noticesPanelId = useId();
  const legalBasisPanelId = useId();

  const isLoading = turn.status === "loading";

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

  // Separate non-claim roles so coverage gaps render calmly near the bottom and
  // precision questions live inside the interactive orientation panel at the end.
  const gapSentences: AnswerSentence[] = (res?.sentences ?? []).filter((s) => s.role === "gap");
  const clarifySentence: AnswerSentence | undefined = (res?.sentences ?? []).find(
    (s) => s.role === "clarify",
  );
  const missing: string[] = res?.missing_context ?? [];
  const orientationQuestion: string | null =
    clarifySentence?.text ??
    (missing.length === 0 && !res?.local_office ? (res?.next_question ?? null) : null);
  const showOrientationPanel =
    isLatest &&
    (res?.kind === "answer" || res?.kind === "abstain") &&
    (Boolean(orientationQuestion) || missing.length > 0);
  const contextKey = `${turn.nationality}|${turn.permitType ?? ""}|${turn.stage}|${turn.location?.code ?? ""}|${orientationQuestion ?? ""}`;

  // Derive per-turn header pills from the live SSE brief (mid-stream) or the completed
  // response — never stamp the previous turn's stale regime/permit onto a loading query.
  const resolvedRegimeId: string | null =
    res?.brief?.governing_regime.id ??
    res?.derived?.effective_regime_id ??
    res?.regime_id ??
    turn.streamBrief?.brief.governing_regime.id ??
    turn.streamStage?.regime_id ??
    null;

  const regimePill: { label: string; tone: "treaty" | "eu" | "general" } | null = (() => {
    if (isLoading && !turn.streamBrief && !turn.streamStage?.regime_id) return null;
    if (
      resolvedRegimeId === "algerian_1968" ||
      resolvedRegimeId === "tunisian_1988" ||
      resolvedRegimeId === "moroccan_1987"
    ) {
      return {
        label: t.regimeShortLabels[resolvedRegimeId] ?? resolvedRegimeId,
        tone: "treaty",
      };
    }
    if (resolvedRegimeId === "eu_eea_swiss") {
      return { label: t.regimeShortLabels.eu_eea_swiss, tone: "eu" };
    }
    if (
      res &&
      (res.state?.frame?.subject_regime_override === "general" ||
        Boolean(res.state?.frame?.subject_nationality_iso) ||
        res.derived?.nationality_label === "other" ||
        turn.nationality === "other")
    ) {
      return { label: t.regimeShortLabels.general, tone: "general" };
    }
    if (!isLoading && turn.nationality !== "unknown") {
      return {
        label: t.nationalityShort[turn.nationality],
        tone:
          turn.nationality === "eu_eea"
            ? "eu"
            : isTreatyNationality(turn.nationality)
              ? "treaty"
              : "general",
      };
    }
    return null;
  })();

  const resolvedStage: JourneyStage | "" = isLoading
    ? ""
    : ((res?.state?.frame?.stage as JourneyStage | null | undefined) ?? turn.stage ?? "");

  const resolvedPermit: PermitType | "" = isLoading
    ? ""
    : ((res?.state?.frame?.subject_permit as PermitType | null | undefined) ??
      (res?.state?.profile?.current_permit as PermitType | null | undefined) ??
      turn.permitType ??
      "");

  const resolvedCityLabel: string | null = isLoading
    ? null
    : res?.local_office
      ? `${res.local_office.commune_name} (${res.local_office.department})`
      : res?.derived?.commune_name
        ? res.derived.department_code
          ? `${res.derived.commune_name} (${res.derived.department_code})`
          : res.derived.commune_name
        : turn.location
          ? `${turn.location.name} (${turn.location.department})`
          : null;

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
      <span className="ml-1 inline-flex flex-wrap items-center gap-1 align-baseline">
        {sentence.sources.map((n) => {
          const selected = activeSource === n;
          const src = res?.sources.find((s) => s.n === n);
          const href = src ? safeHref(src.url) : null;
          const pillClass = `inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full px-1 font-mono text-[10px] font-semibold leading-none no-underline transition-colors ${
            selected
              ? "bg-primary-700 text-white dark:bg-primary-400 dark:text-zinc-950"
              : "bg-slate-200/80 text-slate-700 hover:bg-primary-100 hover:text-primary-800 dark:bg-zinc-800 dark:text-zinc-300 dark:hover:bg-primary-950 dark:hover:text-primary-300"
          }`;
          if (href) {
            return (
              <a
                key={n}
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                title={src ? cleanSourceTitle(src.title) : undefined}
                aria-label={`Source ${n}`}
                onClick={(e) => {
                  if (isModifiedClick(e)) return;
                  e.preventDefault();
                  handleCitationClick(n);
                }}
                className={pillClass}
              >
                {n}
              </a>
            );
          }
          return (
            <button
              key={n}
              type="button"
              onClick={() => handleCitationClick(n)}
              aria-label={`Source ${n}`}
              className={pillClass}
            >
              {n}
            </button>
          );
        })}
      </span>
    );
  }

  return (
    <article className="animate-turn-in flex flex-col gap-4 border-b border-slate-300/85 pb-6 last:border-b-0 sm:gap-5 sm:pb-8 dark:border-zinc-800/70">
      {/* User query heading (Perplexity style) */}
      <header className="flex flex-col gap-2">
        <h2 className="text-lg font-semibold leading-snug tracking-tight text-slate-950 sm:text-2xl dark:text-zinc-50">
          {turn.question}
        </h2>
        {(regimePill || resolvedStage !== "" || resolvedPermit !== "" || resolvedCityLabel) && (
          <div className="flex flex-wrap items-center gap-1.5">
            {regimePill && (
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                  regimePill.tone === "treaty"
                    ? "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900/70 dark:bg-emerald-950/50 dark:text-emerald-300"
                    : regimePill.tone === "eu"
                      ? "border-sky-200 bg-sky-50 text-sky-800 dark:border-sky-900/70 dark:bg-sky-950/50 dark:text-sky-300"
                      : "border-slate-300 bg-white text-slate-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300"
                }`}
              >
                {regimePill.label}
              </span>
            )}
            {resolvedStage !== "" && (
              <span className="inline-flex items-center rounded-full border border-slate-300 bg-white px-2.5 py-0.5 text-[11px] font-medium text-slate-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300">
                {t.stages[resolvedStage]}
              </span>
            )}
            {resolvedPermit !== "" && (
              <span className="inline-flex items-center rounded-full border border-slate-300 bg-white px-2.5 py-0.5 text-[11px] font-medium text-slate-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300">
                {t.permitTypeOptions[resolvedPermit]}
              </span>
            )}
            {resolvedCityLabel && (
              <span className="inline-flex items-center rounded-full border border-primary-200 bg-primary-50 px-2.5 py-0.5 text-[11px] font-medium text-primary-800 dark:border-primary-900/70 dark:bg-primary-950/50 dark:text-primary-300">
                {resolvedCityLabel}
              </span>
            )}
          </div>
        )}
      </header>

      {/* Live loading & cold-start progress indicator */}
      {isLoading && (
        <TurnLoadingCard
          uiLang={uiLang}
          streamStage={turn.streamStage}
          streamBrief={turn.streamBrief}
        />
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
        <div className="flex flex-col gap-4 sm:gap-5">
          {res.lang_detected === false && <LangFallbackNotice text={t.langFallbackNotice} />}

          {/* Top Sources Strip: collapsed to 1-tap toggle bar on phones, grid on desktop */}
          {res.sources.length > 0 && (
            <section className="flex flex-col gap-2 sm:gap-2.5" aria-label={t.sourcesHeading}>
              <button
                type="button"
                onClick={() => setMobileSourcesOpen((v) => !v)}
                aria-expanded={mobileSourcesOpen}
                aria-controls={mobileSourcesId}
                className="flex w-full items-center justify-between gap-2 rounded-xl border border-slate-200/85 bg-white/90 px-3 py-2 text-left transition-colors hover:bg-slate-50 sm:hidden dark:border-zinc-800 dark:bg-zinc-900/60 dark:hover:bg-zinc-900"
              >
                <span className="flex min-w-0 items-center gap-2 text-xs font-semibold text-slate-700 dark:text-zinc-300">
                  <BookOpenIcon className="h-3.5 w-3.5 shrink-0 text-primary-500" />
                  <span>{t.sourcesHeading}</span>
                  <span className="rounded-full bg-slate-200/80 px-1.5 py-0.5 font-mono text-[10px] font-medium text-slate-700 dark:bg-zinc-800 dark:text-zinc-400">
                    {res.sources.length}
                  </span>
                  <span className="flex items-center gap-1" aria-hidden="true">
                    {res.sources.slice(0, 4).map((src) => (
                      <span
                        key={src.n}
                        className={`h-1.5 w-1.5 rounded-full ${SOURCE_TYPE_DOT[src.source_type] ?? "bg-slate-400"}`}
                      />
                    ))}
                  </span>
                </span>
                <span className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium text-slate-500 dark:text-zinc-400">
                  <span>{mobileSourcesOpen ? t.collapseLabel : t.expandLabel}</span>
                  <ChevronDownIcon
                    className={`h-3.5 w-3.5 transition-transform duration-200 ${
                      mobileSourcesOpen ? "rotate-180" : ""
                    }`}
                  />
                </span>
              </button>

              <div className="hidden items-center justify-between gap-2 sm:flex">
                <div className="flex items-center gap-2 text-xs font-semibold text-slate-700 dark:text-zinc-300">
                  <BookOpenIcon className="h-3.5 w-3.5 text-primary-500" />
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

              <div
                id={mobileSourcesId}
                className={`${mobileSourcesOpen ? "grid" : "hidden sm:grid"} grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4`}
              >
                {(showAllSources ? res.sources : res.sources.slice(0, 4)).map((src) => {
                  const selected = activeSource === src.n;
                  const dotColor = SOURCE_TYPE_DOT[src.source_type] ?? "bg-slate-400";
                  const { main, provision } = splitSourceTitle(cleanSourceTitle(src.title));
                  const href = safeHref(src.url);
                  const cardClass = `group flex flex-col justify-between gap-2 rounded-xl border p-3 text-left no-underline transition-all ${
                    selected
                      ? "border-primary-500 bg-primary-50/70 ring-2 ring-primary-500/20 dark:border-primary-400 dark:bg-primary-950/40"
                      : "border-slate-200/90 bg-white hover:border-slate-300 hover:bg-white dark:border-zinc-800 dark:bg-zinc-900/70 dark:hover:border-zinc-700 dark:hover:bg-zinc-900"
                  }`;
                  const cardBody = (
                    <>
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
                          {cleanSourceTitle(src.title)}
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
                    </>
                  );
                  if (href) {
                    return (
                      <a
                        key={src.n}
                        href={href}
                        target="_blank"
                        rel="noopener noreferrer"
                        onClick={(e) => {
                          if (isModifiedClick(e)) return;
                          e.preventDefault();
                          handleCitationClick(src.n);
                        }}
                        className={cardClass}
                      >
                        {cardBody}
                      </a>
                    );
                  }
                  return (
                    <button
                      key={src.n}
                      type="button"
                      onClick={() => handleCitationClick(src.n)}
                      className={cardClass}
                    >
                      {cardBody}
                    </button>
                  );
                })}
              </div>
              {mobileSourcesOpen && res.sources.length > 4 && (
                <button
                  type="button"
                  onClick={() => setShowAllSources((v) => !v)}
                  className="self-start px-1 text-xs font-medium text-primary-600 hover:text-primary-700 sm:hidden dark:text-primary-400 dark:hover:text-primary-300"
                >
                  {showAllSources ? t.hideSources : t.showAllSources(res.sources.length)}
                </button>
              )}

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
                        {cleanSourceTitle(inspectedSource.title)}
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
                      <CloseIcon className="h-4 w-4" />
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

          {/* Deterministic Verified Legal Brief (collapses once the answer appears) */}
          {res.brief && (
            <LegalBriefStrip
              brief={res.brief}
              lang={uiLang}
              defaultOpen={false}
              sources={res.sources}
              onSelectSource={handleCitationClick}
            />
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
              {res.governing === "agreement" &&
                !(
                  res.brief &&
                  (res.brief.verified_facts.length > 0 ||
                    res.brief.governing_regime.exclusivity !== "general")
                ) && (
                  <span className="rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-800 dark:border-emerald-900/70 dark:bg-emerald-950/60 dark:text-emerald-300">
                    {(res.regime_id && t.governingAgreements[res.regime_id]) ||
                      t.governingAgreement}
                  </span>
                )}
              {res.model && (
                <span className="rounded-full border border-slate-300/90 bg-slate-50 px-2 py-0.5 font-mono text-[10px] font-medium text-slate-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
                  {res.model}
                </span>
              )}
            </div>

            {/* Layer 1: Friendly plain-language desk summary (decoupled from statutory text) */}
            {res.kind === "answer" && res.summary && (
              <div className="flex flex-col gap-2.5 text-[15.5px] leading-[1.75] text-slate-900 dark:text-zinc-100">
                {res.summary
                  .split(/\n+/)
                  .map((para) => para.trim())
                  .filter(Boolean)
                  .map((para, idx) => (
                    <p key={idx}>{para}</p>
                  ))}
              </div>
            )}

            {/* Layer 2: Official article-cited legal basis, directly under the summary and expanded by default */}
            {(() => {
              const claimCount = res.sentences.filter(
                (i) => !i.role || i.role === "claim",
              ).length;
              const renderedBlocks = blocks
                .map((block) => ({
                  ...block,
                  items: block.items.filter((i) => !i.role || i.role === "claim"),
                }))
                .filter((block) => block.items.length > 0);

              if (renderedBlocks.length === 0) return null;

              const sectionTitles = Array.from(
                new Set(
                  renderedBlocks
                    .map((b) => b.heading)
                    .filter((h): h is string => Boolean(h)),
                ),
              );

              const blocksMarkup = (
                <div className="flex flex-col gap-3.5 text-[14px] leading-[1.7] text-slate-700 dark:text-zinc-300">
                  {renderedBlocks.map((block, bIdx) => (
                    <div key={bIdx} className="flex flex-col gap-1.5">
                      {block.heading && (
                        <h3 className="text-[13.5px] font-semibold tracking-tight text-slate-900 dark:text-zinc-100">
                          {block.heading}
                        </h3>
                      )}
                      {block.style === "list" ? (
                        <ul className="flex flex-col gap-2 pl-1">
                          {block.items.map((sentence, sIdx) => (
                            <li key={sIdx} className="flex items-start gap-2.5">
                              <span
                                className="mt-[9px] h-1.5 w-1.5 shrink-0 rounded-full bg-primary-500/75 dark:bg-primary-400/75"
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
              );

              if (res.kind !== "answer" || !res.summary) {
                return blocksMarkup;
              }

              return (
                <div className="overflow-hidden rounded-xl border border-slate-200/85 bg-white dark:border-zinc-800/80 dark:bg-zinc-900/35">
                  <button
                    type="button"
                    onClick={() => setLegalBasisOpen((v) => !v)}
                    aria-expanded={legalBasisOpen}
                    aria-controls={legalBasisPanelId}
                    className="flex w-full flex-wrap items-center justify-between gap-2 px-3 py-2.5 text-left transition-colors hover:bg-slate-50/80 sm:px-4 dark:hover:bg-zinc-800/35"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <ScaleIcon className="h-3.5 w-3.5 shrink-0 text-slate-400 dark:text-zinc-500" />
                      <span className="text-xs font-semibold text-slate-800 dark:text-zinc-200">
                        {t.legalBasisHeading}
                      </span>
                      <span className="text-[11px] text-slate-500 dark:text-zinc-400">
                        · {t.legalBasisCount(claimCount)}
                      </span>
                      {!legalBasisOpen &&
                        sectionTitles.slice(0, 4).map((title) => (
                          <span
                            key={title}
                            className="rounded-full border border-slate-200/90 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-600 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
                          >
                            {title}
                          </span>
                        ))}
                    </div>
                    <span className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium text-slate-500 dark:text-zinc-400">
                      <span>{legalBasisOpen ? t.collapseLabel : t.expandLabel}</span>
                      <ChevronDownIcon
                        className={`h-3.5 w-3.5 transition-transform duration-200 ${
                          legalBasisOpen ? "rotate-180" : ""
                        }`}
                      />
                    </span>
                  </button>
                  {legalBasisOpen && (
                    <div
                      id={legalBasisPanelId}
                      className="border-t border-slate-100 px-3 py-3 sm:px-4 sm:py-3.5 dark:border-zinc-800/60"
                    >
                      {blocksMarkup}
                    </div>
                  )}
                </div>
              );
            })()}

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
              <div className="flex flex-wrap items-center gap-1 sm:gap-1.5">
                <button
                  type="button"
                  onClick={() => void handleCopy()}
                  className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100 hover:text-slate-900 dark:text-zinc-400 dark:hover:bg-zinc-800/80 dark:hover:text-zinc-100"
                >
                  <CopyIcon className="h-3.5 w-3.5" />
                  {copied ? t.copied : t.copyAnswer}
                </button>
                {(res.kind === "answer" || res.kind === "handoff") && (
                  <BriefPdfButton
                    question={turn.question}
                    response={res}
                    lang={uiLang}
                    label={t.exportPdf}
                    busyLabel={t.exportPdfBusy}
                  />
                )}
                {res.sources.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setShowAllSources((v) => !v)}
                    className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100 hover:text-slate-900 dark:text-zinc-400 dark:hover:bg-zinc-800/80 dark:hover:text-zinc-100"
                  >
                    {showAllSources ? t.hideSources : t.showAllSources(res.sources.length)}
                  </button>
                )}
                {/* Thumbs feedback on the logged query (POST /feedback) — first vote wins.
                    Needs both the row id and its HMAC token; turns persisted before the
                    token existed (or answers with logging disabled) stay unvoteable. */}
                {onFeedback && res.query_log_id != null && res.feedback_token != null && (
                  <FeedbackButton
                    turn={turn}
                    disabled={disabled}
                    labels={{ up: t.feedbackUp, down: t.feedbackDown }}
                    onFeedback={onFeedback}
                  />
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
                {[...res.sources].sort((a, b) => a.n - b.n).map((src) => (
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
                        {cleanSourceTitle(src.title)} ↗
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

          {/* Structured official tool verification cards */}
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

          {/* Coverage scope note (emitted only when indexed texts leave an asked point uncovered):
              placed near the bottom in a calm neutral surface rather than an alert banner. */}
          {gapSentences.length > 0 && (
            <aside
              aria-label={t.gapLabel}
              className="flex items-start gap-2.5 rounded-xl border border-slate-200/80 border-l-[3px] border-l-slate-400/75 bg-slate-50/55 px-3.5 py-2.5 text-[12.5px] leading-[1.6] text-slate-600 dark:border-zinc-800/75 dark:border-l-zinc-500 dark:bg-zinc-900/35 dark:text-zinc-400"
            >
              <AlertCircleIcon className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-400 dark:text-zinc-500" />
              <div className="flex flex-col gap-1">
                {gapSentences.map((sentence, gIdx) => (
                  <p key={`bottom-gap-${gIdx}`}>
                    <span className="font-medium text-slate-700 dark:text-zinc-300">
                      {t.gapLabel}:{" "}
                    </span>
                    {sentence.text}
                  </p>
                ))}
              </div>
            </aside>
          )}

          {/* Legal notices (incl. the mandatory "not legal advice" disclaimer):
              collapsed by default with an inline disclaimer hint so disclosures remain
              visible without competing with the primary answer. */}
          {res.notices.length > 0 && (
            <aside
              aria-label={t.noticesHeading}
              className="overflow-hidden rounded-xl border border-slate-200/75 bg-slate-50/45 dark:border-zinc-800/60 dark:bg-zinc-900/30"
            >
              <button
                type="button"
                onClick={() => setNoticesOpen((v) => !v)}
                aria-expanded={noticesOpen}
                aria-controls={noticesPanelId}
                className="flex w-full items-center justify-between gap-2 px-3.5 py-2 text-left transition-colors hover:bg-slate-100/60 dark:hover:bg-zinc-800/35"
              >
                <span className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11.5px] font-medium text-slate-600 dark:text-zinc-400">
                  <AlertCircleIcon className="h-3.5 w-3.5 shrink-0 text-slate-400 dark:text-zinc-500" />
                  <span>{t.noticesHeading}</span>
                  {!noticesOpen ? (
                    <>
                      <span className="truncate font-normal text-slate-500 dark:text-zinc-500">
                        · {t.noticesCompactHint}
                      </span>
                      {res.notices.length > 1 ? (
                        <span className="font-mono text-[10.5px] text-slate-500 dark:text-zinc-500">
                          ({res.notices.length})
                        </span>
                      ) : null}
                    </>
                  ) : null}
                </span>
                <ChevronDownIcon
                  className={`h-3.5 w-3.5 shrink-0 text-slate-400 transition-transform duration-200 dark:text-zinc-500 ${
                    noticesOpen ? "rotate-180" : ""
                  }`}
                />
              </button>
              {noticesOpen ? (
                <div
                  id={noticesPanelId}
                  className="border-t border-slate-200/60 px-3.5 py-2.5 text-[12.5px] leading-[1.6] text-slate-600 dark:border-zinc-800/50 dark:text-zinc-400"
                >
                  {res.notices.length === 1 ? (
                    (() => {
                      const { lead, body } = splitNoticeLead(res.notices[0]);
                      return (
                        <p>
                          {lead ? (
                            <span className="font-medium text-slate-700 dark:text-zinc-300">
                              {lead}
                            </span>
                          ) : null}
                          {body}
                        </p>
                      );
                    })()
                  ) : (
                    <ul className="flex flex-col gap-2">
                      {res.notices.map((notice, idx) => {
                        const { lead, body } = splitNoticeLead(notice);
                        return (
                          <li key={idx} className="flex items-start gap-2">
                            <span
                              className="mt-[8.5px] h-1 w-1 shrink-0 rounded-full bg-slate-400/80 dark:bg-zinc-500/80"
                              aria-hidden="true"
                            />
                            <span>
                              {lead ? (
                                <span className="font-medium text-slate-700 dark:text-zinc-300">
                                  {lead}
                                </span>
                              ) : null}
                              {body}
                            </span>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </div>
              ) : null}
            </aside>
          )}

          {/* Unified one-click orientation panel (precision question + context options + quick-reply) */}
          {showOrientationPanel && (
            <OrientationPanel
              key={contextKey}
              clarifyQuestion={orientationQuestion}
              missing={missing}
              disabled={disabled}
              uiLang={uiLang}
              onFollowUp={onFollowUp}
            />
          )}

          {/* Related / Follow-up Questions */}
          {isLatest && followUps.length > 0 && (
            <section className="flex flex-col gap-2 pt-1" aria-label={t.relatedHeading}>
              <div className="flex items-center gap-2 text-xs font-semibold text-slate-700 dark:text-zinc-300">
                <MessageSquareIcon className="h-3.5 w-3.5 text-primary-500" />
                <span>{t.relatedHeading}</span>
              </div>
              <div className="divide-y divide-slate-200/70 rounded-xl border border-slate-200/90 bg-white dark:divide-zinc-800/70 dark:border-zinc-800 dark:bg-zinc-900/50">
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
});
