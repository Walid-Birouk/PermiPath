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
 */

import { useState } from "react";
import ReactPDF, { Document, Page, StyleSheet, Text, View } from "@react-pdf/renderer";

import { formatEur, type EligibilityResponse, type Lang } from "../../lib/eligibility";
import { CHECK_COPY, permitLabel } from "./check-i18n";

const styles = StyleSheet.create({
  page: { paddingTop: 36, paddingBottom: 40, paddingHorizontal: 42, fontSize: 9, fontFamily: "Helvetica" },
  brand: { fontSize: 9, fontFamily: "Helvetica-Bold", color: "#1a56db" },
  title: { fontSize: 17, fontFamily: "Helvetica-Bold", marginTop: 2 },
  subtitle: { fontSize: 9, color: "#5f6368", marginTop: 2 },
  hr: { borderBottomWidth: 1, borderBottomColor: "#d9dce3", marginVertical: 10 },
  section: { fontSize: 10, fontFamily: "Helvetica-Bold", marginBottom: 4, marginTop: 8 },
  row: { flexDirection: "row", justifyContent: "space-between", marginBottom: 2 },
  verdictBox: {
    borderLeftWidth: 3,
    paddingLeft: 8,
    paddingVertical: 2,
    marginBottom: 6,
  },
  checkRow: { flexDirection: "row", marginBottom: 2 },
  body: { lineHeight: 1.5, textAlign: "justify" },
  citation: { marginBottom: 4 },
  citationTitle: { fontFamily: "Helvetica-Bold" },
  url: { color: "#1a56db", fontSize: 8 },
  disclaimer: { marginTop: 10, fontSize: 8, color: "#5f6368" },
  footer: { position: "absolute", bottom: 24, left: 42, right: 42, flexDirection: "row", justifyContent: "space-between", fontSize: 8, color: "#9aa0a6" },
});

const VERDICT_COLOR: Record<EligibilityResponse["verdict"], string> = {
  eligible: "#047857",
  conditional: "#b45309",
  ineligible: "#b91c1c",
  needs_review: "#1a56db",
};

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
      lines.push(`${lang === "fr" ? "Arrêté du" : "Order of"} ${str("arrete_date")}${str("arrete_nor") ? ` — NOR ${str("arrete_nor")}` : ""}`);
    }
    if (str("job_label")) lines.push(str("job_label")!);
  } else if (check.name === "employer") {
    if (str("nom_complet")) lines.push(`${str("nom_complet")!} (SIREN ${str("siren") ?? "?"})`);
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
  return (
    <Document title={`${copy.pdf.title} — ${copy.pdf.subtitle}`} language={lang}>
      <Page size="A4" style={styles.page}>
        <Text style={styles.brand}>PermiPath — {copy.pdf.subtitle}</Text>
        <Text style={styles.title}>{copy.pdf.title}</Text>
        <Text style={styles.subtitle}>
          {copy.pdf.inForceLine} {response.in_force_as_of}
        </Text>
        <View style={styles.hr} />

        <Text style={styles.section}>{copy.pdf.sectionVerdict}</Text>
        <View style={[styles.verdictBox, { borderLeftColor: VERDICT_COLOR[response.verdict] }]}>
          <Text style={{ fontFamily: "Helvetica-Bold", fontSize: 12, color: VERDICT_COLOR[response.verdict] }}>
            {copy.verdictLabels[response.verdict]}
          </Text>
        </View>
        <View style={styles.row}>
          <Text>{copy.pdf.regimeLine}</Text>
          <Text style={{ fontFamily: "Helvetica-Bold" }}>{response.regime.label}</Text>
        </View>
        <View style={styles.row}>
          <Text>{copy.pdf.recommendedLine}</Text>
          <Text style={{ fontFamily: "Helvetica-Bold" }}>
            {response.recommended_permit ? permitLabel(response.recommended_permit, lang) : "—"}
          </Text>
        </View>
        {response.non_applicable_permits.length > 0 && (
          <View style={[styles.row, { flexDirection: "column" }]}>
            <Text>{copy.pdf.nonApplicableLine}</Text>
            <Text>{response.non_applicable_permits.map((p) => permitLabel(p, lang)).join(", ")}</Text>
          </View>
        )}

        <Text style={styles.section}>{copy.pdf.sectionChecks}</Text>
        {response.checks.map((check) => (
          <View key={check.name} style={{ marginBottom: 4 }}>
            <View style={styles.checkRow}>
              <Text style={{ fontFamily: "Helvetica-Bold" }}>{copy.checkTitles[check.name]}</Text>
              <Text> — {copy.statusLabels[check.status]}</Text>
            </View>
            {checkLines(check, lang).map((line) => (
              <Text key={line} style={{ marginLeft: 10, fontSize: 8 }}>
                {line}
              </Text>
            ))}
          </View>
        ))}

        <Text style={styles.section}>{copy.pdf.sectionSummary}</Text>
        <Text style={styles.body}>{response.summary || copy.emptySummary}</Text>

        <Text style={styles.section}>{copy.pdf.sectionCitations}</Text>
        {response.citations.map((c) => (
          <View key={c.n} style={styles.citation} wrap={false}>
            <Text>
              <Text style={styles.citationTitle}>
                [{c.n}] {c.ref}
              </Text>
              {" — "}
              {c.title} ({copy.inForceDate} {c.in_force_date})
            </Text>
            <Text style={styles.url}>{c.url}</Text>
          </View>
        ))}

        <Text style={styles.disclaimer}>{response.disclaimer}</Text>

        <View style={styles.footer} fixed>
          <Text>{copy.licenceFooter}</Text>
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
      className="inline-flex h-10 items-center justify-center gap-2 rounded-xl border border-black/[0.07] bg-white px-4 text-sm font-semibold text-[#1F1F1F] shadow-xs transition-colors hover:bg-black/[0.04] disabled:cursor-not-allowed disabled:opacity-60 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800"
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
