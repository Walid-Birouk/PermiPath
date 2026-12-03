"use client";

import { Lang, ToolCard } from "./i18n";

interface ToolCardsProps {
  cards: ToolCard[];
  lang: Lang;
}

interface ThresholdEntry {
  label?: string;
  required_monthly_eur?: number;
  required_annual_eur?: number;
  meets?: boolean;
}

function asString(v: unknown): string | null {
  return typeof v === "string" && v.trim().length > 0 ? v : null;
}

function asNumber(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function asBool(v: unknown): boolean | null {
  return typeof v === "boolean" ? v : null;
}

function formatEur(n: number | null, lang: Lang): string {
  if (n === null) return "—";
  return `${n.toLocaleString(lang === "fr" ? "fr-FR" : "en-US", { maximumFractionDigits: 2 })} €`;
}

export function ToolCards({ cards, lang }: ToolCardsProps) {
  if (!cards || cards.length === 0) return null;
  const isFr = lang === "fr";

  return (
    <section
      aria-label={isFr ? "Vérifications officielles" : "Official checks"}
      className="flex flex-col gap-2.5"
    >
      {cards.map((card, idx) => {
        const tool = asString(card.tool) ?? "tool";
        const sourceUrl = asString(card.source_url);

        if (tool === "compute_salary_thresholds") {
          const monthlyGross = asNumber(card.monthly_gross_eur);
          const annualGross = asNumber(card.annual_gross_eur);
          const monthlyNet = asNumber(card.estimated_monthly_net_eur);
          const smic = asNumber(card.smic_monthly_gross_eur);
          const thresholds =
            card.thresholds && typeof card.thresholds === "object"
              ? (card.thresholds as Record<string, ThresholdEntry>)
              : {};

          return (
            <div
              key={`${tool}-${idx}`}
              className="rounded-xl border border-indigo-200/90 bg-indigo-50/40 p-3.5 text-xs dark:border-indigo-900/60 dark:bg-indigo-950/20"
            >
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-indigo-950 dark:text-indigo-200">
                  {isFr ? "Simulateur salaire & seuils (URSSAF)" : "Salary & threshold check (URSSAF)"}
                </span>
                {sourceUrl && (
                  <a
                    href={sourceUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-[11px] font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                  >
                    mon-entreprise.urssaf.fr ↗
                  </a>
                )}
              </div>
              <div className="mb-2.5 grid grid-cols-2 gap-2 sm:grid-cols-4">
                <div className="rounded-lg bg-white/80 p-2 dark:bg-zinc-900/70">
                  <div className="text-[10px] text-slate-600 dark:text-zinc-400">
                    {isFr ? "Brut mensuel" : "Monthly gross"}
                  </div>
                  <div className="font-semibold text-slate-900 dark:text-zinc-100">
                    {formatEur(monthlyGross, lang)}
                  </div>
                </div>
                <div className="rounded-lg bg-white/80 p-2 dark:bg-zinc-900/70">
                  <div className="text-[10px] text-slate-600 dark:text-zinc-400">
                    {isFr ? "Brut annuel" : "Annual gross"}
                  </div>
                  <div className="font-semibold text-slate-900 dark:text-zinc-100">
                    {formatEur(annualGross, lang)}
                  </div>
                </div>
                <div className="rounded-lg bg-white/80 p-2 dark:bg-zinc-900/70">
                  <div className="text-[10px] text-slate-600 dark:text-zinc-400">
                    {isFr ? "Net mensuel estimé" : "Est. monthly net"}
                  </div>
                  <div className="font-semibold text-slate-900 dark:text-zinc-100">
                    {formatEur(monthlyNet, lang)}
                  </div>
                </div>
                <div className="rounded-lg bg-white/80 p-2 dark:bg-zinc-900/70">
                  <div className="text-[10px] text-slate-600 dark:text-zinc-400">
                    {isFr ? "SMIC brut mensuel" : "Monthly gross SMIC"}
                  </div>
                  <div className="font-semibold text-slate-900 dark:text-zinc-100">
                    {formatEur(smic, lang)}
                  </div>
                </div>
              </div>
              {Object.keys(thresholds).length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(thresholds).map(([key, entry]) => {
                    const ok = Boolean(entry.meets);
                    return (
                      <span
                        key={key}
                        className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium ${
                          ok
                            ? "border-emerald-300 bg-emerald-50 text-emerald-900 dark:border-emerald-800/70 dark:bg-emerald-950/40 dark:text-emerald-200"
                            : "border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-800/70 dark:bg-amber-950/40 dark:text-amber-200"
                        }`}
                      >
                        <span>{ok ? "✓" : "✗"}</span>
                        <span>{entry.label ?? key}</span>
                      </span>
                    );
                  })}
                </div>
              )}
            </div>
          );
        }

        if (tool === "lookup_employer") {
          const name = asString(card.nom_complet) ?? "—";
          const siren = asString(card.siren);
          const isActive = asBool(card.is_active);
          const isJei = asBool(card.is_jei);
          const commune = asString(card.commune);
          const naf = asString(card.naf_code);
          const idcc = Array.isArray(card.idcc_list)
            ? card.idcc_list.filter((x): x is string => typeof x === "string")
            : [];

          return (
            <div
              key={`${tool}-${idx}`}
              className="rounded-xl border border-indigo-200/90 bg-indigo-50/40 p-3.5 text-xs dark:border-indigo-900/60 dark:bg-indigo-950/20"
            >
              <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-indigo-950 dark:text-indigo-200">
                  {isFr ? "Entreprise vérifiée (DINUM)" : "Verified employer (DINUM)"}
                </span>
                {sourceUrl && (
                  <a
                    href={sourceUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-[11px] font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                  >
                    annuaire-entreprises.data.gouv.fr ↗
                  </a>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-slate-900 dark:text-zinc-100">{name}</span>
                {siren && (
                  <span className="rounded bg-slate-200/80 px-1.5 py-0.5 font-mono text-[10px] text-slate-800 dark:bg-zinc-800 dark:text-zinc-200">
                    SIREN {siren}
                  </span>
                )}
                {isActive !== null && (
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                      isActive
                        ? "bg-emerald-100 text-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-200"
                        : "bg-red-100 text-red-900 dark:bg-red-950/60 dark:text-red-200"
                    }`}
                  >
                    {isActive ? (isFr ? "Active" : "Active") : isFr ? "Cessée" : "Inactive"}
                  </span>
                )}
                {isJei && (
                  <span className="rounded-full bg-blue-100 px-2 py-0.5 text-[10px] font-medium text-blue-900 dark:bg-blue-950/60 dark:text-blue-200">
                    JEI
                  </span>
                )}
              </div>
              <div className="mt-1.5 flex flex-wrap gap-3 text-[11px] text-slate-700 dark:text-zinc-400">
                {commune && <span>{commune}</span>}
                {naf && <span>NAF {naf}</span>}
                {idcc.length > 0 && <span>IDCC {idcc.join(", ")}</span>}
              </div>
            </div>
          );
        }

        if (tool === "lookup_diploma_rncp") {
          const title = asString(card.diploma_title) ?? asString(card.rncp_code) ?? "—";
          const institution = asString(card.institution);
          const level = asString(card.level);
          const receMatch = asBool(card.rece_d422_13_match);

          return (
            <div
              key={`${tool}-${idx}`}
              className="rounded-xl border border-indigo-200/90 bg-indigo-50/40 p-3.5 text-xs dark:border-indigo-900/60 dark:bg-indigo-950/20"
            >
              <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-indigo-950 dark:text-indigo-200">
                  {isFr ? "Diplôme / RNCP (MESR)" : "Diploma / RNCP (MESR)"}
                </span>
                {sourceUrl && (
                  <a
                    href={sourceUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-[11px] font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                  >
                    {isFr ? "Source officielle" : "Official source"} ↗
                  </a>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-slate-900 dark:text-zinc-100">{title}</span>
                {receMatch !== null && (
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                      receMatch
                        ? "bg-emerald-100 text-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-200"
                        : "bg-amber-100 text-amber-900 dark:bg-amber-950/60 dark:text-amber-200"
                    }`}
                  >
                    {receMatch
                      ? isFr
                        ? "Compatible RECE (D. 422-13)"
                        : "RECE eligible (D. 422-13)"
                      : isFr
                        ? "À vérifier (D. 422-13)"
                        : "Verify eligibility (D. 422-13)"}
                  </span>
                )}
              </div>
              <div className="mt-1 flex flex-wrap gap-3 text-[11px] text-slate-700 dark:text-zinc-400">
                {institution && <span>{institution}</span>}
                {level && <span>{level}</span>}
              </div>
            </div>
          );
        }

        if (tool === "lookup_job_tension") {
          const rome = asString(card.rome_code) ?? "—";
          const jobLabel = asString(card.job_label);
          const inTension = asBool(card.in_tension);
          const regions = Array.isArray(card.matching_regions)
            ? (card.matching_regions as Array<{ code?: string; name?: string }>)
            : [];

          return (
            <div
              key={`${tool}-${idx}`}
              className="rounded-xl border border-indigo-200/90 bg-indigo-50/40 p-3.5 text-xs dark:border-indigo-900/60 dark:bg-indigo-950/20"
            >
              <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-indigo-950 dark:text-indigo-200">
                  {isFr ? "Métiers en tension (Arrêté 21 mai 2025)" : "Shortage occupation check"}
                </span>
                {sourceUrl && (
                  <a
                    href={sourceUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-[11px] font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                  >
                    legifrance.gouv.fr ↗
                  </a>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded bg-slate-200/80 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-800 dark:bg-zinc-800 dark:text-zinc-200">
                  ROME {rome}
                </span>
                {jobLabel && (
                  <span className="font-semibold text-slate-900 dark:text-zinc-100">
                    {jobLabel}
                  </span>
                )}
                {inTension !== null && (
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                      inTension
                        ? "bg-emerald-100 text-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-200"
                        : "bg-slate-200 text-slate-800 dark:bg-zinc-800 dark:text-zinc-300"
                    }`}
                  >
                    {inTension
                      ? isFr
                        ? "En tension"
                        : "In shortage"
                      : isFr
                        ? "Non listé en tension"
                        : "Not listed in shortage"}
                  </span>
                )}
              </div>
              {regions.length > 0 && (
                <div className="mt-1.5 text-[11px] text-slate-700 dark:text-zinc-400">
                  {regions
                    .map((r) => r.name || r.code)
                    .filter(Boolean)
                    .join(", ")}
                </div>
              )}
            </div>
          );
        }

        return null;
      })}
    </section>
  );
}
