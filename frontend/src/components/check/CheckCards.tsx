"use client";

import {
  checkDataBool,
  checkDataNumber,
  checkDataString,
  formatEur,
  thresholdRows,
  tensionJobs,
  type CheckOut,
  type CheckStatus,
  type EligibilityResponse,
  type Lang,
  type TreatyOverride,
} from "../../lib/eligibility";
import { safeHref } from "../../lib/safe-href";
import type { CheckCopy } from "./check-i18n";

const STATUS_STYLES: Record<CheckStatus, string> = {
  pass: "bg-emerald-100 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300",
  fail: "bg-red-100 text-red-700 dark:bg-red-500/15 dark:text-red-300",
  not_listed: "bg-slate-100 text-slate-600 dark:bg-zinc-800 dark:text-zinc-300",
  unavailable: "bg-amber-100 text-amber-700 dark:bg-amber-500/15 dark:text-amber-300",
  skipped: "bg-slate-100 text-slate-500 dark:bg-zinc-800 dark:text-zinc-500",
};

const STATUS_ICONS: Record<CheckStatus, string> = {
  pass: "✓",
  fail: "✕",
  not_listed: "—",
  unavailable: "!",
  skipped: "·",
};

function StatusBadge({ copy, status }: { copy: CheckCopy; status: CheckStatus }) {
  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-medium ${STATUS_STYLES[status]}`}
    >
      <span aria-hidden="true">{STATUS_ICONS[status]}</span>
      {copy.statusLabels[status]}
    </span>
  );
}

function CardShell({
  title,
  status,
  copy,
  children,
}: {
  title: string;
  status: CheckStatus;
  copy: CheckCopy;
  children: React.ReactNode;
}) {
  return (
    <section className="flex flex-col gap-3 rounded-2xl border border-black/[0.08] bg-white p-4 sm:p-5 dark:border-zinc-800 dark:bg-zinc-900">
      <header className="flex items-center justify-between gap-3">
        <h3 className="text-xs font-semibold tracking-tight text-[#1F1F1F] dark:text-zinc-100">
          {title}
        </h3>
        <StatusBadge copy={copy} status={status} />
      </header>
      {children}
    </section>
  );
}

/** Neutral muted single-line empty state for skipped / unavailable checks. */
function EmptyStateNote({ children }: { children: React.ReactNode }) {
  return (
    <p className="text-xs leading-relaxed text-[#5F6368] dark:text-zinc-500">{children}</p>
  );
}

function DataRow({ label, value }: { label: string; value: string }) {
  return (
    <p className="flex items-baseline justify-between gap-3 text-xs">
      <span className="text-[#5F6368] dark:text-zinc-500">{label}</span>
      <span className="text-right font-medium tabular-nums text-[#1F1F1F] dark:text-zinc-200">
        {value}
      </span>
    </p>
  );
}

function SourceLink({ name, url, label }: { name: string; url: string; label: string }) {
  return (
    <a
      href={safeHref(url) ?? undefined}
      target="_blank"
      rel="noopener noreferrer"
      className="text-[11px] font-medium text-[#1A56DB] underline decoration-[#1A56DB]/30 underline-offset-2 hover:decoration-[#1A56DB] dark:text-[#8AB4F8] dark:decoration-[#8AB4F8]/30"
    >
      {label} · {name} ↗
    </a>
  );
}

// ---------------------------------------------------------------------------

function SalaryCard({
  copy,
  lang,
  check,
  treatyOverride,
}: {
  copy: CheckCopy;
  lang: Lang;
  check: CheckOut;
  treatyOverride: TreatyOverride;
}) {
  const rows = thresholdRows(check);
  // Complete treaty exclusivity (the 1968 Franco-Algerian agreement): the CESEDA permit
  // thresholds (RECE, talent, EU Blue Card) have no agreement equivalent, so they are
  // muted as not applicable — only the universal SMIC check stays an active badge.
  const treatyExclusive = treatyOverride === "complete";
  return (
    <CardShell title={copy.checkTitles.salary} status={check.status} copy={copy}>
      <div className="flex flex-col gap-1.5">
        {checkDataNumber(check, "annual_gross_eur") !== null && (
          <DataRow
            label={copy.salaryCard.annualGross}
            value={formatEur(checkDataNumber(check, "annual_gross_eur")!, lang)}
          />
        )}
        {checkDataNumber(check, "monthly_gross_eur") !== null && (
          <DataRow
            label={copy.salaryCard.monthlyGross}
            value={formatEur(checkDataNumber(check, "monthly_gross_eur")!, lang)}
          />
        )}
        {checkDataNumber(check, "estimated_monthly_net_eur") !== null && (
          <DataRow
            label={copy.salaryCard.estimatedNet}
            value={formatEur(checkDataNumber(check, "estimated_monthly_net_eur")!, lang)}
          />
        )}
      </div>
      {rows.length > 0 && (
        <ul className="flex flex-col gap-1.5 border-t border-black/[0.05] pt-2.5 dark:border-zinc-800">
          {rows.map((row) => {
            const label = copy.salaryCard.thresholdLabels[row.key] ?? row.key;
            const required =
              row.requiredMonthlyEur !== null
                ? formatEur(row.requiredMonthlyEur, lang)
                : row.requiredAnnualEur !== null
                  ? formatEur(row.requiredAnnualEur, lang)
                  : null;
            // Under complete treaty exclusivity, every CESEDA permit threshold is muted
            // (`Non applicable (Accord 1968)`); only the SMIC row keeps its pass/fail badge.
            const muted = treatyExclusive && row.key !== "smic_salarie";
            return (
              <li
                key={row.key}
                className="flex items-start justify-between gap-3"
              >
                <div className="flex min-w-0 flex-col gap-0.5">
                  <span
                    className={`text-xs font-medium ${
                      muted
                        ? "text-[#5F6368] dark:text-zinc-500"
                        : "text-[#1F1F1F] dark:text-zinc-200"
                    }`}
                  >
                    {label}
                  </span>
                  {required && (
                    <span className="text-[11px] tabular-nums text-[#5F6368] dark:text-zinc-500">
                      {copy.salaryCard.required}
                      {lang === "fr" ? " : " : ": "}
                      {required}
                    </span>
                  )}
                </div>
                {muted ? (
                  <span className="shrink-0 whitespace-nowrap rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-500 dark:bg-zinc-800 dark:text-zinc-500">
                    <span aria-hidden="true">—</span> {copy.salaryCard.notApplicable}
                  </span>
                ) : (
                  <span
                    className={`shrink-0 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-medium ${
                      row.meets
                        ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300"
                        : "bg-red-100 text-red-700 dark:bg-red-500/15 dark:text-red-300"
                    }`}
                  >
                    {row.meets ? copy.salaryCard.meets : copy.salaryCard.notMeets}
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {checkDataString(check, "source_url") && (
        <SourceLink
          label={copy.salaryCard.source}
          name={checkDataString(check, "source_name") ?? ""}
          url={checkDataString(check, "source_url")!}
        />
      )}
    </CardShell>
  );
}

function TensionCard({ copy, check }: { copy: CheckCopy; check: CheckOut }) {
  const mode = checkDataString(check, "mode");
  const exact = mode === "exact_rome";
  const inTension = exact
    ? checkDataBool(check, "in_tension") === true
    : checkDataNumber(check, "match_count") !== null && (checkDataNumber(check, "match_count") as number) > 0;
  const jobs = tensionJobs(check, "jobs");
  const closest = tensionJobs(check, "closest_matches");
  const arreteDate = checkDataString(check, "arrete_date");
  const arreteNor = checkDataString(check, "arrete_nor");
  const jobLabel = checkDataString(check, "job_label");
  const rome = checkDataString(check, "rome_code");

  return (
    <CardShell title={copy.checkTitles.tension} status={check.status} copy={copy}>
      <div className="flex flex-col gap-1.5 text-xs">
        <p className="font-medium text-[#1F1F1F] dark:text-zinc-200">
          {exact
            ? jobLabel ?? rome
            : inTension
              ? copy.tensionCard.listedCount(jobs.length)
              : copy.tensionCard.notInTension}
          {exact && rome && (
            <span className="ml-1.5 font-mono text-[11px] text-[#5F6368] dark:text-zinc-500">
              ({copy.tensionCard.romeCode} {rome})
            </span>
          )}
        </p>
        {arreteDate && (
          <p className="text-[#5F6368] dark:text-zinc-500">
            {copy.tensionCard.arrete} {arreteDate}
            {arreteNor && ` — NOR ${arreteNor}`}
          </p>
        )}
      </div>
      {jobs.length > 0 && (
        <ul className="flex flex-wrap gap-1.5">
          {jobs.slice(0, 6).map((job) => (
            <li
              key={job}
              className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300"
            >
              {job}
            </li>
          ))}
        </ul>
      )}
      {check.status === "not_listed" && (
        <p className="rounded-xl bg-slate-50 px-3 py-2 text-[11px] leading-relaxed text-slate-600 dark:bg-zinc-800/60 dark:text-zinc-400">
          {copy.notListedNote}
        </p>
      )}
      {closest.length > 0 && (
        <p className="text-[11px] text-[#5F6368] dark:text-zinc-500">
          <span className="font-medium">{copy.tensionCard.closestMatches}:</span>{" "}
          {closest.slice(0, 3).join(", ")}
        </p>
      )}
      {checkDataString(check, "source_url") && (
        <SourceLink
          label={copy.tensionCard.source}
          name={checkDataString(check, "source_name") ?? ""}
          url={checkDataString(check, "source_url")!}
        />
      )}
    </CardShell>
  );
}

function EmployerCard({ copy, check }: { copy: CheckCopy; check: CheckOut }) {
  const sourceUrl = checkDataString(check, "source_url");

  // Skipped (no SIREN in the request): one clean neutral line — no "?", no red
  // "Non renseigné", no empty IDCC rows. Unavailable (API outage) and not_listed
  // (SIRENE miss, HTTP 200) get the same single neutral line, like LocalOfficeCard.
  if (
    check.status === "skipped" ||
    check.status === "unavailable" ||
    check.status === "not_listed"
  ) {
    return (
      <CardShell title={copy.checkTitles.employer} status={check.status} copy={copy}>
        <EmptyStateNote>
          {check.status === "skipped"
            ? copy.employerSkippedNote
            : check.status === "unavailable"
              ? copy.unavailableNote
              : copy.employerNotListedNote}
        </EmptyStateNote>
      </CardShell>
    );
  }

  const idccRaw = check.data["idcc_list"];
  const idcc = Array.isArray(idccRaw) ? idccRaw.filter((v): v is string => typeof v === "string") : [];
  const isJei = checkDataBool(check, "is_jei") === true;
  return (
    <CardShell title={copy.checkTitles.employer} status={check.status} copy={copy}>
      <div className="flex flex-col gap-1.5">
        <DataRow
          label={checkDataString(check, "siren") ?? copy.employerCard.profile}
          value={checkDataString(check, "nom_complet") ?? "—"}
        />
        <p
          className={`text-xs font-semibold ${
            check.status === "pass"
              ? "text-emerald-600 dark:text-emerald-400"
              : "text-red-600 dark:text-red-400"
          }`}
        >
          {checkDataBool(check, "is_active")
            ? copy.employerCard.active
            : checkDataString(check, "etat_administratif") === null
              ? copy.statusLabels[check.status]
              : copy.employerCard.inactive}
        </p>
        {isJei && (
          <span className="w-fit rounded-full bg-[#E8F0FE] px-2 py-0.5 text-[11px] font-semibold text-[#174EA6] dark:bg-[#1A56DB]/20 dark:text-[#8AB4F8]">
            {copy.employerCard.jeiBadge}
          </span>
        )}
      </div>
      <div className="flex flex-col gap-1.5 border-t border-black/[0.05] pt-2.5 text-xs dark:border-zinc-800">
        {checkDataString(check, "naf_code") && (
          <DataRow label={copy.employerCard.naf} value={checkDataString(check, "naf_code")!} />
        )}
        <DataRow
          label={copy.employerCard.idcc}
          value={idcc.length > 0 ? idcc.join(", ") : copy.employerCard.idccNone}
        />
        {checkDataString(check, "tranche_effectif") && (
          <DataRow
            label={copy.employerCard.workforce}
            value={checkDataString(check, "tranche_effectif")!}
          />
        )}
        {checkDataString(check, "siege_commune") && (
          <DataRow label={copy.employerCard.hq} value={checkDataString(check, "siege_commune")!} />
        )}
      </div>
      {sourceUrl && (
        <SourceLink label={copy.employerCard.profile} name={checkDataString(check, "source_name") ?? ""} url={sourceUrl} />
      )}
    </CardShell>
  );
}

function LocalOfficeCard({ copy, check }: { copy: CheckCopy; check: CheckOut }) {
  // Skipped (no location) or upstream unavailable: one clean neutral line,
  // never a "?" placeholder or half-empty rows.
  if (check.status === "skipped" || check.status === "unavailable") {
    return (
      <CardShell title={copy.checkTitles.local_office} status={check.status} copy={copy}>
        <EmptyStateNote>
          {check.status === "skipped" ? copy.officeSkippedNote : copy.unavailableNote}
        </EmptyStateNote>
      </CardShell>
    );
  }

  const officeType = checkDataString(check, "office_type");
  const hoursRaw = check.data["opening_hours"];
  const hours = Array.isArray(hoursRaw)
    ? hoursRaw.filter((v): v is string => typeof v === "string")
    : [];
  const website = checkDataString(check, "website_url");
  const appointment = checkDataString(check, "appointment_url");
  const servicePublic = checkDataString(check, "service_public_url");
  return (
    <CardShell title={copy.checkTitles.local_office} status={check.status} copy={copy}>
      <div className="flex flex-col gap-1.5">
        {checkDataString(check, "office_name") && (
          <DataRow
            label={officeType ? (copy.officeCard.officeTypes[officeType] ?? officeType) : ""}
            value={checkDataString(check, "office_name")!}
          />
        )}
        {checkDataString(check, "address") && (
          <DataRow label={copy.officeCard.address} value={checkDataString(check, "address")!} />
        )}
        {checkDataString(check, "phone") && (
          <DataRow label={copy.officeCard.phone} value={checkDataString(check, "phone")!} />
        )}
      </div>
      {hours.length > 0 && (
        <div className="flex flex-col gap-0.5 border-t border-black/[0.05] pt-2.5 text-xs dark:border-zinc-800">
          <span className="text-[#5F6368] dark:text-zinc-500">{copy.officeCard.hours}</span>
          <ul className="flex flex-col gap-0.5">
            {hours.map((line) => (
              <li key={line} className="text-[#1F1F1F] dark:text-zinc-300">
                {line}
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="flex flex-wrap gap-x-4 gap-y-1.5">
        {website && (
          <a href={safeHref(website) ?? undefined} target="_blank" rel="noopener noreferrer" className="text-[11px] font-medium text-[#1A56DB] underline decoration-[#1A56DB]/30 underline-offset-2 dark:text-[#8AB4F8]">
            {copy.officeCard.website} ↗
          </a>
        )}
        {appointment && (
          <a href={safeHref(appointment) ?? undefined} target="_blank" rel="noopener noreferrer" className="text-[11px] font-medium text-[#1A56DB] underline decoration-[#1A56DB]/30 underline-offset-2 dark:text-[#8AB4F8]">
            {copy.officeCard.appointment} ↗
          </a>
        )}
        {servicePublic && (
          <a href={safeHref(servicePublic) ?? undefined} target="_blank" rel="noopener noreferrer" className="text-[11px] font-medium text-[#1A56DB] underline decoration-[#1A56DB]/30 underline-offset-2 dark:text-[#8AB4F8]">
            {copy.officeCard.servicePublic} ↗
          </a>
        )}
      </div>
    </CardShell>
  );
}

/**
 * The 4 deterministic check cards. Every figure and label shown comes straight from
 * `response.checks[].data` (quarantined tool payloads) — nothing is hardcoded
 * (AGENTS.md, rule 6). `tension: not_listed` renders as neutral info, never an error.
 */
export function DeterministicChecks({
  response,
  copy,
  lang,
}: {
  response: EligibilityResponse;
  copy: CheckCopy;
  lang: Lang;
}) {
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
      {response.checks.map((check) => {
        switch (check.name) {
          case "salary":
            return (
              <SalaryCard
                key={check.name}
                copy={copy}
                lang={lang}
                check={check}
                treatyOverride={response.regime.treaty_override}
              />
            );
          case "tension":
            return <TensionCard key={check.name} copy={copy} check={check} />;
          case "employer":
            return <EmployerCard key={check.name} copy={copy} check={check} />;
          case "local_office":
            return <LocalOfficeCard key={check.name} copy={copy} check={check} />;
        }
      })}
    </div>
  );
}
