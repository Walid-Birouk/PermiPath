"use client";

import { COPY, Lang } from "./i18n";
import { dossierEntries, dossierValueLabel, type Dossier } from "../lib/dossier";
import { CloseIcon } from "../components/icons";

interface DossierStripProps {
  lang: Lang;
  dossier: Dossier | null;
  onReset: () => void;
}

/** Unobtrusive summary of the persistent dossier the backend extracted so far
 *  (non-empty fields only), with a reset action to start a new scenario.
 *  Renders nothing while the dossier is empty. */
export function DossierStrip({ lang, dossier, onReset }: DossierStripProps) {
  const entries = dossierEntries(dossier);
  if (entries.length === 0) return null;
  const t = COPY[lang];
  return (
    <div className="flex flex-wrap items-center gap-1.5 rounded-2xl border border-black/[0.06] bg-white/70 px-3 py-2 dark:border-zinc-800 dark:bg-zinc-900/60">
      <span className="text-[11px] font-semibold uppercase tracking-wider text-[#5F6368] dark:text-zinc-500">
        {t.dossierHeading}
      </span>
      {entries.map(({ field, value }) => (
        <span
          key={field}
          className="inline-flex items-center gap-1 rounded-full bg-[#E8F0FE] px-2 py-0.5 text-[11px] text-[#174EA6] dark:bg-[#1A56DB]/20 dark:text-[#8AB4F8]"
        >
          <span className="font-medium">{t.dossierFields[field]}:</span>
          <span className="max-w-48 truncate">
            {dossierValueLabel(t.dossierValueLabels, field, value)}
          </span>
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
