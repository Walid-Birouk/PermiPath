"use client";

import Link from "next/link";
import { useCallback, useEffect, useId, useState } from "react";

import { Lang } from "../i18n";
import { ThemeToggle } from "../theme-toggle";
import { BrandMark } from "../../components/brand-mark";
import { ChevronDownIcon } from "../../components/icons";
import { LangToggle } from "../../components/lang-toggle";

interface RetrievalRun {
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

interface CategorySlice {
  items: number;
  items_scored?: number;
  recall_at_10?: number | null;
  behaviour_accuracy?: number | null;
  expected_source_cited?: number | null;
  faithfulness?: number | null;
  [metric: string]: unknown;
}

interface AgentRun {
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

interface CorpusStats {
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

// Verified API list rates (USD per 1M tokens), matching `backend/app/limits.py`.
const DEEPSEEK_FLASH_INPUT_PER_M = 0.3;
const DEEPSEEK_FLASH_OUTPUT_PER_M = 1.2;
const MISTRAL_5_FLASH_INPUT_PER_M = 0.21;
const MISTRAL_5_FLASH_OUTPUT_PER_M = 0.6;
const MISTRAL_LARGE_INPUT_PER_M = 0.7;
const MISTRAL_LARGE_OUTPUT_PER_M = 2.1;
const GLM_INPUT_PER_M = 1.4;
const GLM_OUTPUT_PER_M = 4.4;

const VOLUME_PRESETS = [100, 500, 1000, 5000, 10000] as const;

const CATEGORY_ORDER = [
  "core",
  "multi_regime",
  "expanded_immigration",
  "tool_verification",
  "adversarial",
] as const;

const COPY = {
  fr: {
    navAsk: "Poser une question",
    navMetrics: "Métriques",
    title: "Qualité & coûts",
    subtitle: (items: number, date: string) =>
      `Scores mesurés sur ${items} questions de référence (${date}) et dépenses API en direct.`,
    liveBadge: "En direct",
    offlineBadge: "Estimation locale",
    refresh: "Actualiser",

    kpiBehaviour: "Comportement juste",
    kpiBehaviourHint: (passed: number, total: number) => `${passed}/${total} tests validés`,
    kpiBehaviourInfo: (date: string) =>
      `Part des questions où l’agent adopte la bonne action : répondre, orienter, refuser ou s’abstenir (jeu de test vérifié, ${date}).`,
    kpiFaithfulness: "Fidélité aux textes",
    kpiFaithfulnessHint: (sup: number, tot: number) => `${sup}/${tot} phrases vérifiées`,
    kpiFaithfulnessInfo: (judge: string, date: string) =>
      `Chaque phrase est vérifiée par un juge indépendant (${judge}) face aux extraits officiels cités (${date}).`,
    kpiPrecedence: "Bonne source en tête",
    kpiPrecedenceHint: "Accords DZ/TN/MA & CESEDA",
    kpiPrecedenceInfo: (date: string) =>
      `Part des questions où le texte qui prime (accord bilatéral applicable ou fiche officielle) arrive premier à la recherche (${date}).`,
    kpiUnitCost: "Coût / question",
    kpiUnitCostLive: (cap: number, rem: number | null) =>
      rem !== null
        ? `Plafond ${cap.toFixed(0)} €/mois · ~${rem.toLocaleString("fr-FR")} restantes`
        : `Plafond ${cap.toFixed(0)} €/mois`,
    kpiUnitCostEst: "Estimation DeepSeek V4.1 Flash",

    topicsTitle: "Résultats par thème",
    topicsMetricFaith: "fidélité",
    topicsMetricGuard: "garde-fous",
    topicsFooter: (recall: string, lat: string, date: string) =>
      `Source trouvée : ${recall} · Médiane : ${lat} · Test du ${date}`,
    categories: {
      core: "Titres & démarches courants",
      multi_regime: "Accords DZ / TN / MA & UE",
      expanded_immigration: "Famille & naturalisation",
      tool_verification: "Salaires, métiers & préfectures",
      adversarial: "Hors périmètre & sécurité",
    } as Record<string, string>,

    budgetTitle: "Budget du mois",
    capSuffix: "plafond",
    capUsed: "utilisé",
    queriesThisMonth: "Ce mois",
    allTimeQueries: "Total cumulé",
    avgLatencyLabel: "Temps moyen",
    driverInput: "Contexte",
    driverOutput: "Réponse",
    driverEmbed: "Recherche",

    calcTitle: "Simulateur de coût mensuel",
    questionsPerMonth: "questions / mois",
    perDay: "/ jour",
    defaultBadge: "Défaut",
    modelDeepseek: "DeepSeek V4.1 Flash",
    modelDeepseekMeta: "$0.30 / $1.20 · Direct (CN) ou Mistral (EU)",
    modelDeepseekNote: (faith: string, savings: number) =>
      `${faith} de fidélité · ${savings} % moins cher que GLM 5.3`,
    modelM5Flash: "Mistral 5 Flash",
    modelM5FlashMeta: "$0.21 / $0.60 · Mistral (EU)",
    modelM5FlashNote: "Rapide et économique en UE",
    modelLarge: "Mistral Large 4",
    modelLargeMeta: "$0.70 / $2.10 · Mistral (EU)",
    modelLargeNote: "Modèle phare hébergé en UE",
    modelGlm: "GLM 5.3",
    modelGlmMeta: "$1.40 / $4.40 · Mistral (EU)",
    modelGlmNote: "Option haute précision en UE",
    exceedsCap: (cap: number) => `Au-dessus du plafond (${cap.toFixed(0)} €)`,
    withinCap: (cap: number) => `Sous le plafond (${cap.toFixed(0)} €)`,

    visitorsTitle: "Activité sur 30 jours",
    todayLabel: "Aujourd’hui",
    visitorsLabel: "Visiteurs",
    questionsLabel: "Questions",
    limitReachedLabel: "Limite atteinte",
    dailyLimitsNote: (anon: number, account: number) =>
      `Quotas quotidiens : ${anon} questions sans compte, ${account} avec compte gratuit.`,

    methodTitle: "Méthodologie & données",
    showDetails: "Afficher",
    hideDetails: "Masquer",
    methodBullets: (
      chunks: string,
      rules: number,
      items: number,
      judge: string,
      removed: string,
      date: string,
    ) => [
      `Corpus indexé : ${chunks} extraits officiels (Légifrance, Service-Public, traités) et ${rules} règles chiffrées vérifiées. Benchmark du ${date} sur ${items} questions.`,
      `Double contrôle : une porte de citation retire toute phrase non soutenue avant affichage (${removed} retirées), et un juge indépendant (${judge}) audite la fidélité.`,
      "Données : les questions sont conservées 30 jours maximum pour améliorer la qualité, puis purgées automatiquement. Les adresses IP brutes ne sont jamais stockées ; cette page n’affiche que des agrégats.",
      "Maîtrise des coûts : quota quotidien par visiteur (hash salé journalier) et plafond mensuel automatique.",
    ],
  },
  en: {
    navAsk: "Ask a question",
    navMetrics: "Metrics",
    title: "Quality & costs",
    subtitle: (items: number, date: string) =>
      `Verified scores across ${items} test questions (${date}) and live API running costs.`,
    liveBadge: "Live",
    offlineBadge: "Local estimate",
    refresh: "Refresh",

    kpiBehaviour: "Right decision",
    kpiBehaviourHint: (passed: number, total: number) => `${passed}/${total} tests passed`,
    kpiBehaviourInfo: (date: string) =>
      `Share of test questions where the agent picks the right action: answer, clarify, refuse, or abstain (${date}).`,
    kpiFaithfulness: "Verified accuracy",
    kpiFaithfulnessHint: (sup: number, tot: number) => `${sup}/${tot} sentences checked`,
    kpiFaithfulnessInfo: (judge: string, date: string) =>
      `Every shown sentence is audited by an independent judge (${judge}) against the official excerpt it cites (${date}).`,
    kpiPrecedence: "Right source first",
    kpiPrecedenceHint: "DZ/TN/MA treaties & CESEDA",
    kpiPrecedenceInfo: (date: string) =>
      `Share of questions where the governing text (applicable bilateral treaty or official sheet) ranks first in search (${date}).`,
    kpiUnitCost: "Cost / question",
    kpiUnitCostLive: (cap: number, rem: number | null) =>
      rem !== null
        ? `€${cap.toFixed(0)}/mo cap · ~${rem.toLocaleString("en-US")} left`
        : `€${cap.toFixed(0)}/mo cap`,
    kpiUnitCostEst: "DeepSeek V4.1 Flash estimate",

    topicsTitle: "Score by topic",
    topicsMetricFaith: "accuracy",
    topicsMetricGuard: "guardrails",
    topicsFooter: (recall: string, lat: string, date: string) =>
      `Source found: ${recall} · Median: ${lat} · Run ${date}`,
    categories: {
      core: "Core permits & renewals",
      multi_regime: "Bilateral treaties & EU",
      expanded_immigration: "Family & naturalisation",
      tool_verification: "Salary, jobs & prefectures",
      adversarial: "Out of scope & safety",
    } as Record<string, string>,

    budgetTitle: "Monthly budget",
    capSuffix: "cap",
    capUsed: "used",
    queriesThisMonth: "This month",
    allTimeQueries: "All-time",
    avgLatencyLabel: "Avg speed",
    driverInput: "Context",
    driverOutput: "Answer",
    driverEmbed: "Search",

    calcTitle: "Monthly cost estimator",
    questionsPerMonth: "questions / month",
    perDay: "/ day",
    defaultBadge: "Default",
    modelDeepseek: "DeepSeek V4.1 Flash",
    modelDeepseekMeta: "$0.30 / $1.20 · Direct (CN) or Mistral (EU)",
    modelDeepseekNote: (faith: string, savings: number) =>
      `${faith} accuracy · ${savings}% cheaper than GLM 5.3`,
    modelM5Flash: "Mistral 5 Flash",
    modelM5FlashMeta: "$0.21 / $0.60 · Mistral (EU)",
    modelM5FlashNote: "Fast, low-cost EU model",
    modelLarge: "Mistral Large 4",
    modelLargeMeta: "$0.70 / $2.10 · Mistral (EU)",
    modelLargeNote: "Flagship EU-hosted model",
    modelGlm: "GLM 5.3",
    modelGlmMeta: "$1.40 / $4.40 · Mistral (EU)",
    modelGlmNote: "High-precision EU option",
    exceedsCap: (cap: number) => `Over €${cap.toFixed(0)} cap`,
    withinCap: (cap: number) => `Within €${cap.toFixed(0)} cap`,

    visitorsTitle: "Last 30 days activity",
    todayLabel: "Today",
    visitorsLabel: "Visitors",
    questionsLabel: "Questions",
    limitReachedLabel: "Limit reached",
    dailyLimitsNote: (anon: number, account: number) =>
      `Daily quotas: ${anon} questions anonymous, ${account} with a free account.`,

    methodTitle: "Methodology & privacy",
    showDetails: "Show",
    hideDetails: "Hide",
    methodBullets: (
      chunks: string,
      rules: number,
      items: number,
      judge: string,
      removed: string,
      date: string,
    ) => [
      `Indexed corpus: ${chunks} official excerpts (Légifrance, Service-Public, treaties) and ${rules} verified rules. Benchmark run ${date} across ${items} questions.`,
      `Two-layer check: a citation gate drops unsupported sentences before display (${removed} removed), and an independent judge (${judge}) audits faithfulness.`,
      "Privacy: questions are kept for up to 30 days for quality checks, then automatically purged. Raw IPs are never stored; this page shows aggregates only.",
      "Spend guard: per-visitor daily quotas (daily salted hash) and a hard monthly budget cap.",
    ],
  },
} as const;

function pct(value: number | null): string {
  if (value === null) return "—";
  return `${(value * 100).toFixed(1)}%`;
}

function fmtShare(value: number): string {
  if (value <= 0) return "0%";
  if (value < 0.1) return "<0.1%";
  if (value < 1) return `${value.toFixed(1)}%`;
  return `${value.toFixed(0)}%`;
}

// Locale-pinned integer formatting prevents server/client hydration mismatches (6,081 vs 6 081).
function fmtInt(value: number, lang: Lang): string {
  return value.toLocaleString(lang === "fr" ? "fr-FR" : "en-US");
}

function fmtMs(ms: number | null): string {
  if (ms === null) return "—";
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)} s`;
  return `${Math.round(ms)} ms`;
}

function fmtUsd(amount: number): string {
  if (amount === 0) return "$0.00";
  if (amount < 0.01) return `$${amount.toFixed(4)}`;
  if (amount < 1) return `$${amount.toFixed(3)}`;
  return `$${amount.toFixed(2)}`;
}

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

function Bar({ value, color }: { value: number | null; color: string }) {
  const width = value === null ? 0 : Math.max(0, Math.min(100, value * 100));
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-200/90 dark:bg-zinc-800">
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
  const [methodOpen, setMethodOpen] = useState(false);
  const methodPanelId = useId();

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

  const embedRate = usage?.pricing.embed_input_per_m ?? 0.1;
  const monthlyCap = usage?.monthly_cap_eur ?? 5.0;

  const flashUnitUsd =
    (avgPromptTokens * DEEPSEEK_FLASH_INPUT_PER_M +
      avgCompletionTokens * DEEPSEEK_FLASH_OUTPUT_PER_M +
      avgEmbedTokens * embedRate) /
    1_000_000;
  const m5FlashUnitUsd =
    (avgPromptTokens * MISTRAL_5_FLASH_INPUT_PER_M +
      avgCompletionTokens * MISTRAL_5_FLASH_OUTPUT_PER_M +
      avgEmbedTokens * embedRate) /
    1_000_000;
  const largeUnitUsd =
    (avgPromptTokens * MISTRAL_LARGE_INPUT_PER_M +
      avgCompletionTokens * MISTRAL_LARGE_OUTPUT_PER_M +
      avgEmbedTokens * embedRate) /
    1_000_000;
  const glmUnitUsd =
    (avgPromptTokens * GLM_INPUT_PER_M +
      avgCompletionTokens * GLM_OUTPUT_PER_M +
      avgEmbedTokens * embedRate) /
    1_000_000;

  const flashSavingsPct = Math.round(
    ((glmUnitUsd - flashUnitUsd) / Math.max(glmUnitUsd, 1e-9)) * 100,
  );

  const unitCostUsd = liveRef?.avg_cost_per_query_usd ?? flashUnitUsd;

  const unitInputUsd = liveRef
    ? liveRef.cost_breakdown.input_usd / liveRef.queries
    : (avgPromptTokens * DEEPSEEK_FLASH_INPUT_PER_M) / 1_000_000;
  const unitOutputUsd = liveRef
    ? liveRef.cost_breakdown.output_usd / liveRef.queries
    : (avgCompletionTokens * DEEPSEEK_FLASH_OUTPUT_PER_M) / 1_000_000;
  const unitEmbedUsd = liveRef
    ? liveRef.cost_breakdown.embed_usd / liveRef.queries
    : (avgEmbedTokens * embedRate) / 1_000_000;

  const inputShare = unitCostUsd > 0 ? (unitInputUsd / unitCostUsd) * 100 : 67;
  const outputShare = unitCostUsd > 0 ? (unitOutputUsd / unitCostUsd) * 100 : 33;
  const embedShare = unitCostUsd > 0 ? Math.max(0, (unitEmbedUsd / unitCostUsd) * 100) : 0;

  const projFlashUsd = flashUnitUsd * monthlyVolume;
  const projM5FlashUsd = m5FlashUnitUsd * monthlyVolume;
  const projLargeUsd = largeUnitUsd * monthlyVolume;
  const projGlmUsd = glmUnitUsd * monthlyVolume;

  const corpusChunks =
    data.corpus?.chunks ??
    [...data.retrieval].reverse().find((r) => r.chunks != null)?.chunks ??
    null;
  const chunksLabel = corpusChunks !== null ? fmtInt(corpusChunks, lang) : "—";
  const verifiedRules = data.corpus?.verified_rules ?? 0;
  const judgeModel = prodAgent.judge_model ?? "mistral-large-4-0";
  const agentDate = prodAgent.date;
  const retDate = prodRet.date;
  const activeModelLabel = usage?.model ?? prodAgent.model ?? "mistral-5-flash";

  const topicRows = CATEGORY_ORDER.filter((key) => prodAgent.by_category?.[key]).map((key) => {
    const slice = prodAgent.by_category![key];
    const isFaith = slice.faithfulness != null;
    const score = isFaith ? (slice.faithfulness ?? null) : (slice.behaviour_accuracy ?? null);
    return {
      key,
      label: t.categories[key] ?? key,
      items: slice.items,
      score,
      kind: isFaith ? t.topicsMetricFaith : t.topicsMetricGuard,
    };
  });

  const dailyUsage = usage?.last_30_days ?? [];
  const maxDailyVisitors = Math.max(1, ...dailyUsage.map((d) => d.visitors));
  const maxDailyQuestions = Math.max(1, ...dailyUsage.map((d) => d.questions));

  const simulatorModels = [
    {
      id: "deepseek",
      name: t.modelDeepseek,
      meta: t.modelDeepseekMeta,
      note: t.modelDeepseekNote(pct(prodAgent.faithfulness), flashSavingsPct),
      projected: projFlashUsd,
      featured: true,
    },
    {
      id: "mistral-5-flash",
      name: t.modelM5Flash,
      meta: t.modelM5FlashMeta,
      note: t.modelM5FlashNote,
      projected: projM5FlashUsd,
      featured: false,
    },
    {
      id: "mistral-large-4-0",
      name: t.modelLarge,
      meta: t.modelLargeMeta,
      note: t.modelLargeNote,
      projected: projLargeUsd,
      featured: false,
    },
    {
      id: "zai-glm-5-3",
      name: t.modelGlm,
      meta: t.modelGlmMeta,
      note: t.modelGlmNote,
      projected: projGlmUsd,
      featured: false,
    },
  ];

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

      <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6 px-5 py-7 sm:gap-8 sm:px-8 sm:py-10">
        {/* Compact Header */}
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div className="flex flex-col gap-1.5">
            <h1 className="text-2xl font-semibold tracking-tight text-slate-950 sm:text-3xl dark:text-zinc-50">
              {t.title}
            </h1>
            <p className="text-sm text-slate-600 dark:text-zinc-400">
              {t.subtitle(data.golden_set.verified_items, agentDate)}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300">
              <span
                className={`h-1.5 w-1.5 rounded-full ${usage ? "bg-emerald-500" : "bg-amber-500"}`}
                aria-hidden="true"
              />
              <span>{usage ? t.liveBadge : t.offlineBadge}</span>
              <span className="text-slate-400 dark:text-zinc-600">·</span>
              <span className="font-mono">{activeModelLabel}</span>
            </span>
            <button
              type="button"
              onClick={() => void handleRefresh()}
              disabled={usageLoading}
              className="rounded-lg border border-slate-200 bg-white px-3 py-1 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-50 disabled:opacity-50 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
            >
              {usageLoading ? "…" : t.refresh}
            </button>
          </div>
        </header>

        {/* Row 1: 4 Plain-Language KPI Cards */}
        <section className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <div className="flex flex-col justify-between gap-2 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-xs sm:p-5 dark:border-zinc-800 dark:bg-zinc-900/70">
            <span className="flex items-center gap-1.5 text-xs font-medium text-slate-600 dark:text-zinc-400">
              {t.kpiBehaviour}
              <Info text={t.kpiBehaviourInfo(agentDate)} />
            </span>
            <span className="font-mono text-2xl font-semibold tracking-tight text-slate-950 sm:text-3xl dark:text-zinc-50">
              {pct(prodAgent.behaviour_accuracy)}
            </span>
            <span className="text-xs text-emerald-700 dark:text-emerald-400">
              {t.kpiBehaviourHint(Math.round((prodAgent.behaviour_accuracy ?? 0) * prodAgent.items), prodAgent.items)}
            </span>
          </div>

          <div className="flex flex-col justify-between gap-2 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-xs sm:p-5 dark:border-zinc-800 dark:bg-zinc-900/70">
            <span className="flex items-center gap-1.5 text-xs font-medium text-slate-600 dark:text-zinc-400">
              {t.kpiFaithfulness}
              <Info text={t.kpiFaithfulnessInfo(judgeModel, agentDate)} />
            </span>
            <span className="font-mono text-2xl font-semibold tracking-tight text-slate-950 sm:text-3xl dark:text-zinc-50">
              {pct(prodAgent.faithfulness)}
            </span>
            <span className="text-xs text-emerald-700 dark:text-emerald-400">
              {t.kpiFaithfulnessHint(prodAgent.sentences_supported, prodAgent.sentences_judged)}
            </span>
          </div>

          <div className="flex flex-col justify-between gap-2 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-xs sm:p-5 dark:border-zinc-800 dark:bg-zinc-900/70">
            <span className="flex items-center gap-1.5 text-xs font-medium text-slate-600 dark:text-zinc-400">
              {t.kpiPrecedence}
              <Info text={t.kpiPrecedenceInfo(retDate)} />
            </span>
            <span className="font-mono text-2xl font-semibold tracking-tight text-slate-950 sm:text-3xl dark:text-zinc-50">
              {pct(prodRet.right_source_wins)}
            </span>
            <span className="text-xs text-slate-500 dark:text-zinc-400">
              {t.kpiPrecedenceHint}
            </span>
          </div>

          <div className="flex flex-col justify-between gap-2 rounded-2xl border border-blue-200/80 bg-blue-50/40 p-4 shadow-xs sm:p-5 dark:border-blue-900/60 dark:bg-blue-950/25">
            <span className="text-xs font-medium text-blue-700 dark:text-blue-300">
              {t.kpiUnitCost}
            </span>
            <span className="font-mono text-2xl font-semibold tracking-tight text-slate-950 sm:text-3xl dark:text-zinc-50">
              {fmtUsd(unitCostUsd)}
            </span>
            <span className="text-xs text-slate-600 dark:text-zinc-400">
              {usage
                ? t.kpiUnitCostLive(usage.monthly_cap_eur, usage.estimated_queries_remaining)
                : t.kpiUnitCostEst}
            </span>
          </div>
        </section>

        {/* Row 2: Score by Topic + Monthly Budget */}
        <section id="model-benchmark" className="grid grid-cols-1 gap-4 scroll-mt-20 md:grid-cols-2">
          {/* Score by Topic */}
          <div className="flex flex-col justify-between gap-4 rounded-2xl border border-slate-200/90 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <div className="flex flex-col gap-3.5">
              <h2 className="text-sm font-semibold text-slate-950 dark:text-zinc-50">
                {t.topicsTitle}
              </h2>
              <div className="flex flex-col gap-3">
                {topicRows.map((row) => (
                  <div key={row.key} className="flex flex-col gap-1.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="min-w-0 truncate text-slate-700 dark:text-zinc-300">
                        {row.label}{" "}
                        <span className="text-slate-400 dark:text-zinc-500">({row.items})</span>
                      </span>
                      <span className="shrink-0 font-mono font-semibold text-slate-900 dark:text-zinc-100">
                        {pct(row.score)}{" "}
                        <span className="font-sans text-[10.5px] font-normal text-slate-500 dark:text-zinc-400">
                          {row.kind}
                        </span>
                      </span>
                    </div>
                    <Bar
                      value={row.score}
                      color={row.key === "adversarial" ? "bg-blue-600 dark:bg-blue-500" : "bg-emerald-500"}
                    />
                  </div>
                ))}
              </div>
            </div>
            <p className="border-t border-slate-100 pt-3 text-[11px] text-slate-500 dark:border-zinc-800/80 dark:text-zinc-400">
              {t.topicsFooter(
                pct(prodRet.recall_at_10),
                fmtMs(prodAgent.latency_ms_p50),
                agentDate,
              )}
            </p>
          </div>

          {/* Live Monthly Budget */}
          <div className="flex flex-col justify-between gap-4 rounded-2xl border border-slate-200/90 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <div className="flex flex-col gap-4">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-slate-950 dark:text-zinc-50">
                  {t.budgetTitle} {usage ? `(${usage.month.period})` : ""}
                </h2>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-mono text-[11px] font-semibold text-slate-700 dark:bg-zinc-800 dark:text-zinc-300">
                  {usage ? `${usage.cap_used_pct.toFixed(1)}% ${t.capUsed}` : "—"}
                </span>
              </div>

              <div className="flex flex-col gap-2">
                <div className="flex items-baseline gap-2">
                  <span className="font-mono text-3xl font-semibold text-slate-950 dark:text-zinc-50">
                    {usage ? fmtUsd(usage.month.cost_usd) : "—"}
                  </span>
                  <span className="text-xs text-slate-500 dark:text-zinc-400">
                    / €{monthlyCap.toFixed(2)} {t.capSuffix}
                  </span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200/90 dark:bg-zinc-800">
                  <div
                    className="h-full rounded-full bg-blue-600 transition-all duration-500 dark:bg-blue-500"
                    style={{ width: `${Math.min(100, usage?.cap_used_pct ?? 0)}%` }}
                  />
                </div>
              </div>

              <div className="grid grid-cols-3 gap-2.5">
                <div className="rounded-xl bg-slate-50 p-3 dark:bg-zinc-950/60">
                  <div className="text-[11px] text-slate-500 dark:text-zinc-400">
                    {t.queriesThisMonth}
                  </div>
                  <div className="mt-1 font-mono text-base font-semibold text-slate-950 dark:text-zinc-50">
                    {usage ? fmtInt(usage.month.queries, lang) : "—"}
                  </div>
                </div>
                <div className="rounded-xl bg-slate-50 p-3 dark:bg-zinc-950/60">
                  <div className="text-[11px] text-slate-500 dark:text-zinc-400">
                    {t.allTimeQueries}
                  </div>
                  <div className="mt-1 font-mono text-base font-semibold text-slate-950 dark:text-zinc-50">
                    {usage ? fmtInt(usage.all_time.queries, lang) : "—"}
                  </div>
                </div>
                <div className="rounded-xl bg-slate-50 p-3 dark:bg-zinc-950/60">
                  <div className="text-[11px] text-slate-500 dark:text-zinc-400">
                    {t.avgLatencyLabel}
                  </div>
                  <div className="mt-1 font-mono text-base font-semibold text-slate-950 dark:text-zinc-50">
                    {fmtMs(liveRef?.avg_latency_ms ?? prodAgent.latency_ms_p50)}
                  </div>
                </div>
              </div>
            </div>

            {/* Compact Cost Split Bar */}
            <div className="flex flex-col gap-1.5 border-t border-slate-100 pt-3 dark:border-zinc-800/80">
              <div className="flex h-2 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-zinc-800">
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
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-600 dark:text-zinc-400">
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-blue-500" aria-hidden="true" />
                  {t.driverInput} ({fmtShare(inputShare)})
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-emerald-500" aria-hidden="true" />
                  {t.driverOutput} ({fmtShare(outputShare)})
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-sky-400" aria-hidden="true" />
                  {t.driverEmbed} ({fmtShare(embedShare)})
                </span>
              </div>
            </div>
          </div>
        </section>

        {/* Row 3: Interactive 3-Model Cost Simulator */}
        <section className="flex flex-col gap-4 rounded-2xl border border-slate-200/90 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-sm font-semibold text-slate-950 dark:text-zinc-50">
              {t.calcTitle}
            </h2>
            <div className="flex flex-wrap items-center gap-1.5">
              {VOLUME_PRESETS.map((vol) => (
                <button
                  key={vol}
                  type="button"
                  onClick={() => setMonthlyVolume(vol)}
                  className={`rounded-lg border px-2.5 py-1 font-mono text-xs font-medium transition-colors ${
                    monthlyVolume === vol
                      ? "border-blue-500 bg-blue-50 text-blue-700 dark:border-blue-400 dark:bg-blue-950/60 dark:text-blue-300"
                      : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-400 dark:hover:bg-zinc-800"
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
              <span className="font-mono text-slate-500 dark:text-zinc-400">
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
              className="pp-field h-2 w-full cursor-pointer accent-blue-600 dark:accent-blue-400"
            />
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {simulatorModels.map((item) => {
              const overCap = item.projected > monthlyCap;
              return (
                <div
                  key={item.id}
                  className={`flex flex-col justify-between gap-3 rounded-xl border p-4 ${
                    item.featured
                      ? "border-blue-200/80 bg-blue-50/40 dark:border-blue-900/60 dark:bg-blue-950/25"
                      : "border-slate-200/90 bg-slate-50/70 dark:border-zinc-800 dark:bg-zinc-950/50"
                  }`}
                >
                  <div className="flex flex-col gap-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-slate-950 dark:text-zinc-50">
                        {item.name}
                      </span>
                      {item.featured && (
                        <span className="rounded-full bg-blue-600 px-2 py-0.5 text-[10px] font-semibold text-white dark:bg-blue-500">
                          {t.defaultBadge}
                        </span>
                      )}
                    </div>
                    <span className="font-mono text-[11px] text-slate-500 dark:text-zinc-400">
                      {item.meta}
                    </span>
                    <span className="text-xs text-slate-600 dark:text-zinc-400">{item.note}</span>
                  </div>
                  <div className="flex flex-wrap items-baseline justify-between gap-2 pt-1">
                    <span className="font-mono text-2xl font-semibold text-slate-950 dark:text-zinc-50">
                      {fmtUsd(item.projected)}
                    </span>
                    <span
                      className={`text-[11px] font-medium ${
                        overCap
                          ? "text-amber-700 dark:text-amber-400"
                          : "text-emerald-700 dark:text-emerald-400"
                      }`}
                    >
                      {overCap ? t.exceedsCap(monthlyCap) : t.withinCap(monthlyCap)}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        </section>

        {/* Row 4: Daily Activity (only when live data exists) */}
        {usage && (usage.today || dailyUsage.length > 0) && (
          <section className="flex flex-col gap-4 rounded-2xl border border-slate-200/90 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <h2 className="text-sm font-semibold text-slate-950 dark:text-zinc-50">
              {t.visitorsTitle}
            </h2>

            {usage.today && (
              <div className="grid grid-cols-3 gap-2.5">
                <div className="rounded-xl bg-slate-50 p-3 dark:bg-zinc-950/60">
                  <div className="text-[11px] text-slate-500 dark:text-zinc-400">
                    {t.todayLabel} · {t.visitorsLabel}
                  </div>
                  <div className="mt-1 font-mono text-lg font-semibold text-slate-950 dark:text-zinc-50">
                    {fmtInt(usage.today.visitors, lang)}
                  </div>
                </div>
                <div className="rounded-xl bg-slate-50 p-3 dark:bg-zinc-950/60">
                  <div className="text-[11px] text-slate-500 dark:text-zinc-400">
                    {t.todayLabel} · {t.questionsLabel}
                  </div>
                  <div className="mt-1 font-mono text-lg font-semibold text-slate-950 dark:text-zinc-50">
                    {fmtInt(usage.today.questions, lang)}
                  </div>
                </div>
                <div className="rounded-xl bg-slate-50 p-3 dark:bg-zinc-950/60">
                  <div className="text-[11px] text-slate-500 dark:text-zinc-400">
                    {t.todayLabel} · {t.limitReachedLabel}
                  </div>
                  <div className="mt-1 font-mono text-lg font-semibold text-slate-950 dark:text-zinc-50">
                    {fmtInt(usage.today.refused, lang)}
                  </div>
                </div>
              </div>
            )}

            {dailyUsage.length > 0 && (
              <div className="flex flex-col gap-2 text-xs">
                <div className="flex items-center gap-3 pl-[4.5rem] text-[11px] font-medium text-slate-500 dark:text-zinc-400">
                  <span className="flex-1">{t.visitorsLabel}</span>
                  <span className="flex-1">{t.questionsLabel}</span>
                </div>
                {dailyUsage.map((d) => (
                  <div key={d.day} className="flex items-center gap-3">
                    <span className="w-16 shrink-0 font-mono text-[10px] text-slate-500 dark:text-zinc-500">
                      {d.day}
                    </span>
                    <div className="flex flex-1 items-center gap-2">
                      <Bar value={d.visitors / maxDailyVisitors} color="bg-sky-400" />
                      <span className="w-9 shrink-0 text-right font-mono text-slate-600 dark:text-zinc-400">
                        {fmtInt(d.visitors, lang)}
                      </span>
                    </div>
                    <div className="flex flex-1 items-center gap-2">
                      <Bar
                        value={d.questions / maxDailyQuestions}
                        color="bg-blue-600 dark:bg-blue-500"
                      />
                      <span className="w-9 shrink-0 text-right font-mono text-slate-600 dark:text-zinc-400">
                        {fmtInt(d.questions, lang)}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}

            <p className="border-t border-slate-100 pt-3 text-[11px] text-slate-500 dark:border-zinc-800/80 dark:text-zinc-400">
              {t.dailyLimitsNote(usage.daily_question_limit, usage.account_daily_question_limit)}
            </p>
          </section>
        )}

        {/* Row 5: Collapsible Methodology & Privacy */}
        <section className="overflow-hidden rounded-2xl border border-slate-200/90 bg-slate-50/70 dark:border-zinc-800 dark:bg-zinc-900/40">
          <button
            type="button"
            onClick={() => setMethodOpen((v) => !v)}
            aria-expanded={methodOpen}
            aria-controls={methodPanelId}
            className="flex w-full items-center justify-between gap-2 px-5 py-3.5 text-left transition-colors hover:bg-slate-100/70 dark:hover:bg-zinc-800/40"
          >
            <span className="text-xs font-semibold text-slate-700 dark:text-zinc-300">
              {t.methodTitle}
            </span>
            <span className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-500 dark:text-zinc-400">
              <span>{methodOpen ? t.hideDetails : t.showDetails}</span>
              <ChevronDownIcon
                className={`h-3.5 w-3.5 transition-transform duration-200 ${
                  methodOpen ? "rotate-180" : ""
                }`}
              />
            </span>
          </button>
          {methodOpen && (
            <div
              id={methodPanelId}
              className="border-t border-slate-200/70 px-5 py-4 text-xs leading-relaxed text-slate-600 dark:border-zinc-800/70 dark:text-zinc-400"
            >
              <ul className="flex list-disc flex-col gap-2 pl-4">
                {t
                  .methodBullets(
                    chunksLabel,
                    verifiedRules,
                    data.golden_set.verified_items,
                    judgeModel,
                    pct(prodAgent.removed_sentence_rate),
                    agentDate,
                  )
                  .map((item) => (
                    <li key={item}>{item}</li>
                  ))}
              </ul>
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
