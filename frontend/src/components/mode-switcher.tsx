"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

type Lang = "fr" | "en";

/** The /check label is the only one that differs per language or screen width. */
const CHECK_LABEL: Record<Lang, { full: string; short: string }> = {
  fr: { full: "Pré-vérif. d'embauche", short: "Pré-vérif." },
  en: { full: "Hiring Pre-Check", short: "Pre-Check" },
};

/**
 * Material 3 connected pill switching between the app's two modes:
 * Assistant (`/`) and Hiring Pre-Check (`/check`). Rendered in the top header
 * bar of both routes; the active route gets the tonal state (no drop shadow).
 */
export function ModeSwitcher({ lang }: { lang: Lang }) {
  const pathname = usePathname();
  const onCheck = pathname?.startsWith("/check") ?? false;
  const check = CHECK_LABEL[lang];

  const activeClass =
    "rounded-full bg-[#E8F0FE] text-[#1A56DB] font-medium dark:bg-[#1A56DB]/20 dark:text-blue-300";
  const inactiveClass =
    "text-[#5F6368] hover:text-[#1F1F1F] dark:text-zinc-400 dark:hover:text-zinc-100";

  return (
    <nav
      aria-label={lang === "fr" ? "Choix du mode" : "Mode selection"}
      className="inline-flex shrink-0 items-center rounded-full border border-black/[0.08] bg-[#F1F3F4]/80 p-0.5 dark:border-zinc-800 dark:bg-zinc-900"
    >
      <Link
        href="/"
        aria-current={onCheck ? undefined : "page"}
        className={`whitespace-nowrap rounded-full px-3 py-1 text-xs transition-colors ${
          onCheck ? inactiveClass : activeClass
        }`}
      >
        Assistant
      </Link>
      <Link
        href="/check"
        aria-current={onCheck ? "page" : undefined}
        className={`whitespace-nowrap rounded-full px-3 py-1 text-xs transition-colors ${
          onCheck ? activeClass : inactiveClass
        }`}
      >
        {/* Full label on normal screens; a short one keeps the pill on one
            line on the narrowest phones. */}
        <span className="hidden sm:inline">{check.full}</span>
        <span className="sm:hidden">{check.short}</span>
      </Link>
    </nav>
  );
}
