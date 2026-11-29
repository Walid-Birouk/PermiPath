"use client";

import Link from "next/link";
import { useState } from "react";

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

const LABELS = {
  fr: {
    navAsk: "Poser une question",
    navMetrics: "Métriques",
    title: "Évaluation & métriques publiques",
    subtitle:
      "Progression mesurée sur le jeu de référence v1 (32 questions vérifiées issues de sources officielles). Chaque chiffre provient directement des rapports archivés dans evals/results/.",
    kpiFaithfulness: "Fidélité (juge LLM)",
    kpiRecall10: "Rappel sources @10",
    kpiPrecedence: "Préséance algérienne",
    kpiLatency: "Latence médiane (p50)",
    vsBaseline: "vs baseline",
    retrievalHeading: "1. Progression de la recherche (Retrieval)",
    retrievalSub:
      "De la baseline pré-vectorisée Service-Public (bge-m3) jusqu’à la recherche hybride + préséance + plafond par source.",
    agentHeading: "2. Fidélité, règles vérifiées et comparaison de modèles",
    agentSub:
      "Chaque phrase de réponse est vérifiée par un juge distinct (mistral-large-4-0) face aux extraits officiels qu’elle cite.",
    prodBadge: "Production (UE)",
    evalOnlyBadge: "Éval uniquement",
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
    colRemoved: "Phrases retirées",
    methodologyHeading: "Méthodologie et limites",
    methodologyItems: [
      "Jeu de référence v1 : 32 questions vérifiées (24 réponses, 3 refus hors périmètre, 3 orientations urgentes, 2 abstentions), dont 7 cas régis par l’accord franco-algérien du 27 décembre 1968.",
      "Limite d’optimisation : les prompts, poids hybrides et règles de préséance ont été affinés sur ces 32 questions. Un jeu de test tenu à l’écart (golden v2) est prévu pour mesurer la généralisation.",
      "Juge indépendant : la fidélité est évaluée phrase par phrase par mistral-large-4-0 (distinct du modèle de réponse mistral-medium-2604 afin de limiter l’auto-préférence).",
      "Confidentialité : deepseek-chat est inclus uniquement pour comparaison hors ligne ; le trafic utilisateur reste intégralement hébergé dans l’Union européenne.",
    ],
  },
  en: {
    navAsk: "Ask a question",
    navMetrics: "Metrics",
    title: "Public evaluation metrics",
    subtitle:
      "Measured progression on golden set v1 (32 verified questions grounded in official French legal sources). Every number is exported directly from archived reports in evals/results/.",
    kpiFaithfulness: "Faithfulness (LLM judge)",
    kpiRecall10: "Source recall @10",
    kpiPrecedence: "Algerian precedence",
    kpiLatency: "Median latency (p50)",
    vsBaseline: "vs baseline",
    retrievalHeading: "1. Retrieval progression",
    retrievalSub:
      "From the pre-vectorised Service-Public baseline (bge-m3) to hybrid FTS + vector + Algerian precedence + per-source diversity cap.",
    agentHeading: "2. Faithfulness, verified rules, and model comparison",
    agentSub:
      "Every answer sentence is checked by a separate judge model (mistral-large-4-0) against the exact official excerpts it cites.",
    prodBadge: "Production (EU)",
    evalOnlyBadge: "Eval-only",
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
    methodologyHeading: "Methodology & caveats",
    methodologyItems: [
      "Golden set v1: 32 verified items (24 answer, 3 out-of-scope refuse, 3 urgent handoff, 2 abstain), including 7 Algerian precedence cases governed by the 1968 Franco-Algerian agreement.",
      "Development-set caveat: prompts, hybrid weights, and precedence rules were tuned on these 32 items. A held-out golden v2 split is planned to measure out-of-sample generalization.",
      "Independent judge: sentence-level faithfulness is scored by mistral-large-4-0, separate from the production answer model (mistral-medium-2604) to limit self-preference.",
      "EU privacy: deepseek-chat is shown for offline evaluation comparison only; live user traffic stays strictly EU-hosted.",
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
  const sign = diff >= 0 ? "+" : "";
  return `${sign}${diff.toFixed(1)} pts`;
}

function fmtMs(ms: number | null): string {
  if (ms === null) return "—";
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  return `${Math.round(ms)} ms`;
}

function Bar({ value, color }: { value: number | null; color: string }) {
  const width = value === null ? 0 : Math.max(0, Math.min(100, value * 100));
  return (
    <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-zinc-800">
      <div className={`h-full rounded-full ${color}`} style={{ width: `${width}%` }} />
    </div>
  );
}

export function MetricsClient({ data }: { data: MetricsSnapshot }) {
  const [lang, setLang] = useState<Lang>("fr");
  const t = LABELS[lang];

  const baseRet = data.retrieval[0];
  const prodRet = data.retrieval.find((r) => r.production) ?? data.retrieval[data.retrieval.length - 1];
  const baseAgent = data.agent[0];
  const prodAgent = data.agent.find((a) => a.production) ?? data.agent[data.agent.length - 1];

  return (
    <div className="flex min-h-screen flex-col">
      <nav className="sticky top-0 z-20 border-b border-slate-200/80 bg-white/85 backdrop-blur-md dark:border-zinc-800/80 dark:bg-zinc-950/85">
        <div className="mx-auto flex h-14 w-full max-w-5xl items-center justify-between gap-4 px-5 sm:px-8">
          <div className="flex items-center gap-5">
            <Link href="/" className="flex items-center gap-2.5">
              <span
                className="flex h-7 w-7 items-center justify-center rounded-lg bg-indigo-600 text-xs font-bold text-white shadow-xs dark:bg-indigo-500"
                aria-hidden="true"
              >
                P
              </span>
              <span className="text-base font-semibold tracking-tight text-slate-950 dark:text-zinc-50">
                PermiPath
              </span>
            </Link>
            <div className="flex items-center gap-1 text-xs font-medium">
              <Link
                href="/"
                className="rounded-md px-2.5 py-1.5 text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-950 dark:text-zinc-400 dark:hover:bg-zinc-900 dark:hover:text-zinc-100"
              >
                {t.navAsk}
              </Link>
              <Link
                href="/metrics"
                aria-current="page"
                className="rounded-md bg-indigo-50 px-2.5 py-1.5 text-indigo-700 dark:bg-indigo-950/60 dark:text-indigo-300"
              >
                {t.navMetrics}
              </Link>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <div
              role="group"
              aria-label="Language"
              className="inline-flex rounded-lg border border-slate-200 bg-slate-100/80 p-0.5 dark:border-zinc-800 dark:bg-zinc-900"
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
                      : "text-slate-600 hover:text-slate-950 dark:text-zinc-400 dark:hover:text-zinc-100"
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
        <header className="flex flex-col gap-3">
          <h1 className="text-2xl font-semibold tracking-tight text-slate-950 sm:text-3xl dark:text-zinc-50">
            {t.title}
          </h1>
          <p className="max-w-3xl text-sm leading-relaxed text-slate-600 dark:text-zinc-400">
            {t.subtitle}
          </p>
        </header>

        <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div className="flex flex-col gap-1.5 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <span className="text-xs font-medium text-slate-500 dark:text-zinc-400">
              {t.kpiFaithfulness}
            </span>
            <span className="font-mono text-2xl font-semibold text-slate-950 dark:text-zinc-50">
              {pct(prodAgent.faithfulness)}
            </span>
            <span className="text-xs font-medium text-emerald-700 dark:text-emerald-400">
              {fmtDelta(prodAgent.faithfulness, baseAgent.faithfulness)} {t.vsBaseline} (
              {prodAgent.sentences_supported}/{prodAgent.sentences_judged})
            </span>
          </div>

          <div className="flex flex-col gap-1.5 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <span className="text-xs font-medium text-slate-500 dark:text-zinc-400">
              {t.kpiRecall10}
            </span>
            <span className="font-mono text-2xl font-semibold text-slate-950 dark:text-zinc-50">
              {pct(prodRet.recall_at_10)}
            </span>
            <span className="text-xs font-medium text-emerald-700 dark:text-emerald-400">
              {fmtDelta(prodRet.recall_at_10, baseRet.recall_at_10)} {t.vsBaseline}
            </span>
          </div>

          <div className="flex flex-col gap-1.5 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <span className="text-xs font-medium text-slate-500 dark:text-zinc-400">
              {t.kpiPrecedence}
            </span>
            <span className="font-mono text-2xl font-semibold text-slate-950 dark:text-zinc-50">
              {pct(prodRet.right_source_wins)}
            </span>
            <span className="text-xs font-medium text-emerald-700 dark:text-emerald-400">
              {fmtDelta(prodRet.right_source_wins, baseRet.right_source_wins)} {t.vsBaseline}
            </span>
          </div>

          <div className="flex flex-col gap-1.5 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900/70">
            <span className="text-xs font-medium text-slate-500 dark:text-zinc-400">
              {t.kpiLatency}
            </span>
            <span className="font-mono text-2xl font-semibold text-slate-950 dark:text-zinc-50">
              {fmtMs(prodAgent.latency_ms_p50)}
            </span>
            <span className="text-xs text-slate-500 dark:text-zinc-400">
              p95: {fmtMs(prodAgent.latency_ms_p95)} · {prodAgent.model}
            </span>
          </div>
        </section>

        <section className="flex flex-col gap-4">
          <div>
            <h2 className="text-lg font-semibold text-slate-950 dark:text-zinc-50">
              {t.retrievalHeading}
            </h2>
            <p className="text-sm text-slate-600 dark:text-zinc-400">{t.retrievalSub}</p>
          </div>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {data.retrieval.map((run) => (
              <div
                key={run.id}
                className={`flex flex-col gap-3 rounded-2xl border p-4 ${
                  run.production
                    ? "border-indigo-300 bg-indigo-50/40 dark:border-indigo-800 dark:bg-indigo-950/25"
                    : "border-slate-200 bg-white dark:border-zinc-800 dark:bg-zinc-900/60"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex flex-col gap-0.5">
                    <span className="text-sm font-medium text-slate-950 dark:text-zinc-50">
                      {lang === "fr" ? run.label_fr : run.label_en}
                    </span>
                    <span className="font-mono text-[11px] text-slate-400 dark:text-zinc-500">
                      {run.step} · {run.date}
                    </span>
                  </div>
                  {run.production && (
                    <span className="shrink-0 rounded-full bg-indigo-600 px-2 py-0.5 text-[10px] font-semibold text-white dark:bg-indigo-500">
                      {t.prodBadge}
                    </span>
                  )}
                </div>
                <div className="flex flex-col gap-2 text-xs">
                  <div className="flex flex-col gap-1">
                    <div className="flex justify-between">
                      <span className="text-slate-600 dark:text-zinc-400">{t.colRecall5}</span>
                      <span className="font-mono font-medium">{pct(run.recall_at_5)}</span>
                    </div>
                    <Bar value={run.recall_at_5} color="bg-indigo-500" />
                  </div>
                  <div className="flex flex-col gap-1">
                    <div className="flex justify-between">
                      <span className="text-slate-600 dark:text-zinc-400">{t.colRecall10}</span>
                      <span className="font-mono font-medium">{pct(run.recall_at_10)}</span>
                    </div>
                    <Bar value={run.recall_at_10} color="bg-sky-500" />
                  </div>
                  <div className="flex flex-col gap-1">
                    <div className="flex justify-between">
                      <span className="text-slate-600 dark:text-zinc-400">{t.colRightSource}</span>
                      <span className="font-mono font-medium">{pct(run.right_source_wins)}</span>
                    </div>
                    <Bar value={run.right_source_wins} color="bg-emerald-500" />
                  </div>
                </div>
              </div>
            ))}
          </div>

          <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white dark:border-zinc-800 dark:bg-zinc-900/60">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50 text-slate-600 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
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
        </section>

        <section className="flex flex-col gap-4">
          <div>
            <h2 className="text-lg font-semibold text-slate-950 dark:text-zinc-50">
              {t.agentHeading}
            </h2>
            <p className="text-sm text-slate-600 dark:text-zinc-400">{t.agentSub}</p>
          </div>

          <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white dark:border-zinc-800 dark:bg-zinc-900/60">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50 text-slate-600 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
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
                        ? "bg-indigo-50/40 text-slate-950 dark:bg-indigo-950/25 dark:text-zinc-50"
                        : "text-slate-800 dark:text-zinc-200"
                    }
                  >
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">
                          {lang === "fr" ? run.label_fr : run.label_en}
                        </span>
                        {run.production && (
                          <span className="rounded-full bg-indigo-600 px-2 py-0.5 text-[10px] font-semibold text-white dark:bg-indigo-500">
                            {t.prodBadge}
                          </span>
                        )}
                        {run.eval_only && (
                          <span className="rounded-full border border-slate-300 px-2 py-0.5 text-[10px] font-medium text-slate-600 dark:border-zinc-700 dark:text-zinc-400">
                            {t.evalOnlyBadge}
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="px-3 py-3 font-mono font-semibold">
                      {pct(run.faithfulness)}{" "}
                      <span className="font-normal text-slate-400 dark:text-zinc-500">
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
        </section>

        <section className="rounded-2xl border border-slate-200 bg-slate-100/70 p-5 text-xs leading-relaxed text-slate-600 dark:border-zinc-800 dark:bg-zinc-900/50 dark:text-zinc-400">
          <h2 className="mb-2.5 text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-zinc-300">
            {t.methodologyHeading}
          </h2>
          <ul className="flex list-disc flex-col gap-1.5 pl-4">
            {t.methodologyItems.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      </main>
    </div>
  );
}
