"use client";

import { COPY, Lang } from "./i18n";
import {
  applyUiEditsPreview,
  buildStatePills,
  type ConversationState,
  type DerivedProfile,
  type PendingCityHint,
} from "../lib/dossier";
import { CloseIcon } from "../components/icons";

interface DossierStripProps {
  lang: Lang;
  /** Authoritative conversation state of the active thread (`AskResponse.state`). */
  state: ConversationState;
  /** Server-computed derived profile (`AskResponse.derived`); null until the first turn. */
  derived: DerivedProfile | null;
  /** Pending UI edits (sidebar / reset) not yet confirmed by the backend; an explicit
   *  `null` clears the field. Rendered as an optimistic preview via
   *  `applyUiEditsPreview`, and sent as `ui_edits` on the next turn. */
  pendingUiEdits: Record<string, unknown>;
  pendingLocation?: PendingCityHint | null;
  onReset: () => void;
}

/** Unobtrusive summary of the conversation's single-source-of-truth state
 *  (non-empty facts only), with a reset action to start a new scenario.
 *  Renders nothing while nothing is known.
 *
 *  Reset choice (documented per Phase 4): "Reset" does NOT wipe `thread.state`
 *  locally — the server response is the single source of truth — it writes explicit
 *  `null`s into `pendingUiEdits`, which clears every field on the next `/ask` turn
 *  and hides the pills immediately through the optimistic preview. */
export function DossierStrip({
  lang,
  state,
  derived,
  pendingUiEdits,
  pendingLocation,
  onReset,
}: DossierStripProps) {
  const preview = applyUiEditsPreview(state, pendingUiEdits);
  const pills = buildStatePills(preview, derived, pendingLocation);
  if (pills.length === 0) return null;
  const t = COPY[lang];
  const pillLabel = (key: string): string => {
    switch (key) {
      case "nationality":
        return t.dossierFields.nationality;
      case "regime":
        return t.dossierFields.regime_id;
      case "permit":
        return t.dossierFields.permit;
      case "stage":
        return t.dossierFields.journey_stage;
      case "city":
        return t.dossierFields.city;
      case "occupation":
        return t.dossierFields.occupation;
      case "salary":
        return t.dossierFields.salary_eur;
      default:
        return key;
    }
  };
  const pillValue = (key: (typeof pills)[number]["key"], value: string | number): string => {
    const raw = String(value);
    switch (key) {
      case "nationality":
        return t.dossierValueLabels.nationality[raw] ?? raw;
      case "regime":
        return t.dossierValueLabels.regime_id[raw] ?? raw;
      case "permit":
        return t.dossierValueLabels.permit[raw] ?? raw;
      case "stage":
        return t.dossierValueLabels.journey_stage[raw] ?? raw;
      default:
        return raw;
    }
  };
  return (
    <div className="flex flex-wrap items-center gap-1.5 rounded-2xl border border-black/[0.06] bg-white/70 px-3 py-2 dark:border-zinc-800 dark:bg-zinc-900/60">
      <span className="text-[11px] font-semibold uppercase tracking-wider text-[#5F6368] dark:text-zinc-500">
        {t.dossierHeading}
      </span>
      {pills.map((pill) => (
        <span
          key={pill.key}
          className="inline-flex items-center gap-1 rounded-full bg-[#E8F0FE] px-2 py-0.5 text-[11px] text-[#174EA6] dark:bg-[#1A56DB]/20 dark:text-[#8AB4F8]"
        >
          <span className="font-medium">{pillLabel(pill.key)}:</span>
          <span className="max-w-48 truncate">{pillValue(pill.key, pill.value)}</span>
        </span>
      ))}
      <button
        type="button"
        onClick={onReset}
        className="ml-auto inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium text-[#5F6368] transition-colors hover:bg-black/[0.05] hover:text-[#1F1F1F] dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
      >
        <CloseIcon className="h-3 w-3" />
        {t.dossierReset}
      </button>
    </div>
  );
}
