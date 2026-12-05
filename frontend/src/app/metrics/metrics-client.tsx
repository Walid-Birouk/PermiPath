"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { Lang } from "../i18n";
import { ThemeToggle } from "../theme-toggle";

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
  recall_at_5: number | null;
  recall_at_10: number | null;
  mrr: number | null;
  right_source_wins: number | null;
  latency_ms_p50: number | null;
  latency_ms_p95: number | null;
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
}

export interface MetricsSnapshot {
  schema: string;
  golden_set: { name: string; version: number; verified_items: number };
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
  cap_used_pct: number;
  estimated_queries_remaining: number | null;
  month: PeriodUsage;
  all_time: PeriodUsage;
}

// Reference averages used by the estimator before live queries exist in Postgres.
const DEFAULT_AVG_PROMPT_TOKENS = 4300;
const DEFAULT_AVG_COMPLETION_TOKENS = 420;
const DEFAULT_AVG_EMBED_TOKENS = 22;

// Verified against https://docs.mistral.ai/inference/pricing (USD per 1M tokens).
const MISTRAL_SMALL_INPUT_PER_M = 0.15;
const MISTRAL_SMALL_OUTPUT_PER_M = 0.6;
const MISTRAL_MEDIUM_CACHED_INPUT_PER_M = 0.15;
const DEEPSEEK_FLASH_INPUT_PER_M = 0.3;
const DEEPSEEK_FLASH_OUTPUT_PER_M = 1.2;
const ESTIMATED_SYSTEM_PROMPT_TOKENS = 900;

const VOLUME_PRESETS = [100, 500, 1000, 5000, 10000] as const;

const COPY = {
  fr: {
    navAsk: "Poser une question",
    navMetrics: "Métriques & Coûts",
    stackBadge: "Production UE · answer.v8 · Zéro requête stockée",
    title: "Qualité vérifiée & coûts réels",
    subtitle:
      "Ce que PermiPath garantit aux étudiants (fidélité aux textes officiels, préséance de l’accord de 1968, outils connectés) et ce que coûte réellement son exécution sur l’API Mistral (answer.v8).",
    kpiFaithfulness: "Fidélité vérifiée",
    kpiFaithfulnessHint: (sup: number, tot: number, delta: string) =>
      `${sup}/${tot} phrases validées par juge indépendant (${delta})`,
    kpiPrecedence: "Accord franco-algérien",
    kpiPrecedenceHint: (delta: string) =>
      `Priorité au traité de 1968 sur le CESEDA (${delta})`,
    kpiRecall: "Rappel officiel @10",
    kpiRecallHint: (delta: string) =>
      `Trouve le bon article officiel dans le top 10 (${delta})`,
    kpiUnitCost: "Coût moyen / question",
    kpiUnitCostLive: (cap: number, rem: number | null) =>
      rem !== null
        ? `Plafond ${cap.toFixed(0)} €/mois · ~${rem.toLocaleString("fr-FR")} questions restantes`
        : `Plafond mensuel ${cap.toFixed(0)} €/mois`,
    kpiUnitCostEst: "Estimation (API hors ligne)",

    costSectionTitle: "1. Coûts d’exécution en direct (Mistral API)",
    costSectionSub:
      "Calculés en temps réel à partir des compteurs de tokens agrégés dans Postgres (sans jamais stocker les questions). Tarifs officiels Mistral en USD, comptés 1:1 en EUR pour le plafond de sécurité.",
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
    rateCardTitle: "Grille tarifaire Mistral configurée",
    rateDocsLink: "Tarifs Mistral",
    apiDocsLink: "Docs API Mistral",
    perMillion: "/ 1M tokens",
    input: "Entrée",
    output: "Sortie",
    cachedInput: "Entrée cachée",

    calcTitle: "Simulateur de coût mensuel",
    calcSub:
      "Estimez votre facture Mistral selon le volume de questions, basé sur la taille moyenne observée de vos requêtes.",
    questionsPerMonth: "questions / mois",
    perDay: "/ jour",
    optProd: "Production actuelle · mistral-medium-2604",
    optProdNote: (faith: string) => `${faith} de fidélité · hébergé UE`,
    optCached: "Avec prompt caching (système ~900 tok)",
    optCachedNote: "Entrée cachée à 0,15 $/M (-90 % sur le prompt fixe)",
    optDeepSeekFlash: "Mistral UE · deepseek-v4-1-flash-1017",
    optDeepSeekFlashNote: (faith: string) => `${faith} de fidélité · 87,5 % comportement · ~5× moins cher`,
    optSmall: "Option économique · mistral-small-latest",
    optSmallNote: (faith: string) => `${faith} de fidélité · ~10× moins cher`,
    exceedsCap: (cap: number) => `Dépasse le plafond actuel de ${cap.toFixed(0)} €/mois`,
    withinCap: (cap: number) => `Sous le plafond de ${cap.toFixed(0)} €/mois`,

    qualitySectionTitle: "2. Benchmarks de qualité (dernier run jugé vs baseline)",
    qualitySectionSub:
      "Mesurés sur le jeu de référence v1 (32 questions officielles, dont 7 cas régis par l’accord franco-algérien de 1968). La production actuelle tourne en answer.v8.",
    v7NoteTitle: "Prompt en production : answer.v8",
    v7NoteBody:
      "Les benchmarks jugés ci-dessous correspondent à la dernière campagne complète (answer.v5/v7, 29/11–03/12/2026). La production utilise désormais answer.v8 (sections structurées, suivi multi-tours, extraction d’intentions silencieuse, outils : salaire, employeur, métiers en tension, préfecture) avec les mêmes garde-fous mécaniques de citation.",
    retrievalCardTitle: "Recherche de sources (Retrieval)",
    retrievalBefore: "Baseline Service-Public (bge-m3)",
    retrievalAfter: "Hybride + préséance + diversité + plafond par source (prod)",
    agentCardTitle: "Fidélité des réponses par modèle",
    prodBadge: "Production UE",
    evalOnlyBadge: "Éval uniquement",
    showTables: "Afficher les tableaux détaillés (evals/results/)",
    hideTables: "Masquer les tableaux détaillés",
    colRun: "Version",
    colRecall5: "Rappel@5",
    colRecall10: "Rappel@10",
    colMrr: "MRR",
    colRightSource: "Source gagnante",
    colLatency: "Latence p50",
    colFaithfulness: "Fidélité",
    colBehaviour: "Comportement",
    colFigures: "Rappel chiffres",
    colRulesCited: "Règles citées",
    colRemoved: "Retirées",

    methodTitle: "Méthodologie, garde-fous & confidentialité",
    methodItems: [
      "Jeu de référence v1 : 32 questions vérifiées (24 réponses, 3 refus hors périmètre, 3 orientations urgentes, 2 abstentions), dont 7 cas relevant de l’accord franco-algérien de 1968.",
      "Juge indépendant : chaque phrase est contrôlée par mistral-large-4-0 face aux extraits officiels cités (modèle distinct du modèle de production).",
      "Architecture actuelle (answer.v8) : graphe RAG hybride (FTS + vectoriel + préséance 1968) + outils connectés (seuils salariaux, annuaire entreprises DINUM, métiers en tension par région, préfecture compétente) + extraction d’intentions multi-tours.",
      "Garde-fous de coût : limite quotidienne par visiteur (hash salé de l’IP) et coupure automatique au plafond mensuel configuré.",
      "Confidentialité stricte : aucune question ni réponse n’est enregistrée en base ; seuls les métadonnées (latence, tokens, drapeaux d’eval) sont journalisées.",
    ],
  },
  en: {
    navAsk: "Ask a question",
    navMetrics: "Metrics & Costs",
    stackBadge: "EU Production · answer.v8 · Zero stored queries",
    title: "Verified quality & real running costs",
    subtitle:
      "What PermiPath guarantees for students (article-level faithfulness, 1968 Algerian Agreement precedence, connected tools) and what it actually costs to run on the Mistral API (answer.v8).",
    kpiFaithfulness: "Verified faithfulness",
    kpiFaithfulnessHint: (sup: number, tot: number, delta: string) =>
      `${sup}/${tot} sentences verified by independent judge (${delta})`,
    kpiPrecedence: "1968 Algerian Agreement",
    kpiPrecedenceHint: (delta: string) =>
      `Surfaces treaty rules over general CESEDA (${delta})`,
    kpiRecall: "Official source recall @10",
    kpiRecallHint: (delta: string) =>
      `Finds the right official article in top 10 (${delta})`,
    kpiUnitCost: "Avg cost / question",
    kpiUnitCostLive: (cap: number, rem: number | null) =>
      rem !== null
        ? `€${cap.toFixed(0)}/mo cap · ~${rem.toLocaleString("en-US")} questions left`
        : `€${cap.toFixed(0)}/mo spend cap`,
    kpiUnitCostEst: "Estimate (API offline)",

    costSectionTitle: "1. Live running costs (Mistral API)",
    costSectionSub:
      "Computed live from aggregate token counters in Postgres (zero user queries stored). Official Mistral USD list rates, counted 1:1 as EUR for the safety cap.",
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
    rateCardTitle: "Configured Mistral rate card",
    rateDocsLink: "Mistral Pricing",
    apiDocsLink: "Mistral API Docs",
    perMillion: "/ 1M tokens",
    input: "Input",
    output: "Output",
    cachedInput: "Cached input",

    calcTitle: "Monthly cost estimator",
    calcSub:
      "Project your Mistral bill at any question volume using your observed average token footprint.",
    questionsPerMonth: "questions / month",
    perDay: "/ day",
    optProd: "Current production · mistral-medium-2604",
    optProdNote: (faith: string) => `${faith} faithfulness · EU-hosted`,
    optCached: "With prompt caching (~900 tok system prompt)",
    optCachedNote: "Cached input at $0.15/M (90% off static instructions)",
    optDeepSeekFlash: "Mistral EU · deepseek-v4-1-flash-1017",
    optDeepSeekFlashNote: (faith: string) => `${faith} faithfulness · 87.5% behaviour · ~5× cheaper`,
    optSmall: "Economy option · mistral-small-latest",
    optSmallNote: (faith: string) => `${faith} faithfulness · ~10× cheaper`,
    exceedsCap: (cap: number) => `Exceeds current €${cap.toFixed(0)}/mo cap`,
    withinCap: (cap: number) => `Within €${cap.toFixed(0)}/mo cap`,

    qualitySectionTitle: "2. Quality benchmarks (latest judged run vs baseline)",
    qualitySectionSub:
      "Measured on golden set v1 (32 verified official questions, including 7 Algerian 1968 Agreement precedence cases). Current production runs answer.v8.",
    v7NoteTitle: "Production prompt: answer.v8",
    v7NoteBody:
      "The judged benchmarks below come from the latest full golden-v1 run (answer.v5/v7, 2026-11-29 to 2026-12-03). Production now runs answer.v8 (structured sections, multi-turn history, silent intent extraction, tools: salary, employer, shortage occupations, prefecture) with the same mechanical citation checks.",
    retrievalCardTitle: "Official source retrieval",
    retrievalBefore: "Pre-vectorised Service-Public baseline (bge-m3)",
    retrievalAfter: "Hybrid + precedence + per-source cap + case law (prod)",
    agentCardTitle: "Answer faithfulness by model",
    prodBadge: "EU Production",
    evalOnlyBadge: "Eval-only",
    showTables: "Show detailed benchmark tables (evals/results/)",
    hideTables: "Hide detailed benchmark tables",
    colRun: "Run",
    colRecall5: "Recall@5",
    colRecall10: "Recall@10",
    colMrr: "MRR",
    colRightSource: "Right source wins",
    colLatency: "Latency p50",
    colFaithfulness: "Faithfulness",
    colBehaviour: "Behaviour",
    colFigures: "Figure recall",
    colRulesCited: "Rules cited",
    colRemoved: "Removed",

    methodTitle: "Methodology, guardrails & privacy",
    methodItems: [
      "Golden set v1: 32 verified items (24 answers, 3 out-of-scope refusals, 3 urgent referrals, 2 abstentions), including 7 cases governed by the 1968 Franco-Algerian Agreement.",
      "Independent judge: every answer sentence is checked by mistral-large-4-0 against the exact official excerpts it cites (separate from the production model).",
      "Current architecture (answer.v8): hybrid RAG graph (FTS + vector + 1968 precedence) + connected tools (salary thresholds, DINUM company directory, shortage occupations by region, competent prefecture) + multi-turn intent extraction.",
      "Cost guardrails: daily per-visitor question limit (salted IP hash) and automatic pause when monthly spend hits the configured cap.",
      "Strict privacy: no question or answer text is stored in Postgres; only metadata (latency, tokens, eval flags) is logged.",
    ],
  },
} as const;

function pct(value: number | null): string {
  if (value === null) return "—";
  return `${(value * 100).toFixed(1)}%`;
}

function fmtDelta(current: number | null, base: number | null): string {
  if (current === null || base === null) return "";
  const diff = (current - base) * 100;
  return `${diff >= 0 ? "+" : ""}${diff.toFixed(1)} pts`;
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

export function MetricsClient({ data }: { data: MetricsSnapshot }) {
  const [lang, setLang] = useState<Lang>("fr");
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [usageLoading, setUsageLoading] = useState(true);
  const [monthlyVolume, setMonthlyVolume] = useState<number>(500);
  const [showTables, setShowTables] = useState(false);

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

  const baseRet = data.retrieval[0];
  const prodRet =
    data.retrieval.find((r) => r.production) ?? data.retrieval[data.retrieval.length - 1];
  const baseAgent = data.agent[0];
  const prodAgent =
    data.agent.find((a) => a.production) ??
    data.agent.find((a) => a.model === "mistral-medium-2604") ??
    data.agent[data.agent.length - 1];
  const smallAgent =
    [...data.agent].reverse().find((a) => a.model?.startsWith("mistral-small")) ?? baseAgent;
  const deepSeekFlashAgent = data.agent.find((a) => a.model === "deepseek-v4-1-flash-1017");

  // Derive per-question token footprint from live Postgres data when available, else fallback.
  const liveRef =
    usage && usage.month.queries > 0
      ? usage.month
      : usage && usage.all_time.queries > 0
        ? usage.all_time
        : null;

  const avgPromptTokens = liveRef
    ? Math.round(liveRef.prompt_tokens / liveRef.queries)
    : DEFAULT_AVG_PROMPT_TOKENS;
  const avgCompletionTokens = liveRef
    ? Math.round(liveRef.completion_tokens / liveRef.queries)
    : DEFAULT_AVG_COMPLETION_TOKENS;
  const avgEmbedTokens = liveRef
    ? Math.round(liveRef.embedding_tokens / liveRef.queries)
    : DEFAULT_AVG_EMBED_TOKENS;

  const chatInRate = usage?.pricing.chat_input_per_m ?? 1.5;
  const chatOutRate = usage?.pricing.chat_output_per_m ?? 7.5;
  const embedRate = usage?.pricing.embed_input_per_m ?? 0.1;
  const monthlyCap = usage?.monthly_cap_eur ?? 5.0;

  const unitInputUsd = (avgPromptTokens * chatInRate) / 1_000_000;
  const unitOutputUsd = (avgCompletionTokens * chatOutRate) / 1_000_000;
  const unitEmbedUsd = (avgEmbedTokens * embedRate) / 1_000_000;
  const unitTotalUsd = unitInputUsd + unitOutputUsd + unitEmbedUsd;

  const inputShare = unitTotalUsd > 0 ? (unitInputUsd / unitTotalUsd) * 100 : 67;
  const outputShare = unitTotalUsd > 0 ? (unitOutputUsd / unitTotalUsd) * 100 : 33;
  const embedShare = Math.max(0, 100 - inputShare - outputShare);

  // Simulator projections
  const cachedTokens = Math.min(ESTIMATED_SYSTEM_PROMPT_TOKENS, avgPromptTokens);
  const uncachedTokens = Math.max(0, avgPromptTokens - cachedTokens);
  const unitCachedUsd =
    (uncachedTokens * chatInRate +
      cachedTokens * MISTRAL_MEDIUM_CACHED_INPUT_PER_M +
      avgCompletionTokens * chatOutRate +
      avgEmbedTokens * embedRate) /
    1_000_000;
  const unitSmallUsd =
    (avgPromptTokens * MISTRAL_SMALL_INPUT_PER_M +
      avgCompletionTokens * MISTRAL_SMALL_OUTPUT_PER_M +
      avgEmbedTokens * embedRate) /
    1_000_000;
  const unitDeepSeekFlashUsd =
    (avgPromptTokens * DEEPSEEK_FLASH_INPUT_PER_M +
      avgCompletionTokens * DEEPSEEK_FLASH_OUTPUT_PER_M +
      avgEmbedTokens * embedRate) /
    1_000_000;

  const projProdUsd = unitTotalUsd * monthlyVolume;
  const projCachedUsd = unitCachedUsd * monthlyVolume;
  const projDeepSeekFlashUsd = unitDeepSeekFlashUsd * monthlyVolume;
  const projSmallUsd = unitSmallUsd * monthlyVolume;

  return (
    <div className="flex min-h-screen flex-col bg-background text-foreground">
      {/* Top Bar */}
      <nav className="sticky top-0 z-20 border-b border-slate-300/90 bg-background/85 backdrop-blur-md dark:border-zinc-800/80">
        <div className="mx-auto flex h-14 w-full max-w-5xl items-center justify-between gap-4 px-5 sm:px-8">
          <div className="flex items-center gap-4">
            <Link href="/" className="flex items-center gap-2.5">
              <span
                className="flex h-7 w-7 items-center justify-center rounded-lg bg-blue-700 text-xs font-bold text-white shadow-xs dark:bg-blue-600"
                aria-hidden="true"
              >
                P
              </span>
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
            <div
              role="group"
              aria-label="Language"
              className="inline-flex rounded-lg border border-slate-300 bg-slate-200/70 p-0.5 dark:border-zinc-800 dark:bg-zinc-900"
            >
              {(["fr", "en"] as const).map((code) => (
                <button
                  key={code}
                  type="button"
                  onClick={() => setLang(code)}
                  aria-pressed={lang === code}
                  className={`rounded-md px-2.5 py-1 text-xs font-semibold uppercase transition-colors ${
                    lang === code
                      ? "bg-white text-slate-950 shadow-xs dark:bg-zinc-800 dark:text-zinc-50"
                      : "text-slate-700 hover:text-slate-950 dark:text-zinc-400 dark:hover:text-zinc-100"
                  }`}
                >
                  {code}
                </button>
              ))}
            </div>
            <ThemeToggle />
          </div>
        </div>
      </nav>

      <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-10 px-5 py-8 sm:px-8 sm:py-12">
        {/* Hero */}
        <header className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-[11px] font-medium text-blue-700 dark:border-blue-900/70 dark:bg-blue-950/60 dark:text-blue-300">
              {usage ? `${usage.model} · ${usage.prompt_version}` : "mistral-medium-2604 · answer.v8"}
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

        {/* 4 Value KPI Cards */}
        <section className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
          <div className="flex flex-col justify-between gap-2 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <span className="text-xs font-medium text-slate-700 dark:text-zinc-400">
              {t.kpiFaithfulness}
            </span>
            <span className="font-mono text-3xl font-semibold tracking-tight text-slate-950 dark:text-zinc-50">
              {pct(prodAgent.faithfulness)}
            </span>
            <span className="text-xs leading-snug text-emerald-700 dark:text-emerald-400">
              {t.kpiFaithfulnessHint(
                prodAgent.sentences_supported,
                prodAgent.sentences_judged,
                fmtDelta(prodAgent.faithfulness, baseAgent.faithfulness),
              )}
            </span>
          </div>

          <div className="flex flex-col justify-between gap-2 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <span className="text-xs font-medium text-slate-700 dark:text-zinc-400">
              {t.kpiPrecedence}
            </span>
            <span className="font-mono text-3xl font-semibold tracking-tight text-slate-950 dark:text-zinc-50">
              {pct(prodRet.right_source_wins)}
            </span>
            <span className="text-xs leading-snug text-emerald-700 dark:text-emerald-400">
              {t.kpiPrecedenceHint(fmtDelta(prodRet.right_source_wins, baseRet.right_source_wins))}
            </span>
          </div>

          <div className="flex flex-col justify-between gap-2 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <span className="text-xs font-medium text-slate-700 dark:text-zinc-400">
              {t.kpiRecall}
            </span>
            <span className="font-mono text-3xl font-semibold tracking-tight text-slate-950 dark:text-zinc-50">
              {pct(prodRet.recall_at_10)}
            </span>
            <span className="text-xs leading-snug text-emerald-700 dark:text-emerald-400">
              {t.kpiRecallHint(fmtDelta(prodRet.recall_at_10, baseRet.recall_at_10))}
            </span>
          </div>

          <div className="flex flex-col justify-between gap-2 rounded-2xl border border-blue-200/90 bg-blue-50/40 p-5 shadow-xs dark:border-blue-900/70 dark:bg-blue-950/25">
            <span className="text-xs font-medium text-blue-700 dark:text-blue-300">
              {t.kpiUnitCost}
            </span>
            <span className="font-mono text-3xl font-semibold tracking-tight text-slate-950 dark:text-zinc-50">
              {fmtUsd(unitTotalUsd)}
            </span>
            <span className="text-xs leading-snug text-slate-700 dark:text-zinc-400">
              {usage
                ? t.kpiUnitCostLive(usage.monthly_cap_eur, usage.estimated_queries_remaining)
                : t.kpiUnitCostEst}
            </span>
          </div>
        </section>

        {/* Section 1: Live Running Costs & Mistral API Economics */}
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

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            {/* Live Spend & Cap Panel */}
            <div className="flex flex-col gap-5 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs lg:col-span-7 dark:border-zinc-800 dark:bg-zinc-900/70">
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
                    {usage ? usage.month.queries.toLocaleString() : "—"}
                  </div>
                </div>
                <div className="rounded-xl bg-slate-50 p-3 dark:bg-zinc-950/60">
                  <div className="text-[11px] text-slate-700 dark:text-zinc-400">
                    {t.allTimeQueries}
                  </div>
                  <div className="mt-1 font-mono text-lg font-semibold text-slate-950 dark:text-zinc-50">
                    {usage ? usage.all_time.queries.toLocaleString() : "—"}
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
                    {avgPromptTokens.toLocaleString()} in
                  </div>
                  <div className="font-mono text-[11px] text-slate-700 dark:text-zinc-400">
                    {avgCompletionTokens.toLocaleString()} out · {avgEmbedTokens} emb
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

            {/* Mistral Rate Card */}
            <div className="flex flex-col justify-between gap-4 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs lg:col-span-5 dark:border-zinc-800 dark:bg-zinc-900/70">
              <div className="flex flex-col gap-3">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-slate-950 dark:text-zinc-50">
                    {t.rateCardTitle}
                  </h3>
                </div>

                <div className="flex flex-col gap-2.5 text-xs">
                  <div className="rounded-xl border border-blue-200/80 bg-blue-50/40 p-3 dark:border-blue-900/60 dark:bg-blue-950/25">
                    <div className="flex items-center justify-between">
                      <span className="font-mono font-semibold text-slate-950 dark:text-zinc-50">
                        {usage?.model ?? "mistral-medium-2604"}
                      </span>
                      <span className="rounded-full bg-blue-700 px-2 py-0.5 text-[10px] font-semibold text-white dark:bg-blue-600">
                        {t.prodBadge}
                      </span>
                    </div>
                    <div className="mt-2 grid grid-cols-3 gap-2 font-mono text-[11px]">
                      <div>
                        <div className="font-sans text-slate-700 dark:text-zinc-400">{t.input}</div>
                        <div className="font-semibold text-slate-900 dark:text-zinc-100">
                          ${chatInRate.toFixed(2)}
                        </div>
                      </div>
                      <div>
                        <div className="font-sans text-slate-700 dark:text-zinc-400">
                          {t.output}
                        </div>
                        <div className="font-semibold text-slate-900 dark:text-zinc-100">
                          ${chatOutRate.toFixed(2)}
                        </div>
                      </div>
                      <div>
                        <div className="font-sans text-slate-700 dark:text-zinc-400">
                          {t.cachedInput}
                        </div>
                        <div className="font-semibold text-emerald-700 dark:text-emerald-400">
                          ${MISTRAL_MEDIUM_CACHED_INPUT_PER_M.toFixed(2)}
                        </div>
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center justify-between rounded-xl border border-slate-300/90 bg-slate-50/70 px-3 py-2.5 dark:border-zinc-800 dark:bg-zinc-950/60">
                    <span className="font-mono font-medium text-slate-800 dark:text-zinc-200">
                      {usage?.embed_model ?? "mistral-embed"}
                    </span>
                    <span className="font-mono text-slate-700 dark:text-zinc-300">
                      ${embedRate.toFixed(2)} {t.perMillion}
                    </span>
                  </div>

                  <div className="flex items-center justify-between rounded-xl border border-emerald-200/80 bg-emerald-50/40 px-3 py-2.5 dark:border-emerald-900/60 dark:bg-emerald-950/20">
                    <span className="font-mono font-medium text-slate-900 dark:text-zinc-100">
                      deepseek-v4-1-flash-1017
                    </span>
                    <span className="font-mono text-emerald-800 dark:text-emerald-300">
                      $0.30 / $1.20 {t.perMillion}
                    </span>
                  </div>

                  <div className="flex items-center justify-between rounded-xl border border-slate-300/90 bg-slate-50/70 px-3 py-2.5 dark:border-zinc-800 dark:bg-zinc-950/60">
                    <span className="font-mono font-medium text-slate-800 dark:text-zinc-200">
                      mistral-small-latest
                    </span>
                    <span className="font-mono text-slate-700 dark:text-zinc-300">
                      $0.15 / $0.60 {t.perMillion}
                    </span>
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-3 border-t border-slate-200 pt-3 text-xs dark:border-zinc-800/80">
                <a
                  href="https://docs.mistral.ai/inference/pricing"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="font-medium text-blue-600 hover:underline dark:text-blue-400"
                >
                  {t.rateDocsLink} ↗
                </a>
                <a
                  href="https://docs.mistral.ai/api"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="font-medium text-slate-700 hover:text-slate-950 hover:underline dark:text-zinc-400 dark:hover:text-zinc-200"
                >
                  {t.apiDocsLink} ↗
                </a>
              </div>
            </div>
          </div>

          {/* Interactive Monthly Cost Calculator */}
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
                    {vol.toLocaleString()}
                  </button>
                ))}
              </div>
            </div>

            <div className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between text-xs">
                <span className="font-mono font-semibold text-slate-900 dark:text-zinc-100">
                  {monthlyVolume.toLocaleString()} {t.questionsPerMonth}
                </span>
                <span className="font-mono text-slate-700 dark:text-zinc-400">
                  ~{Math.max(1, Math.round(monthlyVolume / 30)).toLocaleString()} {t.perDay}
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

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div className="flex flex-col justify-between gap-2 rounded-xl border border-blue-200/80 bg-blue-50/40 p-4 dark:border-blue-900/60 dark:bg-blue-950/25">
                <div>
                  <div className="text-xs font-semibold text-slate-900 dark:text-zinc-100">
                    {t.optProd}
                  </div>
                  <div className="text-[11px] text-slate-700 dark:text-zinc-400">
                    {t.optProdNote(pct(prodAgent.faithfulness))}
                  </div>
                </div>
                <div className="flex items-baseline justify-between gap-2">
                  <span className="font-mono text-2xl font-semibold text-slate-950 dark:text-zinc-50">
                    {fmtUsd(projProdUsd)}
                  </span>
                  <span
                    className={`text-[11px] font-medium ${
                      projProdUsd > monthlyCap
                        ? "text-amber-700 dark:text-amber-400"
                        : "text-emerald-700 dark:text-emerald-400"
                    }`}
                  >
                    {projProdUsd > monthlyCap ? t.exceedsCap(monthlyCap) : t.withinCap(monthlyCap)}
                  </span>
                </div>
              </div>

              <div className="flex flex-col justify-between gap-2 rounded-xl border border-emerald-200/80 bg-emerald-50/40 p-4 dark:border-emerald-900/60 dark:bg-emerald-950/20">
                <div>
                  <div className="text-xs font-semibold text-slate-900 dark:text-zinc-100">
                    {t.optDeepSeekFlash}
                  </div>
                  <div className="text-[11px] text-slate-700 dark:text-zinc-400">
                    {t.optDeepSeekFlashNote(pct(deepSeekFlashAgent?.faithfulness ?? 0.97))}
                  </div>
                </div>
                <div className="flex items-baseline justify-between gap-2">
                  <span className="font-mono text-2xl font-semibold text-slate-950 dark:text-zinc-50">
                    {fmtUsd(projDeepSeekFlashUsd)}
                  </span>
                  <span className="font-mono text-[11px] text-emerald-700 dark:text-emerald-400">
                    -
                    {Math.round(
                      ((projProdUsd - projDeepSeekFlashUsd) / Math.max(projProdUsd, 1e-9)) * 100,
                    )}
                    %
                  </span>
                </div>
              </div>

              <div className="flex flex-col justify-between gap-2 rounded-xl border border-slate-300 bg-slate-50/70 p-4 dark:border-zinc-800 dark:bg-zinc-950/60">
                <div>
                  <div className="text-xs font-semibold text-slate-900 dark:text-zinc-100">
                    {t.optCached}
                  </div>
                  <div className="text-[11px] text-slate-700 dark:text-zinc-400">
                    {t.optCachedNote}
                  </div>
                </div>
                <div className="flex items-baseline justify-between gap-2">
                  <span className="font-mono text-2xl font-semibold text-slate-950 dark:text-zinc-50">
                    {fmtUsd(projCachedUsd)}
                  </span>
                  <span className="font-mono text-[11px] text-emerald-700 dark:text-emerald-400">
                    -{Math.round(((projProdUsd - projCachedUsd) / Math.max(projProdUsd, 1e-9)) * 100)}
                    %
                  </span>
                </div>
              </div>

              <div className="flex flex-col justify-between gap-2 rounded-xl border border-slate-300 bg-slate-50/70 p-4 dark:border-zinc-800 dark:bg-zinc-950/60">
                <div>
                  <div className="text-xs font-semibold text-slate-900 dark:text-zinc-100">
                    {t.optSmall}
                  </div>
                  <div className="text-[11px] text-slate-700 dark:text-zinc-400">
                    {t.optSmallNote(pct(smallAgent.faithfulness))}
                  </div>
                </div>
                <div className="flex items-baseline justify-between gap-2">
                  <span className="font-mono text-2xl font-semibold text-slate-950 dark:text-zinc-50">
                    {fmtUsd(projSmallUsd)}
                  </span>
                  <span className="font-mono text-[11px] text-emerald-700 dark:text-emerald-400">
                    -{Math.round(((projProdUsd - projSmallUsd) / Math.max(projProdUsd, 1e-9)) * 100)}
                    %
                  </span>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Section 2: Before -> After Quality Story */}
        <section className="flex flex-col gap-5">
          <div>
            <h2 className="text-lg font-semibold text-slate-950 dark:text-zinc-50">
              {t.qualitySectionTitle}
            </h2>
            <p className="text-sm text-slate-700 dark:text-zinc-400">{t.qualitySectionSub}</p>
          </div>

          {/* Current v7 vs v5 benchmark transparency note */}
          <div className="flex items-start gap-2.5 rounded-xl border border-slate-300 bg-white px-4 py-3 text-xs leading-relaxed text-slate-700 dark:border-zinc-800 dark:bg-zinc-900/60 dark:text-zinc-300">
            <span className="mt-0.5 h-2 w-2 shrink-0 rounded-full bg-blue-500" aria-hidden="true" />
            <div>
              <strong className="font-semibold text-slate-900 dark:text-zinc-100">
                {t.v7NoteTitle} —{" "}
              </strong>
              {t.v7NoteBody}
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            {/* Retrieval Before -> After */}
            <div className="flex flex-col gap-4 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
              <h3 className="text-sm font-semibold text-slate-950 dark:text-zinc-50">
                {t.retrievalCardTitle}
              </h3>

              <div className="flex flex-col gap-3 text-xs">
                <div className="flex flex-col gap-1.5">
                  <div className="flex justify-between">
                    <span className="text-slate-700 dark:text-zinc-400">
                      {t.colRecall10} · {t.retrievalBefore}
                    </span>
                    <span className="font-mono text-slate-700">{pct(baseRet.recall_at_10)}</span>
                  </div>
                  <Bar value={baseRet.recall_at_10} color="bg-slate-400 dark:bg-zinc-600" />
                </div>
                <div className="flex flex-col gap-1.5">
                  <div className="flex justify-between">
                    <span className="font-medium text-slate-900 dark:text-zinc-100">
                      {t.colRecall10} · {t.retrievalAfter}
                    </span>
                    <span className="font-mono font-semibold text-blue-600 dark:text-blue-400">
                      {pct(prodRet.recall_at_10)}
                    </span>
                  </div>
                  <Bar value={prodRet.recall_at_10} color="bg-blue-700 dark:bg-blue-600" />
                </div>

                <div className="my-1 border-t border-slate-200 dark:border-zinc-800/80" />

                <div className="flex flex-col gap-1.5">
                  <div className="flex justify-between">
                    <span className="text-slate-700 dark:text-zinc-400">
                      {t.colRightSource} · {t.retrievalBefore}
                    </span>
                    <span className="font-mono text-slate-700">
                      {pct(baseRet.right_source_wins)}
                    </span>
                  </div>
                  <Bar value={baseRet.right_source_wins} color="bg-slate-400 dark:bg-zinc-600" />
                </div>
                <div className="flex flex-col gap-1.5">
                  <div className="flex justify-between">
                    <span className="font-medium text-slate-900 dark:text-zinc-100">
                      {t.colRightSource} · {t.retrievalAfter}
                    </span>
                    <span className="font-mono font-semibold text-emerald-600 dark:text-emerald-400">
                      {pct(prodRet.right_source_wins)}
                    </span>
                  </div>
                  <Bar value={prodRet.right_source_wins} color="bg-emerald-500" />
                </div>
              </div>
            </div>

            {/* Agent Faithfulness Comparison */}
            <div className="flex flex-col gap-4 rounded-2xl border border-slate-300 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
              <h3 className="text-sm font-semibold text-slate-950 dark:text-zinc-50">
                {t.agentCardTitle}
              </h3>

              <div className="flex flex-col gap-3 text-xs">
                {data.agent.map((run) => (
                  <div key={run.id} className="flex flex-col gap-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="flex flex-wrap items-center gap-1.5">
                        <span
                          className={
                            run.production
                              ? "font-semibold text-slate-950 dark:text-zinc-50"
                              : "text-slate-700 dark:text-zinc-400"
                          }
                        >
                          {run.model} ({run.prompt})
                        </span>
                        {run.production && (
                          <span className="rounded-full bg-blue-700 px-1.5 py-0.5 text-[10px] font-semibold text-white dark:bg-blue-600">
                            {t.prodBadge}
                          </span>
                        )}
                        {run.eval_only && (
                          <span className="rounded-full border border-slate-300 px-1.5 py-0.5 text-[10px] text-slate-700 dark:border-zinc-700 dark:text-zinc-400">
                            {t.evalOnlyBadge}
                          </span>
                        )}
                      </span>
                      <span className="shrink-0 font-mono font-semibold text-slate-900 dark:text-zinc-100">
                        {pct(run.faithfulness)}{" "}
                        <span className="font-normal text-slate-700 dark:text-zinc-500">
                          ({run.sentences_supported}/{run.sentences_judged})
                        </span>
                      </span>
                    </div>
                    <Bar
                      value={run.faithfulness}
                      color={
                        run.production
                          ? "bg-emerald-500"
                          : run.eval_only
                            ? "bg-sky-500"
                            : "bg-slate-400 dark:bg-zinc-600"
                      }
                    />
                  </div>
                ))}
              </div>
            </div>
          </div>

          {/* Collapsible detailed benchmark tables */}
          <div>
            <button
              type="button"
              onClick={() => setShowTables((v) => !v)}
              aria-expanded={showTables}
              className="inline-flex items-center gap-2 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-50 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
            >
              <span>{showTables ? "▾" : "▸"}</span>
              <span>{showTables ? t.hideTables : t.showTables}</span>
            </button>
          </div>

          {showTables && (
            <div className="flex flex-col gap-4">
              <div className="overflow-x-auto rounded-2xl border border-slate-300 bg-white dark:border-zinc-800 dark:bg-zinc-900/60">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-300 bg-slate-50 text-slate-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
                    <tr>
                      <th className="px-4 py-3 font-semibold">{t.colRun}</th>
                      <th className="px-3 py-3 font-semibold">{t.colRecall5}</th>
                      <th className="px-3 py-3 font-semibold">{t.colRecall10}</th>
                      <th className="px-3 py-3 font-semibold">{t.colMrr}</th>
                      <th className="px-3 py-3 font-semibold">{t.colRightSource}</th>
                      <th className="px-3 py-3 font-semibold">{t.colLatency}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-zinc-800/80">
                    {data.retrieval.map((run) => (
                      <tr key={run.id} className="text-slate-800 dark:text-zinc-200">
                        <td className="px-4 py-3 font-medium">
                          {lang === "fr" ? run.label_fr : run.label_en}
                        </td>
                        <td className="px-3 py-3 font-mono">{pct(run.recall_at_5)}</td>
                        <td className="px-3 py-3 font-mono">{pct(run.recall_at_10)}</td>
                        <td className="px-3 py-3 font-mono">{pct(run.mrr)}</td>
                        <td className="px-3 py-3 font-mono">{pct(run.right_source_wins)}</td>
                        <td className="px-3 py-3 font-mono">{fmtMs(run.latency_ms_p50)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="overflow-x-auto rounded-2xl border border-slate-300 bg-white dark:border-zinc-800 dark:bg-zinc-900/60">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-300 bg-slate-50 text-slate-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
                    <tr>
                      <th className="px-4 py-3 font-semibold">{t.colRun}</th>
                      <th className="px-3 py-3 font-semibold">{t.colFaithfulness}</th>
                      <th className="px-3 py-3 font-semibold">{t.colBehaviour}</th>
                      <th className="px-3 py-3 font-semibold">{t.colFigures}</th>
                      <th className="px-3 py-3 font-semibold">{t.colRulesCited}</th>
                      <th className="px-3 py-3 font-semibold">{t.colRemoved}</th>
                      <th className="px-3 py-3 font-semibold">{t.colLatency}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-zinc-800/80">
                    {data.agent.map((run) => (
                      <tr
                        key={run.id}
                        className={
                          run.production
                            ? "bg-blue-50/40 text-slate-950 dark:bg-blue-950/25 dark:text-zinc-50"
                            : "text-slate-800 dark:text-zinc-200"
                        }
                      >
                        <td className="px-4 py-3 font-medium">
                          {lang === "fr" ? run.label_fr : run.label_en}
                        </td>
                        <td className="px-3 py-3 font-mono font-semibold">
                          {pct(run.faithfulness)}{" "}
                          <span className="font-normal text-slate-700 dark:text-zinc-500">
                            ({run.sentences_supported}/{run.sentences_judged})
                          </span>
                        </td>
                        <td className="px-3 py-3 font-mono">{pct(run.behaviour_accuracy)}</td>
                        <td className="px-3 py-3 font-mono">{pct(run.key_fact_figure_recall)}</td>
                        <td className="px-3 py-3 font-mono">
                          {run.items_citing_rules}/{run.items_judged}
                        </td>
                        <td className="px-3 py-3 font-mono">{pct(run.removed_sentence_rate)}</td>
                        <td className="px-3 py-3 font-mono">{fmtMs(run.latency_ms_p50)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>

        {/* Section 3: Methodology, Guardrails & Privacy */}
        <section className="rounded-2xl border border-slate-300 bg-slate-100 p-5 text-xs leading-relaxed text-slate-700 dark:border-zinc-800 dark:bg-zinc-900/50 dark:text-zinc-400">
          <h2 className="mb-2.5 text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-zinc-300">
            {t.methodTitle}
          </h2>
          <ul className="flex list-disc flex-col gap-1.5 pl-4">
            {t.methodItems.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      </main>
    </div>
  );
}
