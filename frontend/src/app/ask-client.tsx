"use client";

import Link from "next/link";
import { FormEvent, KeyboardEvent, ReactNode, useState } from "react";

import {
  AskResponse,
  COPY,
  formatRetryAfter,
  JourneyStage,
  Lang,
  Nationality,
} from "./i18n";
import { ThemeToggle } from "./theme-toggle";

const STAGES: JourneyStage[] = [
  "arriving",
  "renewing",
  "working",
  "finishing",
  "job_offer",
  "settling",
];

const NATIONALITIES: Nationality[] = ["unknown", "other", "algerian"];

const SOURCE_BADGE_STYLES: Record<string, string> = {
  law: "bg-indigo-50 text-indigo-800 border-indigo-200 dark:bg-indigo-950/60 dark:text-indigo-300 dark:border-indigo-900/70",
  treaty:
    "bg-emerald-50 text-emerald-800 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-900/70",
  case_law:
    "bg-violet-50 text-violet-800 border-violet-200 dark:bg-violet-950/60 dark:text-violet-300 dark:border-violet-900/70",
  fact_sheet:
    "bg-sky-50 text-sky-800 border-sky-200 dark:bg-sky-950/60 dark:text-sky-300 dark:border-sky-900/70",
  prefecture:
    "bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-900/70",
};

interface AskClientProps {
  statusSlot: ReactNode;
}

export function AskClient({ statusSlot }: AskClientProps) {
  const [lang, setLang] = useState<Lang>("fr");
  const [question, setQuestion] = useState("");
  const [nationality, setNationality] = useState<Nationality>("unknown");
  const [stage, setStage] = useState<JourneyStage | "">("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<AskResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [highlightedSource, setHighlightedSource] = useState<number | null>(null);

  const t = COPY[lang];
  const trimmedLength = question.trim().length;

  async function submitQuestion(
    q: string,
    nat: Nationality,
    stg: JourneyStage | "",
    currentLang: Lang,
  ) {
    const cleaned = q.trim();
    const copy = COPY[currentLang];
    if (cleaned.length < 5 || cleaned.length > 1000) {
      setError(copy.errors.tooShort);
      return;
    }

    setLoading(true);
    setError(null);
    setHighlightedSource(null);

    try {
      const response = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: cleaned,
          lang: currentLang,
          nationality: nat,
          ...(stg ? { stage: stg } : {}),
        }),
      });

      if (response.status === 429) {
        const hint = formatRetryAfter(response.headers.get("retry-after"), currentLang);
        setError(copy.errors.rateLimited(hint));
        setResult(null);
        return;
      }
      if (response.status === 503) {
        setError(copy.errors.spendCap);
        setResult(null);
        return;
      }
      if (response.status === 422) {
        setError(copy.errors.tooShort);
        return;
      }
      if (response.status === 502) {
        setError(copy.errors.unreachable);
        return;
      }
      if (!response.ok) {
        setError(copy.errors.generic);
        return;
      }

      const data = (await response.json()) as AskResponse;
      setResult(data);
    } catch {
      setError(copy.errors.unreachable);
    } finally {
      setLoading(false);
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void submitQuestion(question, nationality, stage, lang);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter" && !loading) {
      event.preventDefault();
      void submitQuestion(question, nationality, stage, lang);
    }
  }

  function selectSource(n: number) {
    setHighlightedSource(n);
    const el = document.getElementById(`source-${n}`);
    el?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function pickExample(example: {
    question: string;
    nationality?: Nationality;
    stage?: JourneyStage;
  }) {
    const nextNat = example.nationality ?? "unknown";
    const nextStage = example.stage ?? "";
    setQuestion(example.question);
    setNationality(nextNat);
    setStage(nextStage);
    void submitQuestion(example.question, nextNat, nextStage, lang);
  }

  function resetAll() {
    setQuestion("");
    setResult(null);
    setError(null);
    setHighlightedSource(null);
  }

  return (
    <div className="flex min-h-screen flex-col">
      <nav className="sticky top-0 z-20 border-b border-slate-200/80 bg-white/85 backdrop-blur-md dark:border-zinc-800/80 dark:bg-zinc-950/85">
        <div className="mx-auto flex h-14 w-full max-w-4xl items-center justify-between gap-4 px-5 sm:px-8">
          <div className="flex items-center gap-4">
            <div className="flex items-center gap-2.5">
              <span
                className="flex h-7 w-7 items-center justify-center rounded-lg bg-indigo-600 text-xs font-bold text-white shadow-xs dark:bg-indigo-500"
                aria-hidden="true"
              >
                P
              </span>
              <span className="text-base font-semibold tracking-tight text-slate-950 dark:text-zinc-50">
                PermiPath
              </span>
              <span className="rounded-full border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700 dark:border-indigo-900/70 dark:bg-indigo-950/60 dark:text-indigo-300">
                Beta
              </span>
            </div>
            <Link
              href="/metrics"
              className="rounded-md px-2.5 py-1.5 text-xs font-medium text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-950 dark:text-zinc-400 dark:hover:bg-zinc-900 dark:hover:text-zinc-100"
            >
              {lang === "fr" ? "Métriques" : "Metrics"}
            </Link>
          </div>

          <div className="flex items-center gap-2.5">
            <div className="hidden sm:block">{statusSlot}</div>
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

      <main className="mx-auto flex w-full max-w-4xl flex-1 flex-col gap-8 px-5 py-8 sm:px-8 sm:py-12">
        <header className="flex flex-col gap-4">
          <h1 className="max-w-2xl text-2xl font-semibold tracking-tight text-slate-950 sm:text-3xl dark:text-zinc-50">
            {t.heroTitle}
          </h1>
          <p className="max-w-2xl text-sm leading-relaxed text-slate-600 sm:text-base dark:text-zinc-400">
            {t.tagline}
          </p>
          <div className="flex flex-wrap items-center gap-2 pt-1">
            {t.trustPoints.map((point) => (
              <span
                key={point}
                className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3 py-1 text-xs font-medium text-slate-700 dark:border-zinc-800 dark:bg-zinc-900/80 dark:text-zinc-300"
              >
                <span className="h-1.5 w-1.5 rounded-full bg-indigo-500" aria-hidden="true" />
                {point}
              </span>
            ))}
          </div>
        </header>

        <section className="rounded-2xl border border-slate-200/90 bg-white p-5 shadow-xs sm:p-6 dark:border-zinc-800 dark:bg-zinc-900/70">
          <form onSubmit={handleSubmit} className="flex flex-col gap-5">
            <div className="flex flex-col gap-2">
              <div className="flex items-baseline justify-between">
                <label
                  htmlFor="question"
                  className="text-sm font-medium text-slate-900 dark:text-zinc-100"
                >
                  {t.questionLabel}
                </label>
                <span
                  className={`font-mono text-xs ${
                    trimmedLength > 1000
                      ? "text-red-600 dark:text-red-400"
                      : "text-slate-400 dark:text-zinc-500"
                  }`}
                >
                  {trimmedLength}/1000
                </span>
              </div>
              <textarea
                id="question"
                rows={3}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={t.questionPlaceholder}
                disabled={loading}
                className="w-full resize-y rounded-xl border border-slate-200 bg-slate-50/60 px-4 py-3 text-sm text-slate-950 placeholder:text-slate-400 focus:border-indigo-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20 disabled:opacity-60 dark:border-zinc-700/80 dark:bg-zinc-950/70 dark:text-zinc-50 dark:placeholder:text-zinc-500 dark:focus:border-indigo-400 dark:focus:bg-zinc-950"
              />
            </div>

            <div className="flex flex-col gap-4 border-t border-slate-100 pt-4 dark:border-zinc-800/80">
              <div className="flex flex-col gap-2">
                <span className="text-xs font-medium text-slate-600 dark:text-zinc-400">
                  {t.nationalityLabel}
                </span>
                <div className="flex flex-wrap gap-2" role="radiogroup" aria-label={t.nationalityLabel}>
                  {NATIONALITIES.map((nat) => {
                    const active = nationality === nat;
                    return (
                      <button
                        key={nat}
                        type="button"
                        role="radio"
                        aria-checked={active}
                        disabled={loading}
                        onClick={() => setNationality(nat)}
                        className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
                          active
                            ? "border-indigo-600 bg-indigo-600 text-white dark:border-indigo-500 dark:bg-indigo-500 dark:text-white"
                            : "border-slate-200 bg-slate-50 text-slate-700 hover:border-slate-300 hover:bg-slate-100 dark:border-zinc-800 dark:bg-zinc-950/60 dark:text-zinc-300 dark:hover:border-zinc-700 dark:hover:bg-zinc-800"
                        }`}
                      >
                        {t.nationalityOptions[nat]}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="flex flex-col gap-2">
                <span className="text-xs font-medium text-slate-600 dark:text-zinc-400">
                  {t.stageLabel}
                </span>
                <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label={t.stageLabel}>
                  <button
                    type="button"
                    role="radio"
                    aria-checked={stage === ""}
                    disabled={loading}
                    onClick={() => setStage("")}
                    className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
                      stage === ""
                        ? "border-slate-900 bg-slate-900 text-white dark:border-zinc-100 dark:bg-zinc-100 dark:text-zinc-950"
                        : "border-slate-200 bg-white text-slate-600 hover:border-slate-300 hover:text-slate-950 dark:border-zinc-800 dark:bg-zinc-950/60 dark:text-zinc-400 dark:hover:border-zinc-700 dark:hover:text-zinc-100"
                    }`}
                  >
                    {t.stageAny}
                  </button>
                  {STAGES.map((stg) => {
                    const active = stage === stg;
                    return (
                      <button
                        key={stg}
                        type="button"
                        role="radio"
                        aria-checked={active}
                        disabled={loading}
                        onClick={() => setStage(stg)}
                        className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
                          active
                            ? "border-slate-900 bg-slate-900 text-white dark:border-zinc-100 dark:bg-zinc-100 dark:text-zinc-950"
                            : "border-slate-200 bg-white text-slate-600 hover:border-slate-300 hover:text-slate-950 dark:border-zinc-800 dark:bg-zinc-950/60 dark:text-zinc-400 dark:hover:border-zinc-700 dark:hover:text-zinc-100"
                        }`}
                      >
                        {t.stages[stg]}
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
              <div className="flex items-center gap-2.5">
                <button
                  type="submit"
                  disabled={loading || trimmedLength < 5}
                  className="inline-flex items-center justify-center rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-medium text-white shadow-xs transition-colors hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-indigo-500 dark:hover:bg-indigo-400"
                >
                  {loading ? t.askingButton : t.askButton}
                </button>
                {result && !loading && (
                  <button
                    type="button"
                    onClick={resetAll}
                    className="rounded-xl border border-slate-200 px-3.5 py-2.5 text-xs font-medium text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-950 dark:border-zinc-800 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
                  >
                    {t.clearButton}
                  </button>
                )}
              </div>
              <span className="hidden font-mono text-[11px] text-slate-400 sm:inline dark:text-zinc-500">
                Ctrl + Enter
              </span>
            </div>
          </form>
        </section>

        {!result && !loading && (
          <section className="flex flex-col gap-3">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-zinc-400">
              {t.examplesLabel}
            </h2>
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {t.examples.map((ex) => (
                <button
                  key={ex.question}
                  type="button"
                  onClick={() => pickExample(ex)}
                  className="group flex items-start justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-left text-xs leading-relaxed text-slate-700 transition-all hover:border-indigo-300 hover:bg-indigo-50/40 hover:text-slate-950 dark:border-zinc-800 dark:bg-zinc-900/50 dark:text-zinc-300 dark:hover:border-indigo-800 dark:hover:bg-indigo-950/30 dark:hover:text-zinc-50"
                >
                  <span>{ex.question}</span>
                  <span
                    className="mt-0.5 text-slate-400 transition-transform group-hover:translate-x-0.5 group-hover:text-indigo-600 dark:text-zinc-600 dark:group-hover:text-indigo-400"
                    aria-hidden="true"
                  >
                    →
                  </span>
                </button>
              ))}
            </div>
          </section>
        )}

        {loading && (
          <div
            role="status"
            className="flex flex-col gap-3 rounded-2xl border border-slate-200 bg-white p-6 dark:border-zinc-800 dark:bg-zinc-900/70"
          >
            <div className="flex items-center gap-2.5 text-sm font-medium text-slate-700 dark:text-zinc-300">
              <span className="h-2 w-2 animate-ping rounded-full bg-indigo-500" aria-hidden="true" />
              {t.loadingMessage}
            </div>
            <div className="h-3 w-5/6 animate-pulse rounded bg-slate-200 dark:bg-zinc-800" />
            <div className="h-3 w-4/6 animate-pulse rounded bg-slate-200 dark:bg-zinc-800" />
            <div className="h-3 w-3/6 animate-pulse rounded bg-slate-200 dark:bg-zinc-800" />
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="flex flex-col gap-3 rounded-2xl border border-red-200 bg-red-50/90 p-5 text-sm text-red-900 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-200"
          >
            <p>{error}</p>
            <div>
              <button
                type="button"
                onClick={() => void submitQuestion(question, nationality, stage, lang)}
                className="rounded-lg border border-red-300 bg-white px-3.5 py-1.5 text-xs font-medium text-red-800 transition-colors hover:bg-red-100 dark:border-red-800 dark:bg-red-950 dark:text-red-200 dark:hover:bg-red-900"
              >
                {t.errors.retryButton}
              </button>
            </div>
          </div>
        )}

        {result && !loading && (
          <article className="flex flex-col gap-6">
            <div
              className={`flex flex-col gap-4 rounded-2xl border p-6 shadow-xs ${
                result.kind === "handoff"
                  ? "border-amber-300 bg-amber-50/80 dark:border-amber-800/80 dark:bg-amber-950/30"
                  : result.kind === "answer"
                    ? "border-slate-200 bg-white dark:border-zinc-800 dark:bg-zinc-900/75"
                    : "border-slate-200 bg-slate-50 dark:border-zinc-800 dark:bg-zinc-900/60"
              }`}
            >
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                    result.kind === "answer"
                      ? "bg-indigo-100 text-indigo-900 dark:bg-indigo-950 dark:text-indigo-200"
                      : result.kind === "handoff"
                        ? "bg-amber-200 text-amber-950 dark:bg-amber-900 dark:text-amber-100"
                        : "bg-slate-200 text-slate-800 dark:bg-zinc-800 dark:text-zinc-200"
                  }`}
                >
                  {COPY[result.lang].kindLabels[result.kind]}
                </span>
                {result.governing === "agreement" && (
                  <span className="rounded-full bg-emerald-100 px-2.5 py-0.5 text-xs font-semibold text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200">
                    {COPY[result.lang].governingAgreement}
                  </span>
                )}
              </div>

              <div className="flex flex-col gap-3 text-[15px] leading-relaxed text-slate-900 dark:text-zinc-100">
                {result.sentences.map((sentence, idx) => (
                  <p key={idx}>
                    {sentence.text}
                    {sentence.sources.length > 0 && (
                      <span className="ml-1.5 inline-flex flex-wrap gap-1 align-baseline">
                        {sentence.sources.map((n) => (
                          <button
                            key={n}
                            type="button"
                            onClick={() => selectSource(n)}
                            className="rounded-md bg-indigo-50 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-indigo-700 transition-colors hover:bg-indigo-100 dark:bg-indigo-950/80 dark:text-indigo-300 dark:hover:bg-indigo-900"
                          >
                            [{n}]
                          </button>
                        ))}
                      </span>
                    )}
                  </p>
                ))}
              </div>
            </div>

            {result.sources.length > 0 && (
              <section className="flex flex-col gap-3">
                <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-zinc-400">
                  {COPY[result.lang].sourcesHeading}
                </h2>
                <ol className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  {result.sources.map((src) => {
                    const badgeStyle =
                      SOURCE_BADGE_STYLES[src.source_type] ??
                      "bg-slate-100 text-slate-700 border-slate-200 dark:bg-zinc-800 dark:text-zinc-300 dark:border-zinc-700";
                    return (
                      <li
                        key={src.n}
                        id={`source-${src.n}`}
                        className={`flex flex-col justify-between gap-2.5 rounded-xl border p-4 text-xs transition-all ${
                          highlightedSource === src.n
                            ? "border-indigo-500 bg-indigo-50/60 ring-2 ring-indigo-500/20 dark:border-indigo-400 dark:bg-indigo-950/35"
                            : "border-slate-200 bg-white dark:border-zinc-800 dark:bg-zinc-900/60"
                        }`}
                      >
                        <div className="flex items-start gap-2.5">
                          <span className="mt-0.5 shrink-0 rounded-md bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-slate-800 dark:bg-zinc-800 dark:text-zinc-200">
                            {src.n}
                          </span>
                          <a
                            href={src.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="font-medium leading-snug text-indigo-700 underline-offset-2 hover:underline dark:text-indigo-400"
                          >
                            {src.title}
                            <span className="ml-1 text-[10px] opacity-70" aria-hidden="true">
                              ↗
                            </span>
                          </a>
                        </div>
                        <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-500 dark:text-zinc-400">
                          <span className={`rounded-md border px-2 py-0.5 font-medium ${badgeStyle}`}>
                            {COPY[result.lang].sourceTypes[src.source_type] ?? src.source_type}
                          </span>
                          {src.authority === "secondary" && (
                            <span className="rounded-md bg-amber-100 px-2 py-0.5 font-medium text-amber-900 dark:bg-amber-950 dark:text-amber-200">
                              {COPY[result.lang].secondaryBadge}
                            </span>
                          )}
                          <span>
                            {COPY[result.lang].inForceOn}: {src.in_force_on}
                          </span>
                          {src.checked_at && (
                            <span>
                              {COPY[result.lang].checkedAt}: {src.checked_at}
                            </span>
                          )}
                        </div>
                      </li>
                    );
                  })}
                </ol>
              </section>
            )}

            {result.notices.length > 0 && (
              <aside className="flex flex-col gap-2 rounded-2xl border border-slate-200 bg-slate-100/70 p-4 text-xs leading-relaxed text-slate-600 dark:border-zinc-800 dark:bg-zinc-900/50 dark:text-zinc-400">
                <h2 className="font-semibold uppercase tracking-wider text-slate-500 dark:text-zinc-400">
                  {COPY[result.lang].noticesHeading}
                </h2>
                <ul className="flex flex-col gap-1.5">
                  {result.notices.map((notice, idx) => (
                    <li key={idx}>{notice}</li>
                  ))}
                </ul>
              </aside>
            )}
          </article>
        )}
      </main>

      <footer className="border-t border-slate-200/80 bg-white/60 dark:border-zinc-800/80 dark:bg-zinc-950/60">
        <div className="mx-auto flex w-full max-w-4xl flex-col items-start justify-between gap-2 px-5 py-5 text-xs text-slate-500 sm:flex-row sm:items-center sm:px-8 dark:text-zinc-400">
          <p>{t.licenceFooter}</p>
          <div className="sm:hidden">{statusSlot}</div>
        </div>
      </footer>
    </div>
  );
}
