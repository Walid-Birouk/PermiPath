"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";

import { COPY, Lang, MODEL_IDS, ModelId } from "../app/i18n";

interface ModelSwitcherProps {
  lang: Lang;
  model: ModelId;
  onModelChange: (model: ModelId) => void;
  disabled?: boolean;
  /** Mobile header: also renders the "PermiPath" wordmark next to the model name. */
  showBrand?: boolean;
  /** Popover edge alignment: "right" for a trigger on the right side of a top
   *  header (prevents the popover overflowing the viewport's right edge),
   *  "left" inside the left slide-in drawer. Always opens downward — never
   *  upward from a top header, where it would clip off the viewport. */
  align?: "left" | "right";
}

function ChevronDownIcon() {
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 16 16"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className="shrink-0"
    >
      <path
        d="M4 6l4 4 4-4"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function CheckIcon() {
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 16 16"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className="shrink-0 text-foreground"
    >
      <path
        d="M3.5 8.5l3 3 6-6.5"
        stroke="currentColor"
        strokeWidth="1.75"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function InfoCircleIcon() {
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 16 16"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className="shrink-0 text-zinc-500 dark:text-zinc-400"
    >
      <circle cx="8" cy="8" r="6.5" stroke="currentColor" strokeWidth="1.25" />
      <path
        d="M8 7.5v3.5"
        stroke="currentColor"
        strokeWidth="1.25"
        strokeLinecap="round"
      />
      <circle cx="8" cy="5" r="0.75" fill="currentColor" />
    </svg>
  );
}

function ArrowUpRightIcon() {
  return (
    <svg
      width="12"
      height="12"
      viewBox="0 0 16 16"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className="shrink-0 text-zinc-400 dark:text-zinc-500"
    >
      <path
        d="M5 11L11 5M11 5H6.5M11 5v4.5"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** Minimalist region pill: uppercase EU/CN tag showing where the model is hosted. */
function RegionPill({ region }: { region: "EU" | "CN" }) {
  return (
    <span className="inline-flex shrink-0 items-center rounded-full border border-black/[0.08] px-1.5 py-px text-[10px] font-medium uppercase tracking-wide text-zinc-500 dark:border-white/[0.12] dark:text-zinc-400">
      {region}
    </span>
  );
}

/**
 * Compact model picker for the header: a borderless ghost trigger opening a
 * downward popover listbox, plus a "Why these models?" footer linking to the
 * /metrics benchmark (D-035). Keyboard: ArrowUp/ArrowDown move the active
 * option, Enter/Space open then commit, Escape closes and refocuses the
 * trigger; the trigger keeps focus and points at the active option via
 * `aria-activedescendant`.
 */
export function ModelSwitcher({
  lang,
  model,
  onModelChange,
  disabled = false,
  showBrand = false,
  align = "left",
}: ModelSwitcherProps) {
  const t = COPY[lang];
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const listboxId = useId();

  const optionId = (index: number) => `${listboxId}-opt-${index}`;

  // Close on outside pointerdown while the popover is open (Escape is handled
  // on the trigger, which keeps focus).
  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: PointerEvent) {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    }
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, [open]);

  function openMenu() {
    if (disabled) return;
    const idx = MODEL_IDS.findIndex((id) => id === model);
    setActiveIndex(idx >= 0 ? idx : 0);
    setOpen(true);
  }

  function commit(index: number) {
    const id = MODEL_IDS[index];
    if (id) onModelChange(id);
    setOpen(false);
    triggerRef.current?.focus();
  }

  function onKeyDown(event: React.KeyboardEvent) {
    if (disabled) return;
    switch (event.key) {
      case "ArrowDown":
        event.preventDefault();
        if (!open) openMenu();
        else setActiveIndex((i) => (i + 1) % MODEL_IDS.length);
        break;
      case "ArrowUp":
        event.preventDefault();
        if (!open) openMenu();
        else setActiveIndex((i) => (i - 1 + MODEL_IDS.length) % MODEL_IDS.length);
        break;
      case "Enter":
      case " ":
        event.preventDefault();
        if (!open) openMenu();
        else commit(activeIndex);
        break;
      case "Escape":
        if (open) {
          event.preventDefault();
          setOpen(false);
          triggerRef.current?.focus();
        }
        break;
    }
  }

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={triggerRef}
        type="button"
        onClick={() => (open ? setOpen(false) : openMenu())}
        onKeyDown={onKeyDown}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={t.modelLabel}
        disabled={disabled}
        className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-1.5 text-sm transition-colors hover:bg-black/[0.045] disabled:opacity-60 dark:hover:bg-white/[0.07]"
      >
        {showBrand ? (
          <>
            <span className="font-medium tracking-[-0.01em] text-foreground">
              PermiPath
            </span>
            <span className="inline-flex items-center gap-1.5 text-zinc-500 dark:text-zinc-400">
              {t.modelShortOptions[model]}
              <RegionPill region={t.modelRegions[model]} />
            </span>
          </>
        ) : (
          <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
            {t.modelShortOptions[model]}
            <RegionPill region={t.modelRegions[model]} />
          </span>
        )}
        <ChevronDownIcon />
      </button>

      {open ? (
        <div
          className={`absolute top-full z-50 mt-2 w-72 max-w-[calc(100vw-2rem)] rounded-2xl border border-black/[0.08] bg-white/95 p-1.5 shadow-[0_12px_36px_rgba(15,23,42,0.12)] backdrop-blur-xl dark:border-white/[0.1] dark:bg-zinc-900/95 ${align === "right" ? "right-0" : "left-0"}`}
        >
          <div role="listbox" id={listboxId} aria-label={t.modelLabel} aria-activedescendant={optionId(activeIndex)}>
            {MODEL_IDS.map((id, index) => {
              const active = index === activeIndex;
              const selected = id === model;
              return (
                <button
                  key={id}
                  id={optionId(index)}
                  type="button"
                  role="option"
                  aria-selected={selected}
                  onClick={() => commit(index)}
                  onMouseEnter={() => setActiveIndex(index)}
                  className={[
                    "flex w-full items-start gap-2.5 rounded-xl px-2.5 py-2 text-left transition-colors",
                    active
                      ? "bg-black/[0.045] dark:bg-white/[0.07]"
                      : "hover:bg-black/[0.045] dark:hover:bg-white/[0.07]",
                  ].join(" ")}
                >
                  <span className="flex-1">
                    <span className="flex items-center gap-1.5">
                      <span className="text-sm font-medium text-foreground">
                        {t.modelShortOptions[id]}
                      </span>
                      <RegionPill region={t.modelRegions[id]} />
                    </span>
                    <span className="mt-0.5 block text-xs text-zinc-500 dark:text-zinc-400">
                      {t.modelDescriptions[id]}
                    </span>
                  </span>
                  {selected ? <CheckIcon /> : <span className="w-3.5" />}
                </button>
              );
            })}
          </div>
          <div className="my-1 border-t border-black/[0.06] dark:border-white/[0.08]" />
          <Link
            href="/metrics#model-benchmark"
            title={t.modelWhyTitle}
            onClick={() => setOpen(false)}
            className="flex items-center gap-1.5 rounded-xl px-2.5 py-2 text-xs text-zinc-500 transition-colors hover:bg-black/[0.045] hover:text-foreground dark:text-zinc-400 dark:hover:bg-white/[0.07] dark:hover:text-foreground"
          >
            <InfoCircleIcon />
            <span className="flex-1">{t.modelWhyLabel}</span>
            <ArrowUpRightIcon />
          </Link>
        </div>
      ) : null}
    </div>
  );
}
