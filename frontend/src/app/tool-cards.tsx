"use client";

import { useState } from "react";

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
  applicable?: boolean;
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

function normalizeLabel(text: string): string {
  return text
    .toLowerCase()
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .trim();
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
              className="rounded-xl border border-primary-200/90 bg-primary-50/40 p-3.5 text-xs dark:border-primary-900/60 dark:bg-primary-950/20"
            >
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-primary-950 dark:text-primary-200">
                  {isFr ? "Simulateur salaire & seuils (URSSAF)" : "Salary & threshold check (URSSAF)"}
                </span>
                {sourceUrl && (
                  <a
                    href={sourceUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-[11px] font-medium text-primary-700 hover:underline dark:text-primary-300"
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
                    if (entry.applicable === false) {
                      return (
                        <span
                          key={key}
                          className="inline-flex items-center gap-1 rounded-full border border-slate-300 bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600 dark:border-zinc-700 dark:bg-zinc-800/70 dark:text-zinc-400"
                        >
                          <span aria-hidden>—</span>
                          <span>{entry.label ?? key}</span>
                          <span>{isFr ? "(Non applicable)" : "(Not applicable)"}</span>
                        </span>
                      );
                    }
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
          const commune = asString(card.siege_commune);
          const naf = asString(card.naf_code);
          const idcc = Array.isArray(card.idcc_list)
            ? card.idcc_list.filter((x): x is string => typeof x === "string")
            : [];

          return (
            <div
              key={`${tool}-${idx}`}
              className="rounded-xl border border-primary-200/90 bg-primary-50/40 p-3.5 text-xs dark:border-primary-900/60 dark:bg-primary-950/20"
            >
              <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-primary-950 dark:text-primary-200">
                  {isFr ? "Entreprise vérifiée (DINUM)" : "Verified employer (DINUM)"}
                </span>
                {sourceUrl && (
                  <a
                    href={sourceUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-[11px] font-medium text-primary-700 hover:underline dark:text-primary-300"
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
                  <span className="rounded-full bg-primary-100 px-2 py-0.5 text-[10px] font-medium text-primary-900 dark:bg-primary-950/60 dark:text-primary-200">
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


        if (tool === "lookup_job_tension") {
          return <JobTensionCard key={`${tool}-${idx}`} card={card} isFr={isFr} sourceUrl={sourceUrl} />;
        }

        return null;
      })}
    </section>
  );
}

interface TensionJobRow {
  rome_code?: string;
  fap_code?: string;
  job_label?: string;
  region_code?: string;
  region_name?: string;
}

function JobTensionCard({
  card,
  isFr,
  sourceUrl,
}: {
  card: ToolCard;
  isFr: boolean;
  sourceUrl: string | null;
}) {
  const [filter, setFilter] = useState("");
  const mode = asString(card.mode) ?? "exact_rome";

  const shell =
    "rounded-xl border border-primary-200/90 bg-primary-50/40 p-3.5 text-xs dark:border-primary-900/60 dark:bg-primary-950/20";
  const title = isFr ? "Métiers en tension (Arrêté 21 mai 2025)" : "Shortage occupations (Order of 21 May 2025)";

  const header = (
    <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
      <span className="font-semibold text-primary-950 dark:text-primary-200">{title}</span>
      {sourceUrl && (
        <a
          href={sourceUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="text-[11px] font-medium text-primary-700 hover:underline dark:text-primary-300"
        >
          legifrance.gouv.fr ↗
        </a>
      )}
    </div>
  );

  if (mode === "exact_rome") {
    const rome = asString(card.rome_code) ?? "—";
    const jobLabel = asString(card.job_label);
    const inTension = asBool(card.in_tension);
    const regions = Array.isArray(card.matching_regions)
      ? (card.matching_regions as Array<{ code?: string; name?: string }>)
      : [];
    return (
      <div className={shell}>
        {header}
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded bg-slate-200/80 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-800 dark:bg-zinc-800 dark:text-zinc-200">
            ROME {rome}
          </span>
          {jobLabel && (
            <span className="font-semibold text-slate-900 dark:text-zinc-100">{jobLabel}</span>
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

  const jobs = Array.isArray(card.jobs) ? (card.jobs as TensionJobRow[]) : [];
  const closest = Array.isArray(card.closest_matches)
    ? (card.closest_matches as TensionJobRow[])
    : [];
  const query = asString(card.job_query);
  const regionName = asString(card.region_name);
  const totalCount = asNumber(card.total_count) ?? asNumber(card.match_count) ?? jobs.length;
  const normalizedFilter = normalizeLabel(filter);
  const visible = normalizedFilter
    ? jobs.filter((j) => normalizeLabel(j.job_label ?? "").includes(normalizedFilter))
    : jobs;

  return (
    <div className={shell}>
      {header}
      <div className="flex flex-wrap items-center gap-2">
        {mode === "search_job" && query && (
          <span className="rounded bg-slate-200/80 px-1.5 py-0.5 text-[10px] font-semibold text-slate-800 dark:bg-zinc-800 dark:text-zinc-200">
            « {query} »
          </span>
        )}
        {mode === "list_region" && regionName && (
          <span className="rounded bg-slate-200/80 px-1.5 py-0.5 text-[10px] font-semibold text-slate-800 dark:bg-zinc-800 dark:text-zinc-200">
            {regionName}
          </span>
        )}
        <span className="rounded-full bg-primary-100 px-2 py-0.5 text-[10px] font-medium text-primary-900 dark:bg-primary-950/60 dark:text-primary-200">
          {isFr
            ? `${totalCount} métier${totalCount > 1 ? "s" : ""} en tension`
            : `${totalCount} shortage occupation${totalCount > 1 ? "s" : ""}`}
        </span>
      </div>
      {jobs.length > 0 && (
        <>
          <input
            type="text"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder={isFr ? "Filtrer les métiers…" : "Filter jobs…"}
            aria-label={isFr ? "Filtrer les métiers" : "Filter jobs"}
            className="pp-field mt-2 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 placeholder:text-slate-500 focus:border-[#1A56DB] focus:ring-[3px] focus:ring-[#1A56DB]/15 focus:outline-none dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100"
          />
          <ul className="mt-1.5 flex max-h-56 flex-col gap-1 overflow-y-auto">
            {visible.slice(0, 50).map((j, i) => (
              <li key={`${j.rome_code ?? "r"}-${i}`} className="flex items-baseline gap-2">
                <span className="shrink-0 font-mono text-[10px] text-slate-600 dark:text-zinc-400">
                  {j.rome_code ?? ""}
                </span>
                <span className="text-slate-800 dark:text-zinc-200">{j.job_label ?? ""}</span>
              </li>
            ))}
            {visible.length === 0 && (
              <li className="text-slate-600 dark:text-zinc-400">
                {isFr ? "Aucun métier ne correspond au filtre." : "No job matches the filter."}
              </li>
            )}
          </ul>
        </>
      )}
      {jobs.length === 0 && closest.length > 0 && (
        <div className="mt-2">
          <div className="text-[11px] font-medium text-slate-700 dark:text-zinc-400">
            {isFr ? "Métiers les plus proches listés :" : "Closest listed occupations:"}
          </div>
          <ul className="mt-1 flex flex-col gap-1">
            {closest.map((j, i) => (
              <li key={`c-${j.rome_code ?? "r"}-${i}`} className="flex items-baseline gap-2">
                <span className="shrink-0 font-mono text-[10px] text-slate-600 dark:text-zinc-400">
                  {j.rome_code ?? ""}
                </span>
                <span className="text-slate-800 dark:text-zinc-200">{j.job_label ?? ""}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
