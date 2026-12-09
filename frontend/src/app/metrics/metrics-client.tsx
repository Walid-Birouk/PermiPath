"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { Lang } from "../i18n";
import { ThemeToggle } from "../theme-toggle";
import { BrandMark } from "../../components/brand-mark";
import { LangToggle } from "../../components/lang-toggle";

export interface RetrievalRun {
  id: string;
  step: string;
  label_fr: string;
  label_en: string;
  report: string;
  date: string;
  production: boolean;
  items: number;
  items_scored: number;
  chunks?: number | null;
  recall_at_5: number | null;
  recall_at_10: number | null;
  mrr: number | null;
  right_source_wins: number | null;
  latency_ms_p50: number | null;
  latency_ms_p95: number | null;
  by_category?: Record<string, CategorySlice> | null;
}

export interface CategorySlice {
  items: number;
  items_scored?: number;
  recall_at_10?: number | null;
  behaviour_accuracy?: number | null;
  expected_source_cited?: number | null;
  faithfulness?: number | null;
  [metric: string]: unknown;
}

export interface AgentRun {
  id: string;
  step: string;
  label_fr: string;
  label_en: string;
  report: string;
  date: string;
  production: boolean;
  eval_only: boolean;
  model: string | null;
  prompt: string | null;
  judge_model: string | null;
  items: number;
  follow_up_voice: number | null;
  prompt_tokens: number;
  completion_tokens: number;
  embedding_tokens: number;
  behaviour_accuracy: number | null;
  expected_source_cited: number | null;
  citation_precision: number | null;
  key_fact_figure_recall: number | null;
  items_citing_rules: number;
  removed_sentence_rate: number | null;
  faithfulness: number | null;
  sentences_supported: number;
  sentences_judged: number;
  items_with_unsupported: number;
  items_judged: number;
  latency_ms_p50: number | null;
  latency_ms_p95: number | null;
  judge_completion_tokens: number;
  by_category?: Record<string, CategorySlice> | null;
}

export interface CorpusStats {
  chunks: number | null;
  verified_rules: number;
}

export interface MetricsSnapshot {
  schema: string;
  golden_set: { name: string; version: number; verified_items: number };
  corpus?: CorpusStats;
  retrieval: RetrievalRun[];
  agent: AgentRun[];
}

interface PeriodUsage {
  period: string;
  queries: number;
  prompt_tokens: number;
  completion_tokens: number;
  embedding_tokens: number;
  avg_latency_ms: number | null;
  cost_usd: number;
  cost_breakdown: {
    input_usd: number;
    output_usd: number;
    embed_usd: number;
  };
  avg_cost_per_query_usd: number | null;
}

interface DailyUsage {
  day: string;
  visitors: number;
  questions: number;
  refused: number;
}

interface UsageSummary {
  model: string;
  embed_model: string;
  prompt_version: string;
  pricing: {
    chat_input_per_m: number;
    chat_output_per_m: number;
    embed_input_per_m: number;
  };
  monthly_cap_eur: number;
  daily_question_limit: number;
  account_daily_question_limit: number;
  cap_used_pct: number;
  estimated_queries_remaining: number | null;
  month: PeriodUsage;
  all_time: PeriodUsage;
  today: DailyUsage | null;
  last_30_days: DailyUsage[];
}

// Verified Mistral EU API list rates (USD per 1M tokens), matching `backend/app/limits.py`.
const DEEPSEEK_FLASH_INPUT_PER_M = 0.3;
const DEEPSEEK_FLASH_OUTPUT_PER_M = 1.2;
const GLM_INPUT_PER_M = 1.4;
const GLM_OUTPUT_PER_M = 4.4;

const VOLUME_PRESETS = [100, 500, 1000, 5000, 10000] as const;

const COPY = {
  fr: {
    navAsk: "Poser une question",
    navMetrics: "Métriques & Coûts",
    stackBadge: "Production UE · answer.md · Zéro requête stockée",
    title: "Qualité vérifiée & coûts réels",
    subtitle:
      "Fidélité article par article, préséance des accords bilatéraux DZ/TN/MA, coûts réels d’exécution (API Mistral UE, answer.md).",
    kpiBehaviour: "Réponses au bon comportement",
    kpiBehaviourHint: (items: number) => `${items} questions vérifiées · golden_v3`,
    kpiBehaviourInfo:
      "Sur les questions vérifiées (golden_v3), part où le comportement attendu est obtenu : répondre, refuser, orienter ou s’abstenir. Agent deepseek-flash + triage Jev, run du 2026-12-09.",
    kpiFaithfulness: "Fidélité des phrases",
    kpiFaithfulnessHint: (sup: number, tot: number, judge: string) =>
      `${sup}/${tot} phrases validées (juge ${judge})`,
    kpiFaithfulnessInfo:
      "Chaque phrase affichée est contrôlée par un juge distinct du modèle de production, face à l’extrait officiel cité. golden_v3, run du 2026-12-09.",
    kpiPrecedence: "Bonne source classée n°1",
    kpiPrecedenceInfo:
      "Part des questions où la source qui prime (accord bilatéral compétent, sinon fiche officielle) arrive première de la recherche hybride (BM25 + vecteur + préséance). golden_v3, run du 2026-12-09.",
    kpiRecall: "Source officielle retrouvée",
    kpiRecallInfo:
      "Part des questions où la bonne source officielle figure dans les 10 extraits retenus (rappel @10), avant génération. golden_v3, run du 2026-12-09.",
    kpiRunNote: "golden_v3 · run 2026-12-09",
    kpiUnitCost: "Coût moyen / question",
    kpiUnitCostLive: (cap: number, rem: number | null) =>
      rem !== null
        ? `Plafond ${cap.toFixed(0)} €/mois · ~${rem.toLocaleString("fr-FR")} questions restantes`
        : `Plafond mensuel ${cap.toFixed(0)} €/mois`,
    kpiUnitCostEst: "Estimation deepseek-v4-1-flash-1017 (API hors ligne)",

    costSectionTitle: "1. Coûts d’exécution en direct (Mistral API)",
    costSectionSub:
      "Compteurs de tokens agrégés dans Postgres (aucune question stockée). Tarifs officiels Mistral en USD, comptés 1:1 en EUR pour le plafond.",
    liveBadge: "En direct (Postgres)",
    offlineBadge: "Estimation locale (backend hors ligne)",
    refresh: "Actualiser",
    monthSpendLabel: "Dépense du mois en cours",
    capLabel: "Plafond mensuel",
    capUsed: "utilisé",
    queriesThisMonth: "Questions ce mois-ci",
    allTimeQueries: "Total cumulé",
    avgTokensLabel: "Empreinte moyenne / question",
    avgLatencyLabel: "Latence moyenne live",
    costDriversLabel: "Répartition du coût",
    driverInput: "Entrée (contexte RAG)",
    driverOutput: "Sortie (réponse JSON)",
    driverEmbed: "Embeddings",

    calcTitle: "Simulateur de coût mensuel",
    calcSub:
      "Coût mensuel estimé des deux modèles autorisés (API Mistral UE) au volume choisi, sur l’empreinte moyenne observée.",
    questionsPerMonth: "questions / mois",
    perDay: "/ jour",
    optFlash: "DeepSeek V4.1 Flash · deepseek-v4-1-flash-1017 · $0.30 / $1.20 / M",
    optFlashNote: (faith: string, savings: number) =>
      `${faith} de fidélité vérifiée · ${savings} % moins cher que zai-glm-5-3`,
    optMedium: "GLM 5.3 · zai-glm-5-3 · $1.40 / $4.40 / M",
    optMediumNote: "Réponse /ask par défaut (tarifs en vigueur de /api/usage)",
    exceedsCap: (cap: number) => `Dépasse le plafond actuel de ${cap.toFixed(0)} €/mois`,
    withinCap: (cap: number) => `Sous le plafond de ${cap.toFixed(0)} €/mois`,

    qualitySectionTitle: (setName: string, items: number, chunks: string) =>
      `2. Benchmarks corpus actuel & bout en bout (${setName} · ${items} questions vérifiées · ${chunks} extraits)`,
    qualitySectionSub: (setName: string) =>
      `Recherche hybride de production et agent bout en bout sur le jeu ${setName}.`,
    retrievalCardTitle: "Recherche hybride de production",
    agentCardTitle: (model: string) => `Agent bout en bout (${model} · answer.md)`,
    sliceTitle: (setName: string) => `Par tranche ${setName}`,
    sliceBehaviour: "comportement",
    sliceFaithfulness: "fidélité",
    prodBadge: "Production UE",
    metricRecall10: "Rappel@10",
    metricRightSource: "Source gagnante",
    metricFaithfulness: (judge: string) => `Fidélité (juge ${judge})`,
    metricBehaviour: "Comportement (répondre / refuser / orienter / s’abstenir)",
    metricExpectedSource: "Source officielle attendue citée",
    metricFollowUp: "Relances en voix utilisateur (D-031)",
    metricFigures: "Rappel des chiffres clés",
    footerRules: (cited: number, judged: number) => `Règles citées : ${cited}/${judged}`,
    footerGate: (rate: string) => `Porte de citation : ${rate} de phrases retirées`,
    footerLatency: (lat: string) => `Latence p50 : ${lat}`,

    visitorsSectionTitle: "Visiteurs & questions (30 derniers jours)",
    visitorsSectionSub:
      "Agrégats quotidiens uniquement : aucun contenu de question n'est stocké (zéro PII), les visiteurs sont comptés via un hash salé de l'IP.",
    todayLabel: "Aujourd'hui",
    visitorsLabel: "Visiteurs",
    questionsLabel: "Questions",
    refusedLabel: "Refusées (hors périmètre)",
    dailyLimitsLabel: "Limites quotidiennes de questions",
    anonymousLimitLabel: "anonyme",
    accountLimitLabel: "avec compte",

    methodTitle: "Méthodologie, garde-fous & confidentialité",
    methodCorpusItem: (chunks: string, rules: number, setName: string, items: number) =>
      `Corpus : ${chunks} extraits officiels, ${rules} règles vérifiées, jeu ${setName} (${items} questions vérifiées).`,
    methodItems: [
      "Juge distinct du modèle de production : chaque phrase est vérifiée face aux extraits officiels cités.",
      "Porte de citation mécanique : toute phrase non soutenue par une source citée est retirée avant affichage.",
      "Aucune question stockée (zéro PII), limite quotidienne par visiteur (hash salé de l’IP), plafond de dépense mensuel.",
    ],
  },
  en: {
    navAsk: "Ask a question",
    navMetrics: "Metrics & Costs",
    stackBadge: "EU Production · answer.md · Zero stored queries",
    title: "Verified quality & real running costs",
    subtitle:
      "Article-level faithfulness, DZ/TN/MA bilateral-agreement precedence, real running costs (Mistral EU API, answer.md).",
    kpiBehaviour: "Correct behaviour",
    kpiBehaviourHint: (items: number) => `${items} verified questions · golden_v3`,
    kpiBehaviourInfo:
      "Across the verified questions (golden_v3), the share where the expected behaviour is produced: answer, refuse, orient or abstain. deepseek-flash agent + Jev triage, 2026-12-09 run.",
    kpiFaithfulness: "Sentence faithfulness",
    kpiFaithfulnessHint: (sup: number, tot: number, judge: string) =>
      `${sup}/${tot} sentences verified (${judge} judge)`,
    kpiFaithfulnessInfo:
      "Every shown sentence is checked by a judge separate from the production model against the official excerpt it cites. golden_v3, 2026-12-09 run.",
    kpiPrecedence: "Right source ranked first",
    kpiPrecedenceInfo:
      "Share of questions where the source that must govern (competent bilateral treaty, else the official fact sheet) ranks first in hybrid retrieval (BM25 + vector + precedence). golden_v3, 2026-12-09 run.",
    kpiRecall: "Official source retrieved",
    kpiRecallInfo:
      "Share of questions where the right official source appears among the 10 kept chunks (recall@10), before any generation. golden_v3, 2026-12-09 run.",
    kpiRunNote: "golden_v3 · 2026-12-09 run",
    kpiUnitCost: "Avg cost / question",
    kpiUnitCostLive: (cap: number, rem: number | null) =>
      rem !== null
        ? `€${cap.toFixed(0)}/mo cap · ~${rem.toLocaleString("en-US")} questions left`
        : `€${cap.toFixed(0)}/mo spend cap`,
    kpiUnitCostEst: "deepseek-v4-1-flash-1017 estimate (API offline)",

    costSectionTitle: "1. Live running costs (Mistral API)",
    costSectionSub:
      "Aggregate token counters from Postgres (zero stored queries). Official Mistral USD list rates, counted 1:1 as EUR for the safety cap.",
    liveBadge: "Live (Postgres)",
    offlineBadge: "Local estimate (backend offline)",
    refresh: "Refresh",
    monthSpendLabel: "Current month spend",
    capLabel: "Monthly cap",
    capUsed: "used",
    queriesThisMonth: "Queries this month",
    allTimeQueries: "All-time total",
    avgTokensLabel: "Avg tokens / question",
    avgLatencyLabel: "Live avg latency",
    costDriversLabel: "Where the cost goes",
    driverInput: "Input (RAG context)",
    driverOutput: "Output (JSON answer)",
    driverEmbed: "Embeddings",

    calcTitle: "Monthly cost simulator",
    calcSub:
      "Estimated monthly cost of the two allowed models (Mistral EU API) at the chosen volume, on the observed average token footprint.",
    questionsPerMonth: "questions / month",
    perDay: "/ day",
    optFlash: "DeepSeek V4.1 Flash · deepseek-v4-1-flash-1017 · $0.30 / $1.20 / M",
    optFlashNote: (faith: string, savings: number) =>
      `${faith} verified faithfulness · ${savings}% cheaper than zai-glm-5-3`,
    optMedium: "GLM 5.3 · zai-glm-5-3 · $1.40 / $4.40 / M",
    optMediumNote: "Default /ask tier (live /api/usage rates)",
    exceedsCap: (cap: number) => `Exceeds current €${cap.toFixed(0)}/mo cap`,
    withinCap: (cap: number) => `Within €${cap.toFixed(0)}/mo cap`,

    qualitySectionTitle: (setName: string, items: number, chunks: string) =>
      `2. Current corpus & end-to-end benchmarks (${setName} · ${items} verified items · ${chunks} chunks)`,
    qualitySectionSub: (setName: string) =>
      `Production hybrid retrieval and end-to-end agent on the ${setName} set.`,
    retrievalCardTitle: "Production hybrid retrieval",
    agentCardTitle: (model: string) => `End-to-end agent (${model} · answer.md)`,
    sliceTitle: (setName: string) => `By slice (${setName})`,
    sliceBehaviour: "behaviour",
    sliceFaithfulness: "faithfulness",
    prodBadge: "EU Production",
    metricRecall10: "Recall@10",
    metricRightSource: "Right source wins",
    metricFaithfulness: (judge: string) => `Faithfulness (${judge} judge)`,
    metricBehaviour: "Behaviour (answer / refuse / handoff / abstain)",
    metricExpectedSource: "Expected official source cited",
    metricFollowUp: "User-voice follow-ups (D-031)",
    metricFigures: "Key-fact figure recall",
    footerRules: (cited: number, judged: number) => `Rules cited: ${cited}/${judged}`,
    footerGate: (rate: string) => `Citation gate: ${rate} of sentences removed`,
    footerLatency: (lat: string) => `Latency p50: ${lat}`,

    visitorsSectionTitle: "Visitors & questions (last 30 days)",
    visitorsSectionSub:
      "Daily aggregates only: no question content is stored (zero PII); visitors are counted via a salted IP hash.",
    todayLabel: "Today",
    visitorsLabel: "Visitors",
    questionsLabel: "Questions",
    refusedLabel: "Refused (out of scope)",
    dailyLimitsLabel: "Daily question limits",
    anonymousLimitLabel: "anonymous",
    accountLimitLabel: "with account",

    methodTitle: "Methodology, guardrails & privacy",
    methodCorpusItem: (chunks: string, rules: number, setName: string, items: number) =>
      `Corpus: ${chunks} official chunks, ${rules} verified rules, ${setName} set (${items} verified items).`,
    methodItems: [
      "Judge separate from the production model: every sentence is checked against the official excerpts it cites.",
      "Mechanical citation gate: any sentence not supported by a cited source is removed before display.",
      "No queries stored (zero PII), daily per-visitor limit (salted IP hash), monthly spend cap.",
    ],
  },
} as const;

function pct(value: number | null): string {
  if (value === null) return "—";
  return `${(value * 100).toFixed(1)}%`;
}

// Locale-pinned integer formatting: a bare toLocaleString() renders differently on the
// server (Node ICU default) and in the browser, which breaks hydration (6,081 vs 6.081).
function fmtInt(value: number, lang: Lang): string {
  return value.toLocaleString(lang === "fr" ? "fr-FR" : "en-US");
}

// Pure-CSS hover/focus tooltip (no JS state, SSR-safe): the "i" badge reveals a short
// explanation card on hover, so KPI labels stay plain and the detail is one glance away.
function Info({ text }: { text: string }) {
  return (
    <span className="group relative inline-flex shrink-0">
      <span
        tabIndex={0}
        role="note"
        aria-label={text}
        className="flex h-3.5 w-3.5 cursor-help items-center justify-center rounded-full border border-slate-400/70 text-[9px] leading-none text-slate-500 outline-none focus-visible:border-slate-600 dark:border-zinc-600 dark:text-zinc-400"
      >
        i
      </span>
      <span className="pointer-events-none absolute left-1/2 top-full z-20 mt-1.5 w-60 -translate-x-1/2 rounded-lg border border-slate-300 bg-white p-2.5 text-[11px] leading-snug text-slate-700 opacity-0 shadow-lg transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-300">
        {text}
      </span>
    </span>
  );
}

function fmtMs(ms: number | null): string {
  if (ms === null) return "—";
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  return `${Math.round(ms)} ms`;
}

function fmtUsd(amount: number): string {
  if (amount === 0) return "$0.00";
  if (amount < 0.01) return `$${amount.toFixed(4)}`;
  if (amount < 1) return `$${amount.toFixed(3)}`;
  return `$${amount.toFixed(2)}`;
}

function Bar({ value, color }: { value: number | null; color: string }) {
  const width = value === null ? 0 : Math.max(0, Math.min(100, value * 100));
  return (
    <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200/90 dark:bg-zinc-800">
      <div
        className={`h-full rounded-full transition-all duration-500 ${color}`}
        style={{ width: `${width}%` }}
      />
    </div>
  );
}

function MetricRow({
  label,
  value,
  metric,
  color,
}: {
  label: string;
  value: string;
  metric: number | null;
  color: string;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-slate-700 dark:text-zinc-400">{label}</span>
        <span className="shrink-0 font-mono font-semibold text-slate-900 dark:text-zinc-100">
          {value}
        </span>
      </div>
      <Bar value={metric} color={color} />
    </div>
  );
}

export function MetricsClient({ data }: { data: MetricsSnapshot }) {
  const [lang, setLang] = useState<Lang>("fr");
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [usageLoading, setUsageLoading] = useState(true);
  const [monthlyVolume, setMonthlyVolume] = useState<number>(500);

  const t = COPY[lang];

  const fetchUsage = useCallback(async () => {
    try {
      const res = await fetch("/api/usage", { cache: "no-store" });
      if (res.ok) {
        return (await res.json()) as UsageSummary;
      }
      return null;
    } catch {
      return null;
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    void fetchUsage().then((body) => {
      if (!cancelled) {
        setUsage(body);
        setUsageLoading(false);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [fetchUsage]);

  async function handleRefresh() {
    setUsageLoading(true);
    const body = await fetchUsage();
    setUsage(body);
    setUsageLoading(false);
  }

  const prodRet =
    data.retrieval.find((r) => r.production) ?? data.retrieval[data.retrieval.length - 1];
  const prodAgent =
    data.agent.find((a) => a.production) ?? data.agent[data.agent.length - 1];

  // Derive per-question token footprint from live Postgres data when available, else from
  // the archived production benchmark's own token totals.
  const liveRef =
    usage && usage.month.queries > 0
      ? usage.month
      : usage && usage.all_time.queries > 0
        ? usage.all_time
        : null;

  const avgPromptTokens = liveRef
    ? Math.round(liveRef.prompt_tokens / liveRef.queries)
    : Math.round(prodAgent.prompt_tokens / Math.max(1, prodAgent.items));
  const avgCompletionTokens = liveRef
    ? Math.round(liveRef.completion_tokens / liveRef.queries)
    : Math.round(prodAgent.completion_tokens / Math.max(1, prodAgent.items));
  const avgEmbedTokens = liveRef
    ? Math.round(liveRef.embedding_tokens / liveRef.queries)
    : Math.round(prodAgent.embedding_tokens / Math.max(1, prodAgent.items));

  const flashInRate = DEEPSEEK_FLASH_INPUT_PER_M;
  const flashOutRate = DEEPSEEK_FLASH_OUTPUT_PER_M;
  const glmInRate = usage?.pricing.chat_input_per_m ?? GLM_INPUT_PER_M;
  const glmOutRate = usage?.pricing.chat_output_per_m ?? GLM_OUTPUT_PER_M;
  const embedRate = usage?.pricing.embed_input_per_m ?? 0.1;
  const monthlyCap = usage?.monthly_cap_eur ?? 5.0;

  const flashUnitUsd =
    (avgPromptTokens * flashInRate +
      avgCompletionTokens * flashOutRate +
      avgEmbedTokens * embedRate) /
    1_000_000;
  const glmUnitUsd =
    (avgPromptTokens * glmInRate +
      avgCompletionTokens * glmOutRate +
      avgEmbedTokens * embedRate) /
    1_000_000;
  const flashSavingsPct = Math.round(
    ((glmUnitUsd - flashUnitUsd) / Math.max(glmUnitUsd, 1e-9)) * 100,
  );

  // KPI: live cost per query when live queries exist, else the benchmark model's unit cost.
  const unitCostUsd = liveRef?.avg_cost_per_query_usd ?? flashUnitUsd;

  const unitInputUsd = liveRef
    ? liveRef.cost_breakdown.input_usd / liveRef.queries
    : (avgPromptTokens * flashInRate) / 1_000_000;
  const unitOutputUsd = liveRef
    ? liveRef.cost_breakdown.output_usd / liveRef.queries
    : (avgCompletionTokens * flashOutRate) / 1_000_000;
  const unitEmbedUsd = liveRef
    ? liveRef.cost_breakdown.embed_usd / liveRef.queries
    : (avgEmbedTokens * embedRate) / 1_000_000;

  const inputShare = unitCostUsd > 0 ? (unitInputUsd / unitCostUsd) * 100 : 67;
  const outputShare = unitCostUsd > 0 ? (unitOutputUsd / unitCostUsd) * 100 : 33;
  const embedShare = Math.max(0, 100 - inputShare - outputShare);

  // Simulator projections
  const projFlashUsd = flashUnitUsd * monthlyVolume;
  const projGlmUsd = glmUnitUsd * monthlyVolume;

  const corpusChunks =
    data.corpus?.chunks ??
    [...data.retrieval].reverse().find((r) => r.chunks != null)?.chunks ??
    null;
  const chunksLabel =
    corpusChunks !== null ? fmtInt(corpusChunks, lang) : "—";
  const judgeModel = prodAgent.judge_model ?? "mistral-large-4-0";

  const verifiedRules = data.corpus?.verified_rules ?? 0;

  // Daily visitors/questions aggregates (new /usage fields): bars are scaled to
  // the 30-day maximum so both rows stay readable on the same card.
  const dailyUsage = usage?.last_30_days ?? [];
  const maxDailyVisitors = Math.max(1, ...dailyUsage.map((d) => d.visitors));
  const maxDailyQuestions = Math.max(1, ...dailyUsage.map((d) => d.questions));

  function retrievalBarRow(
    run: { id: string; label_fr: string; label_en: string; production: boolean },
    value: number | null,
    color: string,
    valueClass: string,
  ) {
    return (
      <div key={run.id} className="flex flex-col gap-1">
        <div className="flex items-center justify-between gap-2">
          <span
            className={`min-w-0 ${
              run.production
                ? "font-medium text-slate-900 dark:text-zinc-100"
                : "text-slate-700 dark:text-zinc-400"
            }`}
          >
            {lang === "fr" ? run.label_fr : run.label_en}
            {run.production && (
              <span className="ml-1.5 rounded-full bg-blue-700 px-1.5 py-0.5 text-[10px] font-semibold text-white dark:bg-blue-600">
                {t.prodBadge}
              </span>
            )}
          </span>
          <span className={`shrink-0 font-mono ${valueClass}`}>{pct(value)}</span>
        </div>
        <Bar value={value} color={color} />
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col bg-background text-foreground">
      {/* Top Bar */}
      <nav className="sticky top-0 z-20 border-b border-black/[0.05] bg-background/85 backdrop-blur-md dark:border-white/[0.06]">
        <div className="mx-auto flex h-14 w-full max-w-5xl items-center justify-between gap-4 px-5 sm:px-8">
          <div className="flex items-center gap-4">
            <Link href="/" className="flex items-center gap-2.5">
              <BrandMark size={28} />
              <span className="text-[15px] font-semibold tracking-tight text-slate-950 dark:text-zinc-50">
                PermiPath
              </span>
            </Link>
            <div className="flex items-center gap-1 text-xs font-medium">
              <Link
                href="/"
                className="rounded-lg px-2.5 py-1.5 text-slate-700 transition-colors hover:bg-slate-100 hover:text-slate-950 dark:text-zinc-400 dark:hover:bg-zinc-900 dark:hover:text-zinc-100"
              >
                ← {t.navAsk}
              </Link>
              <Link
                href="/metrics"
                aria-current="page"
                className="rounded-lg bg-blue-50 px-2.5 py-1.5 text-blue-700 dark:bg-blue-950/60 dark:text-blue-300"
              >
                {t.navMetrics}
              </Link>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <LangToggle lang={lang} onChange={setLang} />
            <ThemeToggle />
          </div>
        </div>
      </nav>

      <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-10 px-5 py-8 sm:px-8 sm:py-12">
        {/* Hero */}
        <header className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-[11px] font-medium text-blue-700 dark:border-blue-900/70 dark:bg-blue-950/60 dark:text-blue-300">
              {usage
                ? `${usage.model} · ${usage.prompt_version}`
                : `${prodAgent.model ?? "zai-glm-5-3"} · ${prodAgent.prompt ?? "answer"}`}
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-medium text-emerald-700 dark:border-emerald-900/70 dark:bg-emerald-950/60 dark:text-emerald-300">
              {t.stackBadge}
            </span>
          </div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-950 sm:text-3xl dark:text-zinc-50">
            {t.title}
          </h1>
          <p className="max-w-3xl text-sm leading-relaxed text-slate-700 dark:text-zinc-400">
            {t.subtitle}
          </p>
        </header>

        {/* Performance at a glance: 4 quality KPIs + cost, hover the ⓘ for what each measures */}
        <section className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-5">
          <div className="flex flex-col justify-between gap-2 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <span className="flex items-center gap-1 text-xs font-medium text-slate-700 dark:text-zinc-400">
              {t.kpiBehaviour}
              <Info text={t.kpiBehaviourInfo} />
            </span>
            <span className="font-mono text-3xl font-semibold tracking-tight text-slate-950 dark:text-zinc-50">
              {pct(prodAgent.behaviour_accuracy)}
            </span>
            <span className="text-xs leading-snug text-emerald-700 dark:text-emerald-400">
              {t.kpiBehaviourHint(data.golden_set.verified_items)}
            </span>
          </div>

          <div className="flex flex-col justify-between gap-2 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <span className="flex items-center gap-1 text-xs font-medium text-slate-700 dark:text-zinc-400">
              {t.kpiFaithfulness}
              <Info text={t.kpiFaithfulnessInfo} />
            </span>
            <span className="font-mono text-3xl font-semibold tracking-tight text-slate-950 dark:text-zinc-50">
              {pct(prodAgent.faithfulness)}
            </span>
            <span className="text-xs leading-snug text-emerald-700 dark:text-emerald-400">
              {t.kpiFaithfulnessHint(
                prodAgent.sentences_supported,
                prodAgent.sentences_judged,
                judgeModel,
              )}
            </span>
          </div>

          <div className="flex flex-col justify-between gap-2 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <span className="flex items-center gap-1 text-xs font-medium text-slate-700 dark:text-zinc-400">
              {t.kpiPrecedence}
              <Info text={t.kpiPrecedenceInfo} />
            </span>
            <span className="font-mono text-3xl font-semibold tracking-tight text-slate-950 dark:text-zinc-50">
              {pct(prodRet.right_source_wins)}
            </span>
            <span className="text-xs leading-snug text-slate-500 dark:text-zinc-500">
              {t.kpiRunNote}
            </span>
          </div>

          <div className="flex flex-col justify-between gap-2 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <span className="flex items-center gap-1 text-xs font-medium text-slate-700 dark:text-zinc-400">
              {t.kpiRecall}
              <Info text={t.kpiRecallInfo} />
            </span>
            <span className="font-mono text-3xl font-semibold tracking-tight text-slate-950 dark:text-zinc-50">
              {pct(prodRet.recall_at_10)}
            </span>
            <span className="text-xs leading-snug text-slate-500 dark:text-zinc-500">
              {t.kpiRunNote}
            </span>
          </div>

          <div className="flex flex-col justify-between gap-2 rounded-2xl border border-blue-200/90 bg-blue-50/40 p-5 shadow-xs dark:border-blue-900/70 dark:bg-blue-950/25">
            <span className="flex items-center gap-1 text-xs font-medium text-blue-700 dark:text-blue-300">
              {t.kpiUnitCost}
            </span>
            <span className="font-mono text-3xl font-semibold tracking-tight text-slate-950 dark:text-zinc-50">
              {fmtUsd(unitCostUsd)}
            </span>
            <span className="text-xs leading-snug text-slate-700 dark:text-zinc-400">
              {usage
                ? t.kpiUnitCostLive(usage.monthly_cap_eur, usage.estimated_queries_remaining)
                : t.kpiUnitCostEst}
            </span>
          </div>
        </section>

        {/* Section 1: Live Running Costs & Monthly Cost Simulator */}
        <section className="flex flex-col gap-5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex flex-col gap-1">
              <div className="flex flex-wrap items-center gap-2.5">
                <h2 className="text-lg font-semibold text-slate-950 dark:text-zinc-50">
                  {t.costSectionTitle}
                </h2>
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                    usage
                      ? "border border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-900/70 dark:bg-emerald-950/50 dark:text-emerald-300"
                      : "border border-amber-200 bg-amber-50 text-amber-800 dark:border-amber-900/70 dark:bg-amber-950/50 dark:text-amber-300"
                  }`}
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${usage ? "bg-emerald-500" : "bg-amber-500"}`}
                    aria-hidden="true"
                  />
                  {usage ? t.liveBadge : t.offlineBadge}
                </span>
              </div>
              <p className="max-w-3xl text-sm text-slate-700 dark:text-zinc-400">
                {t.costSectionSub}
              </p>
            </div>
            <button
              type="button"
              onClick={() => void handleRefresh()}
              disabled={usageLoading}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-50 disabled:opacity-50 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
            >
              {usageLoading ? "…" : t.refresh}
            </button>
          </div>

          {/* Live Spend & Cap Panel */}
          <div className="flex flex-col gap-5 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <div className="flex items-end justify-between gap-4">
              <div className="flex flex-col gap-1">
                <span className="text-xs font-medium text-slate-700 dark:text-zinc-400">
                  {t.monthSpendLabel} {usage ? `(${usage.month.period})` : ""}
                </span>
                <div className="flex items-baseline gap-2">
                  <span className="font-mono text-3xl font-semibold text-slate-950 dark:text-zinc-50">
                    {usage ? fmtUsd(usage.month.cost_usd) : "—"}
                  </span>
                  <span className="text-xs text-slate-700 dark:text-zinc-400">
                    / €{monthlyCap.toFixed(2)} {t.capLabel.toLowerCase()}
                  </span>
                </div>
              </div>
              <span className="rounded-full bg-slate-100 px-2.5 py-1 font-mono text-xs font-semibold text-slate-700 dark:bg-zinc-800 dark:text-zinc-300">
                {usage ? `${usage.cap_used_pct.toFixed(1)}% ${t.capUsed}` : "—"}
              </span>
            </div>

            <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-200/90 dark:bg-zinc-800">
              <div
                className="h-full rounded-full bg-blue-700 transition-all duration-500 dark:bg-blue-600"
                style={{ width: `${Math.min(100, usage?.cap_used_pct ?? 0)}%` }}
              />
            </div>

            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="rounded-xl bg-slate-50 p-3 dark:bg-zinc-950/60">
                <div className="text-[11px] text-slate-700 dark:text-zinc-400">
                  {t.queriesThisMonth}
                </div>
                <div className="mt-1 font-mono text-lg font-semibold text-slate-950 dark:text-zinc-50">
                  {usage ? fmtInt(usage.month.queries, lang) : "—"}
                </div>
              </div>
              <div className="rounded-xl bg-slate-50 p-3 dark:bg-zinc-950/60">
                <div className="text-[11px] text-slate-700 dark:text-zinc-400">
                  {t.allTimeQueries}
                </div>
                <div className="mt-1 font-mono text-lg font-semibold text-slate-950 dark:text-zinc-50">
                  {usage ? fmtInt(usage.all_time.queries, lang) : "—"}
                </div>
                {usage && (
                  <div className="font-mono text-[11px] text-slate-700 dark:text-zinc-500">
                    {fmtUsd(usage.all_time.cost_usd)}
                  </div>
                )}
              </div>
              <div className="rounded-xl bg-slate-50 p-3 dark:bg-zinc-950/60">
                <div className="text-[11px] text-slate-700 dark:text-zinc-400">
                  {t.avgTokensLabel}
                </div>
                <div className="mt-1 font-mono text-sm font-semibold text-slate-950 dark:text-zinc-50">
                  {fmtInt(avgPromptTokens, lang)} in
                </div>
                <div className="font-mono text-[11px] text-slate-700 dark:text-zinc-400">
                  {fmtInt(avgCompletionTokens, lang)} out · {fmtInt(avgEmbedTokens, lang)} emb
                </div>
              </div>
              <div className="rounded-xl bg-slate-50 p-3 dark:bg-zinc-950/60">
                <div className="text-[11px] text-slate-700 dark:text-zinc-400">
                  {t.avgLatencyLabel}
                </div>
                <div className="mt-1 font-mono text-lg font-semibold text-slate-950 dark:text-zinc-50">
                  {fmtMs(liveRef?.avg_latency_ms ?? prodAgent.latency_ms_p50)}
                </div>
              </div>
            </div>

            {/* Cost driver split bar */}
            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium text-slate-700 dark:text-zinc-300">
                  {t.costDriversLabel}
                </span>
                <span className="font-mono text-[11px] text-slate-700 dark:text-zinc-400">
                  {fmtUsd(unitInputUsd)} in + {fmtUsd(unitOutputUsd)} out + {fmtUsd(unitEmbedUsd)}{" "}
                  emb
                </span>
              </div>
              <div className="flex h-2.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-zinc-800">
                <div
                  className="h-full bg-blue-500"
                  style={{ width: `${inputShare}%` }}
                  title={t.driverInput}
                />
                <div
                  className="h-full bg-emerald-500"
                  style={{ width: `${outputShare}%` }}
                  title={t.driverOutput}
                />
                <div
                  className="h-full bg-sky-400"
                  style={{ width: `${Math.max(0.5, embedShare)}%` }}
                  title={t.driverEmbed}
                />
              </div>
              <div className="flex flex-wrap items-center gap-4 text-[11px] text-slate-700 dark:text-zinc-400">
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-blue-500" aria-hidden="true" />
                  {t.driverInput} ({inputShare.toFixed(0)}%)
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-emerald-500" aria-hidden="true" />
                  {t.driverOutput} ({outputShare.toFixed(0)}%)
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-sky-400" aria-hidden="true" />
                  {t.driverEmbed} (&lt;0.1%)
                </span>
              </div>
            </div>
          </div>

          {/* Interactive Monthly Cost Simulator */}
          <div className="flex flex-col gap-4 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold text-slate-950 dark:text-zinc-50">
                  {t.calcTitle}
                </h3>
                <p className="text-xs text-slate-700 dark:text-zinc-400">{t.calcSub}</p>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {VOLUME_PRESETS.map((vol) => (
                  <button
                    key={vol}
                    type="button"
                    onClick={() => setMonthlyVolume(vol)}
                    className={`rounded-lg border px-2.5 py-1 font-mono text-xs font-medium transition-colors ${
                      monthlyVolume === vol
                        ? "border-blue-500 bg-blue-50 text-blue-700 dark:border-blue-400 dark:bg-blue-950/60 dark:text-blue-300"
                        : "border-slate-300 bg-slate-50 text-slate-700 hover:bg-slate-100 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-400 dark:hover:bg-zinc-800"
                    }`}
                  >
                    {fmtInt(vol, lang)}
                  </button>
                ))}
              </div>
            </div>

            <div className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between text-xs">
                <span className="font-mono font-semibold text-slate-900 dark:text-zinc-100">
                  {fmtInt(monthlyVolume, lang)} {t.questionsPerMonth}
                </span>
                <span className="font-mono text-slate-700 dark:text-zinc-400">
                  ~{fmtInt(Math.max(1, Math.round(monthlyVolume / 30)), lang)} {t.perDay}
                </span>
              </div>
              <input
                type="range"
                min={50}
                max={10000}
                step={50}
                value={monthlyVolume}
                onChange={(e) => setMonthlyVolume(Number(e.target.value))}
                aria-label={t.calcTitle}
                className="h-2 w-full cursor-pointer accent-blue-600 dark:accent-blue-400"
              />
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              {/* DeepSeek V4.1 Flash (production benchmark model) */}
              <div className="flex flex-col justify-between gap-4 rounded-2xl border border-blue-200/80 bg-blue-50/40 p-5 dark:border-blue-900/60 dark:bg-blue-950/25">
                <div className="flex flex-col gap-1">
                  <div className="text-sm font-semibold text-slate-900 dark:text-zinc-100">
                    {t.optFlash}
                  </div>
                  <div className="text-xs text-slate-700 dark:text-zinc-400">
                    {t.optFlashNote(pct(prodAgent.faithfulness), flashSavingsPct)}
                  </div>
                </div>
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <span className="font-mono text-3xl font-semibold text-slate-950 dark:text-zinc-50">
                    {fmtUsd(projFlashUsd)}
                  </span>
                  <span
                    className={`text-xs font-medium ${
                      projFlashUsd > monthlyCap
                        ? "text-amber-700 dark:text-amber-400"
                        : "text-emerald-700 dark:text-emerald-400"
                    }`}
                  >
                    {projFlashUsd > monthlyCap
                      ? t.exceedsCap(monthlyCap)
                      : t.withinCap(monthlyCap)}
                  </span>
                </div>
              </div>

              {/* GLM 5.3 (default /ask tier) */}
              <div className="flex flex-col justify-between gap-4 rounded-2xl border border-slate-300 bg-slate-50/70 p-5 dark:border-zinc-800 dark:bg-zinc-950/60">
                <div className="flex flex-col gap-1">
                  <div className="text-sm font-semibold text-slate-900 dark:text-zinc-100">
                    {t.optMedium}
                  </div>
                  <div className="text-xs text-slate-700 dark:text-zinc-400">
                    {t.optMediumNote}
                  </div>
                </div>
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <span className="font-mono text-3xl font-semibold text-slate-950 dark:text-zinc-50">
                    {fmtUsd(projGlmUsd)}
                  </span>
                  <span
                    className={`text-xs font-medium ${
                      projGlmUsd > monthlyCap
                        ? "text-amber-700 dark:text-amber-400"
                        : "text-emerald-700 dark:text-emerald-400"
                    }`}
                  >
                    {projGlmUsd > monthlyCap
                      ? t.exceedsCap(monthlyCap)
                      : t.withinCap(monthlyCap)}
                  </span>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Section 2: Current Corpus & End-to-End Benchmarks */}
        <section className="flex flex-col gap-5">
          <div>
            <h2 className="text-lg font-semibold text-slate-950 dark:text-zinc-50">
              {t.qualitySectionTitle(
                data.golden_set.name,
                data.golden_set.verified_items,
                chunksLabel,
              )}
            </h2>
            <p className="text-sm text-slate-700 dark:text-zinc-400">
              {t.qualitySectionSub(data.golden_set.name)}
            </p>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            {/* Card 1: Production hybrid retrieval (run labels carry set + item counts) */}
            <div className="flex flex-col gap-4 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
              <h3 className="text-sm font-semibold text-slate-950 dark:text-zinc-50">
                {t.retrievalCardTitle}
              </h3>

              <div className="flex flex-col gap-3 text-xs">
                <div className="flex flex-col gap-2">
                  <span className="font-semibold text-slate-900 dark:text-zinc-100">
                    {t.metricRecall10}
                  </span>
                  {data.retrieval.map((run) =>
                    retrievalBarRow(
                      run,
                      run.recall_at_10,
                      run.production ? "bg-blue-700 dark:bg-blue-600" : "bg-slate-400 dark:bg-zinc-600",
                      run.production
                        ? "font-semibold text-blue-600 dark:text-blue-400"
                        : "text-slate-700 dark:text-zinc-400",
                    ),
                  )}
                </div>

                <div className="my-1 border-t border-slate-200 dark:border-zinc-800/80" />

                <div className="flex flex-col gap-2">
                  <span className="font-semibold text-slate-900 dark:text-zinc-100">
                    {t.metricRightSource}
                  </span>
                  {data.retrieval.map((run) =>
                    retrievalBarRow(
                      run,
                      run.right_source_wins,
                      run.production ? "bg-emerald-500" : "bg-slate-400 dark:bg-zinc-600",
                      run.production
                        ? "font-semibold text-emerald-600 dark:text-emerald-400"
                        : "text-slate-700 dark:text-zinc-400",
                    ),
                  )}
                </div>
              </div>
            </div>

            {/* Card 2: End-to-end agent (current answer.md engine) */}
            <div className="flex flex-col gap-4 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-slate-950 dark:text-zinc-50">
                  {t.agentCardTitle(prodAgent.model ?? "")}
                </h3>
                <span className="rounded-full bg-blue-700 px-2 py-0.5 text-[10px] font-semibold text-white dark:bg-blue-600">
                  {t.prodBadge}
                </span>
              </div>

              <div className="flex flex-col gap-3 text-xs">
                <MetricRow
                  label={t.metricFaithfulness(judgeModel)}
                  value={`${pct(prodAgent.faithfulness)} (${prodAgent.sentences_supported}/${prodAgent.sentences_judged})`}
                  metric={prodAgent.faithfulness}
                  color="bg-emerald-500"
                />
                <MetricRow
                  label={t.metricBehaviour}
                  value={pct(prodAgent.behaviour_accuracy)}
                  metric={prodAgent.behaviour_accuracy}
                  color="bg-blue-700 dark:bg-blue-600"
                />
                <MetricRow
                  label={t.metricExpectedSource}
                  value={pct(prodAgent.expected_source_cited)}
                  metric={prodAgent.expected_source_cited}
                  color="bg-blue-700 dark:bg-blue-600"
                />
                <MetricRow
                  label={t.metricFollowUp}
                  value={pct(prodAgent.follow_up_voice)}
                  metric={prodAgent.follow_up_voice}
                  color="bg-blue-700 dark:bg-blue-600"
                />
                <MetricRow
                  label={t.metricFigures}
                  value={pct(prodAgent.key_fact_figure_recall)}
                  metric={prodAgent.key_fact_figure_recall}
                  color="bg-blue-700 dark:bg-blue-600"
                />
              </div>

              {prodAgent.by_category && (
                <div className="flex flex-col gap-1 border-t border-slate-200 pt-3 text-[11px] text-slate-700 dark:border-zinc-800/80 dark:text-zinc-400">
                  <span className="font-semibold text-slate-900 dark:text-zinc-100">
                    {t.sliceTitle(data.golden_set.name)}
                  </span>
                  {Object.entries(prodAgent.by_category).map(([cat, s]) => (
                    <span key={cat}>
                      {cat} ({s.items}) — {t.sliceBehaviour}: {pct(s.behaviour_accuracy ?? null)}
                      {s.faithfulness != null
                        ? ` · ${t.sliceFaithfulness}: ${pct(s.faithfulness)}`
                        : ""}
                    </span>
                  ))}
                </div>
              )}

              <div className="flex flex-wrap gap-x-4 gap-y-1 border-t border-slate-200 pt-3 text-[11px] text-slate-700 dark:border-zinc-800/80 dark:text-zinc-400">
                <span>{t.footerRules(prodAgent.items_citing_rules, prodAgent.items_judged)}</span>
                <span>{t.footerGate(pct(prodAgent.removed_sentence_rate))}</span>
                <span>{t.footerLatency(fmtMs(prodAgent.latency_ms_p50))}</span>
              </div>
            </div>
          </div>

        </section>

        {/* Section 3: daily visitors & questions aggregates (last 30 days) */}
        {usage && (usage.today || dailyUsage.length > 0) && (
          <section className="flex flex-col gap-5">
            <div>
              <h2 className="text-lg font-semibold text-slate-950 dark:text-zinc-50">
                {t.visitorsSectionTitle}
              </h2>
              <p className="max-w-3xl text-sm text-slate-700 dark:text-zinc-400">
                {t.visitorsSectionSub}
              </p>
            </div>

            <div className="flex flex-col gap-5 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
              {/* Today's counts at a glance */}
              {usage.today && (
                <div className="grid grid-cols-3 gap-3">
                  <div className="rounded-xl bg-slate-50 p-3 dark:bg-zinc-950/60">
                    <div className="text-[11px] text-slate-700 dark:text-zinc-400">
                      {t.todayLabel} · {t.visitorsLabel}
                    </div>
                    <div className="mt-1 font-mono text-lg font-semibold text-slate-950 dark:text-zinc-50">
                      {fmtInt(usage.today.visitors, lang)}
                    </div>
                  </div>
                  <div className="rounded-xl bg-slate-50 p-3 dark:bg-zinc-950/60">
                    <div className="text-[11px] text-slate-700 dark:text-zinc-400">
                      {t.todayLabel} · {t.questionsLabel}
                    </div>
                    <div className="mt-1 font-mono text-lg font-semibold text-slate-950 dark:text-zinc-50">
                      {fmtInt(usage.today.questions, lang)}
                    </div>
                  </div>
                  <div className="rounded-xl bg-slate-50 p-3 dark:bg-zinc-950/60">
                    <div className="text-[11px] text-slate-700 dark:text-zinc-400">
                      {t.todayLabel} · {t.refusedLabel}
                    </div>
                    <div className="mt-1 font-mono text-lg font-semibold text-slate-950 dark:text-zinc-50">
                      {fmtInt(usage.today.refused, lang)}
                    </div>
                  </div>
                </div>
              )}

              {/* Per-day bars: visitors (sky) and questions (blue), scaled to the
                  30-day maximum of each row */}
              <div className="flex flex-col gap-2 text-xs">
                <div className="flex items-center gap-3 pl-[4.5rem]">
                  <span className="flex-1 font-semibold text-slate-900 dark:text-zinc-100">
                    {t.visitorsLabel}
                  </span>
                  <span className="flex-1 font-semibold text-slate-900 dark:text-zinc-100">
                    {t.questionsLabel}
                  </span>
                </div>
                {dailyUsage.map((d) => (
                  <div key={d.day} className="flex items-center gap-3">
                    <span className="w-16 shrink-0 font-mono text-[10px] text-slate-500 dark:text-zinc-500">
                      {d.day}
                    </span>
                    <div className="flex flex-1 items-center gap-2">
                      <Bar value={d.visitors / maxDailyVisitors} color="bg-sky-400" />
                      <span className="w-10 shrink-0 text-right font-mono text-slate-700 dark:text-zinc-400">
                        {fmtInt(d.visitors, lang)}
                      </span>
                    </div>
                    <div className="flex flex-1 items-center gap-2">
                      <Bar value={d.questions / maxDailyQuestions} color="bg-blue-700 dark:bg-blue-600" />
                      <span className="w-10 shrink-0 text-right font-mono text-slate-700 dark:text-zinc-400">
                        {fmtInt(d.questions, lang)}
                      </span>
                    </div>
                  </div>
                ))}
              </div>

              {/* Anonymous vs account daily limits */}
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-slate-200 pt-3 text-[11px] text-slate-700 dark:border-zinc-800/80 dark:text-zinc-400">
                <span className="font-semibold text-slate-900 dark:text-zinc-100">
                  {t.dailyLimitsLabel}:
                </span>
                {usage.daily_question_limit != null && (
                  <span>
                    {t.anonymousLimitLabel} {fmtInt(usage.daily_question_limit, lang)}
                  </span>
                )}
                {usage.account_daily_question_limit != null && (
                  <span>
                    {t.accountLimitLabel} {fmtInt(usage.account_daily_question_limit, lang)}
                  </span>
                )}
              </div>
            </div>
          </section>
        )}

        {/* Methodology, Guardrails & Privacy */}
        <section className="rounded-2xl border border-slate-300 bg-slate-100 p-5 text-xs leading-relaxed text-slate-700 dark:border-zinc-800 dark:bg-zinc-900/50 dark:text-zinc-400">
          <h2 className="mb-2.5 text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-zinc-300">
            {t.methodTitle}
          </h2>
          <ul className="flex list-disc flex-col gap-1.5 pl-4">
            <li>
              {t.methodCorpusItem(
                chunksLabel,
                verifiedRules,
                data.golden_set.name,
                data.golden_set.verified_items,
              )}
            </li>
            {t.methodItems.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      </main>
    </div>
  );
}
