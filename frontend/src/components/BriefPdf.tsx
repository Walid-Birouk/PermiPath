"use client";

import { useState } from "react";
import ReactPDF, { Document, Link, Page, StyleSheet, Text, View } from "@react-pdf/renderer";

import type { AskResponse, Lang } from "../app/i18n";
import { safeHref } from "../lib/safe-href";

const BLUE = "#1A56DB";
const CARD_BG = "#F8FAFC";
const HAIRLINE = "#E2E8F0";
const MUTED = "#64748B";
const BODY = "#334155";
const INK = "#0F172A";
const GREEN = "#065F46";
const RED = "#991B1B";

const styles = StyleSheet.create({
  page: {
    paddingTop: 36,
    paddingBottom: 52,
    paddingHorizontal: 36,
    fontSize: 9.5,
    fontFamily: "Helvetica",
    color: BODY,
    lineHeight: 1.45,
  },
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
  accentBar: { height: 3, backgroundColor: BLUE, borderRadius: 2, marginTop: 10 },
  questionBox: {
    marginTop: 14,
    padding: 10,
    backgroundColor: CARD_BG,
    borderRadius: 6,
    borderWidth: 1,
    borderColor: HAIRLINE,
  },
  sectionHeader: {
    fontSize: 8,
    fontFamily: "Helvetica-Bold",
    color: MUTED,
    letterSpacing: 1.2,
    marginTop: 14,
    marginBottom: 6,
    textTransform: "uppercase",
  },
  factRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    paddingVertical: 4,
    borderBottomWidth: 0.5,
    borderBottomColor: HAIRLINE,
  },
  factLabel: { fontSize: 8.5, color: MUTED, maxWidth: "55%" },
  factValue: { fontSize: 8.5, fontFamily: "Helvetica-Bold", color: INK, textAlign: "right" },
  factMeets: { color: GREEN },
  factFails: { color: RED },
  blockHeading: {
    fontSize: 10,
    fontFamily: "Helvetica-Bold",
    color: INK,
    marginTop: 8,
    marginBottom: 3,
  },
  paragraph: { fontSize: 9.5, color: BODY, marginBottom: 4 },
  bulletRow: { flexDirection: "row", gap: 6, marginBottom: 3, paddingLeft: 4 },
  gapBox: {
    marginTop: 10,
    padding: 8,
    backgroundColor: CARD_BG,
    borderLeftWidth: 2,
    borderLeftColor: MUTED,
    fontSize: 8.5,
    color: BODY,
  },
  sourceRow: { marginBottom: 4, fontSize: 8.5 },
  link: { color: BLUE, textDecoration: "none" },
  notice: {
    marginTop: 16,
    paddingTop: 8,
    borderTopWidth: 1,
    borderTopColor: HAIRLINE,
    fontSize: 8,
    color: MUTED,
  },
});

function BriefDocument({
  question,
  response,
  lang,
}: {
  question: string;
  response: AskResponse;
  lang: Lang;
}) {
  const isFr = lang === "fr";
  const today = new Date().toISOString().slice(0, 10);
  const blocks =
    response.blocks && response.blocks.length > 0
      ? response.blocks
      : [{ heading: null, style: "prose" as const, items: response.sentences }];

  return (
    <Document>
      <Page size="A4" style={styles.page}>
        <View style={styles.header}>
          <Text style={styles.brand}>PermiPath</Text>
          <View style={styles.headerRight}>
            <Text style={styles.headerDoc}>
              {isFr ? "Fiche de synthèse officielle" : "Verified Legal Brief"}
            </Text>
            <Text style={styles.headerDate}>{today}</Text>
          </View>
        </View>
        <View style={styles.accentBar} />

        <View style={styles.questionBox}>
          <Text style={{ fontSize: 8, color: MUTED, marginBottom: 2 }}>
            {isFr ? "Question" : "Question"}
          </Text>
          <Text style={{ fontSize: 10, fontFamily: "Helvetica-Bold", color: INK }}>
            {question}
          </Text>
        </View>

        {response.brief && (
          <View>
            <Text style={styles.sectionHeader}>
              {isFr ? "Cadre juridique & vérifications" : "Governing Regime & Verified Checks"}
            </Text>
            <View style={styles.factRow}>
              <Text style={styles.factLabel}>
                {isFr ? "Régime applicable" : "Governing regime"}
              </Text>
              <Text style={styles.factValue}>{response.brief.governing_regime.label}</Text>
            </View>
            {response.brief.verified_facts.map((fact, idx) => (
              <View key={idx} style={styles.factRow}>
                <Text style={styles.factLabel}>{fact.label}</Text>
                <Text
                  style={[
                    styles.factValue,
                    fact.status === "meets"
                      ? styles.factMeets
                      : fact.status === "fails"
                        ? styles.factFails
                        : {},
                  ]}
                >
                  {fact.value}
                  {fact.source ? ` [${fact.source}]` : ""}
                </Text>
              </View>
            ))}
          </View>
        )}

        {response.summary && (
          <View>
            <Text style={styles.sectionHeader}>
              {isFr ? "En résumé" : "Plain-Language Summary"}
            </Text>
            {response.summary
              .split(/\n+/)
              .map((p) => p.trim())
              .filter(Boolean)
              .map((para, idx) => (
                <Text key={idx} style={styles.paragraph}>
                  {para}
                </Text>
              ))}
          </View>
        )}

        <Text style={styles.sectionHeader}>
          {isFr ? "Cadre juridique détaillé" : "Official Legal Basis"}
        </Text>
        {blocks
          .map((block) => ({
            ...block,
            items: block.items.filter((item) => !item.role || item.role === "claim"),
          }))
          .filter((block) => block.items.length > 0)
          .map((block, bIdx) => (
            <View key={bIdx}>
              {block.heading && <Text style={styles.blockHeading}>{block.heading}</Text>}
              {block.items.map((item, sIdx) => {
                const cite =
                  item.sources.length > 0 ? ` [${item.sources.join(", ")}]` : "";
                if (block.style === "list") {
                  return (
                    <View key={sIdx} style={styles.bulletRow}>
                      <Text>•</Text>
                      <Text>
                        {item.text}
                        {cite}
                      </Text>
                    </View>
                  );
                }
                return (
                  <Text key={sIdx} style={styles.paragraph}>
                    {item.text}
                    {cite}
                  </Text>
                );
              })}
            </View>
          ))}

        {response.sentences
          .filter((item) => item.role === "gap")
          .map((item, gIdx) => (
            <View key={`gap-${gIdx}`} style={styles.gapBox}>
              <Text>{item.text}</Text>
            </View>
          ))}

        {response.local_office && (
          <View>
            <Text style={styles.sectionHeader}>
              {isFr ? "Préfecture compétente" : "Competent Prefecture"}
            </Text>
            <Text style={styles.paragraph}>
              {response.local_office.office_name}
              {response.local_office.address ? ` — ${response.local_office.address}` : ""}
            </Text>
            {safeHref(
              response.local_office.appointment_url ??
                response.local_office.website_url ??
                response.local_office.service_public_url,
            ) && (
              <Link
                src={
                  safeHref(
                    response.local_office.appointment_url ??
                      response.local_office.website_url ??
                      response.local_office.service_public_url,
                  )!
                }
                style={styles.link}
              >
                {response.local_office.appointment_url ??
                  response.local_office.website_url ??
                  response.local_office.service_public_url}
              </Link>
            )}
          </View>
        )}

        {response.sources.length > 0 && (
          <View>
            <Text style={styles.sectionHeader}>
              {isFr ? "Sources officielles" : "Official Sources"}
            </Text>
            {response.sources.map((src) => {
              const href = safeHref(src.url);
              return (
                <View key={src.n} style={styles.sourceRow}>
                  <Text>
                    [{src.n}] {src.title} ({isFr ? "en vigueur le" : "in force"} {src.in_force_on})
                  </Text>
                  {href && (
                    <Link src={href} style={styles.link}>
                      {href}
                    </Link>
                  )}
                </View>
              );
            })}
          </View>
        )}

        <View style={styles.notice}>
          {response.notices.map((n, i) => (
            <Text key={i}>{n}</Text>
          ))}
        </View>
      </Page>
    </Document>
  );
}

export interface BriefPdfButtonProps {
  question: string;
  response: AskResponse;
  lang: Lang;
  label: string;
  busyLabel: string;
}

export default function BriefPdfButton({
  question,
  response,
  lang,
  label,
  busyLabel,
}: BriefPdfButtonProps) {
  const [busy, setBusy] = useState(false);

  async function handleExport() {
    if (busy) return;
    setBusy(true);
    try {
      const blob = await ReactPDF.pdf(
        <BriefDocument question={question} response={response} lang={lang} />,
      ).toBlob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `permipath-brief-${new Date().toISOString().slice(0, 10)}.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 5000);
    } finally {
      setBusy(false);
    }
  }

  return (
    <button
      type="button"
      onClick={() => void handleExport()}
      disabled={busy}
      className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100 hover:text-slate-900 disabled:opacity-50 dark:text-zinc-400 dark:hover:bg-zinc-800/80 dark:hover:text-zinc-100"
    >
      {busy ? busyLabel : label}
    </button>
  );
}
