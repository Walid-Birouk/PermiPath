"use client";

type Lang = "fr" | "en";

interface LangToggleProps {
  lang: Lang;
  onChange: (lang: Lang) => void;
  className?: string;
}

/** Borderless ghost FR / EN switcher. */
export function LangToggle({ lang, onChange, className = "" }: LangToggleProps) {
  const labels: Record<Lang, string> = { fr: "FR", en: "EN" };

  return (
    <div
      role="group"
      aria-label={lang === "fr" ? "Choix de la langue" : "Language selection"}
      className={`inline-flex items-center gap-0.5 text-xs ${className}`}
    >
      {(["fr", "en"] as const).map((code, index) => (
        <span key={code} className="inline-flex items-center">
          {index === 1 && (
            <span aria-hidden="true" className="px-0.5 text-zinc-300 dark:text-zinc-600">
              |
            </span>
          )}
          <button
            type="button"
            aria-pressed={lang === code}
            aria-label={
              code === "fr" ? "Français" : "English"
            }
            onClick={() => onChange(code)}
            className={
              lang === code
                ? "rounded-full bg-black/[0.045] px-2 py-1 font-semibold text-foreground dark:bg-white/[0.08]"
                : "rounded-full px-2 py-1 text-zinc-400 transition-colors hover:text-zinc-700 dark:text-zinc-500 dark:hover:text-zinc-300"
            }
          >
            {labels[code]}
          </button>
        </span>
      ))}
    </div>
  );
}
