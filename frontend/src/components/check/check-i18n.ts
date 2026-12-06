/**
 * FR/EN copy for the /check Hiring Pre-Check (Phase 4).
 *
 * Isolated from the main app copy (`src/app/i18n.ts`) so the route can be extracted into
 * a standalone brand later. Rule 6 (AGENTS.md): no legal figure ever appears in this copy —
 * thresholds, salaries, dates and list references all come from the API response.
 * No PII is persisted: the language lives in React state only.
 */

import type { Lang, Verdict, CheckStatus, DiplomaLevel, CurrentStatus, ContractType, TreatyOverride } from "../../lib/eligibility";

export type { Lang };

export interface CheckCopy {
  headerTitle: string;
  heroTitle: string;
  tagline: string;
  presetsLabel: string;
  advancedToggle: string;
  backToPermiPath: string;
  langLabel: string;
  formHeading: string;
  fields: {
    nationality: string;
    nationalityPlaceholder: string;
    nationalityNoResults: string;
    treatyBadge: string;
    euBadge: string;
    currentStatus: string;
    currentStatusOptions: Record<CurrentStatus, string>;
    contractType: string;
    contractTypeOptions: Record<"none" | ContractType, string>;
    diplomaLevel: string;
    diplomaOptions: Record<DiplomaLevel | "none", string>;
    salary: string;
    salaryAnnual: string;
    salaryMonthly: string;
    salaryPlaceholder: string;
    jobTitle: string;
    jobTitlePlaceholder: string;
    romeCode: string;
    romeHint: string;
    location: string;
    locationPlaceholder: string;
    employerSiren: string;
    sirenHint: string;
  };
  errors: {
    required: string;
    invalid: string;
    tooShort: string;
    notConfigured: string;
    rateLimited: string;
    upstreamUnavailable: string;
    unreachable: string;
    generic: string;
  };
  submit: string;
  submitting: string;
  newCheck: string;
  resultHeading: string;
  verdictLabels: Record<Verdict, string>;
  verdictNotes: Record<Verdict, string>;
  regimeLabel: string;
  overrideNotes: Record<TreatyOverride, string>;
  recommendedPermit: string;
  nonApplicableWarning: (permits: string) => string;
  permitLabels: Record<string, string>;
  checkTitles: Record<string, string>;
  statusLabels: Record<CheckStatus, string>;
  notListedNote: string;
  skippedNote: string;
  unavailableNote: string;
  employerSkippedNote: string;
  employerNotListedNote: string;
  officeSkippedNote: string;
  salaryCard: {
    annualGross: string;
    monthlyGross: string;
    estimatedNet: string;
    thresholdLabels: Record<string, string>;
    required: string;
    meets: string;
    notMeets: string;
    notApplicable: string;
    source: string;
  };
  tensionCard: {
    inTension: string;
    notInTension: string;
    listedCount: (count: number) => string;
    closestMatches: string;
    romeCode: string;
    arrete: string;
    source: string;
  };
  employerCard: {
    active: string;
    inactive: string;
    jeiBadge: string;
    naf: string;
    idcc: string;
    idccNone: string;
    workforce: string;
    hq: string;
    profile: string;
  };
  officeCard: {
    officeTypes: Record<string, string>;
    address: string;
    hours: string;
    phone: string;
    website: string;
    appointment: string;
    servicePublic: string;
  };
  summaryHeading: string;
  emptySummary: string;
  citationsHeading: string;
  inForceDate: string;
  checkedAt: string;
  checkedOn: string;
  downloadPdf: string;
  generatingPdf: string;
  pdf: {
    title: string;
    subtitle: string;
    sectionVerdict: string;
    sectionChecks: string;
    sectionSummary: string;
    sectionCitations: string;
    regimeLine: string;
    recommendedLine: string;
    nonApplicableLine: string;
    inForceLine: string;
    page: string;
    of: string;
  };
  licenceFooter: string;
}

const PERMIT_LABELS_FR: Record<string, string> = {
  cst_salarie: "Carte de séjour « salarié » (CESEDA)",
  cst_travailleur_temporaire: "Carte de séjour « travailleur temporaire » (CESEDA)",
  cr_salarie: "Certificat de résidence « salarié » (accord franco-algérien)",
  talent_salarie_qualifie: "Passeport talent — salarié qualifié",
  talent: "Passeport talent",
  carte_bleue_europeenne: "Carte bleue européenne",
  rece: "Carte « recherche d'emploi / création d'entreprise » (RECE)",
  csp_etudiant: "Carte de séjour pluriannuelle « étudiant »",
};

const PERMIT_LABELS_EN: Record<string, string> = {
  cst_salarie: "« Salaried worker » residence permit (CESEDA)",
  cst_travailleur_temporaire: "« Temporary worker » residence permit (CESEDA)",
  cr_salarie: "« Salaried worker » residence certificate (Franco-Algerian agreement)",
  talent_salarie_qualifie: "Talent passport — qualified employee",
  talent: "Talent passport",
  carte_bleue_europeenne: "EU Blue Card",
  rece: "Job-search / business-creation (RECE) permit",
  csp_etudiant: "Multi-year « student » residence permit",
};

const THRESHOLD_LABELS_FR: Record<string, string> = {
  smic_salarie: "SMIC mensuel brut (salarié)",
  rece_master_exemption: "Seuil RECE / dispense master",
  talent_salarie_qualifie: "Seuil talent — salarié qualifié",
  carte_bleue_europeenne: "Seuil carte bleue européenne",
};

const THRESHOLD_LABELS_EN: Record<string, string> = {
  smic_salarie: "Gross monthly minimum wage (SMIC)",
  rece_master_exemption: "RECE / master exemption threshold",
  talent_salarie_qualifie: "Talent — qualified employee threshold",
  carte_bleue_europeenne: "EU Blue Card threshold",
};

export const CHECK_COPY: Record<Lang, CheckCopy> = {
  fr: {
    headerTitle: "Pré-vérification d'embauche",
    heroTitle: "Vérifier une embauche hors UE",
    tagline:
      "Titre requis, seuil salarial, métier en tension et préfecture compétente.",
    presetsLabel: "Exemples en un clic",
    advancedToggle: "Code ROME ou SIREN (optionnel)",
    backToPermiPath: "PermiPath",
    langLabel: "Langue",
    formHeading: "L'offre à vérifier",
    fields: {
      nationality: "Nationalité",
      nationalityPlaceholder: "Rechercher un pays…",
      nationalityNoResults: "Aucun pays trouvé",
      treatyBadge: "Accord bilatéral",
      euBadge: "UE / EEE / Suisse",
      currentStatus: "Situation actuelle",
      currentStatusOptions: {
        student: "Titre étudiant",
        rece: "Carte RECE (recherche d'emploi / création d'entreprise)",
        abroad: "Candidat à l'étranger (hors de France)",
        other: "Autre situation",
      },
      contractType: "Type de contrat (optionnel)",
      contractTypeOptions: {
        none: "Non précisé",
        cdi: "CDI",
        cdd: "CDD",
      },
      diplomaLevel: "Niveau de diplôme",
      diplomaOptions: {
        none: "Non précisé",
        licence: "Licence",
        master: "Master",
        doctorate: "Doctorat",
        other: "Autre",
      },
      salary: "Salaire brut",
      salaryAnnual: "Par an",
      salaryMonthly: "Par mois",
      salaryPlaceholder: "42 500",
      jobTitle: "Intitulé du poste",
      jobTitlePlaceholder: "Data engineer",
      romeCode: "Code ROME (optionnel)",
      romeHint: "Format : une lettre A–N puis 4 chiffres",
      location: "Ville, code postal ou région",
      locationPlaceholder: "Lyon, 69003…",
      employerSiren: "SIREN de l'employeur (optionnel)",
      sirenHint: "9 chiffres",
    },
    errors: {
      required: "Champ requis",
      invalid: "Valeur invalide",
      tooShort: "Trop court",
      notConfigured:
        "Le service de vérification n'est pas configuré (clé API absente). Contactez l'administrateur.",
      rateLimited:
        "Limite quotidienne atteinte pour cette clé. Réessayez plus tard.",
      upstreamUnavailable:
        "Le service est temporairement indisponible. Réessayez dans quelques secondes.",
      unreachable: "Serveur injoignable. Vérifiez votre connexion et réessayez.",
      generic: "Une erreur est survenue. Réessayez.",
    },
    submit: "Lancer la vérification",
    submitting: "Vérification…",
    newCheck: "Nouvelle vérification",
    resultHeading: "Résultat de la vérification",
    verdictLabels: {
      eligible: "Éligible",
      conditional: "Sous conditions",
      ineligible: "Non éligible",
      needs_review: "Examen requis",
    },
    verdictNotes: {
      eligible:
        "Les vérifications déterministes indiquent que l'offre remplit les conditions publiées pour le titre recommandé.",
      conditional:
        "L'offre remplit une partie des conditions ; la décision dépend de conditions complémentaires détaillées dans les sources citées (régime applicable, situation de l'emploi, conditions propres au titre).",
      ineligible:
        "Au moins une condition officielle n'est pas remplie — voir les vérifications ci-dessous.",
      needs_review:
        "Les critères de base ont été vérifiés, mais ce dossier nécessite un examen au cas par cas.",
    },
    regimeLabel: "Régime applicable",
    overrideNotes: {
      general: "Droit commun : le CESEDA et les textes officiels associés s'appliquent.",
      complete:
        "Exclusivité complète : les droits de séjour relèvent de l'accord bilatéral, pas du CESEDA. Les titres CESEDA ne s'y substituent pas.",
      partial:
        "L'accord bilatéral prime sur le CESEDA pour les dispositions qu'il couvre ; le CESEDA s'applique pour le reste.",
      eu_free_movement:
        "Libre circulation UE / EEE / Suisse : les titres CESEDA de séjour ne s'appliquent pas.",
    },
    recommendedPermit: "Titre recommandé",
    nonApplicableWarning: (permits) =>
      `Attention : le régime applicable n'a pas d'équivalent pour le(s) titre(s) CESEDA suivant(s), qui ne peuvent pas être attribués : ${permits}.`,
    permitLabels: PERMIT_LABELS_FR,
    checkTitles: {
      salary: "Salaire & seuils",
      tension: "Métier en tension",
      employer: "Employeur",
      local_office: "Préfecture compétente",
    },
    statusLabels: {
      pass: "Conforme",
      fail: "Non conforme",
      not_listed: "Non listé",
      unavailable: "Indisponible",
      skipped: "Non renseigné",
    },
    notListedNote:
      "Le métier ne figure pas sur la liste officielle des métiers en tension — information neutre, pas une disqualification.",
    skippedNote: "Non applicable : information non fournie dans la requête.",
    unavailableNote: "Service officiel momentanément indisponible — vérifiez la source citée.",
    employerSkippedNote: "SIREN non renseigné — vérification employeur ignorée.",
    employerNotListedNote:
      "Aucun établissement trouvé pour ce SIREN dans l'Annuaire des Entreprises.",
    officeSkippedNote: "Ville non renseignée — préfecture non identifiée.",
    salaryCard: {
      annualGross: "Salaire annuel brut",
      monthlyGross: "Salaire mensuel brut",
      estimatedNet: "Salaire net mensuel estimé",
      thresholdLabels: THRESHOLD_LABELS_FR,
      required: "Requis",
      meets: "Atteint",
      notMeets: "Non atteint",
      notApplicable: "Non applicable (Accord 1968)",
      source: "Source",
    },
    tensionCard: {
      inTension: "Métier en tension",
      notInTension: "Pas listé comme métier en tension",
      listedCount: (count) =>
        count > 1 ? `${count} métiers en tension correspondent` : "1 métier en tension correspond",
      closestMatches: "Métiers listés les plus proches",
      romeCode: "ROME",
      arrete: "Arrêté du",
      source: "Source",
    },
    employerCard: {
      active: "Entreprise active",
      inactive: "Entreprise cessée",
      jeiBadge: "JEI — jeune entreprise innovante",
      naf: "Code NAF",
      idcc: "Conventions collectives (IDCC)",
      idccNone: "non renseigné",
      workforce: "Tranche d'effectif",
      hq: "Siège",
      profile: "Fiche annuaire-entreprises",
    },
    officeCard: {
      officeTypes: {
        prefecture: "Préfecture",
        sous_prefecture: "Sous-préfecture",
        prefecture_police: "Préfecture de police",
      },
      address: "Adresse",
      hours: "Horaires",
      phone: "Téléphone",
      website: "Site officiel",
      appointment: "Prendre rendez-vous",
      servicePublic: "Fiche Annuaire Service-Public",
    },
    summaryHeading: "Synthèse sourcée",
    emptySummary:
      "Aucune phrase sourcée n'a pu être produite pour ce cas ; référez-vous aux sources officielles ci-dessous.",
    citationsHeading: "Sources officielles",
    inForceDate: "Textes en vigueur au",
    checkedAt: "Vérifiée le",
    checkedOn: "Vérification établie au",
    downloadPdf: "Télécharger la synthèse de conformité (PDF)",
    generatingPdf: "Génération du PDF…",
    pdf: {
      title: "Synthèse de conformité",
      subtitle: "Pré-vérification d'embauche PermiPath",
      sectionVerdict: "Verdict",
      sectionChecks: "Vérifications déterministes",
      sectionSummary: "Synthèse sourcée",
      sectionCitations: "Sources officielles citées",
      regimeLine: "Régime applicable",
      recommendedLine: "Titre recommandé",
      nonApplicableLine: "Titres CESEDA sans équivalent (non attribuables)",
      inForceLine: "Textes en vigueur au",
      page: "Page",
      of: "sur",
    },
    licenceFooter:
      "Sources publiques sous Licence Ouverte 2.0 : Service-Public.gouv.fr / DILA, Légifrance / DILA et Annuaire de l'administration / DILA.",
  },
  en: {
    headerTitle: "Hiring Pre-Check",
    heroTitle: "Check a non-EU hire",
    tagline:
      "Required permit, salary threshold, shortage-occupation status, and competent prefecture.",
    presetsLabel: "One-click examples",
    advancedToggle: "ROME code or SIREN (optional)",
    backToPermiPath: "PermiPath",
    langLabel: "Language",
    formHeading: "The offer to check",
    fields: {
      nationality: "Nationality",
      nationalityPlaceholder: "Search a country…",
      nationalityNoResults: "No country found",
      treatyBadge: "Bilateral treaty",
      euBadge: "EU / EEA / Switzerland",
      currentStatus: "Current status",
      currentStatusOptions: {
        student: "Student permit",
        rece: "RECE permit (job search / business creation)",
        abroad: "Candidate abroad (outside France)",
        other: "Other situation",
      },
      contractType: "Contract type (optional)",
      contractTypeOptions: {
        none: "Not specified",
        cdi: "CDI (open-ended)",
        cdd: "CDD (fixed-term)",
      },
      diplomaLevel: "Diploma level",
      diplomaOptions: {
        none: "Not specified",
        licence: "Bachelor's (licence)",
        master: "Master's",
        doctorate: "Doctorate",
        other: "Other",
      },
      salary: "Gross salary",
      salaryAnnual: "Annual",
      salaryMonthly: "Monthly",
      salaryPlaceholder: "42,500",
      jobTitle: "Job title",
      jobTitlePlaceholder: "Data engineer",
      romeCode: "ROME code (optional)",
      romeHint: "Format: one letter A–N then 4 digits",
      location: "City, postal code or region",
      locationPlaceholder: "Lyon, 69003…",
      employerSiren: "Employer SIREN (optional)",
      sirenHint: "9 digits",
    },
    errors: {
      required: "Required field",
      invalid: "Invalid value",
      tooShort: "Too short",
      notConfigured:
        "The check service is not configured (missing API key). Contact the administrator.",
      rateLimited: "Daily limit reached for this key. Please try again later.",
      upstreamUnavailable:
        "The service is temporarily unavailable. Please retry in a few seconds.",
      unreachable: "Server unreachable. Check your connection and retry.",
      generic: "Something went wrong. Please retry.",
    },
    submit: "Run the check",
    submitting: "Checking…",
    newCheck: "New check",
    resultHeading: "Check result",
    verdictLabels: {
      eligible: "Eligible",
      conditional: "Conditional",
      ineligible: "Not eligible",
      needs_review: "Needs review",
    },
    verdictNotes: {
      eligible:
        "The deterministic checks indicate the offer meets the published conditions for the recommended permit.",
      conditional:
        "The offer meets some conditions; the outcome depends on further conditions detailed in the cited sources (governing regime, labour-market situation, permit-specific rules).",
      ineligible:
        "At least one official condition is not met — see the checks below.",
      needs_review:
        "The basic criteria have been checked, but this case needs an individual review.",
    },
    regimeLabel: "Governing regime",
    overrideNotes: {
      general: "General regime: the CESEDA and its related official texts apply.",
      complete:
        "Complete exclusivity: residence rights are governed by the bilateral agreement, not the CESEDA. CESEDA permits do not substitute for it.",
      partial:
        "The bilateral agreement overrides the CESEDA on the provisions it covers; the CESEDA governs the rest.",
      eu_free_movement:
        "EU / EEA / Swiss free movement: CESEDA residence permits do not apply.",
    },
    recommendedPermit: "Recommended permit",
    nonApplicableWarning: (permits) =>
      `Warning: the governing regime has no equivalent for the following CESEDA permit(s), which cannot be granted: ${permits}.`,
    permitLabels: PERMIT_LABELS_EN,
    checkTitles: {
      salary: "Salary & thresholds",
      tension: "Shortage occupation",
      employer: "Employer",
      local_office: "Competent prefecture",
    },
    statusLabels: {
      pass: "Pass",
      fail: "Fail",
      not_listed: "Not listed",
      unavailable: "Unavailable",
      skipped: "Skipped",
    },
    notListedNote:
      "The occupation is not on the official shortage list — neutral information, not a disqualification.",
    skippedNote: "Not applicable: the field was not provided in the request.",
    unavailableNote: "Official service temporarily unavailable — check the cited source.",
    employerSkippedNote: "No SIREN provided — employer check skipped.",
    employerNotListedNote:
      "No company found for this SIREN in the official French business registry.",
    officeSkippedNote: "No location provided — competent prefecture not identified.",
    salaryCard: {
      annualGross: "Gross annual salary",
      monthlyGross: "Gross monthly salary",
      estimatedNet: "Estimated monthly net salary",
      thresholdLabels: THRESHOLD_LABELS_EN,
      required: "Required",
      meets: "Met",
      notMeets: "Not met",
      notApplicable: "Not applicable (1968 Agreement)",
      source: "Source",
    },
    tensionCard: {
      inTension: "Shortage occupation",
      notInTension: "Not listed as a shortage occupation",
      listedCount: (count) =>
        count > 1 ? `${count} matching shortage occupations` : "1 matching shortage occupation",
      closestMatches: "Closest listed occupations",
      romeCode: "ROME",
      arrete: "Order of",
      source: "Source",
    },
    employerCard: {
      active: "Company active",
      inactive: "Company closed",
      jeiBadge: "JEI — innovative young company",
      naf: "NAF code",
      idcc: "Collective agreements (IDCC)",
      idccNone: "not specified",
      workforce: "Workforce bracket",
      hq: "Head office",
      profile: "annuaire-entreprises record",
    },
    officeCard: {
      officeTypes: {
        prefecture: "Prefecture",
        sous_prefecture: "Sub-prefecture",
        prefecture_police: "Prefecture of Police",
      },
      address: "Address",
      hours: "Opening hours",
      phone: "Phone",
      website: "Official website",
      appointment: "Book an appointment",
      servicePublic: "Service-Public Directory record",
    },
    summaryHeading: "Grounded summary",
    emptySummary:
      "No sourced sentence could be produced for this case; refer to the official sources below.",
    citationsHeading: "Official sources",
    inForceDate: "Texts in force on",
    checkedAt: "Checked",
    checkedOn: "Check established with texts in force on",
    downloadPdf: "Download compliance summary (PDF)",
    generatingPdf: "Generating PDF…",
    pdf: {
      title: "Compliance Summary",
      subtitle: "PermiPath Hiring Pre-Check",
      sectionVerdict: "Verdict",
      sectionChecks: "Deterministic checks",
      sectionSummary: "Grounded summary",
      sectionCitations: "Cited official sources",
      regimeLine: "Governing regime",
      recommendedLine: "Recommended permit",
      nonApplicableLine: "CESEDA permits with no equivalent (cannot be granted)",
      inForceLine: "Texts in force on",
      page: "Page",
      of: "of",
    },
    licenceFooter:
      "Public sources under Licence Ouverte 2.0: Service-Public.gouv.fr / DILA, Légifrance / DILA, and Annuaire de l'administration / DILA.",
  },
};

/** Permit display label, falling back to the canonical id (never an invented name). */
export function permitLabel(id: string, lang: Lang): string {
  return CHECK_COPY[lang].permitLabels[id] ?? id;
}
