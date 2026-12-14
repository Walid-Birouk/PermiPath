"use client";

import { useId, useState } from "react";
import Image from "next/image";

import { ChevronDownIcon } from "./icons";

type Lang = "fr" | "en";

/**
 * The 5 public data sources queried by PermiPath.
 *
 * Desktop renders all 5 chips inline as a centered trust strip. On narrow screens
 * (`< sm`), the strip collapses behind a compact 1-line button showing the source
 * favicons and count so the landing viewport stays uncluttered.
 *
 * Favicons are served locally from /public/sources (zero external hotlinking, no
 * referrer leakage, no third-party request at runtime). Compliance: these are public
 * data sources queried under Licence Ouverte 2.0 — never presented as an endorsement
 * badge (the standalone République Française Marianne crest is intentionally NOT
 * used). Annuaire-entreprises is a local monogram fallback (the site blocks direct
 * asset downloads); every other icon is the source's own favicon.
 */
interface SourceInfo {
  id: string;
  icon: string;
  name: string;
  url: string;
  description: Record<Lang, string>;
}

const SOURCES: SourceInfo[] = [
  {
    id: "legifrance",
    icon: "/sources/legifrance.ico",
    name: "Légifrance",
    url: "https://www.legifrance.gouv.fr",
    description: {
      fr: "CESEDA et traités bilatéraux, via l'API PISTE",
      en: "CESEDA & bilateral treaties, via the PISTE API",
    },
  },
  {
    id: "service-public",
    icon: "/sources/service-public.svg",
    name: "Service-Public.gouv.fr",
    url: "https://www.service-public.gouv.fr",
    description: {
      fr: "Fiches officielles : démarches, droits et pièces à fournir",
      en: "Official fact sheets: procedures, rights and required documents",
    },
  },
  {
    id: "urssaf",
    icon: "/sources/mon-entreprise.svg",
    name: "URSSAF Mon-Entreprise",
    url: "https://mon-entreprise.urssaf.fr",
    description: {
      fr: "Seuils de salaire en temps réel (URSSAF Publicodes)",
      en: "Live salary thresholds (URSSAF Publicodes)",
    },
  },
  {
    id: "annuaire",
    icon: "/sources/lannuaire.svg",
    name: "Annuaire DILA",
    url: "https://lannuaire.service-public.gouv.fr",
    description: {
      fr: "Préfecture et organismes publics compétents",
      en: "Competent prefecture and public offices",
    },
  },
  {
    id: "recherche-entreprises",
    icon: "/sources/annuaire-entreprises.svg",
    name: "Recherche d'entreprises",
    url: "https://annuaire-entreprises.data.gouv.fr",
    description: {
      fr: "Vérification SIREN de l'employeur",
      en: "Employer SIREN verification",
    },
  },
];

const COPY: Record<Lang, { label: string }> = {
  fr: { label: "Sources officielles" },
  en: { label: "Official sources" },
};

/** Centered trust strip: expanded on desktop, compact 1-tap toggle on phones. */
export function SourcesPill({ lang }: { lang: Lang }) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const listId = useId();
  const copy = COPY[lang];

  return (
    <div className="flex flex-col items-center gap-2 sm:gap-2.5">
      <button
        type="button"
        onClick={() => setMobileOpen((v) => !v)}
        aria-expanded={mobileOpen}
        aria-controls={listId}
        className="inline-flex items-center gap-2 rounded-full border border-slate-200/80 bg-white/75 px-3 py-1.5 text-xs font-medium text-slate-600 transition hover:border-slate-300 hover:text-slate-900 sm:hidden dark:border-zinc-800 dark:bg-zinc-900/60 dark:text-zinc-300 dark:hover:border-zinc-700"
      >
        <span className="flex items-center -space-x-1" aria-hidden="true">
          {SOURCES.map((source) => (
            <span
              key={source.id}
              className="flex h-4 w-4 items-center justify-center rounded-full bg-white ring-1 ring-slate-200/80 dark:bg-zinc-900 dark:ring-zinc-800"
            >
              <Image
                src={source.icon}
                alt=""
                width={12}
                height={12}
                unoptimized
                className="h-3 w-3 object-contain"
              />
            </span>
          ))}
        </span>
        <span>
          {copy.label} ({SOURCES.length})
        </span>
        <ChevronDownIcon
          className={`h-3.5 w-3.5 text-slate-400 transition-transform duration-200 dark:text-zinc-500 ${
            mobileOpen ? "rotate-180" : ""
          }`}
        />
      </button>

      <p className="hidden text-[11px] font-medium uppercase tracking-wider text-slate-400 sm:block dark:text-zinc-500">
        {copy.label}
      </p>

      <ul
        id={listId}
        className={`${
          mobileOpen ? "flex" : "hidden sm:flex"
        } flex-wrap items-center justify-center gap-1.5 sm:gap-2`}
      >
        {SOURCES.map((source) => (
          <li key={source.id}>
            <a
              href={source.url}
              target="_blank"
              rel="noopener noreferrer"
              title={source.description[lang]}
              className="inline-flex items-center gap-2 rounded-full border border-slate-200/80 bg-white/70 px-3 py-1.5 text-xs font-medium text-slate-600 transition hover:border-slate-300 hover:text-slate-900 dark:border-zinc-800 dark:bg-zinc-900/60 dark:text-zinc-300 dark:hover:border-zinc-700 dark:hover:text-white"
            >
              <span className="flex h-4 w-4 shrink-0 items-center justify-center">
                <Image
                  src={source.icon}
                  alt=""
                  width={16}
                  height={16}
                  unoptimized
                  className="h-4 w-4 object-contain"
                />
              </span>
              <span className="whitespace-nowrap">{source.name}</span>
            </a>
          </li>
        ))}
      </ul>
    </div>
  );
}
