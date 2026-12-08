"use client";

import { useEffect, useId, useRef, useState } from "react";

export interface SelectOption {
  value: string;
  label: string;
}

interface SelectProps {
  value: string;
  options: readonly SelectOption[];
  /** Accessible name for the trigger (also labels the floating listbox). */
  ariaLabel: string;
  disabled?: boolean;
  invalid?: boolean;
  /** `md` (default): the /check form field (h-11, text-sm, rounded-xl). `sm`: compact
   * inline field (text-xs, py-2, rounded-lg) for sidebars and composer bars. */
  size?: "md" | "sm";
  /** Extra classes for the root wrapper (width/positioning), e.g. `w-fit mr-auto`. */
  className?: string;
  onChange: (value: string) => void;
}

/**
 * Reusable custom select — a styled trigger (same height, `rounded-xl` radius,
 * border and focus ring as the other form fields) opening a floating listbox
 * instead of the OS dropdown, so light/dark theming and long, wrapping option
 * labels render identically everywhere.
 *
 * Keyboard: ArrowUp/ArrowDown move the active option, Enter/Space opens then
 * commits, Escape closes, Home/End jump. The trigger keeps focus and points at
 * the active option via `aria-activedescendant` (WAI-ARIA combobox pattern).
 */
export function Select({
  value,
  options,
  ariaLabel,
  disabled = false,
  invalid = false,
  size = "md",
  className = "",
  onChange,
}: SelectProps) {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const listboxId = useId();

  const selectedLabel = options.find((o) => o.value === value)?.label ?? "";

  // Close on outside click while the menu is open (Escape is handled on the
  // trigger, which keeps focus).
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
    setOpen(true);
    const idx = options.findIndex((o) => o.value === value);
    setActiveIndex(idx >= 0 ? idx : 0);
  }

  function commit(index: number) {
    const option = options[index];
    if (option) onChange(option.value);
    setOpen(false);
  }

  function onKeyDown(event: React.KeyboardEvent) {
    if (disabled) return;
    switch (event.key) {
      case "ArrowDown":
      case "ArrowUp": {
        event.preventDefault();
        if (!open) {
          openMenu();
        } else {
          const delta = event.key === "ArrowDown" ? 1 : -1;
          setActiveIndex((prev) => (prev + delta + options.length) % Math.max(options.length, 1));
        }
        break;
      }
      case "Enter":
      case " ":
        event.preventDefault();
        if (open) {
          commit(activeIndex);
        } else {
          openMenu();
        }
        break;
      case "Escape":
        if (open) {
          event.preventDefault();
          setOpen(false);
        }
        break;
      case "Home":
        if (open) {
          event.preventDefault();
          setActiveIndex(0);
        }
        break;
      case "End":
        if (open) {
          event.preventDefault();
          setActiveIndex(Math.max(options.length - 1, 0));
        }
        break;
    }
  }

  return (
    <div ref={rootRef} className={`relative ${className}`}>
      <button
        type="button"
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listboxId : undefined}
        aria-activedescendant={open ? `${listboxId}-opt-${activeIndex}` : undefined}
        aria-label={ariaLabel}
        disabled={disabled}
        onClick={() => (open ? setOpen(false) : openMenu())}
        onKeyDown={onKeyDown}
        className={`${
          size === "sm"
            ? "flex w-full items-center justify-between gap-2 rounded-lg border bg-white px-2.5 py-2 text-left text-xs font-medium text-[#1F1F1F] transition-colors focus:border-[#1A56DB] focus:ring-[3px] focus:ring-[#1A56DB]/25 focus:outline-none disabled:cursor-not-allowed disabled:opacity-60 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-200"
            : "pp-field flex h-11 w-full items-center justify-between gap-2 rounded-xl border bg-white px-3 text-left text-sm text-[#1F1F1F] transition-colors focus:border-[#1A56DB] focus:ring-[3px] focus:ring-[#1A56DB]/25 focus:outline-none disabled:cursor-not-allowed disabled:opacity-60 dark:bg-zinc-950 dark:text-zinc-100"
        } ${
          invalid
            ? "border-red-500/70"
            : open
              ? "border-[#1A56DB] ring-[3px] ring-[#1A56DB]/25"
              : "border-black/10 dark:border-white/10"
        }`}
      >
        <span className="truncate">{selectedLabel}</span>
        <svg
          xmlns="http://www.w3.org/2000/svg"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          className={`shrink-0 text-[#5F6368] transition-transform duration-200 dark:text-zinc-400 ${
            size === "sm" ? "h-3.5 w-3.5" : "h-4 w-4"
          } ${open ? "rotate-180" : ""}`}
          aria-hidden="true"
        >
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>

      {open && (
        <ul
          id={listboxId}
          role="listbox"
          aria-label={ariaLabel}
          className="absolute z-30 mt-1.5 max-h-60 w-full overflow-y-auto rounded-xl border border-black/[0.08] bg-white p-1 shadow-lg dark:border-zinc-700 dark:bg-zinc-900"
        >
          {options.map((option, index) => {
            const isSelected = option.value === value;
            const isActive = index === activeIndex;
            return (
              <li key={option.value}>
                <button
                  type="button"
                  id={`${listboxId}-opt-${index}`}
                  role="option"
                  aria-selected={isSelected}
                  onMouseEnter={() => setActiveIndex(index)}
                  onClick={() => commit(index)}
                  className={`flex w-full items-start justify-between gap-2 rounded-lg px-2.5 text-left transition-colors ${
                    size === "sm" ? "py-1.5 text-xs" : "py-2 text-sm"
                  } ${
                    isActive
                      ? "bg-[#E8F0FE] text-[#174EA6] dark:bg-[#1A56DB]/20 dark:text-[#8AB4F8]"
                      : "text-[#1F1F1F] dark:text-zinc-200"
                  }`}
                >
                  <span className="min-w-0 flex-1 whitespace-normal">{option.label}</span>
                  {isSelected && (
                    <svg
                      xmlns="http://www.w3.org/2000/svg"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2.2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      className="mt-0.5 h-3.5 w-3.5 shrink-0"
                      aria-hidden="true"
                    >
                      <path d="M20 6 9 17l-5-5" />
                    </svg>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
