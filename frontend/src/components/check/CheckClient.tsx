"use client";

import Link from "next/link";
import { useState } from "react";

import {
  toCheckRequest,
  type CheckFormValues,
  type EligibilityResponse,
  type Lang,
} from "../../lib/eligibility";
import { BrandMark } from "../brand-mark";
import { LangToggle } from "../lang-toggle";
import { ModeSwitcher } from "../mode-switcher";
import { SourcesPill } from "../sources-pill";
import { ThemeToggle } from "../../app/theme-toggle";
import { CHECK_COPY } from "./check-i18n";
import { CheckForm } from "./CheckForm";
import { ResultView } from "./ResultView";

/**
 * The /check Hiring Pre-Check shell: focused header (FR/EN toggle, subtle back-link to
 * the PermiPath home) + the structured form + the compliance brief.
 *
 * Zero persistence (AGENTS.md, rule 5): the offer details, the result and even the
 * chosen language live in React state only — no localStorage, sessionStorage or cookies.
 * No form input is ever logged or sent anywhere except the one proxied check request.
 */
export function CheckClient() {
  const [lang, setLang] = useState<Lang>("fr");
  const [response, setResponse] = useState<EligibilityResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [formKey, setFormKey] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const copy = CHECK_COPY[lang];

  async function handleSubmit(values: CheckFormValues) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(toCheckRequest(values, lang)),
      });
      if (res.status === 500) {
        setError(copy.errors.notConfigured);
        return;
      }
      if (res.status === 429) {
        setError(copy.errors.rateLimited);
        return;
      }
      if (res.status === 503) {
        setError(copy.errors.upstreamUnavailable);
        return;
      }
      if (res.status === 422) {
        setError(copy.errors.generic);
        return;
      }
      if (!res.ok) {
        setError(copy.errors.unreachable);
        return;
      }
      const data = (await res.json()) as EligibilityResponse;
      setResponse(data);
    } catch {
      setError(copy.errors.unreachable);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-dvh flex-col bg-background text-foreground">
      {/* Google-style top app bar: a strict 3-slot grid (left | center | right) so
          nothing ever overlaps. On mobile the left slot collapses to a back icon +
          brand mark (no text), the center keeps only the compact segmented control,
          and the right slot holds the language/theme controls with shrink-0. */}
      <header className="sticky top-0 z-20 grid h-14 grid-cols-[minmax(0,1fr)_auto_minmax(auto,1fr)] items-center gap-1 border-b border-black/[0.05] bg-background/85 px-3 backdrop-blur-md sm:gap-3 sm:px-6 dark:border-white/[0.06]">
        {/* Left slot: back navigation + brand */}
        <div className="flex min-w-0 items-center gap-1.5 justify-self-start">
          <Link
            href="/"
            aria-label={copy.backToPermiPath}
            title={copy.backToPermiPath}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-[#5F6368] transition-colors hover:bg-black/[0.04] hover:text-[#1F1F1F] sm:h-9 sm:w-auto sm:gap-1.5 sm:px-2 sm:py-1.5 sm:text-xs sm:font-medium dark:text-zinc-400 dark:hover:bg-zinc-900 dark:hover:text-zinc-100"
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
              <path d="m15 18-6-6 6-6" />
            </svg>
            <span className="hidden sm:inline">{copy.backToPermiPath}</span>
          </Link>
          <span className="hidden h-5 w-px shrink-0 bg-black/[0.08] lg:block dark:bg-zinc-700" aria-hidden="true" />
          <Link href="/check" className="hidden min-w-0 items-center gap-2 no-underline lg:flex">
            <BrandMark size={20} />
            <span className="truncate text-sm font-semibold tracking-tight text-[#1F1F1F] dark:text-zinc-100">
              {copy.headerTitle}
            </span>
          </Link>
        </div>

        {/* Center slot: mode switcher, always exactly centered */}
        <div className="min-w-0 justify-self-center">
          <ModeSwitcher lang={lang} />
        </div>

        {/* Right slot: language + theme, never shrinking */}
        <div className="flex shrink-0 items-center gap-1 justify-self-end">
          <LangToggle lang={lang} onChange={setLang} />
          <ThemeToggle />
        </div>
      </header>

      {/* Wider canvas for the 2-column compliance brief; the form itself stays
          in a focused column so inputs never stretch too wide. */}
      <main className="mx-auto flex w-full max-w-4xl flex-1 flex-col gap-10 px-4 py-12 sm:px-6 sm:py-16">
        {!response && (
          <div className="mx-auto flex w-full max-w-2xl flex-col gap-3 text-center">
            <h1 className="text-2xl font-medium tracking-[-0.02em] text-[#1F1F1F] sm:text-[28px] dark:text-zinc-50">
              {copy.heroTitle}
            </h1>
            <p className="text-sm leading-relaxed text-[#5F6368] dark:text-zinc-400">
              {copy.tagline}
            </p>
          </div>
        )}

        {error && (
          <p
            role="alert"
            className="mx-auto w-full max-w-2xl rounded-xl border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300"
          >
            {error}
          </p>
        )}

        {response ? (
          <ResultView
            response={response}
            lang={lang}
            onReset={() => {
              setResponse(null);
              setError(null);
              setFormKey((k) => k + 1);
            }}
          />
        ) : (
          <div className="mx-auto flex w-full max-w-3xl flex-col items-center gap-6">
            <div className="w-full">
              <CheckForm key={formKey} lang={lang} copy={copy} disabled={busy} onSubmit={handleSubmit} />
            </div>
            {/* Static trust strip of the 5 public data sources, below the form */}
            <SourcesPill lang={lang} />
          </div>
        )}
      </main>

      <footer className="px-4 py-4 text-center text-xs text-[#5F6368] dark:text-zinc-500">
        {copy.licenceFooter}
      </footer>
    </div>
  );
}
