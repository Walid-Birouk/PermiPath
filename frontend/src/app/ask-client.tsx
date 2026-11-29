"use client";

import { FormEvent, KeyboardEvent, useState } from "react";

import {
  AskResponse,
  COPY,
  formatRetryAfter,
  JourneyStage,
  Lang,
  Nationality,
} from "./i18n";

const STAGES: JourneyStage[] = [
  "arriving",
  "renewing",
  "working",
  "finishing",
  "job_offer",
  "settling",
];

const NATIONALITIES: Nationality[] = ["unknown", "other", "algerian"];

export function AskClient() {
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

  return (
    <div className="flex flex-col gap-8">
      <header className="flex flex-col gap-3 border-b border-zinc-200 pb-6 dark:border-zinc-800">
        <div className="flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <h1 className="text-2xl font-semibold tracking-tight text-zinc-950 dark:text-zinc-50">
              PermiPath
            </h1>
            <span className="rounded-full border border-zinc-300 px-2.5 py-0.5 text-xs font-medium text-zinc-600 dark:border-zinc-700 dark:text-zinc-400">
              Beta
            </span>
          </div>
          <div
            role="group"
            aria-label="Language"
            className="inline-flex rounded-lg border border-zinc-200 bg-zinc-50 p-0.5 dark:border-zinc-800 dark:bg-zinc-900"
          >
            {(["fr", "en"] as const).map((code) => (
              <button
                key={code}
                type="button"
                onClick={() => setLang(code)}
                aria-pressed={lang === code}
                className={`rounded-md px-3 py-1 text-xs font-medium uppercase transition-colors ${
                  lang === code
                    ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-950"
                    : "text-zinc-600 hover:text-zinc-950 dark:text-zinc-400 dark:hover:text-zinc-100"
                }`}
              >
                {code}
              </button>
            ))}
          </div>
        </div>
        <p className="text-sm leading-relaxed text-zinc-700 dark:text-zinc-300">{t.tagline}</p>
        <p className="text-xs text-zinc-500 dark:text-zinc-400">{t.privacyNote}</p>
      </header>

      <form onSubmit={handleSubmit} className="flex flex-col gap-4">
        <div className="flex flex-col gap-1.5">
          <div className="flex items-baseline justify-between">
            <label
              htmlFor="question"
              className="text-sm font-medium text-zinc-900 dark:text-zinc-100"
            >
              {t.questionLabel}
            </label>
            <span
              className={`font-mono text-xs ${
                trimmedLength > 1000 ? "text-red-600 dark:text-red-400" : "text-zinc-400"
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
            className="w-full resize-y rounded-xl border border-zinc-300 bg-white px-4 py-3 text-sm text-zinc-950 placeholder:text-zinc-400 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20 disabled:opacity-60 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-50 dark:placeholder:text-zinc-500"
          />
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="flex flex-col gap-1">
            <label
              htmlFor="nationality"
              className="text-xs font-medium text-zinc-700 dark:text-zinc-300"
            >
              {t.nationalityLabel}
            </label>
            <select
              id="nationality"
              value={nationality}
              onChange={(e) => setNationality(e.target.value as Nationality)}
              disabled={loading}
              className="rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
            >
              {NATIONALITIES.map((nat) => (
                <option key={nat} value={nat}>
                  {t.nationalityOptions[nat]}
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-col gap-1">
            <label
              htmlFor="stage"
              className="text-xs font-medium text-zinc-700 dark:text-zinc-300"
            >
              {t.stageLabel}
            </label>
            <select
              id="stage"
              value={stage}
              onChange={(e) => setStage(e.target.value as JourneyStage | "")}
              disabled={loading}
              className="rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
            >
              <option value="">{t.stageAny}</option>
              {STAGES.map((stg) => (
                <option key={stg} value={stg}>
                  {t.stages[stg]}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="flex items-center justify-between gap-4">
          <button
            type="submit"
            disabled={loading || trimmedLength < 5}
            className="inline-flex items-center justify-center rounded-lg bg-blue-700 px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-blue-800 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-blue-600 dark:hover:bg-blue-500"
          >
            {loading ? t.askingButton : t.askButton}
          </button>
          <span className="hidden text-xs text-zinc-400 sm:inline">Ctrl + Enter</span>
        </div>
      </form>

      {!result && !loading && (
        <section className="flex flex-col gap-2.5">
          <h2 className="text-xs font-medium uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
            {t.examplesLabel}
          </h2>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {t.examples.map((ex) => (
              <button
                key={ex.question}
                type="button"
                onClick={() => pickExample(ex)}
                className="rounded-lg border border-zinc-200 bg-zinc-50/70 px-3.5 py-2.5 text-left text-xs leading-relaxed text-zinc-700 transition-colors hover:border-blue-300 hover:bg-blue-50/50 hover:text-zinc-950 dark:border-zinc-800 dark:bg-zinc-900/50 dark:text-zinc-300 dark:hover:border-blue-800 dark:hover:bg-blue-950/30 dark:hover:text-zinc-50"
              >
                {ex.question}
              </button>
            ))}
          </div>
        </section>
      )}

      {loading && (
        <div
          role="status"
          className="flex flex-col gap-3 rounded-xl border border-zinc-200 bg-zinc-50 p-5 dark:border-zinc-800 dark:bg-zinc-900/60"
        >
          <p className="text-sm font-medium text-zinc-700 dark:text-zinc-300">
            {t.loadingMessage}
          </p>
          <div className="h-3 w-5/6 animate-pulse rounded bg-zinc-200 dark:bg-zinc-800" />
          <div className="h-3 w-4/6 animate-pulse rounded bg-zinc-200 dark:bg-zinc-800" />
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="flex flex-col gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-900 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-200"
        >
          <p>{error}</p>
          <div>
            <button
              type="button"
              onClick={() => void submitQuestion(question, nationality, stage, lang)}
              className="rounded-md border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-800 hover:bg-red-100 dark:border-red-800 dark:bg-red-950 dark:text-red-200"
            >
              {t.errors.retryButton}
            </button>
          </div>
        </div>
      )}

      {result && !loading && (
        <article className="flex flex-col gap-6">
          <div
            className={`flex flex-col gap-4 rounded-xl border p-5 ${
              result.kind === "handoff"
                ? "border-amber-300 bg-amber-50/70 dark:border-amber-800 dark:bg-amber-950/30"
                : result.kind === "answer"
                  ? "border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-950"
                  : "border-zinc-200 bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-900/60"
            }`}
          >
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${
                  result.kind === "answer"
                    ? "bg-blue-100 text-blue-900 dark:bg-blue-950 dark:text-blue-200"
                    : result.kind === "handoff"
                      ? "bg-amber-200 text-amber-950 dark:bg-amber-900 dark:text-amber-100"
                      : "bg-zinc-200 text-zinc-800 dark:bg-zinc-800 dark:text-zinc-200"
                }`}
              >
                {COPY[result.lang].kindLabels[result.kind]}
              </span>
              {result.governing === "agreement" && (
                <span className="rounded-full bg-emerald-100 px-2.5 py-0.5 text-xs font-medium text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200">
                  {COPY[result.lang].governingAgreement}
                </span>
              )}
            </div>

            <div className="flex flex-col gap-2.5 text-sm leading-relaxed text-zinc-900 dark:text-zinc-100">
              {result.sentences.map((sentence, idx) => (
                <p key={idx}>
                  {sentence.text}
                  {sentence.sources.length > 0 && (
                    <span className="ml-1 inline-flex flex-wrap gap-1 align-baseline">
                      {sentence.sources.map((n) => (
                        <button
                          key={n}
                          type="button"
                          onClick={() => selectSource(n)}
                          className="rounded bg-blue-50 px-1.5 py-0.5 font-mono text-[11px] font-medium text-blue-800 hover:bg-blue-100 dark:bg-blue-950/70 dark:text-blue-300 dark:hover:bg-blue-900"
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
              <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
                {COPY[result.lang].sourcesHeading}
              </h2>
              <ol className="flex flex-col gap-2.5">
                {result.sources.map((src) => (
                  <li
                    key={src.n}
                    id={`source-${src.n}`}
                    className={`rounded-lg border p-3.5 text-xs transition-colors ${
                      highlightedSource === src.n
                        ? "border-blue-500 bg-blue-50/50 dark:border-blue-500 dark:bg-blue-950/30"
                        : "border-zinc-200 bg-zinc-50/50 dark:border-zinc-800 dark:bg-zinc-900/40"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="flex items-start gap-2.5">
                        <span className="mt-0.5 rounded bg-zinc-200 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-zinc-800 dark:bg-zinc-800 dark:text-zinc-200">
                          {src.n}
                        </span>
                        <div className="flex flex-col gap-1">
                          <a
                            href={src.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="font-medium text-blue-700 underline-offset-2 hover:underline dark:text-blue-400"
                          >
                            {src.title}
                          </a>
                          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-zinc-500 dark:text-zinc-400">
                            <span>
                              {COPY[result.lang].sourceTypes[src.source_type] ?? src.source_type}
                            </span>
                            {src.authority === "secondary" && (
                              <span className="rounded bg-amber-100 px-1.5 py-0.5 text-amber-900 dark:bg-amber-950 dark:text-amber-200">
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
                        </div>
                      </div>
                    </div>
                  </li>
                ))}
              </ol>
            </section>
          )}

          {result.notices.length > 0 && (
            <aside className="flex flex-col gap-2 rounded-xl border border-zinc-200 bg-zinc-50 p-4 text-xs leading-relaxed text-zinc-600 dark:border-zinc-800 dark:bg-zinc-900/50 dark:text-zinc-400">
              <h2 className="font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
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

      <footer className="border-t border-zinc-200 pt-4 text-xs text-zinc-500 dark:border-zinc-800 dark:text-zinc-400">
        {t.licenceFooter}
      </footer>
    </div>
  );
}
