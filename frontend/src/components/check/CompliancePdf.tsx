"use client";

/**
 * Client-side article-cited PDF compliance summary (Phase 4).
 *
 * This module is only ever loaded via `next/dynamic(..., { ssr: false })` from
 * `ResultView`, so `@react-pdf/renderer` stays out of the server bundle and out of
 * every other client chunk. The document is rendered entirely in the browser and
 * handed to the user as a Blob: no PII, offer data or result ever leaves the client
 * (AGENTS.md, rule 5) and no third-party service is involved.
 *
 * Rule 6: every figure printed here comes from `response` (deterministic tool data and
 * cited sources) — nothing is hardcoded.
 *
 * Visual system: Google-inspired executive brief — 36pt margins, #1A56DB accent bar,
 * #F8FAFC tinted cards, #E2E8F0 hairlines, uppercase letter-spaced section headers.
 */

import { useState } from "react";
import ReactPDF, { Document, Link, Page, StyleSheet, Text, View } from "@react-pdf/renderer";

import {
  formatEur,
  isInternalCitationRef,
  type CheckStatus,
  type EligibilityResponse,
  type Lang,
} from "../../lib/eligibility";
import { safeHref } from "../../lib/safe-href";
import { CHECK_COPY, permitLabel } from "./check-i18n";

const BLUE = "#1A56DB";
const CARD_BG = "#F8FAFC";
const HAIRLINE = "#E2E8F0";
const MUTED = "#64748B";
const BODY = "#334155";
const INK = "#0F172A";

const styles = StyleSheet.create({
  page: {
    paddingTop: 36,
    paddingBottom: 56,
    paddingHorizontal: 36,
    fontSize: 9,
    fontFamily: "Helvetica",
    color: BODY,
  },

  // ---- Header: brand left, doc identity right (single occurrence of "PermiPath") ----
  header: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "flex-start",
    paddingBottom: 10,
    borderBottomWidth: 1,
    borderBottomColor: HAIRLINE,
  },
  brand: { fontSize: 14, fontFamily: "Helvetica-Bold", color: BLUE },
  headerRight: { flexDirection: "column", alignItems: "flex-end", maxWidth: 300 },
  headerDoc: { fontSize: 9, fontFamily: "Helvetica-Bold", color: INK, textAlign: "right" },
  headerDate: { fontSize: 8, color: MUTED, marginTop: 2 },
  accentBar: { height: 3, backgroundColor: BLUE, borderRadius: 2, marginTop: 12 },

  // ---- Section headers: uppercase, letter-spaced, muted ----
  sectionHeader: {
    fontSize: 8,
    fontFamily: "Helvetica-Bold",
    color: MUTED,
    letterSpacing: 1.4,
    marginTop: 18,
    marginBottom: 8,
  },

  // ---- Verdict & regime summary card ----
  summaryCard: {
    backgroundColor: CARD_BG,
    borderWidth: 1,
    borderColor: HAIRLINE,
    borderLeftWidth: 4,
    borderRadius: 6,
    padding: 14,
  },
  verdictBadge: {
    alignSelf: "flex-start",
    paddingHorizontal: 9,
    paddingVertical: 3,
    borderRadius: 999,
  },
  verdictBadgeText: { fontSize: 9, fontFamily: "Helvetica-Bold" },
  verdictNote: { marginTop: 8, fontSize: 9, lineHeight: 1.45, color: BODY },
  summaryDivider: { borderBottomWidth: 1, borderBottomColor: HAIRLINE, marginVertical: 10 },
  summaryColumns: { flexDirection: "row", gap: 24 },
  summaryColumn: { flex: 1, flexDirection: "column" },
  summaryLabel: {
    fontSize: 7,
    fontFamily: "Helvetica-Bold",
    color: MUTED,
    letterSpacing: 1.2,
    marginBottom: 3,
  },
  summaryValue: { fontSize: 10, fontFamily: "Helvetica-Bold", color: INK },
  warnBox: {
    backgroundColor: "#FFFBEB",
    borderWidth: 1,
    borderColor: "#FDE68A",
    borderRadius: 4,
    padding: 8,
    marginTop: 10,
  },
  warnText: { fontSize: 8, lineHeight: 1.45, color: "#92400E" },

  // ---- Deterministic checks: 2x2 grid of bordered cards ----
  checksGrid: { flexDirection: "row", flexWrap: "wrap", justifyContent: "space-between" },
  checkCard: {
    width: "48.5%",
    marginBottom: 9,
    borderWidth: 1,
    borderColor: HAIRLINE,
    borderRadius: 6,
    padding: 10,
  },
  checkHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    marginBottom: 6,
  },
  checkTitle: { fontSize: 9, fontFamily: "Helvetica-Bold", color: INK },
  statusPill: {
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 999,
  },
  statusPillText: { fontSize: 7.5, fontFamily: "Helvetica-Bold" },
  checkLine: { fontSize: 8, color: BODY, lineHeight: 1.45, marginBottom: 2 },
  checkNote: { fontSize: 8, color: MUTED, lineHeight: 1.45 },

  // ---- Grounded summary & citations ----
  body: { fontSize: 9, lineHeight: 1.45, textAlign: "justify", color: BODY },
  citation: { marginBottom: 5 },
  citationTitle: { fontSize: 8.5 },
  citationMeta: { fontSize: 7.5, color: MUTED },
  url: { fontSize: 7.5, color: BLUE, fontFamily: "Helvetica" },
  disclaimer: {
    marginTop: 12,
    fontSize: 7.5,
    color: MUTED,
    lineHeight: 1.45,
  },

  // ---- Fixed footer ----
  footer: {
    position: "absolute",
    bottom: 24,
    left: 36,
    right: 36,
    flexDirection: "row",
    justifyContent: "space-between",
    gap: 12,
    fontSize: 7.5,
    color: MUTED,
    borderTopWidth: 1,
    borderTopColor: HAIRLINE,
    paddingTop: 6,
  },
});

const VERDICT_COLOR: Record<EligibilityResponse["verdict"], { tint: string; text: string }> = {
  eligible: { tint: "#ECFDF5", text: "#047857" },
  conditional: { tint: "#FFFBEB", text: "#B45309" },
  ineligible: { tint: "#FEF2F2", text: "#B91C1C" },
  needs_review: { tint: "#E8F0FE", text: "#1A56DB" },
};

const STATUS_PDF: Record<CheckStatus, { tint: string; text: string }> = {
  pass: { tint: "#ECFDF5", text: "#047857" },
  fail: { tint: "#FEF2F2", text: "#B91C1C" },
  not_listed: { tint: "#F1F5F9", text: "#475569" },
  unavailable: { tint: "#FFFBEB", text: "#B45309" },
  skipped: { tint: "#F1F5F9", text: "#64748B" },
};

/** Neutral skipped note per check, mirroring the web cards (no "?" placeholders). */
function skippedNote(checkName: string, lang: Lang): string | null {
  const copy = CHECK_COPY[lang];
  if (checkName === "employer") return copy.employerSkippedNote;
  if (checkName === "local_office") return copy.officeSkippedNote;
  return null;
}

function checkLines(check: EligibilityResponse["checks"][number], lang: Lang): string[] {
  const data = check.data as Record<string, unknown>;
  const lines: string[] = [];
  const num = (key: string) => (typeof data[key] === "number" ? (data[key] as number) : null);
  const str = (key: string) => (typeof data[key] === "string" && data[key] ? (data[key] as string) : null);

  if (check.name === "salary") {
    const salaryLabels: Array<[string, string]> =
      lang === "fr"
        ? [
            ["Salaire annuel brut", "annual_gross_eur"],
            ["Salaire mensuel brut", "monthly_gross_eur"],
            ["Salaire net mensuel estimé", "estimated_monthly_net_eur"],
          ]
        : [
            ["Gross annual salary", "annual_gross_eur"],
            ["Gross monthly salary", "monthly_gross_eur"],
            ["Estimated monthly net salary", "estimated_monthly_net_eur"],
          ];
    for (const [label, field] of salaryLabels) {
      const value = num(field);
      if (value !== null) lines.push(`${label}: ${formatEur(value, lang)}`);
    }
  } else if (check.name === "tension") {
    if (str("arrete_date")) {
      lines.push(`${lang === "fr" ? "Arrêté du" : "Order of"} ${str("arrete_date")}${str("arrete_nor") ? ` (NOR ${str("arrete_nor")})` : ""}`);
    }
    if (str("job_label")) lines.push(str("job_label")!);
  } else if (check.name === "employer") {
    if (str("nom_complet")) lines.push(`${str("nom_complet")!} (SIREN ${str("siren") ?? "N/A"})`);
    if (str("source_url")) lines.push(str("source_url")!);
  } else if (check.name === "local_office") {
    if (str("office_name")) lines.push(str("office_name")!);
    if (str("address")) lines.push(str("address")!);
    if (str("service_public_url")) lines.push(str("service_public_url")!);
  }
  return lines;
}

function PdfDocument({ response, lang }: { response: EligibilityResponse; lang: Lang }) {
  const copy = CHECK_COPY[lang];
  const verdict = VERDICT_COLOR[response.verdict];
  const docLabel = `${copy.pdf.title} · ${copy.headerTitle}`;

  return (
    <Document title={`${copy.pdf.title}: ${copy.pdf.subtitle}`} language={lang}>
      <Page size="A4" style={styles.page}>
        {/* Header — "PermiPath" appears exactly once, left; doc identity right */}
        <View style={styles.header} fixed>
          <Text style={styles.brand}>PermiPath</Text>
          <View style={styles.headerRight}>
            <Text style={styles.headerDoc}>{docLabel}</Text>
            <Text style={styles.headerDate}>
              {copy.pdf.inForceLine} {response.in_force_as_of}
            </Text>
          </View>
        </View>
        <View style={styles.accentBar} fixed />

        {/* Verdict & regime card */}
        <Text style={[styles.sectionHeader, { marginTop: 14 }]}>
          {copy.pdf.sectionVerdict.toUpperCase()}
        </Text>
        <View
          style={[styles.summaryCard, { borderLeftColor: verdict.text }]}
          wrap={false}
        >
          <View style={[styles.verdictBadge, { backgroundColor: verdict.tint }]}>
            <Text style={[styles.verdictBadgeText, { color: verdict.text }]}>
              {copy.verdictLabels[response.verdict]}
            </Text>
          </View>
          <Text style={styles.verdictNote}>{copy.verdictNotes[response.verdict]}</Text>

          <View style={styles.summaryDivider} />
          <View style={styles.summaryColumns}>
            <View style={styles.summaryColumn}>
              <Text style={styles.summaryLabel}>{copy.pdf.regimeLine.toUpperCase()}</Text>
              <Text style={styles.summaryValue}>{response.regime.label}</Text>
            </View>
            <View style={styles.summaryColumn}>
              <Text style={styles.summaryLabel}>{copy.pdf.recommendedLine.toUpperCase()}</Text>
              <Text style={styles.summaryValue}>
                {response.recommended_permit ? permitLabel(response.recommended_permit, lang) : "N/A"}
              </Text>
            </View>
          </View>

          {response.non_applicable_permits.length > 0 && (
            <View style={styles.warnBox}>
              <Text style={styles.warnText}>
                {copy.nonApplicableWarning(
                  response.non_applicable_permits.map((p) => permitLabel(p, lang)).join(" ; "),
                )}
              </Text>
            </View>
          )}

          {response.caveats?.map((caveat, idx) => (
            <View key={idx} style={styles.warnBox}>
              <Text style={styles.warnText}>{caveat}</Text>
            </View>
          ))}
        </View>

        {/* Deterministic checks — 2x2 grid */}
        <Text style={styles.sectionHeader}>{copy.pdf.sectionChecks.toUpperCase()}</Text>
        <View style={styles.checksGrid}>
          {response.checks.map((check) => {
            const status = STATUS_PDF[check.status];
            // Empty-state notes mirror the web cards: skipped, outage (employer and
            // local office) and SIRENE miss (employer) render one neutral note line.
            const note =
              check.status === "skipped"
                ? skippedNote(check.name, lang)
                : check.status === "unavailable" &&
                    (check.name === "employer" || check.name === "local_office")
                  ? copy.unavailableNote
                  : check.status === "not_listed" && check.name === "employer"
                    ? copy.employerNotListedNote
                    : null;
            return (
              <View key={check.name} style={styles.checkCard} wrap={false}>
                <View style={styles.checkHeader}>
                  <Text style={styles.checkTitle}>{copy.checkTitles[check.name]}</Text>
                  <View style={[styles.statusPill, { backgroundColor: status.tint }]}>
                    <Text style={[styles.statusPillText, { color: status.text }]}>
                      {copy.statusLabels[check.status]}
                    </Text>
                  </View>
                </View>
                {note !== null ? (
                  <Text style={styles.checkNote}>{note}</Text>
                ) : (
                  checkLines(check, lang).map((line) => (
                    <Text key={line} style={styles.checkLine}>
                      {line}
                    </Text>
                  ))
                )}
              </View>
            );
          })}
        </View>

        {/* Grounded summary */}
        <Text style={styles.sectionHeader}>{copy.pdf.sectionSummary.toUpperCase()}</Text>
        <Text style={styles.body}>{response.summary || copy.emptySummary}</Text>

        {/* Citations */}
        <Text style={styles.sectionHeader}>{copy.pdf.sectionCitations.toUpperCase()}</Text>
        {response.citations.map((c) => (
          <View key={c.n} style={styles.citation} wrap={false}>
            <Text style={styles.citationTitle}>
              {/* Internal storage ids (treaty:…, fact_sheet:…, tool:…) are never printed. */}
              <Text style={{ fontFamily: "Helvetica-Bold" }}>
                [{c.n}]{isInternalCitationRef(c.ref) ? "" : ` ${c.ref}`}
              </Text>
              {" · "}
              {c.title} ({copy.inForceDate} {c.in_force_date})
            </Text>
            {safeHref(c.url) ? (
              <Link src={c.url} style={styles.url}>
                {c.url}
              </Link>
            ) : (
              <Text style={styles.url}>{c.url}</Text>
            )}
          </View>
        ))}

        <Text style={styles.disclaimer}>{response.disclaimer}</Text>

        {/* Fixed bottom footer */}
        <View style={styles.footer} fixed>
          <Text style={{ flex: 1 }}>{copy.licenceFooter}</Text>
          <Text
            render={({ pageNumber, totalPages }) =>
              `${copy.pdf.page} ${pageNumber} ${copy.pdf.of} ${totalPages}`
            }
          />
        </View>
      </Page>
    </Document>
  );
}

/**
 * The download button, rendered by `ResultView` through
 * `next/dynamic(() => import("./CompliancePdf"), { ssr: false })` — exporting a
 * component from this module is what keeps `@react-pdf/renderer` out of the SSR bundle.
 */
export default function CompliancePdfButton({
  response,
  lang,
}: {
  response: EligibilityResponse;
  lang: Lang;
}) {
  const [busy, setBusy] = useState(false);
  const copy = CHECK_COPY[lang];

  async function handleClick() {
    if (busy) return;
    setBusy(true);
    try {
      const blob = await ReactPDF.pdf(<PdfDocument response={response} lang={lang} />).toBlob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `permipath-compliance-summary-${response.in_force_as_of}.pdf`;
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 5_000);
    } finally {
      setBusy(false);
    }
  }

  return (
    <button
      type="button"
      onClick={handleClick}
      disabled={busy}
      className="inline-flex h-10 items-center justify-center gap-2 rounded-full border border-black/[0.08] bg-white px-4 text-sm font-semibold text-[#1F1F1F] shadow-xs transition-colors hover:bg-black/[0.04] disabled:cursor-not-allowed disabled:opacity-60 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800"
    >
      <svg
        xmlns="http://www.w3.org/2000/svg"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        className="h-4 w-4"
        aria-hidden="true"
      >
        <path d="M12 15V3" />
        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
        <path d="m7 10 5 5 5-5" />
      </svg>
      {busy ? copy.generatingPdf : copy.downloadPdf}
    </button>
  );
}
