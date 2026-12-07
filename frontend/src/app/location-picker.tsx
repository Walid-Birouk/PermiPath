"use client";

import { RefObject, useEffect, useRef, useState } from "react";

import { CommuneOption, COPY, Lang } from "./i18n";

interface LocationPickerProps {
  lang: Lang;
  value: CommuneOption | null;
  disabled: boolean;
  onChange: (commune: CommuneOption | null) => void;
  triggerRef?: RefObject<HTMLButtonElement | null>;
}

export function LocationPicker({
  lang,
  value,
  disabled,
  onChange,
  triggerRef,
}: LocationPickerProps) {
  const t = COPY[lang];
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<CommuneOption[]>([]);
  const [searching, setSearching] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    inputRef.current?.focus();
    function onClickOutside(e: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", onClickOutside);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onClickOutside);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  useEffect(() => {
    const trimmed = query.trim();
    if (!open || trimmed.length < 2) {
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      setSearching(true);
      try {
        const res = await fetch(`/api/locations?q=${encodeURIComponent(trimmed)}`, {
          signal: controller.signal,
        });
        if (res.ok) {
          const data = (await res.json()) as CommuneOption[];
          setResults(Array.isArray(data) ? data : []);
        } else {
          setResults([]);
        }
      } catch {
        if (!controller.signal.aborted) setResults([]);
      } finally {
        if (!controller.signal.aborted) setSearching(false);
      }
    }, 220);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [query, open]);

  return (
    <div ref={containerRef} className="pp-field relative flex w-full items-center">
      {value ? (
        <span
          title={t.cityHint}
          className="inline-flex w-full items-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 py-1 pr-1.5 pl-2.5 text-xs font-medium text-primary-800 dark:border-primary-900/70 dark:bg-primary-950/60 dark:text-primary-300"
        >
          <button
            ref={triggerRef}
            type="button"
            disabled={disabled}
            onClick={() => {
              setQuery("");
              setOpen((v) => !v);
            }}
            className="inline-flex items-center gap-1 focus:outline-none disabled:opacity-50"
          >
            <span className="text-[11px] font-normal text-primary-600/80 dark:text-primary-300/80">
              {t.cityLabel}
            </span>
            <span>
              {value.name} ({value.department})
            </span>
          </button>
          <button
            type="button"
            disabled={disabled}
            onClick={() => onChange(null)}
            aria-label={t.cityClear}
            className="rounded p-0.5 text-primary-500 hover:bg-primary-100 hover:text-primary-900 disabled:opacity-50 dark:hover:bg-primary-900/60 dark:hover:text-primary-100"
          >
            ✕
          </button>
        </span>
      ) : (
        <button
          ref={triggerRef}
          type="button"
          disabled={disabled}
          title={t.cityHint}
          onClick={() => {
            setQuery("");
            setOpen((v) => !v);
          }}
          className="inline-flex w-full items-center gap-1.5 rounded-lg border border-slate-300 bg-slate-50 px-2.5 py-1 text-xs text-slate-700 transition-colors hover:bg-slate-100 focus:ring-[3px] focus:ring-primary-500/25 focus:outline-none disabled:opacity-50 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-300 dark:hover:bg-zinc-800"
        >
          <span className="truncate font-medium">{t.cityPlaceholder}</span>
        </button>
      )}

      {open && (
        <div className="absolute bottom-full left-0 z-30 mb-2 w-full min-w-56 rounded-xl border border-slate-300 bg-white p-2 shadow-[0_4px_24px_rgba(15,23,42,0.06)] transition-all focus-within:ring-[3px] focus-within:ring-[#1A56DB]/25 dark:border-zinc-700 dark:bg-zinc-900">
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => {
              const next = e.target.value;
              setQuery(next);
              if (next.trim().length < 2) {
                setResults([]);
                setSearching(false);
              }
            }}
            placeholder={t.cityPlaceholder}
            aria-label={t.cityLabel}
            className="w-full rounded-lg bg-slate-50 px-2.5 py-1.5 text-xs text-slate-900 placeholder:text-slate-700 focus:outline-none dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder:text-zinc-500"
          />
          <div className="mt-1.5 max-h-48 overflow-y-auto">
            {searching && (
              <div className="flex items-center gap-2 px-2 py-1.5">
                {/* Rotating French tricolor spinner (blue → white → red) */}
                <svg
                  className="h-4 w-4 animate-spin"
                  viewBox="0 0 24 24"
                  fill="none"
                  aria-hidden="true"
                >
                  <defs>
                    <linearGradient id="fr-spinner" x1="0%" y1="0%" x2="100%" y2="100%">
                      <stop offset="0%" stopColor="#0055A4" />
                      <stop offset="50%" stopColor="#FFFFFF" />
                      <stop offset="100%" stopColor="#EF4135" />
                    </linearGradient>
                  </defs>
                  <circle
                    cx="12"
                    cy="12"
                    r="9"
                    stroke="currentColor"
                    strokeWidth="3"
                    className="text-slate-900/10 dark:text-zinc-100/10"
                  />
                  <circle
                    cx="12"
                    cy="12"
                    r="9"
                    stroke="url(#fr-spinner)"
                    strokeWidth="3"
                    strokeLinecap="round"
                    strokeDasharray="42.4 14.1"
                  />
                </svg>
                <span className="text-[11px] text-slate-700 dark:text-zinc-500">
                  {t.citySearching}
                </span>
              </div>
            )}
            {!searching && query.trim().length >= 2 && results.length === 0 && (
              <p className="px-2 py-1.5 text-[11px] text-slate-700 dark:text-zinc-400">
                {t.cityNoResults}
              </p>
            )}
            {results.map((commune) => (
              <button
                key={commune.code}
                type="button"
                onClick={() => {
                  onChange(commune);
                  setOpen(false);
                }}
                className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs text-slate-800 transition-colors hover:bg-primary-50 hover:text-primary-800 dark:text-zinc-200 dark:hover:bg-primary-950/60 dark:hover:text-primary-200"
              >
                <span className="truncate font-medium">{commune.name}</span>
                <span className="shrink-0 font-mono text-[10px] text-slate-700 dark:text-zinc-400">
                  {commune.postal_codes[0] ?? commune.department}
                </span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
