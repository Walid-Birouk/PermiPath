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
 * Borderless segmented switch between the app's two modes: Assistant (`/`)
 * and Hiring Pre-Check (`/check`). Rendered in the top header bar of both
 * routes (`inline` variant) and as a full-width bar in the mobile drawer
 * (`drawer` variant); the active route gets the clean tonal state.
 */
export function ModeSwitcher({
  lang,
  variant = "inline",
}: {
  lang: Lang;
  variant?: "inline" | "drawer";
}) {
  const pathname = usePathname();
  const onCheck = pathname?.startsWith("/check") ?? false;
  const check = CHECK_LABEL[lang];

  const activeClass =
    "bg-white text-foreground shadow-[0_1px_2px_rgba(0,0,0,0.06)] dark:bg-zinc-800";
  const inactiveClass =
    "text-zinc-500 hover:text-foreground dark:text-zinc-400 dark:hover:text-zinc-100";

  const itemBase = variant === "drawer"
    ? "flex flex-1 items-center justify-center rounded-full px-3 py-1.5 text-sm transition-colors"
    : "whitespace-nowrap rounded-full px-3 py-1 text-xs transition-colors";

  return (
    <nav
      aria-label={lang === "fr" ? "Choix du mode" : "Mode selection"}
      className={
        variant === "drawer"
          ? "grid w-full grid-cols-2 gap-0.5 rounded-full bg-black/[0.035] p-0.5 dark:bg-white/[0.06]"
          : "inline-flex shrink-0 items-center rounded-full bg-black/[0.035] p-0.5 dark:bg-white/[0.06]"
      }
    >
      <Link
        href="/"
        aria-current={onCheck ? undefined : "page"}
        className={`${itemBase} ${onCheck ? inactiveClass : activeClass}`}
      >
        Assistant
      </Link>
      <Link
        href="/check"
        aria-current={onCheck ? "page" : undefined}
        className={`${itemBase} ${onCheck ? activeClass : inactiveClass}`}
      >
        {variant === "drawer" ? (
          /* Drawer: full label, no truncation. */
          check.full
        ) : (
          <>
            {/* Full label on normal screens; a short one keeps the pill on
                one line on the narrowest phones. */}
            <span className="hidden sm:inline">{check.full}</span>
            <span className="sm:hidden">{check.short}</span>
          </>
        )}
      </Link>
    </nav>
  );
}
