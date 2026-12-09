"use client";

import { useId, useMemo, useRef, useState } from "react";

import {
  NATIONALITIES,
  nationalityLabel,
  type Lang,
  type NationalityOption,
} from "../../lib/eligibility";
import type { CheckCopy } from "./check-i18n";

interface NationalitySelectProps {
  lang: Lang;
  copy: CheckCopy;
  value: string;
  invalid: boolean;
  onChange: (code: string) => void;
}

function normalize(text: string): string {
  return text
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "");
}

/**
 * Searchable ISO-2 nationality picker: the three bilateral-treaty states and the
 * EU/EEA/Swiss codes carry a badge so the treaty regimes are visibly supported.
 */
export function NationalitySelect({ lang, copy, value, invalid, onChange }: NationalitySelectProps) {
  const listboxId = useId();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const selected = value ? nationalityLabel(value, lang) : null;

  const options = useMemo(() => {
    const q = normalize(query.trim());
    if (!q) return NATIONALITIES;
    return NATIONALITIES.filter(
      (n: NationalityOption) =>
        normalize(n.fr).includes(q) || normalize(n.en).includes(q) || n.code.toLowerCase() === q,
    );
  }, [query]);

  function commit(option: NationalityOption) {
    onChange(option.code);
    setOpen(false);
    setQuery("");
  }

  function onKeyDown(event: React.KeyboardEvent) {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!open) {
        setOpen(true);
        return;
      }
      setActiveIndex((prev) => {
        const next = event.key === "ArrowDown" ? prev + 1 : prev - 1;
        return (next + options.length) % Math.max(options.length, 1);
      });
    } else if (event.key === "Enter") {
      if (open) {
        event.preventDefault();
        const option = options[activeIndex];
        if (option) commit(option);
      }
    } else if (event.key === "Escape") {
      setOpen(false);
    }
  }

  return (
    <div ref={rootRef} className="relative">
      <div
        className={`pp-field flex h-11 items-center gap-2 rounded-xl border bg-white pl-3 pr-3 focus-within:border-[#1A56DB] focus-within:ring-[3px] focus-within:ring-[#1A56DB]/25 focus-within:outline-none dark:bg-zinc-950 ${
          invalid
            ? "border-red-500/70"
            : "border-black/[0.08] dark:border-white/10"
        }`}
      >
        <input
          ref={inputRef}
          role="combobox"
          aria-expanded={open}
          aria-controls={listboxId}
          aria-autocomplete="list"
          value={open ? query : (selected ?? "")}
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
            setActiveIndex(0);
          }}
          onFocus={() => {
            setOpen(true);
            setQuery("");
          }}
          onKeyDown={onKeyDown}
          onBlur={() => {
            // Let a click on an option commit before the blur closes the list.
            window.setTimeout(() => setOpen(false), 120);
          }}
          placeholder={copy.fields.nationalityPlaceholder}
          className="w-full bg-transparent text-sm text-[#1F1F1F] placeholder:text-[#5F6368] focus:outline-none dark:text-zinc-100 dark:placeholder:text-zinc-500"
        />
        {value && !open && (
          <span className="shrink-0 rounded-full bg-black/[0.05] px-2 py-0.5 font-mono text-[11px] font-semibold text-[#5F6368] dark:bg-zinc-800 dark:text-zinc-400">
            {value}
          </span>
        )}
      </div>

      {open && (
        <ul
          id={listboxId}
          role="listbox"
          className="absolute z-30 mt-2 max-h-64 w-full overflow-y-auto rounded-2xl border border-black/[0.08] bg-white py-1.5 shadow-lg dark:border-zinc-700 dark:bg-zinc-900"
        >
          {options.length === 0 && (
            <li className="px-3 py-2 text-xs text-[#5F6368] dark:text-zinc-500">
              {copy.fields.nationalityNoResults}
            </li>
          )}
          {options.map((n, i) => {
            const isSelected = n.code === value;
            return (
              <li key={n.code}>
                <button
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  onMouseEnter={() => setActiveIndex(i)}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => commit(n)}
                  className={`flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-sm ${
                    i === activeIndex
                      ? "bg-[#E8F0FE] text-[#174EA6] dark:bg-[#1A56DB]/20 dark:text-[#8AB4F8]"
                      : "text-[#1F1F1F] dark:text-zinc-200"
                  }`}
                >
                  <span className="flex items-center gap-2">
                    <span className="font-mono text-[11px] text-[#5F6368] dark:text-zinc-500">
                      {n.code}
                    </span>
                    <span>{lang === "fr" ? n.fr : n.en}</span>
                  </span>
                  <span className="flex shrink-0 items-center gap-1">
                    {n.treaty && (
                      <span className="rounded-full bg-emerald-100 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300">
                        {copy.fields.treatyBadge}
                      </span>
                    )}
                    {n.eu && (
                      <span className="rounded-full bg-[#E8F0FE] px-1.5 py-0.5 text-[10px] font-semibold text-[#174EA6] dark:bg-[#1A56DB]/20 dark:text-[#8AB4F8]">
                        {copy.fields.euBadge}
                      </span>
                    )}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
